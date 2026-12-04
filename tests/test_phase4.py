import csv
import json
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

from finsight_core.anomalies.contracts import ReviewInput, ScreeningCase
from finsight_core.anomalies.engine import screen
from finsight_core.anomalies.rules import rulebook
from finsight_core.anomalies.statistics import outlier
from finsight_core.anomalies.workflow import report_id, review_event, save_run
from finsight_core.cli import main
from finsight_core.contracts import DataKind
from finsight_core.providers.file_provider import FileProvider
from finsight_core.warehouse import ingest_file
from scripts.verify_phase4 import benchmark, build_case


ROOT = Path(__file__).parents[1]
EXAMPLE = ROOT / "examples" / "phase4" / "screen.json"


def test_injected_and_control_benchmark():
    result = benchmark()
    assert result["cases"] == 160
    assert result["counts"] == {"tp": 128, "fp": 0, "fn": 0, "tn": 960, "abstained": 32}
    assert len(rulebook()) == 30


def test_future_and_invalid_data_do_not_emit_fundamental_signals():
    case = build_case("time_spike", 1).model_dump(mode="json")
    case["frames"][-1]["points"][0]["evidence"][0]["available_on"] = "2025-03-01"
    case["expectations"][0]["evidence"]["available_on"] = "2025-03-01"
    case["expectations"][0]["first_actual_release"] = "2025-03-02"
    report = screen(ScreeningCase.model_validate(case))
    assert not report["events"]
    assert report["quality_issues"][0]["reason"] == "unavailable_as_of"
    forecast = next(item for item in report["diagnostics"] if item["type"] == "forecast_surprise")
    assert forecast["reason"] == "expectation_unavailable_as_of"
    assert forecast["frozen_expectation"] is None


def test_same_season_baseline_and_zero_mad_handling():
    case = build_case("normal", 0).model_dump(mode="json")
    case["frames"] = [
        {"period_end": day, "points": [{"metric": "stock", "unit": "days", "value": amount,
                                        "evidence": [{"source_id": "test", "locator": day,
                                                      "available_on": day}]}]}
        for day, amount in (("2022-01-31", 100), ("2023-01-31", 99), ("2024-01-31", 101),
                            ("2024-10-31", 75), ("2024-11-30", 75), ("2024-12-31", 76), ("2025-01-31", 102))
    ]
    case.update(rule_ids=[], peer_tests=[], expectations=[], value_dimensions=[],
                time_series=[{"metric": "stock", "window": 3, "min_history": 3, "min_movement": "5", "seasonal": True}])
    report = screen(ScreeningCase.model_validate(case))
    assert not report["events"]
    assert report["diagnostics"][0]["details"]["median"] == 100
    case["time_series"][0]["seasonal"] = False
    assert screen(ScreeningCase.model_validate(case))["events"][0]["type"] == "time_series"
    assert outlier(Decimal(4), list(map(Decimal, [0, 0, 0, 0, 2, 3])),
                   Decimal("3.5"), Decimal(1))["scale_method"] == "iqr"
    assert not outlier(Decimal(104), [Decimal(100)] * 8, Decimal("3.5"), Decimal(5))["triggered"]


def test_cross_section_filters_and_partial_value_coverage():
    case = build_case("peer_outlier", 3).model_dump(mode="json")
    case["peer_tests"][0]["peers"][-1]["cohort"] = "incomparable"
    report = screen(ScreeningCase.model_validate(case))
    assert not report["events"]
    assert report["value_screen"]["status"] == "insufficient_coverage"
    assert report["value_screen"]["peer_relative_score"] is None
    probe = next(item for item in report["diagnostics"] if item["type"] == "peer_cross_section")
    assert probe["excluded_peers"] == {"P5": "cohort_or_period_mismatch"}


def test_consecutive_rule_requires_adjacent_periods_and_proper_data():
    case = build_case("normal", 0).model_dump(mode="json")
    case.update(rule_ids=["FIN002"], peer_tests=[], time_series=[], expectations=[], value_dimensions=[])
    current = case["frames"][-1]
    comparison = case["frames"][1]
    for frame, amount in ((current, "160"), (comparison, "100")):
        frame["points"].append({"metric": "receivables", "unit": "currency_unit:CNY", "value": amount,
                                "evidence": [frame["points"][1]["evidence"][0]]})
    result = screen(ScreeningCase.model_validate(case))
    assert not result["events"]
    assert result["diagnostics"][0]["status"] == "insufficient_data"


def test_frozen_zero_expectation_uses_absolute_threshold():
    case = build_case("normal", 0).model_dump(mode="json")
    case["expectations"][0]["expected"] = "0"
    report = screen(ScreeningCase.model_validate(case))
    event = next(item for item in report["events"] if item["type"] == "forecast_surprise")
    assert event["details"]["relative_surprise"] is None
    assert event["details"]["comparison_mode"] == "absolute"
    case["expectations"][0]["issued_on"] = "2025-02-04"
    with pytest.raises(ValueError, match="before initial actual release"):
        ScreeningCase.model_validate(case)


def test_competing_hypotheses_keep_support_counterevidence_and_missing():
    report = screen(ScreeningCase.model_validate_json(EXAMPLE.read_text(encoding="utf-8")))
    event = report["events"][0]
    first = {
        "question_id": "H1", "assessment": "supports", "finding": "合成账龄表显示账期延长",
        "addresses": "应收账龄", "evidence": {"source_id": "test", "locator": "p.1", "available_on": "2025-05-01"},
    }
    other = {**first, "assessment": "contradicts", "finding": "期后回款记录显示回款恢复",
             "addresses": "回款记录", "evidence": {**first["evidence"], "locator": "p.2"}}
    result = review_event(report, ReviewInput(event_id=event["event_id"], reviewed_as_of=date(2025, 5, 2),
                                              data_kind=DataKind.TEST, findings=(first, other)))
    hypothesis = result["hypotheses"][0]
    assert hypothesis["status"] == "mixed_evidence"
    assert hypothesis["missing_checks"] == ["信用政策"]
    assert result["hypotheses"][1]["status"] == "needs_verification"
    assert not event["hypotheses"][0]["supporting_evidence"]
    assert result["screening_report_id"] == report_id({**report, "run_id": "envelope"})
    with pytest.raises(ValueError, match="after review cutoff"):
        review_event(report, ReviewInput(event_id=event["event_id"], reviewed_as_of=date(2025, 4, 30),
                                         data_kind=DataKind.TEST, findings=(first,)))


def test_warehouse_adapter_and_cli_persist_source_evidence(tmp_path, capsys):
    source = ROOT / "examples" / "phase3" / "financials.csv"
    output = tmp_path / "finance.csv"
    with source.open() as handle:
        reader = csv.DictReader(handle)
        rows = list(reader)
    for row in rows:
        if row["entity_id"] == "A" and row["period_type"] == "annual" and row["period_end"] == "2024-12-31":
            row["operating_cash_flow"] = "10"
    with output.open("w", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=reader.fieldnames)
        writer.writeheader()
        writer.writerows(rows)
    db = tmp_path / "signals.duckdb"
    result = ingest_file(db, FileProvider(output, DataKind.TEST, "Phase 4 injected cash flow"))
    args = ["anomalies", "warehouse", "--db", str(db), "--entity", "A", "--industry", "automotive", "--period",
            "annual", "--end", "2024-12-31", "--as-of", "2025-04-30", "--rule", "FIN001", "--save"]
    assert main(args) == 0
    report = json.loads(capsys.readouterr().out)
    assert report["events"][0]["code"] == "FIN001"
    assert report["replay_snapshot_ids"] == [result["snapshot_id"]]
    assert {ref["snapshot_id"] for point in report["events"][0]["evidence"] for ref in point["references"]} == {
        result["snapshot_id"],
    }
    assert main(["anomalies", "get", "--db", str(db), report["run_id"]]) == 0
    assert json.loads(capsys.readouterr().out) == report
    assert save_run(db, report) == report["run_id"]
    with pytest.raises(ValueError, match="reserved for test"):
        save_run(db, {**report, "data_kind": "real"})
