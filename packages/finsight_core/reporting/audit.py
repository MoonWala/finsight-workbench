import re
import unicodedata
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path

import duckdb

from finsight_core.agent.workflow import evidence_items
from finsight_core.reporting.contracts import Archive, Commentary, Fact, SourceReference
from finsight_core.reporting.facts import Replay, catalog, resolve_pointer
from finsight_core.reporting.snapshots import SnapshotProof


UNVERIFIED_QUANTITY = re.compile(
    r"\d|[〇零一二两三四五六七八九十百千万亿壹贰叁肆伍陆柒捌玖拾佰仟]+[点點万亿元倍成吨辆名个家台次期季年天周]|"
    r"百分之|千分之|万分之|百分点|翻(?:番|倍)|\b(?:one|two|three|four|five|six|seven|eight|nine|ten|"
    r"dozen|hundred|thousand|million|billion|percent|double|triple)\b",
    re.IGNORECASE,
)
UNVERIFIED_ASSERTION = re.compile(
    r"\b(?:causes?|proves?|guarantees?|consensus)\b|直接导致|(?<!可能)(?<!或会)导致|证实了|已证实|证明了|确定会|必然[会能]|一致预期"
    r"|实际[披公录达增]|[增减升降涨跌]幅|[涨跌升降]至",
    re.IGNORECASE,
)
REFERENCE_SYNTAX = re.compile(r"[<>{}\[\]!`]|https?://|\b(?:E|C)\d+\b")


@dataclass(frozen=True)
class VerifiedClaim:
    id: str
    fact: Fact
    sources: tuple[SourceReference, ...]
    assurance: str
    calculation: str
    supplemental: bool
    snapshot_verified: bool


def verify_archive(archive: Archive, commentary: Commentary,
                   warehouse: Path | None = None) -> tuple[list[VerifiedClaim], dict]:
    errors, warnings, claims = [], [], []

    def error(code: str, where: str):
        errors.append({"code": code, "location": where})

    source_list = {}
    for item in archive.evidence:
        if item.id in source_list:
            error("duplicate_evidence_id", item.id)
        source_list[item.id] = item
    replay = Replay(archive)
    try:
        canonical = dict(evidence_items(archive.results, "/results"))
        expected = catalog(archive)
    except (KeyError, ValueError, TypeError, IndexError, ArithmeticError, AttributeError):
        canonical, expected = {}, {}
        error("invalid_calculation_catalog", "/results")
    identifiers = {pointer: f"C{index:04d}" for index, pointer in enumerate(expected, 1)}
    supplemental = {pointer for pointer, fact in expected.items()
                    if pointer.startswith("/results/peers/peers/") or fact.type == "industry_metric"}
    snapshot_paths = {path: ref["snapshot_id"] for path, ref in canonical.items() if ref.get("snapshot_id")
                      and any(path.startswith(fact.evidence_prefix) for fact in expected.values())}
    proof = None
    if snapshot_paths and warehouse:
        try:
            proof = SnapshotProof(warehouse, archive, set(snapshot_paths.values()))
        except (duckdb.Error, OSError, ValueError, KeyError, TypeError):
            error("snapshot_replay_unavailable", "/warehouse")
    groupings = {}
    for item in archive.claims:
        groupings.setdefault(item.result_pointer, []).append(item)
        if item.result_pointer not in expected or item.result_pointer in supplemental:
            error("unexpected_claim", item.result_pointer)
    flagged = {(item.get("snapshot_id"), item.get("locator"))
               for item in archive.results.get("quality", {}).get("issues", [])}
    scope = archive.scope or {}
    allowed_snapshots = set(scope.get("snapshot_ids") or ())
    for key, section in archive.results.items():
        if isinstance(section, dict) and section.get("data_kind", archive.plan.data_kind) != archive.plan.data_kind:
            error("data_kind_mismatch", f"/results/{key}")
        if isinstance(section, dict) and section.get("as_of", archive.plan.as_of.isoformat()) != archive.plan.as_of.isoformat():
            error("result_cutoff_mismatch", f"/results/{key}")
    for pointer, fact in expected.items():
        key = identifiers[pointer]
        matches = groupings.get(pointer, [])
        if len(matches) != 1 and pointer not in supplemental:
            error("missing_claim" if not matches else "duplicate_claim", key)
            continue
        before = len(errors)
        if fact.type == "calculated_metric" and fact.period_end > archive.plan.as_of:
            error("future_reported_period", key)
        warehouse_calculation = fact.type == "calculated_metric" or (
            pointer.startswith("/results/forecast/forecasts/") and "case" not in archive.results.get("forecast", {})
        )
        expected_sources = {path for path in canonical if path.startswith(fact.evidence_prefix)}
        if pointer in supplemental:
            submitted_ids = [item.id for item in source_list.values() if item.pointer in expected_sources]
        else:
            item = matches[0]
            submitted_ids = item.evidence_ids
            if item.type != fact.type:
                error("fact_type_mismatch", key)
            if (item.metric, item.value, item.event_id) != (fact.metric, fact.value, fact.event_id):
                error("value_or_identity_mismatch", key)
            if item.unit != fact.unit:
                error("unit_mismatch", key)
            if (item.evidence_pointer != fact.evidence_pointer or item.year != fact.year
                    or (item.period_end is not None and item.period_end != fact.period_end)
                    or (fact.type == "forecast" and item.period_end != fact.period_end)):
                error("claim_scope_mismatch", key)
            if item.verification_status != "supported":
                error("unresolved_claim", key)
        if not expected_sources or not submitted_ids:
            error("missing_evidence", key)
        used = []
        checked_snapshot = False
        for reference_id in submitted_ids:
            source = source_list.get(reference_id)
            if source is None:
                error("unknown_evidence_id", f"{key}/{reference_id}")
                continue
            used.append(source)
            if source.pointer not in expected_sources or canonical.get(source.pointer) != source.reference:
                error("unrelated_or_altered_evidence", f"{key}/{reference_id}")
            audit_reference(archive, source, allowed_snapshots, flagged, error)
            if warehouse_calculation and (not source.reference.get("snapshot_id") or not allowed_snapshots):
                error("missing_snapshot_identity", f"{key}/{reference_id}")
            if proof and source.reference.get("snapshot_id"):
                try:
                    proof.check(fact, source)
                except (KeyError, ValueError, TypeError, IndexError, ArithmeticError, AttributeError):
                    error("snapshot_value_or_scope_mismatch", f"{key}/{reference_id}")
                else:
                    checked_snapshot = True
        paths = [source.pointer for source in used]
        if len(paths) != len(set(paths)) or set(paths) != expected_sources:
            error("incomplete_evidence_set", key)
        try:
            if fact.evidence_pointer:
                context = resolve_pointer(replay.document, fact.evidence_pointer)
                if context["as_of"] != archive.plan.as_of.isoformat():
                    error("result_cutoff_mismatch", key)
                if context["data_kind"] != archive.plan.data_kind:
                    error("data_kind_mismatch", key)
            assurance, formula = replay.check(fact)
        except (KeyError, ValueError, TypeError, IndexError, ArithmeticError, AttributeError):
            error("calculation_replay_failed", key)
        else:
            if proof and checked_snapshot and warehouse_calculation:
                try:
                    proof.recompute(fact)
                except (duckdb.Error, OSError, KeyError, ValueError, TypeError, IndexError, ArithmeticError,
                        AttributeError, StopIteration):
                    error("snapshot_calculation_mismatch", key)
            if len(errors) == before:
                claims.append(VerifiedClaim(key, fact, tuple(used), assurance, formula, pointer in supplemental,
                                            checked_snapshot))

    valid_ids = {claim.id for claim in claims}
    document_ids = []
    expected_documents = {path for path in canonical if path.startswith("/results/documents/matches/")}
    document_paths = set()
    for source in source_list.values():
        if source.pointer not in expected_documents:
            continue
        before = len(errors)
        if canonical[source.pointer] != source.reference or source.pointer in document_paths:
            error("unrelated_or_altered_evidence", source.id)
        document_paths.add(source.pointer)
        audit_reference(archive, source, allowed_snapshots, flagged, error)
        if len(errors) == before:
            document_ids.append(source.id)
    if document_paths != expected_documents:
        error("incomplete_document_index", "/results/documents/matches")
    seen_notes = set()
    for index, note in enumerate(commentary.notes):
        location = f"/notes/{index}"
        text = unicodedata.normalize("NFKC", note.text)
        if REFERENCE_SYNTAX.search(text):
            error("untrusted_markup_or_inline_reference", location)
        if UNVERIFIED_QUANTITY.search(text):
            error("unverified_number_in_commentary", location)
        if UNVERIFIED_ASSERTION.search(text):
            error("unverified_assertion_in_commentary", location)
        if set(note.claim_ids) - valid_ids or len(set(note.claim_ids)) != len(note.claim_ids):
            error("invalid_commentary_claim_reference", location)
        identity = note.kind, text, note.claim_ids
        if identity in seen_notes:
            error("duplicate_commentary", location)
        seen_notes.add(identity)

    if archive.missing or archive.status != "COMPLETED":
        warnings.append({"code": "incomplete_research", "location": "/missing"})
    if not expected:
        warnings.append({"code": "no_quantitative_claims", "location": "/claims"})
    if flagged:
        warnings.append({"code": "source_quality_review", "location": "/results/quality"})
    if snapshot_paths and not warehouse:
        warnings.append({"code": "original_snapshot_unverified", "location": "/warehouse"})
    quantitative = [fact for fact in expected.values() if isinstance(fact.value, Decimal)]
    verified_quantitative = [claim for claim in claims if isinstance(claim.fact.value, Decimal)]
    expected_references = sum(len(claim.evidence_ids) for claim in archive.claims) + sum(
        sum(path.startswith(expected[pointer].evidence_prefix) for path in canonical) for pointer in supplemental)
    accepted_references = sum(len(claim.sources) for claim in claims)
    return claims, {
        "audit_version": "1.0.0", "run_id": archive.run_id, "as_of": archive.plan.as_of.isoformat(),
        "data_kind": archive.plan.data_kind, "status": "blocked" if errors else "review_required" if warnings else "pass",
        "errors": errors, "warnings": warnings,
        "coverage": {"quantitative_claims": len(quantitative), "verified_quantitative_claims": len(verified_quantitative),
                     "core_quantitative_claims": sum(fact.result_pointer not in supplemental for fact in quantitative),
                     "verified_core_quantitative_claims": sum(not claim.supplemental for claim in verified_quantitative),
                     "submitted_references": expected_references, "verified_references": accepted_references,
                     "recomputed_claims": sum(claim.assurance == "recomputed" for claim in claims),
                     "snapshot_verified_claims": sum(claim.snapshot_verified for claim in claims)},
        "claims": [{"id": claim.id, "type": claim.fact.type, "result_pointer": claim.fact.result_pointer,
                    "assurance": claim.assurance, "snapshot_verified": claim.snapshot_verified,
                    "evidence_ids": [item.id for item in claim.sources]}
                   for claim in claims],
        "document_evidence_ids": document_ids,
    }


def audit_reference(archive: Archive, source: SourceReference, snapshots: set, flagged: set, error):
    ref = source.reference
    document_source = ref.get("source")
    published = ref.get("published_at") or (
        document_source.get("published_on") if isinstance(document_source, dict) else None
    )
    available = ref.get("available_at") or ref.get("available_on") or published
    try:
        available_on = date.fromisoformat(available)
        if not available_on <= archive.plan.as_of or (published and date.fromisoformat(published) > available_on):
            error("future_or_inconsistent_evidence_date", source.id)
        if ref.get("period_end") and date.fromisoformat(ref["period_end"]) > available_on:
            error("future_or_inconsistent_evidence_date", source.id)
    except (TypeError, ValueError):
        error("invalid_evidence_date", source.id)
    if isinstance(document_source, dict) and document_source.get("data_kind") != archive.plan.data_kind:
        error("data_kind_mismatch", source.id)
    snapshot = ref.get("snapshot_id")
    if snapshot and snapshots and snapshot not in snapshots:
        error("snapshot_scope_mismatch", source.id)
    if (snapshot, ref.get("locator")) in flagged:
        error("flagged_source_for_claim", source.id)
    retrieved_by = (archive.scope or {}).get("retrieved_by")
    if retrieved_by and ref.get("retrieved_at"):
        try:
            if datetime.fromisoformat(ref["retrieved_at"]) > datetime.fromisoformat(retrieved_by):
                error("retrieval_cutoff_mismatch", source.id)
        except (TypeError, ValueError):
            error("invalid_evidence_date", source.id)
