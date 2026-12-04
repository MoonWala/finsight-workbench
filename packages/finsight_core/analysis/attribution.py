from collections import defaultdict
from datetime import date
from decimal import Decimal, localcontext
from fractions import Fraction
from typing import Annotated, Literal, Self

from pydantic import Field, model_validator

from finsight_core.analysis.industry import AnalysisContext, Currency, Nonnegative
from finsight_core.contracts import Amount, Contract, Identifier


class ProductRegion(Contract):
    product: Identifier
    region: Identifier
    local_currency: Currency
    volume: Nonnegative
    price: Nonnegative
    unit_cost: Nonnegative
    fx_to_reporting: Annotated[Amount, Field(gt=0)] = Decimal(1)

    @property
    def key(self) -> tuple[str, str]:
        return self.region, self.product


class AttributionCase(Contract):
    context: AnalysisContext
    baseline_start: date
    baseline_end: date
    currency: Currency
    quantity_unit: Identifier
    method: Literal["volume_price_interaction", "sequential_mix"] = "sequential_mix"
    baseline: tuple[ProductRegion, ...] = Field(min_length=1)
    current: tuple[ProductRegion, ...] = Field(min_length=1)

    @model_validator(mode="after")
    def validate_scope(self) -> Self:
        self.context.require_elapsed_period()
        if not self.baseline_start <= self.baseline_end < self.context.period_start:
            raise ValueError("baseline must end before the current period starts")
        for period in (self.baseline, self.current):
            if len({row.key for row in period}) != len(period):
                raise ValueError("duplicate product and region")
        if any(row.local_currency == self.currency and row.fx_to_reporting != 1
               for row in (*self.baseline, *self.current)):
            raise ValueError("reporting-currency product must have FX equal to 1")
        if any(row.local_currency != self.currency and "fx_to_reporting" not in row.model_fields_set
               for row in (*self.baseline, *self.current)):
            raise ValueError("foreign-currency product requires an explicit FX rate")
        return self


def _item_value(row: ProductRegion, profit: bool) -> Fraction:
    price = Fraction(row.price) - (Fraction(row.unit_cost) if profit else 0)
    return Fraction(row.volume) * price * Fraction(row.fx_to_reporting)


def _simple(before: ProductRegion, after: ProductRegion, profit: bool) -> dict[str, Fraction]:
    rate = Fraction(before.fx_to_reporting)
    q0, p0 = Fraction(before.volume), Fraction(before.price)
    dq, dp = Fraction(after.volume) - q0, Fraction(after.price) - p0
    c0 = Fraction(before.unit_cost) if profit else Fraction(0)
    dc = Fraction(after.unit_cost) - c0 if profit else Fraction(0)
    changes = {"volume": (p0 - c0) * dq * rate, "price": q0 * dp * rate}
    if profit:
        changes["unit_cost"] = -q0 * dc * rate
    changes["interaction"] = (dp - dc) * dq * rate
    return changes


def _weights(items: dict) -> tuple[Fraction, dict, dict]:
    totals = defaultdict(Fraction)
    for (region, _), row in items.items():
        totals[region] += Fraction(row.volume)
    volume = sum(totals.values(), Fraction())
    regions = {region: amount / volume for region, amount in totals.items()}
    products = {key: Fraction(row.volume) / totals[row.region] for key, row in items.items()}
    return volume, regions, products


def _sequential(before: dict, after: dict, profit: bool) -> dict[str, Fraction]:
    common = [key for key in sorted(before.keys() & after.keys()) if before[key].volume and after[key].volume]
    old = {key: before[key] for key in common}
    new = {key: after[key] for key in common}
    changes = {}
    if common:
        q0, r0, s0 = _weights(old)
        q1, r1, s1 = _weights(new)

        def value(volume, regions, products, prices, costs, exchange):
            return volume * sum(
                regions[key[0]] * products[key]
                * (Fraction(prices[key].price) - (Fraction(costs[key].unit_cost) if profit else 0))
                * Fraction(exchange[key].fx_to_reporting)
                for key in common
            )

        stages = [
            ("base", value(q0, r0, s0, old, old, old)),
            ("volume", value(q1, r0, s0, old, old, old)),
            ("region_mix", value(q1, r1, s0, old, old, old)),
            ("product_mix", value(q1, r1, s1, old, old, old)),
            ("price", value(q1, r1, s1, new, old, old)),
        ]
        if profit:
            stages.append(("unit_cost", value(q1, r1, s1, new, new, old)))
        stages.append(("fx", value(q1, r1, s1, new, new, new)))
        changes = {name: amount - previous[1] for previous, (name, amount) in zip(stages, stages[1:])}
    changes["entry"] = sum((_item_value(row, profit) for key, row in after.items() if key not in new), Fraction())
    changes["exit"] = -sum((_item_value(row, profit) for key, row in before.items() if key not in old), Fraction())
    return changes


def attribute(case: AttributionCase) -> dict:
    before = {row.key: row for row in case.baseline}
    after = {row.key: row for row in case.current}
    if any(before[key].local_currency != after[key].local_currency for key in before.keys() & after.keys()):
        raise ValueError("matched product-region rows must use the same local currency")
    if case.method == "volume_price_interaction":
        if len(before) != 1 or before.keys() != after.keys():
            raise ValueError("the interaction method requires the same single product-region in both periods")
        a, b = case.baseline[0], case.current[0]
        if a.fx_to_reporting != b.fx_to_reporting:
            raise ValueError("use sequential_mix when FX changes")

    def bridge(profit: bool) -> dict:
        opening = sum((_item_value(row, profit) for row in case.baseline), Fraction())
        closing = sum((_item_value(row, profit) for row in case.current), Fraction())
        changes = (_simple(case.baseline[0], case.current[0], profit)
                   if case.method == "volume_price_interaction" else _sequential(before, after, profit))
        if sum(changes.values()) != closing - opening:
            raise ArithmeticError("attribution does not reconcile")
        with localcontext() as ctx:
            ctx.prec = 48

            def shown(amount):
                rounded = round(amount, 6)
                return Decimal(rounded.numerator) / Decimal(rounded.denominator)

            contributions = {name: shown(change) for name, change in changes.items()}
            change = shown(closing) - shown(opening)
            return {"baseline": shown(opening), "current": shown(closing), "change": change,
                    "contributions": contributions, "rounding_adjustment": change - sum(contributions.values())}

    return {"method": case.method, "currency": case.currency, "revenue": bridge(False), "gross_profit": bridge(True)}
