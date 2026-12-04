from pathlib import Path

from PyInstaller.utils.hooks import collect_all, collect_data_files, collect_submodules


root = Path(SPECPATH).parents[1]
reference = root / "examples/phase7/real_battery/artifacts"
webview_data, webview_binaries, webview_imports = collect_all("webview")
sources = [
    (root / "apps/web/dist", "apps/web/dist"),
    (root / "skills/finsight-report/research-gates.json", "skills/finsight-report"),
    (root / "examples/phase3/financials.csv", "examples/phase3"),
    (root / "examples/phase5/industry.json", "examples/phase5"),
    (root / "examples/phase6/valuation_plan.json", "examples/phase6"),
]
for filename in ("CATL.pdf", "China-Power-Battery.pdf", "source-ledger.csv", "source-ledger.json", "checks.json"):
    sources.append((reference / filename, "examples/phase7/real_battery/artifacts"))

analysis = Analysis(
    [str(root / "apps/desktop/launcher.py")],
    pathex=[str(root), str(root / "packages")],
    binaries=webview_binaries,
    datas=[(str(path), destination) for path, destination in sources] + collect_data_files("finsight_core") + webview_data,
    hiddenimports=webview_imports + collect_submodules("uvicorn") + ["clr", "pythonnet", "clr_loader", "anyio._backends._asyncio"],
    excludes=["tkinter"],
)
program = PYZ(analysis.pure)
exe = EXE(
    program, analysis.scripts, [], exclude_binaries=True, name="FinSight",
    debug=False, strip=False, upx=False, console=False,
)
application = COLLECT(exe, analysis.binaries, analysis.datas, strip=False, upx=False, name="FinSight")
