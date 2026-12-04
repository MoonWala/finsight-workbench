import argparse
import json
import sys
from pathlib import Path
from typing import BinaryIO, Literal

from finsight_core.agent.cli import archive_run, source_options, sources_from
from finsight_core.agent.contracts import ResearchPlan, ResearchRequest, Sources
from finsight_core.agent.planning import data_requirements, plan_request
from finsight_core.agent.tools import ResearchError, Tool, Toolkit
from finsight_core.agent.workflow import run_research
from finsight_core.reporting.mcp import register_reporting


VERSIONS = ("2025-11-25", "2025-06-18")
MAX_MESSAGE = 8 * 1024 * 1024


class MCPResearchRequest(ResearchRequest):
    detail: Literal["summary", "full"] = "summary"


class MCPResearchPlan(ResearchPlan):
    detail: Literal["summary", "full"] = "summary"


class RPCError(ValueError):
    def __init__(self, code: int, message: str):
        super().__init__(message)
        self.code = code


class Session:
    def __init__(self, sources: Sources, output_dir: Path | None = None):
        self.toolkit = Toolkit(sources)
        self.sources = sources
        self.output_dir = output_dir
        self.version = None
        self.ready = False
        self.toolkit.tools.update({
            "plan_research": Tool(ResearchRequest, "Interpret a local Chinese or English research request.",
                                  self.plan),
            "run_research": Tool(MCPResearchPlan, "Run a reviewed plan with an evidence summary. Use detail=full for the full run.",
                                 self.from_plan),
            "research_from_text": Tool(MCPResearchRequest, "Run a natural-language FinSight request locally.",
                                       self.from_text),
        })
        register_reporting(self.toolkit)

    def plan(self, request: ResearchRequest) -> dict:
        plan = plan_request(request.request, self.sources.data_kind)
        return {"status": "PLANNED", "plan": plan.model_dump(mode="json"), "data_requirements": data_requirements(plan)}

    def run(self, plan: ResearchPlan, input_mode: str, detail: str) -> dict:
        report = run_research(plan, self.sources, input_mode=input_mode)
        if self.output_dir:
            archive_run(report, self.output_dir)
            report["archived"] = True
        if detail == "full":
            return report
        used_ids = {item for claim in report["claims"] for item in claim["evidence_ids"]}
        return {**{key: value for key, value in report.items() if key not in ("results", "evidence")},
                "result_sections": list(report["results"]),
                "evidence": [item for item in report["evidence"] if item["id"] in used_ids]}

    def from_plan(self, request: MCPResearchPlan) -> dict:
        plan = ResearchPlan.model_validate(request.model_dump(exclude={"detail"}))
        return self.run(plan, "structured", request.detail)

    def from_text(self, request: MCPResearchRequest) -> dict:
        try:
            plan = plan_request(request.request, self.sources.data_kind)
        except ResearchError as error:
            return {"status": "WAITING_FOR_USER", "message": str(error)}
        return self.run(plan, "local_natural_language", request.detail)

    def dispatch(self, method: str, params: dict) -> dict:
        if method == "ping":
            return {}
        if method == "initialize":
            requested = params.get("protocolVersion")
            if self.version or not isinstance(requested, str) or not isinstance(params.get("clientInfo"), dict) or (
                not isinstance(params.get("capabilities"), dict)
            ):
                raise RPCError(-32602, "Invalid initialize parameters.")
            self.version = requested if requested in VERSIONS else VERSIONS[0]
            return {"protocolVersion": self.version, "capabilities": {"tools": {"listChanged": False}},
                    "serverInfo": {"name": "finsight", "version": "1.0.0"}}
        if not self.ready:
            raise RPCError(-32002, "MCP client is not initialized.")
        if method == "tools/list":
            specs = []
            for name, tool in sorted(self.toolkit.tools.items()):
                spec = tool.spec(name)
                if self.output_dir and name in ("research_from_text", "run_research"):
                    spec["annotations"] = {"readOnlyHint": False, "destructiveHint": False, "openWorldHint": False}
                specs.append(spec)
            return {"tools": specs}
        if method == "tools/call":
            name, arguments = params.get("name"), params.get("arguments", {})
            if not isinstance(name, str) or not isinstance(arguments, dict):
                raise RPCError(-32602, "Tool name and object arguments are required.")
            if name not in self.toolkit.tools:
                raise RPCError(-32602, "Unknown FinSight tool.")
            result = self.toolkit.call(name, arguments)
            structured = result.model_dump(mode="json")
            return {"isError": result.status in ("permission_required", "invalid_input", "failed"),
                    "structuredContent": structured, "content": [{"type": "text",
                        "text": json.dumps(structured, ensure_ascii=False, separators=(",", ":"))}]}
        raise RPCError(-32601, "Method not found.")

    def handle(self, request) -> dict | None:
        token = None
        try:
            if not isinstance(request, dict) or request.get("jsonrpc") != "2.0" or not isinstance(request.get("method"), str):
                raise RPCError(-32600, "Invalid JSON-RPC request.")
            method = request["method"]
            if "id" not in request:
                if method == "notifications/initialized" and self.version:
                    self.ready = True
                return None
            token = request["id"]
            if type(token) not in (str, int):
                token = None
                raise RPCError(-32600, "Invalid JSON-RPC request ID.")
            params = request.get("params", {})
            if not isinstance(params, dict):
                raise RPCError(-32602, "Parameters must be an object.")
            return {"jsonrpc": "2.0", "id": token, "result": self.dispatch(method, params)}
        except RPCError as error:
            return rpc_error(token, error.code, str(error))
        except Exception:
            return rpc_error(token, -32603, "FinSight could not complete the request.")


def rpc_error(token, code: int, message: str) -> dict:
    return {"jsonrpc": "2.0", "id": token, "error": {"code": code, "message": message}}


def serve(session: Session, source: BinaryIO, sink: BinaryIO):
    while raw := source.readline(MAX_MESSAGE + 1):
        if len(raw) > MAX_MESSAGE:
            while not raw.endswith(b"\n") and (raw := source.readline(MAX_MESSAGE + 1)):
                pass
            response = rpc_error(None, -32600, "Request exceeds the FinSight transport size limit.")
        else:
            try:
                response = session.handle(json.loads(raw.decode("utf-8")))
            except (UnicodeDecodeError, ValueError):
                response = rpc_error(None, -32700, "Invalid UTF-8 JSON.")
        if response is not None:
            sink.write(json.dumps(response, ensure_ascii=False, separators=(",", ":")).encode("utf-8") + b"\n")
            sink.flush()


def mcp_command(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(prog="finsight mcp", description="Serve local FinSight tools over MCP stdio.")
    source_options(parser)
    parser.add_argument("--output-dir", type=Path, help="Optional trusted directory for complete run archives")
    args = parser.parse_args(argv)
    serve(Session(sources_from(args), args.output_dir.resolve() if args.output_dir else None),
          sys.stdin.buffer, sys.stdout.buffer)
    return 0
