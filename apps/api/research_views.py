"""View projections preserve archived values and model context."""

from decimal import Decimal, localcontext


def projection(archive):
    results = archive["results"]
    forecast = results.get("forecast", {})
    valuation = results.get("valuation", {})
    if "periods" in forecast:
        case = forecast["case"]
        context = case["context"]
        periods = forecast["periods"]
        model = "industry" if periods and "market_size" in periods[0] else "operations"
        scope = (case.get("industry"), case.get("geography"), case.get("quantity_unit"), context["currency"])
        points = [
            (str(period["year"]), period["market_size"] if model == "industry" else period["valuation_inputs"]["fcff"])
            for period in periods
        ]
        return model, context["monetary_unit"], scope, points
    if "forecasts" in forecast:
        return ("financial_forecast", forecast["unit"], (forecast["metric"],),
                [(row["target_period"], row["prediction"]) for row in forecast["forecasts"] if row["status"] == "ok"])
    if "equity_value" in valuation and "sensitivity" in valuation:
        context = valuation["case"]["context"]
        return "dcf", context["monetary_unit"], (context["currency"], context["sector_kind"]), [
            ("equity_value", valuation["equity_value"]),
        ]
    raise ValueError("两次运行均须包含同类预测或单一 DCF 结果")


def model_changes(before, after, pointer=""):
    if before == after:
        return
    if isinstance(before, dict) and isinstance(after, dict):
        for key in sorted(before.keys() | after.keys()):
            token = key.replace("~", "~0").replace("/", "~1")
            yield from model_changes(before.get(key), after.get(key), f"{pointer}/{token}")
    elif isinstance(before, list) and isinstance(after, list) and len(before) == len(after):
        for index, (left, right) in enumerate(zip(before, after, strict=True)):
            yield from model_changes(left, right, f"{pointer}/{index}")
    else:
        yield {"pointer": pointer, "before": before, "after": after}


def compare_runs(before, after, before_plan, after_plan):
    keys = ("target", "as_of", "data_kind")
    if any(before["plan"][key] != after["plan"][key] for key in keys):
        raise ValueError("比较要求主体、研究截止日和数据环境相同")
    left_model, unit, left_scope, left_rows = projection(before)
    right_model, right_unit, right_scope, right_rows = projection(after)
    if (left_model, unit, left_scope) != (right_model, right_unit, right_scope):
        raise ValueError("模型、单位或统计范围不一致")
    baseline = dict(left_rows)
    points = []
    with localcontext() as context:
        context.prec = 80
        for period, raw in right_rows:
            if period not in baseline or raw is None or baseline[period] is None:
                continue
            left = Decimal(str(baseline[period]))
            right = Decimal(str(raw))
            points.append({"period": period, "before": str(left), "after": str(right), "difference": str(right - left)})
    if not points:
        raise ValueError("两次运行没有共同可比较的有效期间")
    selector = "valuation" if left_model == "dcf" else "forecast"
    return {"model": left_model, "unit": unit, "as_of": before["plan"]["as_of"], "points": points,
            "earlier_only": sorted(set(baseline) - {key for key, _ in right_rows}),
            "later_only": sorted({key for key, _ in right_rows} - set(baseline)),
            "changes": list(model_changes(before_plan.get(selector), after_plan.get(selector), f"/{selector}"))}
