from dataclasses import dataclass
from datetime import date
from typing import Annotated, Literal

from pydantic import Field

from finsight_core.contracts import Amount, Contract, DataKind, Identifier


Template = Literal["company", "industry", "thematic"]
ClaimType = Literal["calculated_metric", "forecast", "market_estimate", "valuation_estimate",
                    "screening_signal", "industry_metric"]
EvidenceID = Annotated[str, Field(pattern=r"^E[0-9]{4,}$")]
ClaimID = Annotated[str, Field(pattern=r"^C[0-9]{4,}$")]


class PlanInfo(Contract):
    target: Identifier
    objective: Identifier
    as_of: date
    data_kind: DataKind
    tasks: tuple[Identifier, ...]
    financial: dict | None = None
    industry: str | None = None
    peers: tuple[str, ...] = ()


class ArchiveClaim(Contract):
    type: ClaimType
    result_pointer: Identifier
    evidence_ids: tuple[EvidenceID, ...]
    verification_status: Literal["supported", "needs_review"]
    evidence_pointer: str | None = None
    metric: str | None = None
    value: Amount | None = None
    unit: str | None = None
    period_end: date | None = None
    year: int | None = None
    event_id: str | None = None


class SourceReference(Contract):
    id: EvidenceID
    pointer: Identifier
    reference: dict


class Archive(Contract):
    run_id: Annotated[str, Field(pattern=r"^[a-f0-9]{32}$")]
    workflow_version: Literal["1.0.0"]
    status: Literal["COMPLETED", "PARTIAL_SUCCESS", "DATA_INSUFFICIENT", "WAITING_FOR_USER",
                    "PERMISSION_REQUIRED", "FAILED", "CANCELLED"]
    plan: PlanInfo
    scope: dict | None = None
    results: dict
    missing: dict[str, dict]
    claims: tuple[ArchiveClaim, ...]
    evidence: tuple[SourceReference, ...]
    audit: dict
    input_mode: str
    plan_sha256: Annotated[str, Field(pattern=r"^[a-f0-9]{64}$")]
    data_requirements: list[dict] = Field(default_factory=list)
    trace: list[dict]
    tool_calls: list[dict]
    model_calls: list[dict]
    model_cost: dict
    archive_path: str | None = None
    archived: bool = False


class Note(Contract):
    kind: Literal["mechanism", "implication", "falsification", "risk", "recommendation"]
    text: Annotated[Identifier, Field(max_length=1500)]
    claim_ids: tuple[ClaimID, ...] = Field(min_length=1, max_length=30)


class Commentary(Contract):
    notes: tuple[Note, ...] = Field(default=(), max_length=100)


@dataclass(frozen=True)
class Fact:
    type: ClaimType
    result_pointer: str
    metric: str | None = None
    value: Amount | None = None
    unit: str | None = None
    period_end: date | None = None
    year: int | None = None
    event_id: str | None = None
    evidence_pointer: str | None = None
    currency: str | None = None
    label: str | None = None

    @property
    def evidence_prefix(self) -> str:
        return (self.evidence_pointer or self.result_pointer) + "/"


class ChartPoint(Contract):
    claim_id: ClaimID
    label: Identifier
    raw_value: Amount
    displayed_value: Amount
    value_type: ClaimType
    result_pointer: Identifier
    evidence_ids: tuple[EvidenceID, ...] = Field(min_length=1)


class ChartSpec(Contract):
    id: Identifier
    title: Identifier
    kind: Literal["bar"] = "bar"
    as_of: date
    data_kind: DataKind
    unit: Identifier
    calculation: Identifier
    points: tuple[ChartPoint, ...] = Field(min_length=1)
