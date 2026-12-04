import json
from datetime import date
from hashlib import sha256
from pathlib import Path

import duckdb

from finsight_core.anomalies.contracts import ReviewInput
from finsight_core.contracts import DataKind
from finsight_core.storage import ensure_data_kind, initialize_raw, write_transaction


def report_id(report: dict) -> str:
    payload = json.dumps({key: value for key, value in report.items() if key != "run_id"},
                         sort_keys=True, ensure_ascii=False, default=str)
    return sha256(payload.encode("utf-8")).hexdigest()


def save_run(db: Path, report: dict) -> str:
    run_id = report_id(report)
    payload = json.dumps(report, ensure_ascii=False, default=str)
    with write_transaction(db) as connection:
        initialize_raw(connection)
        ensure_data_kind(connection, DataKind(report["data_kind"]))
        connection.execute("""
            CREATE TABLE IF NOT EXISTS anomaly_run (
                run_id VARCHAR PRIMARY KEY, entity_id VARCHAR NOT NULL, target_period DATE NOT NULL,
                as_of DATE NOT NULL, report JSON NOT NULL
            )
        """)
        connection.execute("""
            INSERT INTO anomaly_run VALUES (?, ?, ?, ?, ?) ON CONFLICT DO NOTHING
        """, [run_id, report["entity_id"], report["target_period"], report["as_of"], payload])
    return run_id


def get_run(db: Path, run_id: str) -> dict:
    with duckdb.connect(str(db), read_only=True) as connection:
        row = connection.execute("SELECT report FROM anomaly_run WHERE run_id = ?", [run_id]).fetchone()
    if row is None:
        raise ValueError("anomaly run not found")
    return json.loads(row[0])


def review_event(report: dict, review: ReviewInput) -> dict:
    event = next((item for item in report.get("events", []) if item["event_id"] == review.event_id), None)
    if event is None:
        raise ValueError("event ID does not exist in screening report")
    if review.data_kind != event["data_kind"]:
        raise ValueError("review and screening report must use the same data kind")
    if review.reviewed_as_of < date.fromisoformat(event["as_of"]):
        raise ValueError("review date must not precede the screening date")
    questions = {row["question_id"]: dict(row) for row in event.get("hypotheses", [])}
    if not questions:
        raise ValueError("this event has no structured rule hypotheses")
    keys = set()
    for finding in review.findings:
        question = questions.get(finding.question_id)
        if question is None or finding.addresses not in question["required_checks"]:
            raise ValueError("finding must address a required check for an existing hypothesis")
        if finding.evidence.available_on > review.reviewed_as_of:
            raise ValueError("review evidence becomes available after review cutoff")
        key = (finding.question_id, finding.addresses, finding.evidence.source_id,
               finding.evidence.locator, finding.assessment)
        if key in keys:
            raise ValueError("duplicate review finding")
        keys.add(key)
        field = "supporting_evidence" if finding.assessment == "supports" else "contradicting_evidence"
        question[field] = [*question[field], finding.model_dump(mode="json")]
    for question in questions.values():
        support = question["supporting_evidence"]
        contradict = question["contradicting_evidence"]
        covered = {item["addresses"] for item in support + contradict}
        question["missing_checks"] = [item for item in question["required_checks"] if item not in covered]
        question["status"] = ("mixed_evidence" if support and contradict else "support_reported" if support else
                              "counterevidence_reported" if contradict else "needs_verification")
    return {"event_id": review.event_id, "screening_report_id": report_id(report), "data_kind": review.data_kind,
            "reviewed_as_of": review.reviewed_as_of.isoformat(), "hypotheses": list(questions.values())}
