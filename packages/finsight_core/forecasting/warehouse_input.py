from datetime import date

from finsight_core.anomalies.contracts import Reference
from finsight_core.forecasting.series import Model, Series, SeriesForecast, Vintage
from finsight_core.governance import FINANCIAL_FIELDS, normalize_amount
from finsight_core.warehouse import WarehouseProvider, snapshot_audit


def from_warehouse(provider: WarehouseProvider, entity: str, metric: str, start: date,
                   origin: date, as_of: date, period_type: str, consolidation: str,
                   horizon: int, model: Model) -> SeriesForecast:
    if metric not in FINANCIAL_FIELDS:
        raise ValueError("warehouse forecast expects a registered source financial field")
    records = provider.select_financials(entity, start, origin, as_of, consolidation=consolidation)
    observations = []
    currencies, issues = set(), {}
    for item in records:
        row = item.observation.financial
        raw = getattr(row, metric)
        if row.period_type != period_type or raw is None:
            continue
        if item.snapshot_id not in issues:
            audit = snapshot_audit(provider.path, item.snapshot_id)
            issues[item.snapshot_id] = {issue["locator"] for issue in audit.get("issues", [])
                                        if issue["code"] in ("balance_mismatch", "asset_components_mismatch",
                                                             "period_duration_review")}
        if item.observation.locator in issues[item.snapshot_id]:
            raise ValueError(f"source financial row has unresolved audit issues: {item.observation.locator}")
        currencies.add(row.currency)
        observations.append(Vintage(
            period_end=row.period_end, revision_id=row.revision_id, value=normalize_amount(raw, row.unit),
            evidence=Reference(source_id=item.observation.source.source_id, locator=item.observation.locator,
                               available_on=row.available_at, snapshot_id=item.snapshot_id),
        ))
    if not observations or len(currencies) != 1:
        raise ValueError("warehouse forecast requires available observations in one currency")
    # A single point-in-time view is suitable for live forecasting. Backtests require full vintage history.
    series = Series(entity_id=entity, metric=metric, unit=f"currency_unit:{currencies.pop()}", scope=consolidation,
                    data_kind=records[0].observation.source.data_kind, frequency=period_type,
                    observations=tuple(observations))
    return SeriesForecast(series=series, as_of=as_of, origin_period=origin, horizon=horizon, model=model)
