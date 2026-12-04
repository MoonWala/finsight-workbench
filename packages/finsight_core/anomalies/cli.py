import argparse
import json
from datetime import date, datetime
from hashlib import sha256
from pathlib import Path

from finsight_core.anomalies.contracts import ReviewInput, ScreeningCase, TimeSeriesTest
from finsight_core.anomalies.engine import screen
from finsight_core.anomalies.rules import rulebook
from finsight_core.anomalies.warehouse_input import warehouse_case
from finsight_core.anomalies.workflow import get_run, report_id, review_event, save_run
from finsight_core.warehouse import WarehouseProvider


def _publish(case: ScreeningCase, db: Path | None, **metadata) -> dict:
    report = {**screen(case), **metadata}
    run_id = save_run(db, report) if db is not None else report_id(report)
    return {**report, "run_id": run_id}


def anomaly_command(argv: list[str]) -> dict:
    parser = argparse.ArgumentParser(prog="finsight anomalies", description="Fundamental anomaly screening and review")
    commands = parser.add_subparsers(dest="command", required=True)
    catalog = commands.add_parser("rules", help="List versioned screening rules")
    catalog.add_argument("--category", choices=("financial", "industry", "valuation"))
    external = commands.add_parser("screen", help="Screen a point-in-time JSON panel")
    external.add_argument("case", type=Path)
    external.add_argument("--save-db", type=Path)
    warehouse = commands.add_parser("warehouse", help="Screen reported financials from DuckDB")
    warehouse.add_argument("--db", type=Path, required=True)
    warehouse.add_argument("--entity", required=True)
    warehouse.add_argument("--industry", required=True)
    warehouse.add_argument("--end", type=date.fromisoformat, required=True)
    warehouse.add_argument("--as-of", type=date.fromisoformat, required=True)
    warehouse.add_argument("--period", choices=("annual", "quarterly", "ttm"), default="quarterly")
    warehouse.add_argument("--consolidation", choices=("consolidated", "parent"), default="consolidated")
    warehouse.add_argument("--snapshot", action="append", default=[])
    warehouse.add_argument("--retrieved-by", type=datetime.fromisoformat)
    warehouse.add_argument("--rule", action="append")
    warehouse.add_argument("--series")
    warehouse.add_argument("--min-movement")
    warehouse.add_argument("--window", type=int, default=12)
    warehouse.add_argument("--min-history", type=int, default=6)
    warehouse.add_argument("--cusum-span", type=int)
    warehouse.add_argument("--save", action="store_true")
    get = commands.add_parser("get", help="Read an archived screening run")
    get.add_argument("--db", type=Path, required=True)
    get.add_argument("run_id")
    review = commands.add_parser("review", help="Record support, counterevidence and remaining data gaps")
    review.add_argument("report", type=Path)
    review.add_argument("findings", type=Path)
    args = parser.parse_args(argv)
    match args.command:
        case "rules":
            return {"engine_version": "1.0.0", "rules": [item.model_dump(mode="json") for item in rulebook().values()
                                                        if args.category is None or item.category == args.category]}
        case "screen":
            payload = args.case.read_bytes()
            if args.save_db and args.save_db.resolve() == args.case.resolve():
                raise ValueError("case file and database must use different paths")
            return _publish(ScreeningCase.model_validate_json(payload.decode("utf-8-sig")), args.save_db,
                            input_sha256=sha256(payload).hexdigest())
        case "warehouse":
            tests = ()
            if (args.series is None) != (args.min_movement is None) or (args.cusum_span and not args.series):
                raise ValueError("a time-series test requires --series and --min-movement")
            if args.series:
                tests = (TimeSeriesTest(metric=args.series, min_movement=args.min_movement, window=args.window,
                                        min_history=args.min_history, cusum_span=args.cusum_span),)
            provider = WarehouseProvider(args.db, tuple(args.snapshot), args.retrieved_by)
            case = warehouse_case(provider, args.entity, args.industry, args.end, args.as_of, args.period,
                                  args.consolidation, None if args.rule is None else tuple(args.rule),
                                  tests, max(16, args.window + (args.cusum_span or 1)))
            return _publish(case, args.db if args.save else None,
                            retrieved_by=args.retrieved_by.isoformat() if args.retrieved_by else None,
                            requested_snapshot_ids=args.snapshot,
                            replay_snapshot_ids=sorted({ref.snapshot_id for frame in case.frames
                                                        for point in frame.points for ref in point.evidence
                                                        if ref.snapshot_id}))
        case "get":
            return {**get_run(args.db, args.run_id), "run_id": args.run_id}
        case "review":
            report = json.loads(args.report.read_text(encoding="utf-8-sig"))
            return review_event(report, ReviewInput.model_validate_json(args.findings.read_text(encoding="utf-8-sig")))
