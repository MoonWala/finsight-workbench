import argparse
from datetime import date, datetime
from hashlib import sha256
from pathlib import Path

from finsight_core.forecasting.expectations import Batch, Compare, append, surprise
from finsight_core.forecasting.industry import IndustryForecast, project_industry
from finsight_core.forecasting.operations import OperatingCase, project_operations
from finsight_core.forecasting.series import Backtest, Model, SeriesForecast, backtest, predict
from finsight_core.forecasting.valuation import DCFCase, PeersCase, Scenarios, comparables, dcf, dcf_scenarios
from finsight_core.forecasting.warehouse_input import from_warehouse
from finsight_core.warehouse import WarehouseProvider


CASES = {
    "series": (SeriesForecast, predict),
    "backtest": (Backtest, backtest),
    "operations": (OperatingCase, project_operations),
    "industry": (IndustryForecast, project_industry),
    "dcf": (DCFCase, dcf),
    "scenarios": (Scenarios, dcf_scenarios),
    "comparables": (PeersCase, comparables),
}


def forecast_command(argv: list[str]) -> dict:
    parser = argparse.ArgumentParser(prog="finsight forecast", description="Business forecasting and valuation")
    sub = parser.add_subparsers(dest="command", required=True)
    for name in CASES:
        sub.add_parser(name).add_argument("case", type=Path)
    for name in ("record", "surprise"):
        command = sub.add_parser(name)
        command.add_argument("--db", type=Path, required=True)
        command.add_argument("case", type=Path)
    warehouse = sub.add_parser("warehouse", help="Forecast an available annual or quarterly financial field")
    warehouse.add_argument("--db", type=Path, required=True)
    warehouse.add_argument("--entity", required=True)
    warehouse.add_argument("--metric", required=True)
    warehouse.add_argument("--start", type=date.fromisoformat, default=date.min)
    warehouse.add_argument("--origin", type=date.fromisoformat, required=True)
    warehouse.add_argument("--as-of", type=date.fromisoformat, required=True)
    warehouse.add_argument("--period", choices=("annual", "quarterly"), default="annual")
    warehouse.add_argument("--consolidation", choices=("consolidated", "parent"), default="consolidated")
    warehouse.add_argument("--retrieved-by", type=datetime.fromisoformat)
    warehouse.add_argument("--snapshot", action="append", default=[])
    warehouse.add_argument("--horizon", type=int, default=1)
    warehouse.add_argument("--method", default="naive")
    warehouse.add_argument("--alpha")
    warehouse.add_argument("--season-length", type=int)
    warehouse.add_argument("--max-history", type=int)
    args = parser.parse_args(argv)
    if args.command == "warehouse":
        provider = WarehouseProvider(args.db, tuple(args.snapshot), args.retrieved_by)
        model = Model(method=args.method, alpha=args.alpha, season_length=args.season_length, max_history=args.max_history)
        case = from_warehouse(provider, args.entity, args.metric, args.start, args.origin, args.as_of,
                              args.period, args.consolidation, args.horizon, model)
        return {"analysis": "warehouse_forecast", "model_version": "1.0.0", "data_kind": case.series.data_kind,
                "requested_snapshot_ids": args.snapshot,
                "retrieved_by": args.retrieved_by.isoformat() if args.retrieved_by else None, "result": predict(case)}
    payload = args.case.read_bytes()
    text = payload.decode("utf-8-sig")
    if args.command == "record":
        if args.case.resolve() == args.db.resolve():
            raise ValueError("input and expectation database must use different paths")
        return append(args.db, Batch.model_validate_json(text))
    if args.command == "surprise":
        case = Compare.model_validate_json(text)
        return {"query": case.model_dump(mode="json"), "result": surprise(args.db, case)}
    schema, calculate = CASES[args.command]
    case = schema.model_validate_json(text)
    data = case.model_dump(mode="json")
    # Results expose usable vintages only. The source digest supports replay without echoing future rows.
    if isinstance(case, (SeriesForecast, Backtest)):
        del data["series"]["observations"]
    if isinstance(case, PeersCase):
        del data["peers"]
    return {"model_version": "1.0.0", "analysis": args.command, "input_sha256": sha256(payload).hexdigest(),
            "input": data, "result": calculate(case)}
