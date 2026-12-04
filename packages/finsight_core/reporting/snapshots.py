import json
from datetime import date, datetime
from pathlib import Path

import duckdb

from finsight_core.agent.contracts import WarehouseForecast
from finsight_core.analysis.company import analyze_company
from finsight_core.contracts import Observation, Source
from finsight_core.governance import FINANCIAL_FIELDS, normalize_amount
from finsight_core.forecasting.series import Model, predict
from finsight_core.forecasting.warehouse_input import from_warehouse
from finsight_core.reporting.contracts import Archive, Fact, SourceReference
from finsight_core.reporting.facts import number, resolve_pointer
from finsight_core.storage import snapshot_payload
from finsight_core.warehouse import WarehouseProvider


class SnapshotProof:
    """Verify calculation inputs against the existing warehouse RAW layer."""

    def __init__(self, database: Path, archive: Archive, snapshot_ids: set[str]):
        self.archive = archive
        self.rows = {}
        scope = archive.scope or {}
        retrieved = scope.get("retrieved_by")
        self.provider = WarehouseProvider(database, tuple(scope.get("snapshot_ids") or ()),
                                          datetime.fromisoformat(retrieved) if retrieved else None)
        self.replays = {}
        with duckdb.connect(str(database), read_only=True) as db:
            environment = db.execute("SELECT data_kind FROM environment WHERE singleton = true").fetchone()
            if environment != (archive.plan.data_kind.value,):
                raise ValueError("warehouse and run data kind must match")
            rows = db.execute("""
                SELECT snapshot_id, source_id, original_content, validated_payload
                FROM source_snapshot WHERE snapshot_id IN (SELECT unnest(?::VARCHAR[]))
            """, [sorted(snapshot_ids)]).fetchall()
        for sid, source_id, content, payload in rows:
            decoded = json.loads(payload)
            source = Source.model_validate(decoded["source"])
            observations = tuple(Observation.model_validate(row) for row in decoded["rows"])
            if source.data_kind != archive.plan.data_kind or source.source_id != source_id:
                raise ValueError("invalid warehouse raw source identity")
            reproduced, _ = snapshot_payload(source, bytes(content), observations)
            if reproduced != sid:
                raise ValueError("raw snapshot contents differ from the warehouse snapshot ID")
            self.rows[sid] = {item.locator: item for item in observations}

    def check(self, fact: Fact, source: SourceReference):
        reference = source.reference
        observation = self.rows[reference["snapshot_id"]][reference["locator"]]
        record = observation.financial
        if observation.source.source_id != reference["source_id"]:
            raise ValueError("raw source ID mismatch")
        expected = record.model_dump(mode="json")
        if (reference.get("available_at") or reference.get("available_on")) != expected["available_at"]:
            raise ValueError("raw availability mismatch")
        for attribute in ("period_start", "period_end", "period_type", "revision_id", "unit", "currency", "published_at"):
            if attribute in reference and reference[attribute] != expected[attribute]:
                raise ValueError("raw financial scope mismatch")
        if "field" in reference:
            name = reference["field"]
            if name not in FINANCIAL_FIELDS or getattr(record, name) != number(reference["raw_value"]):
                raise ValueError("raw financial value mismatch")
        elif fact.type == "forecast" and "/training/" in source.pointer:
            node = resolve_pointer({"results": self.archive.results}, source.pointer.rsplit("/", 1)[0])
            if fact.metric not in FINANCIAL_FIELDS:
                raise ValueError("warehoused forecasts must use a registered raw financial field")
            value = normalize_amount(getattr(record, fact.metric), record.unit)
            if (value != number(node["value"]) or node["period_end"] != expected["period_end"]
                    or node["revision_id"] != expected["revision_id"]):
                raise ValueError("forecast training differs from raw financial value")
        sector = self.archive.plan.financial
        if sector and fact.type in ("calculated_metric", "forecast"):
            entity = fact.label if fact.result_pointer.startswith("/results/peers/peers/") else self.archive.plan.target
            if record.entity_id != entity or record.consolidation != sector["consolidation"]:
                raise ValueError("raw row came from a different entity or consolidation")

    def recompute(self, fact: Fact):
        archive = {"results": self.archive.results}
        as_of = self.archive.plan.as_of
        if fact.type == "calculated_metric":
            path = fact.result_pointer.split("/metrics/")[0]
            section = resolve_pointer(archive, path)
            if path not in self.replays:
                start = date.fromisoformat(section["period_start"])
                self.replays[path] = analyze_company(
                    self.provider, section["entity_id"], fact.period_end, as_of, section["period_type"],
                    section["consolidation"], start,
                )
            result = next(row for row in self.replays[path]["metrics"] if row["metric_id"] == fact.metric)
            archived = resolve_pointer(archive, fact.result_pointer)
            if (number(result["value"]) != fact.value or result["unit"] != fact.unit
                    or self.input_fields(result["inputs"]) != self.input_fields(archived["inputs"])):
                raise ValueError("original warehouse recalculation differs from archived result")
        elif fact.type == "forecast" and "warehouse_query" in self.archive.results["forecast"]:
            if "forecast" not in self.replays:
                query = WarehouseForecast.model_validate(self.archive.results["forecast"]["warehouse_query"])
                case = from_warehouse(self.provider, query.entity_id, query.metric, query.start or date.min, query.end,
                                      query.as_of, query.period_type, query.consolidation, query.horizon, Model(method="naive"))
                self.replays["forecast"] = predict(case)
            expected = self.replays["forecast"]
            target = fact.period_end.isoformat()
            row = next(row for row in expected["forecasts"] if row["target_period"] == target)
            if number(row["prediction"]) != fact.value or expected["unit"] != fact.unit:
                raise ValueError("warehouse forecast recalculation differs from archived result")

    @staticmethod
    def input_fields(rows: list[dict]) -> set:
        return {(row["snapshot_id"], row["locator"], row["field"], row["coefficient"])
                for row in rows}
