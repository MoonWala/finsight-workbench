import csv
import json
from datetime import date, datetime, timedelta
from decimal import Decimal
from hashlib import sha256
from pathlib import Path

import duckdb
import pytest

from finsight_core.cli import main
from finsight_core.contracts import DataKind, REQUIRED_FINANCIAL_INPUTS
from finsight_core.governance import FINANCIAL_FIELDS, normalize_amount
from finsight_core.providers.file_provider import FileProvider
from finsight_core.registry import MetricRegistry, default_registry
from finsight_core.storage import store_snapshot
from finsight_core.warehouse import WarehouseProvider, ingest_file, list_snapshots, migrate, snapshot_audit


FIXTURE = Path(__file__).parent / "fixtures" / "synthetic_financials.csv"


def source_file(tmp_path, name, row_numbers, **changes):
    with FIXTURE.open() as file:
        rows = list(csv.DictReader(file))
    fields = list(rows[0]) + [key for key in changes if key not in rows[0]]
    path = tmp_path / name
    with path.open("w", newline="") as file:
        writer = csv.DictWriter(file, fieldnames=fields)
        writer.writeheader()
        writer.writerows({**rows[index], **changes} for index in row_numbers)
    return path


def load_snapshot(db, path, origin="Synthetic source"):
    provider = FileProvider(path, DataKind.TEST, origin)
    return ingest_file(db, provider)


def test_warehouse_query_uses_prior_snapshot_and_exports_normalized_parquet(tmp_path, capsys):
    db = tmp_path / "warehouse.duckdb"
    older = load_snapshot(db, source_file(tmp_path, "first.csv", [0]))
    newer = load_snapshot(db, source_file(
        tmp_path, "second.csv", [1], unit="ten_thousand", revenue="12500", operating_cost="7500",
        total_assets="22000", total_liabilities="11000", operating_cash_flow="1800", net_profit="1200",
    ))
    parquet = tmp_path / "financial.parquet"
    args = [
        "warehouse", "--db", str(db), "query", "--entity", "SYNTHETIC",
        "--start", "2024-01-01", "--as-of", "2025-04-01", "--parquet", str(parquet),
    ]
    assert main(args) == 0
    result = json.loads(capsys.readouterr().out)
    assert result["parquet_rows"] == 1
    assert set(result["replay_snapshot_ids"]) == {older["snapshot_id"], newer["snapshot_id"]}
    yoy = result["metrics"][0]["metrics"][0]
    assert Decimal(yoy["value"]) == Decimal("0.25")
    assert [item["snapshot_id"] for item in yoy["inputs"]] == [newer["snapshot_id"], older["snapshot_id"]]
    assert all(item["retrieved_at"].endswith("+00:00") for item in yoy["inputs"])
    with duckdb.connect() as conn:
        assert conn.execute(
            "SELECT revenue, reported_unit, normalized_unit, snapshot_id FROM read_parquet(?)", [str(parquet)]
        ).fetchall() == [(Decimal("125000000"), "ten_thousand", "unit", newer["snapshot_id"])]
    before = parquet.read_bytes()
    assert main(args) == 1
    assert "output already exists" in capsys.readouterr().err
    assert parquet.read_bytes() == before


def test_available_and_retrieved_cutoffs_are_independent(tmp_path):
    db = tmp_path / "warehouse.duckdb"
    original = load_snapshot(db, source_file(tmp_path, "original.csv", [1]))["snapshot_id"]
    stamp = datetime.fromisoformat(list_snapshots(db)[0]["retrieved_at"])
    revised = load_snapshot(db, source_file(tmp_path, "revision.csv", [2]))["snapshot_id"]
    scope = ("SYNTHETIC", date(2024, 1, 1), date(2024, 12, 31))
    assert WarehouseProvider(db).select_financials(*scope, date(2025, 6, 1))[0].snapshot_id == original
    assert WarehouseProvider(db).select_financials(*scope, date(2025, 6, 2))[0].snapshot_id == revised
    frozen = WarehouseProvider(db, retrieved_by=stamp)
    assert frozen.select_financials(*scope, date(2025, 6, 2))[0].snapshot_id == original
    too_early = WarehouseProvider(db, retrieved_by=stamp - timedelta(microseconds=1))
    assert too_early.get_financials(*scope, date(2025, 6, 2)) == ()
    with pytest.raises(ValueError, match="time-zone"):
        WarehouseProvider(db, retrieved_by=datetime(2026, 1, 1))


def test_migrate_phase0_and_keep_original_bytes_and_id(tmp_path):
    db = tmp_path / "legacy.duckdb"
    provider = FileProvider(FIXTURE, DataKind.TEST, "Synthetic Phase 0 fixture")
    legacy_rows = []
    for observation in provider.observations:
        row = observation.model_dump(mode="json")
        for new_field in set(FINANCIAL_FIELDS) - REQUIRED_FINANCIAL_INPUTS:
            del row["financial"][new_field]
        legacy_rows.append(row)
    legacy_payload = json.dumps(
        {"source": provider.source.model_dump(mode="json"), "rows": legacy_rows},
        sort_keys=True, ensure_ascii=False, separators=(",", ":"),
    )
    snapshot_id = sha256(legacy_payload.encode("utf-8")).hexdigest()
    assert store_snapshot(db, provider.source, provider.content, provider.observations) == snapshot_id
    assert migrate(db) == 1
    assert migrate(db) == 0
    assert ingest_file(db, provider)["snapshot_id"] == snapshot_id
    with duckdb.connect(str(db), read_only=True) as conn:
        assert conn.execute("SELECT original_content FROM source_snapshot").fetchall() == [(FIXTURE.read_bytes(),)]
        assert conn.execute("SELECT count(*) FROM fact_financial").fetchone() == (3,)
        assert conn.execute("SELECT count(*) FROM dim_metric").fetchone() == (len(default_registry().metrics),)


def test_same_day_conflict_is_reported_and_can_be_compared_or_scoped(tmp_path, capsys):
    db = tmp_path / "warehouse.duckdb"
    first = load_snapshot(db, source_file(tmp_path, "first.csv", [1]))["snapshot_id"]
    same = load_snapshot(db, source_file(
        tmp_path, "same.csv", [1], unit="ten_thousand", revenue="12500", operating_cost="7500",
        total_assets="22000", total_liabilities="11000", operating_cash_flow="1800", net_profit="1200",
    ))["snapshot_id"]
    prefix = ["warehouse", "--db", str(db)]
    common = ["--entity", "SYNTHETIC", "--as-of", "2025-04-01"]
    assert main([*prefix, "compare", "--left", first, "--right", same, *common]) == 0
    assert json.loads(capsys.readouterr().out)["status"] == "match"
    changed = load_snapshot(db, source_file(tmp_path, "changed.csv", [1], revenue="126"))["snapshot_id"]
    assert main([*prefix, "query", *common]) == 1
    error = json.loads(capsys.readouterr().err)["message"]
    assert "conflicting financial observations" in error and changed in error
    assert main([*prefix, "query", *common, "--snapshot", changed]) == 0
    assert json.loads(capsys.readouterr().out)["observations"][0]["financial"]["revenue"] == "126"
    assert main([*prefix, "compare", "--left", first, "--right", changed, *common]) == 0
    diff = json.loads(capsys.readouterr().out)["differences"]
    assert [item["field"] for item in diff] == ["revenue"]
    assert Decimal(diff[0]["right"]) == Decimal("126000000")


def test_audit_checks_balance_structure_duration_missing_and_freshness(tmp_path):
    db = tmp_path / "warehouse.duckdb"
    file = source_file(
        tmp_path, "review.csv", [1], period_type="quarterly",
        total_equity="109", current_assets="110", non_current_assets="109", net_profit="",
    )
    result = load_snapshot(db, file)
    assert result["audit"]["status"] == "review"
    report = snapshot_audit(db, result["snapshot_id"], date(2025, 6, 30), 10)
    assert {issue["code"] for issue in report["issues"]} == {
        "balance_mismatch", "asset_components_mismatch", "period_duration_review", "missing_financial_fields",
    }
    assert report["checks"]["reconciliations"]["balance"]["checked"] == 1
    assert report["freshness"][0]["status"] == "stale"
    assert snapshot_audit(db, result["snapshot_id"], date(2025, 3, 1), 10)["freshness"][0]["status"] == "no_visible_record"


@pytest.mark.parametrize("value,unit,expected", [
    ("0.00000000000001", "million", "0.00000001"),
    ("-255.12500000", "ten_thousand", "-2551250"),
    ("99999999999999999999999999.999999999999", "unit", "99999999999999999999999999.999999999999"),
])
def test_exact_normalization(value, unit, expected):
    assert normalize_amount(Decimal(value), unit) == Decimal(expected)


def test_storage_preserves_largest_supported_decimal(tmp_path):
    db = tmp_path / "warehouse.duckdb"
    maximum = "99999999999999999999999999.999999999999"
    load_snapshot(db, source_file(tmp_path, "large.csv", [1], unit="unit", revenue=maximum))
    with duckdb.connect(str(db), read_only=True) as conn:
        assert conn.execute("SELECT revenue FROM fact_financial").fetchone() == (Decimal(maximum),)


def test_reject_precision_loss_duplicates_and_wrong_data_kind_atomically(tmp_path):
    db = tmp_path / "warehouse.duckdb"
    load_snapshot(db, FIXTURE)
    with pytest.raises(ValueError, match="without rounding"):
        load_snapshot(db, source_file(tmp_path, "precision.csv", [1], unit="unit", revenue="1e-13"))
    with pytest.raises(ValueError, match="duplicate revision"):
        load_snapshot(db, source_file(tmp_path, "duplicates.csv", [1, 1]))
    with pytest.raises(ValueError, match="published_at must be an ISO date"):
        load_snapshot(db, source_file(tmp_path, "epoch.csv", [1], published_at="1743292800"))
    with pytest.raises(ValueError, match="reserved for test"):
        ingest_file(db, FileProvider(FIXTURE, DataKind.REAL, "Wrong data kind"))
    assert len(list_snapshots(db)) == 1


def test_registry_search_and_versioned_lineage(capsys):
    assert main(["registry", "--metric", "gross_margin", "--version", "1.0.0"]) == 0
    result = json.loads(capsys.readouterr().out)
    assert result["metric"]["input_metrics"] == ["revenue", "operating_cost"]
    assert main(["registry", "--search", "资产负债率"]) == 0
    assert [item["metric_id"] for item in json.loads(capsys.readouterr().out)["metrics"]] == ["debt_asset_ratio"]
    registry = default_registry()
    with pytest.raises(ValueError, match="duplicate metric"):
        MetricRegistry(metrics=(registry.metrics[0], registry.metrics[0]))
