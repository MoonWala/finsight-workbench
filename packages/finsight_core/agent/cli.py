import argparse
import json
from pathlib import Path
from tempfile import NamedTemporaryFile

from finsight_core.agent.contracts import ResearchPlan, ResearchRequest, Sources
from finsight_core.agent.planning import data_requirements, plan_request
from finsight_core.agent.tools import ResearchError
from finsight_core.agent.workflow import run_research
from finsight_core.contracts import DataKind


EXIT_CODES = {"COMPLETED": 0, "PARTIAL_SUCCESS": 2, "DATA_INSUFFICIENT": 2, "WAITING_FOR_USER": 2,
              "PERMISSION_REQUIRED": 1, "FAILED": 1, "CANCELLED": 130}


def source_options(parser: argparse.ArgumentParser):
    parser.add_argument("--data-kind", type=DataKind, choices=list(DataKind), required=True)
    parser.add_argument("--warehouse", type=Path)
    parser.add_argument("--documents", type=Path)


def sources_from(args) -> Sources:
    return Sources(args.data_kind, args.warehouse.resolve() if args.warehouse else None,
                   args.documents.resolve() if args.documents else None)


def archive_run(report: dict, directory: Path) -> Path:
    directory.mkdir(parents=True, exist_ok=True)
    target = directory / f"{report['run_id']}.json"
    with NamedTemporaryFile(dir=directory, suffix=".tmp", delete=False) as handle:
        temporary = Path(handle.name)
    try:
        temporary.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        temporary.replace(target)
    finally:
        temporary.unlink(missing_ok=True)
    return target


def agent_command(argv: list[str]) -> tuple[dict, int]:
    parser = argparse.ArgumentParser(prog="finsight agent", description="Plan and execute local research.")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("schema", help="Print the structured research-plan JSON Schema")
    plan = commands.add_parser("plan", help="Interpret a natural-language request")
    plan.add_argument("--data-kind", type=DataKind, choices=list(DataKind), required=True)
    plan.add_argument("request")
    run = commands.add_parser("run", help="Run a natural-language request or a reviewed plan")
    source_options(run)
    mode = run.add_mutually_exclusive_group(required=True)
    mode.add_argument("--request")
    mode.add_argument("--plan", type=Path)
    run.add_argument("--output-dir", type=Path, default=Path("research_outputs/agent"))
    args = parser.parse_args(argv)
    if args.command == "schema":
        return ResearchPlan.model_json_schema(), 0
    try:
        if args.command == "plan":
            text = ResearchRequest(request=args.request).request
            request = plan_request(text, args.data_kind)
            return {"status": "PLANNED", "plan": request.model_dump(mode="json"),
                    "data_requirements": data_requirements(request)}, 0
        if args.plan:
            request = ResearchPlan.model_validate_json(args.plan.read_text(encoding="utf-8-sig"))
        else:
            text = ResearchRequest(request=args.request).request
            request = plan_request(text, args.data_kind)
        report = run_research(request, sources_from(args), input_mode="structured" if args.plan else "local_natural_language")
    except ResearchError as error:
        status = "PERMISSION_REQUIRED" if error.status == "permission_required" else "WAITING_FOR_USER"
        return {"status": status, "message": str(error)}, EXIT_CODES[status]
    archive = archive_run(report, args.output_dir.resolve())
    return {**report, "archive_path": str(archive)}, EXIT_CODES[report["status"]]
