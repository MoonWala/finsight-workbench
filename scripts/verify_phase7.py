import argparse
import copy
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from finsight_core.agent.contracts import ResearchPlan, Sources
from finsight_core.agent.planning import plan_request
from finsight_core.agent.workflow import run_research
from finsight_core.contracts import DataKind
from finsight_core.providers.file_provider import FileProvider
from finsight_core.reporting.bundle import build_report, checksum, encode_json, verify_bundle, write_bundle
from finsight_core.reporting.contracts import Archive, Commentary
from finsight_core.reporting.facts import resolve_pointer
from finsight_core.warehouse import ingest_file


ROOT = Path(__file__).resolve().parents[1]
COMPANY_REQUEST = ROOT / "examples" / "phase6" / "company_request.txt"
NOTES = ROOT / "examples" / "phase7" / "company_commentary.json"


def industry_plan() -> ResearchPlan:
    cases = {}
    for field, filename in (("market", "market_scenarios"), ("supply", "supply"), ("concentration", "concentration")):
        source = ROOT / "examples" / "phase3" / f"{filename}.json"
        cases[field] = json.loads(source.read_text(encoding="utf-8-sig"))
    return ResearchPlan(target="汽车", industry="汽车", objective="核对市场规模、供需及市场集中度的合成样本",
                        as_of=cases["market"]["context"]["as_of"], data_kind="test",
                        tasks=("industry", "market", "supply", "concentration"), **cases)


def company_run(workspace: Path, *, early: bool = False, database: Path | None = None) -> dict:
    db = database or workspace / "company.duckdb"
    source = ROOT / "examples" / "phase3" / "financials.csv"
    ingest_file(db, FileProvider(source, DataKind.TEST, "Phase 7 synthetic report acceptance"))
    request = COMPANY_REQUEST.read_text(encoding="utf-8-sig").strip()
    if early:
        request = request.replace("2025-04-02", "2025-03-31")
    return run_research(plan_request(request, DataKind.TEST), Sources(DataKind.TEST, db),
                        input_mode="local_natural_language")


def check(output: Path, database: Path | None = None) -> dict:
    output.mkdir(parents=True, exist_ok=False)
    if database:
        return check_cases(output, company_run(database.parent, database=database), database)
    with TemporaryDirectory() as temporary:
        directory = Path(temporary)
        return check_cases(output, company_run(directory), directory / "company.duckdb")


def check_cases(output: Path, company: dict, database: Path) -> dict:
    industry = run_research(industry_plan(), Sources(DataKind.TEST))
    notes = NOTES.read_bytes()
    summaries = {}
    for name, data, annotation in (("company", company, notes), ("industry", industry, None)):
        run_payload = encode_json(data)
        (output / f"{name}-run.json").write_bytes(run_payload)
        report, audit = build_report(Archive.model_validate(data),
                                     Commentary.model_validate_json(annotation) if annotation else Commentary(),
                                     warehouse=database if name == "company" else None)
        if not report or audit["status"] != "pass":
            raise ValueError(f"{name} audit failed: {audit['errors']}")
        manifest = write_bundle(report, output / name, checksum(run_payload),
                                checksum(annotation) if annotation else None)
        result = verify_bundle(output / name)
        if result["status"] != "verified":
            raise ValueError(f"{name} artifacts failed verification")
        summaries[name] = {**audit["coverage"], "charts": len(report.charts), "artifacts": len(manifest["files"])}

    changes = (
        ("missing_evidence", lambda run: run["claims"][0].update(evidence_ids=[])),
        ("altered_value", lambda run: run["claims"][0].update(value="2.5")),
        ("altered_unit", lambda run: run["claims"][0].update(unit="percentage_points")),
        ("forecast_as_actual", lambda run: run["claims"][4].update(type="calculated_metric")),
        ("unrelated_reference", lambda run: run["claims"][0].update(evidence_ids=run["claims"][1]["evidence_ids"])),
        ("unknown_reference", lambda run: run["claims"][0]["evidence_ids"].append("E9999")),
    )
    blocked = {}
    for name, change in changes:
        sample = copy.deepcopy(company)
        change(sample)
        _, audit = build_report(Archive.model_validate(sample), Commentary(), warehouse=database)
        if audit["status"] != "blocked":
            raise ValueError(f"Inadequate tampering detection: {name}")
        blocked[name] = sorted({row["code"] for row in audit["errors"]})
    for name, field, value, claim_value in (
        ("future_disclosure", "available_at", "2025-04-03", None),
        ("coherent_archive_forgery", "raw_value", "126", ".26"),
    ):
        sample = copy.deepcopy(company)
        claim = sample["claims"][0]
        if claim_value is not None:
            claim["value"] = claim_value
            resolve_pointer(sample, claim["result_pointer"])["value"] = claim_value
        reference = next(item for item in sample["evidence"] if item["id"] == claim["evidence_ids"][0])
        reference["reference"][field] = value
        resolve_pointer(sample, reference["pointer"])[field] = value
        _, audit = build_report(Archive.model_validate(sample), Commentary(), warehouse=database)
        if audit["status"] != "blocked":
            raise ValueError(f"Inadequate tampering detection: {name}")
        blocked[name] = sorted({row["code"] for row in audit["errors"]})
    injected = Commentary.model_validate({"notes": [
        {"text": "新增营收１２亿元", "kind": "mechanism", "claim_ids": ["C0001"]},
        {"text": "引用另一项研究证据", "kind": "risk", "claim_ids": ["C9999"]},
    ]})
    _, audit = build_report(Archive.model_validate(company), injected, warehouse=database)
    if audit["status"] != "blocked":
        raise ValueError("Inadequate commentary tampering detection")
    blocked["numeric_and_reference_injection"] = sorted({item["code"] for item in audit["errors"]})
    summary = {"data_kind": "test", "reports": summaries, "blocked_injections": blocked}
    (output / "validation.json").write_bytes(encode_json(summary))
    return summary


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Generate and verify two Phase 7 synthetic report bundles.")
    parser.add_argument("output", type=Path, help="New verification output directory")
    parser.add_argument("--warehouse", type=Path, help="Optional persistent synthetic snapshot database")
    args = parser.parse_args()
    result = check(args.output.resolve(), args.warehouse.resolve() if args.warehouse else None)
    print(json.dumps(result, indent=2))
