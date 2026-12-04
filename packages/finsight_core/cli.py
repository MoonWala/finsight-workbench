import argparse
import codecs
import csv
import json
import sys
from datetime import date
from pathlib import Path
from zipfile import BadZipFile

import duckdb
from openpyxl.utils.exceptions import InvalidFileException

from finsight_core.contracts import DataKind
from finsight_core.metrics import calculate_metrics
from finsight_core.providers.file_provider import FileProvider
from finsight_core.storage import store_snapshot


def _write_json(value, *, stream=None, indent=2, default=None):
    stream = stream if stream is not None else sys.stdout
    encoding = stream.encoding
    legacy_encoding = encoding is not None and codecs.lookup(encoding).name not in ("utf-8", "utf-8-sig")
    # A redirected Windows console can write GBK while its parent decodes UTF-8.
    print(json.dumps(value, ensure_ascii=legacy_encoding, indent=indent, default=default), file=stream)


def main(argv=None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    try:
        if argv[:1] == ["report"]:
            from finsight_core.reporting.cli import report_command

            output, code = report_command(argv[1:])
            _write_json(output, default=str)
            return code
        if argv[:1] == ["mcp"]:
            from finsight_core.agent.mcp import mcp_command

            return mcp_command(argv[1:])
        if argv[:1] == ["agent"]:
            from finsight_core.agent.cli import agent_command

            output, code = agent_command(argv[1:])
            _write_json(output, default=str)
            return code
        if argv[:1] == ["forecast"]:
            from finsight_core.forecasting.cli import forecast_command

            _write_json(forecast_command(argv[1:]), default=str)
            return 0
        if argv[:1] == ["anomalies"]:
            from finsight_core.anomalies.cli import anomaly_command

            _write_json(anomaly_command(argv[1:]), default=str)
            return 0
        if argv[:1] == ["analysis"]:
            from finsight_core.analysis.cli import analysis_command

            output, code = analysis_command(argv[1:])
            _write_json(output, default=str)
            return code
        if argv[:1] == ["knowledge"]:
            from finsight_core.knowledge.cli import knowledge_command

            _write_json(knowledge_command(argv[1:]))
            return 0
        if argv[:1] == ["registry"]:
            from finsight_core.warehouse_cli import registry_command

            _write_json(registry_command(argv[1:]), default=str)
            return 0
        if argv[:1] == ["warehouse"]:
            from finsight_core.warehouse_cli import warehouse_command

            output, code = warehouse_command(argv[1:])
            _write_json(output, default=str)
            return code
        return _file_command(argv)
    except (OSError, ValueError, KeyError, ArithmeticError, csv.Error, BadZipFile, InvalidFileException, duckdb.Error) as error:
        _write_json({"status": "error", "message": str(error)}, stream=sys.stderr, indent=None)
        return 1


def _file_command(argv) -> int:
    parser = argparse.ArgumentParser(
        description="Analyze a local financial file.",
        epilog="Other commands: finsight warehouse, registry, knowledge, analysis, anomalies, forecast, agent, mcp, and report.",
    )
    parser.add_argument("file", type=Path)
    parser.add_argument("--sheet")
    parser.add_argument("--entity", required=True)
    parser.add_argument("--start", type=date.fromisoformat, default=date.min)
    parser.add_argument("--end", type=date.fromisoformat, default=date.max)
    parser.add_argument("--as-of", type=date.fromisoformat, required=True)
    parser.add_argument("--data-kind", type=DataKind, choices=list(DataKind), required=True)
    parser.add_argument("--origin", required=True, help="Source URL or description")
    parser.add_argument("--db", type=Path, required=True)
    args = parser.parse_args(argv)
    if args.file.resolve() == args.db.resolve():
        raise ValueError("database and input must use different paths")
    provider = FileProvider(args.file, args.data_kind, args.origin, args.sheet)
    if args.start > args.end:
        raise ValueError("start must be on or before end")
    observations = provider.get_financials(args.entity, date.min, args.end, args.as_of)
    metrics = [
        row for row in calculate_metrics(observations)
        if row["period_end"] >= args.start.isoformat()
    ]
    snapshot = store_snapshot(args.db, provider.source, provider.content, provider.observations)
    _write_json({
        "status": "ok" if metrics else "data_insufficient",
        "data_kind": args.data_kind.value,
        "source": provider.source.model_dump(mode="json"),
        "snapshot_id": snapshot,
        "as_of": args.as_of.isoformat(),
        "metrics": metrics,
    })
    return 0 if metrics else 2


if __name__ == "__main__":
    sys.exit(main())
