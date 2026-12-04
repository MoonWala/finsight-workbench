import json
import operator
from functools import cache
from importlib.resources import files
from typing import Literal

from pydantic import Field

from finsight_core.contracts import Amount, Contract, Identifier


class Condition(Contract):
    metric: Identifier
    transform: Literal["level", "change", "yoy"]
    op: Literal["ge", "le"]
    threshold: Amount
    compare_metric: Identifier | None = None
    unit: Identifier | None = None


class Hypothesis(Contract):
    id: Identifier
    explanation: Identifier
    required_checks: tuple[Identifier, ...] = Field(min_length=1)
    possible_counterevidence: Identifier


class Rule(Contract):
    id: Identifier
    title: Identifier
    severity: Literal["low", "medium", "high"]
    category: Literal["financial", "industry", "valuation"]
    consecutive: int = Field(default=1, ge=1, le=6)
    conditions: tuple[Condition, ...] = Field(min_length=1)
    hypotheses: tuple[Hypothesis, ...] = Field(min_length=2)


@cache
def rulebook() -> dict[str, Rule]:
    path = files("finsight_core").joinpath("research_assets", "anomaly_rules.json")
    rules = [Rule.model_validate(row) for row in json.loads(path.read_text(encoding="utf-8"))]
    if len({rule.id for rule in rules}) != len(rules):
        raise ValueError("duplicate anomaly rule ID")
    return {rule.id: rule for rule in rules}


OPERATORS = {"ge": operator.ge, "le": operator.le}
