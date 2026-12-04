"""Build the public-source CATL and China power battery research reports."""

import argparse
import csv
import json
import re
import subprocess
from datetime import date
from hashlib import sha256
from html import escape as h
from math import isclose
from pathlib import Path
from tempfile import TemporaryDirectory

from battery_charts import PALETTE, columns, heatmap, mix, ranks, slope, trend, waterfall


ROOT = Path(__file__).resolve().parents[1]
INPUT = ROOT / "examples" / "phase7" / "real_battery"
FACTS = json.loads((INPUT / "facts.json").read_text(encoding="utf-8"))
CSS = (INPUT / "report.css").read_text(encoding="utf-8")
REPORT_AS_OF = FACTS["as_of"]
SOURCES = FACTS["sources"]
TABLES = FACTS["tables"]


def rows(name):
    return TABLES[name]["rows"]


def ref(*source_ids):
    return "".join(f'<a class="ref" href="#source-{code}">[{code}]</a>' for code in source_ids)


def m(value):
    return value / 100_000


def fmt(value, nd=1):
    return f"{value:,.{nd}f}"


def pct(value, nd=1):
    return f"{value:.{nd}f}%"


def change(new, old):
    return (new / old - 1) * 100


def p(text):
    return f"<p>{text}</p>"


def box(title, text, risk=False):
    return f'<div class="finding{" risk" if risk else ""}"><h3>{h(title)}</h3>{p(text)}</div>'


def kpis(*items):
    return '<div class="kpis">' + "".join(
        f'<div class="kpi"><span>{label}</span><strong>{value}</strong><small>{context}</small></div>'
        for label, value, context in items) + "</div>"


def pair(left, right):
    return f'<div class="cols"><div>{left}</div><div>{right}</div></div>'


def fig(title, svg, unit, caption, *sources, legend=()):
    key = ""
    if legend:
        key = '<div class="legend">' + "".join(
            f'<span><i style="background:{color}"></i>{h(name)}</span>'
            for name, color in zip(legend, PALETTE)) + "</div>"
    return (f'<figure><div class="fighead"><h3>{h(title)}</h3><span class="note">{h(unit)}</span></div>'
            f'{key}{svg}<figcaption>{h(caption)}{ref(*sources)}</figcaption></figure>')


def table(headers, data, *, prose=False):
    head = "".join(f"<th>{h(str(item))}</th>" for item in headers)
    body = "".join("<tr>" + "".join(f"<td>{h(str(item))}</td>" for item in row) + "</tr>" for row in data)
    return f'<table{" class=\"text-table\"" if prose else ""}><thead><tr>{head}</tr></thead><tbody>{body}</tbody></table>'


def page(section, headline, body, *, sub="", cover=False):
    return section, headline, sub, body, cover


def render(title, category, pages):
    out = ['<!doctype html><html lang="zh-CN"><head><meta charset="utf-8">',
           '<meta http-equiv="Content-Security-Policy" content="default-src \'none\'; style-src \'unsafe-inline\'">',
           f"<title>{h(title)}</title><style>{CSS}</style></head><body><article>"]
    for index, (section, headline, sub, body, cover) in enumerate(pages, 1):
        tag = "h1" if cover else "h2"
        out += [f'<section class="page{" cover" if cover else ""}">',
                f'<div class="running"><span>FinSight 公开资料研究</span><span>{category}｜{REPORT_AS_OF}</span></div>',
                f'<div class="section-title"><div class="eyebrow">{section}</div><{tag}>{headline}</{tag}>'
                f'<p class="deck">{sub}</p></div>{body}',
                f'<footer class="footer"><span>{title}</span><span>{index:02d} / {len(pages):02d}</span></footer></section>']
    return "\n".join([*out, "</article></body></html>"])


def sources(codes, methodology):
    listing = "".join(
        f'<div class="source" id="source-{code}"><strong>[{code}]</strong> <a href="{h(SOURCES[code][2])}">'
        f'{h(SOURCES[code][0])}</a> · {h(SOURCES[code][1])}<span>{h(SOURCES[code][3])}</span></div>'
        for code in codes)
    return page("来源与口径", "来源与复算口径", listing + box("计算与使用范围", methodology),
                sub="正文与图注可跳转。逐行原表、字段及原始单位同时交付为数据账本。")


def company(market_audit=None):
    annual, seg, q, half, working = map(rows, ("annual", "segments", "quarter", "half", "working"))
    a23, a24, a25 = annual
    q25, q26, q326 = q
    h25, h26 = half
    gm25, gm26 = ((1 - line[2] / line[1]) * 100 for line in (q25, q26))
    q3_gm = [(1 - (y[2]-mid[2])/(y[1]-mid[1]))*100 for y, mid in zip(q[:2], half, strict=True)]
    q3_cfo = [m(y[4]-mid[4]) for y, mid in zip(q[:2], half, strict=True)]
    stocks = rows("working_days")
    days = [[273*(a[i]+b[i])/2/flow[1 if i==1 else 2] for i in (1,2,3)]
            for a,b,flow in ((stocks[0],stocks[1],q25),(stocks[2],stocks[3],q26))]
    unit_proxies = [[r[2]/r[1]/1000, r[3]/r[1]/1000] for r in rows("unit_proxy")]
    cash_after_capex = [m(line[4]-line[5]) for line in q[:2]]
    changes = [m(row[2]-row[1]) for row in seg]
    power_weight = changes[0] / sum(changes) * 100
    gm_y = (gm25, gm26, gm26-gm25)
    shares = [row[1] for row in rows("share")]
    base_q4 = m(rows("q4base")[0][1])
    matrix = [[m(q26[3])+base_q4*(1+g)*margin for margin in (.11,.13,.15)] for g in (.30,.45,.60)]
    cash0, cash1 = rows("cash_components")
    cash_changes = [m(cash1[1]-cash0[1]), -m(cash1[2]-cash0[2]),
                    -m((cash1[3]-cash1[2])-(cash0[3]-cash0[2]))]
    projection = []
    for index, growth in enumerate((.30,.45,.60)):
        rev26 = m(q26[1]) + base_q4*(1+growth)
        rev27 = rev26 * (1 + (.08,.16,.24)[index]) * (1 + (-.08,-.04,-.01)[index])
        rev28 = rev27 * (1 + (.06,.12,.20)[index]) * (1 + (-.05,-.03,0)[index])
        projection.append((rev26, matrix[index][index], rev27, rev27 * (.125,.135,.15)[index],
                           rev28, rev28 * (.12,.135,.155)[index]))
    market_note = ""
    if market_audit:
        market_note = ('<p class="note">本地日线已解码 ' + f'{market_audit["eligible_records"]:,}'
                       f' 条，覆盖 {market_audit["range"][0]} 至 {market_audit["range"][1]}。'
                       '复权状态与同日公共行情尚未独立核对，暂用于数据链路验证。' + ref("U") + "</p>")
    pages = [
        page("公司深度研究 · 300750.SZ", "宁德时代", 
             '<p class="lede"><strong>研究判断</strong>　需求、供货和市场份额支撑收入增长，现金兑现却弱于利润。'
             '2025 年的上行主要由动力电池放量推动，2026 年前三季度储能贡献增加，同时毛利率、现金流和营运资本'
             '发出分化信号。下一次需要验证的是回款和补库能否恢复同步。</p>'
             + kpis(("2026 前三季度营业收入",f"{fmt(m(q26[1]),0)} 亿元",f"同比 +{pct(change(q26[1],q25[1]),2)}{ref('B')}"),
                    ("2026 前三季度归母净利润",f"{fmt(m(q26[3]),0)} 亿元",f"同比 +{pct(change(q26[3],q25[3]),2)}{ref('B')}"),
                    ("2026 前三季度经营现金流",f"{fmt(m(q26[4]),0)} 亿元",f"同比 {pct(change(q26[4],q25[4]),2)}{ref('B')}"))
             + box("动力电池仍决定收入增量", f"2025 年动力电池系统收入增加 {fmt(changes[0])} 亿元，占合并收入净增量约 "
                   f"{pct(power_weight,0)}。占比超过全部净增量，与材料及回收等业务下滑有关。{ref('A')}")
             + box("储能增速较快，毛利率同步回落", f"2026 年上半年储能系统收入同比增长 {pct(rows('half_segments')[1][2],2)}，"
                   "同期该业务毛利率下滑。后续要拆分电芯、系统集成及客户结构，观察收入增量能否带来同等质量的利润。"+ref("J"))
             + box("等待现金兑现", f"前三季度经营现金流减购建长期资产付现为 {fmt(cash_after_capex[1],0)} 亿元，低于上年同期 "
                   f"{fmt(cash_after_capex[0],0)} 亿元。关注存货能否转成可回款交付，及支出增加是否持续。{ref('B')}", True)
             + '<p class="note">范围：2023—2025 年年度披露、2025—2026 年可比期间、公司同业公开装车份额。三季报未经审计，模型假设单独标注。</p>',
             sub="放量延续，利润和现金为何没有同步增长？", cover=True),
        page("财务轨迹", "收入反弹由动力电池主导",
             p(f"2024 年营收下降 {pct(-change(a24[1],a23[1]))}，归母净利润反而增长 {pct(change(a24[2],a23[2]))}；"
               f"2025 年营收、归母净利润和扣非后利润同时增长。两年呈现不同的量价及利润结构，单看营收增速会漏掉盈利变化。{ref('A')}")
             + fig("三年财务体量与现金生成", columns([i[0] for i in annual], [[m(i[j]) for i in annual] for j in (1,2,4)]),
                   "亿元", "合并营收、归母净利润及经营活动现金流。2025 年扣非归母净利润 645.1 亿元。", "A",
                   legend=("营收","归母净利润","经营现金流"))
             + fig("2024→2025 营收变化桥", waterfall(m(a24[1]), changes, m(a25[1]),
                   ("2024","动力","储能","材料回收","矿产","其他","2025")), "亿元",
                   "按分产品收入变化计算。动力项目占净增量超 100%，因部分业务贡献为负。", "A")
             + box("归因边界", "瀑布图拆的是收入构成，并未识别价格、销量、汇率和产品结构各自的因果贡献。同业判断还要同时看单位收入和毛利率。"),
             sub="年度披露支持结构归因，季度变化需要单独核对。"),
        page("商业模式与产品", "动力看供货，储能看量价与集成",
             p("动力电池系统收入随车型定点、量产、交付及车型销量变化。储能同时涉及电芯、整套电池系统与集成交付。两者都按客户控制权及履约政策确认收入，发货量、客户装车和财务收入之间存在口径及时差。"+ref("A","J"))
             + fig("分业务营收结构", mix(["2024","2025"],[[row[col]/total*100 for row in seg]
                   for col,total in ((1,a24[1]),(2,a25[1]))]), "%", "收入占合并营收比例，尾部小分项用下表阅读。","A",
                   legend=("动力电池","储能电池","材料及回收","矿产资源","其他"))
             + table(("分业务","2024 亿元","2025 亿元","2025 增速","2025 毛利率"),
                     [(r[0],fmt(m(r[1])),fmt(m(r[2])),pct(change(r[2],r[1])),pct(r[4],2) if r[4] is not None else "—") for r in seg])
             + pair(box("动力系统放量，单位收入承压",
                        f"2025 年动力销量 541 GWh，同比增长 41.85%，快于收入增长 {pct(change(seg[0][2],seg[0][1]),2)}。按两者增速折算，收入/销量代理同比约 {pct((1+change(seg[0][2],seg[0][1])/100)/1.4185*100-100)}。代理值含车型、海外及合同组合变化。{ref('A')}"),
                    box("储能开始贡献更高增量",
                        f"2026 H1 储能收入 {fmt(m(rows('half_segments')[1][1]),0)} 亿元、毛利率 {pct(rows('half_segments')[1][3],2)}，毛利率同比下降 1.56 个百分点。观察集成和服务能否缓和电芯降价。{ref('J')}"))
             + p("公司将快充产品、增混产品和储能系统作为差异化方向。要把技术发布转成经营判断，至少还要看到具体 OEM 定点、可交付产量、单客户扩单及返修/质保数据，公开资料尚无法完整量化。"+ref("A","I")),
             sub="分部收入、毛利率和 GWh 销量分别看，才能区分销量扩张与定价。"),
        page("竞争壁垒与兑现", "高利用率与全球化，也带来扩产约束",
             p(f"2025 年国内动力装车份额 {pct(shares[0],2)}，公司援引 SNE 的全球动力电池使用量份额为 39.2%、海外动力使用量份额为 30.0%。国内装车、全球使用量和海外使用量是不同分母，只能用来描述布局。{ref('A','D','I')}")
             + fig("国内动力装车份额 · 主要对手", ranks([r[0] for r in rows("share")],shares), "%", 
                   "2025 年同一市场口径，按份额降序。比亚迪份额含其体系，不能直接对应对外销售规模。","D")
             + table(("经营观察","2024A","2025A","判断要点"),
                     [("电池系统销量 / GWh","475","661","实际销售量扩张"),
                      ("电池系统产量 / GWh","516","748","产量增速快于销量"),
                      ("电池系统库存量 / GWh","106","186","年末实物库存待验"),
                      ("境外收入 / 亿元","1,103.4","1,296.4","2025 年约占合并 30.6%"),
                      ("境外业务毛利率","29.45%","31.44%","不同地区合同与产品组合不可简单横比")])
             + p("公司 2025 年电池系统产能 772 GWh、利用率 96.9%，在建产能 321 GWh。2026 年上半年披露利用率 94.86%、在建产能 764 GWh。半年产能口径与全年不同，在建项目也有建设及认证周期；考核指标应落到投产进度、良率、客户交付和产能消化。"+ref("A","J"))
             + box("竞争壁垒如何证伪", "国内份额持续下滑且新增客户未补位，或海外产能爬坡后毛利溢价消失，都会削弱规模与本地化的解释。储能单列系统交付与回款，避免被国内装车排名替代。",True),
             sub="同业先比同口径份额，扩产单看实际爬坡、销量与回款。"),
        page("经营驱动与同业", "量快于价，扩产质量取决于交付和库存",
             p("2025 年动力电池的销量同比增速比该分部收入快 16.77 个百分点，但分部毛利率只下降 0.10 个百分点。"
               "这组证据支持继续核查成本控制与收入结构。可能是材料降价、价格让利、产品或地区组合共同变化。分部缺同规格售价和单位成本序列，这几种解释仍并存。"+ref("A"))
             + fig("电池系统生产、销售与期末实物库存",
                   columns(("产量","销量","实物库存"),[[r[i] for i in (2,1,3)] for r in rows("production")],limit=850),
                   "GWh", "产量和销量是期间流量，实物库存是期末时点。产量减销量与库存变化之间仍可能有调整项。","A",
                   legend=("2024","2025"))
             + table(("2025经营对标","营收／亿元","归母利润／亿元","经营现金流／亿元","现金流／营收"),
                     [(r[0],fmt(r[1]/(100000 if r[4]=="千元" else 10000)),
                       fmt(r[2]/(100000 if r[4]=="千元" else 10000)),
                       fmt(r[3]/(100000 if r[4]=="千元" else 10000)),pct(r[3]/r[1]*100))
                      for r in rows("peers")])
             + table(("单位代理值：元/kWh","收入 2024→2025","成本 2024→2025","2025分部毛利率"),[
                    ("动力",f"{fmt(unit_proxies[0][0])} → {fmt(unit_proxies[1][0])}",
                     f"{fmt(unit_proxies[0][1])} → {fmt(unit_proxies[1][1])}","23.84%"),
                    ("储能",f"{fmt(unit_proxies[2][0])} → {fmt(unit_proxies[3][0])}",
                     f"{fmt(unit_proxies[2][1])} → {fmt(unit_proxies[3][1])}","26.71%")])
             + p("两业务的单位收入和成本代理同步下降。这只说明年度成本与单位收入同向变化，不能识别同规格合约降价、成本效率或组合；2026 H1 分部毛利见业务页，Q3 只有合并口径。国轩对标采用集团财务，不与分部毛利横比。"+ref("A","J","P","T")),
             sub="把价格代理、库存信号和竞争对比放在同一章，明确各自的证据限度。"),
        page("财务质量与营运资本", "利润继续增加，现金流明显掉队",
             p(f"2026 年前三季度营收增速 {pct(change(q26[1],q25[1]),2)}，营业成本增速 {pct(change(q26[2],q25[2]),2)}，"
               f"合并毛利率由 {pct(gm25,2)} 降至 {pct(gm26,2)}。累计减半年后，第三季度单季毛利率约由 {pct(q3_gm[0],2)} 降至 "
               f"{pct(q3_gm[1],2)}；经营现金流由 {fmt(q3_cfo[0])} 亿元降至 {fmt(q3_cfo[1])} 亿元。两项单季数均为同口径差分。{ref('B','J')}")
             + table(("可比指标","2025 1–9月","2026 1–9月","同比变化"),[
                  ("归母净利润 / 亿元",fmt(m(q25[3])),fmt(m(q26[3])),pct(change(q26[3],q25[3]),2)),
                  ("经营现金流 / 亿元",fmt(m(q25[4])),fmt(m(q26[4])),pct(change(q26[4],q25[4]),2)),
                  ("购建长期资产付现 / 亿元",fmt(m(q25[5])),fmt(m(q26[5])),pct(change(q26[5],q25[5]),2)),
                  ("经营现金流减购建付现 / 亿元",fmt(cash_after_capex[0]),fmt(cash_after_capex[1]),pct(change(cash_after_capex[1],cash_after_capex[0]),2)),
                  ("经营现金流 / 归母净利润",f"{q25[4]/q25[3]:.2f}×",f"{q26[4]/q26[3]:.2f}×","观察指标，口径分子含合并整体")])
             + fig("营运资本项目期末余额", slope([row[0] for row in working],[m(row[1]) for row in working],
                   [m(row[2]) for row in working]), "亿元", "年末与季末比较含季节性；资产、负债余额变化不能直接等同于现金流贡献。","B")
             + box("优先核查：增长备货，还是现金周转变差？",
                   "公司解释部分应收增加与业务扩张有关，存货和预付款也上升。订单备货和回款变慢是不同解释。若随后交付增加、应收账龄稳定且经营现金回升，前者更可信；若连续积压并计提跌价，后者权重上调。"+ref("B"),True),
             sub="三季报差分让问题更清楚。现金转化须与库存周期、账龄和供应商账期对账。"),
        page("现金流拆解", "流入增加，采购和其他经营付现增量更大",
             p(f"2026 年前三季度经营流入增加 {fmt(cash_changes[0])} 亿元，采购商品和接受劳务付现增加 "
               f"{fmt(-cash_changes[1])} 亿元，其余经营付现合计增加 {fmt(-cash_changes[2])} 亿元。"
               "这项拆解把经营现金下降落在报表项目上，但采购付款时间、业务规模和备货均可形成类似信号。"+ref("B"))
             + fig("经营现金流同比变化桥",waterfall(m(q25[4]),cash_changes,m(q26[4]),
                   ("2025前3季","经营流入","采购付现","其余付现","2026前3季")),"亿元",
                   "以合并现金流量表直接法对账。其余付现是经营流出扣除采购付现的合计，并非单独项目。","B")
             + table(("同口径周转估计","2025 1—9月","2026 1—9月","变化"),[
                   (key,fmt(days[0][i]),fmt(days[1][i]),f"{days[1][i]-days[0][i]:+.1f} 天")
                   for i,key in enumerate(("应收账款天数","存货天数","应付账款天数"))])
             + p("用期初与期末均值估计，以 273 日长度和同期营收或营业成本为分母。应付账款天数不含票据，不能单独解释完整供应商付款周期。应收天数稳定或下降也需要账龄结构验证。"+ref("B","S"))
             + box("区分阶段性占款与持续恶化", "若存货天数回落、期后回款改善且分部毛利稳定，可偏向交付与付款时点解释。若高龄库存和应收同时上升、毛利继续下行，应提高对真实经营压力的判断。新增配售和发债支持融资现金，并未改变上述验证条件。"+ref("B","S"),True),
             sub="现金流瀑布图直接来自公开合并现金流量表，区别于余额变化推断。"),
        page("情景与验证", "全年利润取决于第四季度收入和净利率",
             p("将已披露的 2026 年前三季度锁定，以 2025 Q4 营收为基期。假设不同的第四季度同比增速与归母净利率，考察全年盈利对两个参数的敏感性。参数为研究情景，由模型计算；未经机构共识或公司指引确认。"+ref("A","B"))
             + fig("2026 全年归母净利润敏感性",heatmap(("营收同比 +30%","+45%","+60%"),("Q4 净利率 11%","13%","15%"),matrix),
                   "亿元", "横向为第四季度归母净利率，纵向为第四季度营收同比。全年值 = 前三季度实际 + Q4 模型净利润。","A","B")
             + table(("跟踪变量","当前证据","反证或更新条件"),[
                    ("毛利率与费用弹性","上半年分产品和三季报合并成本分化","核对动力和储能毛利贡献，检查价格让利和产品组合"),
                    ("营运资金与回款","应收、存货及预付款上升","跟踪应收账龄、存货跌价、票据融资与期后收款"),
                    ("客户与海外产能","公司披露境外收入及在建产能","用投产、良率和当地客户交付核对产能消化")],prose=True)
             + box("对全年外推的约束", f"2025 Q4 归母净利率约 {pct(rows('q4base')[0][2]/rows('q4base')[0][1]*100)}，"
                   f"2026 Q3 约 {pct(q326[3]/q326[1]*100)}，季节和结构不同。假设区间围绕近期盈利水平而非无条件延续峰值。"
                   "市场估值留待交易所行情与复权口径完成独立验证后计算。"+ref("A","B")),
             sub="先列条件与反证，再给情景；报表实际值和模型输出分开。"),
        page("中期情景", "销量增长能否抵消单位收入下行与费用压力",
             p("以下情景以各自的 2026 年收入和利润估算为锚，对 2027—2028 年采用可替换的销量增长、单位收入/组合和归母净利率假设。"
               "模型将两个经营因子乘入合并收入，因此属于简化敞口测算。它没有把逐业务销量和单位收入假设当作已披露经营事实。"+ref("A","B","J"))
             + table(("情景","2026E 营收 / 利润","2027E 营收 / 利润","2028E 营收 / 利润"),
                     [(name,*[f"{fmt(r[i],0)} / {fmt(r[i+1],0)}" for i in (0,2,4)])
                      for name,r in zip(("谨慎","基准","乐观"),projection,strict=True)])
             + table(("情景","2027 量 / 单位收入 / 净利率","2028 量 / 单位收入 / 净利率"),[
                  ("谨慎","+8% / −8% / 12.5%","+6% / −5% / 12%"),
                  ("基准","+16% / −4% / 13.5%","+12% / −3% / 13.5%"),
                  ("乐观","+24% / −1% / 15%","+20% / 0% / 15.5%")])
             + box("谨慎情景", "需求增速下降且现有厂商加剧竞争。把单位收入代理承压和净利率较低同时纳入，防止只对收入做上下浮动。")
             + box("基准情景", "增长来自多客户交付和储能扩张，单位收入温和下降。若下一期独立核验显示存货和应收增速继续显著高于销售，需要下调净利率的信心。")
             + box("乐观情景", "假设量释放更快且高端产品、地区组合对单位收入有支撑。没有合格同规格报价和在手订单前，保留为上界情景。",True)
             + '<p class="note">收入、利润单位为人民币亿元。估值与交易评级需另行使用可对账的市场价格和股本口径。</p>'
             + market_note,
             sub="三档同时给出可替换参数和适用边界，便于下一期用同一公式滚动更新。"),
        sources("ABDIJPST" + ("U" if market_audit else ""),
                "金额由原表千元、万元统一转换为亿元，分部收入加总因披露舍入与合并值相差 1 千元。经营现金流减购建长期资产付现为观察指标。季度差分采用累计同期报告。")
    ]
    derived = {"revenue_bridge_100m": changes, "gross_margin_ytd_pct": list(gm_y), "gross_margin_q3_pct": q3_gm,
               "cash_after_capex_ytd_100m": cash_after_capex, "q3_cfo_100m": q3_cfo,
               "operating_cash_bridge_100m": cash_changes,"scenario_profit_100m": matrix,
               "company_three_year_scenarios_100m": projection,"turnover_days":days,"unit_proxy_cny_per_kwh":unit_proxies}
    return render("宁德时代 300750.SZ", "公司深度研究", pages), len(pages), derived


def industry():
    annual, chem, suppliers, upstream = map(rows, ("install","chemistry","share","materials"))
    full23, full24, full25 = (row[1] for row in annual)
    ytd = chem[2][1]
    nmc, lfp = chem[2][3], chem[2][2]
    market_shares = [row[1] for row in suppliers]
    cr2, cr5 = sum(market_shares[:2]), sum(market_shares)
    hhi_floor = sum(share**2 for share in market_shares)
    hhi_ceiling = hhi_floor+(100-cr5)**2
    prior_ytd = chem[1][1]
    previous_2m = full25 - prior_ytd
    yearly = [ytd + previous_2m * x for x in (.95, 1.10, 1.25)]
    futures = [value * (1 + ev) * (1 + battery)
               for value, ev, battery in zip(yearly, (.04, .08, .13), (.01, .035, .065), strict=True)]
    futures28 = [value * (1 + ev) * (1 + battery)
                 for value, ev, battery in zip(futures, (.04, .07, .11), (.01, .03, .055), strict=True)]
    chemistry_mix = [[row[1],row[2],round(100 - row[1] - row[2],2)] for row in rows("chemistry_shares")]
    base_delta = ytd-prior_ytd
    lfp_delta = lfp - chem[1][2]
    nmc_delta = nmc - chem[1][3]
    base_volume = yearly[1] * .08
    base_intensity = (yearly[1] + base_volume) * .035
    pages = [
        page("行业深度研究 · 中国", "中国动力电池",
             '<p class="lede"><strong>研究判断</strong>　国内装车维持增长，但增速已低于过去两年。磷酸铁锂贡献了大部分近期增量，'
             '行业竞争正从抢产能转向比成本、认证和客户交付。观察景气要拆开国内装车、储能和出口三条路径。</p>'
             + kpis(("2025 全年国内动力装车",f"{fmt(full25)} GWh",f"同比 +{pct(change(full25,full24))}{ref('C')}"),
                    ("2026 1–10 月国内装车",f"{fmt(ytd)} GWh",f"累计同比 +16.9%{ref('E')}"),
                    ("2026 10 月磷酸铁锂份额",pct(chemistry_mix[-1][0]),f"单月，国内装车口径{ref('E')}"))
             + box("需求仍增长，排产应不同步外推", "装车反映国内终端配套，产量与出货还覆盖后续交付、出口及储能。工信部显示动力和储能两支都有较大产量，用装车增速推演整个锂电产业会遗漏这些流向。"+ref("E","F"))
             + box("化学体系结构已经成为总量解释", f"按同月累计装车，铁锂约贡献本期新增装车的 {pct(lfp_delta/base_delta*100,0)}；三元仍有高能量密度应用，但同期增量更小。"+ref("N","E"))
             + box("反证看份额、库存与客户三项", "若连续数月见到终端装车走弱、交付周期拉长且供应商回款恶化，数量增长不能继续解释盈利韧性。若新一代高端产品实现装车并得到溢价，则常规材料竞争加剧与高端产品改善可同时成立。",True)
             + '<p class="note">基线为中国国内动力电池装车，不与全球部署或全国锂电产量拼成同一序列。2026 年下半年跟踪至可核验的 10 月公开数据。</p>',
             sub="需求仍增，磷酸铁锂贡献了多少，新增产量又流向哪里？",cover=True),
        page("需求与统计边界", "装车斜率放缓，需要识别单车带电量",
             p(f"国内动力电池装车从 2023 年 {fmt(full23)} GWh 增至 2025 年 {fmt(full25)} GWh。"
               f"2024、2025 年增量分别为 {fmt(full24-full23)}、{fmt(full25-full24)} GWh。相比之下，2026 年前十个月累计增长 16.9%，"
               "2025 年同为前十月时，同比增长 42.4%，两期同窗显示斜率切换。"+ref("H","C","E","N"))
             + fig("中国国内动力电池年度装车",trend([row[0] for row in annual],[[row[1] for row in annual]],limit=900),
                   "GWh，完整年度", "统计为国内动力电池装车。2024 年同比因原表及计算精度可能有一位小数差异。","H","C")
             + table(("需求拆解","怎样取数","这次采用的证据与限制"),[
                 ("车型销量","乘用/商用与纯电、插混分开，按国内登记或同口径装车分组","本报告没有合格的车型配对数据，采用联盟装车总量作需求锚"),
                 ("单车带电量","逐车型装车电量÷对应车辆数，固定统计口径拆混动车变化","不得用含出口车企批发量作分母。商用车型占比和纯电/插混切换可能拉动或压低均值"),
                 ("季节性及交付","固定月份同比、滚动季度、看年底集中交付","本期公开累计增速可用，但不从一个月的环比推出新趋势")],prose=True)
             + box("验证关键", "累计装车电量 = 国内配套车辆数 × 按各车型车辆数加权的单车带电量。若配套车辆增长放缓而装车电量仍扩张，先查商用车占比和同车型单车带电量。"),
             sub="完整年度作为底座，半年/十个月信息只用同期比较。"),
        page("技术路线与需求贡献", "铁锂贡献大部分增量，三元价值仍看场景",
             p(f"2026 年 1–10 月，中国铁锂装车 {fmt(lfp)} GWh、三元 {fmt(nmc)} GWh。"
               f"按两期直接相减，铁锂新增 {fmt(lfp_delta)} GWh，三元新增 {fmt(nmc_delta)} GWh；"
               f"合计行业净增量 {fmt(base_delta)} GWh。剩余差额由其他类型及公布数字舍入形成。{ref('E','N')}")
             + fig("国内装车的化学路线结构",mix([row[0] for row in chem], chemistry_mix), "%",
                   "使用公开披露占比，避免由已舍入 GWh 二次计算。主要比较两个前十月。","M","E","N",
                   legend=("磷酸铁锂","三元","其他与舍入差"))
             + table(("维度","磷酸铁锂","三元路线"),[
                 ("常见权衡","材料成本、热稳定与循环性能优势，长期依赖产线、工艺及客户认证","能量密度对部分长续航、高性能和低温场景仍重要；镍钴等材料暴露不同"),
                 ("增量来自哪里","中低价带快充、部分插混/商用与乘用车型；具体增量需车型验证","高能量密度和差异化车型仍有需求，可用车型装车和价格验证"),
                 ("产业壁垒","低成本规模供货与高压实、倍率性能可能形成分层","性能、可靠性、本地供应与长周期客户项目匹配")], prose=True)
             + box("什么会改写结论", "低成本材料并不保证高盈利。磷酸铁锂渗透率上升、但高端规格溢价收窄或质量成本增加时，中游利润可能受压。三元的高端车型若出现集中放量，应修订混合份额。"+ref("G")),
             sub="按化学类型贡献拆解增长，再把技术优劣与商业盈利分开。"),
        page("终端需求与国际对照", "车市与装车增速背离，需用车型数据解释",
             p("工信部统计 2025 年新能源汽车销量 1,649 万辆、同比增长 28.2%，占全部汽车新车销量 47.9%。"
               "同年联盟国内动力装车增长约 40.4%。两个指标都说明电动化需求扩张，但全国汽车销量和国内装车覆盖范围不同，增速差只能形成待验证的研究问题。"+ref("C","O"))
             + fig("装车增量的两条来源：数量与加权带电量",waterfall(yearly[1],(base_volume,base_intensity),futures[1],
                   ("2026E基准","配套车辆数","结构与带电量","2027E基准")),"GWh",
                   "基准情景示例，先按配套车辆数 +8% 计量，再按加权单车带电量 +3.5% 计量。后一项同时含车型组合及组内电量变化。","C","E","N")
             + table(("检验假设","支持或反证所需数据","可以排除的误读"),[
                    ("车市电动化","分车型、分动力类型的国内销量及渗透率，同一渠道统计","把全部汽车销量变化当成动力需求变化"),
                    ("单车电量","同车型国内配套数、分纯电与插混和商用车型的 kWh/辆","大型商用与乘用车直接取平均"),
                    ("出口与时点","整车出口、已装车未终端交付、生产与终端时差","使用含出口的车辆数直接反推平均带电量")],prose=True)
             + p("联盟 2025 年 9 月样本中，纯电动乘用车平均 56.2 kWh、插混乘用车平均 29.4 kWh，显示车型组合有实质影响。IEA 全球研究也提示卡车可能带来更高带电量，但分母不同。"+ref("H","G"))
             + box("历史归因与预测分开", "现有样本缺同窗、同范围的分车型配套量和平均电量，历史版本保留缺口。先以增量桥规定数量和加权电量各自的可更换参数；得到匹配数据后，再把加权电量变化拆为车型结构和组内 kWh。"),
             sub="装车电量是数量与结构的乘积，车辆销售和装机不共用分母。"),
        page("供给、材料与政策", "产量高于装车的部分，先做流向对账",
             p("工信部统计的是全国锂离子电池产量，联盟国内动力装车统计的是用途和阶段都更窄的终端配套。"
               "两者差额还可能包含出口、在途、产销时差、储能用途及样本范围差异。只要无法按同一类型和时期对账，差额就不能直接算成库存。"+ref("F","E"))
             + fig("2026 上半年锂电产量分用途",columns([row[0].replace("型锂电池","") for row in upstream[:3]],
                   [[row[1] for row in upstream[:3]]],limit=900),"GWh","按工信部公告企业和行业协会测算，分项均为发布值。","F")
             + table(("产业环节","公开证据","应盯的边际变量"),[
                 ("锂盐","电池级碳酸锂 62 万吨，半年均价 16.3 万元/吨","矿端新增、加工利润、原料和电芯成本传导滞后"),
                 ("一阶材料","正极约 475 万吨，负极约 300 万吨；隔膜约 330 亿平方米","同口径型号报价、开工率与订单，不把不同材料的物量相加"),
                 ("制造与应用","动力 785、储能 420 GWh，覆盖不同应用","按用途拆分电芯销售，结合出货、出口和项目交付回款")],prose=True)
             + p("政策侧，GB 38031—2025 对新申请型式批准车型自 2026 年 7 月起执行，可能提高验证投入并影响切换周期；"
                 "购置税减免目录的车型技术要求自 2026 年起调整。政策影响应以车型准入和新增装车验证，不能直接换算为行业利润。"+ref("K","L"))
             + box("观察方向", "上游看成本降幅是否大于电芯降价，中游看回款与开工，下游看客户定点转量产。若新增产量对应可核验出口或储能交付，库存压力解释应调低。"),
             sub="产量、销量、终端装车是三个统计点，首要工作是建立统一流向表。"),
        page("产销与价值分配", "储能与出口是独立流向，库存需要另证",
             p("联盟的产销统计显示，2025 年动力与储能电池总产量为 1,755.6 GWh，合计销量约 1,700.5 GWh。"
               "动力销量和国内动力装车是销售端与终端配套两个阶段；出口为销售中单列流向，同一批量不能再加一次。"+ref("R"))
             + table(("统计节点","2025 全年 GWh","2026 10月 GWh","口径"),[
                   (row[0],fmt(row[1]),fmt(row[2]) if row[2] is not None else "本节未列",
                    hint) for row,hint in zip(rows("battery_flows"),(
                        "生产端，两用途","销售端，动力","销售端，储能","电池出口，动储合计","终端，国内动力"),strict=True)],prose=True)
             + p("2026 年 10 月储能电池销量同比增长 70.5%，动力电池销量同比增长 28.1%，同期国内动力装车同比增长 18.2%。储能比动力出货更快是样本事实，但一次月度发布不足以判断全年利润或全行业利用率。"+ref("E"))
             + box("成本怎样穿过产业链", "锂盐或正极价格变化先影响电芯材料采购。产品规格、锂价联动条款、库存计价及交付滞后决定两端能否同步传导。电芯企业即使规模扩张，若客户降价快于单位材料成本下降，毛利仍可能承压。")
             + box("可量化的公司对照", f"以宁德时代年报的电池行业主营成本表为例，直接材料占比由 {pct(rows('direct_materials')[0][2],2)} 降至 "
                   f"{pct(rows('direct_materials')[1][2],2)}，但材料金额上升。它提示结构或效率变化，不能代表同行成本，也不能把占比下降解释为绝对采购支出下降。{ref('A')}",True),
             sub="动储分开、生产和交付分开，量价和盈利才能准确地穿透到环节。"),
        page("格局与机制", "前两家拿下约三分之二，竞争发生在细分市场",
             p(f"2025 年宁德时代与比亚迪合计装车份额 {pct(cr2,2)}，前五合计 {pct(cr5,2)}。"
               "比亚迪的装车包含自身整车体系，份额具有商业模式差异。宁德时代的开放配套、新车型认证和海外项目可选性，与自供带来的订单可见性是两种竞争路径。"+ref("D","I"))
             + fig("2025 年中国动力电池装车份额", ranks([row[0] for row in suppliers],market_shares), "%",
                   "数据为深交所披露文件转列联盟同口径排名，仅展示前五。","D")
             + table(("竞争机制","为什么重要","可观察的反证"),[
                 ("整车自供与第三方","自供锁定车型内部需求，第三方需跨车型/客户复用产线","新平台采购份额改变、外部客户导入迟缓"),
                 ("认证与安全","验证周期、良率和质量成本能影响可交付产能","替代供应商获得量产定点，召回或质保侵蚀利润"),
                 ("本地化生产","海外本地项目可能提高客户可获得性，也增加前置资本开支","爬坡慢、客户出货低于计划、贸易与合规成本超预算")],prose=True)
             + box("集中度的可核边界", f"仅按已知前五份额计算，HHI 下界约 {fmt(hhi_floor,0)}，"
                   f"把其余份额全部视为单家时保守上界约 {fmt(hhi_ceiling,0)}。缺完整尾部排名，保留区间。{ref('D')}"),
             sub="同业对比以同一统计口径为先，实际竞争还需按车型和地区分拆。"),
        page("情景与监测", "2026 年末看交付，2027 年看车型和带电量",
             p(f"2025 年同期公开累计装车 {fmt(prior_ytd)} GWh，以 2025 全年减去同期累计得到 11–12 月约 {fmt(previous_2m)} GWh。"
               "乘以不同交付系数后加回今年已披露累计，形成 2026 年全年情景。系数描述相对上年末的变化，属于本报告研究假设。"+ref("C","E","N"))
             + fig("国内动力装车量 · 以已披露累计为锚",trend(("2024A","2025A","2026E","2027E","2028E"),
                   ([full24, full25, yearly[1], futures[1],futures28[1]], [full24,full25,yearly[0],futures[0],futures28[0]],
                    [full24,full25,yearly[2],futures[2],futures28[2]]),forecasts=True,limit=1450), "GWh",
                   "虚线和底色为条件情景。三条线共用历史数据，预测不含独立储能需求。","C","E",
                   legend=("基准","谨慎","乐观"))
             + table(("情景","2026余两月／上年","2026E GWh","2027车辆数／带电量","2027E GWh","2028E GWh"),[
                 (name, multiple, fmt(a,0), setup, fmt(b,0),fmt(c,0)) for name,multiple,a,setup,b,c in zip(
                     ("谨慎","基准","乐观"),("0.95×","1.10×","1.25×"),yearly,
                     ("+4% / +1%","+8% / +3.5%","+13% / +6.5%"),futures,futures28,strict=True)])
             + '<p class="note">2028 年谨慎、基准、乐观的「配套车辆数／单车带电量」增速分别为 +4%/+1%、+7%/+3%、+11%/+5.5%。2028 年表值依相同关系复算。</p>'
             + box("触发重算", "拿到下一期装车后替换未披露月份，按同一群组更新车型增速和单车带电量。若锂盐涨价但电芯价格不能传导，下调盈利判断；若行业收款改善且新车型快充装车高于预期，上调高规格需求权重。",True),
             sub="把年底季节性和下一年结构假设写清楚，重新输入即可复算。"),
        sources("ACDEFGHIKLMNOR","2025、2026 年 10 月数据使用公开报道转引，并给出同期原值和日期。估计涵盖中国国内动力装车，储能和出口只作结构解释。逐行数据、假设及复算公式随包提供。")
    ]
    derived = {"chemistry_shares_pct": chemistry_mix, "lfp_nmc_increment_gwh": [lfp_delta,nmc_delta],
               "cr2_cr5_pct":[cr2,cr5], "hhi_bounds":[hhi_floor,hhi_ceiling], "2025_ytd_reported_gwh":prior_ytd,
               "2026_scenarios_gwh":yearly, "2027_scenarios_gwh":futures, "2028_scenarios_gwh":futures28,
               "2027_base_demand_bridge_gwh":[base_volume,base_intensity]}
    return render("中国动力电池行业", "行业深度研究", pages), len(pages), derived


FORMULAS = {
    "revenue_bridge_100m": "各分部2025营收减2024营收，千元除以100000；分部差额和等于合并变化",
    "gross_margin_ytd_pct": "(营业收入−营业成本)/营业收入，末项为同比百分点",
    "gross_margin_q3_pct": "各年前三季度累计减对应半年报告，以差分收入和成本计算毛利率",
    "cash_after_capex_ytd_100m": "经营现金流减购建长期资产付现，千元除以100000",
    "q3_cfo_100m": "前三季累计经营现金流减同年半年经营现金流，千元除以100000",
    "operating_cash_bridge_100m": "经营现金流入变动减采购付现变动，再减其余经营付现变动",
    "scenario_profit_100m": "2026年1—9月归母净利润 + 2025年Q4收入 ×（1 + 行情景中的Q4增速）× 列归母净利率",
    "company_three_year_scenarios_100m": "2026采用Q4收入/利润情景；后续收入=上年收入×(1+销量)×(1+单位收入/组合)，利润=收入×假设净利率",
    "chemistry_shares_pct": "沿用原始披露占比；余项为100%减铁锂和三元披露占比",
    "lfp_nmc_increment_gwh": "2026年前10月铁锂及三元分别减2025年同口径公开累计量",
    "cr2_cr5_pct": "对应国内动力装车口径的前两家、前五家份额相加",
    "hhi_bounds": "下界为前五家百分数平方和，上界为该和加其余合计份额平方",
    "2025_ytd_reported_gwh": "2025年10月联盟月报公开转引，前十月累计578.0",
    "2026_scenarios_gwh": "675.6+(2025全年量−2025前十月公布量)×系数[0.95,1.10,1.25]",
    "2027_scenarios_gwh": "2026对应情景×(1+配套车辆数变化)×(1+加权单车带电量变化)",
    "2028_scenarios_gwh": "2027对应情景×(1+配套车辆数变化)×(1+加权单车带电量变化)",
    "2027_base_demand_bridge_gwh": "先以2026E×8%计算数量效应，再以数量更新后的基数×3.5%计算结构与单车带电量的合并效应",
    "turnover_days": "期初与期末余额均值×273/同期流量；应收分母为营业收入，其他分母为营业成本",
    "unit_proxy_cny_per_kwh": "分部披露的千元收入或成本÷销量GWh÷1000，得到元/kWh",
}


def write_pdf(browser, html, output):
    with TemporaryDirectory(prefix="finsight-battery-") as temporary:
        result = subprocess.run([str(browser), "--headless", "--disable-gpu", "--no-first-run",
                                 "--disable-background-networking", "--no-pdf-header-footer",
                                 f"--user-data-dir={Path(temporary) / 'profile'}", f"--print-to-pdf={output}",
                                 html.as_uri()], capture_output=True, timeout=40,
                                creationflags=getattr(subprocess,"CREATE_NO_WINDOW",0))
        if result.returncode or not output.is_file() or not output.read_bytes().startswith(b"%PDF-"):
            raise RuntimeError(f"PDF export failed: {output.name}")


def build(output, browser=None, audit_path=None):
    cutoff = date.fromisoformat(REPORT_AS_OF)
    for source in SOURCES.values():
        if date.fromisoformat(source[1]) > cutoff:
            raise ValueError("source dated after research cutoff")
    for key, source in TABLES.items():
        if source["source"] not in SOURCES or len(source["columns"]) != len(source["units"]):
            raise ValueError(f"Invalid dataset definition: {key}")
        if any(len(row) != len(source["columns"])+1 for row in source["rows"]):
            raise ValueError(f"Invalid columns: {key}")
    annual = rows("annual")
    for col, total in ((1,annual[1][1]),(2,annual[2][1])):
        if abs(sum(row[col] for row in rows("segments")) - total) > 1:
            raise ValueError("product revenue differs by more than one thousand yuan")
        if sum(row[col] for row in rows("regions")) != total:
            raise ValueError("geographic revenue does not reconcile")
    market = None
    if audit_path:
        audit = json.loads(audit_path.read_text(encoding="utf-8"))
        if audit["entity"] != "300750.SZ" or audit["as_of"] != REPORT_AS_OF:
            raise ValueError("Local market audit must share the case entity and research cutoff")
        market = audit["local_bars"]
        SOURCES["U"] = ["iTendx 本机日线核验", REPORT_AS_OF, "itendx-source-summary.json",
                        "本地行情文件结构与覆盖实测；复权状态及终端权限仍待核验"]
    company_text, company_pages, company_details = company(market)
    industry_text, industry_pages, industry_details = industry()
    q25, q26, _ = rows("quarter")
    if not isclose(sum(company_details["operating_cash_bridge_100m"]), m(q26[4] - q25[4]), abs_tol=1e-9):
        raise ValueError("operating cash flow bridge does not reconcile")
    if (not isclose(industry_details["cr2_cr5_pct"][1], 81.56)
            or not isclose(industry_details["lfp_nmc_increment_gwh"][0], 93.3)):
        raise ValueError("competition or chemistry figures differ from the transcribed tables")
    output.mkdir(exist_ok=False,parents=True)
    summary = {}
    for name, html, pages, details in (("CATL",company_text,company_pages,company_details),
                                       ("China-Power-Battery",industry_text,industry_pages,industry_details)):
        used = set(re.findall(r'href="#source-([A-Z]+)"', html))
        contained = set(re.findall(r'id="source-([A-Z]+)"', html))
        if used - contained:
            raise ValueError(f"Unresolved source links for {name}: {used - contained}")
        filename = output / f"{name}.html"
        filename.write_text(html,encoding="utf-8")
        if browser:
            write_pdf(browser,filename,output / f"{name}.pdf")
        summary[name]={"pages":pages,"charts":html.count("<svg "), "source_ids":sorted(used),"derived":details}
    (output/"source-ledger.json").write_text(json.dumps(FACTS, ensure_ascii=False, indent=2),encoding="utf-8")
    if market:
        summary_only = {key: market[key] for key in ("source","source_sha256","eligible_records","range","price_basis")}
        (output/"itendx-source-summary.json").write_text(
            json.dumps(summary_only,ensure_ascii=False,indent=2),encoding="utf-8")
    with (output/"source-ledger.csv").open("w",encoding="utf-8-sig",newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(("dataset","period_or_category","metric","reported_value","unit","source_id","locator","url"))
        for dataset, t in TABLES.items():
            for index,row in enumerate(t["rows"]):
                for col_index,(column,value,unit) in enumerate(zip(t["columns"],row[1:],t["units"],strict=True)):
                    source_id=t.get("column_sources",{}).get(str(col_index),t.get("row_sources",{}).get(str(index),t["source"]))
                    writer.writerow((dataset,row[0],column,value,unit,source_id,t["locator"],SOURCES[source_id][2]))
    payload={"as_of":REPORT_AS_OF,"data_kind":"real_public","reports":summary,"formulas":FORMULAS,
             "artifacts":{item.name:sha256(item.read_bytes()).hexdigest() for item in sorted(output.iterdir())}}
    (output/"checks.json").write_text(json.dumps(payload,ensure_ascii=False,indent=2),encoding="utf-8")
    return payload


if __name__ == "__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output",type=Path)
    parser.add_argument("--browser",type=Path,help="Path to the local Chromium executable for optional PDF printing")
    parser.add_argument("--itendx-audit",type=Path,help="Optional local audit for coverage notes")
    args=parser.parse_args()
    result=build(args.output.resolve(),args.browser.resolve() if args.browser else None,args.itendx_audit)
    print(json.dumps({"reports":list(result["reports"]),"artifacts":list(result["artifacts"])},ensure_ascii=True))
