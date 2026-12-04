from datetime import date
from decimal import Decimal, localcontext
from typing import Annotated, Literal, Self

from pydantic import Field, model_validator

from finsight_core.contracts import Amount, Contract, DataKind, Identifier


Nonnegative = Annotated[Amount, Field(ge=0)]
Share = Annotated[Amount, Field(ge=0, le=1)]
Currency = Annotated[str, Field(pattern=r"^[A-Z]{3}$")]


class Evidence(Contract):
    source: Identifier
    locator: Identifier
    available_on: date


class AnalysisContext(Contract):
    industry: Identifier
    scope: Identifier
    period_start: date
    period_end: date
    as_of: date
    data_kind: DataKind
    sources: tuple[Evidence, ...] = Field(min_length=1)

    @model_validator(mode="after")
    def check_dates(self) -> Self:
        if self.period_end < self.period_start:
            raise ValueError("period end is before period start")
        if any(source.available_on > self.as_of for source in self.sources):
            raise ValueError("source becomes available after the analysis cutoff")
        return self

    def require_elapsed_period(self):
        if self.period_end > self.as_of:
            raise ValueError("observed period cannot end after the analysis cutoff")


class DemandDrivers(Contract):
    population: Nonnegative
    penetration: Share
    frequency: Nonnegative
    price: Nonnegative

    def size(self) -> Decimal:
        return self.population * self.penetration * self.frequency * self.price


class TopDown(Contract):
    method: Literal["top_down"]
    drivers: DemandDrivers


class Segment(Contract):
    id: Identifier
    volume: Nonnegative
    price: Nonnegative


class BottomUp(Contract):
    method: Literal["bottom_up"]
    segments: tuple[Segment, ...] = Field(min_length=1)
    non_overlapping: Literal[True]
    coverage: Literal["complete_market", "sample"]

    @model_validator(mode="after")
    def unique_segments(self) -> Self:
        if len({segment.id for segment in self.segments}) != len(self.segments):
            raise ValueError("bottom-up segment IDs must be unique")
        return self


class AddressableMarket(Contract):
    method: Literal["tam_sam_som"]
    tam: Nonnegative
    serviceable_share: Share
    obtainable_share_of_sam: Share


class Diffusion(Contract):
    method: Literal["logistic_diffusion"]
    saturation: Share
    rate: Annotated[Amount, Field(gt=0)]
    period_index: Amount
    midpoint: Amount
    eligible_population: Nonnegative
    frequency: Nonnegative
    price: Nonnegative


class NamedScenario(Contract):
    name: Identifier
    drivers: DemandDrivers


class Scenarios(Contract):
    method: Literal["scenarios"]
    scenarios: tuple[NamedScenario, ...] = Field(min_length=1)

    @model_validator(mode="after")
    def unique_names(self) -> Self:
        if len({item.name for item in self.scenarios}) != len(self.scenarios):
            raise ValueError("scenario names must be unique")
        return self


MarketMethod = Annotated[TopDown | BottomUp | AddressableMarket | Diffusion | Scenarios, Field(discriminator="method")]


class MarketCase(Contract):
    context: AnalysisContext
    currency: Currency
    quantity_unit: Identifier
    model: MarketMethod


class SupplyCase(Contract):
    context: AnalysisContext
    quantity_unit: Identifier
    opening_inventory: Nonnegative
    production: Nonnegative
    imports: Nonnegative
    domestic_consumption: Nonnegative
    exports: Nonnegative
    losses: Nonnegative = Decimal(0)
    adjustments: Amount = Decimal(0)
    reported_closing_inventory: Nonnegative | None = None


class ShareMember(Contract):
    id: Identifier
    amount: Nonnegative


class ConcentrationCase(Contract):
    context: AnalysisContext
    universe: Literal["complete_market", "company_sample"]
    basis: Identifier
    members: tuple[ShareMember, ...] = Field(min_length=1)


def market_size(case: MarketCase) -> dict:
    model = case.model
    with localcontext() as ctx:
        ctx.prec = 48
        match model:
            case TopDown():
                return {"size": model.drivers.size(), "formula": "population × penetration × frequency × price"}
            case BottomUp():
                segments = {item.id: item.volume * item.price for item in model.segments}
                return {"size": sum(segments.values()), "segments": segments, "coverage": model.coverage,
                        "formula": "sum(volume × price)"}
            case AddressableMarket():
                sam = model.tam * model.serviceable_share
                return {"tam": model.tam, "sam": sam, "som": sam * model.obtainable_share_of_sam,
                        "formula": "SAM = TAM × serviceable share; SOM = SAM × obtainable share of SAM"}
            case Diffusion():
                position = model.rate * (model.period_index - model.midpoint)
                # The tail beyond this cutoff is below the working precision around one.
                weight = (-abs(position)).exp() if abs(position) < 120 else Decimal(0)
                penetration = model.saturation * (1 if position >= 0 else weight) / (1 + weight)
                return {"penetration": penetration, "size": model.eligible_population * penetration
                        * model.frequency * model.price, "status": "assumption_curve",
                        "formula": "penetration = saturation / (1 + exp(-rate × (period_index - midpoint)))"}
            case Scenarios():
                return {"scenarios": {item.name: item.drivers.size() for item in model.scenarios},
                        "status": "assumption_scenarios", "formula": "population × penetration × frequency × price"}


def supply_balance(case: SupplyCase) -> dict:
    case.context.require_elapsed_period()
    with localcontext() as ctx:
        ctx.prec = 48
        supply = case.production + case.imports
        demand = case.domestic_consumption + case.exports
        closing = case.opening_inventory + supply - demand - case.losses + case.adjustments
        residual = None if case.reported_closing_inventory is None else case.reported_closing_inventory - closing
        return {"supply": supply, "demand": demand, "supply_demand_gap": supply - demand,
                "implied_closing_inventory": closing, "reported_minus_implied": residual,
                "status": ("review" if closing < 0 or residual not in (None, 0) else
                           "unreconciled" if residual is None else "balanced"),
                "formula": "opening + production + imports - consumption - exports - losses + adjustments"}


def concentration(case: ConcentrationCase) -> dict:
    case.context.require_elapsed_period()
    if len({item.id for item in case.members}) != len(case.members):
        raise ValueError("concentration member IDs must be unique")
    with localcontext() as ctx:
        ctx.prec = 48
        total = sum(item.amount for item in case.members)
        if not total:
            raise ValueError("concentration denominator must be positive")
        ranked = sorted(case.members, key=lambda item: (-item.amount, item.id))
        shares = {item.id: item.amount / total for item in ranked}
        label = ("全市场集中度" if case.universe == "complete_market" else
                 {"revenue": "样本企业收入集中度", "sales_volume": "样本企业销量集中度"}.get(
                     case.basis, "样本企业集中度"))
        return {"scope_type": case.universe, "label": label, "basis": case.basis, "denominator": total, "shares": shares,
                "cr3": sum(item.amount for item in ranked[:3]) / total,
                "cr5": sum(item.amount for item in ranked[:5]) / total,
                "hhi_0_to_10000": sum((item.amount * item.amount for item in ranked), Decimal(0))
                * 10000 / (total * total)}
