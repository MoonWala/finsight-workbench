import argparse
from datetime import date, datetime
from pathlib import Path

from finsight_core.contracts import DataKind
from finsight_core.metrics import calculate_metrics
from finsight_core.providers.file_provider import FileProvider
from finsight_core.registry import default_registry
from finsight_core.warehouse import (
    WarehouseProvider, compare_snapshots, ingest_file, list_snapshots, migrate, snapshot_audit,
)


def registry_command(argv: list[str]) -> dict:
    parser = argparse.ArgumentParser(prog="finsight registry", description="FinSight financial metric dictionary")
    parser.add_argument("--search", default="")
    parser.add_argument("--metric")
    parser.add_argument("--version")
    args = parser.parse_args(argv)
    if args.version and not args.metric:
        parser.error("--version requires --metric")
    if args.search and args.metric:
        parser.error("use --search or --metric")
    registry = default_registry()
    if args.metric:
        return {"metric": registry.get(args.metric, args.version).model_dump(mode="json")}
    return {"metrics": [item.model_dump(mode="json") for item in registry.search(args.search)]}


def warehouse_command(argv: list[str]) -> tuple[dict, int]:
    parser = argparse.ArgumentParser(prog="finsight warehouse", description="FinSight financial data warehouse")
    parser.add_argument("--db", type=Path, required=True)
    commands = parser.add_subparsers(dest="command", required=True)
    ingest = commands.add_parser("ingest", help="Validate and import a CSV or XLSX snapshot")
    ingest.add_argument("file", type=Path)
    ingest.add_argument("--sheet")
    ingest.add_argument("--data-kind", type=DataKind, choices=list(DataKind), required=True)
    ingest.add_argument("--origin", required=True)
    commands.add_parser("migrate", help="Build warehouse facts from existing Phase 0 snapshots")
    commands.add_parser("snapshots", help="List snapshot IDs, acquisition timestamps and audit status")
    audit = commands.add_parser("audit", help="Read a snapshot quality report")
    audit.add_argument("snapshot_id")
    audit.add_argument("--evaluated-on", type=date.fromisoformat)
    audit.add_argument("--max-age-days", type=int)
    compare = commands.add_parser("compare", help="Compare same-scope values in two snapshots")
    compare.add_argument("--left", required=True)
    compare.add_argument("--right", required=True)
    compare.add_argument("--entity", required=True)
    compare.add_argument("--as-of", type=date.fromisoformat, required=True)
    query = commands.add_parser("query", help="Replay financial records and metrics as of a date")
    query.add_argument("--entity", required=True)
    query.add_argument("--start", type=date.fromisoformat, default=date.min)
    query.add_argument("--end", type=date.fromisoformat, default=date.max)
    query.add_argument("--as-of", type=date.fromisoformat, required=True)
    query.add_argument("--retrieved-by", type=datetime.fromisoformat)
    query.add_argument("--snapshot", action="append", default=[])
    query.add_argument("--parquet", type=Path, help="Export the selected periods as normalized financial facts")
    args = parser.parse_args(argv)

    match args.command:
        case "ingest":
            if args.file.resolve() == args.db.resolve():
                raise ValueError("database and input must use different paths")
            provider = FileProvider(args.file, args.data_kind, args.origin, args.sheet)
            return ingest_file(args.db, provider), 0
        case "migrate":
            return {"migrated_snapshots": migrate(args.db)}, 0
        case "snapshots":
            return {"snapshots": list_snapshots(args.db)}, 0
        case "audit":
            return snapshot_audit(args.db, args.snapshot_id, args.evaluated_on, args.max_age_days), 0
        case "compare":
            return compare_snapshots(args.db, args.left, args.right, args.entity, args.as_of), 0
        case "query":
            return _query(args)


def _query(args) -> tuple[dict, int]:
    if args.start > args.end:
        raise ValueError("start must be on or before end")
    provider = WarehouseProvider(args.db, tuple(args.snapshot), args.retrieved_by)
    # Include the comparable year so --start does not remove a year-over-year input.
    baseline_start = date(args.start.year - 1, args.start.month, 1) if args.start.year > 1 else date.min
    stored = provider.select_financials(args.entity, baseline_start, args.end, args.as_of)
    selected = tuple(item for item in stored if item.observation.financial.period_end >= args.start)
    computed = calculate_metrics(tuple(item.observation for item in stored))
    metrics = [row for row in computed if row["period_end"] >= args.start.isoformat()]
    evidence = {(obj.observation.source.source_id, obj.observation.locator): obj for obj in stored}
    for row in metrics:
        for metric in row["metrics"]:
            for ref in metric["inputs"]:
                item = evidence[(ref["source_id"], ref["locator"])]
                ref.update(snapshot_id=item.snapshot_id, retrieved_at=item.retrieved_at.isoformat())
    result = {
        "status": "ok" if selected else "data_insufficient",
        "data_kind": stored[0].observation.source.data_kind if stored else None,
        "as_of": args.as_of.isoformat(),
        "retrieved_by": args.retrieved_by.isoformat() if args.retrieved_by else None,
        "replay_snapshot_ids": sorted({item.snapshot_id for item in stored}),
        "observations": [
            {**item.observation.model_dump(mode="json"), "snapshot_id": item.snapshot_id,
             "retrieved_at": item.retrieved_at.isoformat()}
            for item in selected
        ],
        "metrics": metrics,
    }
    if args.parquet is not None and selected:
        result["parquet_rows"] = provider.export_parquet(selected, args.parquet)
    return result, 0 if selected else 2
