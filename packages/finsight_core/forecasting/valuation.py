from calendar import isleap
from datetime import date
from decimal import Decimal, localcontext
from statistics import median
from typing import Annotated, Literal, Self

from pydantic import Field, model_validator

from finsight_core.analysis.industry import Share
from finsight_core.anomalies.contracts import Reference
from finsight_core.contracts import Amount, Contract, Identifier
from finsight_core.forecasting.operations import Context, OperatingCase, project_operations


Rate = Annotated[Amount, Field(gt=-1)]
DiscountRate = Annotated[Amount, Field(gt=0)]


class DirectFlows(Contract):
    method: Literal["cash_flows"]
    cash_flows: tuple[Amount, ...] = Field(min_length=1, max_length=30)


class GrowthFlows(Contract):
    method: Literal["base_growth"]
    base_fcff: Amount
    annual_growth: Rate
    years: int = Field(ge=1, le=30)


class OperatingFlows(Contract):
    method: Literal["operations"]
    operating: OperatingCase
    first_year_remaining_fcff: Amount | None = None


class DCFCase(Contract):
    context: Context
    scenario: Identifier
    wacc: DiscountRate
    terminal_growth: Rate
    net_debt: Amount
    source: Annotated[DirectFlows | GrowthFlows | OperatingFlows, Field(discriminator="method")]
    wacc_grid: tuple[DiscountRate, ...] = Field(default=(), max_length=30)
    growth_grid: tuple[Rate, ...] = Field(default=(), max_length=30)
    terminal_concentration_threshold: Share = Decimal(".70")

    @model_validator(mode="after")
    def check_model(self) -> Self:
        if self.context.sector_kind != "nonfinancial":
            raise ValueError("FCFF DCF requires a nonfinancial company")
        if self.wacc <= self.terminal_growth:
            raise ValueError("WACC must exceed terminal growth")
        if isinstance(self.source, OperatingFlows):
            if self.context != self.source.operating.context:
                raise ValueError("DCF and operating forecast contexts must match")
            interim = self.context.as_of.year == self.source.operating.years[0].year
            if interim != (self.source.first_year_remaining_fcff is not None):
                raise ValueError("an interim valuation requires first_year_remaining_fcff; a year-end valuation uses full FCFF")
        if len(set(self.wacc_grid)) != len(self.wacc_grid) or len(set(self.growth_grid)) != len(self.growth_grid):
            raise ValueError("DCF sensitivity inputs must be unique")
        return self


def _present_value(flows: tuple[Decimal, ...], timing: tuple[Decimal, ...], terminal_run_rate: Decimal,
                   wacc: Decimal, growth: Decimal, net_debt: Decimal) -> dict:
    discounted = [cash / (1 + wacc) ** years for cash, years in zip(flows, timing, strict=True)]
    explicit = sum(discounted)
    terminal = terminal_run_rate * (1 + growth) / (wacc - growth)
    terminal_pv = terminal / (1 + wacc) ** timing[-1]
    ev = explicit + terminal_pv
    return {"explicit_present_value": explicit, "discounted_cash_flows": discounted,
            "terminal_value": terminal, "terminal_present_value": terminal_pv, "enterprise_value": ev,
            "equity_value": ev - net_debt, "terminal_share": terminal_pv / ev if ev > 0 else None}


def dcf(case: DCFCase) -> dict:
    with localcontext() as precision:
        precision.prec = 48
        first_year = Decimal(1)
        match case.source:
            case DirectFlows():
                flows = case.source.cash_flows
            case GrowthFlows():
                flows = tuple(case.source.base_fcff * (1 + case.source.annual_growth) ** index
                              for index in range(1, case.source.years + 1))
            case OperatingFlows():
                projection = project_operations(case.source.operating)
                if projection["status"] != "ok":
                    return {"scenario": case.scenario, "status": "incomplete_operating_projection",
                            "stopped_after": projection["stopped_after"]}
                flows = tuple(item["valuation_inputs"]["fcff"] for item in projection["periods"])
        terminal_run_rate = flows[-1]
        if isinstance(case.source, OperatingFlows) and case.source.first_year_remaining_fcff is not None:
            year = case.source.operating.years[0].year
            first_year = Decimal((date(year, 12, 31) - case.context.as_of).days) / (366 if isleap(year) else 365)
            flows = (case.source.first_year_remaining_fcff, *flows[1:])
        if terminal_run_rate <= 0:
            raise ValueError("terminal FCFF must be positive for the perpetuity model")
        timing = tuple(first_year + index for index in range(len(flows)))
        values = _present_value(flows, timing, terminal_run_rate, case.wacc, case.terminal_growth, case.net_debt)
        grid = []
        for discount in case.wacc_grid or (case.wacc,):
            for growth in case.growth_grid or (case.terminal_growth,):
                result = (_present_value(flows, timing, terminal_run_rate, discount, growth, case.net_debt)
                          if discount > growth else None)
                grid.append({"wacc": discount, "growth": growth,
                             "status": "ok" if result else "invalid_wacc_growth",
                             "equity_value": result["equity_value"] if result else None})
    share = values["terminal_share"]
    return {"scenario": case.scenario, "status": "ok", "cash_flows": flows, "discount_convention": "period_end",
            "discount_years": timing, "terminal_run_rate_fcff": terminal_run_rate,
            "terminal_concentration": share is not None and share >= case.terminal_concentration_threshold,
            **values, "sensitivity": grid}


class Scenarios(Contract):
    cases: tuple[DCFCase, ...] = Field(min_length=1, max_length=20)

    @model_validator(mode="after")
    def comparable_context(self) -> Self:
        if len({case.scenario for case in self.cases}) != len(self.cases):
            raise ValueError("scenario names must be unique")
        reference = self.cases[0].context
        keys = ("entity_id", "data_kind", "sector_kind", "currency", "monetary_unit", "as_of")
        if any(tuple(getattr(case.context, key) for key in keys) != tuple(getattr(reference, key) for key in keys)
               for case in self.cases[1:]):
            raise ValueError("scenarios must use the same entity, date, and monetary context")
        return self


def dcf_scenarios(case: Scenarios) -> dict:
    return {"scenarios": [dcf(item) for item in case.cases]}


class Comparable(Contract):
    entity_id: Identifier
    fundamental: Amount
    valuation_basis: Amount
    period_basis: Identifier
    evidence: Reference


class PeersCase(Contract):
    context: Context
    multiple: Literal["PE", "PB", "PS", "EV_EBITDA"]
    period_basis: Identifier
    cohort: Identifier
    target_fundamental: Amount
    peers: tuple[Comparable, ...] = Field(min_length=1)
    minimum_peers: int = Field(default=2, ge=1)
    net_debt: Amount | None = None

    @model_validator(mode="after")
    def validate_peers(self) -> Self:
        if (self.multiple == "EV_EBITDA") != (self.net_debt is not None):
            raise ValueError("net debt is required only for EV_EBITDA")
        if self.context.sector_kind == "financial" and self.multiple not in ("PE", "PB"):
            raise ValueError("financial-company comparable valuation supports PE and PB")
        ids = {item.entity_id for item in self.peers}
        if len(ids) != len(self.peers) or self.context.entity_id in ids:
            raise ValueError("peer IDs must be unique and exclude the target")
        return self


def comparables(case: PeersCase) -> dict:
    accepted, excluded = {}, {}
    with localcontext() as precision:
        precision.prec = 48
        for peer in case.peers:
            if peer.evidence.available_on > case.context.as_of:
                excluded[peer.entity_id] = "unavailable_as_of"
            elif peer.period_basis != case.period_basis:
                excluded[peer.entity_id] = "period_basis_mismatch"
            elif min(peer.fundamental, peer.valuation_basis) <= 0:
                excluded[peer.entity_id] = "nonpositive_basis"
            else:
                accepted[peer.entity_id] = {"multiple": peer.valuation_basis / peer.fundamental,
                                            "evidence": peer.evidence.model_dump(mode="json")}
        status = ("nonpositive_target_fundamental" if case.target_fundamental <= 0 else
                  "insufficient_peers" if len(accepted) < case.minimum_peers else "ok")
        midpoint = median([item["multiple"] for item in accepted.values()]) if status == "ok" else None
        value = midpoint * case.target_fundamental if midpoint is not None else None
        return {"status": status, "multiple": case.multiple, "period_basis": case.period_basis, "cohort": case.cohort,
                "accepted": accepted, "excluded": excluded, "median_multiple": midpoint,
                "enterprise_value": value if case.multiple == "EV_EBITDA" else None,
                "equity_value": value - (case.net_debt or 0) if value is not None else None}
