from calendar import monthrange
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal, localcontext

from finsight_core.governance import FINANCIAL_FIELDS, normalize_amount
from finsight_core.metrics import _previous_year
from finsight_core.registry import default_registry
from finsight_core.warehouse import StoredObservation, WarehouseProvider


BALANCES = frozenset({
    "total_assets", "total_liabilities", "total_equity", "current_assets", "non_current_assets",
    "inventory", "receivables", "payables", "current_liabilities", "cash_and_equivalents", "debt_interest_bearing",
    "short_term_debt", "goodwill", "credit_loss_allowance", "inventory_impairment", "invested_capital",
})
BASE_CALCULATIONS = {
    "revenue_yoy": ("yoy", ("revenue",)),
    "gross_margin": ("difference_ratio", ("revenue", "operating_cost", "revenue")),
    "debt_asset_ratio": ("ratio", ("total_liabilities", "total_assets")),
    "operating_cash_flow_to_net_profit": ("ratio", ("operating_cash_flow", "net_profit")),
}


@dataclass(frozen=True)
class Input:
    value: Decimal | None
    sources: tuple[dict, ...] = ()
    issue: str | None = None


def _amount(item: StoredObservation, field: str, coefficient: int = 1) -> Input:
    row = item.observation.financial
    raw = getattr(row, field)
    normalized = normalize_amount(raw, row.unit)
    evidence = {
        "field": field, "raw_value": raw, "unit": row.unit, "currency": row.currency,
        "source_id": item.observation.source.source_id, "locator": item.observation.locator,
        "snapshot_id": item.snapshot_id, "period_start": row.period_start.isoformat(),
        "period_end": row.period_end.isoformat(), "period_type": row.period_type,
        "published_at": row.published_at.isoformat(), "available_at": row.available_at.isoformat(),
        "retrieved_at": item.retrieved_at.isoformat(), "revision_id": row.revision_id,
        "coefficient": coefficient,
    }
    return Input(normalized * coefficient if normalized is not None else None, (evidence,))


@dataclass(frozen=True)
class Period:
    start: date
    end: date
    kind: str
    closing: StoredObservation
    flows: tuple[tuple[StoredObservation, int], ...]
    construction: str

    @property
    def currency(self) -> str:
        return self.closing.observation.financial.currency

    def amount(self, field: str) -> Input:
        if field in BALANCES:
            return _amount(self.closing, field)
        terms = [_amount(item, field, coefficient) for item, coefficient in self.flows]
        return Input(
            sum((term.value for term in terms), Decimal(0)) if all(term.value is not None for term in terms) else None,
            tuple(source for term in terms for source in term.sources),
        )


def _quarter_start(end: date) -> date:
    return date(end.year, ((end.month - 1) // 3) * 3 + 1, 1)


def _quarter_end(end: date) -> bool:
    return end.month % 3 == 0 and end.day == monthrange(end.year, end.month)[1]


def _merge_flows(quarters: list[Period]) -> tuple[tuple[StoredObservation, int], ...]:
    coefficients = {}
    for quarter in quarters:
        for item, value in quarter.flows:
            key = item.snapshot_id, item.observation.locator
            _, coefficient = coefficients.get(key, (item, 0))
            coefficients[key] = (item, coefficient + value)
    return tuple((item, coefficient) for item, coefficient in coefficients.values() if coefficient)


def period_views(records: tuple[StoredObservation, ...]) -> dict[tuple, Period]:
    result = {}
    cumulative = {}
    for item in records:
        row = item.observation.financial
        period = Period(row.period_start, row.period_end, row.period_type, item, ((item, 1),), "reported")
        result[row.period_type, row.period_start, row.period_end] = period
        if (row.period_start == date(row.period_end.year, 1, 1) and _quarter_end(row.period_end)
                and (row.period_type == "ytd" or (row.period_type == "annual" and row.period_end.month == 12))):
            known = cumulative.get(row.period_end)
            if known is None or row.period_type == "annual":
                cumulative[row.period_end] = period

    for end, current in sorted(cumulative.items()):
        start = _quarter_start(end)
        if start.month == 1:
            terms = current.flows
        else:
            previous = cumulative.get(start - timedelta(days=1))
            if previous is None or previous.currency != current.currency:
                continue
            terms = (*current.flows, (previous.closing, -1))
        result.setdefault(("quarterly", start, end), Period(
            start, end, "quarterly", current.closing, terms, "derived_from_cumulative",
        ))

    quarters = {
        end: view for (kind, start, end), view in result.items()
        if kind == "quarterly" and _quarter_end(end) and start == _quarter_start(end)
    }
    for end, current in quarters.items():
        series = [current]
        for _ in range(3):
            if series[-1].start == date.min:
                break
            earlier = quarters.get(series[-1].start - timedelta(days=1))
            if earlier is None or earlier.currency != current.currency:
                break
            series.append(earlier)
        if len(series) == 4:
            series.reverse()
            start = series[0].start
            result["ttm", start, end] = Period(
                start, end, "ttm", current.closing, _merge_flows(series), "four_contiguous_quarters",
            )
    return result


def _opening_average(period: Period, records: tuple[StoredObservation, ...], field: str) -> Input:
    last = period.amount(field)
    if period.start == date.min:
        return Input(None, last.sources, "missing_opening_balance")
    endpoint = period.start - timedelta(days=1)
    available = [
        item for item in records
        if item.observation.financial.period_end == endpoint and item.observation.financial.currency == period.currency
        and getattr(item.observation.financial, field) is not None
    ]
    if not available:
        return Input(None, last.sources, "missing_opening_balance")
    latest = max(item.observation.financial.available_at for item in available)
    amounts = [_amount(item, field) for item in available if item.observation.financial.available_at == latest]
    if len({amount.value for amount in amounts}) > 1:
        return Input(None, last.sources + tuple(source for amount in amounts for source in amount.sources),
                     "conflicting_opening_balance")
    first = amounts[0]
    value = (first.value + last.value) / 2 if last.value is not None else None
    return Input(value, first.sources + last.sources)


def _prior(period: Period, periods: dict, field: str, years: int) -> Input:
    if period.start.year <= years:
        return Input(None, issue="missing_comparable_period")
    start, end = period.start, period.end
    for _ in range(years):
        start, end = _previous_year(start), _previous_year(end)
    previous = periods.get((period.kind, start, end))
    if previous is None:
        return Input(None, issue="missing_comparable_period")
    amount = previous.amount(field)
    if previous.currency != period.currency:
        return Input(None, amount.sources, "currency_mismatch")
    return amount


def _ratio(numerator: Decimal, denominator: Decimal) -> tuple[Decimal | None, str]:
    if denominator == 0:
        return None, "zero_denominator"
    if denominator < 0:
        return None, "negative_denominator"
    return numerator / denominator, "ok"


def _metric_value(operation: str, values: list[Decimal], days: int) -> tuple[Decimal | None, str]:
    match operation:
        case "sum":
            return values[0] + values[1], "ok"
        case "difference":
            return values[0] - values[1], "ok"
        case "difference_ratio":
            return _ratio(values[0] - values[1], values[2])
        case "ratio" | "average_ratio" | "average_to_average":
            return _ratio(*values)
        case "average_days":
            return _ratio(values[0] * days, values[1])
        case "yoy" | "cagr3":
            if operation == "cagr3" and values[0] < 0:
                return None, "negative_current_value"
            ratio, status = _ratio(*values)
            if ratio is None:
                return None, status
            return ((ratio ** (Decimal(1) / 3) if operation == "cagr3" else ratio) - 1), status
    raise ValueError(f"unsupported metric calculator: {operation}")


def _calculate(view: Period, periods: dict, records: tuple[StoredObservation, ...]) -> list[dict]:
    output = []
    days = (view.end - view.start).days + 1
    with localcontext() as context:
        context.prec = 48
        for definition in default_registry().metrics:
            if definition.version != "1.0.0":
                continue
            spec = BASE_CALCULATIONS.get(definition.metric_id)
            if spec is None:
                if definition.calculator is None:
                    continue
                spec = definition.calculator, definition.input_metrics
            operation, fields = spec
            inputs = []
            for index, field in enumerate(fields):
                should_average = (operation == "average_to_average" or
                                  (operation == "average_ratio" and index == 1) or
                                  (operation == "average_days" and index == 0))
                inputs.append(_opening_average(view, records, field) if should_average else view.amount(field))
            if operation in ("yoy", "cagr3"):
                inputs.append(_prior(view, periods, fields[0], 1 if operation == "yoy" else 3))
            issue = next((item.issue for item in inputs if item.issue), None)
            value = None
            if issue is None:
                if any(item.value is None for item in inputs):
                    issue = "missing_input"
                else:
                    value, issue = _metric_value(operation, [item.value for item in inputs], days)
            unique_sources = {}
            for item in inputs:
                for source in item.sources:
                    key = source["snapshot_id"], source["locator"], source["field"], source["coefficient"]
                    unique_sources[key] = source
            output.append({
                "metric_id": definition.metric_id, "definition_version": definition.version,
                "formula": definition.formula, "unit": definition.unit,
                "value": value, "status": issue, "inputs": list(unique_sources.values()),
            })
    return output


def analyze_company(provider: WarehouseProvider, entity_id: str, end: date, as_of: date,
                    period_type: str, consolidation: str, start: date | None = None) -> dict:
    if end > as_of or (start is not None and start > end):
        raise ValueError("company periods must be ordered and end on or before the cutoff")
    earliest = date(max(1, end.year - 5), 1, 1)
    records = provider.select_financials(entity_id, earliest, end, as_of, consolidation=consolidation)
    views = period_views(records)
    matches = [view for (kind, beginning, finish), view in views.items()
               if kind == period_type and finish == end and (start is None or start == beginning)]
    if len(matches) > 1:
        raise ValueError("multiple periods share this end date; specify --start")
    result = {"entity_id": entity_id, "period_type": period_type, "period_end": end.isoformat(),
              "as_of": as_of.isoformat(), "consolidation": consolidation}
    if not matches:
        return {**result, "status": "data_insufficient", "metrics": []}
    view = matches[0]
    metrics = _calculate(view, views, records)
    with localcontext() as context:
        context.prec = 48
        inputs = {field: view.amount(field) for field in FINANCIAL_FIELDS}
    line_items = {
        field: {"value": item.value, "unit": "currency_unit", "inputs": item.sources}
        for field, item in inputs.items() if item.value is not None
    }
    indexed = {item["metric_id"]: item["value"] for item in metrics}
    dupont_ids = ("net_margin", "asset_turnover", "equity_multiplier", "roe_average")
    references = {source["snapshot_id"] for metric in metrics for source in metric["inputs"]}
    references.update(source["snapshot_id"] for row in line_items.values() for source in row["inputs"])
    return {
        **result, "status": "ok", "period_start": view.start.isoformat(), "currency": view.currency,
        "data_kind": view.closing.observation.source.data_kind.value, "construction": view.construction,
        "period_days": (view.end - view.start).days + 1, "metrics": metrics,
        "financial_line_items": line_items,
        "dupont": {key: indexed[key] for key in dupont_ids},
        "replay_snapshot_ids": sorted(references),
    }
