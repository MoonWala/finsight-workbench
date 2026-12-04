export type DataKind = "test" | "real";
export type Json = Record<string, unknown>;

export interface Project {
  id: string;
  title: string;
  objective: string;
  scope: "company" | "industry" | "thematic";
  mode: string;
  data_kind: DataKind;
  created_at: string;
  review: Record<string, boolean>;
}

export interface Gate {
  id: string;
  title: string;
  detail: string;
}

export interface Info {
  workflow: { version: string; steps: Gate[] };
  sample_request: string;
  pdf_enabled: boolean;
  references: { id: string; title: string; length: string; available: boolean }[];
}

export interface Source {
  id: string;
  pointer: string;
  reference: Json;
}

export interface RunSummary {
  run_id: string;
  status: string;
  plan: { target: string; as_of: string; tasks: string[] };
  audit: { status: string; checks: { numerical_claims: number; claims_with_evidence: number; needs_review: number } };
}

export interface Run extends RunSummary {
  results: Record<string, Json>;
  missing: Record<string, { status: string; message: string }>;
  evidence: Source[];
  trace: Json[];
  tool_calls: Json[];
  model_calls: Json[];
  model_cost: Json;
}

export interface Revision {
  id: string;
  run_id: string;
  status: string;
  created_at: string;
}

export interface Workspace {
  project: Project;
  snapshots: (Json & { snapshot_id: string })[];
  documents: Json[];
  runs: RunSummary[];
  reports: Revision[];
  follow_ups: Record<string, FollowUp>;
}

export interface FollowUp {
  event_id: string;
  state: "new" | "investigating" | "monitoring" | "closed";
  notes: string;
  updated_at: string;
  history: Omit<FollowUp, "history">[];
}

export interface Note {
  kind: string;
  text: string;
  claim_ids: string[];
}

export interface Claim {
  id: string;
  type: string;
  metric: string | null;
  exact_value: string | null;
  unit: string | null;
  period_end: string | null;
  year: number | null;
  calculation: string;
  evidence_ids: string[];
  assurance: string;
}

export interface ChartSpec {
  id: string;
  title: string;
  kind: "bar";
  as_of: string;
  data_kind: DataKind;
  unit: string;
  calculation: string;
  points: { claim_id: string; label: string; displayed_value: string; value_type: string }[];
}

export interface Report {
  verification: Json;
  audit: Json & { status: string };
  evidence: { claims: Claim[]; evidence: Source[] };
  charts: ChartSpec[];
  commentary: { notes: Note[] };
  pdf: boolean;
  files: string[];
}

export const kindLabel = { real: "真实数据", test: "合成样本" };
export const scopeLabel = { company: "公司研究", industry: "行业研究", thematic: "专题研究" };
export const labels: Record<string, string> = {
  COMPLETED: "已完成", PARTIAL_SUCCESS: "部分完成", DATA_INSUFFICIENT: "数据不足",
  WAITING_FOR_USER: "待补输入", PERMISSION_REQUIRED: "需数据权限", FAILED: "失败", CANCELLED: "已取消",
  pass: "审计通过", blocked: "审计阻断", review_required: "待复核", needs_review: "待复核",
  company: "公司分析", industry: "行业框架", peers: "同业比较", market: "市场规模",
  concentration: "竞争格局", supply: "供需", documents: "文档证据", attribution: "利润归因",
  anomalies: "异常筛查", forecast: "预测", backtest: "样本外检验", valuation: "估值",
  quick: "快速", standard: "标准", deep: "深度", thematic: "专项", data: "导入分析", monitor: "监测",
  CREATED: "建立任务", PLANNING: "生成计划", COLLECTING_DATA: "取数", VALIDATING_DATA: "质检",
  ANALYZING: "分析", DETECTING_ANOMALIES: "异常筛查", VERIFYING_HYPOTHESES: "核验假设",
  FORECASTING: "预测模型", DRAFTING_REPORT: "准备结论", AUDITING: "证据审计",
};

export const show = (value: unknown): string => value == null ? "—" : typeof value === "object"
  ? JSON.stringify(value) : String(value);
export const pretty = (value: unknown) => JSON.stringify(value, null, 2);

function errorLabel(detail: unknown): string {
  if (Array.isArray(detail)) return detail.map(item => typeof item === "string" ? item :
    `${item.loc?.join(".") ?? ""} ${item.msg ?? show(item)}`).join("；");
  return show(detail);
}

export async function api<T>(path: string, init?: RequestInit): Promise<T> {
  const response = await fetch(`/api${path}`, init);
  const result = await response.json();
  if (!response.ok) throw Error(errorLabel(result.detail ?? result));
  return result as T;
}

export const json = (body: unknown, method = "POST"): RequestInit => ({
  method, body: JSON.stringify(body), headers: { "Content-Type": "application/json" },
});

export function time(value: string) {
  return new Date(value).toLocaleString("sv-SE", { hour12: false });
}
