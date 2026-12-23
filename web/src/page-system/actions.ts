/** Unified Action Bridge for File-First dataset operations. */

export type DatasetRecord = {
  id: string;
  revision: number;
  created_at: string;
  updated_at: string;
  fields: Record<string, unknown>;
  refs?: Record<string, {
    status: 'ok' | 'missing' | 'unauthorized';
    title?: string;
    context?: string;
  }>;
};

export type DatasetDefinition = {
  id: string;
  dataset_id: string;
  project_slug?: string;
  label: string;
  storage_kind: string;
  fields: Array<{
    id: string;
    type: string;
    label?: string;
    role?: string;
    required?: boolean;
    default?: unknown;
    unit?: string;
    maxLength?: number;
    options?: string[];
    ref_target?: string;
    archived?: boolean;
  }>;
  operations: string[];
  availableOperations: string[];
};

export type DatasetReadResult = {
  ok: boolean;
  resource: string;
  dataset_revision: number;
  data: {
    records: DatasetRecord[];
    total: number;
    offset: number;
    limit: number;
    has_more: boolean;
  };
};

export type GroupBucket = {
  key: string;
  label: string;
  value: number;
  count: number;
};

export type DatasetAggregateResult = {
  ok: boolean;
  resource: string;
  dataset_revision: number;
  data: {
    op: 'count' | 'ratio' | 'sum' | 'avg' | 'group_by';
    count?: number;
    field?: string;
    matched?: number;
    value?: number | null;
    total: number;
    ratio?: number | null;
    percent?: number | null;
    group_by?: string;
    metric_op?: 'count' | 'sum' | 'avg';
    metric_field?: string;
    buckets?: GroupBucket[];
    defined: boolean;
    label: string;
  };
};

export class ActionError extends Error {
  status: number;
  reason: string;
  currentRevision?: number;
  currentRecord?: DatasetRecord;
  currentBody?: string;
  currentBodySha256?: string;

  constructor(
    message: string,
    status: number,
    reason: string,
    extra?: {
      currentRevision?: number;
      currentRecord?: DatasetRecord;
      currentBody?: string;
      currentBodySha256?: string;
    },
  ) {
    super(message);
    this.name = 'ActionError';
    this.status = status;
    this.reason = reason;
    this.currentRevision = extra?.currentRevision;
    this.currentRecord = extra?.currentRecord;
    this.currentBody = extra?.currentBody;
    this.currentBodySha256 = extra?.currentBodySha256;
  }
}

export function newRequestId(): string {
  if (typeof crypto !== 'undefined' && typeof crypto.randomUUID === 'function') {
    return crypto.randomUUID();
  }
  return `req-${Date.now()}-${Math.random().toString(36).slice(2, 10)}`;
}

export async function parseJsonOrThrow<T>(response: Response): Promise<T> {
  const payload = await response.json().catch(() => ({}));
  if (!response.ok || payload?.ok === false) {
    const reason = String(payload?.reason || `http_${response.status}`);
    const message = String(
      payload?.message || payload?.detail || `请求失败（${response.status}）`,
    );
    throw new ActionError(message, response.status, reason, {
      currentRevision: typeof payload?.current_revision === 'number' ? payload.current_revision : undefined,
      currentRecord: payload?.current_record as DatasetRecord | undefined,
      currentBody: typeof payload?.current_body === 'string' ? payload.current_body : undefined,
      currentBodySha256: typeof payload?.current_body_sha256 === 'string' ? payload.current_body_sha256 : undefined,
    });
  }
  return payload as T;
}

export async function describeDataset(resourceId: string): Promise<DatasetDefinition> {
  const response = await fetch(`/api/v1/data/${encodeURIComponent(resourceId)}/definition`, {
    credentials: 'same-origin',
    headers: { Accept: 'application/json' },
  });
  const payload = await parseJsonOrThrow<{ ok: boolean; resource: DatasetDefinition }>(response);
  return payload.resource;
}

export async function readDataset(
  resourceId: string,
  params?: { q?: string; offset?: number; limit?: number; view?: 'full' | 'compact'; fields?: string[] },
): Promise<DatasetReadResult> {
  const qs = new URLSearchParams();
  if (params?.q) qs.set('q', params.q);
  if (params?.offset !== undefined) qs.set('offset', String(params.offset));
  if (params?.limit !== undefined) qs.set('limit', String(params.limit));
  if (params?.view) qs.set('view', params.view);
  if (params?.fields?.length) qs.set('fields', params.fields.join(','));
  const suffix = qs.toString() ? `?${qs.toString()}` : '';
  const response = await fetch(`/api/v1/data/${encodeURIComponent(resourceId)}${suffix}`, {
    credentials: 'same-origin',
    headers: { Accept: 'application/json' },
  });
  return parseJsonOrThrow<DatasetReadResult>(response);
}

export async function readDatasetRecord(
  resourceId: string,
  recordId: string,
): Promise<{ ok: boolean; resource: string; id: string; revision: number; dataset_revision: number; data: DatasetRecord }> {
  const response = await fetch(
    `/api/v1/data/${encodeURIComponent(resourceId)}/records/${encodeURIComponent(recordId)}`,
    { credentials: 'same-origin', headers: { Accept: 'application/json' } },
  );
  return parseJsonOrThrow(response);
}

export async function queryDataset(
  resourceId: string,
  params: {
    filter?: Record<string, unknown>;
    sort?: Array<{ field: string; dir: 'asc' | 'desc' }>;
    q?: string;
    offset?: number;
    limit?: number;
    view?: 'full' | 'compact';
    fields?: string[];
  },
): Promise<DatasetReadResult> {
  const response = await fetch(`/api/v1/data/${encodeURIComponent(resourceId)}/operations`, {
    method: 'POST',
    credentials: 'same-origin',
    headers: {
      'Content-Type': 'application/json',
      Accept: 'application/json',
      'X-Loomind-CSRF': '1',
    },
    body: JSON.stringify({ operation: 'read', data: params }),
  });
  return parseJsonOrThrow<DatasetReadResult>(response);
}

export async function aggregateDataset(
  resourceId: string,
  payload: {
    op: 'count' | 'ratio' | 'sum' | 'avg' | 'group_by';
    field?: string;
    label?: string;
    group_by?: string;
    metric_op?: 'count' | 'sum' | 'avg';
    metric_field?: string;
  },
): Promise<DatasetAggregateResult> {
  const response = await fetch(`/api/v1/data/${encodeURIComponent(resourceId)}/operations`, {
    method: 'POST',
    credentials: 'same-origin',
    headers: {
      'Content-Type': 'application/json',
      Accept: 'application/json',
      'X-Loomind-CSRF': '1',
    },
    body: JSON.stringify({ operation: 'aggregate', data: payload }),
  });
  return parseJsonOrThrow<DatasetAggregateResult>(response);
}

export type UsageProjectionEntry = {
  status: 'ready' | 'capability_unavailable' | 'data_unavailable';
  reason: string;
  data_available: boolean;
  value: number | null;
  value_is_zero: boolean;
  unit: string;
  time_window: string;
  scope: string;
  timezone: string;
  updated_at: string | null;
  health: string;
  retained_snapshot: boolean;
  date?: string;
};

export type UsageReadResult = {
  ok: boolean;
  resource: string;
  as_of: string | null;
  data: {
    plugin_id: string;
    health: string;
    snapshot_at: string | null;
    error: string;
    retained_snapshot: boolean;
    projections?: Record<string, UsageProjectionEntry>;
  };
};

export async function readUsageSnapshot(): Promise<UsageReadResult> {
  const response = await fetch('/api/v1/data/usage', {
    credentials: 'same-origin',
    cache: 'no-store',
    headers: { Accept: 'application/json' },
  });
  return parseJsonOrThrow<UsageReadResult>(response);
}

export type ViewRefResult = {
  ok: boolean;
  view_type?: 'Metric' | 'ChartCard';
  source_kind?: string;
  capability_id?: string;
  projection?: string;
  app_id: string;
  view_id: string;
  app_label: string;
  app_route: string;
  source: string;
  source_label?: string;
  usage_module?: boolean;
  dataset_revision: number;
  metric?: DatasetAggregateResult['data'] | (UsageProjectionEntry & {
    op: 'projection';
    projection: string;
    label: string;
    defined: boolean;
    total: number;
  });
  chart?: DatasetAggregateResult['data'];
};

export type ProviderMetricResult = {
  ok: boolean;
  resource: string;
  capability_id?: string;
  data: MetricPresentationInput;
};

export type MetricPresentationInput = {
  status?: string | null;
  reason?: string | null;
  data_available?: boolean | null;
  value?: number | string | null;
  value_is_zero?: boolean;
  unit?: string;
  time_window?: string;
  timezone?: string;
  date?: string;
  updated_at?: string | null;
  retained_snapshot?: boolean;
  health?: string;
  label?: string;
  defined?: boolean;
};

export async function readProviderMetric(
  resourceId: string,
  params: { localId?: string; capabilityId?: string; params?: Record<string, unknown> },
): Promise<ProviderMetricResult> {
  const qs = new URLSearchParams();
  if (params.capabilityId) qs.set('capability_id', params.capabilityId);
  if (params.localId) qs.set('local_id', params.localId);
  if (params.params && Object.keys(params.params).length) qs.set('params', JSON.stringify(params.params));
  const response = await fetch(`/api/v1/data/${encodeURIComponent(resourceId)}?${qs.toString()}`, {
    credentials: 'same-origin',
    cache: 'no-store',
    headers: { Accept: 'application/json' },
  });
  return parseJsonOrThrow<ProviderMetricResult>(response);
}

export async function readViewRef(appId: string, viewId: string, params?: Record<string, unknown>): Promise<ViewRefResult> {
  const qs = new URLSearchParams({ app_id: appId, view_id: viewId });
  if (params && Object.keys(params).length) qs.set('params', JSON.stringify(params));
  const response = await fetch(`/api/v1/builder/view-ref?${qs.toString()}`, {
    credentials: 'same-origin',
    cache: 'no-store',
    headers: { Accept: 'application/json' },
  });
  return parseJsonOrThrow<ViewRefResult>(response);
}

export async function executeDatasetAction(
  resourceId: string,
  payload: {
    operation: 'create' | 'update' | 'delete';
    id?: string;
    expected_revision?: number;
    request_id: string;
    data?: Record<string, unknown>;
  },
): Promise<{
  ok: boolean;
  id: string;
  revision: number;
  dataset_revision: number;
  request_id: string;
  data: DatasetRecord;
}> {
  const response = await fetch(`/api/v1/data/${encodeURIComponent(resourceId)}/operations`, {
    method: 'POST',
    credentials: 'same-origin',
    headers: {
      'Content-Type': 'application/json',
      Accept: 'application/json',
      'X-Loomind-CSRF': '1',
    },
    body: JSON.stringify(payload),
  });
  return parseJsonOrThrow(response);
}

// Keep small local datasets complete even when the API caps an individual page.
export async function readCollection(source: string, filter?: Record<string, unknown>, fields?: string[]) {
  const page = (offset: number) => filter
    ? queryDataset(source, {filter, offset, limit: 100, ...(fields?.length ? { fields } : {})})
    : readDataset(source, {offset, limit: 100, ...(fields?.length ? { fields } : {})});
  const result = await page(0);
  while (result.data.records.length < result.data.total) {
    const next = await page(result.data.records.length);
    if (next.dataset_revision !== result.dataset_revision || !next.data.records.length)
      throw new Error('读取时数据已变化，请刷新重试');
    result.data.records.push(...next.data.records);
  }
  return result.data.records;
}
