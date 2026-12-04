from calendar import isleap
from datetime import date
from decimal import Decimal, localcontext
from typing import Annotated, Literal, Self

from pydantic import Field, model_validator

from finsight_core.analysis.industry import Currency, Nonnegative, Share
from finsight_core.anomalies.contracts import Reference
from finsight_core.contracts import Amount, Contract, DataKind, Identifier


class Context(Contract):
    entity_id: Identifier
    data_kind: DataKind
    sector_kind: Literal["nonfinancial", "financial"]
    currency: Currency
    monetary_unit: Identifier
    as_of: date
    sources: tuple[Reference, ...] = Field(min_length=1)

    @model_validator(mode="after")
    def available_sources(self) -> Self:
        if any(source.available_on > self.as_of for source in self.sources):
            raise ValueError("input evidence is not available at the as_of date")
        return self


class Opening(Contract):
    cash: Nonnegative
    receivables: Nonnegative
    inventory: Nonnegative
    ppe: Nonnegative
    other_assets: Nonnegative = Decimal(0)
    payables: Nonnegative
    debt: Nonnegative
    other_liabilities: Nonnegative = Decimal(0)
    equity: Amount

    def assets(self):
        return self.cash + self.receivables + self.inventory + self.ppe + self.other_assets

    def liabilities(self):
        return self.payables + self.debt + self.other_liabilities

    def working_capital(self):
        return self.receivables + self.inventory - self.payables


class Driver(Contract):
    year: int = Field(ge=2, le=9999)
    sales_volume: Nonnegative
    unit_price: Nonnegative
    unit_cost: Nonnegative
    operating_expense_ratio: Share
    depreciation: Nonnegative
    tax_rate: Share
    interest_rate: Share
    capex_ratio: Nonnegative
    receivable_days: Nonnegative
    inventory_days: Nonnegative
    payable_days: Nonnegative
    net_borrowing: Amount = Decimal(0)
    equity_issuance: Nonnegative = Decimal(0)
    dividends: Nonnegative = Decimal(0)


class OperatingCase(Contract):
    context: Context
    scenario: Identifier
    opening_year: int = Field(ge=1, le=9998)
    opening: Opening
    years: tuple[Driver, ...] = Field(min_length=1, max_length=30)

    @model_validator(mode="after")
    def valid_plan(self) -> Self:
        if self.context.sector_kind != "nonfinancial":
            raise ValueError("the operating statements model requires a nonfinancial company")
        if [row.year for row in self.years] != list(range(self.opening_year + 1, self.opening_year + 1 + len(self.years))):
            raise ValueError("forecast years must be consecutive after opening year")
        if not date(self.opening_year, 12, 31) <= self.context.as_of < date(self.years[0].year, 12, 31):
            raise ValueError("as_of must be on or after opening year end and before the first projected year ends")
        with localcontext() as context:
            context.prec = 48
            if self.opening.assets() != self.opening.liabilities() + self.opening.equity:
                raise ValueError("opening assets must equal liabilities plus equity")
        return self


def project_operations(case: OperatingCase) -> dict:
    opening = case.opening
    periods = []
    with localcontext() as precision:
        precision.prec = 48
        for driver in case.years:
            year_days = 366 if isleap(driver.year) else 365
            revenue = driver.sales_volume * driver.unit_price
            cost = driver.sales_volume * driver.unit_cost
            expense = revenue * driver.operating_expense_ratio
            depreciation = driver.depreciation
            ebit = revenue - cost - expense - depreciation
            interest = opening.debt * driver.interest_rate
            pretax = ebit - interest
            taxes = max(pretax, Decimal(0)) * driver.tax_rate
            net_income = pretax - taxes
            receivables = revenue * driver.receivable_days / year_days
            inventory = cost * driver.inventory_days / year_days
            payables = cost * driver.payable_days / year_days
            change_nwc = receivables + inventory - payables - opening.working_capital()
            capex = revenue * driver.capex_ratio
            cfo = net_income + depreciation - change_nwc
            cfi = -capex
            cff = driver.net_borrowing + driver.equity_issuance - driver.dividends
            cash = opening.cash + cfo + cfi + cff
            debt = opening.debt + driver.net_borrowing
            ppe = opening.ppe + capex - depreciation
            if min(debt, ppe) < 0:
                raise ValueError(f"{driver.year}: assumptions imply negative debt or PP&E")
            equity = opening.equity + net_income + driver.equity_issuance - driver.dividends
            # Present an unfunded cash deficit explicitly as a financing requirement.
            funding_gap = max(Decimal(0), -cash)
            balance = {
                "cash": max(cash, Decimal(0)), "receivables": receivables, "inventory": inventory,
                "ppe": ppe, "other_assets": opening.other_assets, "payables": payables, "debt": debt,
                "other_liabilities": opening.other_liabilities, "equity": equity,
                "unfunded_financing_requirement": funding_gap,
            }
            assets = balance["cash"] + receivables + inventory + ppe + opening.other_assets
            liabilities = payables + debt + opening.other_liabilities
            nopat = ebit - max(ebit, Decimal(0)) * driver.tax_rate
            periods.append({
                "year": driver.year, "period_end": date(driver.year, 12, 31).isoformat(),
                "income_statement": {"revenue": revenue, "cost": cost, "gross_profit": revenue - cost,
                                     "operating_expenses_ex_depreciation": expense, "depreciation": depreciation,
                                     "ebit": ebit, "interest": interest, "pretax_income": pretax,
                                     "cash_taxes": taxes, "net_income": net_income},
                "balance_sheet": {**balance, "total_assets": assets, "existing_liabilities": liabilities,
                                  "balance_residual": assets - liabilities - funding_gap - equity},
                "cash_flow": {"operating": cfo, "investing": cfi, "financing": cff, "change": cfo + cfi + cff,
                              "opening_cash": opening.cash, "closing_cash_before_funding": cash},
                "valuation_inputs": {"nopat": nopat, "capex": capex, "change_nwc": change_nwc,
                                     "fcff": nopat + depreciation - capex - change_nwc},
            })
            if funding_gap:
                return {"scenario": case.scenario, "status": "financing_gap", "periods": periods,
                        "stopped_after": driver.year}
            opening = Opening(**{key: balance[key] for key in Opening.model_fields})
    return {"scenario": case.scenario, "status": "ok", "periods": periods}
