"""Reproduce the labeled Phase 4 injection and negative-control benchmark."""

import json
from calendar import monthrange
from collections import Counter
from datetime import date, timedelta
from decimal import Decimal
from random import Random

from finsight_core.anomalies.contracts import ScreeningCase
from finsight_core.anomalies.engine import screen


TARGET = date(2025, 1, 31)
CUTOFF = date(2025, 2, 20)
TYPES = {
    ("rule", "FIN001"), ("time_series", "inventory_days"), ("structural_change", "inventory_days"),
    ("peer_cross_section", "net_margin"), ("forecast_surprise", "operating_profit"),
    ("rule", "IND002"), ("rule", "VAL002"),
}
SCENARIOS = {
    "normal": set(),
    "time_spike": {("time_series", "inventory_days")},
    "level_shift": {("structural_change", "inventory_days"), ("time_series", "inventory_days")},
    "divergence": {("rule", "FIN001")},
    "industry_pressure": {("rule", "IND002")},
    "valuation_drift": {("rule", "VAL002")},
    "peer_outlier": {("peer_cross_section", "net_margin")},
    "surprise": {("forecast_surprise", "operating_profit")},
    "flagged_data": set(),
    "small_change": set(),
}


def _point(metric, value, unit, period, *, source="synthetic-panel", quality_flags=()):
    return {
        "metric": metric, "unit": unit, "value": str(value),
        "evidence": [{"source_id": source, "locator": metric, "available_on": period + timedelta(days=3)}],
        "quality_flags": quality_flags,
    }


def build_case(scenario: str, seed: int) -> ScreeningCase:
    rng = Random(seed)
    frames = []
    for offset in range(13, -1, -1):
        serial = TARGET.year * 12 + TARGET.month - 1 - offset
        year, month = divmod(serial, 12)
        month += 1
        period = date(year, month, monthrange(year, month)[1])
        days = 100 + rng.randint(-2, 2)
        flags = ()
        if offset == 0 and scenario in ("time_spike", "flagged_data"):
            days = 122 if seed % 2 else 78
            flags = ("corrupted_extraction",) if scenario == "flagged_data" else ()
        if scenario == "level_shift" and offset < 3:
            days = 118 if seed % 2 else 82
        if scenario == "small_change":
            days = 105 if offset == 0 else 100
        revenue = 130 if scenario == "divergence" and offset == 0 else 100
        cfo = 28 if scenario == "divergence" and offset == 0 else 40
        net_margin = ".21" if scenario == "peer_outlier" and offset == 0 else ".10"
        operating_profit = 131 if scenario == "surprise" and offset == 0 else 101
        price = 80 if scenario == "industry_pressure" and offset < 2 else 100
        inventory = 244 if scenario == "industry_pressure" and offset < 2 else 200
        pe = 25 if scenario == "valuation_drift" and offset == 0 else 20
        forward = 80 if scenario == "valuation_drift" and offset == 0 else 100
        frames.append({"period_end": period, "points": [
            _point("inventory_days", days, "days", period, quality_flags=flags),
            _point("revenue", revenue, "currency_unit:CNY", period),
            _point("operating_cash_flow", cfo, "currency_unit:CNY", period),
            _point("net_margin", net_margin, "ratio", period),
            _point("operating_profit", operating_profit, "currency_unit:CNY", period),
            _point("unit_price", price, "CNY/item", period),
            _point("inventory", inventory, "item", period),
            _point("pe_ttm", pe, "ratio", period),
            _point("forward_earnings", forward, "currency_unit:CNY", period),
        ]})
    peer_values = (".08", ".09", ".10", ".11", ".12")
    peers = [{"entity_id": f"P{i}", "cohort": "sample", "period_end": TARGET,
              "point": _point("net_margin", value, "ratio", TARGET, source=f"synthetic-P{i}")}
             for i, value in enumerate(peer_values, start=1)]
    return ScreeningCase.model_validate({
        "entity_id": f"TEST-{seed}", "industry": "汽车", "scope": "labeled synthetic panel",
        "data_kind": "test", "frequency": "monthly", "target_period": TARGET, "as_of": CUTOFF,
        "frames": frames, "rule_ids": ["FIN001", "IND002", "VAL002"],
        "time_series": [{"metric": "inventory_days", "min_movement": 8, "window": 12,
                         "min_history": 6, "cusum_span": 3}],
        "peer_tests": [{"metric": "net_margin", "cohort": "sample", "peers": peers, "min_movement": ".04"}],
        "expectations": [{"metric": "operating_profit", "unit": "currency_unit:CNY", "expected": 100,
                          "issued_on": "2025-01-20", "first_actual_release": "2025-02-03", "min_movement": 5,
                          "evidence": {"source_id": "synthetic-frozen-plan", "locator": "2025-01",
                                       "available_on": "2025-01-20"}}],
        "value_dimensions": [{"name": "盈利能力", "metric": "net_margin", "weight": 1, "direction": "higher"}],
    })


def benchmark() -> dict:
    breakdown = {}
    all_counts = Counter()
    for scenario, truth in SCENARIOS.items():
        counts = Counter()
        for seed in range(16):
            report = screen(build_case(scenario, seed))
            found = {(event["type"], event["code"]) for event in report["events"]}
            evaluated = {(item["type"], item["code"]) for item in report["diagnostics"]
                         if item["status"] in ("triggered", "clear")}
            counts.update({
                "tp": len(found & truth), "fp": len(found - truth), "fn": len(truth - found),
                "tn": len((evaluated & TYPES) - truth - found), "abstained": len(TYPES - evaluated),
            })
        breakdown[scenario] = dict(counts)
        all_counts.update(counts)
    tp, fp, fn, tn = (all_counts[key] for key in ("tp", "fp", "fn", "tn"))
    return {
        "data_kind": "test", "cases": len(SCENARIOS) * 16, "counts": dict(all_counts),
        "recall": str(Decimal(tp) / (tp + fn)), "precision": str(Decimal(tp) / (tp + fp)),
        "false_positive_rate": str(Decimal(fp) / (fp + tn)), "breakdown": breakdown,
    }


if __name__ == "__main__":
    result = benchmark()
    print(json.dumps(result, indent=2))
    if result["counts"]["fn"] or result["counts"]["fp"]:
        raise SystemExit(1)
