from decimal import Decimal, localcontext

from finsight_core.contracts import Observation, REQUIRED_FINANCIAL_INPUTS, Source, UNIT_SCALE
from finsight_core.registry import default_registry


FINANCIAL_FIELDS = tuple(
    dict.fromkeys(item.source_field for item in default_registry().metrics if item.source_field is not None)
)
RECONCILIATIONS = {
    "balance": ("total_assets", "total_liabilities", "total_equity"),
    "asset_components": ("total_assets", "current_assets", "non_current_assets"),
}


def normalize_amount(amount: Decimal | None, unit: str) -> Decimal | None:
    """Convert to currency units without rounding to fit DuckDB DECIMAL(38, 12)."""
    if amount is None:
        return None
    if amount.is_zero():
        return Decimal(0)
    sign, digits, exponent = amount.as_tuple()
    significant = len(digits)
    while digits[significant - 1] == 0:
        significant -= 1
    shift = len(str(UNIT_SCALE[unit])) - 1
    exponent += len(digits) - significant + shift
    if exponent < -12 or significant + exponent > 26:
        raise ValueError("normalized amount exceeds DECIMAL(38,12) without rounding")
    return Decimal((sign, digits[:significant], exponent))


def inspect_snapshot(source: Source, rows: tuple[Observation, ...]) -> tuple[list[tuple], dict]:
    values = []
    issues = []
    checked = dict.fromkeys(RECONCILIATIONS, 0)
    versions = set()
    dates = set()
    locators = set()
    if not rows:
        raise ValueError("snapshot contains no financial rows")
    for item in rows:
        row = item.financial
        revision = (item.period_key, row.revision_id)
        availability = (item.period_key, row.available_at)
        if item.source != source:
            raise ValueError(f"{item.locator}: observation and snapshot source differ")
        if revision in versions or availability in dates or item.locator in locators:
            raise ValueError(f"{item.locator}: duplicate revision, availability date, or source locator")
        versions.add(revision)
        dates.add(availability)
        locators.add(item.locator)
        try:
            fields = tuple(normalize_amount(getattr(row, key), row.unit) for key in FINANCIAL_FIELDS)
        except ValueError as error:
            raise ValueError(f"{item.locator}: {error}") from error
        values.append(fields)
        normalized = dict(zip(FINANCIAL_FIELDS, fields))
        duration = (row.period_end - row.period_start).days + 1
        plausible = {
            "annual": 350 <= duration <= 380,
            "quarterly": 80 <= duration <= 100,
            "ytd": duration <= 380,
        }
        if not plausible[row.period_type]:
            issues.append({"code": "period_duration_review", "locator": item.locator, "days": duration})
        missing = [key for key in FINANCIAL_FIELDS if key in REQUIRED_FINANCIAL_INPUTS and normalized[key] is None]
        if missing:
            issues.append({"code": "missing_financial_fields", "locator": item.locator, "fields": missing})
        for name, keys in RECONCILIATIONS.items():
            total, first, second = (normalized[key] for key in keys)
            if total is None or first is None or second is None:
                continue
            checked[name] += 1
            with localcontext() as context:
                context.prec = 40
                gap = total - first - second
            if gap != 0:
                issues.append({"code": f"{name}_mismatch", "locator": item.locator, "difference": str(gap)})
    return values, {
        "audit_version": "1.0.0",
        "status": "review" if issues else "pass",
        "row_count": len(rows),
        "checks": {
            "date_order": "validated",
            "version_uniqueness": "validated",
            "unit_precision": "validated",
            "lineage": "validated",
            "reconciliations": {
                name: {"checked": count, "without_inputs": len(rows) - count}
                for name, count in checked.items()
            },
            "external_accuracy": "not_checked",
        },
        "issues": issues,
    }
