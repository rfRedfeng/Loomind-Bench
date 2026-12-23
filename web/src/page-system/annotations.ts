import { parseJsonOrThrow, newRequestId } from '../page-system/actions';

export type AnnotationSourceStatus = 'active' | string;

export type AnnotationSource = {
  resource?: string;
  source_resource?: string;
  record_id?: string;
  status?: AnnotationSourceStatus;
  valid?: boolean;
  stale?: boolean;
  version_changed?: boolean;
  revision?: number | string | null;
  current_revision?: number | string | null;
  title?: string;
  label?: string;
  [key: string]: unknown;
};

export type AnnotationRecord = {
  id: string;
  project_slug: string;
  source_resource: string;
  record_id: string;
  source_status: AnnotationSourceStatus;
  valid: boolean;
  stale: boolean;
  version_changed: boolean;
  location?: {
    project_slug?: string;
    source_resource?: string;
    record_id?: string;
  };
  source?: AnnotationSource;
  author_id: string;
  author_label?: string;
  flagged: boolean;
  note: string;
  revision: number;
  created_at: string;
  updated_at: string;
};

export type AnnotationReadParams = {
  project_slug?: string;
  author_id?: string;
  include_cleared?: boolean;
  include_inactive?: boolean;
  sources: Array<{ source_resource: string; record_ids: string[] }>;
};

export type AnnotationReadResponse = {
  ok: boolean;
  resource: 'annotations';
  data: {
    records: AnnotationRecord[];
    total?: number;
    invalid_sources?: unknown[];
    [key: string]: unknown;
  };
};

export type AnnotationOperation = 'flag' | 'unflag' | 'note' | 'update';

export type AnnotationMutationInput = {
  operation: AnnotationOperation;
  project_slug?: string;
  source_resource: string;
  record_id: string;
  expected_revision: number;
  note?: string;
  flagged?: boolean;
  request_id?: string;
};

export type AnnotationMutationResponse = {
  ok: boolean;
  resource?: string;
  id?: string;
  revision?: number;
  operation?: string;
  changed?: boolean;
  data: AnnotationRecord;
};

export const ANNOTATIONS_ENDPOINT = '/api/v1/data/annotations/operations';

export function annotationKey(sourceResource: string, recordId: string): string {
  return `${sourceResource}\u0000${recordId}`;
}

export function indexAnnotations(records: AnnotationRecord[]): Map<string, AnnotationRecord> {
  const map = new Map<string, AnnotationRecord>();
  for (const record of records) {
    if (!record || !record.source_resource || !record.record_id) continue;
    map.set(annotationKey(record.source_resource, record.record_id), record);
  }
  return map;
}

export function isAnnotationStale(annotation: AnnotationRecord): boolean {
  const sourceStatus = annotation.source_status || annotation.source?.status;
  if (annotation.stale === true || annotation.valid === false) return true;
  if (typeof sourceStatus === 'string' && sourceStatus !== 'active') return true;
  return false;
}

async function postAnnotations<T>(body: unknown, signal?: AbortSignal): Promise<T> {
  const response = await fetch(ANNOTATIONS_ENDPOINT, {
    method: 'POST',
    credentials: 'same-origin',
    signal,
    headers: {
      Accept: 'application/json',
      'Content-Type': 'application/json',
      'X-Loomind-CSRF': '1',
    },
    body: JSON.stringify(body),
  });
  return parseJsonOrThrow<T>(response);
}

export async function readAnnotations(
  params: AnnotationReadParams,
  options?: { signal?: AbortSignal },
): Promise<AnnotationReadResponse> {
  return postAnnotations<AnnotationReadResponse>(
    { operation: 'read', data: params },
    options?.signal,
  );
}

export async function mutateAnnotation(
  input: AnnotationMutationInput,
): Promise<AnnotationMutationResponse> {
  const data: Record<string, unknown> = {
    source_resource: input.source_resource,
    record_id: input.record_id,
  };
  if (input.project_slug) data.project_slug = input.project_slug;

  if (input.operation === 'flag') {
    if (input.note !== undefined) data.note = input.note;
  } else if (input.operation === 'unflag') {
    // unflag carries only the locator fields.
  } else if (input.operation === 'note') {
    if (input.note !== undefined) data.note = input.note;
  } else if (input.operation === 'update') {
    if (input.note !== undefined) data.note = input.note;
    if (input.flagged !== undefined) data.flagged = input.flagged;
  }

  return postAnnotations<AnnotationMutationResponse>({
    operation: input.operation,
    request_id: input.request_id || newRequestId(),
    expected_revision: input.expected_revision,
    data,
  });
}
