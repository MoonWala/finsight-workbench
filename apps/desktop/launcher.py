"""FinSight's packaged Windows application and embedded loopback host."""

import argparse
import ctypes
import logging
import msvcrt
import os
import socket
import sys
from contextlib import contextmanager
from pathlib import Path
from threading import Thread
from time import monotonic, sleep

import uvicorn

from apps.api.workbench import WEB, create_app
from apps.desktop.migration import migrate


TITLE = "FinSight 投研工作台"
EDGE_CLIENT = r"SOFTWARE\Microsoft\EdgeUpdate\Clients\{F3017226-FE2A-4295-8BDF-00C3A9A7E4C5}"


def chromium():
    configured = os.getenv("FINSIGHT_CHROME")
    if configured and Path(configured).is_file():
        return Path(configured)
    for base in (os.getenv("ProgramFiles"), os.getenv("ProgramFiles(x86)"), os.getenv("LOCALAPPDATA")):
        if base:
            for suffix in ("Microsoft/Edge/Application/msedge.exe", "Google/Chrome/Application/chrome.exe"):
                path = Path(base) / suffix
                if path.is_file():
                    return path
    return None


def needs_webview():
    import winreg

    for root in (winreg.HKEY_CURRENT_USER, winreg.HKEY_LOCAL_MACHINE):
        for view in (winreg.KEY_WOW64_32KEY, winreg.KEY_WOW64_64KEY):
            try:
                with winreg.OpenKey(root, EDGE_CLIENT, 0, winreg.KEY_READ | view) as key:
                    if winreg.QueryValueEx(key, "pv")[0] not in ("", "0.0.0.0"):
                        return False
            except OSError:
                pass
    return True


@contextmanager
def exclusive(path):
    with path.open("a+b") as handle:
        if not handle.seek(0, os.SEEK_END):
            handle.write(b"\0")
            handle.flush()
        handle.seek(0)
        try:
            msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
        except OSError:
            raise ValueError("这个研究工作区已在另一个桌面窗口中打开") from None
        try:
            yield
        finally:
            handle.seek(0)
            msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)


@contextmanager
def host(workspace):
    if not (WEB / "index.html").is_file():
        raise ValueError("应用的界面资源缺失，请重新安装")
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as listener:
        listener.bind(("127.0.0.1", 0))
        listener.listen()
        server = uvicorn.Server(uvicorn.Config(
            create_app(workspace, chromium()), log_config=None, access_log=False, loop="asyncio",
            http="h11", ws="none", timeout_graceful_shutdown=5, proxy_headers=False, server_header=False,
        ))
        thread = Thread(target=server.run, kwargs={"sockets": [listener]}, daemon=True)
        thread.start()
        try:
            deadline = monotonic() + 18
            while thread.is_alive() and not server.started and monotonic() < deadline:
                sleep(.05)
            if not server.started:
                raise RuntimeError("内置研究服务未能启动，请查看本机日志")
            yield f"http://127.0.0.1:{listener.getsockname()[1]}"
        finally:
            server.should_exit = True
            thread.join(timeout=8)


def desktop(url, profile, close_file=None, native_ready=None):
    import webview

    if needs_webview():
        raise RuntimeError("本机缺少 Microsoft Edge WebView2 Runtime。请安装 Evergreen Runtime 后重试。")
    webview.settings["ALLOW_DOWNLOADS"] = True
    window = webview.create_window(TITLE, url, width=1280, height=860, min_size=(710, 580), text_select=True,
                                   hidden=native_ready is not None)
    if native_ready:
        def record_window_loaded():
            native_ready.write_text(str(window.evaluate_js("document.title")), encoding="utf-8")
        window.events.loaded += record_window_loaded
    if close_file:
        def wait_for_test_exit():
            while not close_file.is_file():
                sleep(.1)
            window.destroy()
    else:
        wait_for_test_exit = None
    webview.start(wait_for_test_exit, gui="edgechromium", storage_path=str(profile), private_mode=False)


def main(argv=None):
    parser = argparse.ArgumentParser(description=TITLE)
    parser.add_argument("--workspace", type=Path)
    parser.add_argument("--migrate-from", type=Path)
    parser.add_argument("--migrate-only", action="store_true")
    parser.add_argument("--ready-file", type=Path, help=argparse.SUPPRESS)
    parser.add_argument("--close-file", type=Path, help=argparse.SUPPRESS)
    parser.add_argument("--native-ready-file", type=Path, help=argparse.SUPPRESS)
    parser.add_argument("--serve-only", action="store_true", help=argparse.SUPPRESS)
    options = parser.parse_args(argv)
    local = Path(os.environ["LOCALAPPDATA"]) / "FinSight"
    workspace = (options.workspace or local / "Workspace").resolve()
    logs = workspace.parent if options.workspace else local
    logs.mkdir(parents=True, exist_ok=True)
    logging.basicConfig(filename=logs / "finsight.log", level=logging.INFO,
                        encoding="utf-8", format="%(asctime)s %(levelname)s %(message)s")
    try:
        if options.migrate_from:
            result = migrate(options.migrate_from, workspace)
            logging.info("Migration verified: %s", result)
        if options.migrate_only:
            return 0
        workspace.mkdir(parents=True, exist_ok=True)
        with exclusive(workspace / ".desktop.lock"), host(workspace) as address:
            if options.ready_file:
                options.ready_file.write_text(address, encoding="utf-8")
            if options.serve_only:
                if not options.close_file:
                    raise ValueError("测试服务需要指定停止文件")
                while not options.close_file.is_file():
                    sleep(.1)
            else:
                desktop(address, logs / "WebView2", options.close_file, options.native_ready_file)
        return 0
    except Exception as error:
        logging.exception("FinSight stopped")
        if not (options.serve_only or options.ready_file or options.migrate_only):
            ctypes.windll.user32.MessageBoxW(None, str(error), TITLE, 0x10)
        return 1


if __name__ == "__main__":
    sys.exit(main())
