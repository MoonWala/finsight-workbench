import json
from datetime import date
from decimal import Decimal, localcontext
from hashlib import sha256
from pathlib import Path
from typing import Annotated, Literal, Self

import duckdb
from pydantic import Field, model_validator

from finsight_core.anomalies.contracts import Reference
from finsight_core.contracts import Amount, Contract, DataKind, Identifier
from finsight_core.storage import ensure_data_kind, initialize_raw, write_transaction


class ObservationBase(Contract):
    entity_id: Identifier
    metric: Identifier
    period_end: date
    unit: Identifier
    scope: Identifier
    data_kind: DataKind
    version: Identifier
    value: Amount
    evidence: Reference


class Expected(ObservationBase):
    kind: Literal["forecast"]
    source_kind: Literal["internal_model", "analyst", "verified_consensus"]
    issued_on: date

    @model_validator(mode="after")
    def check_issue(self) -> Self:
        if self.issued_on > self.evidence.available_on:
            raise ValueError("forecast issuance is after source availability")
        return self


class Actual(ObservationBase):
    kind: Literal["actual"]
    initial_release_on: date

    @model_validator(mode="after")
    def check_release(self) -> Self:
        if not self.period_end <= self.initial_release_on <= self.evidence.available_on:
            raise ValueError("actual release and availability must follow period end")
        return self


Observation = Annotated[Expected | Actual, Field(discriminator="kind")]


class Batch(Contract):
    records: tuple[Observation, ...] = Field(min_length=1)


class Compare(Contract):
    entity_id: Identifier
    metric: Identifier
    period_end: date
    unit: Identifier
    scope: Identifier
    forecast_source_id: Identifier
    actual_source_id: Identifier
    as_of: date
    near_zero_floor: Annotated[Amount, Field(gt=0)]


def append(db: Path, batch: Batch) -> dict:
    keys, inserted = [], 0
    with write_transaction(db) as connection:
        initialize_raw(connection)
        connection.execute("""
            CREATE TABLE IF NOT EXISTS expectation_vintage (
                record_key VARCHAR PRIMARY KEY, entity_id VARCHAR NOT NULL, metric VARCHAR NOT NULL,
                period_end DATE NOT NULL, unit VARCHAR NOT NULL, scope VARCHAR NOT NULL, kind VARCHAR NOT NULL,
                source_id VARCHAR NOT NULL, available_on DATE NOT NULL, payload JSON NOT NULL,
                UNIQUE (entity_id, metric, period_end, unit, scope, kind, source_id, available_on)
            )
        """)
        for record in batch.records:
            ensure_data_kind(connection, record.data_kind)
            data = record.model_dump(mode="json")
            identity = (record.entity_id, record.metric, record.period_end.isoformat(), record.unit, record.scope,
                        record.kind, record.evidence.source_id, record.version)
            key = sha256(json.dumps(identity, ensure_ascii=False).encode()).hexdigest()
            prior = connection.execute(
                "SELECT payload FROM expectation_vintage WHERE record_key = ?", [key],
            ).fetchone()
            if prior is not None:
                if json.loads(prior[0]) != data:
                    raise ValueError("published version is immutable; insert a new version")
            else:
                connection.execute("""
                    INSERT INTO expectation_vintage VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """, [key, record.entity_id, record.metric, record.period_end, record.unit, record.scope,
                      record.kind, record.evidence.source_id, record.evidence.available_on,
                      json.dumps(data, ensure_ascii=False)])
                inserted += 1
            keys.append(key)
    return {"record_keys": keys, "inserted": inserted}


def surprise(db: Path, case: Compare) -> dict:
    with duckdb.connect(str(db), read_only=True) as connection:
        rows = connection.execute("""
            SELECT payload FROM expectation_vintage
            WHERE entity_id = ? AND metric = ? AND period_end = ? AND unit = ? AND scope = ?
              AND available_on <= ?
              AND ((kind = 'forecast' AND source_id = ?) OR (kind = 'actual' AND source_id = ?))
            ORDER BY available_on, record_key
        """, [case.entity_id, case.metric, case.period_end, case.unit, case.scope, case.as_of,
              case.forecast_source_id, case.actual_source_id]).fetchall()
    actuals, estimates = [], []
    for (payload,) in rows:
        data = json.loads(payload)
        if data["kind"] == "actual":
            actuals.append(Actual.model_validate(data))
        else:
            estimates.append(Expected.model_validate(data))
    releases = {row.initial_release_on for row in actuals}
    if len(releases) > 1:
        raise ValueError("actual versions disagree on the initial release date")
    if not actuals:
        return {"status": "missing_actual", "known_forecasts": [row.model_dump(mode="json") for row in estimates]}
    first_release = releases.pop()
    frozen = [row for row in estimates if row.evidence.available_on < first_release]
    answer = {
        "status": "ok" if frozen else "missing_pre_release_expectation",
        "initial_actual_release": first_release.isoformat(),
        "actual_vintages": [row.model_dump(mode="json") for row in actuals],
        "pre_release_forecasts": [row.model_dump(mode="json") for row in frozen],
        "post_release_versions": [row.model_dump(mode="json") for row in estimates if row not in frozen],
    }
    if frozen:
        with localcontext() as precision:
            precision.prec = 48
            expected = frozen[-1].value
            actual = actuals[-1].value
            difference = actual - expected
            answer.update(
                difference=difference, expected=expected, actual=actual,
                relative_surprise=(difference / abs(expected) if abs(expected) >= case.near_zero_floor else None),
                comparison_mode="relative" if abs(expected) >= case.near_zero_floor else "absolute",
                expectation_source_kind=frozen[-1].source_kind,
            )
    return answer
