import { request } from '../api';

export type R6DisplayState = 'open' | 'claimed' | 'working' | 'unknown' | 'submitted' | 'accepted';

export type R6Timing = {
  claimed_elapsed_seconds: number;
  claimed_display?: string;
  active_seconds: number;
  active_display: string;
  waiting_human_seconds: number;
  waiting_dependency_seconds: number;
  paused_seconds: number;
  offline_seconds: number;
  liveness: string;
  display_state?: R6DisplayState;
  state_reason?: string;
  heartbeat_enabled: boolean;
  last_heartbeat_at?: string;
  last_report_at: string;
  last_report_ago_seconds: number;
  lease_remaining_seconds: number;
};

export type R6Run = {
  run_id: string;
  project_slug: string;
  project_name?: string;
  workflow_id: string;
  workflow_title?: string;
  source_ref?: Record<string, unknown>;
  task_id: string;
  task_title?: string;
  workflow_revision: number;
  principal_id: string;
  instance_id: string;
  actor_label: string;
  lease_epoch: number;
  status: string;
  liveness: string;
  display_state?: R6DisplayState;
  state_reason?: string;
  goal: string;
  current_action: string;
  next_step: string;
  basis_ref: Record<string, unknown>;
  eta: string;
  due?: string;
  writes: string[];
  reads: string[];
  read_only: boolean;
  started_at: string;
  expires_at: number;
  ended_at: string;
  input_changed: boolean;
  input_changed_reason: string;
  recovery_note: string;
  timing: R6Timing;
};

export type R6TaskCard = {
  can_remove?: boolean;
  project_slug: string;
  project_name: string;
  workflow_id: string;
  workflow_title?: string;
  task_id: string;
  title: string;
  status: string;
  ui_state: string;
  outputs?: string[];
  display_state?: R6DisplayState;
  state_reason?: string;
  unread_feedback_count?: number;
  writes: string[];
  reads: string[];
  read_only: boolean;
  due: string;
  original_due: string;
  acceptance: string;
  source_ref: Record<string, unknown>;
  inputs: Array<{ project?: string; artifact_id?: string; version?: string; relation_id?: string }>;
  needs_recheck: boolean;
  recheck_reason: string;
  preflight: {
    change_seq?: number;
    state: string;
    reason?: string;
    held_by_task?: string;
    held_by?: string;
    held_project?: string;
    held_workflow?: string;
    scope?: string;
    missing?: string[];
    from?: string | string[];
    prerequisites?: (Omit<R6Edge, 'to'> & { met: boolean; missing: string[] })[];
  };
  active_run: R6Run | null;
};

export type R6Edge = {
  from: string;
  to: string;
  requires: string;
  outputs: string[];
};

export type R6Workflow = {
  can_cleanup?: boolean;
  project_slug: string;
  project_name: string;
  workflow_id: string;
  title: string;
  revision: number;
  direction: string;
  tasks: R6TaskCard[];
  edges: R6Edge[];
  mermaid: string;
};

export type R6Conflict = {
  project_slug: string;
  workflow_id: string;
  task_id: string;
  task_title: string;
  scope: string;
  held_by_task: string;
  held_by: string;
  reason: string;
};

export type R6Handoff = {
  handoff_id: string;
  source_project: string;
  source_project_name: string;
  source_workflow: string;
  source_task: string;
  source_version: string;
  target_project: string;
  target_workflow: string;
  target_task: string;
  summary: string;
  inputs: Array<{ key?: string; artifact_id?: string; version?: string; ref?: unknown }>;
  limitations: string;
  status: string;
  created_at: string;
};

export type R6Draft = {
  can_approve?: boolean;
  draft_id: string;
  project_slug: string;
  project_name: string;
  workflow_id: string;
  base_revision: number;
  status: string;
  incomplete_fields: Record<string, string[]>;
  conflicts: Array<{ tasks: string[]; kind: string; scope: string }>;
  warnings: Array<{ code: string; message: string }>;
  diff: {
    architecture_changed?: boolean;
    added_tasks: string[];
    changed_tasks: string[];
    removed_tasks: string[];
    added_edges: string[];
    removed_edges: string[];
    affected_downstream: string[];
    impacted_runs: string[];
    preserved_runs: string[];
  };
  proposed_by: string;
  created_at: string;
};

export type R6Event = {
  seq: number;
  project_slug: string;
  project_name: string;
  workflow_id: string;
  task_id: string;
  kind: string;
  actor_label: string;
  actor_instance: string;
  summary: string;
  created_at: string;
};

export type R6McpInfo = {
  ok: boolean;
  endpoint_path: string;
  auth_required: boolean;
  oauth_enabled?: boolean;
  active_agent_count: number;
  recent_events: R6Event[];
  tools: Array<{ name: string; summary: string }>;
};

export type R6Collaboration = {
  project_claims?: Array<{ project_slug: string; project_name: string; held_by: string; expires_at: number }>;
  ok: boolean;
  snapshot_at: string;
  auth_version: string;
  state_counts?: Partial<Record<R6DisplayState, number>>;
  active_runs: R6Run[];
  workflows: R6Workflow[];
  tasks: R6TaskCard[];
  conflicts: R6Conflict[];
  handoffs: R6Handoff[];
  drafts: R6Draft[];
  recent_events?: R6Event[];
  can_approve: boolean;
  projects: Array<{ slug: string; name: string }>;
};

export type R6TaskDetail = {
  viewer_id: string;
  can_work: boolean;
  can_accept?: boolean;
  ok: boolean;
  project_slug: string;
  project_name: string;
  workflow_id: string;
  workflow_title: string;
  workflow_revision: number;
  task: R6TaskCard & { description?: string; outputs?: string[] };
  preflight: R6TaskCard['preflight'];
  design?: { components: ArchitectureComponent[]; requirements: { id: string; title: string; text: string; feature_id: string }[] };
  runs: R6Run[];
  messages: Array<{
    message_id: string;
    from_task: string;
    to_task: string;
    kind: string;
    body: string;
    sender_label: string;
    expected_action: string;
    status: string;
    created_at: string;
  }>;
  submissions: Array<{
    submission_id: string;
    downloads?: Array<{
      artifact_id: string;
      version: string;
      filename: string;
      size_bytes: number;
      mime: string;
      sha256: string;
    }>;
    summary: string;
    verification_status: string;
    verification_evidence: string;
    accepted_status: string;
    acceptance_note: string;
    outputs: Record<string, unknown>;
    untested: string[];
    risks: string[];
    created_at: string;
  }>;
  events: Array<{
    detail?: {occurred_at?:string; source?:string; registered_by?:string; changed_by?:string; executor?:string; expected_action?:string};
    seq: number;
    kind: string;
    actor_label: string;
    summary: string;
    created_at: string;
  }>;
  can_approve: boolean;
};

export type ArchitectureComponent = {
  id: string; title: string; layer: string; description: string; tasks: string[];
};
export type ArchitectureLink = { from: string; to: string; label: string };
export type ArchitectureFeature = {
  id: string; title: string; requirements: { id: string; text: string; tasks: string[] }[];
};
export type ArchitectureSource = {
  workflow_id: string; title: string; revision: number;
  architecture: null | {
    components: ArchitectureComponent[];
    links: ArchitectureLink[];
    features: ArchitectureFeature[];
  };
};
export type R6ProjectPanel = {
  architecture_sources?: ArchitectureSource[];
  ok: boolean;
  project_slug: string;
  tasks: R6TaskCard[];
  conflicts: R6Conflict[];
  handoffs: R6Handoff[];
  drafts: R6Draft[];
  reuse_links: Array<{
    relation_id: string;
    source_project: string;
    source_artifact_id: string;
    source_version: string;
    target_project: string;
    target_task: string;
    other_project: string;
    other_project_name: string;
    direction: string;
    rationale: string;
    limitations: string;
    verification: string;
    status: string;
  }>;
  capabilities: Array<{
    id: string;
    name: string;
    summary: string;
    artifact_id: string;
    artifact_version: string;
    tags: string[];
  }>;
};

export type R6ScheduleItem = {
  id: string;
  project_slug: string;
  project_name: string;
  workflow_id: string;
  task_id: string;
  title: string;
  kind: 'delivery' | 'verification' | 'review' | 'handoff' | 'task' | 'personal' | 'deadline' | string;
  source_kind?: string;
  target_route?: string;
  editable?: boolean;
  note?: string;
  status?: string;
  due: string;
  original_due: string;
  date: string;
  time: string;
  state: string;
  actor: string;
  at_risk: boolean;
  slipped: boolean;
};

export type R6Schedule = {
  ok: boolean;
  timezone: string;
  today: string;
  schedule_revision?: number;
  items: R6ScheduleItem[];
  unscheduled: R6ScheduleItem[];
};

const CSRF_HEADERS = { 'X-Loomind-CSRF': '1' };

export const r6Api = {
  workflowInput: (slug: string, workflow: string, revision: number) =>
    request<{graph: Record<string, unknown>}>(`/api/v1/r6/workflows/${encodeURIComponent(slug)}/${encodeURIComponent(workflow)}?revision=${revision}`),
  previewWorkflow: <T,>(slug: string, graph: unknown, changes?: unknown[]) =>
    request<T>(`/api/v1/r6/workflows/${encodeURIComponent(slug)}/preview`, {
      method: 'POST', headers: CSRF_HEADERS, body: JSON.stringify({ graph, changes }),
    }),
  collaboration: (projectSlug = '') =>
    request<R6Collaboration>(`/api/v1/r6/collaboration${projectSlug ? `?project_slug=${encodeURIComponent(projectSlug)}` : ''}`),
  mcpInfo: () =>
    request<R6McpInfo>('/api/v1/r6/mcp-info'),
  taskDetail: (projectSlug: string, taskId: string, workflowId = '') =>
    request<R6TaskDetail>(`/api/v1/r6/tasks/${encodeURIComponent(projectSlug)}/${encodeURIComponent(taskId)}${workflowId ? `?workflow_id=${encodeURIComponent(workflowId)}` : ''}`),
  projectPanel: (projectSlug: string) =>
    request<R6ProjectPanel>(`/api/v1/r6/projects/${encodeURIComponent(projectSlug)}/panel`),
  schedule: (timezone = 'Asia/Shanghai') =>
    request<R6Schedule>(`/api/v1/r6/schedule?timezone=${encodeURIComponent(timezone)}`),
  sendMessage: (projectSlug: string, taskId: string, body: { workflow_id?: string; from_task?: string; kind?: string; body: string; expected_action?: string }) =>
    request(`/api/v1/r6/tasks/${encodeURIComponent(projectSlug)}/${encodeURIComponent(taskId)}/messages`, {
      method: 'POST', headers: CSRF_HEADERS, body: JSON.stringify(body),
    }),
  patchWorkflow: (projectSlug: string, workflowId: string, body: { expected_revision: number; changes: unknown[]; auto_approve?: boolean; review_note?: string; request_id?: string }) =>
    request(`/api/v1/r6/workflows/${encodeURIComponent(projectSlug)}/${encodeURIComponent(workflowId)}/patch`, {
      method: 'POST', headers: CSRF_HEADERS, body: JSON.stringify(body),
    }),
  approveDraft: (draftId: string, note = '') =>
    request(`/api/v1/r6/drafts/${encodeURIComponent(draftId)}/approve`, {
      method: 'POST', headers: CSRF_HEADERS, body: JSON.stringify({ note }),
    }),
  rejectDraft: (draftId: string, note = '') =>
    request(`/api/v1/r6/drafts/${encodeURIComponent(draftId)}/reject`, {
      method: 'POST', headers: CSRF_HEADERS, body: JSON.stringify({ note }),
    }),
  verifySubmission: (submissionId: string, evidence: string) =>
    request(`/api/v1/r6/submissions/${encodeURIComponent(submissionId)}/verify`, {
      method: 'POST', headers: CSRF_HEADERS, body: JSON.stringify({ evidence }),
    }),
  acceptSubmission: (submissionId: string, decision: 'accepted' | 'returned', note = '') =>
    request(`/api/v1/r6/submissions/${encodeURIComponent(submissionId)}/accept`, {
      method: 'POST', headers: CSRF_HEADERS, body: JSON.stringify({ decision, note }),
    }),
  ackHandoff: (handoffId: string, targetTask: string, note = '') =>
    request(`/api/v1/r6/handoffs/${encodeURIComponent(handoffId)}/acknowledge`, {
      method: 'POST', headers: CSRF_HEADERS, body: JSON.stringify({ target_task: targetTask, note }),
    }),
  convertIdea: (ideaSlug: string, projectSlug: string, due = '') =>
    request<{ ok: boolean; duplicate?: boolean; project_slug: string; workflow_id: string; task_id: string }>(`/api/v1/r6/ideas/${encodeURIComponent(ideaSlug)}/convert`, {
      method: 'POST', headers: CSRF_HEADERS, body: JSON.stringify({ project_slug: projectSlug, due }),
    }),
  discover: (query = '', exclude = '', limit = 6) =>
    request<{
      ok: boolean;
      mode: string;
      projects: Array<{
        slug: string;
        name: string;
        what: string;
        domain: string;
        match_kind: string;
        capabilities: Array<{
          id: string;
          name: string;
          summary?: string;
          artifact_id?: string;
          version?: string;
          scope?: string;
          limitations?: string;
          rationale?: string;
        }>;
        verified_artifacts: Array<{ id: string; label: string; version: string; ref_uri: string }>;
      }>;
    }>(`/api/v1/r6/discover?q=${encodeURIComponent(query)}&exclude=${encodeURIComponent(exclude)}&limit=${limit}`),
  reviewReuse: (relationId: string, action: 'confirm' | 'reject', note = '') =>
    request(`/api/v1/r6/reuse/${encodeURIComponent(relationId)}/${action}`, {
      method: 'POST', headers: CSRF_HEADERS, body: JSON.stringify({ note }),
    }),
  createRequest: (body: { project_slug?: string; text: string }) =>
    request('/api/v1/r5/requests', {
      method: 'POST', headers: CSRF_HEADERS, body: JSON.stringify(body),
    }),
};
