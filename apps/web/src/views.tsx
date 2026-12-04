import { useState } from "react";
import type { FormEvent, ReactNode } from "react";
import { api, kindLabel, labels, pretty, scopeLabel, show, time } from "./api";
import type { DataKind, Info, Json, Project, Workspace } from "./api";

export type Work = (operation: () => Promise<void>, message?: string) => Promise<void>;

export function Chip({ children, tone = "" }: { children: ReactNode; tone?: string }) {
  return <span className={`chip ${tone}`}>{children}</span>;
}

export function Status({ value }: { value: string }) {
  const tone = ["pass", "COMPLETED"].includes(value) ? "good" : ["blocked", "FAILED"].includes(value) ? "bad" : "warn";
  return <Chip tone={tone}>{labels[value] ?? value}</Chip>;
}

export function Raw({ value }: { value: unknown }) {
  return <pre className="raw">{pretty(value)}</pre>;
}

export function Overview({ projects, info, create, select, disabled }: {
  projects: Project[];
  info: Info;
  create: (item: { title: string; objective: string; data_kind: DataKind; scope: Project["scope"]; mode: string }) => void;
  select: (id: string) => void;
  disabled: boolean;
}) {
  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const values = new FormData(event.currentTarget);
    create({
      title: String(values.get("title")), objective: String(values.get("objective")),
      scope: values.get("scope") as Project["scope"], mode: String(values.get("mode")), data_kind: values.get("kind") as DataKind,
    });
  }
  return <>
    <section className="hero"><div>
      <h1>投研工作台</h1><p>项目、数据快照和报告保存在本机。</p></div>
      <a href="#new-project" className="primary">新建项目 <span aria-hidden="true">＋</span></a></section>
    <div className="dashboard">
      <div className="stack"><section className="panel"><div className="line-between"><h2>研究项目</h2><span className="muted">{projects.length} 个</span></div>
        {projects.length === 0 ? <p className="empty">创建项目后，可在这里继续研究或查看历史报告。</p> :
          <div className="records">{projects.map(item => <button className="record" key={item.id} onClick={() => select(item.id)}>
            <div><strong>{item.title}</strong><span>{scopeLabel[item.scope]} · {time(item.created_at)}</span></div>
            <Chip tone={item.data_kind === "test" ? "warn" : "good"}>{kindLabel[item.data_kind]}</Chip><span aria-hidden="true">↗</span>
          </button>)}</div>}
      </section>
      <ReferenceReports info={info} /></div>
      <section id="new-project" className="panel"><h2>新建研究项目</h2><form className="form" onSubmit={submit}>
        <label>项目名称<input name="title" required maxLength={140} placeholder="例如：动力电池与宁德时代跟踪" /></label>
        <div className="columns"><label>研究范围<select name="scope"><option value="company">公司研究</option><option value="industry">行业研究</option><option value="thematic">专题研究</option></select></label>
          <label>研究深度<select name="mode" defaultValue="standard">{["quick", "standard", "deep", "thematic", "data", "monitor"].map(mode =>
            <option key={mode} value={mode}>{labels[mode]}</option>)}</select></label></div>
        <label>数据环境<select name="kind"><option value="real">真实数据</option><option value="test">合成样本</option></select></label>
        <label>核心研究问题<textarea name="objective" rows={3} required maxLength={1500} placeholder="例如：销量增加是否改善现金回款？" /></label>
        <button className="primary" disabled={disabled}>创建并打开</button>
      </form></section>
    </div>
  </>;
}

export function ReferenceReports({ info }: { info: Info }) {
  return <section className="panel references">
    <div className="line-between"><h2>已验收的深度报告</h2><Chip tone="good">真实公开资料</Chip></div>
    {info.references.map(item => <div key={item.id} className="reference">
      <div><strong>{item.title}</strong><span>{item.length}</span></div>
      {item.available ? <a href={`/api/library/${item.id}.pdf`} target="_blank" rel="noreferrer">PDF ↗</a> : <span>成品尚未生成</span>}
    </div>)}
    {info.references.every(item => item.available) && <a href="/api/library/source-ledger.csv">数据底稿 CSV ↓</a>}
  </section>;
}

export function Dashboard({ state, info, updateReview, go, openRun, working }: {
  state: Workspace;
  info: Info;
  updateReview: (id: string, checked: boolean) => void;
  go: (tab: "data" | "plan") => void;
  openRun: (id: string) => void;
  working: boolean;
}) {
  const { project, runs, reports, snapshots } = state;
  return <>
    <div className="metrics">{[
      [snapshots.length, "财务快照"], [runs.length, "研究运行"], [reports.length, "报告版本"],
      [`${info.workflow.steps.filter(step => project.review[step.id]).length} / ${info.workflow.steps.length}`, "已人工核查"],
    ].map(([value, label]) => <div key={label} className="metric"><span>{label}</span><strong>{value}</strong></div>)}</div>
    <div className="dashboard">
      <section className="panel"><div className="line-between"><h2>研报检查点</h2><Chip>项目自检</Chip></div>
        <ol className="timeline">{info.workflow.steps.map(step =>
          <li key={step.id}><label><input type="checkbox" aria-label={step.title} checked={!!project.review[step.id]} disabled={working}
            onChange={event => updateReview(step.id, event.target.checked)} />
          <div><strong>{step.title}</strong><p>{step.detail}</p></div></label></li>)}</ol>
      </section>
      <div className="stack"><section className="panel"><div className="line-between"><h2>最近运行</h2><button className="text-button" onClick={() => go("plan")}>研究计划 ↗</button></div>
        {runs.length ? <div className="records">{runs.slice(0, 5).map(run => <button className="record" key={run.run_id} onClick={() => openRun(run.run_id)}>
          <div><strong>{run.plan.target}</strong><span>截止 {run.plan.as_of}</span></div><Status value={run.status} />
        </button>)}</div> : <p className="empty">导入数据和确认研究计划后，运行轨迹会留存在此。</p>}
        <button className="secondary" onClick={() => go("data")}>打开数据中心</button>
      </section><ReferenceReports info={info} /></div>
    </div>
  </>;
}

export function DataCenter({ state, work, refresh, working }: { state: Workspace; work: Work; refresh: () => Promise<void>; working: boolean }) {
  const { project, snapshots, documents } = state;
  const path = `/projects/${project.id}`;
  const [audit, setAudit] = useState<Json | null>(null);
  const [dictionary, setDictionary] = useState<Json[] | null>(null);
  const [methods, setMethods] = useState<Json[] | null>(null);
  const [providers, setProviders] = useState<Json | null>(null);
  const [preview, setPreview] = useState<{ total: number; rows: (Json & { financial: Json })[] } | null>(null);

  function upload(event: FormEvent<HTMLFormElement>, type: "financials" | "documents") {
    event.preventDefault();
    const values = new FormData(event.currentTarget);
    const file = values.get("file");
    if (!(file instanceof File) || !file.size) return;
    const params = new URLSearchParams({ filename: file.name });
    for (const [key, value] of values) if (typeof value === "string" && value.trim()) params.set(key, value.trim());
    void work(async () => {
      const result = await api<Json>(`${path}/${type}?${params}`, { method: "POST", body: file });
      if (type === "financials") setAudit(result);
      await refresh();
    }, "导入完成");
  }

  function search(event: FormEvent<HTMLFormElement>, type: "registry" | "methods") {
    event.preventDefault();
    const q = String(new FormData(event.currentTarget).get("q") ?? "");
    void work(async () => {
      const items = await api<Json[]>(`/${type}?q=${encodeURIComponent(q)}`);
      (type === "registry" ? setDictionary : setMethods)(items);
    });
  }

  return <div className="dashboard">
    <section className="panel"><h2>财务数据导入</h2><p className="muted">上传 UTF-8 CSV 或 XLSX。按项目数据环境入库，验证报告期、公告日、单位与重复记录。</p>
      <form onSubmit={event => upload(event, "financials")} className="form">
        <label>财务文件<input type="file" name="file" accept=".csv,.xlsx" required /></label>
        <label>来源或链接<input name="origin" required maxLength={2048} /></label>
        <label>工作表名称（可选）<input name="sheet" maxLength={140} /></label>
        <div className="actions"><button className="primary" disabled={working}>校验并入库</button><a href="/api/samples/financials">字段样表 CSV ↓</a></div>
      </form>
      {project.data_kind === "test" && <button className="text-button sample" disabled={working}
        onClick={() => void work(async () => { setAudit(await api(`${path}/sample`, { method: "POST" })); await refresh(); }, "合成样本已入库")}>载入内置财务样本</button>}
    </section>
    <section className="panel"><h2>公告与研报入库</h2><form onSubmit={event => upload(event, "documents")} className="form">
      <label>PDF 文件<input type="file" name="file" accept=".pdf" required /></label>
      <label>文档标题<input name="title" required maxLength={140} /></label>
      <div className="columns"><label>发布方<input name="publisher" required maxLength={140} /></label><label>发布日期<input type="date" name="published_on" required /></label></div>
      <div className="columns"><label>行业<input name="industry" required maxLength={140} /></label>
        <label>文档类型<select name="source_type"><option value="issuer_disclosure">发行人公告</option><option value="official_statistics">官方统计</option><option value="research_report">券商研报</option><option value="other">其他</option></select></label></div>
      <label>来源或链接<input name="origin" required maxLength={2048} /></label>
      <button className="primary" disabled={working}>提取和保留页码</button>
    </form></section>
    <section className="panel"><h2>数据快照与质量</h2>
      {snapshots.length ? <div className="records">{snapshots.map(row => <button className="record" key={row.snapshot_id}
        onClick={() => void work(async () => setAudit(await api(`${path}/snapshots/${row.snapshot_id}`)))}>
        <div><strong>{show(row.source_name ?? row.origin)}</strong><span className="mono">{row.snapshot_id}</span></div><span>核查 ↗</span></button>)}</div>
        : <p className="empty">尚无财务快照。</p>}
      {audit && <Raw value={audit} />}
      {snapshots.length > 0 && <form className="form" onSubmit={event => {
        event.preventDefault();
        const values = new FormData(event.currentTarget);
        const query = new URLSearchParams({ entity: String(values.get("entity")), as_of: String(values.get("as_of")) });
        void work(async () => setPreview(await api(`${path}/observations?${query}`)));
      }}><div className="columns"><label>主体代码<input name="entity" required /></label>
        <label>预览截止日<input name="as_of" type="date" required /></label></div>
        <button className="secondary" disabled={working}>预览可得财务数据</button>
      </form>}
      {preview && <><p className="muted">截至选择的日期可得 {preview.total} 条，最多展示最近 40 条。</p>
        <div className="records">{preview.rows.map((row, index) => <details key={index}><summary>
          {show(row.financial.period_end)} · {show(row.financial.period_type)} · {show(row.financial.currency)} / {show(row.financial.unit)}
        </summary><Raw value={row} /></details>)}</div></>}
    </section>
    <section className="panel"><h2>项目文档</h2>
      {documents.length ? <div className="records">{documents.map((item, index) => <details key={index}>
        <summary>{show(item.title ?? (item.metadata as Json | undefined)?.title ?? item.document_id)}</summary>
        <div className="actions"><a href={`/api${path}/documents/${show(item.document_id)}/pdf`} target="_blank" rel="noreferrer">打开原始 PDF ↗</a></div>
        <Raw value={item} /></details>)}</div>
        : <p className="empty">尚无文档。导入后，在研究计划中明确公告或研报检索词。</p>}
    </section>
    <section className="panel"><h2>指标字典</h2><form className="inline" onSubmit={event => search(event, "registry")}>
      <input name="q" aria-label="指标查询" placeholder="指标名称或代码" /><button className="secondary" disabled={working}>查询</button></form>
      {dictionary && (dictionary.length ? dictionary.map((item, index) => <details key={index}><summary>{show(item.name ?? item.label ?? item.metric_id)}</summary><Raw value={item} /></details>)
        : <p className="empty">没有匹配指标。</p>)}
    </section>
    <section className="panel"><h2>研究方法库</h2><form className="inline" onSubmit={event => search(event, "methods")}>
      <input name="q" aria-label="研究方法查询" placeholder="方法或研究问题" /><button className="secondary" disabled={working}>查询</button></form>
      {methods && (methods.length ? methods.map((item, index) => <details key={index}><summary>{show(item.title ?? item.method_id)}</summary><Raw value={item} /></details>)
        : <p className="empty">没有匹配方法。</p>)}
    </section>
    <section className="panel"><h2>iTendx 取数状态</h2><p className="muted">回看 Phase 7 的本机能力核验。终端导出取得的文件可在上方按口径入库。</p>
      <button className="secondary sample" disabled={working}
        onClick={() => void work(async () => setProviders(await api<Json>("/providers")))}>查看核验记录</button>
      {providers && <Raw value={providers} />}
    </section>
  </div>;
}
