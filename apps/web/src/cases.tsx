import { lazy, Suspense, useEffect, useState } from "react";
import { api, show } from "./api";
import { Chip } from "./views";

const Graph = lazy(() => import("./charts").then(module => ({ default: module.Graph })));
const cases = {
  company: {
    title: "宁德时代", subtitle: "300750.SZ · 中国公司基本面", report: "CATL",
    question: "销量增长如何传到毛利和经营现金流？",
    sections: [
      ["annual", "年度财务", 0], ["quarter", "同期财务", 3], ["segments", "业务结构", 1],
      ["regions", "区域结构", 1], ["production", "产销与库存", 0], ["cash_components", "现金流", 1],
      ["working", "营运资本", 1], ["peers", "同业原始披露", 0],
    ],
    gap: "单位收入为业务口径代理。短期现金流变化还需要账龄、回款和付款计划验证。",
  },
  industry: {
    title: "中国动力电池", subtitle: "中国境内 · 新能源汽车动力电池", report: "China-Power-Battery",
    question: "装车需求增量来自车辆数、路线结构还是单车电量？",
    sections: [
      ["install", "年度装车", 0], ["chemistry", "分路线装车", 1], ["chemistry_shares", "路线份额", 0],
      ["share", "2025 厂商排名", 0], ["battery_flows", "产销与出口", 0], ["vehicle_intensity", "单车带电量", 0],
      ["materials", "上游原料与供给", 0], ["auto", "整车终端需求", 0],
    ],
    gap: "销量、出口和国内装车使用各自边界。车型级历史配对仍待补齐，完整历史量效归因留待验证。",
  },
} as const;
export type CaseKind = keyof typeof cases;

interface DataTable {
  source: string;
  locator: string;
  columns: string[];
  units: string[];
  rows: (string | number | null)[][];
  row_sources?: Record<string, string>;
  column_sources?: Record<string, string>;
}
interface Ledger {
  as_of: string;
  tables: Record<string, DataTable>;
  sources: Record<string, [title: string, date: string, origin: string, note: string]>;
}

export function ResearchCase({ kind }: { kind: CaseKind }) {
  const spec = cases[kind];
  const [ledger, setLedger] = useState<Ledger | null>(null);
  const [error, setError] = useState("");
  const [section, setSection] = useState<string>(spec.sections[0][0]);
  const [metric, setMetric] = useState<number>(spec.sections[0][2]);
  const [selected, setSelected] = useState<{ row: number; column: number } | null>(null);
  useEffect(() => {
    let active = true;
    void api<Ledger>("/library/source-ledger.json").then(value => { if (active) setLedger(value); })
      .catch(reason => { if (active) setError(String(reason.message)); });
    return () => { active = false; };
  }, []);
  const table = ledger?.tables[section];
  const key = selected && table ? table.column_sources?.[selected.column] ?? table.row_sources?.[selected.row] ?? table.source : null;
  const source = key ? ledger?.sources[key] : null;
  const stack = section === "chemistry_shares";
  const points = table && !["peers", "materials"].includes(section) ? table.rows.map(row => ({
    label: String(row[0]), value: typeof row[metric + 1] === "number" ? String(row[metric + 1]) : null,
  })) : [];
  return <>
    <header className="project-head"><div className="eyebrow">{spec.subtitle}</div>
      <div className="line-between"><h1>{spec.title}</h1><Chip tone="good">已验收公开资料</Chip></div><p>{spec.question}</p>
    </header>
    <div className="workspace-grid"><aside className="sidebar"><nav className="tabs" aria-label="案例导航">
      {spec.sections.map(([name, label, defaultMetric]) => <button key={name} aria-current={section === name ? "page" : undefined}
        onClick={() => { setSection(name); setMetric(defaultMetric); setSelected(null); }}>{label}</button>)}</nav></aside>
      <div className="stack">
        <section className="panel"><div className="line-between"><h2>{spec.sections.find(item => item[0] === section)?.[1]}</h2>
          <a href={`/api/library/${spec.report}.pdf`} target="_blank" rel="noreferrer">完整研报 ↗</a></div>
          {error && <p role="alert" className="feedback error">{error}</p>}
          {!ledger && !error && <p role="status" className="muted">载入已核验底稿…</p>}
          {table && ledger && <>
            <div className="line-between section-top"><span className="muted">研究截止 {ledger.as_of} · 披露值</span>
              {points.length > 0 && !stack && <select className="select-compact" aria-label="图表指标" value={metric}
                onChange={event => { setMetric(Number(event.target.value)); setSelected(null); }}>
                {table.columns.map((column, index) => <option key={column} value={index}>{column}</option>)}</select>}</div>
            {points.length > 0 && <Suspense fallback={<p>载入图表…</p>}>
              <Graph title={table.columns[metric]} name={stack ? table.columns[0] : undefined} unit={table.units[metric]}
                points={points} stacked={stack} line={["annual", "install"].includes(section)}
                alternate={stack ? { name: table.columns[1], values: table.rows.map(row => row[2] == null ? null : String(row[2])) } : undefined}
                onPoint={(index, series) => setSelected({ row: index, column: stack ? series : metric })} />
            </Suspense>}
            {stack && <p className="muted">使用原表披露份额。其他路线和舍入差额保留，显示的两类合计可能小于 100%。</p>}
            <div className="table-scroll"><table className="research-table">
              <thead><tr><th>统计对象</th>{table.columns.map((column, index) => <th key={column}>{column} · {table.units[index]}</th>)}</tr></thead>
              <tbody>{table.rows.map((row, index) => <tr key={String(row[0])}><th>{row[0]}</th>
                {row.slice(1).map((value, column) => <td key={column}>
                  {value == null ? <span className="muted">无披露值</span> : <button className="text-button"
                    onClick={() => setSelected({ row: index, column })}>{typeof value === "number" ? value.toLocaleString("zh-HK", { maximumFractionDigits: 6 }) : value}</button>}
                </td>)}</tr>)}</tbody></table></div>
            {selected && source && <aside className="evidence-shelf" aria-label="案例证据">
              <div className="line-between"><h3>{source[0]}</h3><button className="text-button" onClick={() => setSelected(null)}>收起</button></div>
              <p>{show(table.rows[selected.row][0])} · {table.columns[selected.column]} · {show(table.rows[selected.row][selected.column + 1])} {table.units[selected.column]}</p>
              <p className="muted">披露日期 {source[1]} · {table.locator}</p><p>{source[3]}</p>
              <a href={source[2]} target="_blank" rel="noreferrer">打开发布来源 ↗</a>
            </aside>}
            <div className="actions"><a href="/api/library/source-ledger.csv">已核验的完整底稿 CSV ↓</a></div>
          </>}
        </section>
        <section className="panel"><h2>研究边界</h2><p>{spec.gap}</p></section>
      </div>
    </div>
  </>;
}
