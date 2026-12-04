from calendar import monthrange
from datetime import date
from decimal import localcontext

from finsight_core.analysis.company import _calculate, period_views
from finsight_core.anomalies.contracts import Frame, Point, Reference, ScreeningCase, TimeSeriesTest, month_index
from finsight_core.governance import FINANCIAL_FIELDS
from finsight_core.warehouse import WarehouseProvider, snapshot_audit


BLOCKING_AUDIT_CODES = {"balance_mismatch", "asset_components_mismatch", "period_duration_review"}


def _point(name, value, unit, inputs, issues):
    refs = {}
    flags = set()
    for ref in inputs:
        key = ref["snapshot_id"], ref["locator"]
        refs[key] = Reference(
            source_id=ref["source_id"], locator=ref["locator"], snapshot_id=ref["snapshot_id"],
            available_on=date.fromisoformat(ref["available_at"]),
        )
        flags.update(issues.get(key, ()))
    return Point(metric=name, unit=unit, value=value, evidence=tuple(refs.values()), quality_flags=tuple(sorted(flags)))


def warehouse_case(provider: WarehouseProvider, entity: str, industry: str, target: date, as_of: date,
                   period_kind: str, consolidation: str, rule_ids: tuple | None,
                   time_series: tuple[TimeSeriesTest, ...], history: int) -> ScreeningCase:
    frequency = "annual" if period_kind == "annual" else "quarterly"
    step = 12 if frequency == "annual" else 3
    boundary = max(1, target.year - (history * step + 11) // 12 - 5)
    records = provider.select_financials(entity, date(boundary, 1, 1), target, as_of, consolidation=consolidation)
    periods = period_views(records)
    candidates = {}
    for (kind, _, end), view in periods.items():
        gap = month_index(target) - month_index(end)
        if kind != period_kind or gap < 0 or gap >= history * step or gap % step:
            continue
        if end.day != monthrange(end.year, end.month)[1]:
            continue
        if end in candidates:
            raise ValueError(f"multiple comparable financial periods end on {end}")
        candidates[end] = view
    if target not in candidates:
        raise ValueError("no financial observation for the selected period and cutoff")

    issues = {}
    for snapshot_id in {item.snapshot_id for item in records}:
        report = snapshot_audit(provider.path, snapshot_id)
        for issue in report.get("issues", []):
            if issue["code"] in BLOCKING_AUDIT_CODES:
                issues.setdefault((snapshot_id, issue["locator"]), []).append(issue["code"])
    frames = []
    with localcontext() as context:
        context.prec = 48
        for end, view in sorted(candidates.items()):
            currency_unit = f"currency_unit:{view.currency}"
            points = []
            for name in FINANCIAL_FIELDS:
                item = view.amount(name)
                points.append(_point(name, item.value, currency_unit, item.sources, issues))
            for metric in _calculate(view, periods, records):
                points.append(_point(metric["metric_id"], metric["value"],
                                     currency_unit if metric["unit"] == "currency_unit" else metric["unit"],
                                     metric["inputs"], issues))
            frames.append(Frame(period_end=end, points=tuple(points)))
    return ScreeningCase(
        entity_id=entity, industry=industry, scope=f"{consolidation}:{period_kind}", target_period=target,
        frequency=frequency, as_of=as_of, data_kind=candidates[target].closing.observation.source.data_kind,
        frames=tuple(frames), rule_ids=rule_ids, time_series=time_series,
    )
