"""Local research projects and access to the existing FinSight engine."""

import csv
import json
import os
import re
import sys
from datetime import UTC, date, datetime
from pathlib import Path
from subprocess import TimeoutExpired
from tempfile import TemporaryDirectory
from threading import RLock
from typing import Annotated, Literal
from urllib.parse import quote
from uuid import uuid4
from zipfile import BadZipFile

import duckdb
from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from openpyxl.utils.exceptions import InvalidFileException
from pydantic import Field, ValidationError
from starlette.concurrency import run_in_threadpool
from starlette.middleware.trustedhost import TrustedHostMiddleware

from finsight_core.agent.cli import archive_run
from finsight_core.agent.contracts import ResearchPlan, ResearchRequest, Sources
from finsight_core.agent.planning import data_requirements, plan_request
from finsight_core.agent.tools import ResearchError
from finsight_core.agent.workflow import run_research
from finsight_core.contracts import Contract, DataKind, Identifier
from finsight_core.knowledge.library import DocumentMetadata, ingest_pdf, list_documents, original_pdf
from finsight_core.knowledge.methodology import search_methods
from finsight_core.providers.file_provider import FileProvider
from finsight_core.registry import default_registry
from finsight_core.reporting.bundle import build_report, checksum, encode_json, verify_bundle, write_bundle
from finsight_core.reporting.contracts import Archive, Commentary, Template
from finsight_core.reporting.pdf import print_pdf
from finsight_core.warehouse import WarehouseProvider, ingest_file, list_snapshots, snapshot_audit
from apps.api.research_views import compare_runs


ROOT = Path(sys._MEIPASS) if getattr(sys, "frozen", False) else Path(__file__).resolve().parents[2]
WEB = ROOT / "apps/web/dist"
GATES = ROOT / "skills/finsight-report/research-gates.json"
REFERENCE = ROOT / "examples/phase7/real_battery/artifacts"
ID = Annotated[str, Field(pattern=r"^[a-f0-9]{32}$")]
Digest = Annotated[str, Field(pattern=r"^[a-f0-9]{64}$")]
ShortText = Annotated[Identifier, Field(max_length=140)]
SourceText = Annotated[Identifier, Field(max_length=2048)]
SAMPLE_REQUEST = "截至 2025-04-02，分析公司 A 的年度财务基本面，期末 2024-12-31，对标 B、C，筛查异常并做未来 1 年营收预测。"
LIBRARY = {
    "CATL": ("宁德时代（300750.SZ）公司深度研究", "10 页 · 8 张图"),
    "China-Power-Battery": ("中国动力电池行业深度研究", "9 页 · 6 张图"),
}
SOURCE_TYPE = Literal["research_report", "issuer_disclosure", "official_statistics", "other"]


class NewProject(Contract):
    title: ShortText
    data_kind: DataKind
    scope: Literal["company", "industry", "thematic"]
    objective: Annotated[Identifier, Field(max_length=1500)]
    mode: Literal["quick", "standard", "deep", "thematic", "data", "monitor"] = "standard"


class ReportInput(Contract):
    commentary: Commentary = Field(default_factory=Commentary)
    template: Template | None = None


class FollowUp(Contract):
    state: Literal["new", "investigating", "monitoring", "closed"]
    notes: Annotated[str, Field(max_length=1500)] = ""


def read(path: Path):
    if path.is_symlink() or path.is_junction() or not path.is_file():
        raise HTTPException(404, "记录或文件不存在")
    return json.loads(path.read_bytes())


def persist(path: Path, value):
    staging = path.with_name(f".{uuid4().hex}.tmp")
    try:
        staging.write_bytes(encode_json(value))
        staging.replace(path)
    finally:
        staging.unlink(missing_ok=True)


def project_file(directory: Path, relative: str) -> Path:
    path = directory / relative
    if not path.resolve().is_relative_to(directory.resolve()) or path.is_symlink() or not path.is_file():
        raise HTTPException(404, "文件不存在")
    return path


async def uploaded(request: Request, filename: str, suffixes: tuple[str, ...]) -> bytes:
    if (len(filename) > 180 or re.search(r'[<>:"/\\|?*\x00-\x1f]', filename)
            or Path(filename).suffix.lower() not in suffixes or Path(filename).is_reserved()):
        raise HTTPException(422, "文件名或格式无效")
    data = bytearray()
    async for chunk in request.stream():
        data.extend(chunk)
        if len(data) > 32 * 1024 * 1024:
            raise HTTPException(413, "单个文件上限为 32 MB")
    if not data:
        raise HTTPException(422, "文件为空")
    return bytes(data)


def new_run_summary(archive: dict) -> dict:
    return {key: archive[key] for key in ("run_id", "status", "plan", "audit")}


def create_app(home: Path | None = None, browser: Path | None = None) -> FastAPI:
    home = (home or Path(os.environ.get("FINSIGHT_WORKBENCH_HOME", ROOT / "data/workbench"))).resolve()
    configured_browser = os.getenv("FINSIGHT_CHROME")
    browser = browser or (Path(configured_browser).resolve() if configured_browser else None)
    lock = RLock()
    app = FastAPI(title="FinSight Workbench", docs_url=None, redoc_url=None, openapi_url=None)
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=["localhost", "127.0.0.1", "[::1]"])

    @app.middleware("http")
    async def local_mutations(request: Request, call_next):
        if request.method not in {"GET", "HEAD", "OPTIONS"}:
            origin = request.headers.get("origin")
            if origin is not None and origin != f"{request.url.scheme}://{request.url.netloc}":
                return JSONResponse({"detail": "请求来源必须是本机工作台"}, status_code=403)
        response = await call_next(request)
        response.headers["X-Content-Type-Options"] = "nosniff"
        if request.url.path.startswith("/api/"):
            response.headers["Cache-Control"] = "no-store"
        return response

    def input_error(_request, error):
        if isinstance(error, ValidationError):
            detail = [f"{'.'.join(map(str, item['loc']))}: {item['msg']}" for item in error.errors(
                include_input=False, include_context=False, include_url=False)]
        else:
            detail = str(error)
        return JSONResponse({"detail": detail}, status_code=422)

    for kind in (ValueError, ResearchError, KeyError, BadZipFile, InvalidFileException, csv.Error, duckdb.Error):
        app.add_exception_handler(kind, input_error)

    def location(project_id: str):
        directory = home / project_id
        if directory.is_symlink() or directory.is_junction():
            raise HTTPException(404, "项目不存在")
        return directory, read(directory / "project.json")

    def archive_path(directory: Path, run_id: str):
        return project_file(directory, f"runs/{run_id}.json")

    def revision_path(directory: Path, run_id: str, revision: str):
        path = directory / "reports" / run_id / revision
        if not path.resolve().is_relative_to(directory.resolve()) or not path.is_dir():
            raise HTTPException(404, "报告版本不存在")
        return path

    @app.get("/api/info")
    def info():
        return {
            "workflow": read(GATES), "sample_request": SAMPLE_REQUEST, "pdf_enabled": bool(browser and browser.is_file()),
            "references": [{"id": key, "title": title, "length": length,
                            "available": (REFERENCE / f"{key}.pdf").is_file()} for key, (title, length) in LIBRARY.items()],
        }

    @app.get("/api/library/{name}")
    def reference(name: str):
        allowed = {f"{key}.pdf" for key in LIBRARY} | {"source-ledger.csv", "source-ledger.json"}
        if name not in allowed:
            raise HTTPException(404)
        path = project_file(REFERENCE, name)
        if checksum(path.read_bytes()) != read(REFERENCE / "checks.json")["artifacts"].get(name):
            raise HTTPException(409, "专题成品校验失败")
        return FileResponse(path, filename=name, content_disposition_type="inline" if name.endswith(".pdf") else "attachment")

    @app.get("/api/projects")
    def projects():
        return sorted((read(file) for file in home.glob("*/project.json")
                       if re.fullmatch(r"[a-f0-9]{32}", file.parent.name)
                       and not file.parent.is_symlink() and not file.parent.is_junction()),
                      key=lambda item: item["created_at"], reverse=True)

    @app.post("/api/projects", status_code=201)
    def create_project(body: NewProject):
        identifier = uuid4().hex
        directory = home / identifier
        directory.mkdir(parents=True)
        item = {**body.model_dump(mode="json"), "id": identifier, "created_at": datetime.now(UTC).isoformat(),
                "review": {}}
        persist(directory / "project.json", item)
        return item

    @app.put("/api/projects/{project_id}/review")
    def review(project_id: ID, body: dict[str, bool]):
        known = {step["id"] for step in read(GATES)["steps"]}
        if body.keys() - known:
            raise HTTPException(422, "未知的研报检查项")
        with lock:
            directory, item = location(project_id)
            item["review"].update(body)
            persist(directory / "project.json", item)
            return item

    @app.get("/api/projects/{project_id}")
    def project(project_id: ID):
        with lock:
            directory, item = location(project_id)
            runs = [new_run_summary(read(file)) for file in (directory / "runs").glob("*.json")
                    if re.fullmatch(r"[a-f0-9]{32}", file.stem)]
            reports = []
            for path in (directory / "reports").glob("*/*/manifest.json"):
                manifest = read(path)
                reports.append({"id": path.parent.name, "run_id": manifest["run_id"], "status": manifest["status"],
                                "created_at": datetime.fromtimestamp(path.stat().st_mtime, UTC).isoformat()})
            warehouse = directory / "financials.duckdb"
            documents = directory / "documents.duckdb"
            tracker = directory / "follow-ups.json"
            return {"project": item, "runs": sorted(runs, key=lambda row: (directory / "runs" / f"{row['run_id']}.json").stat().st_mtime, reverse=True),
                    "reports": sorted(reports, key=lambda row: row["created_at"], reverse=True),
                    "snapshots": list_snapshots(warehouse) if warehouse.exists() else [],
                    "documents": list_documents(documents) if documents.exists() else [],
                    "follow_ups": read(tracker) if tracker.is_file() else {}}

    @app.get("/api/registry")
    def registry(q: Annotated[str, Query(max_length=120)] = ""):
        return [item.model_dump(mode="json") for item in default_registry().search(q)]

    @app.get("/api/methods")
    def methods(q: Annotated[str, Query(max_length=120)] = ""):
        return search_methods(q)

    @app.get("/api/plan-schema")
    def schema():
        return ResearchPlan.model_json_schema()

    @app.get("/api/providers")
    def providers():
        audit_file = ROOT / "research_outputs/phase7-real/itendx-research-audit.json"
        if not audit_file.is_file():
            summary = REFERENCE / "itendx-source-summary.json"
            return {"status": "当前设备待核验", "阶段验收参考": read(summary)} if summary.is_file() else {"status": "本机能力尚未核验"}
        audit = read(audit_file)
        bars = audit["local_bars"]
        return {"核验日期": audit["as_of"], "本机日线": {"主体": audit["entity"],
                "记录": bars["eligible_records"], "区间": bars["range"], "口径": bars["price_basis"]},
                "TQ 财务": audit["tq"]["financial_baseline"], "Excel 实刷": audit["excel_catalog"]["refresh_verified"],
                "数据发现与研报导出": "待验证"}

    @app.post("/api/projects/{project_id}/financials")
    async def financials(project_id: ID, request: Request, filename: str, origin: SourceText, sheet: ShortText | None = None):
        directory, item = location(project_id)
        data = await uploaded(request, filename, (".csv", ".xlsx"))

        def commit():
            with TemporaryDirectory(dir=directory) as temporary:
                file = Path(temporary) / filename
                file.write_bytes(data)
                provider = FileProvider(file, item["data_kind"], origin, sheet)
                with lock:
                    return ingest_file(directory / "financials.duckdb", provider)

        return await run_in_threadpool(commit)

    @app.post("/api/projects/{project_id}/documents")
    async def documents(project_id: ID, request: Request, filename: str, title: ShortText, publisher: ShortText,
                        published_on: date, origin: SourceText, source_type: SOURCE_TYPE, industry: ShortText):
        directory, item = location(project_id)
        data = await uploaded(request, filename, (".pdf",))
        metadata = DocumentMetadata(title=title, publisher=publisher, published_on=published_on, origin=origin,
                                    source_type=source_type, industry=industry, report_type="workbench",
                                    data_kind=item["data_kind"])

        def commit():
            with TemporaryDirectory(dir=directory) as temporary:
                file = Path(temporary) / filename
                file.write_bytes(data)
                with lock:
                    return ingest_pdf(directory / "documents.duckdb", file, metadata)

        return await run_in_threadpool(commit)

    @app.get("/api/projects/{project_id}/documents/{document_id}/pdf")
    def document_source(project_id: ID, document_id: Digest):
        directory, _ = location(project_id)
        with lock:
            filename, data = original_pdf(project_file(directory, "documents.duckdb"), document_id)
        return Response(data, media_type="application/pdf", headers={
            "Content-Disposition": f"inline; filename*=UTF-8''{quote(filename, safe='')}",
        })

    @app.get("/api/projects/{project_id}/snapshots/{snapshot_id}")
    def snapshot(project_id: ID, snapshot_id: str):
        if not re.fullmatch(r"[a-f0-9]{32,64}", snapshot_id):
            raise HTTPException(404, "快照不存在")
        directory, _ = location(project_id)
        with lock:
            return snapshot_audit(project_file(directory, "financials.duckdb"), snapshot_id)

    @app.get("/api/projects/{project_id}/observations")
    def observations(project_id: ID, entity: ShortText, as_of: date, start: date = date.min, end: date = date.max):
        if start > min(end, as_of):
            raise HTTPException(422, "开始日期须在结束日期之前")
        directory, _ = location(project_id)
        with lock:
            warehouse = WarehouseProvider(project_file(directory, "financials.duckdb"))
            selected = warehouse.select_financials(entity, start, min(end, as_of), as_of)
        return {"as_of": as_of.isoformat(), "total": len(selected), "rows": [
            {**item.observation.model_dump(mode="json"), "snapshot_id": item.snapshot_id} for item in selected[-40:]
        ]}

    @app.get("/api/samples/financials")
    def sample_file():
        path = ROOT / "examples/phase3/financials.csv"
        return FileResponse(path, filename="finsight-test-financials.csv")

    @app.post("/api/projects/{project_id}/sample")
    def sample(project_id: ID):
        directory, item = location(project_id)
        if item["data_kind"] != DataKind.TEST:
            raise HTTPException(409, "合成样本只能导入样本项目")
        provider = FileProvider(ROOT / "examples/phase3/financials.csv", DataKind.TEST, "FinSight Phase 3 合成样本")
        with lock:
            return ingest_file(directory / "financials.duckdb", provider)

    @app.get("/api/samples/{name}")
    def sample_plan(name: Literal["industry", "valuation"]):
        if name == "valuation":
            return read(ROOT / "examples/phase6/valuation_plan.json")
        model = read(ROOT / "examples/phase5/industry.json")
        return {"target": "SYNTHETIC", "objective": "行业需求驱动情景", "data_kind": "test", "as_of": "2024-12-31",
                "tasks": ["industry", "forecast"], "industry": model["industry"], "forecast": model}

    @app.post("/api/projects/{project_id}/plan")
    def plan(project_id: ID, body: ResearchRequest):
        _, item = location(project_id)
        candidate = plan_request(body.request, DataKind(item["data_kind"]))
        return {"plan": candidate.model_dump(mode="json", exclude_none=True), "requirements": data_requirements(candidate)}

    @app.post("/api/projects/{project_id}/runs", status_code=201)
    def run(project_id: ID, body: ResearchPlan):
        directory, item = location(project_id)
        if body.data_kind != item["data_kind"]:
            raise HTTPException(409, "计划的真实／样本标记须与项目一致")
        warehouse = directory / "financials.duckdb"
        documents = directory / "documents.duckdb"
        with lock:
            result = run_research(body, Sources(body.data_kind, warehouse if warehouse.exists() else None,
                                                documents if documents.exists() else None))
            plans = directory / "plans"
            plans.mkdir(exist_ok=True)
            persist(plans / f"{result['run_id']}.json", body.model_dump(mode="json", exclude_none=True))
            archive_run(result, directory / "runs")
        return result

    @app.get("/api/projects/{project_id}/runs/{run_id}")
    def get_run(project_id: ID, run_id: ID):
        directory, _ = location(project_id)
        return {"archive": read(archive_path(directory, run_id)), "plan": read(directory / "plans" / f"{run_id}.json")}

    @app.get("/api/projects/{project_id}/compare")
    def compare(project_id: ID, before: ID, after: ID):
        if before == after:
            raise HTTPException(422, "请选择两次不同的运行")
        directory, _ = location(project_id)
        return compare_runs(
            read(archive_path(directory, before)), read(archive_path(directory, after)),
            read(directory / "plans" / f"{before}.json"), read(directory / "plans" / f"{after}.json"),
        )

    @app.put("/api/projects/{project_id}/runs/{run_id}/events/{event_id}")
    def follow_up(project_id: ID, run_id: ID, event_id: str, body: FollowUp):
        directory, _ = location(project_id)
        archive = read(archive_path(directory, run_id))
        events = archive["results"].get("anomalies", {}).get("events", [])
        if not any(event["event_id"] == event_id for event in events):
            raise HTTPException(404, "该运行没有此异常事件")
        if body.state == "closed" and not body.notes.strip():
            raise HTTPException(422, "关闭前请记录复核结果或不再跟踪的原因")
        tracking = directory / "follow-ups.json"
        with lock:
            state = read(tracking) if tracking.is_file() else {}
            previous = state.get(event_id, {})
            update = {**body.model_dump(), "event_id": event_id, "run_id": run_id,
                      "updated_at": datetime.now(UTC).isoformat()}
            state[event_id] = {**update, "history": [*previous.get("history", []), update]}
            persist(tracking, state)
        return state[event_id]

    @app.get("/api/projects/{project_id}/runs/{run_id}/archive")
    def export_run(project_id: ID, run_id: ID):
        directory, _ = location(project_id)
        return FileResponse(archive_path(directory, run_id), filename=f"{run_id}.json")

    @app.post("/api/projects/{project_id}/runs/{run_id}/reports")
    def report(project_id: ID, run_id: ID, body: ReportInput, export: bool = True):
        directory, _ = location(project_id)
        raw = archive_path(directory, run_id).read_bytes()
        archive = Archive.model_validate_json(raw)
        warehouse = directory / "financials.duckdb"
        with lock:
            presentation, audit = build_report(archive, body.commentary, body.template,
                                               warehouse=warehouse if warehouse.exists() else None)
            if not presentation or not export:
                return {"audit": audit, "revision": None}
            revision = uuid4().hex
            bundle = directory / "reports" / run_id / revision
            notes = body.commentary.model_dump(mode="json")
            bundle.parent.mkdir(parents=True, exist_ok=True)
            commentary_path = bundle.parent / f"{revision}.commentary.json"
            persist(commentary_path, notes)
            try:
                write_bundle(presentation, bundle, checksum(raw), checksum(encode_json(notes)))
            except Exception:
                commentary_path.unlink(missing_ok=True)
                raise
        return {"audit": audit, "revision": revision}

    @app.get("/api/projects/{project_id}/runs/{run_id}/reports/{revision}")
    def report_info(project_id: ID, run_id: ID, revision: ID):
        directory, _ = location(project_id)
        bundle = revision_path(directory, run_id, revision)
        verification = verify_bundle(bundle)
        if verification["status"] != "verified":
            raise HTTPException(409, verification)
        audit = read(bundle / "audit_report.json")
        notes = project_file(bundle.parent, f"{revision}.commentary.json")
        if checksum(notes.read_bytes()) != audit["commentary_sha256"]:
            raise HTTPException(409, "归档解读校验失败")
        return {"verification": verification, "audit": audit,
                "charts": read(bundle / "chart_specs.json"), "evidence": read(bundle / "evidence_index.json"),
                "commentary": read(notes),
                "files": list(read(bundle / "manifest.json")["files"]),
                "pdf": (bundle.parent / f"{revision}.pdf").exists()}

    @app.get("/api/projects/{project_id}/runs/{run_id}/reports/{revision}/files/{name:path}")
    def artifact(project_id: ID, run_id: ID, revision: ID, name: str):
        directory, _ = location(project_id)
        bundle = revision_path(directory, run_id, revision)
        verification = verify_bundle(bundle)
        manifest = read(bundle / "manifest.json")
        if verification["status"] != "verified":
            raise HTTPException(409, verification)
        if name == "report.pdf":
            path = project_file(bundle.parent, f"{revision}.pdf")
            if checksum(path.read_bytes()) != read(bundle.parent / f"{revision}.pdf.json")["sha256"]:
                raise HTTPException(409, "PDF 文件校验失败")
            return FileResponse(path, filename=name, content_disposition_type="inline")
        if name != "manifest.json" and name not in manifest["files"]:
            raise HTTPException(404)
        path = project_file(bundle, name)
        inline = path.suffix == ".html"
        headers = {"Content-Security-Policy": "sandbox; default-src 'none'; style-src 'unsafe-inline'; img-src data: 'self'"} if inline else {}
        return FileResponse(path, filename=path.name, headers=headers, content_disposition_type="inline" if inline else "attachment")

    @app.post("/api/projects/{project_id}/runs/{run_id}/reports/{revision}/pdf")
    def pdf(project_id: ID, run_id: ID, revision: ID):
        if not browser or not browser.is_file():
            raise HTTPException(409, "请在本机启动配置中指定 Chromium")
        directory, _ = location(project_id)
        bundle = revision_path(directory, run_id, revision)
        output = bundle.parent / f"{revision}.pdf"
        record = output.with_suffix(".pdf.json")
        with lock:
            if output.exists():
                metadata = read(record)
                if metadata["sha256"] != checksum(output.read_bytes()) or verify_bundle(bundle)["status"] != "verified":
                    raise HTTPException(409, "已有报告或 PDF 校验失败")
                return metadata
            try:
                metadata = print_pdf(bundle, output, browser)
            except TimeoutExpired:
                raise HTTPException(504, "本机浏览器打印超时") from None
            persist(record, metadata)
        return metadata

    @app.get("/")
    def index():
        if not (WEB / "index.html").is_file():
            raise HTTPException(503, "请先构建 apps/web")
        return FileResponse(WEB / "index.html")

    app.mount("/assets", StaticFiles(directory=WEB / "assets", check_dir=False), name="assets")
    return app


app = create_app()
