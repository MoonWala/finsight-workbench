import argparse
from datetime import date, datetime
from hashlib import sha256
from pathlib import Path

from finsight_core.analysis.attribution import AttributionCase, attribute
from finsight_core.analysis.company import analyze_company
from finsight_core.analysis.industry import (
    ConcentrationCase, MarketCase, SupplyCase, concentration, market_size, supply_balance,
)
from finsight_core.analysis.peers import Profiles, benchmark
from finsight_core.knowledge.packs import resolve_pack
from finsight_core.warehouse import WarehouseProvider


CASE_MODELS = {
    "market": (MarketCase, market_size),
    "supply": (SupplyCase, supply_balance),
    "concentration": (ConcentrationCase, concentration),
    "attribution": (AttributionCase, attribute),
}


def _financial_options(parser):
    parser.add_argument("--db", type=Path, required=True)
    parser.add_argument("--entity", required=True)
    parser.add_argument("--start", type=date.fromisoformat)
    parser.add_argument("--end", type=date.fromisoformat, required=True)
    parser.add_argument("--as-of", type=date.fromisoformat, required=True)
    parser.add_argument("--period", choices=("annual", "ytd", "quarterly", "ttm"), default="annual")
    parser.add_argument("--consolidation", choices=("consolidated", "parent"), default="consolidated")
    parser.add_argument("--retrieved-by", type=datetime.fromisoformat)
    parser.add_argument("--snapshot", action="append", default=[])


def analysis_command(argv: list[str]) -> tuple[dict, int]:
    parser = argparse.ArgumentParser(prog="finsight analysis", description="Reproducible industry and company analysis")
    sub = parser.add_subparsers(dest="command", required=True)
    for command in CASE_MODELS:
        sub.add_parser(command).add_argument("case", type=Path)
    _financial_options(sub.add_parser("company", help="Calculate company indicators from stored disclosures"))
    peers = sub.add_parser("peers", help="Compare explicitly selected peers")
    _financial_options(peers)
    peers.add_argument("--peer", action="append", required=True)
    peers.add_argument("--profiles", type=Path)
    args = parser.parse_args(argv)

    if args.command in CASE_MODELS:
        schema, calculate = CASE_MODELS[args.command]
        payload = args.case.read_bytes()
        case = schema.model_validate_json(payload.decode("utf-8-sig"))
        pack = resolve_pack(case.context.industry)
        applied_pack = pack["specialized"] or pack["generic"]
        return {
            "analysis": args.command, "engine_version": "1.0.0", "input_sha256": sha256(payload).hexdigest(),
            "research_pack": {"id": applied_pack["industry_id"], "version": applied_pack["version"]},
            "input": case.model_dump(mode="json"), "result": calculate(case),
        }, 0

    provider = WarehouseProvider(args.db, tuple(args.snapshot), args.retrieved_by)
    periods = (args.end, args.as_of, args.period, args.consolidation, args.start)
    if args.command == "peers":
        profiles = Profiles.model_validate_json(args.profiles.read_text(encoding="utf-8-sig")) if args.profiles else None
        result = benchmark(provider, args.entity, tuple(args.peer), *periods, profiles=profiles)
    else:
        result = analyze_company(provider, args.entity, *periods)
    result.update(analysis=args.command, engine_version="1.0.0",
                  retrieved_by=args.retrieved_by.isoformat() if args.retrieved_by else None,
                  requested_snapshot_ids=args.snapshot)
    return result, 0 if result["status"] == "ok" else 2
