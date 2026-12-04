from datetime import date
from decimal import Decimal
from enum import StrEnum
from typing import Annotated, Literal, Self

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator


Identifier = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]
Amount = Annotated[Decimal, Field(allow_inf_nan=False)]
UNIT_SCALE = {
    "unit": 1, "thousand": 1_000, "ten_thousand": 10_000,
    "million": 1_000_000, "hundred_million": 100_000_000,
}
REQUIRED_FINANCIAL_INPUTS = frozenset({
    "revenue", "operating_cost", "total_assets", "total_liabilities", "operating_cash_flow", "net_profit",
})


class Contract(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class Capability(StrEnum):
    COMPANY = "company"
    FINANCIALS = "financials"
    MARKET = "market_data"
    INDUSTRY = "industry_data"
    DOCUMENTS = "documents"


class DataKind(StrEnum):
    REAL = "real"
    TEST = "test"


class Source(Contract):
    source_id: Identifier
    name: Identifier
    sha256: Annotated[str, StringConstraints(pattern=r"^[a-f0-9]{64}$")]
    data_kind: DataKind
    origin: Identifier


class FinancialRecord(Contract):
    entity_id: Identifier
    period_start: date
    period_end: date
    period_type: Literal["annual", "quarterly", "ytd"]
    published_at: date
    available_at: date
    revision_id: Identifier
    currency: Annotated[str, StringConstraints(pattern=r"^[A-Z]{3}$")]
    unit: Literal["unit", "thousand", "ten_thousand", "million", "hundred_million"]
    consolidation: Literal["consolidated", "parent"]
    revenue: Amount | None = None
    operating_cost: Amount | None = None
    total_assets: Amount | None = None
    total_liabilities: Amount | None = None
    operating_cash_flow: Amount | None = None
    net_profit: Amount | None = None
    total_equity: Amount | None = None
    current_assets: Amount | None = None
    non_current_assets: Amount | None = None
    operating_profit: Amount | None = None
    net_profit_parent: Amount | None = None
    net_profit_ex_nonrecurring: Amount | None = None
    inventory: Amount | None = None
    receivables: Amount | None = None
    payables: Amount | None = None
    current_liabilities: Amount | None = None
    cash_and_equivalents: Amount | None = None
    debt_interest_bearing: Amount | None = None
    short_term_debt: Amount | None = None
    capex: Amount | None = None
    depreciation_amortization: Amount | None = None
    interest_expense: Amount | None = None
    selling_expense: Amount | None = None
    admin_expense: Amount | None = None
    rd_expense: Amount | None = None
    finance_expense: Amount | None = None
    goodwill: Amount | None = None
    credit_loss_allowance: Amount | None = None
    inventory_impairment: Amount | None = None
    asset_impairment: Amount | None = None
    nopat: Amount | None = None
    invested_capital: Amount | None = None
    dividends: Amount | None = None
    ebit: Amount | None = None

    @model_validator(mode="after")
    def check_dates(self) -> Self:
        if not self.period_start <= self.period_end <= self.published_at <= self.available_at:
            raise ValueError("expected period_start <= period_end <= published_at <= available_at")
        return self


class Observation(Contract):
    source: Source
    locator: Identifier
    financial: FinancialRecord

    @property
    def period_key(self) -> tuple:
        row = self.financial
        return (row.entity_id, row.period_start, row.period_end, row.period_type, row.consolidation)
