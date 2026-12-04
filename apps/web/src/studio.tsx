import { lazy, Suspense, useState } from "react";
import type { FormEvent } from "react";
import { api, json, labels, pretty, show, time } from "./api";
import type { Claim, FollowUp, Info, Json, Note, Project, Report, Revision, Run, RunSummary, Source } from "./api";
import { Chip, Raw, Status } from "./views";
import type { Work } from "./views";
import { AgentTrace, AnomalyBoard, CompanyView, ScenarioComparison } from "./insights";

const Graph = lazy(() => import("./charts").then(module => ({ default: module.Graph })));
const ReportChart = lazy(() => import("./charts").then(module => ({ default: module.ReportChart })));

function modelObject(value: unknown): Json | undefined {
  return value && typeof value === "object" && !Array.isArray(value) ? value as Json : undefined;
}

function ModelFields({ text, onChange }: { text: string; onChange: (value: string) => void }) {
  const [segmentIndex, setSegmentIndex] = useState(0);
  let plan: Json | undefined;
  try { plan = modelObject(JSON.parse(text)); } catch { return null; }
  if (!plan) return null;
  const valuation = modelObject(plan.valuation);
  const years = modelObject(plan.forecast)?.years;
  const options = Array.isArray(years) ? years.flatMap(year => Array.isArray(year.segments)
    ? year.segments.flatMap((segment: Json) => {
      const drivers = modelObject(segment.drivers);
      return drivers ? [{ label: `${show(year.year)} · ${show(segment.id)}`, drivers }] : [];
    }) : []) : [];
  const option = options[segmentIndex] ?? options[0];
  const target = option?.drivers ?? valuation;
  const fields = option ? [["population", "目标数量"], ["penetration", "渗透率（小数）"], ["frequency", "频率"], ["price", "单价"]]
    : [["wacc", "WACC（小数）"], ["terminal_growth", "永续增长率（小数）"]];
  if (!target || !fields.every(([key]) => Object.hasOwn(target, key))) return null;
  return <div className="model-editor">
    <div className="line-between"><h3>{option ? "行业模型驱动" : "DCF 参数"}</h3><Chip tone="warn">研究假设</Chip></div>
    {option && <label>预测年份与细分市场<select value={options.indexOf(option)} onChange={event => setSegmentIndex(Number(event.target.value))}>
      {options.map((item, index) => <option key={index} value={index}>{item.label}</option>)}</select></label>}
    <div className="columns">{fields.map(([key, label]) => <label key={key}>{label}
      <input value={show(target[key])} inputMode="decimal" onChange={event => {
        target[key] = event.target.value;
        onChange(pretty(plan));
      }} /></label>)}</div>
  </div>;
}

export function Planner({ project, info, text, setText, plan, setPlan, working, work, onRun }: {
  project: Project;
  info: Info;
  text: string;
  setText: (value: string) => void;
  plan: string;
  setPlan: (value: string) => void;
  working: boolean;
  work: Work;
  onRun: (plan: Json) => Promise<void>;
}) {
  const [requirements, setRequirements] = useState<Json[]>([]);
  const path = `/projects/${project.id}`;
  const planFromText = (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    void work(async () => {
      const result = await api<{ plan: Json; requirements: Json[] }>(`${path}/plan`, json({ request: text }));
      setPlan(pretty(result.plan));
      setRequirements(result.requirements);
    }, "已生成可编辑计划");
  };
  const sample = (name: "industry" | "valuation") => void work(async () => {
    setPlan(pretty(await api<Json>(`/samples/${name}`)));
    setRequirements([]);
  });
  return <div className="dashboard studio">
    <section className="panel"><h2>研究请求</h2><p className="muted">写明主体代码或行业、研究截止日和报告期末。可同时指定同业、异常、预测和证据关键词。</p>
      <form className="form" onSubmit={planFromText}><label>自然语言请求<textarea value={text} onChange={e => setText(e.target.value)}
        required maxLength={4000} rows={6} placeholder="截至 YYYY-MM-DD，分析公司 300750.SZ 的财务，期末 YYYY-MM-DD。" /></label>
        <button className="primary" disabled={working}>解析研究请求</button>
      </form>
      {project.data_kind === "test" && <div className="sample-set"><span>载入示例</span>
        <button className="secondary" onClick={() => { setText(info.sample_request); setRequirements([]); }}>公司基本面</button>
        <button className="secondary" disabled={working} onClick={() => sample("industry")}>行业需求情景</button>
        <button className="secondary" disabled={working} onClick={() => sample("valuation")}>DCF 估值</button>
      </div>}
      {requirements.length > 0 && <div className="requirements"><h3>计划所需证据</h3>
        {requirements.map(item => <div key={show(item.task)}><strong>{labels[show(item.task)] ?? show(item.task)}</strong>
          <span>{(item.fields as string[]).join(" · ")}</span></div>)}</div>}
    </section>
    <section className="panel"><h2>研究计划与模型输入</h2><p className="muted">可在 JSON 中调整快照、预测驱动或估值参数。每次运行会冻结输入并产生新的记录。</p>
      <form className="form" onSubmit={event => {
        event.preventDefault();
        void work(async () => { await onRun(JSON.parse(plan) as Json); }, "运行已归档");
      }}>
        <ModelFields text={plan} onChange={setPlan} />
        <label>结构化计划<textarea className="editor" value={plan} onChange={e => { setPlan(e.target.value); setRequirements([]); }}
          rows={20} required spellCheck={false} placeholder="解析研究请求，或粘贴完整 JSON 研究计划。" /></label>
        <div className="actions"><button className="primary" disabled={working}>执行并归档</button>
          <a href="/api/plan-schema" target="_blank" rel="noreferrer">计划字段规范 ↗</a></div>
      </form>
    </section>
  </div>;
}

export function Results({ runs, current, path, open, reuse, goReport, followUps, work, working, refresh }: {
  runs: RunSummary[];
  current: Run | null;
  path: string;
  open: (id: string) => void;
  reuse: () => void;
  goReport: () => void;
  followUps: Record<string, FollowUp>;
  work: Work;
  working: boolean;
  refresh: () => Promise<void>;
}) {
  const forecast = current?.results.forecast;
  const forecastRows = forecast?.periods ?? forecast?.forecasts;
  const forecastPoints = Array.isArray(forecastRows) ? forecastRows
    .filter(row => row.market_size != null || row.valuation_inputs?.fcff != null || row.prediction != null)
    .map(row => ({ label: show(row.year ?? row.target_period), value: show(row.market_size ?? row.valuation_inputs?.fcff ?? row.prediction), forecast: true })) : [];
  const context = (forecast?.case as Json | undefined)?.context as Json | undefined;
  const valuation = current?.results.valuation;
  const audit = current?.audit.checks;
  return <div className="stack">
    <details className="panel run-library" open={!current}><summary><strong>历史运行</strong><span className="muted">{runs.length} 条</span></summary>
      {runs.length ? <div className="records">{runs.map(run => <button key={run.run_id} className={`record ${run.run_id === current?.run_id ? "chosen" : ""}`}
        onClick={() => open(run.run_id)}><div><strong>{run.plan.target}</strong><span>{run.plan.as_of} · {run.plan.tasks.map(task => labels[task] ?? task).join("、")} · {run.run_id.slice(0, 8)}</span></div>
        <Status value={run.status} /></button>)}</div> : <p className="empty">尚无历史运行。</p>}
    </details>
    {current && <>
      <section className="panel"><div className="line-between"><h2>结果与证据</h2><Status value={current.status} /></div>
        <p className="muted">{current.plan.target} · 研究截止日 {current.plan.as_of}</p>
        <div className="metrics compact">
          <div className="metric"><span>定量结论</span><strong>{audit?.numerical_claims}</strong></div>
          <div className="metric"><span>附有证据</span><strong>{audit?.claims_with_evidence}</strong></div>
          <div className="metric"><span>需复核</span><strong>{audit?.needs_review}</strong></div></div>
        <div className="actions"><button className="primary" onClick={goReport}>审计和生成报告</button>
          <button className="secondary" onClick={reuse}>修改计划并重跑</button>
          <a href={`/api${path}/runs/${current.run_id}/archive`}>完整归档 JSON ↓</a></div>
        {Object.entries(current.missing).map(([task, gap]) =>
          <div className="notice warning" key={task}><strong>{labels[task] ?? task}</strong><span>{gap.message}</span></div>)}
      </section>
      <CompanyView key={current.run_id} run={current} />
      {forecastPoints.length > 0 && <section className="panel"><div className="line-between"><h2>预测走势</h2><Chip tone="warn">模型估计</Chip></div>
        <Suspense fallback={<p role="status">正在载入图表…</p>}>
          <Graph title="预测结果" unit={show(forecast?.unit ?? context?.monetary_unit)} points={forecastPoints} line />
        </Suspense></section>}
      {valuation && <Sensitivity result={valuation} />}
      <ScenarioComparison key={current.run_id} runs={runs} current={current} path={path} work={work} working={working} />
      <AnomalyBoard run={current} followUps={followUps} path={path} work={work} working={working} refresh={refresh} />
      <div className="dashboard">
        <section className="panel"><h2>分析明细</h2>
          {Object.entries(current.results).map(([key, value]) => <details key={key}>
            <summary>{labels[key] ?? key}</summary><Raw value={value} /></details>)}
        </section>
        <AgentTrace run={current} />
      </div>
    </>}
  </div>;
}

function Sensitivity({ result }: { result: Json }) {
  const caseContext = modelObject(modelObject(result.case)?.context);
  const grid: Json[] = Array.isArray(result.sensitivity) ? result.sensitivity : [];
  if (!grid.length) return null;
  const discounts = [...new Set(grid.map(cell => show(cell.wacc)))];
  const growths = [...new Set(grid.map(cell => show(cell.growth)))];
  const cells = new Map(grid.map(cell => [`${show(cell.wacc)}/${show(cell.growth)}`, cell.equity_value]));
  const values = grid.filter(cell => cell.equity_value != null).map(cell => Number(cell.equity_value));
  const low = Math.min(...values), high = Math.max(...values);
  const percent = (value: string) => `${(Number(value) * 100).toPrecision(4).replace(/\.?0+$/, "")}%`;
  return <section className="panel">
    <div className="line-between"><h2>股权价值敏感性</h2><Chip tone="warn">模型估计 · {show(caseContext?.monetary_unit)}</Chip></div>
    <p className="muted">基准股权价值 {Number(result.equity_value).toLocaleString("zh-HK", { maximumFractionDigits: 2 })}。WACC 小于或等于永续增长率时不计算。</p>
    <div className="table-scroll"><table className="sensitivity"><thead><tr>
      <th scope="col">WACC / 永续增长率</th>{growths.map(growth => <th scope="col" key={growth}>{percent(growth)}</th>)}
    </tr></thead><tbody>{discounts.map(discount => <tr key={discount}><th scope="row">{percent(discount)}</th>
      {growths.map(growth => {
        const value = cells.get(`${discount}/${growth}`);
        const amount = Number(value);
        const strength = high > low ? (amount - low) / (high - low) : 0;
        return <td key={growth} title={value == null ? "参数不适用" : show(value)}
          style={value == null ? undefined : { backgroundColor: `rgba(46, 135, 113, ${0.08 + strength * 0.3})` }}>
          {value == null ? "—" : amount.toLocaleString("zh-HK", { maximumFractionDigits: 2 })}
        </td>;
      })}</tr>)}</tbody></table></div>
  </section>;
}

const noteTypes: Record<string, string> = { mechanism: "机制", implication: "影响", falsification: "反证", risk: "风险", recommendation: "建议" };

function shortAmount(value: string | null) {
  if (value == null) return "—";
  const amount = Number(value);
  if (!Number.isFinite(amount)) return value;
  return amount.toLocaleString("zh-HK", { maximumSignificantDigits: 8 });
}

function SourceDetails({ item, projectPath, expanded = false }: { item: Source; projectPath: string; expanded?: boolean }) {
  const { document_id, page, source } = item.reference;
  const location = typeof document_id === "string" && /^[a-f0-9]{64}$/.test(document_id) && Number.isInteger(page)
    ? `/api${projectPath}/documents/${document_id}/pdf#page=${page}` : null;
  const origin = modelObject(source)?.origin ?? item.reference.origin;
  const external = typeof origin === "string" && /^https?:\/\//i.test(origin) ? origin : null;
  return <details open={expanded || undefined}>
    <summary>{item.id} · {location ? `文档第 ${page} 页` : show(item.reference.locator ?? item.pointer)}</summary>
    {(location || external) && <div className="actions">
      {location && <a href={location} target="_blank" rel="noreferrer">原始 PDF 对应页 ↗</a>}
      {external && <a href={external} target="_blank" rel="noreferrer">原始发布来源 ↗</a>}
    </div>}
    <Raw value={item.reference} />
  </details>;
}

export function Reports({ revisions, current, selected, scope, projectPath, choose, onGenerated, working, work, info }: {
  revisions: Revision[];
  current: Run | null;
  selected: { id: string; report: Report } | null;
  scope: Project["scope"];
  projectPath: string;
  choose: (revision: Revision) => void;
  onGenerated: (id: string) => Promise<void>;
  working: boolean;
  work: Work;
  info: Info;
}) {
  const [audit, setAudit] = useState<(Json & { status: string }) | null>(null);
  const [notes, setNotes] = useState<Note[]>(selected?.report.commentary.notes ?? []);
  const [inspect, setInspect] = useState("");
  const [noteClaim, setNoteClaim] = useState("");
  const [template, setTemplate] = useState<string>(scope);
  const report = selected?.report;
  const claims = report?.evidence.claims ?? [];
  const claim = claims.find(item => item.id === inspect);
  const runBase = current ? `${projectPath}/runs/${current.run_id}/reports` : "";
  const revisionBase = selected ? `${runBase}/${selected.id}` : "";
  const fileBase = `/api${revisionBase}/files`;
  const inspectClaim = (item: Claim) => setInspect(item.id);
  const generate = (save: boolean) => void work(async () => {
    const result = await api<{ audit: Json & { status: string }; revision: string | null }>(
      `${runBase}?export=${save}`, json({ template, commentary: { notes } }),
    );
    setAudit(result.audit);
    if (result.revision) await onGenerated(result.revision);
  });
  const addNote = (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    const values = new FormData(event.currentTarget);
    setNotes([...notes, { kind: String(values.get("kind")), text: String(values.get("text")), claim_ids: [noteClaim] }]);
    event.currentTarget.reset();
    setNoteClaim("");
  };
  return <div className="stack">
    <section className="panel"><div className="line-between"><h2>历史报告版本</h2><span className="muted">{revisions.length} 份</span></div>
      {revisions.length ? <div className="records">{revisions.map(revision => <button key={revision.id} className={`record ${revision.id === selected?.id ? "chosen" : ""}`}
        onClick={() => choose(revision)}><div><strong>{time(revision.created_at)}</strong><span>运行 {revision.run_id.slice(0, 8)} · 版本 {revision.id.slice(0, 8)}</span></div><Status value={revision.status} /></button>)}</div>
        : <p className="empty">尚无报告版本。</p>}
    </section>
    {current ? <>
      <section className="panel"><div className="line-between"><h2>报告与审计</h2>{(audit ?? report?.audit) && <Status value={(audit ?? report!.audit).status} />}</div>
        <p className="muted">{current.plan.target} · 截止 {current.plan.as_of} · 运行 {current.run_id.slice(0, 8)}</p>
        <div className="actions"><label>模板<select aria-label="报告模板" value={template} onChange={event => setTemplate(event.target.value)}>
          <option value="company">公司</option><option value="industry">行业</option><option value="thematic">专题</option></select></label>
          <button className="secondary" disabled={working} onClick={() => generate(false)}>运行审计</button>
          <button className="primary" disabled={working} onClick={() => generate(true)}>审计并生成新版本</button>
        </div>
        {(audit ?? report?.audit) && <details open={(audit ?? report?.audit)?.status === "blocked"}><summary>审计结果与待复核事项</summary><Raw value={audit ?? report?.audit} /></details>}
        {report && <div className="actions">
          <a href={`${fileBase}/research_report.html`} target="_blank" rel="noreferrer">打开报告全文 ↗</a>
          <a href={`${fileBase}/research_report.md`}>Markdown ↓</a>
          <a href={`${fileBase}/evidence_index.json`}>证据索引 ↓</a>
          <a href={`${fileBase}/manifest.json`}>校验清单 ↓</a>
          {report.pdf ? <a href={`${fileBase}/report.pdf`} target="_blank" rel="noreferrer">PDF ↗</a> :
            <button className="secondary" disabled={working || !info.pdf_enabled} onClick={() => void work(async () => {
              await api(`${revisionBase}/pdf`, { method: "POST" }); await onGenerated(selected!.id);
            }, "PDF 已生成")}>生成 PDF</button>}
        </div>}
        {report && !info.pdf_enabled && !report.pdf && <p className="muted">启动配置未找到 Chromium。可从报告全文打印，或配置后生成 PDF。</p>}
      </section>
      {report && <>
        <div className="dashboard studio">
          <section className="panel"><h2>结论回溯</h2>
            {claims.length ? <div className="records evidence-list">{claims.map(item =>
              <button className={`record ${item.id === inspect ? "chosen" : ""}`} key={item.id} onClick={() => inspectClaim(item)}>
                <div><strong>{item.id} · {item.metric ?? item.type}</strong><span>{item.period_end ?? item.year ?? "—"}</span></div>
                <span className="claim-value" title={show(item.exact_value)}>{shortAmount(item.exact_value)} {item.unit}</span></button>)}</div> : <p className="empty">当前版本暂无经审查的定量结论。</p>}
            {claim && <div className="claim-detail"><h3>{claim.id} · 计算与出处</h3>
              <p>精确值 {show(claim.exact_value)} {claim.unit}</p><p>{claim.calculation}</p><p>{claim.assurance}</p>
              {report.evidence.evidence.filter(item => claim.evidence_ids.includes(item.id)).map(item =>
                <SourceDetails key={item.id} item={item} projectPath={projectPath} expanded />)}</div>}
            <details><summary>全部来源与文档证据</summary>
              <div className="evidence-list">{report.evidence.evidence.map(item => <SourceDetails key={item.id} item={item} projectPath={projectPath} />)}</div>
            </details>
          </section>
          <section className="panel"><h2>研究解读</h2><p className="muted">绑定已有结论，撰写机制、影响、风险或反证。定量输入修改后重新执行研究计划。</p>
            {notes.map((note, index) => <div className="notice" key={index}><div className="line-between">
              <strong>{noteTypes[note.kind]} · {note.claim_ids.join("、")}</strong>
              <button className="text-button" onClick={() => setNotes(notes.filter((_, i) => i !== index))}>移除草稿</button></div><p>{note.text}</p></div>)}
            <form className="form" onSubmit={addNote}>
              <div className="columns"><label>说明类型<select name="kind">{Object.entries(noteTypes).map(([value, label]) =>
                <option key={value} value={value}>{label}</option>)}</select></label>
                <label>引用结论<select value={noteClaim} onChange={event => setNoteClaim(event.target.value)} required>
                  <option value="">选择结论</option>{claims.map(item => <option key={item.id} value={item.id}>{item.id} · {item.metric ?? item.type}</option>)}</select></label></div>
              <label>文字说明<textarea name="text" rows={4} maxLength={1500} required /></label>
              <button className="secondary" disabled={!claims.length || working}>添加到报告草稿</button>
            </form>
          </section>
        </div>
        {report.charts.length > 0 && <section className="panel"><h2>报告图表</h2><p className="muted">点击图形核查对应结论和来源，图表数据可单独下载。</p>
          <Suspense fallback={<p role="status">正在载入图表…</p>}><div className="chart-grid">{report.charts.map(spec => <ReportChart key={spec.id} spec={spec} fileBase={fileBase}
            inspect={id => { setInspect(id); document.querySelector(".evidence-list")?.scrollIntoView({ block: "center" }); }} />)}</div></Suspense></section>}
      </>}
    </> : <p className="empty panel">打开历史版本，或先在运行结果中选择一条研究记录。</p>}
  </div>;
}
