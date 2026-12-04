import { lazy, Suspense, useState } from "react";
import { api, json, labels, show, time } from "./api";
import type { FollowUp, Json, Run, RunSummary } from "./api";
import { Chip, Raw, Status } from "./views";
import type { Work } from "./views";

const Graph = lazy(() => import("./charts").then(module => ({ default: module.Graph })));
const FINANCIAL = {
  revenue: "营业收入", operating_cash_flow: "经营现金流", net_profit: "净利润", operating_cost: "营业成本",
  total_assets: "资产总额", total_liabilities: "负债总额", receivables: "应收账款", inventory: "存货",
  payables: "应付账款", gross_margin: "毛利率", debt_asset_ratio: "资产负债率", revenue_yoy: "营收同比",
  operating_cash_flow_to_net_profit: "经营现金流 / 净利润", roe_average: "平均 ROE", net_margin: "净利率",
};
const names: Record<string, string> = FINANCIAL;
const units: Record<string, number> = { unit: 1, thousand: 1000, ten_thousand: 10000, million: 1000000, hundred_million: 100000000 };
export const metricTitle = (key: string) => names[key] ?? key;
const rows = (value: unknown): Json[] => Array.isArray(value) ? value : [];
const record = (value: unknown): Json => value && typeof value === "object" && !Array.isArray(value) ? value as Json : {};
const numberFormat = new Intl.NumberFormat("zh-HK", { maximumSignificantDigits: 8 });
function amount(value: unknown, unit?: unknown) {
  if (value == null) return "—";
  const number = Number(value);
  if (!Number.isFinite(number)) return show(value);
  return unit === "ratio" ? `${numberFormat.format(number * 100)}%` : numberFormat.format(number);
}

function Scope({ run }: { run: Run }) {
  return <span className="muted">{run.plan.target} · 截至 {run.plan.as_of}</span>;
}

function EvidenceFacts({ value }: { value: Json }) {
  const origin = record(value.source).origin ?? value.origin;
  return <div className="notice">
    <dl className="facts">
      {[["来源 ID", value.source_id ?? record(value.source).source_id], ["定位", value.locator],
        ["报告期末", value.period_end ?? record(value.financial).period_end], ["可得日期", value.available_at ?? record(value.financial).available_at],
        ["版本", value.revision_id ?? record(value.financial).revision_id], ["快照", value.snapshot_id],
      ].filter(([, field]) => field != null).map(([label, field]) => <div key={String(label)}><dt>{show(label)}</dt><dd>{show(field)}</dd></div>)}
    </dl>
    {typeof origin === "string" && /^https?:\/\//i.test(origin) && <a href={origin} target="_blank" rel="noreferrer">查看发布来源 ↗</a>}
    <details><summary>原始证据字段</summary><Raw value={value} /></details>
  </div>;
}

export function CompanyView({ run }: { run: Run }) {
  const company = run.results.company ?? record(run.results.peers?.target);
  const selectedMetrics = rows(company.metrics);
  const comparison = rows(run.results.peers?.matrix);
  const lineItems = record(company.financial_line_items);
  const [selected, setSelected] = useState<{ name: string; rows: Json[] } | null>(null);
  const [trend, setTrend] = useState("revenue");
  const dataset = rows(run.results.financials?.rows).filter(row => {
    const financial = record(row.financial);
    return financial.period_type === company.period_type && financial.currency === company.currency
      && financial.consolidation === company.consolidation && financial[trend] != null
      && typeof financial.unit === "string" && financial.unit in units;
  }).sort((a, b) => show(record(a.financial).period_end).localeCompare(show(record(b.financial).period_end)));
  const points = dataset.map(row => {
    const financial = record(row.financial);
    return { label: show(financial.period_end), value: String(Number(financial[trend]) * units[String(financial.unit)] / 1e6) };
  });
  const headline = selectedMetrics.filter(row => ["revenue_yoy", "gross_margin", "debt_asset_ratio", "operating_cash_flow_to_net_profit"].includes(show(row.metric_id)));
  const peerIds = [...new Set(comparison.flatMap(row => Object.keys(record(row.peer_values))))];
  if (!selectedMetrics.length) return null;
  return <section className="panel"><div className="line-between"><h2>公司基本面</h2><Scope run={run} /></div>
    <p className="muted">{show(company.period_start)} 至 {show(company.period_end)} · {show(company.period_type)} · {show(company.currency)}</p>
    <div className="metrics insight-metrics">{headline.map(row => <button className="metric metric-button" key={show(row.metric_id)}
      onClick={() => setSelected({ name: metricTitle(show(row.metric_id)), rows: rows(row.inputs) })}>
      <span>{metricTitle(show(row.metric_id))}</span><strong>{amount(row.value, row.unit)}</strong></button>)}</div>
    <div className="insight-grid"><div>
      <div className="line-between"><h3>历史财务趋势</h3><label className="visually-hidden" htmlFor="trend-metric">趋势指标</label>
        <select id="trend-metric" className="select-compact" value={trend} onChange={event => setTrend(event.target.value)}>
          {["revenue", "operating_cash_flow", "net_profit", "receivables", "inventory", "payables"].map(key =>
            <option key={key} value={key}>{metricTitle(key)}</option>)}</select></div>
      {points.length ? <Suspense fallback={<p>载入财务图表…</p>}><Graph title={metricTitle(trend)} unit={`百万 ${show(company.currency)}`}
        points={points} line={points.length > 1} onPoint={index => setSelected({ name: metricTitle(trend), rows: [dataset[index]] })} /></Suspense> :
        <p className="empty">当前归档没有该指标的同口径原始序列。</p>}
      <p className="muted">按运行归档已有的原始财务记录绘制。选择数据点查看对应披露。</p>
    </div><div><h3>本期主要科目</h3><div className="table-scroll"><table className="research-table"><thead><tr><th>科目</th><th>数值 · {show(company.currency)}</th></tr></thead><tbody>
      {["revenue", "operating_cost", "net_profit", "operating_cash_flow", "receivables", "inventory", "payables"].map(key => {
        const row = record(lineItems[key]);
        return <tr key={key}><th>{metricTitle(key)}</th><td><button className="text-button" disabled={row.value == null}
          onClick={() => setSelected({ name: metricTitle(key), rows: rows(row.inputs) })}>{amount(row.value)}</button></td></tr>;
      })}</tbody></table></div></div></div>
    {selected && <aside aria-label="财务证据" className="evidence-shelf"><div className="line-between"><h3>{selected.name} · 财务证据</h3>
      <button className="text-button" onClick={() => setSelected(null)}>收起</button></div>
      {selected.rows.length ? selected.rows.map((row, index) => <EvidenceFacts key={index} value={row} />) : <p className="empty">本期无可用证据。</p>}</aside>}
    {comparison.length > 0 && <><h3 className="section-top">同业对照</h3><p className="muted">按同一报告期、币种和数据环境对照。相对中位数的差异保留各指标口径。</p>
      <div className="table-scroll"><table className="research-table"><thead><tr><th>指标</th><th>{run.plan.target}</th>
        {peerIds.map(id => <th key={id}>{id}</th>)}<th>同业中位数</th><th>较中位数</th></tr></thead><tbody>
        {comparison.filter(row => names[show(row.metric_id)] && row.target_value != null).map(row =>
          <tr key={show(row.metric_id)}><th>{metricTitle(show(row.metric_id))}</th><td>{amount(row.target_value, row.unit)}</td>
            {peerIds.map(id => <td key={id}>{amount(record(row.peer_values)[id], row.unit)}</td>)}
            <td>{amount(row.peer_median, row.unit)}</td><td>{row.unit === "ratio" && row.difference_to_median != null
              ? `${amount(Number(row.difference_to_median) * 100)} 个百分点` : amount(row.difference_to_median)}</td></tr>)}</tbody></table></div>
      {Object.keys(record(run.results.peers?.excluded)).length > 0 && <details><summary>未纳入的同业及原因</summary><Raw value={run.results.peers.excluded} /></details>}
    </>}
  </section>;
}

interface Comparison {
  model: string;
  unit: string;
  as_of: string;
  points: { period: string; before: string; after: string; difference: string }[];
  changes: { pointer: string; before: unknown; after: unknown }[];
  earlier_only: string[];
  later_only: string[];
}

export function ScenarioComparison({ runs, current, path, work, working }: {
  runs: RunSummary[]; current: Run; path: string; work: Work; working: boolean;
}) {
  const candidates = runs.filter(run => run.run_id !== current.run_id && run.plan.target === current.plan.target
    && run.plan.as_of === current.plan.as_of && run.plan.tasks.some(task => task === "forecast" || task === "valuation"));
  const [baseline, setBaseline] = useState("");
  const [comparison, setComparison] = useState<Comparison | null>(null);
  if (!current.results.forecast && !current.results.valuation) return null;
  return <section className="panel"><div className="line-between"><h2>模型版本对照</h2><Chip tone="warn">情景估计</Chip></div>
    {candidates.length === 0 ? <p className="empty">保存同一主体和研究截止日的另一组模型参数，就能在这里复算差异。</p> :
      <form className="inline" onSubmit={event => {
        event.preventDefault();
        setComparison(null);
        void work(async () => setComparison(await api<Comparison>(`${path}/compare?before=${baseline}&after=${current.run_id}`)));
      }}><label className="grow">基准运行<select value={baseline} required onChange={event => { setBaseline(event.target.value); setComparison(null); }}>
        <option value="">选择历史运行</option>{candidates.map(run => <option key={run.run_id} value={run.run_id}>
          {run.plan.as_of} · {run.run_id.slice(0, 8)} · {labels[run.status] ?? run.status}</option>)}</select></label>
        <button className="secondary" disabled={working}>比较模型版本</button></form>}
    {comparison && <><p className="muted section-top">基准 {baseline.slice(0, 8)} · 当前 {current.run_id.slice(0, 8)} · {comparison.unit}</p>
      <Suspense fallback={<p>载入比较图表…</p>}><Graph title="基准与当前模型" name="基准" unit={comparison.unit}
        points={comparison.points.map(item => ({ label: item.period === "equity_value" ? "股权价值" : item.period, value: item.before, forecast: true }))}
        alternate={{ name: "当前", values: comparison.points.map(item => item.after) }} line={comparison.points.length > 1} /></Suspense>
      <div className="table-scroll"><table className="research-table"><thead><tr><th>期间或指标</th><th>基准</th><th>当前</th><th>变动</th></tr></thead>
        <tbody>{comparison.points.map(item => <tr key={item.period}><th>{item.period === "equity_value" ? "股权价值" : item.period}</th>
          <td>{amount(item.before)}</td><td>{amount(item.after)}</td><td>{amount(item.difference)}</td></tr>)}</tbody></table></div>
      {(comparison.earlier_only.length > 0 || comparison.later_only.length > 0) && <p className="muted">单边期间 {comparison.earlier_only.concat(comparison.later_only).join("、")}</p>}
      <details open><summary>发生变化的模型输入 · {comparison.changes.length} 项</summary>
        {comparison.changes.length > 0 && <div className="table-scroll"><table className="research-table"><thead><tr><th>模型字段</th><th>基准</th><th>当前</th></tr></thead>
          <tbody>{comparison.changes.map(item => <tr key={item.pointer}><th className="mono">{item.pointer}</th>
            <td>{show(item.before)}</td><td>{show(item.after)}</td></tr>)}</tbody></table></div>}</details>
    </>}
  </section>;
}

const followLabels = { new: "新发现", investigating: "待调查", monitoring: "持续跟踪", closed: "已关闭" } as const;
export function AnomalyBoard({ run, followUps, path, work, working, refresh }: {
  run: Run; followUps: Record<string, FollowUp>; path: string; work: Work; working: boolean; refresh: () => Promise<void>;
}) {
  const report = run.results.anomalies;
  if (!report) return null;
  const events = rows(report.events);
  const coverage = rows(report.diagnostics);
  return <section className="panel"><div className="line-between"><h2>异常工作簿</h2><Chip>{events.length} 个触发</Chip></div>
    {!events.length && <p className="empty">本运行未触发异常。检查规则覆盖与数据质量，确认哪些条件有足够样本。</p>}
    {events.map(event => {
      const id = show(event.event_id);
      const saved = followUps[id];
      return <article className="event" key={id}><div className="line-between">
        <h3>{metricTitle(show(event.code))}</h3><Chip tone={event.severity === "high" ? "bad" : "warn"}>
          {({ high: "高", medium: "中", low: "低" } as Record<string, string>)[show(event.severity)] ?? show(event.severity)}</Chip></div>
        <p className="muted">{show(event.period_end)} · {followLabels[saved?.state ?? "new"]}</p>
        {rows(event.hypotheses).map((hypothesis, index) => <div className="notice" key={index}>
          <strong>{show(hypothesis.explanation)}</strong><p>需查证 {show(hypothesis.required_checks)}</p>
          <p>可能反证 {show(hypothesis.possible_counterevidence)}</p></div>)}
        <details><summary>触发证据与阈值</summary><Raw value={event} /></details>
        <form className="form" key={saved?.updated_at} onSubmit={form => {
          form.preventDefault();
          const input = new FormData(form.currentTarget);
          void work(async () => {
            await api(`${path}/runs/${run.run_id}/events/${id}`, json({ state: input.get("state"), notes: input.get("notes") }, "PUT"));
            await refresh();
          }, "跟踪记录已保存");
        }}>
          <div className="columns"><label>跟踪状态<select name="state" defaultValue={saved?.state ?? "new"}>
            {Object.entries(followLabels).map(([key, label]) => <option key={key} value={key}>{label}</option>)}</select></label>
            <label>核验记录<input name="notes" maxLength={1500} defaultValue={saved?.notes} /></label></div>
          <button className="secondary" disabled={working}>保存跟踪状态</button></form>
        {saved && <details><summary>历史跟踪</summary>{saved.history.map((entry, index) =>
          <p className="muted" key={index}>{time(entry.updated_at)} · {followLabels[entry.state]} · {entry.notes}</p>)}</details>}
      </article>;
    })}
    {coverage.length > 0 && <details><summary>规则覆盖与数据质量</summary><Raw value={coverage} /></details>}
    {rows(report.quality_issues).length > 0 && <details><summary>数据质量缺口</summary><Raw value={report.quality_issues} /></details>}
  </section>;
}

export function AgentTrace({ run }: { run: Run }) {
  return <section className="panel"><div className="line-between"><h2>Agent 执行记录</h2><Status value={run.status} /></div>
    <div className="table-scroll"><table className="research-table"><thead><tr><th>阶段</th><th>耗时（毫秒）</th></tr></thead>
      <tbody>{run.trace.map((step, index) => <tr key={index}><th>{labels[show(step.state)] ?? show(step.state)}</th><td>{show(step.duration_ms)}</td></tr>)}</tbody></table></div>
    <details><summary>工具与模型日志</summary><Raw value={{ tools: run.tool_calls, model_calls: run.model_calls, cost: run.model_cost }} /></details>
  </section>;
}
