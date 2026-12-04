from collections.abc import Callable
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Literal

import duckdb
from pydantic import Field, ValidationError

from finsight_core.agent.contracts import AnomalyQuery, FinancialQuery, PeerQuery, Sources, WarehouseForecast
from finsight_core.analysis.attribution import AttributionCase, attribute
from finsight_core.analysis.company import analyze_company
from finsight_core.analysis.industry import ConcentrationCase, MarketCase, SupplyCase, concentration, market_size, supply_balance
from finsight_core.analysis.peers import benchmark
from finsight_core.anomalies.contracts import ScreeningCase
from finsight_core.anomalies.engine import screen
from finsight_core.anomalies.warehouse_input import warehouse_case
from finsight_core.anomalies.workflow import report_id
from finsight_core.contracts import Contract, Identifier
from finsight_core.forecasting.industry import IndustryForecast, project_industry
from finsight_core.forecasting.operations import OperatingCase, project_operations
from finsight_core.forecasting.series import Backtest, Model, SeriesForecast, backtest, predict
from finsight_core.forecasting.valuation import DCFCase, PeersCase, Scenarios, comparables, dcf, dcf_scenarios
from finsight_core.forecasting.warehouse_input import from_warehouse
from finsight_core.knowledge.library import EvidenceQuery, search_evidence
from finsight_core.knowledge.packs import resolve_pack
from finsight_core.registry import default_registry
from finsight_core.warehouse import WarehouseProvider, list_snapshots, snapshot_audit


INCOMPLETE_RESULTS = {"data_insufficient", "no_comparable_peers", "insufficient_peers", "financing_gap",
                      "incomplete_operating_projection", "nonpositive_target_fundamental"}


class ResearchError(ValueError):
    def __init__(self, status: str, message: str):
        super().__init__(message)
        self.status = status


class ToolResult(Contract):
    tool: str
    status: Literal["ok", "data_insufficient", "permission_required", "invalid_input", "failed"]
    result: dict | None = None
    message: str | None = None
    retryable: bool = False


class IndustryQuery(Contract):
    industry: Identifier


class MetricQuery(Contract):
    metric_id: Identifier
    version: str | None = None


class Empty(Contract):
    pass


class TableQuery(EvidenceQuery):
    document_id: Identifier
    kind: Literal["table"] = "table"


@dataclass(frozen=True)
class Tool:
    schema: type[Contract]
    description: str
    execute: Callable

    def spec(self, name: str) -> dict:
        return {
            "name": name, "description": self.description, "inputSchema": self.schema.model_json_schema(),
            "outputSchema": ToolResult.model_json_schema(),
            "annotations": {"readOnlyHint": True, "openWorldHint": False},
        }


class Toolkit:
    source_errors = (OSError, ValueError, duckdb.Error)

    def __init__(self, sources: Sources):
        self.sources = sources
        self.tools = {
            "list_data_providers": Tool(Empty, "List configured local sources and their scope.", self.providers),
            "resolve_entity": Tool(FinancialQuery, "Confirm an exact entity ID in visible financial observations.", self.resolve_entity),
            "fetch_financials": Tool(FinancialQuery, "Read financial observations with snapshot and row lineage.", self.financials),
            "validate_dataset": Tool(FinancialQuery, "Audit only the financial rows visible for the given entity and cutoff.", self.quality),
            "calculate_metrics": Tool(FinancialQuery, "Calculate versioned company metrics and input lineage.", self.company),
            "benchmark_companies": Tool(PeerQuery, "Compare explicitly identified peers in a matching financial period.", self.peers),
            "industry_framework": Tool(IndustryQuery, "Load a research method pack and its evidence requirements.", lambda q: resolve_pack(q.industry)),
            "get_metric_definition": Tool(MetricQuery, "Read the governed definition and lineage of a metric.", self.metric),
            "search_documents": Tool(EvidenceQuery, "Search local document evidence published by the cutoff.", self.documents),
            "extract_document_table": Tool(TableQuery, "Search parsed table candidates in a specified local PDF.", self.documents),
            "estimate_market_size": Tool(MarketCase, "Estimate market size from supplied, sourced drivers.", self.case(market_size)),
            "analyze_supply_demand": Tool(SupplyCase, "Reconcile a supplied supply-demand and inventory panel.", self.case(supply_balance)),
            "analyze_concentration": Tool(ConcentrationCase, "Calculate market concentration from supplied shares.", self.case(concentration)),
            "detect_anomalies": Tool(AnomalyQuery, "Screen warehouse financials for rule-based and optional time-series anomalies.", self.anomalies),
            "screen_anomaly_panel": Tool(ScreeningCase, "Screen a supplied point-in-time panel for fundamental anomalies.", self.case(screen)),
            "decompose_profit": Tool(AttributionCase, "Attribute profit or revenue changes to sourced product and region inputs.", self.case(attribute)),
            "forecast_fundamentals": Tool(OperatingCase, "Project the connected financial statements from explicit drivers.", self.case(project_operations)),
            "forecast_industry": Tool(IndustryForecast, "Project annual industry demand from explicit segment drivers.", self.case(project_industry)),
            "forecast_series": Tool(SeriesForecast, "Forecast a supplied vintage series using a cutoff.", self.case(predict, "series")),
            "forecast_warehouse": Tool(WarehouseForecast, "Run a naive baseline on a governed source financial field.", self.forecast_warehouse),
            "backtest_forecast": Tool(Backtest, "Score rolling forecasts with vintage-safe training and explicit target versions.", self.case(backtest, "series")),
            "run_valuation": Tool(DCFCase, "Calculate FCFF DCF and sensitivity for explicit assumptions.", self.case(dcf)),
            "value_scenarios": Tool(Scenarios, "Calculate comparable DCF scenarios.", self.scenarios),
            "value_comparables": Tool(PeersCase, "Calculate peer multiples with availability and basis checks.", self.case(comparables)),
        }

    def check_kind(self, kind):
        if kind != self.sources.data_kind:
            raise ResearchError("permission_required", "Input data kind differs from the configured research environment.")

    def database(self, path: Path | None, name: str) -> Path:
        if path is None or not path.is_file():
            raise ResearchError("data_insufficient", f"No configured {name} database is available.")
        with duckdb.connect(str(path), read_only=True) as db:
            row = db.execute("SELECT data_kind FROM environment WHERE singleton = true").fetchone()
        if row is None:
            raise ResearchError("data_insufficient", f"The {name} database has no data environment.")
        self.check_kind(row[0])
        return path

    def pin(self, query: FinancialQuery) -> FinancialQuery:
        path = self.database(self.sources.warehouse, "financial")
        known = list_snapshots(path)
        if query.snapshot_ids:
            if set(query.snapshot_ids) - {row["snapshot_id"] for row in known}:
                raise ResearchError("invalid_input", "One or more requested financial snapshots do not exist.")
            if any(row["status"] in ("pending_migration", "rejected") for row in known
                   if row["snapshot_id"] in query.snapshot_ids):
                raise ResearchError("invalid_input", "Requested financial snapshots require migration or were rejected.")
            return query
        ids = tuple(row["snapshot_id"] for row in known if row["status"] not in ("pending_migration", "rejected"))
        if not ids:
            raise ResearchError("data_insufficient", "No usable financial snapshots are available.")
        return query.model_copy(update={"snapshot_ids": ids})

    def provider(self, query: FinancialQuery) -> WarehouseProvider:
        path = self.database(self.sources.warehouse, "financial")
        return WarehouseProvider(path, query.snapshot_ids, query.retrieved_by)

    def records(self, query: FinancialQuery):
        earliest = query.start or date(max(1, query.end.year - 5), 1, 1)
        return self.provider(query).select_financials(query.entity_id, earliest, query.end, query.as_of,
                                                      consolidation=query.consolidation)

    def providers(self, _query: Empty) -> dict:
        return {
            "data_kind": self.sources.data_kind,
            "financial_warehouse": bool(self.sources.warehouse and self.sources.warehouse.is_file()),
            "document_library": bool(self.sources.documents and self.sources.documents.is_file()),
            "structured_inputs": True,
        }

    def resolve_entity(self, query: FinancialQuery) -> dict:
        records = self.records(query)
        return {"entity_id": query.entity_id, "status": "ok" if records else "data_insufficient",
                "visible_observations": len(records), "as_of": query.as_of}

    def financials(self, query: FinancialQuery) -> dict:
        records = self.records(query)
        return {"status": "ok" if records else "data_insufficient", "as_of": query.as_of,
                "rows": [{**item.observation.model_dump(mode="json"), "snapshot_id": item.snapshot_id,
                          "retrieved_at": item.retrieved_at} for item in records]}

    def quality(self, query: FinancialQuery) -> dict:
        return self.audit_rows(self.provider(query).path, self.records(query))

    @staticmethod
    def audit_rows(path: Path, records) -> dict:
        locators = {}
        for item in records:
            locators.setdefault(item.snapshot_id, set()).add(item.observation.locator)
        issues = [{"snapshot_id": snapshot, **issue}
                  for snapshot, rows in sorted(locators.items())
                  for issue in snapshot_audit(path, snapshot)["issues"] if issue["locator"] in rows]
        return {"status": ("review" if issues else "ok") if records else "data_insufficient",
                "selected_rows": len(records), "snapshot_ids": sorted(locators), "issues": issues}

    def company(self, query: FinancialQuery) -> dict:
        return analyze_company(self.provider(query), query.entity_id, query.end, query.as_of,
                               query.period_type, query.consolidation, query.start)

    def peers(self, query: PeerQuery) -> dict:
        return benchmark(self.provider(query), query.entity_id, query.peers, query.end, query.as_of,
                         query.period_type, query.consolidation, query.start, query.profiles)

    def anomalies(self, query: AnomalyQuery) -> dict:
        try:
            case = warehouse_case(self.provider(query), query.entity_id, query.industry, query.end, query.as_of,
                                  query.period_type, query.consolidation, query.rule_ids, query.time_series, query.history)
        except ValueError as error:
            if str(error) == "no financial observation for the selected period and cutoff":
                raise ResearchError("data_insufficient", str(error)) from None
            raise
        result = screen(case)
        return {**result, "run_id": report_id(result)}

    def forecast_warehouse(self, query: WarehouseForecast) -> dict:
        case = from_warehouse(self.provider(query), query.entity_id, query.metric, query.start or date.min,
                              query.end, query.as_of, query.period_type, query.consolidation,
                              query.horizon, Model(method="naive"))
        return {**predict(case), "warehouse_query": query.model_dump(mode="json")}

    def documents(self, query: EvidenceQuery) -> dict:
        path = self.database(self.sources.documents, "document")
        rows = search_evidence(path, query)
        return {"status": "ok" if rows else "data_insufficient", "matches": rows}

    @staticmethod
    def metric(query: MetricQuery) -> dict:
        return default_registry().get(query.metric_id, query.version).model_dump(mode="json")

    def case(self, calculate, context: str = "context"):
        def execute(case):
            self.check_kind(getattr(case, context, case).data_kind)
            omitted = ({"series": {"observations"}} if context == "series" else
                       {"peers": True} if isinstance(case, PeersCase) else
                       {"frames": True, "peer_tests": True, "expectations": True} if isinstance(case, ScreeningCase)
                       else None)
            return {"case": case.model_dump(mode="json", exclude=omitted), **calculate(case)}
        return execute

    def scenarios(self, case: Scenarios) -> dict:
        self.check_kind(case.cases[0].context.data_kind)
        return {"case": case.model_dump(mode="json"), **dcf_scenarios(case)}

    def call(self, name: str, arguments: dict) -> ToolResult:
        tool = self.tools.get(name)
        if tool is None:
            return ToolResult(tool=name, status="invalid_input", message="Unknown FinSight tool.")
        try:
            args = tool.schema.model_validate(arguments)
            result = tool.execute(args)
            insufficient = (result.get("status") in INCOMPLETE_RESULTS
                            or ("forecasts" in result and not any(row["status"] == "ok" for row in result["forecasts"]))
                            or any(row["status"] in INCOMPLETE_RESULTS for row in result.get("scenarios", ())
                                   if isinstance(row, dict))
                            or (name == "backtest_forecast" and result["comparable_folds"] == 0))
            status = "data_insufficient" if insufficient else "ok"
            return ToolResult(tool=name, status=status, result=result)
        except ResearchError as error:
            return ToolResult(tool=name, status=error.status, message=str(error))
        except PermissionError:
            return ToolResult(tool=name, status="permission_required", message="Local source access was denied.")
        except ValidationError as error:
            fields = ", ".join(".".join(map(str, issue["loc"])) for issue in error.errors()[:8])
            return ToolResult(tool=name, status="invalid_input", message=f"Check tool inputs: {fields}")
        except (ValueError, KeyError) as error:
            return ToolResult(tool=name, status="invalid_input", message=str(error))
        except duckdb.IOException as error:
            retryable = any(word in str(error).casefold() for word in ("lock", "another process"))
            return ToolResult(tool=name, status="failed", retryable=retryable,
                              message="Local source could not be read. Check for an active database writer.")
        except (OSError, duckdb.Error, ArithmeticError):
            return ToolResult(tool=name, status="failed", message="Local source or calculation failed. Check source configuration and data.")
