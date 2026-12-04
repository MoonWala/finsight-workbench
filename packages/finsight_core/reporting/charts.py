import csv
import io
from collections import defaultdict
from decimal import Decimal, ROUND_HALF_UP, localcontext
from html import escape

from finsight_core.registry import default_registry
from finsight_core.reporting.audit import VerifiedClaim
from finsight_core.reporting.contracts import Archive, ChartPoint, ChartSpec, Fact


CLAIM_TYPES = {"calculated_metric": "披露数据计算", "forecast": "模型预测", "market_estimate": "市场情景测算",
               "valuation_estimate": "模型估值", "screening_signal": "待核验筛查信号", "industry_metric": "行业计算"}
METRICS = {"revenue": "营业收入", "net_profit": "净利润", "fcff": "企业自由现金流",
           "equity_value": "股权价值", "market_size": "市场规模", "size": "市场规模",
           "tam": "潜在市场 TAM", "sam": "可服务市场 SAM", "som": "可取得市场 SOM",
           "low": "谨慎情景", "base": "基准情景", "high": "乐观情景",
           "supply_demand_gap": "供需差额", "hhi_0_to_10000": "赫芬达尔–赫希曼指数"}
NOTE_TYPES = {"mechanism": "可能机制", "implication": "研究含义", "falsification": "反证条件",
              "risk": "风险与待核验", "recommendation": "研究建议"}


def metric_label(fact: Fact) -> str:
    if fact.type == "calculated_metric":
        text = default_registry().get(fact.metric).display_name
    else:
        text = METRICS.get(fact.metric, fact.metric or fact.label or "筛查信号")
    return f"{text} · {fact.label}" if fact.label and fact.metric else text


def display_number(value: Decimal) -> str:
    if value and (abs(value).adjusted() < -2 or abs(value).adjusted() > 12):
        return format(value, ".3E")
    with localcontext() as context:
        context.prec = 32
        rounded = value.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
        return format(rounded or Decimal(0), ",.2f").rstrip("0").rstrip(".")


def display_value(fact: Fact) -> tuple[Decimal, str]:
    unit = fact.unit
    if unit == "ratio":
        if fact.type == "calculated_metric" and default_registry().get(fact.metric).display_unit == "multiple":
            return fact.value, "倍"
        with localcontext() as context:
            context.prec = 80
            return fact.value * 100, "%"
    if unit in ("currency_unit:CNY", "CNY"):
        return fact.value, "元（CNY）"
    if unit.startswith("currency_unit:"):
        return fact.value, unit.split(":", 1)[1]
    return fact.value, unit


def period_label(fact: Fact) -> str:
    return fact.period_end.isoformat() if fact.period_end else str(fact.year) if fact.year else ""


def chart_specs(archive: Archive, claims: list[VerifiedClaim]) -> tuple[ChartSpec, ...]:
    groups = defaultdict(list)
    for claim in claims:
        fact = claim.fact
        if fact.value is not None:
            displayed, unit = display_value(fact)
            label = " · ".join(filter(None, (metric_label(fact), period_label(fact))))
            groups[fact.type, unit].append(ChartPoint(
                claim_id=claim.id, label=label, raw_value=fact.value, displayed_value=displayed, value_type=fact.type,
                result_pointer=fact.result_pointer, evidence_ids=tuple(source.id for source in claim.sources),
            ))
    specs = []
    for (kind, unit), points in groups.items():
        for start in range(0, len(points), 10):
            specs.append(ChartSpec(
                id=f"chart-{len(specs) + 1:02d}", title=f"{CLAIM_TYPES[kind]}（{unit}）",
                as_of=archive.plan.as_of, data_kind=archive.plan.data_kind, unit=unit,
                calculation="比率 × 100；原值和显示值均在图表数据中" if unit == "%" else
                "沿用结论的原始单位及数值，明细保留计算和来源指针",
                points=tuple(points[start:start + 10]),
            ))
    return tuple(specs)


def svg_chart(spec: ChartSpec) -> str:
    height = 90 + 44 * len(spec.points)
    base = Decimal(0)
    low = min(base, *(row.displayed_value for row in spec.points))
    high = max(base, *(row.displayed_value for row in spec.points))
    domain = high - low or Decimal(1)
    def position(value):
        return 320 + float((value - low) / domain) * 300

    zero = position(base)
    rows = [
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 800 {height}" role="img">',
        f'<title>{escape(spec.title)}</title>',
        f'<rect width="800" height="{height}" fill="#f7fafc" rx="12"/>',
        f'<text x="24" y="36" font-size="20" fill="#1d3445">{escape(spec.title)}</text>',
        f'<path d="M{zero:.2f} 58 V{height - 20}" stroke="#7891a4" stroke-width="1"/>',
    ]
    color = "#28728d" if spec.points[0].value_type == "calculated_metric" else "#7460a3"
    for index, point in enumerate(spec.points):
        row_y = 72 + 44 * index
        x = position(point.displayed_value)
        label = point.label if len(point.label) < 30 else point.label[:27] + "…"
        rows.extend([
            f'<g><title>{escape(point.label)} · {escape(display_number(point.displayed_value))}</title>',
            f'<text x="24" y="{row_y + 11}" font-size="14" fill="#1d3445">{escape(label)}</text>',
            f'<rect x="{min(x, zero):.2f}" y="{row_y - 6}" width="{abs(x - zero):.2f}" height="23" rx="3" fill="{color}"/>',
            f'<text x="650" y="{row_y + 11}" font-size="15" fill="#1d3445">{escape(display_number(point.displayed_value))}</text></g>',
        ])
    return "\n".join([*rows, "</svg>"])


def csv_chart(spec: ChartSpec) -> str:
    content = io.StringIO(newline="")
    writer = csv.writer(content)
    writer.writerow(("claim_id", "label", "raw_value", "displayed_value", "unit", "value_type", "as_of",
                     "result_pointer", "evidence_ids"))
    for point in spec.points:
        label = point.label
        if label.lstrip().startswith(("=", "+", "-", "@")):
            label = "'" + label
        writer.writerow((point.claim_id, label, point.raw_value, point.displayed_value, spec.unit, point.value_type,
                         spec.as_of, point.result_pointer, " ".join(point.evidence_ids)))
    return content.getvalue()
