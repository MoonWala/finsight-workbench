from datetime import date
from decimal import localcontext
from typing import Self

from pydantic import Field, model_validator

from finsight_core.analysis.industry import DemandDrivers
from finsight_core.contracts import Contract, Identifier
from finsight_core.forecasting.operations import Context


class Segment(Contract):
    id: Identifier
    drivers: DemandDrivers


class Year(Contract):
    year: int = Field(ge=1, le=9999)
    segments: tuple[Segment, ...] = Field(min_length=1)


class IndustryForecast(Contract):
    context: Context
    industry: Identifier
    scenario: Identifier
    geography: Identifier
    quantity_unit: Identifier
    non_overlapping: bool
    years: tuple[Year, ...] = Field(min_length=1, max_length=30)

    @model_validator(mode="after")
    def comparable_years(self) -> Self:
        first = self.years[0].year
        if not self.non_overlapping or self.context.as_of >= date(first, 12, 31):
            raise ValueError("segments must be disjoint and the first forecast year must end after as_of")
        if [item.year for item in self.years] != list(range(first, first + len(self.years))):
            raise ValueError("industry forecast years must be consecutive")
        for item in self.years:
            if len({segment.id for segment in item.segments}) != len(item.segments):
                raise ValueError("duplicate market segment")
        return self


def project_industry(case: IndustryForecast) -> dict:
    with localcontext() as precision:
        precision.prec = 48
        periods = []
        for item in case.years:
            values = [{
                "id": segment.id,
                "volume": segment.drivers.population * segment.drivers.penetration * segment.drivers.frequency,
                "size": segment.drivers.size(),
            } for segment in item.segments]
            periods.append({"year": item.year, "segments": values, "volume": sum(row["volume"] for row in values),
                            "market_size": sum(row["size"] for row in values)})
    return {"scenario": case.scenario, "status": "assumption_based", "periods": periods}
