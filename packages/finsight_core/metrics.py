from calendar import monthrange
from datetime import date
from decimal import Decimal, localcontext

from finsight_core.contracts import Observation, UNIT_SCALE
from finsight_core.registry import default_registry


def _previous_year(value: date) -> date:
    year, month = value.year - 1, value.month
    days = monthrange(year, month)[1]
    end_of_month = value.day == monthrange(value.year, month)[1]
    return date(year, month, days if end_of_month else min(value.day, days))


def _result(metric_id: str, numerator, denominator, sources, issue=None, offset=0):
    definition = default_registry().get(metric_id, "1.0.0")
    value = None
    if issue is None:
        if numerator is None or denominator is None:
            issue = "missing_input"
        elif denominator == 0:
            issue = "zero_denominator"
        elif denominator < 0:
            issue = "negative_denominator"
        else:
            value = numerator / denominator + offset
    return {
        "metric_id": metric_id,
        "definition_version": definition.version,
        "formula": definition.formula,
        "unit": definition.unit,
        "value": str(value) if value is not None else None,
        "status": issue or "ok",
        "inputs": [
            {
                "field": field,
                "raw_value": str(raw) if (raw := getattr(item.financial, field)) is not None else None,
                "currency": item.financial.currency,
                "unit": item.financial.unit,
                "source_id": item.source.source_id,
                "locator": item.locator,
                "period_end": item.financial.period_end.isoformat(),
                "published_at": item.financial.published_at.isoformat(),
                "available_at": item.financial.available_at.isoformat(),
                "revision_id": item.financial.revision_id,
            }
            for item, field in sources
        ],
    }


def calculate_metrics(observations: tuple[Observation, ...]) -> list[dict]:
    by_period = {item.period_key: item for item in observations}
    result = []
    with localcontext() as context:
        context.prec = 34
        for current in observations:
            row = current.financial
            prior = None
            if row.period_start.year > 1:
                prior = by_period.get((
                    row.entity_id, _previous_year(row.period_start), _previous_year(row.period_end),
                    row.period_type, row.consolidation,
                ))
            yoy_inputs = [(current, "revenue")]
            prior_revenue = None
            issue = "missing_comparable_period"
            if prior is not None:
                yoy_inputs.append((prior, "revenue"))
                previous = prior.financial
                issue = None if row.currency == previous.currency else "currency_mismatch"
                if previous.revenue is not None:
                    prior_revenue = previous.revenue * UNIT_SCALE[previous.unit]
            comparable_revenue = row.revenue * UNIT_SCALE[row.unit] if row.revenue is not None else None
            gross_profit: Decimal | None = None
            if row.revenue is not None and row.operating_cost is not None:
                gross_profit = row.revenue - row.operating_cost
            result.append({
                "entity_id": row.entity_id,
                "period_start": row.period_start.isoformat(),
                "period_end": row.period_end.isoformat(),
                "period_type": row.period_type,
                "consolidation": row.consolidation,
                "metrics": [
                    _result("revenue_yoy", comparable_revenue, prior_revenue, yoy_inputs, issue, -1),
                    _result("gross_margin", gross_profit, row.revenue,
                            [(current, "revenue"), (current, "operating_cost")]),
                    _result("debt_asset_ratio", row.total_liabilities, row.total_assets,
                            [(current, "total_liabilities"), (current, "total_assets")]),
                    _result("operating_cash_flow_to_net_profit", row.operating_cash_flow, row.net_profit,
                            [(current, "operating_cash_flow"), (current, "net_profit")]),
                ],
            })
    return result
