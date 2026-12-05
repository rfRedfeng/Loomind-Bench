// Thin typed wrapper over the Loomind REST API.
// Every call goes through `request()` so auth failures and JSON errors are
// handled in one place instead of at every call site.

export type Project = {
  slug: string;
  name: string;
  kind?: string;
  status: string;
  status_code?: string;
  is_main?: boolean;
  domain?: string;
  visibility?: string;
  deadline?: string;
  what?: string;
  doing?: string;
  next?: string;
  days_left?: number;
  child_count?: number;
  parent?: string | null;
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

const TOKEN_KEY = "loomind_write_token";

export function getToken(): string {
  return localStorage.getItem(TOKEN_KEY) || "";
}

export function setToken(t: string) {
  if (t) localStorage.setItem(TOKEN_KEY, t);
  else localStorage.removeItem(TOKEN_KEY);
}

class ApiError extends Error {
  status: number;
  constructor(status: number, message: string) {
    super(message);
    this.status = status;
  }
}

export async function request<T>(path: string, init: RequestInit = {}): Promise<T> {
  const headers = new Headers(init.headers);
  headers.set("Accept", "application/json");
  if (init.body) headers.set("Content-Type", "application/json");
  const token = getToken();
  if (token) headers.set("Authorization", `Bearer ${token}`);

  const res = await fetch(path, { ...init, headers, credentials: "same-origin" });

  if (res.status === 401 || res.status === 403) {
    throw new ApiError(res.status, "需要访问令牌（read_token 只能看，write_token 能改）");
  }
  if (!res.ok) {
    let detail = res.statusText;
    try {
      const body = await res.json();
      detail = body.detail || body.error || detail;
    } catch { /* body was not JSON */ }
    throw new ApiError(res.status, detail);
  }
  if (res.status === 204) return undefined as T;
  return (await res.json()) as T;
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
