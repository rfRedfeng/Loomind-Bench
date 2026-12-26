// Thin typed wrapper over the Loomind REST API.
// Every call goes through `request()` so auth failures and JSON errors are
// handled in one place instead of at every call site.

export type ProjectBlockItem = {
  name: string;
  status?: string;
  note?: string;
  evidence?: string;
  group?: string;
};

export type ProjectBlock = {
  kind?: string;
  body?: string;
  items?: ProjectBlockItem[];
};

export type ProjectIssue = {
  title: string;
  status?: string;
  detail?: string;
  evidence?: string;
};

export type ProjectResource = {
  name: string;
  kind?: string;
  path?: string;
};

export type Project = {
  slug: string;
  name: string;
  kind?: string;
  path?: string;
  status: string;
  status_code?: string;
  is_main?: boolean;
  domain?: string;
  visibility?: string;
  deadline?: string;
  what?: string;
  doing?: string;
  next?: string;
  note?: string;
  days_left?: number;
  child_count?: number;
  parent?: string | null;
  detail_type?: string;
  goal?: string;
  brief?: string;
  brief_refs?: string[];
  focus?: { title?: string; detail?: string } | null;
  blocks?: Record<string, ProjectBlock>;
  issues?: ProjectIssue[];
  resources?: ProjectResource[];
  progress?: { date: string; text: string }[];
  updated_at?: string;
  extra?: Record<string, unknown>;
};

export type Decision = {
  slug?: string;
  project?: string;
  project_name?: string;
  question: string;
  options?: string[];
  blocking?: boolean;
  created_at?: string;
};

export type Status = {
  focus: Project | null;
  available: Project[];
  claimed: { slug: string; by?: string; expires_in_min?: number; project_name?: string }[];
  /** Open questions awaiting a human decision (server calls this `blocked`). */
  blocked: Decision[];
  recent: TimelineItem[];
  generated_at?: string;
};

export type TimelineItem = {
  source: string;
  slug?: string;
  project_name?: string;
  kind: string;
  actor?: string;
  summary: string;
  detail?: string;
  hash?: string;
  date: string;
  at?: string;
};

export type Idea = {
  slug: string;
  title: string;
  type?: string;
  stage?: string;
  summary?: string;
  body?: string;
  updated_at?: string;
  project_slug?: string;
};

export type CalendarMonth = {
  year: number;
  month: number;
  label: string;
  weeks: string[];
  cells: { out?: boolean; day?: number; today?: boolean; past?: boolean;
           events?: { kind: string; label: string }[] }[];
};

export type UsageSource = {
  key: string; name?: string; host?: string;
  tokens?: number; input?: number; output?: number; cache?: number; cost?: number;
  days?: number; last_day?: string;
};

export type UsagePayload = {
  generated?: string;
  sources?: UsageSource[];
  days?: Record<string, number>;
  day_cost?: Record<string, number>;
  totals?: { tokens?: number; input?: number; output?: number; cache?: number; cost?: number };
  models?: Record<string, unknown>;
};

export type Connection = {
  plugin_id: string;
  name?: string;
  status: string;
  data_at?: string;
  heartbeat_at?: string;
  failure_streak?: number;
  reason?: string;
  reason_code?: string;
  sources?: string[];
};

export type CustomPage = {
  id: string;
  label: string;
  route: string;
  data: unknown;
};

class ApiError extends Error {
  status: number;
  constructor(status: number, message: string) {
    super(message);
    this.status = status;
  }
}

const MUTATING = new Set(["POST", "PUT", "PATCH", "DELETE"]);

function authMessage(status: number, detail: string): string {
  if (/csrf/i.test(detail)) return "安全校验未通过（CSRF）：请刷新页面后重试";
  if (status === 401) return detail === "Unauthorized" ? "需要用户令牌登录" : detail;
  if (/write token/i.test(detail)) return "当前会话没有修改权限";
  return detail || "没有权限执行这个操作";
}

export async function request<T>(path: string, init: RequestInit = {}): Promise<T> {
  const method = (init.method || "GET").toUpperCase();
  const headers = new Headers(init.headers);
  headers.set("Accept", "application/json");
  if (init.body) headers.set("Content-Type", "application/json");
  // Browser mutations use the existing same-origin CSRF check.
  if (MUTATING.has(method)) headers.set("X-Loomind-CSRF", "1");

  const res = await fetch(path, { ...init, headers, credentials: "same-origin" });
  if (res.status === 204) return undefined as T;
  if (res.ok) return (await res.json()) as T;

  let detail = res.statusText;
  try {
    const body = await res.json();
    const reasons:Record<string,string> = {task_claimed:'项目中有执行中的任务，暂时无法独占跟进。可使用跟踪。',already_claimed:'项目已被认领，请刷新查看当前跟进人。',blocked:'有阻塞决定待处理。',subproject:'请在父项目认领，子项目可使用跟踪。',paused:'项目已搁置，请恢复后再跟进。',unknown_status:'当前项目状态不允许跟进。'};
    const value = body?.detail ?? reasons[body?.reason] ?? body?.message ?? body?.error ?? body?.reason;
    if (typeof value === "string" && value) detail = value;
    else if (Array.isArray(value)) {
      // Request validation errors arrive as a list of {loc, msg, type}.
      detail = value.map((p: { message?: string; msg?: string }) => p.message || p.msg || JSON.stringify(p)).join("；");
    } else if (value && typeof value === "object") detail = value.message || JSON.stringify(value);
  } catch { /* body was not JSON */ }
  throw new ApiError(res.status, res.status === 401 || res.status === 403 ? authMessage(res.status, detail) : detail);
}

const get = <T>(p: string) => request<T>(p);
const post = <T>(p: string, body: unknown) =>
  request<T>(p, { method: "POST", body: JSON.stringify(body) });

export const api = {
  status:        () => get<Status>("/api/v1/status"),
  timeline:      (days = 14) => get<{ items: TimelineItem[] }>(`/api/v1/timeline?days=${days}`),
  connections:   () => get<{ plugins: Connection[] }>("/api/v1/connections"),
  projects:      () => get<{ projects: Project[] }>("/api/v1/projects"),
  project:       (slug: string) => get<Record<string, unknown>>(`/api/v1/projects/${encodeURIComponent(slug)}`),
  ideas:         () => get<{ ideas: Idea[] }>("/api/v1/ideas"),
  calendar:      () => get<{ months: CalendarMonth[] }>("/api/v1/calendar"),
  usage:         () => get<UsagePayload>("/api/v1/usage"),
  pages:         () => get<{ pages: import('./page-system/types').PageEntry[] }>("/api/v1/pages"),
  customPage:    (id: string) => get<CustomPage>(`/api/v1/pages/${encodeURIComponent(id)}`),

  claim:    (slug: string, note = "", by = "web") =>
    post("/api/v1/claim", { slug, note, by }),
  release:  (slug: string, by = "web") =>
    post("/api/v1/release", { slug, by }),
  progress: (slug: string, text: string, next?: string, by = "web", release = false) =>
    post("/api/v1/progress", { slug, text, next, by, release }),
  idea:     (payload: { title: string; type?: string; stage?: string; body?: string; project?: string }) =>
    post("/api/v1/ideas", payload),
  decision: (payload: { question: string; options?: string[]; project?: string; blocking?: boolean }) =>
    post("/api/v1/decisions", payload),
};

export { ApiError };
