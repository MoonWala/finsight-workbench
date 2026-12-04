import json
from functools import cache
from importlib.resources import files
from typing import Self

from pydantic import model_validator

from finsight_core.contracts import Contract, Identifier
from finsight_core.knowledge.library import searchable
from finsight_core.knowledge.methodology import method_cards


class Indicator(Contract):
    id: Identifier
    label: Identifier
    definition: Identifier
    unit: Identifier
    frequency: Identifier
    source_ids: tuple[Identifier, ...]


class SourceGuide(Contract):
    id: Identifier
    label: Identifier
    role: Identifier


class Hypothesis(Contract):
    question: Identifier
    supports: tuple[Identifier, ...]
    falsifier: Identifier


class AnomalyGuide(Contract):
    id: Identifier
    inputs: tuple[Identifier, ...]
    condition: Identifier
    check_first: Identifier


class ForecastGuide(Contract):
    approach: Identifier
    identity: Identifier
    inputs: tuple[Identifier, ...]
    guardrail: Identifier


class ChartGuide(Contract):
    title: Identifier
    chart_type: Identifier
    metrics: tuple[Identifier, ...]


class IndustryPack(Contract):
    industry_id: Identifier
    title: Identifier
    version: Identifier
    aliases: tuple[Identifier, ...]
    scope: Identifier
    metrics: tuple[Indicator, ...]
    sources: tuple[SourceGuide, ...]
    research_framework: tuple[Identifier, ...]
    hypotheses: tuple[Hypothesis, ...]
    anomaly_rules: tuple[AnomalyGuide, ...]
    forecast_spec: ForecastGuide | None = None
    chart_templates: tuple[ChartGuide, ...]
    report_outline: tuple[Identifier, ...]
    methods: tuple[Identifier, ...]

    @model_validator(mode="after")
    def validate_references(self) -> Self:
        sources = {item.id for item in self.sources}
        indicators = {item.id for item in self.metrics}
        if len(sources) != len(self.sources) or len(indicators) != len(self.metrics):
            raise ValueError("duplicate industry source or indicator")
        if any(set(item.source_ids) - sources for item in self.metrics):
            raise ValueError("undefined industry data source")
        references = [item.inputs for item in self.anomaly_rules] + [item.metrics for item in self.chart_templates]
        if self.forecast_spec is not None:
            references.append(self.forecast_spec.inputs)
        if any(set(group) - indicators for group in references):
            raise ValueError("undefined industry metric")
        if set(self.methods) - {card.method_id for card in method_cards()}:
            raise ValueError("undefined research method")
        return self


@cache
def industry_packs() -> tuple[IndustryPack, ...]:
    root = files("finsight_core").joinpath("research_assets", "packs")
    return tuple(
        IndustryPack.model_validate(json.loads(item.read_text(encoding="utf-8")))
        for item in sorted(root.iterdir(), key=lambda path: path.name) if item.name.endswith(".json")
    )


def resolve_pack(industry: str) -> dict:
    key = searchable(industry)
    if not key:
        raise ValueError("industry is required")
    packs = industry_packs()
    generic = next(pack for pack in packs if pack.industry_id == "generic")
    match = next((pack for pack in packs if key in {
        searchable(label) for label in (pack.industry_id, pack.title, *pack.aliases)
    }), None)
    return {
        "requested_industry": industry,
        "generic": generic.model_dump(mode="json"),
        "specialized": match.model_dump(mode="json") if match and match != generic else None,
        "status": "specialized" if match and match != generic else "generic",
    }
