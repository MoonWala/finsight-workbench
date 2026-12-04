import json
from contextlib import contextmanager
from hashlib import sha256
from pathlib import Path

import duckdb

from finsight_core.contracts import FinancialRecord, Observation, REQUIRED_FINANCIAL_INPUTS, Source


def snapshot_payload(source: Source, content: bytes, rows: tuple[Observation, ...]) -> tuple[str, str]:
    if sha256(content).hexdigest() != source.sha256:
        raise ValueError("source changed during import")
    serialized = []
    for row in rows:
        payload = row.model_dump(mode="json")
        # Keep the original hash for rows without later supplemental financial fields.
        for field, definition in FinancialRecord.model_fields.items():
            if not definition.is_required() and field not in REQUIRED_FINANCIAL_INPUTS:
                if payload["financial"][field] is None:
                    del payload["financial"][field]
        serialized.append(payload)
    payload = json.dumps(
        {"source": source.model_dump(mode="json"), "rows": serialized},
        sort_keys=True, ensure_ascii=False, separators=(",", ":"),
    )
    return sha256(payload.encode("utf-8")).hexdigest(), payload


@contextmanager
def write_transaction(path: Path):
    path.parent.mkdir(parents=True, exist_ok=True)
    with duckdb.connect(str(path)) as connection:
        connection.begin()
        try:
            yield connection
        except BaseException:
            connection.rollback()
            raise
        else:
            connection.commit()


def initialize_raw(connection):
    connection.execute("""
        CREATE TABLE IF NOT EXISTS environment (
            singleton BOOLEAN PRIMARY KEY CHECK (singleton),
            data_kind VARCHAR NOT NULL
        )
    """)
    connection.execute("""
        CREATE TABLE IF NOT EXISTS source_snapshot (
            snapshot_id VARCHAR PRIMARY KEY,
            source_id VARCHAR NOT NULL,
            imported_at TIMESTAMPTZ DEFAULT current_timestamp,
            original_content BLOB NOT NULL,
            validated_payload JSON NOT NULL
        )
    """)


def ensure_data_kind(connection, data_kind):
    connection.execute(
        "INSERT INTO environment VALUES (true, ?) ON CONFLICT DO NOTHING",
        [data_kind.value],
    )
    stored_kind = connection.execute("SELECT data_kind FROM environment").fetchone()[0]
    if stored_kind != data_kind:
        raise ValueError(f"database is reserved for {stored_kind} data")


def insert_snapshot(connection, source: Source, content: bytes, snapshot_id: str, payload: str):
    ensure_data_kind(connection, source.data_kind)
    connection.execute("""
        INSERT INTO source_snapshot (snapshot_id, source_id, original_content, validated_payload)
        VALUES (?, ?, ?, ?) ON CONFLICT DO NOTHING
    """, [snapshot_id, source.source_id, content, payload])


def store_snapshot(path: Path, source: Source, content: bytes, rows: tuple[Observation, ...]) -> str:
    snapshot_id, payload = snapshot_payload(source, content, rows)
    with write_transaction(path) as connection:
        initialize_raw(connection)
        insert_snapshot(connection, source, content, snapshot_id, payload)
    return snapshot_id
