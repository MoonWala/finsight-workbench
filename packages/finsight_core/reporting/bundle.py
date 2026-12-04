import json
import re
from hashlib import sha256
from pathlib import Path
from uuid import uuid4

from finsight_core.reporting.audit import verify_archive
from finsight_core.reporting.charts import chart_specs, csv_chart, svg_chart
from finsight_core.reporting.contracts import Archive, Commentary, Template
from finsight_core.reporting.render import Presentation, html, markdown, proposed_template


REPORT_VERSION = "1.0.0"
ARTIFACT = re.compile(r"(?:research_report\.(?:md|html)|audit_report\.json|evidence_index\.json|chart_specs\.json"
                      r"|charts/chart-[0-9]{2,}\.(?:svg|csv))\Z")
REQUIRED = {"research_report.md", "research_report.html", "audit_report.json", "evidence_index.json", "chart_specs.json"}


def checksum(payload: bytes) -> str:
    return sha256(payload).hexdigest()


def encode_json(value) -> bytes:
    return (json.dumps(value, indent=2, ensure_ascii=False, default=str) + "\n").encode("utf-8")


def build_report(archive: Archive, notes: Commentary, template: Template | None = None, *, warehouse: Path | None = None):
    claims, audit = verify_archive(archive, notes, warehouse)
    audit["report_version"] = REPORT_VERSION
    audit["template"] = template or proposed_template(archive)
    if audit["status"] == "blocked":
        return None, audit
    used = {ref.id for claim in claims for ref in claim.sources} | set(audit["document_evidence_ids"])
    sources = tuple(row for row in archive.evidence if row.id in used)
    report = Presentation(archive, audit["template"], tuple(claims), notes, chart_specs(archive, claims), sources, audit)
    return report, audit


def report_index(report: Presentation) -> dict:
    return {
        "report_version": REPORT_VERSION, "run_id": report.archive.run_id,
        "as_of": report.archive.plan.as_of, "data_kind": report.archive.plan.data_kind,
        "claims": [{
            "id": claim.id, "type": claim.fact.type, "metric": claim.fact.metric,
            "exact_value": claim.fact.value, "unit": claim.fact.unit, "period_end": claim.fact.period_end,
            "year": claim.fact.year, "result_pointer": claim.fact.result_pointer, "calculation": claim.calculation,
            "assurance": claim.assurance, "snapshot_verified": claim.snapshot_verified, "supplemental": claim.supplemental,
            "evidence_ids": [item.id for item in claim.sources],
        } for claim in report.claims],
        "evidence": [row.model_dump(mode="json") for row in report.references],
    }


def write_bundle(report: Presentation, directory: Path, run_hash: str, notes_hash: str | None):
    if directory.exists() or directory.is_symlink():
        raise FileExistsError("report output directory already exists")
    directory.parent.mkdir(parents=True, exist_ok=True)
    audited = {**report.audit, "input_sha256": run_hash, "commentary_sha256": notes_hash}
    contents = {
        "research_report.md": markdown(report).encode("utf-8"),
        "research_report.html": html(report).encode("utf-8"),
        "chart_specs.json": encode_json([item.model_dump(mode="json") for item in report.charts]),
        "audit_report.json": encode_json(audited),
        "evidence_index.json": encode_json(report_index(report)),
    }
    for spec in report.charts:
        sidecar = f"charts/{spec.id}"
        contents[f"{sidecar}.svg"] = (svg_chart(spec) + "\n").encode("utf-8")
        contents[f"{sidecar}.csv"] = csv_chart(spec).encode("utf-8-sig")
    manifest = {"report_version": REPORT_VERSION, "run_id": report.archive.run_id, "status": report.audit["status"],
                "input_sha256": run_hash, "commentary_sha256": notes_hash,
                "files": {name: checksum(value) for name, value in sorted(contents.items())}}
    # An ordinary sibling directory retains the destination parent's Windows ACL after rename.
    stage = directory.parent / f".finsight-report-{uuid4().hex}"
    stage.mkdir()
    artifacts = {**contents, "manifest.json": encode_json(manifest)}
    try:
        for name, payload in artifacts.items():
            target = stage / name
            target.parent.mkdir(exist_ok=True)
            target.write_bytes(payload)
        if directory.exists() or directory.is_symlink():
            raise FileExistsError("report output directory already exists")
        stage.rename(directory)
    finally:
        if stage.exists():
            for name in artifacts:
                (stage / name).unlink(missing_ok=True)
            if (stage / "charts").is_dir():
                (stage / "charts").rmdir()
            stage.rmdir()
    return manifest


def verify_bundle(directory: Path) -> dict:
    manifest_path = directory / "manifest.json"
    if manifest_path.is_symlink():
        raise ValueError("report manifest must be a regular bundle file")
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    if not isinstance(manifest, dict) or not isinstance(manifest.get("files"), dict):
        raise ValueError("report manifest is invalid")
    files = manifest["files"]
    errors = []
    if manifest.get("report_version") != REPORT_VERSION or REQUIRED - files.keys():
        errors.append({"code": "invalid_report_manifest", "file": "manifest.json"})
    for name, expected in files.items():
        if not ARTIFACT.fullmatch(name) or not isinstance(expected, str) or not re.fullmatch("[a-f0-9]{64}", expected):
            errors.append({"code": "invalid_artifact_entry", "file": name})
            continue
        path = directory / name
        if any(item.is_symlink() or item.is_junction() for item in [path, *(() if path.parent == directory else (path.parent,))]):
            errors.append({"code": "unsupported_artifact_link", "file": name})
        elif not path.is_file():
            errors.append({"code": "missing_artifact", "file": name})
        elif checksum(path.read_bytes()) != expected:
            errors.append({"code": "artifact_hash_mismatch", "file": name})
    return {"status": "invalid" if errors else "verified", "run_id": manifest.get("run_id"),
            "report_status": manifest.get("status"), "checked_artifacts": len(files), "errors": errors}
