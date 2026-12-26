import { request } from '../api';

export type R5Scene = {
  id: string; label: string; home_title: string; home_brief_label: string;
  project_label: string; deliverable_label: string;
  nav_labels: { overview: string; weekly: string; evidence: string; documents: string; materials: string };
  sections: { stage: string; review: string; annotations: string; versions: string; responses: string };
  doc_label: string; review_enabled: boolean; approve_label: string; return_label: string;
  empty_weekly: string; generate_label: string; project_command_placeholder: string;
};

export type R5Source = { type?: string; excerpt?: string; fields?: string[]; ref?: string };
export type R5Proposal = {
  id: string; request_id: string; kind: 'create_project' | 'update_project' | 'reschedule' | string;
  project_slug: string; title: string; fields: Record<string, unknown>;
  sources: R5Source[]; missing: string[]; status: string;
  created_by: string; created_by_label: string; template: string;
  result: Record<string, unknown>; confirm_request_id: string; error: string;
  created_at: string; updated_at: string; revision: number;
};

export type R5Member = {
  project_slug: string; principal_id: string; display_name: string; role: string;
  created_at: string; updated_at: string; revision: number;
};

export type R5Change = {
  id: number; project_slug: string; entity: string; entity_id: string; field: string;
  old_value: string; new_value: string; source: string; actor: string; request_id: string; created_at: string;
};

export type R5Request = {
  id: string; project_slug: string; kind: string; message: string;
  status: string; author: string; author_id?: string; claimed_by?: string; claimed_at?: string;
  proposal_id?: string; result?: Record<string, unknown>;
  created_at: string; updated_at: string; revision: number;
};

export type EvidenceItem = {
  id: string; project_slug: string; deliverable_id: string; label: string;
  kind: 'design' | 'target' | 'actual' | string; version: string; image_path?: string;
  image_url: string; caption: string; note: string; date: string; status: string;
  acceptance: string; acceptance_note: string; accepted_at: string;
  sort_order: number; revision: number; file_hash?: string; mime?: string;
  size_bytes?: number; uploaded_by?: string;
};

export type DeliverableItem = {
  id: string; project_slug: string; title: string; owner: string; summary: string;
  due_review: string; due_delivery: string; status: string; current_step: string;
  sort_order: number; revision: number; inferred?: boolean;
};

export type DocumentSummary = {
  id: string; project_slug: string; title: string; kind: string;
  version: number; version_label: string; status: string; review_status: string;
  summary: string; annotation_count: number; paragraph_count: number; word_count: number;
  review_due: string; updated_at: string; reviewer: string; review_note: string;
};

export type ProjectCard = {
  slug: string; name: string; status: string; domain: string; tagline: string;
  what: string; owner: string; brief: string; brief_short: string; brief_as_of: string;
  brief_legacy: boolean; overview: string; due_delivery: string; due_review: string;
  deliverable_title: string; current_step: string; badge: string; image_url: string;
  doc: DocumentSummary | null; has_r5: boolean; is_main: boolean; updated_at: string;
};

export type TimelineBar = {
  id: string; title: string; start_date: string; end_date: string;
  due_delivery: string; due_review: string; tone: 'overdue' | 'today' | 'future' | string;
  status: string; overdue: boolean;
};

export type TimelineRow = {
  project_slug: string; project_name: string; owner: string; bars: TimelineBar[];
};

export type R5Home = {
  today: string; timezone: string; headline: string; as_of: string;
  featured: ProjectCard | null; projects: ProjectCard[];
  timeline: {
    start_date: string; end_date: string; today: string;
    rows: TimelineRow[];
    unscheduled: { project_slug: string; project_name: string; id: string; title: string }[];
  } | null;
  featured_doc: DocumentSummary | null;
  requests: R5Request[];
  proposals?: R5Proposal[];
  scene?: R5Scene;
  can_write?: boolean;
  can_manage_site?: boolean;
  all_projects?: Array<{
    slug: string; name: string; status: string; domain: string; owner: string;
    brief_short: string; current_step: string; due_delivery: string;
    image_url: string; is_main: boolean; doc_review_pending: boolean;
  }>;
  total_projects?: number;
  decisions_open?: Array<{
    id: string; project_slug: string; project_label: string;
    question: string; blocking: boolean; evidence: string; options: string[];
  }>;
  recent_events?: Array<{
    slug: string; kind: string; actor: string; summary: string; created_at: string;
  }>;
  ideas_recent?: Array<{
    slug: string; title: string; stage: string; summary: string; project_slug: string; updated_at: string;
  }>;
  collab_summary?: {
    state_counts: Record<string, number>;
    active_run_count: number;
    conflict_count: number;
    draft_count: number;
    handoff_available_count: number;
    conflicts: Array<{ project_slug: string; workflow_id: string; task_id: string; task_title: string; scope: string; held_by_task: string }>;
    pending_submissions: Array<{ project_slug: string; project_name: string; workflow_id: string; task_id: string; title: string }>;
  };
  upcoming_schedule?: Array<{
    id: string; date: string; time: string; title: string; source_kind?: string; kind: string;
    project_slug: string; project_name: string; target_route?: string; at_risk?: boolean;
  }>;
};

export type R5ContentBlock = { id: string; kind: string; text: string; number: number | null };

export type R5Annotation = {
  id: string; doc_id: string; version: number; paragraph_id: string; quote: string;
  start_offset: number; end_offset: number; comment: string; intent: string;
  author_id: string; author_label: string; status: string; visibility?: string;
  created_at: string; updated_at: string; revision: number;
};

export type R5Review = {
  doc_id: string; version: number; status: string; note: string;
  reviewer: string; updated_at: string; revision: number;
};

export type R5VersionResponse = { annotation_id?: string; status?: string; note?: string };

export type R5Version = {
  version: number; label: string; summary: string; author: string; created_at: string;
  return_reason: string; responses: R5VersionResponse[]; is_current: boolean; is_viewed: boolean;
  word_count: number; annotation_count: number;
};

export type R5Document = {
  doc: {
    id: string; project_slug: string; project_name: string; title: string; kind: string;
    summary: string; status: string; version: number; current_version: number; view_version: number;
    review_due: string; due_delivery: string; updated_at: string; author: string; word_count: number;
  };
  blocks: R5ContentBlock[];
  version_blocks?: Record<string, R5ContentBlock[]>;
  annotations: R5Annotation[];
  review: R5Review;
  versions: R5Version[];
  related_evidence: { id: string; label: string; kind: string; image_url: string; version: string }[];
  project: { slug: string; name: string };
  scene?: R5Scene;
  review_enabled?: boolean;
  can_write?: boolean;
  can_comment?: boolean;
  can_review?: boolean;
  my_role?: string;
};

export type R5Project = {
  project: {
    slug: string; name: string; status: string; domain: string; what: string;
    path: string; deadline: string; updated_at: string; is_main: boolean;
    doing?: string; next?: string; parent_slug?: string;
  };
  parent?: { slug: string; name: string } | null;
  children?: Array<{ slug: string; name: string; status: string; doing: string; deadline: string }>;
  blocks?: Array<{
    title?: string; kind?: string; markdown?: string; text?: string;
    items?: Array<{ label?: string; text?: string; status?: string; done?: boolean; detail?: string; evidence?: string }>;
  }>;
  actions?: Array<{ id?: string; text?: string; title?: string; status?: string; done?: boolean }>;
  recent?: Array<{ kind?: string; actor?: string; actor_label?: string; summary?: string; created_at?: string; detail?: string }>;
  content: {
    owner: string; tagline: string;
    overview: { markdown: string; updated_at: string; revision: number; legacy: boolean };
    brief: { markdown: string; as_of: string; updated_at: string; revision: number; legacy: boolean; needs_review?: boolean };
    weekly: {
      title: string; markdown: string; period_start: string; period_end: string;
      as_of: string; status: string; updated_at: string; history: unknown[];
    } | null;
    stage: { title: string; detail: string };
    timezone: string; revision: number;
  };
  deliverables: DeliverableItem[];
  evidence: EvidenceItem[];
  documents: DocumentSummary[];
  milestones: { date: string; label: string; status: string }[];
  decisions: { id?: string; slug?: string; question: string; options?: string[]; evidence?: string; impact?: string; blocking?: boolean; status?: string; resolution?: string; revision?: number }[];
  issues: { title: string; status?: string; detail?: string; evidence?: string }[];
  resources: { name?: string; kind?: string; path?: string; value?: string }[];
  progress: { date: string; text: string }[];
  requests: R5Request[];
  proposals?: R5Proposal[];
  changes?: R5Change[];
  members?: R5Member[];
  scene?: R5Scene;
  my_role?: string;
  can_write?: boolean;
  can_comment?: boolean;
  can_review?: boolean;
  can_accept?: boolean;
  can_manage?: boolean;
  can_personalize?: boolean;
  can_plan?: boolean;
  preferences?: {flagged?:boolean; tracking?:boolean};
  active_claim?: { mine?:boolean; slug: string; by?: string; note?: string; expires_in_min?: number } | null;
};

export function newRequestId(prefix = 'r5'): string {
  const uuid = typeof crypto !== 'undefined' && 'randomUUID' in crypto
    ? crypto.randomUUID()
    : `${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 10)}`;
  return `${prefix}-${uuid}`;
}

const jsonInit = (method: string, body?: unknown): RequestInit => ({
  method,
  ...(body !== undefined ? { body: JSON.stringify(body) } : {}),
});

export const r5Api = {
  home: () => request<R5Home>('/api/v1/r5/home'),
  scene: () => request<{ scene: R5Scene; scenes: { id: string; label: string }[]; can_manage_site: boolean }>('/api/v1/r5/scene'),
  setScene: (scene: string) => request<{ ok: boolean; scene: R5Scene }>('/api/v1/r5/scene', jsonInit('POST', { scene })),
  project: (slug: string) => request<R5Project>(`/api/v1/r5/projects/${encodeURIComponent(slug)}`),
  saveContent: (slug: string, data: Record<string, unknown>, expectedRevision: number | null, requestId: string) =>
    request<{ ok: boolean; content: unknown; project: R5Project }>(`/api/v1/r5/projects/${encodeURIComponent(slug)}/content`, jsonInit('POST', {
      data, expected_revision: expectedRevision, request_id: requestId,
    })),
  reschedule: (slug: string, body: { due_review?: string; due_delivery?: string; deliverable_id?: string; source?: string; request_id?: string }) =>
    request<{ ok: boolean; project: R5Project }>(`/api/v1/r5/projects/${encodeURIComponent(slug)}/reschedule`, jsonInit('POST', body)),
  uploadEvidence: (slug: string, body: Record<string, unknown>) =>
    request<{ ok: boolean; evidence: EvidenceItem; project: R5Project }>(`/api/v1/r5/projects/${encodeURIComponent(slug)}/evidence`, jsonInit('POST', body)),
  members: (slug: string) =>
    request<{ members: R5Member[]; my_role: string }>(`/api/v1/r5/projects/${encodeURIComponent(slug)}/members`),
  saveMember: (slug: string, body: { principal_id: string; display_name?: string; role: string }) =>
    request<{ ok: boolean; member: R5Member; members: R5Member[] }>(`/api/v1/r5/projects/${encodeURIComponent(slug)}/members`, jsonInit('POST', body)),
  removeMember: (slug: string, principalId: string) =>
    request<{ ok: boolean; members: R5Member[] }>(`/api/v1/r5/projects/${encodeURIComponent(slug)}/members/${encodeURIComponent(principalId)}`, jsonInit('DELETE')),
  updateDeliverable: (id: string, body: Record<string, unknown>) =>
    request<{ ok: boolean; deliverable: DeliverableItem }>(`/api/v1/r5/deliverables/${encodeURIComponent(id)}`, jsonInit('PATCH', body)),
  updateEvidenceNote: (id: string, note: string, expectedRevision: number) =>
    request<{ ok: boolean; evidence: EvidenceItem }>(`/api/v1/r5/evidence/${encodeURIComponent(id)}`, jsonInit('PATCH', { note, expected_revision: expectedRevision })),
  acceptEvidence: (id: string, decision: 'accepted' | 'revise', note: string) =>
    request<{ ok: boolean; evidence: EvidenceItem }>(`/api/v1/r5/evidence/${encodeURIComponent(id)}/acceptance`, jsonInit('POST', { decision, note })),
  document: (docId: string, version?: number | null) =>
    request<R5Document>(`/api/v1/r5/documents/${encodeURIComponent(docId)}${version ? `?version=${version}` : ''}`),
  addAnnotation: (docId: string, body: Record<string, unknown>) =>
    request<{ ok: boolean; annotation: R5Annotation; document: R5Document }>(`/api/v1/r5/documents/${encodeURIComponent(docId)}/annotations`, jsonInit('POST', body)),
  deleteAnnotation: (docId: string, annId: string) =>
    request<{ ok: boolean; document: R5Document }>(`/api/v1/r5/documents/${encodeURIComponent(docId)}/annotations/${encodeURIComponent(annId)}`, jsonInit('DELETE')),
  review: (docId: string, action: 'approve' | 'return' | 'reopen', note: string, requestId: string, expectedVersion?: number) =>
    request<{ ok: boolean; document: R5Document }>(`/api/v1/r5/documents/${encodeURIComponent(docId)}/review`, jsonInit('POST', {
      action, note, request_id: requestId, ...(expectedVersion !== undefined ? { expected_version: expectedVersion } : {}),
    })),
  createVersion: (docId: string, baseVersion: number, blocks: { id: string; kind: string; text: string }[], summary: string, requestId: string, responses: R5VersionResponse[] = []) =>
    request<{ ok: boolean; document: R5Document }>(`/api/v1/r5/documents/${encodeURIComponent(docId)}/versions`, jsonInit('POST', {
      base_version: baseVersion, blocks, summary, responses, request_id: requestId,
    })),
  requests: (status = '', slug = '') =>
    request<{ requests: R5Request[] }>(`/api/v1/r5/requests${status || slug ? `?${new URLSearchParams({ ...(status ? { status } : {}), ...(slug ? { slug } : {}) }).toString()}` : ''}`),
  createRequest: (kind: 'create_panel' | 'project_command', message: string, projectSlug = '') =>
    request<{ ok: boolean; request: R5Request }>('/api/v1/r5/requests', jsonInit('POST', { kind, message, project_slug: projectSlug })),
  claimRequest: (id: string) =>
    request<{ ok: boolean; request: R5Request }>(`/api/v1/r5/requests/${encodeURIComponent(id)}/claim`, jsonInit('POST', {})),
  requestProposal: (id: string, body: Record<string, unknown>) =>
    request<{ ok: boolean; proposal: R5Proposal }>(`/api/v1/r5/requests/${encodeURIComponent(id)}/proposal`, jsonInit('POST', body)),
  withdrawRequest: (id: string) =>
    request<{ ok: boolean; request: R5Request }>(`/api/v1/r5/requests/${encodeURIComponent(id)}`, jsonInit('DELETE')),
  proposals: (status = 'draft', projectSlug = '') =>
    request<{ proposals: R5Proposal[] }>(`/api/v1/r5/proposals?${new URLSearchParams({ status, ...(projectSlug ? { project_slug: projectSlug } : {}) }).toString()}`),
  updateProposal: (id: string, fields: Record<string, unknown>, expectedRevision: number) =>
    request<{ ok: boolean; proposal: R5Proposal }>(`/api/v1/r5/proposals/${encodeURIComponent(id)}`, jsonInit('PATCH', { fields, expected_revision: expectedRevision })),
  cancelProposal: (id: string) =>
    request<{ ok: boolean; proposal: R5Proposal }>(`/api/v1/r5/proposals/${encodeURIComponent(id)}/cancel`, jsonInit('POST', {})),
  confirmProposal: (id: string, body: { fields?: Record<string, unknown>; expected_revision?: number; request_id?: string }) =>
    request<{ ok: boolean; proposal_id: string; result: Record<string, unknown>; project?: R5Project }>(`/api/v1/r5/proposals/${encodeURIComponent(id)}/confirm`, jsonInit('POST', body)),
};
