import json
import os
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from tempfile import NamedTemporaryFile

import duckdb

from finsight_core.contracts import Capability, Observation, Source
from finsight_core.governance import FINANCIAL_FIELDS, inspect_snapshot, normalize_amount
from finsight_core.providers.base import DataProvider
from finsight_core.providers.file_provider import FileProvider
from finsight_core.registry import MetricDefinition, default_registry
from finsight_core.storage import initialize_raw, insert_snapshot, snapshot_payload, write_transaction


FACT_FIELDS = ", ".join(FINANCIAL_FIELDS)
EPOCH = datetime(1970, 1, 1, tzinfo=timezone.utc)


def _fact_columns(connection) -> set[str]:
    return {name for (name,) in connection.execute("""
        SELECT column_name FROM information_schema.columns
        WHERE table_schema = 'main' AND table_name = 'fact_financial'
    """).fetchall()}


def _fact_projection(connection) -> str:
    columns = _fact_columns(connection)
    return ", ".join(f"f.{field}" if field in columns else f"NULL::DECIMAL(38,12) AS {field}"
                     for field in FINANCIAL_FIELDS)


def _initialize(connection):
    initialize_raw(connection)
    financial_columns = ", ".join(f"{field} DECIMAL(38,12)" for field in FINANCIAL_FIELDS)
    connection.execute(f"""
        CREATE TABLE IF NOT EXISTS fact_financial (
            snapshot_id VARCHAR NOT NULL REFERENCES source_snapshot(snapshot_id),
            locator VARCHAR NOT NULL,
            entity_id VARCHAR NOT NULL,
            period_start DATE NOT NULL,
            period_end DATE NOT NULL,
            period_type VARCHAR NOT NULL,
            consolidation VARCHAR NOT NULL,
            published_at DATE NOT NULL,
            available_at DATE NOT NULL,
            revision_id VARCHAR NOT NULL,
            currency VARCHAR NOT NULL,
            reported_unit VARCHAR NOT NULL,
            {financial_columns},
            observation_payload JSON NOT NULL,
            PRIMARY KEY (snapshot_id, locator)
        )
    """)
    columns = _fact_columns(connection)
    for field in FINANCIAL_FIELDS:
        if field not in columns:
            connection.execute(f"ALTER TABLE fact_financial ADD COLUMN {field} DECIMAL(38,12)")
    connection.execute("""
        CREATE TABLE IF NOT EXISTS snapshot_audit (
            snapshot_id VARCHAR PRIMARY KEY REFERENCES source_snapshot(snapshot_id),
            status VARCHAR NOT NULL,
            report JSON NOT NULL
        )
    """)
    connection.execute("""
        CREATE TABLE IF NOT EXISTS dim_metric (
            metric_id VARCHAR NOT NULL,
            version VARCHAR NOT NULL,
            definition JSON NOT NULL,
            PRIMARY KEY (metric_id, version)
        )
    """)
    existing = {
        (metric_id, version): MetricDefinition.model_validate_json(definition)
        for metric_id, version, definition in connection.execute("SELECT * FROM dim_metric").fetchall()
    }
    for item in default_registry().metrics:
        key = (item.metric_id, item.version)
        if key in existing:
            if existing[key] != item:
                raise ValueError(f"metric definition changed without version bump: {key[0]} {key[1]}")
        else:
            connection.execute("INSERT INTO dim_metric VALUES (?, ?, ?)", [*key, item.model_dump_json()])


def _store_facts(connection, snapshot_id, rows, values, audit):
    records = []
    for observation, amounts in zip(rows, values, strict=True):
        row = observation.financial
        # DuckDB's Python Decimal binder drops positive exponents in this version.
        # Fixed-point strings cast losslessly to the destination DECIMAL columns.
        fixed_point = (format(value, "f") if value is not None else None for value in amounts)
        records.append((
            snapshot_id, observation.locator, row.entity_id, row.period_start, row.period_end,
            row.period_type, row.consolidation, row.published_at, row.available_at, row.revision_id,
            row.currency, row.unit, *fixed_point, observation.model_dump_json(),
        ))
    if records:
        placeholders = ", ".join("?" for _ in records[0])
        connection.executemany(f"""
            INSERT INTO fact_financial (
                snapshot_id, locator, entity_id, period_start, period_end, period_type, consolidation,
                published_at, available_at, revision_id, currency, reported_unit, {FACT_FIELDS},
                observation_payload
            ) VALUES ({placeholders})
        """, records)
    connection.execute(
        "INSERT INTO snapshot_audit VALUES (?, ?, ?)",
        [snapshot_id, audit["status"], json.dumps(audit, ensure_ascii=False)],
    )


def _backfill(connection) -> int:
    existing = connection.execute("""
        SELECT snapshot_id, original_content, validated_payload
        FROM source_snapshot ANTI JOIN snapshot_audit USING (snapshot_id)
        ORDER BY snapshot_id
    """).fetchall()
    for snapshot_id, content, payload in existing:
        try:
            data = json.loads(payload)
            source = Source.model_validate(data["source"])
            rows = tuple(Observation.model_validate(row) for row in data["rows"])
            if snapshot_payload(source, content, rows)[0] != snapshot_id:
                raise ValueError("snapshot checksum mismatch")
            values, audit = inspect_snapshot(source, rows)
        except (ValueError, KeyError, TypeError) as error:
            values, rows = [], ()
            audit = {
                "audit_version": "1.0.0", "status": "rejected",
                "issues": [{"code": "legacy_snapshot_unavailable", "detail": str(error)}],
            }
        _store_facts(connection, snapshot_id, rows, values, audit)
    return len(existing)


def migrate(path: Path) -> int:
    if not path.is_file():
        raise ValueError("warehouse database does not exist")
    with write_transaction(path) as connection:
        _initialize(connection)
        return _backfill(connection)


def ingest_file(path: Path, provider: FileProvider) -> dict:
    source, content, rows = provider.source, provider.content, provider.observations
    snapshot_id, payload = snapshot_payload(source, content, rows)
    values, audit = inspect_snapshot(source, rows)
    with write_transaction(path) as connection:
        _initialize(connection)
        insert_snapshot(connection, source, content, snapshot_id, payload)
        existing = connection.execute(
            "SELECT report FROM snapshot_audit WHERE snapshot_id = ?", [snapshot_id],
        ).fetchone()
        if existing is None:
            _store_facts(connection, snapshot_id, rows, values, audit)
        else:
            audit = json.loads(existing[0])
        _backfill(connection)
    return {"snapshot_id": snapshot_id, "data_kind": source.data_kind.value, "audit": audit}


def _read_connection(path: Path):
    return duckdb.connect(str(path), read_only=True)


def _require_initialized(connection):
    if not connection.execute("""
        SELECT count(*) FROM information_schema.tables
        WHERE table_schema = 'main' AND table_name = 'snapshot_audit'
    """).fetchone()[0]:
        raise ValueError("warehouse is not initialized; run warehouse migrate or ingest")


def list_snapshots(path: Path) -> list[dict]:
    with _read_connection(path) as connection:
        _require_initialized(connection)
        rows = connection.execute("""
            SELECT snapshot_id, source_id, epoch_us(imported_at), status, validated_payload->>'$.source.origin',
                   validated_payload->>'$.source.data_kind'
            FROM source_snapshot LEFT JOIN snapshot_audit USING (snapshot_id)
            ORDER BY imported_at, snapshot_id
        """).fetchall()
    return [
        {"snapshot_id": sid, "source_id": source, "retrieved_at": (EPOCH + timedelta(microseconds=stamp)).isoformat(),
         "status": status or "pending_migration", "origin": origin, "data_kind": kind}
        for sid, source, stamp, status, origin, kind in rows
    ]


def snapshot_audit(path: Path, snapshot_id: str, evaluated_on: date | None = None,
                   max_age_days: int | None = None) -> dict:
    if (evaluated_on is None) != (max_age_days is None) or (max_age_days is not None and max_age_days < 0):
        raise ValueError("freshness requires an evaluation date and non-negative maximum age")
    with _read_connection(path) as connection:
        _require_initialized(connection)
        row = connection.execute(
            "SELECT report FROM snapshot_audit WHERE snapshot_id = ?", [snapshot_id],
        ).fetchone()
        if row is None:
            raise ValueError("snapshot audit not found; check snapshot ID or run warehouse migrate")
        report = json.loads(row[0])
        if evaluated_on is not None:
            entities = connection.execute("""
                SELECT entity_id, max(available_at) FILTER (WHERE available_at <= ?)
                FROM fact_financial WHERE snapshot_id = ?
                GROUP BY entity_id ORDER BY entity_id
            """, [evaluated_on, snapshot_id]).fetchall()
            report["freshness"] = [
                {"entity_id": entity, "latest_available_at": latest,
                 "age_days": (evaluated_on - latest).days if latest else None,
                 "status": ("no_visible_record" if latest is None else
                            "stale" if (evaluated_on - latest).days > max_age_days else "fresh")}
                for entity, latest in entities
            ]
            report["freshness_evaluated_on"] = evaluated_on
            report["freshness_max_age_days"] = max_age_days
    return {"snapshot_id": snapshot_id, **report}


@dataclass(frozen=True)
class StoredObservation:
    observation: Observation
    snapshot_id: str
    retrieved_at: datetime


class WarehouseProvider(DataProvider):
    def __init__(self, path: Path, snapshot_ids: tuple[str, ...] = (), retrieved_by: datetime | None = None):
        if retrieved_by is not None and retrieved_by.utcoffset() is None:
            raise ValueError("retrieved-by must include a time-zone offset")
        self.path = path
        self.snapshot_ids = tuple(dict.fromkeys(snapshot_ids))
        self.retrieved_by = retrieved_by

    def capabilities(self) -> frozenset[Capability]:
        return frozenset({Capability.FINANCIALS})

    def get_financials(self, entity_id: str, start: date, end: date, as_of: date) -> tuple[Observation, ...]:
        return tuple(item.observation for item in self.select_financials(entity_id, start, end, as_of))

    def select_financials(self, entity_id: str, start: date, end: date, as_of: date,
                          *, consolidation: str | None = None) -> tuple[StoredObservation, ...]:
        if start > end:
            raise ValueError("start must be on or before end")
        with _read_connection(self.path) as connection:
            _require_initialized(connection)
            scopes = connection.execute("""
                SELECT snapshot_id, status FROM source_snapshot LEFT JOIN snapshot_audit USING (snapshot_id)
                WHERE len(?::VARCHAR[]) = 0 OR snapshot_id IN (SELECT unnest(?::VARCHAR[]))
            """, [self.snapshot_ids, self.snapshot_ids]).fetchall()
            missing = set(self.snapshot_ids) - {sid for sid, _ in scopes}
            if missing:
                raise ValueError(f"unknown snapshot IDs: {', '.join(sorted(missing))}")
            for sid, status in scopes:
                if status is None:
                    raise ValueError(f"snapshot {sid} requires warehouse migrate")
                if status == "rejected" and self.snapshot_ids:
                    raise ValueError(f"snapshot {sid} was rejected during migration; see warehouse audit")
            cutoff = self.retrieved_by.isoformat() if self.retrieved_by else None
            rows = connection.execute(f"""
                SELECT f.snapshot_id, f.observation_payload, epoch_us(s.imported_at), f.currency,
                       {_fact_projection(connection)}
                FROM fact_financial f JOIN source_snapshot s USING (snapshot_id)
                WHERE entity_id = ? AND period_end BETWEEN ? AND ? AND available_at <= ?
                  AND (?::VARCHAR IS NULL OR f.consolidation = ?)
                  AND (?::TIMESTAMPTZ IS NULL OR s.imported_at <= ?::TIMESTAMPTZ)
                  AND (len(?::VARCHAR[]) = 0 OR f.snapshot_id IN (SELECT unnest(?::VARCHAR[])))
                QUALIFY dense_rank() OVER (
                    PARTITION BY entity_id, period_start, period_end, period_type, consolidation
                    ORDER BY available_at DESC
                ) = 1
                ORDER BY period_start, period_end, period_type, consolidation,
                         published_at DESC, imported_at, f.snapshot_id, locator
            """, [entity_id, start, end, as_of, consolidation, consolidation, cutoff, cutoff,
                  self.snapshot_ids, self.snapshot_ids]).fetchall()

        selected = {}
        for sid, payload, stamp, *signature in rows:
            observation = Observation.model_validate_json(payload)
            stored = StoredObservation(observation, sid, EPOCH + timedelta(microseconds=stamp))
            key = observation.period_key
            existing = selected.get(key)
            if existing is None:
                selected[key] = (stored, signature)
            elif existing[1] != signature:
                row = observation.financial
                other = existing[0]
                raise ValueError(
                    f"conflicting financial observations for {row.entity_id} {row.period_end}"
                    f" ({row.period_type}, {row.consolidation}) available {row.available_at}: "
                    f"{other.snapshot_id} [{other.observation.locator}], {sid} [{observation.locator}]; "
                    "scope the query with --snapshot"
                )
        return tuple(item for item, _ in selected.values())

    def export_parquet(self, selected: tuple[StoredObservation, ...], output: Path) -> int:
        output = output.resolve()
        if output == self.path.resolve() or output.exists():
            raise ValueError("Parquet output already exists or is the warehouse database")
        output.parent.mkdir(parents=True, exist_ok=True)
        with NamedTemporaryFile(dir=output.parent, suffix=".parquet", delete=False) as temp:
            temporary = Path(temp.name)
        try:
            with _read_connection(self.path) as connection:
                connection.sql(f"""
                    WITH selected AS (
                        SELECT unnest(?::VARCHAR[]) AS snapshot_id, unnest(?::VARCHAR[]) AS locator
                    )
                    SELECT f.snapshot_id, s.source_id, s.imported_at AS retrieved_at, f.locator,
                           entity_id, period_start, period_end, period_type, consolidation, published_at,
                           available_at, revision_id, currency, reported_unit, 'unit' AS normalized_unit,
                           {_fact_projection(connection)}
                    FROM selected JOIN fact_financial f USING (snapshot_id, locator)
                    JOIN source_snapshot s USING (snapshot_id)
                    ORDER BY period_start, period_end, period_type, consolidation, f.snapshot_id, f.locator
                """, params=[[item.snapshot_id for item in selected],
                             [item.observation.locator for item in selected]]).write_parquet(str(temporary))
            os.link(temporary, output)
        finally:
            temporary.unlink(missing_ok=True)
        return len(selected)


def compare_snapshots(path: Path, left: str, right: str, entity: str, as_of: date) -> dict:
    if left == right:
        raise ValueError("comparison requires two different snapshots")
    previous, reference = (
        {item.observation.period_key: item.observation
         for item in WarehouseProvider(path, (sid,)).select_financials(entity, date.min, date.max, as_of)}
        for sid in (left, right)
    )
    differences = []
    compared_values = 0
    for key in sorted(previous.keys() | reference.keys()):
        first, second = previous.get(key), reference.get(key)
        record = first or second
        period = {
            "entity_id": record.financial.entity_id,
            "period_start": record.financial.period_start.isoformat(),
            "period_end": record.financial.period_end.isoformat(),
            "period_type": record.financial.period_type,
            "consolidation": record.financial.consolidation,
            "left_locator": first.locator if first else None,
            "right_locator": second.locator if second else None,
        }
        if first is None or second is None:
            differences.append({**period, "code": "missing_period"})
            continue
        a, b = first.financial, second.financial
        if a.currency != b.currency:
            differences.append({**period, "code": "currency_mismatch", "left": a.currency, "right": b.currency})
            continue
        for field in FINANCIAL_FIELDS:
            av = normalize_amount(getattr(a, field), a.unit)
            bv = normalize_amount(getattr(b, field), b.unit)
            if av is not None and bv is not None:
                compared_values += 1
            if av != bv:
                differences.append({
                    **period, "code": "missing_value" if av is None or bv is None else "value_mismatch",
                    "field": field, "currency": a.currency, "unit": "unit",
                    "left": str(av) if av is not None else None,
                    "right": str(bv) if bv is not None else None,
                })
    return {
        "status": "review" if differences else "match" if compared_values else "no_comparable_values",
        "left_snapshot_id": left, "right_snapshot_id": right, "as_of": as_of.isoformat(),
        "compared_values": compared_values, "differences": differences,
    }
