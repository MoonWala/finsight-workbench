import json
from collections.abc import Iterator
from datetime import UTC, datetime
from hashlib import sha256
from time import perf_counter
from uuid import uuid4

from finsight_core.agent.contracts import ResearchPlan, Sources, WarehouseForecast
from finsight_core.agent.planning import data_requirements
from finsight_core.agent.tools import ResearchError, Toolkit, ToolResult
from finsight_core.anomalies.workflow import review_event
from finsight_core.forecasting.industry import IndustryForecast
from finsight_core.forecasting.operations import OperatingCase
from finsight_core.forecasting.series import SeriesForecast
from finsight_core.forecasting.valuation import DCFCase, PeersCase, Scenarios


WORKFLOW_VERSION = "1.0.0"
FINANCIAL_TASKS = {"company", "peers", "anomalies"}
ANALYSIS_TOOLS = {"market": "estimate_market_size", "supply": "analyze_supply_demand",
                  "concentration": "analyze_concentration", "attribution": "decompose_profit"}
FORECAST_TOOLS = {WarehouseForecast: "forecast_warehouse", SeriesForecast: "forecast_series",
                  OperatingCase: "forecast_fundamentals", IndustryForecast: "forecast_industry"}
VALUATION_TOOLS = {DCFCase: "run_valuation", Scenarios: "value_scenarios", PeersCase: "value_comparables"}
HEADLINE_METRICS = {"revenue_yoy", "gross_margin", "debt_asset_ratio", "operating_cash_flow_to_net_profit"}

def pointer_token(value: str) -> str:
    return value.replace("~", "~0").replace("/", "~1")


def estimate_claim(kind: str, metric: str, value, unit: str, pointer: str, context: str, **dimensions) -> dict:
    return {"type": kind, "metric": metric, "value": value, "unit": unit, "result_pointer": pointer,
            "evidence_pointer": context, **dimensions}


def digest(value) -> str:
    return sha256(json.dumps(value, sort_keys=True, ensure_ascii=False, default=str).encode("utf-8")).hexdigest()


def evidence_items(value, pointer: str = "") -> Iterator[tuple[str, dict]]:
    if isinstance(value, dict):
        if ("locator" in value and (
            ("source_id" in value and ("available_on" in value or "available_at" in value))
            or ("source" in value and "available_on" in value)
        )):
            yield pointer, value
        elif "region_id" in value and "document_id" in value and isinstance(value.get("source"), dict):
            yield pointer, {key: value[key] for key in ("region_id", "document_id", "page", "bbox", "source") if key in value}
        elif isinstance(value.get("source"), dict) and isinstance(value.get("financial"), dict):
            yield pointer, {"source_id": value["source"]["source_id"], "locator": value["locator"],
                            "available_at": value["financial"]["available_at"], "snapshot_id": value["snapshot_id"]}
        else:
            for key, child in value.items():
                yield from evidence_items(child, f"{pointer}/{pointer_token(key)}")
    elif isinstance(value, (tuple, list)):
        for index, child in enumerate(value):
            yield from evidence_items(child, f"{pointer}/{index}")


class ResearchRun:
    def __init__(self, plan: ResearchPlan, toolkit: Toolkit, input_mode: str):
        self.plan = plan
        self.toolkit = toolkit
        self.query = plan.financial
        self.results = {}
        self.missing = {}
        self.successes = set()
        self.states = []
        self.calls = []
        self.mode = input_mode
        self.current_state = "CREATED"

    def enter(self, state: str):
        if self.states:
            previous = self.states[-1]
            previous["duration_ms"] = round((perf_counter() - previous.pop("_start")) * 1000, 3)
        self.current_state = state
        self.states.append({"state": state, "started_at": datetime.now(UTC).isoformat(), "_start": perf_counter()})

    def call(self, step: str, tool: str, arguments: dict, *, task: str | None = None) -> dict | None:
        start = perf_counter()
        output = self.toolkit.call(tool, arguments)
        self.record(step, output, arguments, start)
        if output.retryable:
            state = self.current_state
            self.enter("RETRYING")
            start = perf_counter()
            output = self.toolkit.call(tool, arguments)
            self.missing.pop(step, None)
            self.record(step, output, arguments, start)
            self.enter(state)
        if output.status == "ok" and task:
            self.successes.add(task)
        return output.result if output.status == "ok" else None

    def record(self, step: str, response: ToolResult, arguments: dict, start: float):
        if response.result is not None:
            self.results[step] = response.model_dump(mode="json")["result"]
        if response.status != "ok":
            self.missing[step] = {"status": response.status, "message": response.message or "所选时点缺少可用输入。"}
        self.calls.append({"step": step, "tool": response.tool, "state": self.current_state,
                           "input_sha256": digest(arguments), "result_pointer": f"/results/{step}" if step in self.results else None,
                           "status": response.status, "duration_ms": round((perf_counter() - start) * 1000, 3)})

    def skip(self, step: str, reason: str, status: str = "data_insufficient"):
        self.missing[step] = {"status": status, "message": reason}

    def structured(self, task: str, tool: str, case, missing: str):
        if case is None:
            self.skip(task, missing)
        else:
            self.call(task, tool, case.model_dump(mode="json"), task=task)

    def collect(self):
        tasks = set(self.plan.tasks)
        self.call("providers", "list_data_providers", {})
        self.call("framework", "industry_framework", {"industry": self.plan.industry or "generic"},
                  task="industry" if "industry" in tasks else None)
        if "documents" in tasks:
            self.structured("documents", "search_documents", self.plan.documents, "需要文档检索词和已导入的证据库。")
        needs_financial = bool(tasks & FINANCIAL_TASKS) or (
            "forecast" in tasks and isinstance(self.plan.forecast, WarehouseForecast)
        )
        if not needs_financial:
            return
        if self.query is None and isinstance(self.plan.forecast, WarehouseForecast):
            self.query = self.plan.forecast
        if self.query is None:
            self.skip("financials", "需要主体、报告期末及可用财务数据。")
            return
        try:
            self.query = self.toolkit.pin(self.query)
        except ResearchError as error:
            self.skip("financials", str(error), error.status)
        except PermissionError:
            self.skip("financials", "读取财务库的权限不足。", "permission_required")
        except self.toolkit.source_errors:
            self.skip("financials", "财务库不可读，或需要初始化与迁移。", "failed")
        else:
            query = {**self.financial_arguments(), "start": None}
            self.call("entity", "resolve_entity", query)
            self.call("financials", "fetch_financials", query)

    def financial_arguments(self) -> dict:
        return {key: value for key, value in self.query.model_dump(mode="json").items()
                if key in ("entity_id", "end", "as_of", "period_type", "consolidation", "start", "snapshot_ids", "retrieved_by")}

    def validate(self):
        if self.query is not None and "financials" in self.results and "financials" not in self.missing:
            self.call("quality", "validate_dataset", {**self.financial_arguments(), "start": None})

    def analyze(self):
        for task in self.plan.tasks:
            if task in ANALYSIS_TOOLS:
                self.structured(task, ANALYSIS_TOOLS[task], getattr(self.plan, task), "需要带来源与统计口径的结构化输入。")
            elif task in ("company", "peers"):
                if self.query is None or "financials" in self.missing:
                    self.skip(task, "需要截至研究日可读的财务观察。")
                elif task == "company":
                    self.call(task, "calculate_metrics", self.financial_arguments(), task=task)
                elif self.plan.peers:
                    arguments = {**self.financial_arguments(), "peers": self.plan.peers,
                                 "profiles": self.plan.peer_profiles}
                    self.call(task, "benchmark_companies", arguments, task=task)
                else:
                    self.skip(task, "需要明确同业主体代码。")

    def detect(self):
        if "anomalies" not in self.plan.tasks:
            return
        if self.query is None or "financials" in self.missing:
            self.skip("anomalies", "需要截至研究日可读的财务观察。")
        else:
            arguments = {**self.financial_arguments(), "start": None, "industry": self.plan.industry or "generic"}
            self.call("anomalies", "detect_anomalies", arguments, task="anomalies")

    def verify_hypotheses(self):
        report = self.results.get("anomalies", {})
        reviews = {}
        for review in self.plan.hypothesis_reviews:
            try:
                reviews[review.event_id] = review_event(report, review)
            except ValueError as error:
                self.skip(f"review_{review.event_id}", str(error), "invalid_input")
        hypotheses = []
        for event in report.get("events", []):
            event_id = event["event_id"]
            checks = reviews.get(event_id, event).get("hypotheses", [])
            hypotheses.append({"event_id": event_id, "checks": checks,
                               "status": "reviewed" if event_id in reviews else "needs_verification"})
        if report or self.plan.hypothesis_reviews:
            self.results["hypotheses"] = {"events": hypotheses}

    def forecast(self):
        for task, tools in (("forecast", FORECAST_TOOLS), ("valuation", VALUATION_TOOLS)):
            if task not in self.plan.tasks:
                continue
            case = getattr(self.plan, task)
            if case is None:
                self.skip(task, "需要带来源的预测输入或估值假设。")
            elif isinstance(case, WarehouseForecast) and "financials" in self.missing:
                self.skip(task, "需要截至研究日可读的单期财务观测。")
            else:
                if isinstance(case, WarehouseForecast):
                    case = case.model_copy(update={"snapshot_ids": self.query.snapshot_ids,
                                                   "retrieved_by": self.query.retrieved_by})
                self.structured(task, tools[type(case)], case, "需要结构化输入。")
        if "backtest" in self.plan.tasks:
            self.structured("backtest", "backtest_forecast", self.plan.backtest, "需要历史首发和修订全版本序列。")

    def draft(self) -> list:
        company = self.results.get("company", self.results.get("peers", {}).get("target", {}))
        source = "company" if "company" in self.results else "peers/target"
        claims = [{"type": "calculated_metric", "metric": row["metric_id"], "value": row["value"],
                   "unit": row["unit"], "result_pointer": f"/results/{source}/metrics/{index}"}
                  for index, row in enumerate(company.get("metrics", []))
                  if row["metric_id"] in HEADLINE_METRICS and row["value"] is not None]
        for index, row in enumerate(self.results.get("anomalies", {}).get("events", [])):
            claims.append({"type": "screening_signal", "event_id": row["event_id"],
                           "result_pointer": f"/results/anomalies/events/{index}"})
        market = self.results.get("market", {})
        if self.plan.market and market:
            estimates = market.get("scenarios") or {
                metric: market[metric] for metric in ("size", "tam", "sam", "som") if metric in market
            }
            for label, amount in estimates.items():
                pointer = (f"/results/market/scenarios/{pointer_token(label)}" if "scenarios" in market
                           else f"/results/market/{label}")
                claims.append(estimate_claim("market_estimate", label, amount, self.plan.market.currency,
                                             pointer, "/results/market/case/context"))
        forecast = self.results.get("forecast", {})
        for index, row in enumerate(forecast.get("forecasts", [])):
            if row["status"] == "ok":
                claims.append({"type": "forecast", "metric": forecast["metric"], "value": row["prediction"],
                               "unit": forecast["unit"], "period_end": row["target_period"],
                               "result_pointer": f"/results/forecast/forecasts/{index}"})
        if isinstance(self.plan.forecast, (IndustryForecast, OperatingCase)):
            unit = self.plan.forecast.context.monetary_unit
            for index, row in enumerate(forecast.get("periods", [])):
                metric = "market_size" if isinstance(self.plan.forecast, IndustryForecast) else "fcff"
                amount = row[metric] if metric == "market_size" else row["valuation_inputs"][metric]
                pointer = f"/results/forecast/periods/{index}"
                claims.append(estimate_claim("forecast", metric, amount, unit, pointer,
                                             "/results/forecast/case/context", year=row["year"]))
        case = self.plan.valuation
        valuation = self.results.get("valuation", {})
        valuations = ([(row, f"/results/valuation/scenarios/{index}",
                        f"/results/valuation/case/cases/{index}/context", case.cases[index].context.monetary_unit)
                       for index, row in enumerate(valuation.get("scenarios", []))]
                      if isinstance(case, Scenarios) else
                      [(valuation, "/results/valuation", "/results/valuation/case/context", case.context.monetary_unit)]
                      if case else [])
        for row, pointer, context, unit in valuations:
            if row.get("equity_value") is not None:
                claims.append(estimate_claim("valuation_estimate", "equity_value", row["equity_value"],
                                             unit, pointer, context))
        return claims

    def audit(self, claims: list) -> tuple[list, dict]:
        evidence = []
        for pointer, reference in evidence_items(self.results, "/results"):
            evidence.append({"id": f"E{len(evidence) + 1:04d}", "pointer": pointer, "reference": reference})
        flagged = {(row["snapshot_id"], row["locator"]) for row in self.results.get("quality", {}).get("issues", [])}
        for claim in claims:
            prefix = claim.get("evidence_pointer", claim["result_pointer"]) + "/"
            items = [item for item in evidence if item["pointer"].startswith(prefix)]
            claim["evidence_ids"] = [item["id"] for item in items]
            claim["verification_status"] = ("supported" if items and not any(
                (item["reference"].get("snapshot_id"), item["reference"].get("locator")) in flagged for item in items
            ) else "needs_review")
        return evidence, {"checks": {"numerical_claims": len(claims),
                                     "claims_with_evidence": sum(bool(item["evidence_ids"]) for item in claims),
                                     "needs_review": sum(item["verification_status"] == "needs_review" for item in claims)},
                          "status": "needs_review" if self.missing or flagged or any(
                              item["verification_status"] == "needs_review" for item in claims
                          ) else "pass"}

    def execute(self, cancelled=None) -> dict:
        self.toolkit.check_kind(self.plan.data_kind)
        stopped = False
        for state, step in (
            ("CREATED", None), ("PLANNING", None), ("COLLECTING_DATA", self.collect),
            ("VALIDATING_DATA", self.validate), ("ANALYZING", self.analyze),
            ("DETECTING_ANOMALIES", self.detect), ("VERIFYING_HYPOTHESES", self.verify_hypotheses),
            ("FORECASTING", self.forecast),
        ):
            if cancelled and cancelled():
                stopped = True
                break
            self.enter(state)
            if step:
                step()
        if stopped:
            self.skip("run", "研究任务已取消。", "cancelled")
        industry_forecast = "forecast" in self.successes and isinstance(self.plan.forecast, IndustryForecast)
        if ("industry" in self.plan.tasks and not industry_forecast
                and not self.successes.intersection({"market", "supply", "concentration", "documents"})):
            self.skip("industry_data", "已加载方法框架。继续形成行业判断需要可核验的行业数据。")
        self.enter("DRAFTING_REPORT")
        claims = self.draft()
        self.enter("AUDITING")
        evidence, audit = self.audit(claims)
        statuses = {item["status"] for item in self.missing.values()}
        status = ("CANCELLED" if stopped else "COMPLETED" if not statuses else "PARTIAL_SUCCESS" if self.successes else
                  "PERMISSION_REQUIRED" if "permission_required" in statuses else
                  "FAILED" if "failed" in statuses else
                  "WAITING_FOR_USER" if "invalid_input" in statuses else "DATA_INSUFFICIENT")
        self.enter(status)
        self.states[-1].pop("_start")
        self.states[-1]["duration_ms"] = 0
        run_input = self.plan.model_dump(mode="json")
        plan = self.plan.model_dump(mode="json", include={"target", "objective", "as_of", "data_kind", "tasks",
                                                          "financial", "industry", "peers"})
        return {"run_id": uuid4().hex, "workflow_version": WORKFLOW_VERSION, "status": status,
                "input_mode": self.mode, "plan_sha256": digest(run_input), "plan": plan,
                "data_requirements": data_requirements(self.plan),
                "scope": self.financial_arguments() if self.query else None,
                "results": self.results, "missing": self.missing, "claims": claims, "evidence": evidence,
                "audit": audit, "trace": self.states, "tool_calls": self.calls,
                "model_calls": [], "model_cost": {"currency": None, "amount": "0"}}


def run_research(plan: ResearchPlan, sources: Sources, *, input_mode: str = "structured", cancelled=None) -> dict:
    return ResearchRun(plan, Toolkit(sources), input_mode).execute(cancelled)
