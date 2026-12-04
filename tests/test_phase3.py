import json
from io import BytesIO, TextIOWrapper
from decimal import Decimal
from pathlib import Path

import pytest

from finsight_core.analysis.attribution import AttributionCase, attribute
from finsight_core.analysis.industry import MarketCase, market_size
from finsight_core.cli import main, _write_json
from finsight_core.contracts import DataKind
from finsight_core.providers.file_provider import FileProvider
from finsight_core.warehouse import ingest_file


EXAMPLES = Path(__file__).parents[1] / "examples" / "phase3"


def run_cli(capsys, *args):
    assert main(list(map(str, args))) == 0
    return json.loads(capsys.readouterr().out)


def metric(result, name):
    return next(item for item in result["metrics"] if item["metric_id"] == name)


@pytest.mark.parametrize("method,key,value", [
    ("top_down", "size", "40000"),
    ("bottom_up", "size", "3500"),
    ("tam_sam_som", "som", "10000"),
    ("logistic_diffusion", "size", "800"),
])
def test_market_hand_calculations(capsys, method, key, value):
    outcome = run_cli(capsys, "analysis", "market", EXAMPLES / f"market_{method}.json")
    assert Decimal(outcome["result"][key]) == Decimal(value)
    assert outcome["research_pack"]["id"] == "automotive"
    assert len(outcome["input_sha256"]) == 64
    if method == "bottom_up":
        assert outcome["result"]["coverage"] == "sample"
    if method == "logistic_diffusion":
        assert Decimal(outcome["result"]["penetration"]) == Decimal("0.4")
        assert outcome["result"]["status"] == "assumption_curve"


def test_market_scenarios_and_invalid_source_dates(capsys):
    path = EXAMPLES / "market_scenarios.json"
    result = run_cli(capsys, "analysis", "market", path)["result"]
    assert {name: Decimal(value) for name, value in result["scenarios"].items()} == {
        "low": 8_500_000_000, "base": 12_500_000_000, "high": 17_250_000_000,
    }
    invalid = json.loads(path.read_text(encoding="utf-8"))
    invalid["context"]["sources"][0]["available_on"] = "2025-05-01"
    with pytest.raises(ValueError, match="after the analysis cutoff"):
        MarketCase.model_validate(invalid)
    invalid["context"]["sources"][0]["available_on"] = "2025-04-01"
    invalid["model"]["scenarios"][0]["drivers"]["penetration"] = "1.2"
    with pytest.raises(ValueError, match="less than or equal to 1"):
        MarketCase.model_validate(invalid)


def test_supply_balance_and_sample_concentration(capsys):
    balance = run_cli(capsys, "analysis", "supply", EXAMPLES / "supply.json")["result"]
    assert [Decimal(balance[name]) for name in
            ("supply", "demand", "implied_closing_inventory", "reported_minus_implied")] == [130, 120, 57, -1]
    assert balance["status"] == "review"
    sample = run_cli(capsys, "analysis", "concentration", EXAMPLES / "concentration.json")["result"]
    assert [Decimal(sample[name]) for name in ("cr3", "cr5", "hhi_0_to_10000")] == [Decimal("0.9"), 1, 3000]
    assert sample["label"] == "样本企业收入集中度"


def test_regional_fx_and_profit_bridge(capsys):
    result = run_cli(capsys, "analysis", "attribution", EXAMPLES / "attribution.json")["result"]
    revenue, gross = result["revenue"], result["gross_profit"]
    assert [Decimal(revenue[key]) for key in ("baseline", "current", "change")] == [2000, 2220, 220]
    assert [Decimal(gross[key]) for key in ("baseline", "current", "change")] == [920, 1020, 100]
    assert Decimal(revenue["contributions"]["fx"]) == 160
    assert Decimal(gross["contributions"]["region_mix"]) == -40
    for bridge in (revenue, gross):
        assert sum(map(Decimal, bridge["contributions"].values())) + Decimal(bridge["rounding_adjustment"]) == Decimal(bridge["change"])


def test_interaction_and_product_mix():
    data = json.loads((EXAMPLES / "attribution.json").read_text(encoding="utf-8"))
    a = {"product": "A", "region": "X", "local_currency": "CNY", "volume": 10, "price": 20, "unit_cost": 12}
    b = {**a, "volume": 12, "price": 22, "unit_cost": 11}
    case = AttributionCase.model_validate({**data, "method": "volume_price_interaction", "baseline": [a], "current": [b]})
    result = attribute(case)
    assert result["revenue"]["contributions"] == {"volume": 40, "price": 20, "interaction": 4}
    assert result["gross_profit"]["contributions"] == {"volume": 16, "price": 20, "unit_cost": 10, "interaction": 6}
    base = [{**a, "volume": 50}, {**a, "product": "B", "volume": 50, "price": 40}]
    current = [{**base[0], "volume": 25}, {**base[1], "volume": 75}]
    mixed = attribute(AttributionCase.model_validate({**data, "baseline": base, "current": current}))
    assert mixed["revenue"]["contributions"]["product_mix"] == 500
    entry_exit = attribute(AttributionCase.model_validate({**data, "baseline": base[:1], "current": current[1:]}))
    assert entry_exit["revenue"]["contributions"] == {"entry": 3000, "exit": -1000}
    foreign = {**a, "local_currency": "USD"}
    with pytest.raises(ValueError, match="explicit FX rate"):
        AttributionCase.model_validate({**data, "baseline": [foreign], "current": [foreign]})


def test_json_output_is_valid_on_gbk_console():
    raw = BytesIO()
    stream = TextIOWrapper(raw, encoding="gbk")
    value = {"field": "应收账龄"}
    _write_json(value, stream=stream)
    stream.flush()
    assert raw.getvalue().isascii()
    assert json.loads(raw.getvalue()) == value


@pytest.fixture
def warehouse(tmp_path):
    db = tmp_path / "analysis.duckdb"
    result = ingest_file(db, FileProvider(EXAMPLES / "financials.csv", DataKind.TEST, "Phase 3 manual fixture"))
    return db, result["snapshot_id"]


def test_annual_metrics_and_peer_median(capsys, warehouse):
    db, snapshot = warehouse
    common = ("--db", db, "--entity", "A", "--end", "2024-12-31", "--as-of", "2025-04-30")
    result = run_cli(capsys, "analysis", "company", *common)
    assert result["replay_snapshot_ids"] == [snapshot]
    assert Decimal(result["financial_line_items"]["revenue"]["value"]) == 125_000_000
    expected = {
        "revenue_yoy": "0.25", "gross_margin": "0.40", "net_margin": "0.176", "roe_average": "0.20",
        "asset_turnover": "0.625", "roa_average": "0.110", "free_cash_flow": "14000000",
        "quick_ratio": "1.58333333333333333333333333333333333333333333333", "interest_coverage": "5",
    }
    assert len(result["metrics"]) == 39
    for name, value in expected.items():
        assert Decimal(metric(result, name)["value"]) == Decimal(value)
    assert metric(result, "revenue_cagr_3y")["status"] == "missing_comparable_period"
    assert {entry["period_end"] for entry in metric(result, "roe_average")["inputs"]} == {"2023-12-31", "2024-12-31"}
    peer = run_cli(capsys, "analysis", "peers", *common, "--peer", "B", "--peer", "C", "--peer", "FOREIGN",
                   "--profiles", EXAMPLES / "peer_profiles.json")
    row = next(item for item in peer["matrix"] if item["metric_id"] == "gross_margin")
    assert Decimal(row["peer_median"]) == Decimal("0.25")
    assert Decimal(row["difference_to_median"]) == Decimal("0.15")
    assert row["peer_count"] == 2 and peer["excluded"]["FOREIGN"] == "currency_or_data_kind_mismatch"
    assert not peer["comparability"]["profiles"]["C"]["dimensions"]["geography"]["matches"]


def test_reported_ytd_quarter_and_ttm_use_correct_flow_and_availability(warehouse, capsys):
    db, _ = warehouse
    base = ("analysis", "company", "--db", db, "--entity", "A")
    q3 = run_cli(capsys, *base, "--period", "quarterly", "--end", "2024-09-30", "--as-of", "2024-11-01")
    assert Decimal(metric(q3, "gross_profit")["value"]) == 14_000_000
    assert q3["construction"] == "derived_from_cumulative"
    assert q3["period_start"] == "2024-07-01"
    assert {ref["coefficient"] for ref in metric(q3, "gross_profit")["inputs"]} == {1, -1}
    revised = run_cli(capsys, *base, "--period", "quarterly", "--end", "2024-09-30", "--as-of", "2025-03-05")
    assert Decimal(metric(revised, "gross_profit")["value"]) == 15_000_000
    ytd = run_cli(capsys, *base, "--period", "ytd", "--end", "2024-09-30", "--as-of", "2024-11-01")
    assert Decimal(metric(ytd, "gross_profit")["value"]) == 35_000_000
    assert ytd["period_start"] == "2024-01-01"
    ttm = run_cli(capsys, *base, "--period", "ttm", "--end", "2024-12-31", "--as-of", "2025-04-30")
    assert ttm["construction"] == "four_contiguous_quarters"
    assert Decimal(metric(ttm, "gross_profit")["value"]) == 50_000_000
    assert main(list(map(str, (*base, "--period", "ttm", "--end", "2024-09-30", "--as-of", "2024-11-01")))) == 2
    assert json.loads(capsys.readouterr().out)["status"] == "data_insufficient"
