import { useCallback, useEffect, useState } from "react";
import { createRoot } from "react-dom/client";
import { api, json, kindLabel, labels, pretty, scopeLabel } from "./api";
import type { Info, Json, Project, Report, Revision, Run, Workspace } from "./api";
import { Chip, Dashboard, DataCenter, Overview } from "./views";
import type { Work } from "./views";
import { Planner, Reports, Results } from "./studio";
import { ResearchCase } from "./cases";
import type { CaseKind } from "./cases";
import "./styles.css";

const tabs = [
  ["overview", "项目总览"], ["data", "数据中心"], ["plan", "研究计划"], ["runs", "运行结果"], ["reports", "报告中心"],
] as const;
type Tab = typeof tabs[number][0];

function useWork() {
  const [working, busy] = useState(false);
  const [error, problem] = useState("");
  const [message, success] = useState("");
  const work: Work = useCallback(async (operation, notice) => {
    busy(true); problem(""); success("");
    try { await operation(); if (notice) success(notice); }
    catch (error) { problem(error instanceof Error ? error.message : String(error)); }
    finally { busy(false); }
  }, []);
  return { work, working, error, message };
}

function Feedback({ working, error, message }: { working: boolean; error: string; message: string }) {
  return <>
    {working && <div role="status" className="feedback">正在处理，请稍候…</div>}
    {error && <div role="alert" className="feedback error">{error}</div>}
    {message && <div role="status" className="feedback success">{message}</div>}
  </>;
}

function WorkArea({ id, info }: { id: string; info: Info }) {
  const { work, working, error, message } = useWork();
  const [state, setState] = useState<Workspace | null>(null);
  const [tab, setTab] = useState<Tab>("overview");
  const [text, setText] = useState("");
  const [plan, setPlan] = useState("");
  const [current, setCurrent] = useState<Run | null>(null);
  const [savedPlan, setSavedPlan] = useState<Json | null>(null);
  const [selected, setSelected] = useState<{ id: string; report: Report } | null>(null);
  const path = `/projects/${id}`;
  const refresh = useCallback(async () => setState(await api<Workspace>(path)), [path]);
  useEffect(() => { void work(refresh); }, [work, refresh]);

  async function loadRun(id: string) {
    const result = await api<{ archive: Run; plan: Json }>(`${path}/runs/${id}`);
    setCurrent(result.archive); setSavedPlan(result.plan); setSelected(null);
  }

  function openRun(id: string) {
    void work(async () => { await loadRun(id); setTab("runs"); });
  }

  async function openReport(runId: string, revision: string) {
    if (current?.run_id !== runId) await loadRun(runId);
    const report = await api<Report>(`${path}/runs/${runId}/reports/${revision}`);
    setSelected({ id: revision, report });
    setTab("reports");
  }

  if (!state) return <Feedback working={working} error={error} message={message} />;
  const { project } = state;
  function updateReview(step: string, checked: boolean) {
    setState(previous => previous && { ...previous, project: { ...project, review: { ...project.review, [step]: checked } } });
    void work(async () => {
      try {
        const confirmed = await api<Project>(`${path}/review`, json({ [step]: checked }, "PUT"));
        setState(previous => previous && { ...previous, project: confirmed });
      } catch (error) {
        setState(previous => previous && { ...previous, project });
        throw error;
      }
    });
  }
  return <>
    <header className="project-head">
      <div className="eyebrow">{scopeLabel[project.scope]} <span> / </span>{labels[project.mode]}</div>
      <div className="line-between"><h1>{project.title}</h1><Chip tone={project.data_kind === "test" ? "warn" : "good"}>{kindLabel[project.data_kind]}</Chip></div>
      <p>{project.objective}</p>
    </header>
    <div className="workspace-grid"><aside className="sidebar">
      <nav className="tabs" aria-label="项目导航">
        {tabs.map(([key, title]) => <button key={key} aria-current={key === tab ? "page" : undefined} onClick={() => setTab(key)}>{title}</button>)}
      </nav>
      <dl className="sidebar-facts">
        <div><dt>数据环境</dt><dd>{kindLabel[project.data_kind]}</dd></div>
        <div><dt>最近研究截止日</dt><dd>{state.runs[0]?.plan.as_of ?? "待运行"}</dd></div>
        <div><dt>已保存版本</dt><dd>{state.reports.length} 份</dd></div>
      </dl>
    </aside><div className="workspace-content">
    <Feedback working={working} error={error} message={message} />
    {tab === "overview" && <Dashboard state={state} info={info} updateReview={updateReview} working={working} go={setTab} openRun={openRun} />}
    {tab === "data" && <DataCenter state={state} work={work} refresh={refresh} working={working} />}
    {tab === "plan" && <Planner project={project} info={info} text={text} setText={setText} plan={plan} setPlan={setPlan} working={working} work={work}
      onRun={async input => {
        const run = await api<Run>(`${path}/runs`, json(input));
        await loadRun(run.run_id); await refresh(); setTab("runs");
      }} />}
    {tab === "runs" && <Results runs={state.runs} current={current} path={path} open={openRun}
      followUps={state.follow_ups} work={work} working={working} refresh={refresh}
      reuse={() => { setPlan(pretty(savedPlan)); setTab("plan"); }} goReport={() => setTab("reports")} />}
    {tab === "reports" && <Reports key={`${current?.run_id ?? ""}/${selected?.id ?? ""}`} revisions={state.reports}
      scope={project.scope} info={info} current={current} selected={selected} projectPath={path} working={working} work={work}
      choose={revision => void work(() => openReport(revision.run_id, revision.id))}
      onGenerated={async id => { if (current) { await openReport(current.run_id, id); await refresh(); } }} />}
    </div></div>
  </>;
}

function activeProject() {
  return /^#project-([0-9a-f]{32})$/.exec(location.hash)?.[1] ?? null;
}

function activeCase(): CaseKind | null {
  if (location.hash === "#company-research") return "company";
  if (location.hash === "#industry-research") return "industry";
  return null;
}

function App() {
  const [info, setInfo] = useState<Info | null>(null);
  const [projects, setProjects] = useState<Project[]>([]);
  const [selected, setSelected] = useState(activeProject);
  const [research, setResearch] = useState(activeCase);
  const { work, working, error, message } = useWork();
  const showProject = (id: string | null) => {
    location.hash = id ? `project-${id}` : "";
    setSelected(id);
    setResearch(null);
    window.scrollTo(0, 0);
  };
  useEffect(() => {
    const update = () => {
      setSelected(activeProject());
      setResearch(activeCase());
      if (activeCase() || activeProject()) window.scrollTo(0, 0);
    };
    window.addEventListener("hashchange", update);
    return () => window.removeEventListener("hashchange", update);
  }, []);
  useEffect(() => {
    void work(async () => {
      const [metadata, items] = await Promise.all([api<Info>("/info"), api<Project[]>("/projects")]);
      setInfo(metadata); setProjects(items);
    });
  }, [work]);

  return <>
    <div className="top"><div className="top-inner">
      <button className="brand" onClick={() => showProject(null)} aria-label="FinSight 项目主页">
        <span className="monogram" aria-hidden="true">F</span><span>FinSight</span>
      </button>
      <nav className="top-right" aria-label="工作台导航">
        {(selected || research) && <button onClick={() => showProject(null)}>项目列表</button>}
        {info?.references.every(item => item.available) && <><a href="#company-research">公司案例</a><a href="#industry-research">行业案例</a></>}
        <span className="local"><i /> 本地工作空间</span>
      </nav>
    </div></div>
    <main className="shell">
      <Feedback working={working} error={error} message={message} />
      {info && (research ? <ResearchCase key={research} kind={research} /> : selected ? <WorkArea key={selected} id={selected} info={info} /> :
        <Overview projects={projects} info={info} disabled={working} select={showProject} create={values => void work(async () => {
          const item = await api<Project>("/projects", json(values));
          setProjects(current => [item, ...current]); showProject(item.id);
        })} />)}
    </main>
    <footer className="shell footer"><span>FinSight</span><span>本地投研工作台</span></footer>
  </>;
}

createRoot(document.getElementById("root")!).render(<App />);
