"""Install to an isolated test directory and verify the packaged application."""

import argparse
import json
import os
import subprocess
from hashlib import file_digest
from pathlib import Path
from tempfile import TemporaryDirectory
from time import monotonic, sleep
from urllib.error import URLError
from urllib.request import Request, urlopen


def json_api(base, path, body=None, method=None):
    data = json.dumps(body).encode("utf-8") if body is not None else None
    request = Request(base + "/api" + path, data=data, method=method, headers={"Content-Type": "application/json"})
    with urlopen(request, timeout=20) as response:
        return json.load(response)


def download(base, url):
    with urlopen(base + url, timeout=20) as response:
        return response.read()


def wait_file(path, process):
    deadline = monotonic() + 35
    while not path.is_file() and monotonic() < deadline and process.poll() is None:
        sleep(.1)
    if not path.is_file():
        raise RuntimeError(f"Desktop did not signal {path.name}; exit={process.poll()}")
    contents = path.read_text(encoding="utf-8")
    if not contents:
        raise RuntimeError(f"Empty readiness file {path.name}")
    return contents


def exercise(base):
    info = json_api(base, "/info")
    assert len(info["workflow"]["steps"]) == 5
    assert all(row["available"] for row in info["references"])
    ledger = json_api(base, "/library/source-ledger.json")
    assert ledger["tables"]["install"]["rows"][-1] == ["2025", 769.7]
    assert download(base, "/api/library/CATL.pdf").startswith(b"%PDF-")
    assert download(base, "/api/library/China-Power-Battery.pdf").startswith(b"%PDF-")
    project = json_api(base, "/projects", {"title": "安装验收 · 公司研究", "scope": "company",
                       "objective": "中文路径下复算财务与报告", "data_kind": "test", "mode": "deep"})
    path = f"/projects/{project['id']}"
    json_api(base, path + "/sample", method="POST")
    plan = json_api(base, path + "/plan", {"request": info["sample_request"]})["plan"]
    run = json_api(base, path + "/runs", plan)
    assert run["status"] == "COMPLETED" and run["evidence"]
    run_path = f"{path}/runs/{run['run_id']}"
    version = json_api(base, run_path + "/reports", {})
    assert version["audit"]["status"] == "pass" and version["revision"]
    report = f"{run_path}/reports/{version['revision']}"
    audit = json_api(base, report)
    assert audit["verification"]["status"] == "verified" and audit["charts"]
    assert b"<html" in download(base, f"/api{report}/files/research_report.html")
    assert info["pdf_enabled"], "PDF export requires local Edge or Chrome for this acceptance"
    json_api(base, f"{report}/pdf", method="POST")
    assert download(base, f"/api{report}/files/report.pdf").startswith(b"%PDF-")
    return {"project": project["id"], "archive": run["run_id"], "revision": version["revision"], "claims": len(run["claims"])}


def run_app(executable, workspace, control, label, *, native=False, exercise_flow=False):
    ready = control / f"{label}-ready"
    native_ready = control / f"{label}-webview"
    close = control / f"{label}-close"
    arguments = [str(executable), "--workspace", str(workspace), "--ready-file", str(ready), "--close-file", str(close)]
    arguments.extend(["--native-ready-file", str(native_ready)] if native else ["--serve-only"])
    started = monotonic()
    environment = {**os.environ, "PYTHONPATH": "", "PYTHONHOME": "",
                   "PATH": str(Path(os.environ["SystemRoot"]) / "System32"),
                   "HTTP_PROXY": "http://127.0.0.1:1", "HTTPS_PROXY": "http://127.0.0.1:1",
                   "NO_PROXY": "127.0.0.1,localhost",
                   "WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS": "--proxy-server=http://127.0.0.1:1 --disable-background-networking"}
    with subprocess.Popen(arguments, cwd=control, env=environment) as process:
        try:
            base = wait_file(ready, process)
            assert base.startswith("http://127.0.0.1:")
            metrics = {"startup_seconds": round(monotonic() - started, 3)}
            if native:
                metrics["window_title"] = wait_file(native_ready, process)
                assert "FinSight" in metrics["window_title"]
            metrics["projects"] = json_api(base, "/projects")
            if exercise_flow:
                metrics["exercise"] = exercise(base)
        finally:
            close.touch()
            try:
                exit_code = process.wait(timeout=15)
            except subprocess.TimeoutExpired:
                process.terminate()
                process.wait(timeout=10)
                raise
        assert exit_code == 0
    try:
        download(base, "/api/info")
    except URLError:
        metrics["loopback_released"] = True
    else:
        raise RuntimeError("Service kept listening after application exit")
    return metrics


def install_in(setup, destination):
    # NSIS reads the final /D value from the raw Windows command line.
    command_line = f'"{setup}" /S /NOINTEGRATION /D={destination}'
    subprocess.run(command_line, executable=setup, check=True, timeout=150)


def verify(setup, output):
    output.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(prefix="桌面离线验证 ", dir=output) as folder:
        control = Path(folder)
        install = control / "独立 安装"
        workspace = control / "源 研究数据"
        migrated = control / "迁移 工作区"
        install_in(setup, install)
        executable = install / "FinSightApp/FinSight.exe"
        assert executable.is_file()
        first = run_app(executable, workspace, control, "first", native=True, exercise_flow=True)
        subprocess.run([str(executable), "--migrate-from", str(workspace), "--workspace", str(migrated), "--migrate-only"],
                       check=True, timeout=40)
        receipt = json.loads((migrated / "migration-receipt.json").read_bytes())
        assert receipt["hash_verified"]
        restored = run_app(executable, migrated, control, "restored")
        assert restored["projects"][0]["id"] == first["exercise"]["project"]
        install_in(setup, install)
        upgraded = run_app(executable, migrated, control, "upgraded")
        assert upgraded["projects"][0]["id"] == restored["projects"][0]["id"]
        subprocess.run([str(install / "Uninstall.exe"), "/S"], check=True, timeout=60)
        deadline = monotonic() + 15
        while executable.exists() and monotonic() < deadline:
            sleep(.1)
        assert not executable.exists() and (migrated / first["exercise"]["project"] / "project.json").is_file()
    with setup.open("rb") as source:
        result = {"setup": setup.name, "size": setup.stat().st_size, "sha256": file_digest(source, "sha256").hexdigest(),
                  "scope": "isolated Windows installation on the current host",
                  "excludes_dev_tools_from_path": True, "webview_proxy_blocks_external_network": True,
                  "native": first, "migration": receipt,
                  "upgrade_reopen": True, "uninstall_preserved_workspace": True, "loopback_released": True}
    (output / "desktop-verification.json").write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("setup", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    result = verify(args.setup.resolve(), args.output.resolve())
    print(json.dumps(result, ensure_ascii=True, indent=2))
