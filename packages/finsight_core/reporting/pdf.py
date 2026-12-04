import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory

from finsight_core.reporting.bundle import checksum, verify_bundle


def print_pdf(bundle: Path, output: Path, browser: Path) -> dict:
    if output.exists() or output.is_symlink():
        raise FileExistsError("PDF destination already exists")
    if output.suffix.lower() != ".pdf" or output.is_relative_to(bundle):
        raise ValueError("PDF destination must be a new .pdf outside the Markdown and HTML bundle")
    if not browser.is_file():
        raise ValueError("browser path must identify a local Chromium-compatible executable")
    audited = verify_bundle(bundle)
    if audited["status"] != "verified":
        raise ValueError("report bundle verification failed")
    output.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=output.parent, prefix=".finsight-pdf-") as temp:
        staging = Path(temp)
        rendered = staging / "output.pdf"
        result = subprocess.run(
            [str(browser), "--headless", "--disable-gpu", "--disable-background-networking", "--no-first-run",
             "--no-default-browser-check", "--no-pdf-header-footer", f"--user-data-dir={staging / 'profile'}",
             f"--print-to-pdf={rendered}", (bundle / "research_report.html").as_uri()],
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0), capture_output=True, timeout=45,
        )
        if result.returncode or not rendered.is_file():
            raise ValueError("local browser could not print the audited report")
        payload = rendered.read_bytes()
        if not payload.startswith(b"%PDF-"):
            raise ValueError("browser did not produce a PDF")
        with output.open("xb") as stream:
            stream.write(payload)
    return {"status": "exported", "report_status": audited["report_status"], "run_id": audited["run_id"],
            "file": str(output), "sha256": checksum(payload)}
