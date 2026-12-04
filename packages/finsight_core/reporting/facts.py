from datetime import date
from decimal import Decimal, localcontext
from statistics import median

from finsight_core.agent.workflow import HEADLINE_METRICS, pointer_token
from finsight_core.analysis.industry import ConcentrationCase, MarketCase, SupplyCase, concentration, market_size, supply_balance
from finsight_core.forecasting.industry import IndustryForecast, project_industry
from finsight_core.forecasting.operations import OperatingCase, project_operations
from finsight_core.forecasting.series import SeriesForecast, predict
from finsight_core.forecasting.valuation import DCFCase, Scenarios, dcf, dcf_scenarios
from finsight_core.governance import normalize_amount
from finsight_core.registry import default_registry
from finsight_core.reporting.contracts import Archive, Fact


def number(value) -> Decimal:
    if not isinstance(value, (str, int, Decimal)) or isinstance(value, bool):
        raise ValueError("archive value must be an exact decimal string or integer")
    result = Decimal(value)
    if not result.is_finite() or abs(result.adjusted()) > 300:
        raise ValueError("archive value is outside the supported numeric range")
    return result


def resolve_pointer(document, pointer: str):
    if not pointer.startswith("/"):
        raise ValueError("expected an absolute JSON Pointer")
    item = document
    for token in pointer[1:].split("/"):
        key = token.replace("~1", "/").replace("~0", "~")
        if pointer_token(key) != token:
            raise ValueError("invalid JSON Pointer escape")
        if isinstance(item, list):
            if not key.isascii() or not key.isdecimal() or (key != "0" and key.startswith("0")):
                raise ValueError("invalid JSON Pointer index")
            item = item[int(key)]
        else:
            item = item[key]
    return item


def catalog(archive: Archive) -> dict[str, Fact]:
    found = {}
    sections = archive.results
    company = sections.get("company", sections.get("peers", {}).get("target", {}))
    company_path = "/results/company" if "company" in sections else "/results/peers/target"
    for index, row in enumerate(company.get("metrics", [])):
        if row["metric_id"] in HEADLINE_METRICS and row["value"] is not None:
            pointer = f"{company_path}/metrics/{index}"
            found[pointer] = Fact("calculated_metric", pointer, row["metric_id"], number(row["value"]), row["unit"],
                                  date.fromisoformat(company["period_end"]), currency=company.get("currency"))

    for index, event in enumerate(sections.get("anomalies", {}).get("events", [])):
        pointer = f"/results/anomalies/events/{index}"
        found[pointer] = Fact("screening_signal", pointer, event_id=event["event_id"],
                              label=event.get("title") or event.get("rule_id") or "异常筛查信号")

    market = sections.get("market", {})
    if market.get("case"):
        estimates = market.get("scenarios") or {
            metric: market[metric] for metric in ("size", "tam", "sam", "som") if metric in market
        }
        for label, amount in estimates.items():
            path = "scenarios/" if "scenarios" in market else ""
            pointer = f"/results/market/{path}{pointer_token(label)}"
            found[pointer] = Fact("market_estimate", pointer, label, number(amount), market["case"]["currency"],
                                  period_end=date.fromisoformat(market["case"]["context"]["period_end"]),
                                  evidence_pointer="/results/market/case/context")

    forecast = sections.get("forecast", {})
    for index, row in enumerate(forecast.get("forecasts", [])):
        if row["status"] == "ok":
            pointer = f"/results/forecast/forecasts/{index}"
            found[pointer] = Fact("forecast", pointer, forecast["metric"], number(row["prediction"]), forecast["unit"],
                                  date.fromisoformat(row["target_period"]))
    for index, row in enumerate(forecast.get("periods", [])):
        metric = "market_size" if "market_size" in row else "fcff"
        value = row[metric] if metric == "market_size" else row["valuation_inputs"][metric]
        pointer = f"/results/forecast/periods/{index}"
        found[pointer] = Fact("forecast", pointer, metric, number(value),
                              forecast["case"]["context"]["monetary_unit"], year=row["year"],
                              evidence_pointer="/results/forecast/case/context")

    valuation = sections.get("valuation", {})
    case = valuation.get("case", {})
    rows = ([(row, f"/results/valuation/scenarios/{index}",
              f"/results/valuation/case/cases/{index}/context", case["cases"][index]["context"])
             for index, row in enumerate(valuation["scenarios"])]
            if "scenarios" in valuation else
            [(valuation, "/results/valuation", "/results/valuation/case/context", case.get("context", {}))])
    for row, pointer, context, attributes in rows:
        if row.get("equity_value") is not None:
            found[pointer] = Fact("valuation_estimate", pointer, "equity_value", number(row["equity_value"]),
                                  attributes["monetary_unit"], evidence_pointer=context, label=row.get("scenario"))
    for entity, peer in sections.get("peers", {}).get("peers", {}).items():
        for index, row in enumerate(peer["metrics"]):
            if row["metric_id"] in HEADLINE_METRICS and row["value"] is not None:
                pointer = f"/results/peers/peers/{pointer_token(entity)}/metrics/{index}"
                found[pointer] = Fact("calculated_metric", pointer, row["metric_id"], number(row["value"]), row["unit"],
                                      date.fromisoformat(peer["period_end"]), currency=peer.get("currency"), label=entity)
    for name, output, unit in (("supply", "supply_demand_gap", None), ("concentration", "hhi_0_to_10000", "HHI")):
        row = sections.get(name, {})
        if output in row:
            case = row["case"]
            pointer = f"/results/{name}/{output}"
            found[pointer] = Fact("industry_metric", pointer, output, number(row[output]), unit or case["quantity_unit"],
                                  date.fromisoformat(case["context"]["period_end"]),
                                  evidence_pointer=f"/results/{name}/case/context", label=row.get("label"))
    return found


def financial_replay(fact: Fact, row: dict) -> Decimal:
    definition = default_registry().get(fact.metric, row["definition_version"])
    if row["formula"] != definition.formula or row["unit"] != definition.unit:
        raise ValueError("financial calculation does not match the governed metric definition")
    by_field = {}
    for source in row["inputs"]:
        amount = normalize_amount(number(source["raw_value"]), source["unit"]) * source["coefficient"]
        if fact.currency and source["currency"] != fact.currency:
            raise ValueError("financial inputs use different currencies")
        by_field.setdefault((source["field"], source["period_end"]), []).append(amount)
    period = fact.period_end.isoformat()

    def amount(field: str) -> Decimal:
        total = sum(v for (name, _), values in by_field.items() if name == field for v in values)
        if not any(name == field for name, _ in by_field):
            raise ValueError(f"missing calculated input: {field}")
        return total

    match fact.metric:
        case "revenue_yoy":
            dates = sorted(end for field, end in by_field if field == "revenue")
            if len(dates) != 2 or dates[-1] != period:
                raise ValueError("revenue inputs do not reach the stated period")
            prior, current = (sum(by_field["revenue", end]) for end in dates)
            return current / prior - 1
        case "gross_margin":
            revenue = amount("revenue")
            return (revenue - amount("operating_cost")) / revenue
        case "debt_asset_ratio":
            return amount("total_liabilities") / amount("total_assets")
        case "operating_cash_flow_to_net_profit":
            return amount("operating_cash_flow") / amount("net_profit")
    raise ValueError("unrecognized report metric")


class Replay:
    def __init__(self, archive: Archive):
        self.sections = archive.results
        self.document = {"results": self.sections}
        self.models = {}

    def check(self, fact: Fact) -> tuple[str, str]:
        node = resolve_pointer(self.document, fact.result_pointer)
        with localcontext() as precision:
            precision.prec = 48
            if fact.type == "calculated_metric":
                parent = resolve_pointer(self.document, fact.result_pointer.split("/metrics/")[0])
                if fact.metric == "revenue_yoy" and parent["construction"] != "reported":
                    return "archive_match", node["formula"]
                result, formula = financial_replay(fact, node), node["formula"]
            elif fact.type == "market_estimate":
                root = self.sections["market"]
                replay = self.once("market", root, lambda case: market_size(MarketCase.model_validate(case)))
                if "scenarios" in replay:
                    result = replay["scenarios"][fact.metric]
                else:
                    result = replay[fact.metric]
                formula = root["formula"]
            elif fact.type == "industry_metric":
                if fact.metric == "supply_demand_gap":
                    root = self.sections["supply"]
                    replay = self.once("supply", root, lambda case: supply_balance(SupplyCase.model_validate(case)))
                    result, formula = replay[fact.metric], "生产 + 进口 − 国内消费 − 出口"
                else:
                    root = self.sections["concentration"]
                    replay = self.once("concentration", root, lambda case: concentration(ConcentrationCase.model_validate(case)))
                    result, formula = replay[fact.metric], "份额平方和 × 10,000"
            elif fact.type == "forecast":
                root = self.sections["forecast"]
                if "forecasts" in root:
                    method = root["model"]["method"]
                    if method in ("naive", "seasonal_naive"):
                        result = node["training"][-1]["value"]
                    else:
                        case = {**root["case"], "series": {**root["case"]["series"], "observations": node["training"]}}
                        rows = predict(SeriesForecast.model_validate(case))["forecasts"]
                        match = next((row for row in rows if row["target_period"] == node["target_period"]), None)
                        if not match:
                            raise ValueError("forecast horizon differs from the recorded case")
                        result = match["prediction"]
                    formula = method
                else:
                    industry = fact.metric == "market_size"
                    calculate = (lambda case: project_industry(IndustryForecast.model_validate(case))) if industry else (
                        lambda case: project_operations(OperatingCase.model_validate(case)))
                    replay = self.once("forecast", root, calculate)
                    row = replay["periods"][int(fact.result_pointer.rsplit("/", 1)[1])]
                    result = row["market_size"] if industry else row["valuation_inputs"]["fcff"]
                    formula = "目标群体数 × 渗透率 × 频次 × 价格" if industry else "NOPAT + 折旧 − 资本支出 − 营运资本变动"
            elif fact.type == "valuation_estimate":
                root = self.sections["valuation"]
                case = root["case"]
                if "scenarios" in root:
                    replay = self.once("valuation", root, lambda data: dcf_scenarios(Scenarios.model_validate(data)))
                    result = replay["scenarios"][int(fact.result_pointer.rsplit("/", 1)[1])]["equity_value"]
                    formula = "显性期 FCFF 现值 + 终值现值 − 净债务"
                elif "source" in case:
                    replay = self.once("valuation", root, lambda data: dcf(DCFCase.model_validate(data)))
                    result, formula = replay["equity_value"], "显性期 FCFF 现值 + 终值现值 − 净债务"
                else:
                    multiples = [number(row["multiple"]) for row in root["accepted"].values()]
                    result = median(multiples) * number(case["target_fundamental"]) - number(case.get("net_debt") or 0)
                    formula = "同业倍数中位数 × 目标基本面 − 适用净债务"
            else:
                return "archive_match", "异常筛查规则及其诊断"
            if number(result) != fact.value:
                raise ValueError("the archived calculation differs from an independent replay")
            return "recomputed", formula

    def once(self, name: str, root: dict, calculate):
        if name not in self.models:
            self.models[name] = calculate(root["case"])
        return self.models[name]
