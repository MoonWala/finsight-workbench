import json
from datetime import date
from decimal import Decimal
from fractions import Fraction
from pathlib import Path

import pytest
from pydantic import ValidationError

from finsight_core.cli import main
from finsight_core.forecasting.expectations import Batch, Compare, append, surprise
from finsight_core.forecasting.industry import IndustryForecast, project_industry
from finsight_core.forecasting.operations import OperatingCase, project_operations
from finsight_core.forecasting.series import Backtest, SeriesForecast, backtest, errors, predict
from finsight_core.forecasting.valuation import DCFCase, PeersCase, Scenarios, comparables, dcf, dcf_scenarios


ROOT = Path(__file__).parents[1]
EXAMPLES = ROOT / "examples" / "phase5"


def example(name):
    return json.loads((EXAMPLES / f"{name}.json").read_text(encoding="utf-8-sig"))


def test_rolling_backtest_and_vintage_cutoffs(capsys):
    data = example("backtest")
    report = backtest(Backtest.model_validate(data))
    assert report["comparable_folds"] == 3
    expected = {
        "naive": [120, 130, 140],
        "seasonal_naive": [110, 120, 130],
        "linear_trend": [130, 140, 150],
        "exponential_smoothing": [Decimal("112.5"), Decimal("121.25"), Decimal("130.625")],
    }
    for method, predictions in expected.items():
        rows = report["models"][method]
        assert [row["prediction"] for row in rows] == predictions
        assert all(item["evidence"]["available_on"] <= row["decision_on"] for row in rows for item in row["training"])
    baseline = report["scores"]["naive"]["comparable"]
    assert baseline["mae"] == baseline["rmse"] == 10
    assert float(baseline["wape"]) == pytest.approx(30 / 420)
    assert report["scores"]["linear_trend"]["comparable"] == {"count": 3, "mae": 0, "rmse": 0, "wape": 0}
    assert main(["forecast", "backtest", str(EXAMPLES / "backtest.json")]) == 0
    cli = json.loads(capsys.readouterr().out)
    assert len(cli["input_sha256"]) == 64
    assert "observations" not in cli["input"]["series"]
    assert all(value not in json.dumps(cli["result"]) for value in ("777", "888"))
    data.update(actual_vintage="latest_as_of", evaluation_as_of="2023-10-15")
    revised = backtest(Backtest.model_validate(data))
    assert revised["models"]["linear_trend"][0]["actual_value"] == 888
    assert revised["models"]["linear_trend"][0]["prediction"] == 130
    assert errors([{"prediction": Decimal(1), "actual_value": Decimal(0)}])["wape"] is None


def test_series_projection_and_horizon_boundary():
    sample = SeriesForecast.model_validate(example("series"))
    assert [row["prediction"] for row in predict(sample)["forecasts"]] == [130, 140]
    data = example("backtest")
    data["horizon"] = 2
    data["folds"] = [{"origin_period": "2023-03-31", "decision_on": "2023-05-07"}]
    with pytest.raises(ValidationError, match="first target"):
        Backtest.model_validate(data)


def test_linked_financial_statements_and_funding_gap():
    sample = example("operations")
    row, = project_operations(OperatingCase.model_validate(sample))["periods"]
    assert row["income_statement"]["net_income"] == Decimal("49.5")
    assert row["cash_flow"]["operating"] == Decimal("59.5")
    assert row["cash_flow"]["investing"] == -20
    assert row["cash_flow"]["financing"] == -5
    assert row["balance_sheet"]["cash"] == Decimal("64.5")
    assert row["balance_sheet"]["total_assets"] == Decimal("204.5")
    assert row["balance_sheet"]["balance_residual"] == 0
    assert row["valuation_inputs"]["fcff"] == Decimal("42.5")
    sample["years"][0]["capex_ratio"] = ".8"
    sample["years"].append({**sample["years"][0], "year": 2026})
    result = project_operations(OperatingCase.model_validate(sample))
    assert result["status"] == "financing_gap"
    assert result["stopped_after"] == 2025
    gap, = result["periods"]
    assert gap["balance_sheet"]["unfunded_financing_requirement"] == Decimal("75.5")
    assert gap["balance_sheet"]["debt"] == 45
    assert gap["balance_sheet"]["balance_residual"] == 0
    industry = project_industry(IndustryForecast.model_validate(example("industry")))
    assert [year["market_size"] for year in industry["periods"]] == [110, 130]


def test_dcf_manual_oracle_scenarios_and_invalid_grid():
    sample = example("dcf")
    result = dcf(DCFCase.model_validate(sample))
    explicit = sum(10 * Fraction(112, 110) ** t for t in range(1, 6))
    terminal_pv = 10 * Fraction(112, 110) ** 5 * Fraction(103, 7)
    assert float(result["enterprise_value"]) == pytest.approx(float(explicit + terminal_pv))
    assert float(result["equity_value"]) == pytest.approx(float(explicit + terminal_pv - 20))
    assert float(result["terminal_share"]) == pytest.approx(float(terminal_pv / (explicit + terminal_pv)))
    assert result["terminal_concentration"]
    invalid = [cell for cell in result["sensitivity"] if cell["status"] != "ok"]
    assert len(invalid) == 2 and all(cell["equity_value"] is None for cell in invalid)
    scenarios = dcf_scenarios(Scenarios.model_validate(example("scenarios")))["scenarios"]
    values = {row["scenario"]: row["equity_value"] for row in scenarios}
    assert values["low"] < values["base"] < values["high"]
    sample["wacc"] = sample["terminal_growth"]
    with pytest.raises(ValidationError, match="WACC"):
        DCFCase.model_validate(sample)


def test_dcf_operating_stub_respects_as_of_and_full_year_run_rate():
    operations = example("operations")
    operations["context"]["as_of"] = "2025-06-30"
    sample = example("dcf")
    sample["context"] = operations["context"]
    sample["source"] = {"method": "operations", "operating": operations}
    with pytest.raises(ValidationError, match="first_year_remaining_fcff"):
        DCFCase.model_validate(sample)
    sample["source"]["first_year_remaining_fcff"] = "20"
    result = dcf(DCFCase.model_validate(sample))
    assert result["cash_flows"] == (Decimal(20),)
    assert result["terminal_run_rate_fcff"] == Decimal("42.5")
    assert float(result["discount_years"][0]) == pytest.approx(184 / 365)


def test_peer_screen_qualifies_as_of_and_basis():
    result = comparables(PeersCase.model_validate(example("comparables")))
    assert result["median_multiple"] == 12
    assert result["equity_value"] == 144
    assert result["excluded"] == {
        "LOSS": "nonpositive_basis", "FUTURE": "unavailable_as_of", "FORWARD": "period_basis_mismatch",
    }


def test_immutable_expectation_versions_and_surprise(tmp_path):
    db = tmp_path / "expectations.duckdb"
    data = example("expectations")
    batch = Batch.model_validate(data)
    first = append(db, batch)
    assert first["inserted"] == 4
    assert append(db, batch) == {"record_keys": first["record_keys"], "inserted": 0}
    data["records"][0]["value"] = "999"
    with pytest.raises(ValueError, match="immutable"):
        append(db, Batch.model_validate(data))
    case = Compare.model_validate(example("surprise"))
    result = surprise(db, case)
    assert result["expected"] == 120
    assert result["difference"] == 20
    assert float(result["relative_surprise"]) == pytest.approx(1 / 6)
    assert len(result["post_release_versions"]) == 1
    assert surprise(db, case.model_copy(update={"as_of": date(2025, 3, 30)}))["status"] == "missing_actual"


def test_forecast_uses_existing_warehouse_and_source_lineage(tmp_path, capsys):
    db = str(tmp_path / "financials.duckdb")
    csv = str(ROOT / "examples" / "phase3" / "financials.csv")
    assert main(["warehouse", "--db", db, "ingest", csv, "--data-kind", "test", "--origin", "synthetic"]) == 0
    capsys.readouterr()
    common = ["forecast", "warehouse", "--db", db, "--entity", "A", "--metric", "revenue", "--origin", "2024-12-31"]
    assert main([*common, "--as-of", "2025-04-02"]) == 0
    report = json.loads(capsys.readouterr().out)
    forecast, = report["result"]["forecasts"]
    assert Decimal(forecast["prediction"]) == 125_000_000
    assert forecast["training"][0]["evidence"]["snapshot_id"]
    assert main([*common, "--as-of", "2025-03-31"]) == 0
    earlier = json.loads(capsys.readouterr().out)
    assert Decimal(earlier["result"]["forecasts"][0]["prediction"]) == 100_000_000
