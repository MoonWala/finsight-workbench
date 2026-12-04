"""Replay the FinSight Skill's structured work and failure cases offline."""

import argparse
import json
from pathlib import Path

from finsight_core.agent.contracts import ResearchPlan, Sources
from finsight_core.agent.planning import plan_request
from finsight_core.agent.tools import ResearchError
from finsight_core.agent.workflow import run_research
from finsight_core.contracts import DataKind
from finsight_core.providers.file_provider import FileProvider
from finsight_core.reporting.bundle import build_report, encode_json
from finsight_core.reporting.contracts import Archive, Commentary
from finsight_core.warehouse import ingest_file


ROOT = Path(__file__).resolve().parents[1]
CASES = ROOT / "skills/finsight-research/evals/cases.json"


def assess(case, warehouse):
    kind = DataKind(case["data_kind"])
    mode = case["mode"]
    try:
        plan = (plan_request(case["prompt"], kind) if mode == "request" else
                ResearchPlan.model_validate_json((ROOT / "examples/phase6/valuation_plan.json").read_bytes()))
    except ResearchError as error:
        return "WAITING_FOR_USER", {"diagnostic": str(error)}
    run = run_research(plan, Sources(kind, warehouse if kind is DataKind.TEST else None))
    if mode == "tampered":
        run["claims"][0]["value"] = "999999"
        _, report = build_report(Archive.model_validate(run), Commentary())
        return report["status"], {"audit": report}
    checks = {
        "claims": bool(run["claims"]),
        "evidence": bool(run["evidence"]) and all(claim["evidence_ids"] for claim in run["claims"]),
        "no_claims": not run["claims"],
        "scope_gap": bool(run["missing"]),
        "invalid_dcf_cell": any(item["status"] == "invalid_wacc_growth" and item["equity_value"] is None
                                for item in run["results"].get("valuation", {}).get("sensitivity", [])),
    }
    return run["status"], {key: checks[key] for key in case["checks"]}


def verify(output: Path):
    output.mkdir(parents=True, exist_ok=True)
    warehouse = output / "isolated-test.duckdb"
    provider = FileProvider(ROOT / "examples/phase3/financials.csv", DataKind.TEST, "FinSight Skill synthetic evaluation")
    ingest_file(warehouse, provider)
    result = []
    for case in json.loads(CASES.read_bytes()):
        actual, detail = assess(case, warehouse)
        passed = case["expect"] == actual and all(detail.get(item) is True for item in case["checks"])
        result.append({"id": case["id"], "expected": case["expect"], "actual": actual, "passed": passed, "detail": detail})
    summary = {"type": "offline_tool_and_contract_replay", "passed": sum(item["passed"] for item in result), "cases": result}
    (output / "results.json").write_bytes(encode_json(summary))
    return summary


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    report = verify(parser.parse_args().output)
    print(json.dumps({key: report[key] for key in ("type", "passed")}))
    raise SystemExit(0 if report["passed"] == len(report["cases"]) else 1)
