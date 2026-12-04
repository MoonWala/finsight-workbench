from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path
from typing import Annotated, Literal, Self

from pydantic import Field, model_validator

from finsight_core.analysis.attribution import AttributionCase
from finsight_core.analysis.industry import ConcentrationCase, MarketCase, SupplyCase
from finsight_core.analysis.peers import Profiles
from finsight_core.anomalies.contracts import ReviewInput, TimeSeriesTest
from finsight_core.contracts import Contract, DataKind, Identifier
from finsight_core.forecasting.industry import IndustryForecast
from finsight_core.forecasting.operations import OperatingCase
from finsight_core.forecasting.series import Backtest, SeriesForecast
from finsight_core.forecasting.valuation import DCFCase, PeersCase, Scenarios
from finsight_core.knowledge.library import EvidenceQuery


Task = Literal["company", "peers", "industry", "market", "supply", "concentration",
               "documents", "anomalies", "attribution", "forecast", "backtest", "valuation"]


@dataclass(frozen=True)
class Sources:
    data_kind: DataKind
    warehouse: Path | None = None
    documents: Path | None = None


class FinancialQuery(Contract):
    entity_id: Identifier
    end: date
    as_of: date
    period_type: Literal["annual", "quarterly", "ytd", "ttm"] = "annual"
    consolidation: Literal["consolidated", "parent"] = "consolidated"
    start: date | None = None
    snapshot_ids: tuple[Identifier, ...] = ()
    retrieved_by: datetime | None = None

    @model_validator(mode="after")
    def dates(self) -> Self:
        if self.end > self.as_of or (self.start is not None and self.start > self.end):
            raise ValueError("financial period must end on or before as_of")
        if self.retrieved_by is not None and self.retrieved_by.utcoffset() is None:
            raise ValueError("retrieved_by requires a time-zone offset")
        return self


class PeerQuery(FinancialQuery):
    peers: tuple[Identifier, ...] = Field(min_length=1, max_length=20)
    profiles: Profiles | None = None


class AnomalyQuery(FinancialQuery):
    industry: Identifier = "generic"
    rule_ids: tuple[Identifier, ...] | None = None
    time_series: tuple[TimeSeriesTest, ...] = ()
    history: int = Field(default=16, ge=2, le=100)

    @model_validator(mode="after")
    def period(self) -> Self:
        if self.period_type == "ytd" or self.start is not None:
            raise ValueError("warehouse anomaly screening uses annual, quarterly or TTM and a history window")
        return self


class WarehouseForecast(FinancialQuery):
    metric: Identifier
    horizon: int = Field(default=1, ge=1, le=60)

    @model_validator(mode="after")
    def period(self) -> Self:
        if self.period_type not in ("annual", "quarterly"):
            raise ValueError("warehouse forecast uses annual or single-quarter source observations")
        return self


class ResearchPlan(Contract):
    target: Identifier
    objective: Identifier
    data_kind: DataKind
    as_of: date
    tasks: tuple[Task, ...] = Field(min_length=1)
    industry: Identifier | None = None
    financial: FinancialQuery | None = None
    peers: tuple[Identifier, ...] = Field(default=(), max_length=20)
    peer_profiles: Profiles | None = None
    documents: EvidenceQuery | None = None
    market: MarketCase | None = None
    supply: SupplyCase | None = None
    concentration: ConcentrationCase | None = None
    attribution: AttributionCase | None = None
    forecast: Annotated[WarehouseForecast | SeriesForecast | IndustryForecast | OperatingCase | None,
                        Field(union_mode="left_to_right")] = None
    backtest: Backtest | None = None
    valuation: DCFCase | Scenarios | PeersCase | None = None
    hypothesis_reviews: tuple[ReviewInput, ...] = ()

    @model_validator(mode="after")
    def comparable_context(self) -> Self:
        if len(set(self.tasks)) != len(self.tasks):
            raise ValueError("research tasks must be unique")
        for item in (self.financial, self.forecast if isinstance(self.forecast, WarehouseForecast) else None):
            if item and (item.entity_id, item.as_of) != (self.target, self.as_of):
                raise ValueError("financial and research entity and cutoff must match")
        if self.financial and isinstance(self.forecast, WarehouseForecast):
            research_scope = self.financial.snapshot_ids, self.financial.retrieved_by
            forecast_scope = self.forecast.snapshot_ids, self.forecast.retrieved_by
            if forecast_scope != ((), None) and forecast_scope != research_scope:
                raise ValueError("financial and forecast snapshot scopes must match")
        if self.documents and self.documents.as_of != self.as_of:
            raise ValueError("document search and research cutoff must match")
        if self.peer_profiles and self.peer_profiles.data_kind != self.data_kind:
            raise ValueError("peer profiles and research data kind must match")
        if any((review.reviewed_as_of, review.data_kind) != (self.as_of, self.data_kind)
               for review in self.hypothesis_reviews):
            raise ValueError("hypothesis reviews must use the research cutoff and data kind")
        cases = [self.market, self.supply, self.concentration, self.attribution]
        if isinstance(self.forecast, (IndustryForecast, OperatingCase)):
            cases.append(self.forecast)
        if isinstance(self.valuation, Scenarios):
            cases.extend(self.valuation.cases)
        elif self.valuation:
            cases.append(self.valuation)
        for case in filter(None, cases):
            context = case.context
            if (context.as_of, context.data_kind) != (self.as_of, self.data_kind):
                raise ValueError("structured case and research cutoff and data kind must match")
            if getattr(context, "entity_id", self.target) != self.target:
                raise ValueError("structured case and research entity must match")
        for case, cutoff in ((self.backtest, "evaluation_as_of"),
                             (self.forecast if isinstance(self.forecast, SeriesForecast) else None, "as_of")):
            if case and (getattr(case, cutoff), case.series.data_kind, case.series.entity_id) != (
                self.as_of, self.data_kind, self.target,
            ):
                raise ValueError("series case and research cutoff, entity and data kind must match")
        return self


class ResearchRequest(Contract):
    request: Annotated[Identifier, Field(max_length=4000)]
