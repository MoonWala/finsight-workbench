from typing import Literal

from finsight_core.agent.tools import Tool, Toolkit
from finsight_core.contracts import Contract
from finsight_core.reporting.bundle import build_report, report_index
from finsight_core.reporting.contracts import Archive, Commentary, Template
from finsight_core.reporting.render import html, markdown


class ReportQuery(Contract):
    run: Archive
    commentary: Commentary = Commentary()
    template: Template | None = None


class ExportQuery(ReportQuery):
    format: Literal["markdown", "html"] = "markdown"


def register_reporting(toolkit: Toolkit):
    def prepare(query):
        toolkit.check_kind(query.run.plan.data_kind)
        return build_report(query.run, query.commentary, query.template, warehouse=toolkit.sources.warehouse)

    def audit(query: ReportQuery):
        _, result = prepare(query)
        return result

    def charts(query: ReportQuery):
        report, result = prepare(query)
        return {"status": result["status"], "audit": result,
                "charts": [spec.model_dump(mode="json") for spec in report.charts] if report else []}

    def generate(query: ExportQuery):
        report, result = prepare(query)
        text = (markdown(report) if query.format == "markdown" else html(report)) if report else None
        return {"status": result["status"], "audit": result, "content": text, "format": query.format,
                "evidence_index": report_index(report) if report else None}

    toolkit.tools.update({
        "audit_report": Tool(ReportQuery, "Audit a complete FinSight archive and optional sourced commentary.", audit),
        "create_chart": Tool(ReportQuery, "Return chart specifications for verified report claims.", charts),
        "generate_report": Tool(ExportQuery, "Render a verified report as Markdown or HTML without filesystem writes.", generate),
    })
