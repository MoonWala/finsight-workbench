import re
from dataclasses import dataclass
from html import escape

from finsight_core.reporting.audit import VerifiedClaim
from finsight_core.reporting.charts import CLAIM_TYPES, NOTE_TYPES, display_number, display_value, metric_label, period_label, svg_chart
from finsight_core.reporting.contracts import Archive, ChartSpec, Commentary, SourceReference, Template
from finsight_core.reporting.facts import number, resolve_pointer


TITLES = {"company": "公司深度研究", "industry": "行业深度研究", "thematic": "专题研究"}
STATUS_LABELS = {"pass": "结构化审计通过", "review_required": "待复核草稿"}
TASK_NAMES = {"company": "公司财务", "peers": "同业对标", "industry": "行业框架", "market": "市场规模",
              "supply": "供需平衡", "concentration": "竞争集中度", "documents": "文档证据",
              "anomalies": "异常筛查", "attribution": "经营归因", "forecast": "预测",
              "backtest": "滚动回测", "valuation": "估值", "financials": "财务输入", "industry_data": "行业基础数据"}
SECTIONS = {
    "company": (("财务质量与资本回报", "financial"), ("同行业公司对比", "peers"),
                ("市场与行业环境", "industry"), ("基本面异常与风险", "anomalies"),
                ("经营预测", "forecast"), ("价值评估与情景", "valuation")),
    "industry": (("市场定义、规模与增长驱动", "industry"), ("产业链样本与公司财务", "financial"),
                 ("重点公司横向对标", "peers"), ("异常线索与风险", "anomalies"),
                 ("行业预测与情景", "forecast"), ("重点标的估值", "valuation")),
}


def plain(value) -> str:
    return " ".join(str(value).split())


def md_text(value) -> str:
    safe = re.sub(r"([\\`*_{}\[\]#!|])", r"\\\1", plain(value))
    return safe.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def group(claim: VerifiedClaim) -> str:
    fact = claim.fact
    if fact.type == "calculated_metric":
        return "peers" if claim.supplemental else "financial"
    return {"market_estimate": "industry", "industry_metric": "industry", "forecast": "forecast",
            "valuation_estimate": "valuation", "screening_signal": "anomalies"}[fact.type]


def proposed_template(archive: Archive) -> Template:
    return "company" if "company" in archive.plan.tasks or "peers" in archive.plan.tasks else (
        "industry" if set(archive.plan.tasks).intersection({"industry", "market", "supply", "concentration"})
        else "thematic"
    )


@dataclass(frozen=True)
class Presentation:
    archive: Archive
    template: Template
    claims: tuple[VerifiedClaim, ...]
    notes: Commentary
    charts: tuple[ChartSpec, ...]
    references: tuple[SourceReference, ...]
    audit: dict

    @property
    def title(self):
        return f"{self.archive.plan.target}｜{TITLES[self.template]}"

    def sections(self):
        layout = "industry" if self.template == "industry" else "company"
        for title, key in SECTIONS[layout]:
            values = tuple(claim for claim in self.claims if group(claim) == key)
            if values:
                yield title, values

    def scope(self):
        plan = self.archive.plan
        yield "研究对象", plan.target
        yield "可得资料截止日", plan.as_of.isoformat()
        yield "数据环境", "合成数据" if plan.data_kind == "test" else "实际来源数据"
        yield "覆盖任务", "、".join(TASK_NAMES.get(task, task) for task in plan.tasks)
        if plan.industry:
            yield "行业", plan.industry
        if plan.financial:
            yield "财务口径", f"{plan.financial.get('period_type', '')} / {plan.financial.get('consolidation', '')}"
        market = self.archive.results.get("market", {}).get("case", {}).get("context", {})
        if market.get("scope"):
            yield "市场口径", market["scope"]
        yield "运行编号", self.archive.run_id

    def gaps(self):
        for name, item in self.archive.missing.items():
            yield (TASK_NAMES.get(name, name), item.get("message") or item.get("status", "缺少依据"))
        if self.archive.results.get("peers", {}).get("excluded"):
            excluded = self.archive.results["peers"]["excluded"]
            yield "同业剔除", "；".join(f"{entity}（{reason}）" for entity, reason in excluded.items())
        if self.template == "company" and not self.audit["document_evidence_ids"]:
            yield "业务结构、产品与竞争优势", "缺少可核验的披露材料，暂未形成判断。"
        if self.template == "industry" and not self.audit["document_evidence_ids"]:
            yield "产业链、技术与政策", "缺少可核验的文档证据，暂未形成判断。"
        if self.archive.results.get("anomalies") and not self.archive.results["anomalies"].get("events"):
            yield "异常筛查", "本次运行没有触发信号。样本范围和未参与筛查的指标见运行记录。"
        if any(row["code"] == "original_snapshot_unverified" for row in self.audit["warnings"]):
            yield "原始快照", "当前仅复核归档中的计算与证据。接入原财务仓库后可完成独立复算。"

    def assumptions(self):
        valuation = self.archive.results.get("valuation", {}).get("case", {})
        for claim in self.claims:
            if claim.fact.type != "valuation_estimate":
                continue
            if "cases" in valuation:
                context_path = claim.fact.evidence_pointer.rsplit("/", 1)[0]
                case = resolve_pointer({"results": self.archive.results}, context_path)
            else:
                case = valuation
            if "wacc" in case:
                wacc = display_number(number(case["wacc"]) * 100)
                growth = display_number(number(case["terminal_growth"]) * 100)
                leverage = display_number(number(case["net_debt"]))
                inputs = f"WACC {wacc}% · 永续增长 {growth}% · 净债务 {leverage} {claim.fact.unit}"
                yield claim, inputs


def assurance_label(claim: VerifiedClaim) -> str:
    if claim.snapshot_verified and claim.assurance == "recomputed":
        return "原始快照核对及计算复算"
    return "归档计算复算" if claim.assurance == "recomputed" else "已核对运行结果与证据"


def reference_columns(row: SourceReference) -> tuple[str, str, str]:
    ref = row.reference
    if isinstance(ref.get("source"), dict):
        doc = ref["source"]
        return (doc.get("title") or doc.get("publisher") or ref["document_id"],
                f"第 {ref['page']} 页 · {ref['region_id']}", doc["published_on"])
    locator = ref["locator"]
    if ref.get("snapshot_id"):
        locator += f" · 快照 {ref['snapshot_id']}"
    return ref.get("source_id") or ref["source"], locator, ref.get("available_at") or ref["available_on"]


def claim_columns(claim: VerifiedClaim) -> tuple[str, str, str, str]:
    fact = claim.fact
    date_label = period_label(fact) or "—"
    if fact.value is None:
        return metric_label(fact), CLAIM_TYPES[fact.type], date_label, "待核验"
    amount, unit = display_value(fact)
    formatted = display_number(amount) + (unit if unit in ("%", "倍") else f" {unit}")
    return metric_label(fact), CLAIM_TYPES[fact.type], date_label, formatted


def markdown(report: Presentation) -> str:
    rows = [f"# {md_text(report.title)}", "", f"**{STATUS_LABELS[report.audit['status']]}**", "", "## 研究范围", ""]
    rows.extend(f"- **{label}**　{md_text(value)}" for label, value in report.scope())
    for heading, claims in report.sections():
        rows.extend(["", f"## {heading}", "", "| 指标或信号 | 类型 | 期间 | 数值 | 证据 |", "| --- | --- | --- | --- | --- |"])
        for claim in claims:
            links = " · ".join(f"[{source.id}](#evidence-{source.id})" for source in claim.sources)
            columns = " | ".join(md_text(col) for col in claim_columns(claim))
            rows.append(f"| [`{claim.id}`](#claim-{claim.id}) {columns} | {links} |")
    assumptions = list(report.assumptions())
    if assumptions:
        rows.extend(["", "## 估值假设", ""])
        rows.extend(f"- [{claim.id}](#claim-{claim.id})　{md_text(inputs)}" for claim, inputs in assumptions)
    if report.charts:
        rows.extend(["", "## 图表", ""])
        for spec in report.charts:
            links = " · ".join(f"[{point.claim_id}](#claim-{point.claim_id})" for point in spec.points)
            rows.extend([f"### {md_text(spec.title)}", "", f"![{md_text(spec.title)}](charts/{spec.id}.svg)", "",
                         f"定量结论 {links} · [图表原始数据](charts/{spec.id}.csv)", ""])
    if report.notes.notes:
        rows.extend(["", "## 解释、反证与研究含义", ""])
        for note in report.notes.notes:
            links = " · ".join(f"[{key}](#claim-{key})" for key in note.claim_ids)
            rows.append(f"- **{NOTE_TYPES[note.kind]}**　{md_text(note.text)}。依据 {links}。")
    gaps = list(report.gaps())
    if gaps:
        rows.extend(["", "## 风险、限制与数据缺口", ""])
        rows.extend(f"- **{md_text(key)}**　{md_text(message)}" for key, message in gaps)
    if report.claims:
        rows.extend(["", "## 附录 · 结论、计算与证据索引", ""])
        for claim in report.claims:
            links = " · ".join(f"[{source.id}](#evidence-{source.id})" for source in claim.sources)
            rows.extend([f'<a id="claim-{claim.id}"></a>',
                         f"- **{claim.id}**　{assurance_label(claim)}。{md_text(claim.calculation)}",
                         f"  结果路径 {md_text(claim.fact.result_pointer)} · {links}"])
    if report.references:
        rows.extend(["", "## 附录 · 原始来源", ""])
        for source in report.references:
            origin, locator, available = map(md_text, reference_columns(source))
            rows.extend([f'<a id="evidence-{source.id}"></a>', f"- **{source.id}**　{origin} · {locator} · {available}",
                         f"  证据路径 {md_text(source.pointer)}"])
    return "\n".join(rows) + "\n"


STYLE = """
:root{--ink:#182d3a;--muted:#546b76;--accent:#136a76;--mist:#eff5f5;--line:#d9e4e8}
*{box-sizing:border-box}html{scroll-behavior:smooth}
body{font-family:"Microsoft YaHei","Noto Sans CJK SC",system-ui,sans-serif;background:#eaf0f2;color:var(--ink);margin:0}
main{width:min(986px,100%);margin:auto;background:#fff;padding:48px clamp(18px,6vw,64px)}
header{border-top:7px solid var(--accent);padding:18px 0 14px;border-bottom:1px solid var(--line)}
h1{font-size:clamp(24px,4vw,42px);margin:14px 0;line-height:1.35;letter-spacing:-.025em}
h2{font-size:23px;margin-top:40px;letter-spacing:-.025em}h3{font-size:18px}
p,li{line-height:1.65}a{color:var(--accent);text-underline-offset:.16em}
.muted{color:var(--muted)}.status{color:var(--accent);font-weight:700}.review{color:#924a13}
dl{display:grid;grid-template-columns:minmax(100px,160px) minmax(0,1fr);margin:0;padding:12px 0}
dt,dd{margin:0;padding:7px 0;border-bottom:1px solid var(--line);overflow-wrap:anywhere}dt{color:var(--muted)}
table{width:100%;border-collapse:collapse;font-size:14px}th,td{text-align:left;padding:10px 8px;border-bottom:1px solid var(--line)}
th{background:var(--mist)}td.amount{font-variant-numeric:tabular-nums;font-weight:650}
details{margin:8px 0;padding:12px 14px;background:#f7fafb;overflow-wrap:anywhere}summary{cursor:pointer;font-weight:600}
code{font-size:.83em;overflow-wrap:anywhere;color:#344e5f}figure{margin:14px 0 22px}
svg{width:100%;height:auto;font-family:"Microsoft YaHei","Noto Sans CJK SC",system-ui,sans-serif}
figcaption{padding:8px 3px;font-size:13px;color:var(--muted)}
@page{size:A4;margin:14mm}
@media print{body{background:white}main{width:100%;padding:0}figure,details,tr{break-inside:avoid}
thead{display:table-header-group}h2{break-after:avoid;margin-top:20px}a{color:inherit}
details{padding:5px 7px}details p{margin:4px 0}}
"""


def html(report: Presentation) -> str:
    esc = lambda value: escape(plain(value), quote=True)
    rows = [
        '<!doctype html><html lang="zh-CN"><head><meta charset="utf-8">',
        '<meta name="viewport" content="width=device-width, initial-scale=1">',
        '<meta http-equiv="Content-Security-Policy" content="default-src \'none\'; style-src \'unsafe-inline\'; img-src \'self\' data:">',
        f"<title>{esc(report.title)}</title><style>{STYLE}</style></head><body><main>",
        f'<header><p class="muted">FinSight · 研究报告</p><h1>{esc(report.title)}</h1>',
        f'<p class="status {"review" if report.audit["status"] != "pass" else ""}">'
        f'{STATUS_LABELS[report.audit["status"]]}</p></header><section><h2>研究范围</h2><dl>',
    ]
    for label, value in report.scope():
        rows.append(f"<dt>{esc(label)}</dt><dd>{esc(value)}</dd>")
    rows.append("</dl></section>")
    for heading, claims in report.sections():
        rows.extend([f"<section><h2>{esc(heading)}</h2><table>",
                     "<thead><tr><th>指标或信号</th><th>类型</th><th>期间</th><th>数值</th><th>证据</th></tr></thead><tbody>"])
        for claim in claims:
            label, kind, period, value = map(esc, claim_columns(claim))
            links = " · ".join(f'<a href="#evidence-{source.id}">{source.id}</a>' for source in claim.sources)
            rows.append(f'<tr><td><a href="#claim-{claim.id}">{claim.id}</a> {label}</td><td>{kind}</td><td>{period}</td>'
                        f'<td class="amount">{value}</td><td>{links}</td></tr>')
        rows.append("</tbody></table></section>")
    assumptions = list(report.assumptions())
    if assumptions:
        rows.append("<section><h2>估值假设</h2><ul>")
        rows.extend(f'<li><a href="#claim-{claim.id}">{claim.id}</a>　{esc(inputs)}</li>' for claim, inputs in assumptions)
        rows.append("</ul></section>")
    if report.charts:
        rows.append("<section><h2>图表</h2>")
        for spec in report.charts:
            links = " · ".join(f'<a href="#claim-{p.claim_id}">{p.claim_id}</a>' for p in spec.points)
            rows.append(f'<figure>{svg_chart(spec)}<figcaption>定量结论 {links} · '
                        f'<a href="charts/{spec.id}.csv">图表原始数据</a></figcaption></figure>')
        rows.append("</section>")
    if report.notes.notes:
        rows.append("<section><h2>解释、反证与研究含义</h2><ul>")
        for note in report.notes.notes:
            links = " · ".join(f'<a href="#claim-{key}">{key}</a>' for key in note.claim_ids)
            rows.append(f"<li><strong>{NOTE_TYPES[note.kind]}</strong>　{esc(note.text)}。依据 {links}。</li>")
        rows.append("</ul></section>")
    gaps = list(report.gaps())
    if gaps:
        rows.append("<section><h2>风险、限制与数据缺口</h2><ul>")
        rows.extend(f"<li><strong>{esc(key)}</strong>　{esc(message)}</li>" for key, message in gaps)
        rows.append("</ul></section>")
    if report.claims:
        rows.append("<section><h2>附录 · 结论、计算与证据索引</h2>")
        for claim in report.claims:
            links = " · ".join(f'<a href="#evidence-{source.id}">{source.id}</a>' for source in claim.sources)
            rows.append(f'<details id="claim-{claim.id}" open><summary>{claim.id} · {esc(metric_label(claim.fact))}</summary>'
                        f"<p>{assurance_label(claim)}。{esc(claim.calculation)}</p><code>{esc(claim.fact.result_pointer)}</code>"
                        f"<p>{links}</p></details>")
        rows.append("</section>")
    if report.references:
        rows.append("<section><h2>附录 · 原始来源</h2>")
        for source in report.references:
            origin, locator, available = map(esc, reference_columns(source))
            rows.append(f'<details id="evidence-{source.id}" open><summary>{source.id} · {origin}</summary>'
                        f"<p>{locator} · {available}</p><code>{esc(source.pointer)}</code></details>")
        rows.append("</section>")
    rows.append("</main></body></html>")
    return "\n".join(rows) + "\n"
