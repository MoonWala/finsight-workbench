from calendar import monthrange
from datetime import date
from decimal import Decimal
from typing import Annotated, Literal, Self

from pydantic import Field, model_validator

from finsight_core.contracts import Amount, Contract, DataKind, Identifier


Positive = Annotated[Amount, Field(gt=0)]
STEP = {"monthly": 1, "quarterly": 3, "annual": 12}


def month_index(value: date) -> int:
    return value.year * 12 + value.month - 1


class Reference(Contract):
    source_id: Identifier
    locator: Identifier
    available_on: date
    snapshot_id: Identifier | None = None


class Point(Contract):
    metric: Identifier
    unit: Identifier
    value: Amount | None
    evidence: tuple[Reference, ...] = ()
    quality_flags: tuple[Identifier, ...] = ()


class Frame(Contract):
    period_end: date
    points: tuple[Point, ...]

    @model_validator(mode="after")
    def unique_metrics(self) -> Self:
        if len({point.metric for point in self.points}) != len(self.points):
            raise ValueError("duplicate metric in period")
        for point in self.points:
            if point.evidence and max(ref.available_on for ref in point.evidence) < self.period_end:
                raise ValueError("observation availability precedes the period end")
        return self


class TimeSeriesTest(Contract):
    metric: Identifier
    window: int = Field(default=12, ge=3, le=120)
    min_history: int = Field(default=6, ge=3)
    threshold: Positive = Decimal("3.5")
    min_movement: Positive
    seasonal: bool = False
    cusum_span: int | None = Field(default=None, ge=2, le=12)
    cusum_threshold: Positive = Decimal("5")

    @model_validator(mode="after")
    def check_window(self) -> Self:
        if self.min_history > self.window:
            raise ValueError("minimum history exceeds window")
        if self.seasonal and self.cusum_span is not None:
            raise ValueError("configure CUSUM separately on a non-seasonal or externally adjusted series")
        return self


class PeerPoint(Contract):
    entity_id: Identifier
    cohort: Identifier
    period_end: date
    point: Point


class PeerTest(Contract):
    metric: Identifier
    cohort: Identifier
    peers: tuple[PeerPoint, ...]
    minimum_peers: int = Field(default=5, ge=3)
    threshold: Positive = Decimal("3.5")
    min_movement: Positive

    @model_validator(mode="after")
    def unique_entities(self) -> Self:
        if len({item.entity_id for item in self.peers}) != len(self.peers):
            raise ValueError("duplicate entity in peer test")
        if any(peer.point.metric != self.metric for peer in self.peers):
            raise ValueError("peer metric differs from the tested metric")
        return self


class Expectation(Contract):
    metric: Identifier
    unit: Identifier
    expected: Amount
    issued_on: date
    first_actual_release: date
    evidence: Reference
    relative_threshold: Positive = Decimal("0.15")
    min_movement: Positive

    @model_validator(mode="after")
    def frozen(self) -> Self:
        if not self.issued_on <= self.evidence.available_on < self.first_actual_release:
            raise ValueError("forecast must be frozen and available before initial actual release")
        return self


class ValueDimension(Contract):
    name: Identifier
    metric: Identifier
    weight: Positive
    direction: Literal["higher", "lower"]


class ScreeningCase(Contract):
    entity_id: Identifier
    industry: Identifier
    scope: Identifier
    data_kind: DataKind
    frequency: Literal["monthly", "quarterly", "annual"]
    target_period: date
    as_of: date
    frames: tuple[Frame, ...] = Field(min_length=1)
    rule_ids: tuple[Identifier, ...] | None = None
    time_series: tuple[TimeSeriesTest, ...] = ()
    peer_tests: tuple[PeerTest, ...] = ()
    expectations: tuple[Expectation, ...] = ()
    value_dimensions: tuple[ValueDimension, ...] = ()

    @model_validator(mode="after")
    def validate_periods(self) -> Self:
        ends = {frame.period_end for frame in self.frames}
        if len(ends) != len(self.frames) or self.target_period not in ends:
            raise ValueError("periods must be unique and include target_period")
        if self.target_period > self.as_of:
            raise ValueError("target_period must end on or before as_of")
        for endpoint in ends:
            if (endpoint > self.target_period or endpoint.day != monthrange(endpoint.year, endpoint.month)[1]
                    or (month_index(self.target_period) - month_index(endpoint)) % STEP[self.frequency]):
                raise ValueError("frames must share target frequency and use calendar month ends")
        for batch in (self.time_series, self.peer_tests, self.expectations, self.value_dimensions):
            names = [item.metric for item in batch]
            if len(set(names)) != len(names):
                raise ValueError("duplicate metric in detector configuration")
        return self


class ReviewFinding(Contract):
    question_id: Identifier
    assessment: Literal["supports", "contradicts"]
    finding: Identifier
    addresses: Identifier
    evidence: Reference


class ReviewInput(Contract):
    event_id: Identifier
    reviewed_as_of: date
    data_kind: DataKind
    findings: tuple[ReviewFinding, ...]
