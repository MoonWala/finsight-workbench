import re
from datetime import date

from pydantic import ValidationError

from finsight_core.agent.contracts import FinancialQuery, ResearchPlan, Task, WarehouseForecast
from finsight_core.agent.tools import ResearchError
from finsight_core.contracts import DataKind
from finsight_core.knowledge.library import EvidenceQuery


ISO = r"(\d{4}-\d{2}-\d{2})"
ENTITY = r"([A-Za-z0-9][A-Za-z0-9_.-]*)"
TASK_TERMS = {
    "company": r"财务|基本面|公司分析|financials?|fundamentals?|company analysis",
    "peers": r"同业|对标|可比公司|\bpeers?\b|benchmark",
    "industry": r"行业|产业|industry",
    "market": r"市场规模|market size",
    "supply": r"供需|产能平衡|supply and demand",
    "concentration": r"市场集中度|竞争集中度|\bHHI\b|market concentration",
    "documents": r"研报|公告|文档|研究证据|documents?|filings?",
    "anomalies": r"异常|背离|anomal(?:y|ies)",
    "attribution": r"利润归因|profit attribution",
    "forecast": r"预测|展望|forecast",
    "backtest": r"回测|样本外|backtest",
    "valuation": r"估值|\bDCF\b|valuation",
}
DATA_REQUIREMENTS = {
    "company": ("financial_warehouse", ("period", "consolidation", "available_on", "snapshot_id")),
    "peers": ("financial_warehouse", ("peer_ids", "matched_period", "currency")),
    "industry": ("industry_sources", ("geography", "market_boundary", "available_on")),
    "market": ("structured", ("market_drivers", "coverage", "unit", "evidence")),
    "supply": ("structured", ("production", "imports", "consumption", "exports", "inventory", "evidence")),
    "concentration": ("structured", ("sample_or_market", "member_amounts", "basis", "evidence")),
    "documents": ("document_library", ("search_terms", "published_on", "page_locator")),
    "anomalies": ("financial_warehouse", ("comparable_periods", "metric_versions", "rule_evidence")),
    "attribution": ("structured", ("prior_period", "current_period", "product_or_region", "evidence")),
    "forecast": ("financial_warehouse_or_structured", ("horizon", "as_of_vintages_or_drivers", "evidence")),
    "backtest": ("structured", ("historical_vintages", "fold_cutoffs", "actual_vintage_policy")),
    "valuation": ("structured", ("currency", "cash_flows_or_peer_multiples", "model_assumptions", "evidence")),
}


def data_requirements(plan: ResearchPlan) -> list:
    return [{"task": task, "intake": DATA_REQUIREMENTS[task][0], "fields": list(DATA_REQUIREMENTS[task][1]),
             "as_of": plan.as_of.isoformat(), "data_kind": plan.data_kind.value} for task in plan.tasks]


def _match(pattern: str, text: str) -> str | None:
    found = re.search(pattern, text, re.IGNORECASE)
    return found[1] if found else None


def plan_request(text: str, data_kind: DataKind) -> ResearchPlan:
    cutoff = _match(r"(?:截至|截止(?:于)?|基准日|as[ -]of)\s*[:：]?\s*" + ISO, text)
    end = _match(r"(?:期末|报告期(?:末)?|公司报告期|period end|for period)\s*[:：]?\s*" + ISO, text)
    entity = _match(r"(?:主体(?:代码)?|证券代码|公司|\b(?:company|entity|ticker)\b)\s*[:：]?\s*" + ENTITY, text)
    industry = _match(r"(?:行业|产业|\bindustry\b)\s*[:：]\s*([^，。；,;\n]+)", text)
    peers = _match(r"(?:同业(?:公司)?|对标(?:公司)?|\bpeers\b)\s*[:：]?\s*(" + ENTITY[1:-1] +
                   r"(?:\s*[,，、/]\s*" + ENTITY[1:-1] + r")*)", text)
    names = tuple(re.split(r"\s*[,，、/]\s*", peers)) if peers else ()
    tasks: tuple[Task, ...] = tuple(name for name, pattern in TASK_TERMS.items() if re.search(pattern, text, re.I))
    if "forecast" in tasks and re.search(r"预测回测|forecast backtest", text, re.I):
        tasks = tuple(task for task in tasks if task != "forecast")
    if not tasks and entity:
        tasks = ("company",)
    missing = []
    if not cutoff:
        missing.append("研究截止日（截至 YYYY-MM-DD）")
    if not entity and not industry:
        missing.append("准确主体代码或行业名（行业：名称）")
    if not tasks:
        missing.append("研究任务")
    if any(task in tasks for task in ("company", "peers", "anomalies")) and (not end or not entity):
        missing.append("财务主体代码和报告期末（期末 YYYY-MM-DD）")
    if missing:
        raise ResearchError("invalid_input", "需要确认：" + "、".join(missing))
    period = ("ttm" if re.search(r"\bTTM\b", text, re.I) else
              "ytd" if re.search(r"累计季报|\bYTD\b", text, re.I) else
              "quarterly" if re.search(r"单季|季度|\bquarterly\b", text, re.I) else "annual")
    metric = ("revenue" if re.search(r"营收|营业收入|\brevenue\b", text, re.I) else
              "net_profit" if re.search(r"净利润|net profit", text, re.I) else None)
    forecast_requested = "forecast" in tasks and metric and entity and end and period in ("annual", "quarterly")
    horizon = _match(r"(?:未来|预测)\s*(\d+)\s*(?:年|季|期)", text)
    if not horizon:
        horizon = _match(r"\b(?:next|horizon)\s+(\d+)", text)
    try:
        as_of = date.fromisoformat(cutoff)
        financial = FinancialQuery(entity_id=entity, end=end, as_of=as_of, period_type=period,
                                   consolidation="parent" if re.search(r"母公司|\bparent-only\b", text, re.I)
                                   else "consolidated") if entity and end else None
        forecast = (WarehouseForecast(**financial.model_dump(), metric=metric, horizon=int(horizon or 1))
                    if forecast_requested else None)
        search = _match(r"(?:文档关键词|研报关键词|document keywords)\s*[:：]\s*([^，。；,;\n]+)", text)
        return ResearchPlan(
            target=entity or industry, objective=text, as_of=as_of, data_kind=data_kind,
            tasks=tasks, industry=industry, financial=financial, peers=names, forecast=forecast,
            documents=EvidenceQuery(text=search or entity or industry, as_of=as_of) if "documents" in tasks else None,
        )
    except (ValidationError, ValueError):
        raise ResearchError("invalid_input", "请核对日期、报告期口径、主体和预测期数。") from None
