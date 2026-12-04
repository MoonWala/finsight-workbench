import argparse
from subprocess import TimeoutExpired
from pathlib import Path

from finsight_core.reporting.bundle import build_report, checksum, encode_json, verify_bundle, write_bundle
from finsight_core.reporting.contracts import Archive, Commentary
from finsight_core.reporting.pdf import print_pdf
from finsight_core.reporting.render import TITLES


def report_command(argv: list[str]) -> tuple[dict, int]:
    parser = argparse.ArgumentParser(prog="finsight report", description="Audit and render research run archives.")
    commands = parser.add_subparsers(dest="command", required=True)
    audit = commands.add_parser("audit", help="Verify the numerical claims and evidence in a complete research run")
    audit.add_argument("run", type=Path)
    audit.add_argument("--commentary", type=Path)
    audit.add_argument("--warehouse", type=Path, help="Original financial snapshot database for independent replay")
    audit.add_argument("--out", type=Path, help="Optional new audit JSON file")
    build = commands.add_parser("build", help="Generate audited Markdown, HTML, chart files, and evidence index")
    build.add_argument("run", type=Path)
    build.add_argument("--commentary", type=Path)
    build.add_argument("--warehouse", type=Path, help="Original financial snapshot database for independent replay")
    build.add_argument("--template", choices=list(TITLES))
    build.add_argument("--out", type=Path, required=True, help="New output directory")
    verify = commands.add_parser("verify", help="Detect modifications to exported artifacts using the original manifest")
    verify.add_argument("bundle", type=Path)
    pdf = commands.add_parser("pdf", help="Print a verified bundle using a local Chromium browser")
    pdf.add_argument("bundle", type=Path)
    pdf.add_argument("--browser", type=Path, required=True)
    pdf.add_argument("--out", type=Path, required=True)
    args = parser.parse_args(argv)
    if args.command == "verify":
        result = verify_bundle(args.bundle)
        return result, 0 if result["status"] == "verified" else 2
    if args.command == "pdf":
        try:
            return print_pdf(args.bundle.resolve(), args.out.resolve(), args.browser.resolve()), 0
        except TimeoutExpired:
            raise ValueError("local browser exceeded the PDF export time budget") from None
    raw = args.run.read_bytes()
    raw_notes = args.commentary.read_bytes() if args.commentary else None
    data = Archive.model_validate_json(raw.decode("utf-8-sig"))
    notes = Commentary.model_validate_json(raw_notes.decode("utf-8-sig")) if raw_notes is not None else Commentary()
    report, diagnostics = build_report(data, notes, getattr(args, "template", None),
                                       warehouse=args.warehouse.resolve() if args.warehouse else None)
    run_hash = checksum(raw)
    notes_hash = checksum(raw_notes) if raw_notes is not None else None
    diagnostics.update(input_sha256=run_hash, commentary_sha256=notes_hash)
    if args.command == "audit" and args.out:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        with args.out.open("xb") as handle:
            handle.write(encode_json(diagnostics))
    if args.command == "build" and report:
        directory = args.out.resolve()
        manifest = write_bundle(report, directory, run_hash, notes_hash)
        diagnostics.update(bundle=str(directory), artifacts=list(manifest["files"]))
    incomplete_audit = args.command == "audit" and diagnostics["status"] != "pass"
    return diagnostics, 2 if diagnostics["status"] == "blocked" or incomplete_audit else 0
