import copy
import csv
import json
from decimal import Decimal
from pathlib import Path

import pytest

from finsight_core.agent.contracts import Sources
from finsight_core.agent.mcp import Session
from finsight_core.agent.workflow import run_research
from finsight_core.cli import main
from finsight_core.contracts import DataKind
from finsight_core.reporting.bundle import build_report, checksum, encode_json, verify_bundle, write_bundle
from finsight_core.reporting.contracts import Archive, Commentary
from finsight_core.reporting.facts import resolve_pointer
from scripts.verify_phase7 import NOTES, company_run, industry_plan


@pytest.fixture(scope="module")
def company_source(tmp_path_factory):
    return tmp_path_factory.mktemp("phase7-company") / "company.duckdb"


@pytest.fixture(scope="module")
def run_company(company_source):
    return company_run(company_source.parent, database=company_source)


def review(run, commentary=None, warehouse=None):
    return build_report(Archive.model_validate(run), Commentary.model_validate(commentary or {}), warehouse=warehouse)


def test_company_bundle_replays_and_matches_every_chart_and_claim(run_company, company_source, tmp_path, capsys):
    source = tmp_path / "run.json"
    source.write_bytes(encode_json(run_company))
    first = tmp_path / "one"
    second = tmp_path / "two"
    for directory in (first, second):
        assert main(["report", "build", str(source), "--commentary", str(NOTES), "--warehouse", str(company_source),
                     "--out", str(directory)]) == 0
        result = json.loads(capsys.readouterr().out)
        assert result["status"] == "pass"
        assert result["coverage"] == {"quantitative_claims": 11, "verified_quantitative_claims": 11,
                                      "core_quantitative_claims": 5, "verified_core_quantitative_claims": 5,
                                      "submitted_references": 21, "verified_references": 21, "recomputed_claims": 11,
                                      "snapshot_verified_claims": 11}
    assert (first / "manifest.json").read_bytes() == (second / "manifest.json").read_bytes()
    assert verify_bundle(first)["checked_artifacts"] == 11
    assert main(["report", "verify", str(first)]) == 0
    assert json.loads(capsys.readouterr().out)["status"] == "verified"
    md = (first / "research_report.md").read_text(encoding="utf-8")
    web = (first / "research_report.html").read_text(encoding="utf-8")
    for body in (md, web):
        assert all(value in body for value in ("25%", "125,000,000", "1.09倍", "同行业公司对比", "可能机制", "反证条件"))
        assert "合成数据" in body and "预测" in body
    assert 'id="evidence-E0006"' in web and 'href="#evidence-E0006"' in web
    assert "Content-Security-Policy" in web and "<script" not in web
    index = json.loads((first / "evidence_index.json").read_bytes())
    by_claim = {item["id"]: item for item in index["claims"]}
    assert len(by_claim) == 11
    charts = json.loads((first / "chart_specs.json").read_bytes())
    for spec in charts:
        with (first / "charts" / f"{spec['id']}.csv").open(newline="", encoding="utf-8-sig") as handle:
            rows = list(csv.DictReader(handle))
        svg = (first / "charts" / f"{spec['id']}.svg").read_text(encoding="utf-8")
        assert svg.strip() in web
        for point, row in zip(spec["points"], rows, strict=True):
            claim = by_claim[point["claim_id"]]
            assert Decimal(row["raw_value"]) == Decimal(point["raw_value"]) == Decimal(claim["exact_value"])
            assert row["displayed_value"] == point["displayed_value"]
            assert point["evidence_ids"] == claim["evidence_ids"] == row["evidence_ids"].split()
            assert point["result_pointer"] == claim["result_pointer"]
            assert resolve_pointer(run_company, point["result_pointer"]) is not None


def test_industry_template_keeps_market_supply_and_concentration_separate():
    run = run_research(industry_plan(), Sources(DataKind.TEST))
    report, audit = review(run)
    assert report.template == "industry" and audit["status"] == "pass"
    assert audit["coverage"]["verified_quantitative_claims"] == 5
    assert audit["coverage"]["verified_core_quantitative_claims"] == 3
    by_metric = {item.fact.metric: item.fact for item in report.claims}
    assert by_metric["low"].value == Decimal("8500000000")
    assert by_metric["supply_demand_gap"].unit != by_metric["hhi_0_to_10000"].unit
    assert all(item.assurance == "recomputed" for item in report.claims)


def test_missing_facts_are_a_draft_without_establishing_new_facts(tmp_path):
    run = company_run(tmp_path, early=True)
    report, audit = review(run)
    assert audit["status"] == "review_required"
    assert all(claim.fact.type == "forecast" for claim in report.claims)
    output = tmp_path / "draft"
    write_bundle(report, output, checksum(encode_json(run)), None)
    page = (output / "research_report.html").read_text(encoding="utf-8")
    assert "待复核草稿" in page and "数据缺口" in page and "100,000,000" in page


@pytest.mark.parametrize(("fault", "error"), [
    ("value", "value_or_identity_mismatch"), ("unit", "unit_mismatch"), ("currency_scale", "unit_mismatch"),
    ("type", "fact_type_mismatch"),
    ("missing_ref", "missing_evidence"), ("fake_ref", "unknown_evidence_id"),
    ("unrelated_ref", "unrelated_or_altered_evidence"), ("missing_claim", "missing_claim"),
    ("forecast_date", "claim_scope_mismatch"), ("future", "future_or_inconsistent_evidence_date"),
    ("also_change_result", "calculation_replay_failed"), ("wrong_data_kind", "data_kind_mismatch"),
])
def test_semantic_tampering_blocks_export(run_company, fault, error):
    run = copy.deepcopy(run_company)
    claim = run["claims"][0]
    match fault:
        case "value":
            claim["value"] = ".26"
        case "unit":
            claim["unit"] = "percentage_points"
        case "currency_scale":
            run["claims"][4]["unit"] = "亿元"
        case "type":
            run["claims"][4]["type"] = "calculated_metric"
        case "missing_ref":
            claim["evidence_ids"] = []
        case "fake_ref":
            claim["evidence_ids"] = ["E9999"]
        case "unrelated_ref":
            claim["evidence_ids"] = run["claims"][1]["evidence_ids"]
        case "missing_claim":
            run["claims"].pop(0)
        case "forecast_date":
            run["claims"][4]["period_end"] = "2026-12-31"
        case "future":
            source = next(row for row in run["evidence"] if row["id"] == claim["evidence_ids"][0])
            source["reference"]["available_at"] = "2025-04-03"
            resolve_pointer(run, source["pointer"])["available_at"] = "2025-04-03"
        case "also_change_result":
            claim["value"] = ".26"
            resolve_pointer(run, claim["result_pointer"])["value"] = ".26"
        case "wrong_data_kind":
            run["results"]["company"]["data_kind"] = "real"
    report, audit = review(run)
    assert report is None and audit["status"] == "blocked"
    assert error in {issue["code"] for issue in audit["errors"]}


@pytest.mark.parametrize(("text", "claims", "error"), [
    ("新增营收１２亿元", ["C0001"], "unverified_number_in_commentary"),
    ("上涨三成", ["C0001"], "unverified_number_in_commentary"),
    ("这是市场一致预期", ["C0005"], "unverified_assertion_in_commentary"),
    ("销售增长导致利润提升", ["C0001"], "unverified_assertion_in_commentary"),
    ("新增附件 [链接](https://example.com)", ["C0001"], "untrusted_markup_or_inline_reference"),
    ("需要核对订单", ["C9999"], "invalid_commentary_claim_reference"),
])
def test_commentary_requires_cited_qualitative_notes(run_company, text, claims, error):
    report, audit = review(run_company, {"notes": [{"kind": "mechanism", "text": text, "claim_ids": claims}]})
    assert report is None and error in {issue["code"] for issue in audit["errors"]}


def test_export_and_artifact_tamper_paths(run_company, tmp_path, capsys):
    source, output = tmp_path / "run.json", tmp_path / "report"
    altered = copy.deepcopy(run_company)
    altered["claims"][0]["value"] = "99"
    source.write_bytes(encode_json(altered))
    assert main(["report", "build", str(source), "--out", str(output)]) == 2
    assert json.loads(capsys.readouterr().out)["status"] == "blocked"
    assert not output.exists()
    audit_file = tmp_path / "failed-audit.json"
    assert main(["report", "audit", str(source), "--out", str(audit_file)]) == 2
    capsys.readouterr()
    assert json.loads(audit_file.read_bytes())["status"] == "blocked"
    source.write_bytes(encode_json(run_company))
    assert main(["report", "audit", str(source)]) == 2
    assert json.loads(capsys.readouterr().out)["status"] == "review_required"
    report, _ = review(run_company)
    write_bundle(report, output, checksum(encode_json(run_company)), None)
    edits = ("research_report.md", "chart_specs.json", "charts/chart-01.svg")
    for name in edits:
        item = output / name
        item.write_bytes(item.read_bytes().replace(b"25", b"26"))
    assert main(["report", "verify", str(output)]) == 2
    checks = json.loads(capsys.readouterr().out)["errors"]
    assert {row["file"] for row in checks} == set(edits)
    assert all(row["code"] == "artifact_hash_mismatch" for row in checks)


def test_mcp_reports_return_canonical_render_and_never_render_failed_audit(run_company):
    engine = Session(Sources(DataKind.TEST)).toolkit
    assert {"audit_report", "create_chart", "generate_report"} <= engine.tools.keys()
    chart = engine.call("create_chart", {"run": run_company})
    assert chart.result["status"] == "review_required" and len(chart.result["charts"]) == 3
    rendered = engine.call("generate_report", {"run": run_company, "format": "html"})
    assert rendered.result["status"] == "review_required" and rendered.result["content"].startswith("<!doctype html>")
    modified = copy.deepcopy(run_company)
    modified["claims"][0]["value"] = "1234"
    blocked = engine.call("generate_report", {"run": modified})
    assert blocked.result["status"] == "blocked" and blocked.result["content"] is None
    assert Session(Sources(DataKind.REAL)).toolkit.call("audit_report", {"run": run_company}).status == "permission_required"


def test_consistently_forged_archive_report_and_chart_are_blocked_by_original_snapshot(run_company, company_source, tmp_path):
    changed = copy.deepcopy(run_company)
    claim = changed["claims"][0]
    claim["value"] = ".26"
    resolve_pointer(changed, claim["result_pointer"])["value"] = ".26"
    evidence_id = claim["evidence_ids"][0]
    reference = next(row for row in changed["evidence"] if row["id"] == evidence_id)
    reference["reference"]["raw_value"] = "126"
    resolve_pointer(changed, reference["pointer"])["raw_value"] = "126"

    draft, audit = review(changed)
    assert audit["status"] == "review_required"
    assert audit["warnings"] == [{"code": "original_snapshot_unverified", "location": "/warehouse"}]
    directory = tmp_path / "coherent-fabrication"
    write_bundle(draft, directory, checksum(encode_json(changed)), None)
    assert "26%" in (directory / "research_report.md").read_text(encoding="utf-8")
    charts = json.loads((directory / "chart_specs.json").read_bytes())
    assert Decimal(charts[0]["points"][0]["displayed_value"]) == 26
    assert verify_bundle(directory)["report_status"] == "review_required"

    report, audited = review(changed, warehouse=company_source)
    assert report is None and audited["status"] == "blocked"
    assert "snapshot_value_or_scope_mismatch" in {issue["code"] for issue in audited["errors"]}
    assert {"code": "snapshot_value_or_scope_mismatch", "location": f"C0001/{evidence_id}"} in audited["errors"]
    clean = Session(Sources(DataKind.TEST, warehouse=company_source)).toolkit.call("audit_report", {"run": run_company})
    assert clean.result["status"] == "pass" and clean.result["coverage"]["snapshot_verified_claims"] == 11


def test_snapshot_recalculation_detects_a_forged_coefficient(run_company, company_source):
    changed = copy.deepcopy(run_company)
    claim = changed["claims"][0]
    claim["value"] = "1.5"
    resolve_pointer(changed, claim["result_pointer"])["value"] = "1.5"
    reference = next(row for row in changed["evidence"] if row["id"] == claim["evidence_ids"][0])
    reference["reference"]["coefficient"] = 2
    resolve_pointer(changed, reference["pointer"])["coefficient"] = 2
    assert review(changed)[1]["status"] == "review_required"
    report, audit = review(changed, warehouse=company_source)
    assert report is None and {"code": "snapshot_calculation_mismatch", "location": "C0001"} in audit["errors"]
