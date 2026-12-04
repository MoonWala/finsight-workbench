from functools import cache
from importlib.resources import files
from typing import Literal, Self

from pydantic import Field, model_validator

from finsight_core.contracts import Contract, FinancialRecord, Identifier


class MetricDefinition(Contract):
    metric_id: Identifier
    version: str = Field(pattern=r"^(0|[1-9]\d*)\.(0|[1-9]\d*)\.(0|[1-9]\d*)$")
    display_name: Identifier
    description: Identifier
    category: Identifier
    entity_type: Literal["company"]
    period_types: tuple[Literal["annual", "quarterly", "ytd", "ttm"], ...]
    unit: Literal["currency_unit", "ratio", "days"]
    display_unit: Literal["currency_unit", "percent", "multiple", "days"]
    currency: Literal["as_reported", "not_applicable"]
    input_metrics: tuple[str, ...]
    source_field: str | None = None
    formula: str | None = None
    calculator: Literal["difference", "sum", "ratio", "difference_ratio", "average_ratio",
                        "average_to_average", "average_days", "yoy", "cagr3"] | None = None
    source_priority: tuple[str, ...]
    null_policy: Literal["keep_null"]
    zero_denominator_policy: Literal["return_null"] | None = None
    negative_base_policy: Literal["manual_review"] | None = None
    revision_policy: Literal["preserve_all_versions"]
    point_in_time_required: Literal[True]

    @model_validator(mode="after")
    def validate_lineage(self) -> Self:
        if self.source_field is not None:
            if self.source_field not in FinancialRecord.model_fields or self.formula or self.input_metrics:
                raise ValueError("invalid source field or unexpected inputs for source metric")
        elif not self.formula or not self.input_metrics:
            raise ValueError("derived metric requires a formula and input metrics")
        return self


class MetricRegistry(Contract):
    metrics: tuple[MetricDefinition, ...]

    @model_validator(mode="after")
    def validate_registry(self) -> Self:
        keys = {(item.metric_id, item.version) for item in self.metrics}
        if len(keys) != len(self.metrics):
            raise ValueError("duplicate metric ID and version")
        source_ids = {item.metric_id for item in self.metrics if item.source_field}
        for item in self.metrics:
            if set(item.input_metrics) - source_ids:
                raise ValueError(f"{item.metric_id} references undefined source metrics")
        return self

    def get(self, metric_id: str, version: str | None = None) -> MetricDefinition:
        matches = [item for item in self.metrics if item.metric_id == metric_id]
        if version is not None:
            matches = [item for item in matches if item.version == version]
        if not matches:
            raise ValueError(f"metric definition not found: {metric_id} {version or ''}".rstrip())
        return max(matches, key=lambda item: tuple(map(int, item.version.split("."))))

    def search(self, query: str = "") -> tuple[MetricDefinition, ...]:
        query = query.casefold()
        return tuple(
            item for item in self.metrics
            if query in " ".join((item.metric_id, item.display_name, item.category, item.description)).casefold()
        )


@cache
def default_registry() -> MetricRegistry:
    return MetricRegistry.model_validate_json(
        files("finsight_core").joinpath("financial_registry.json").read_bytes()
    )
