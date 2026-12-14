/** Decoupled client state store keyed by (datasetId, recordId) outside layout trees. */
import { useSyncExternalStore } from 'react';
import type { DatasetRecord } from './actions';

export type RecordDraft = {
  fields: Record<string, unknown>;
  baseRevision: number;
  dirty: boolean;
  pendingRequestId?: string;
  conflict?: {
    currentRevision: number;
    currentRecord?: DatasetRecord;
  };
};

export type CreateDraft = {
  fields: Record<string, unknown>;
  pendingRequestId?: string;
};

type StoreState = {
  drafts: Record<string, RecordDraft>;
  createDrafts: Record<string, CreateDraft>;
  selectedByView: Record<string, string>;
};

let state: StoreState = {
  drafts: {},
  createDrafts: {},
  selectedByView: {},
};

const listeners = new Set<() => void>();

function emit() {
  for (const listener of listeners) listener();
}

function subscribe(listener: () => void) {
  listeners.add(listener);
  return () => listeners.delete(listener);
}

function draftKey(datasetId: string, recordId: string): string {
  return `${datasetId}::${recordId}`;
}

export function useRecordDraft(datasetId: string, recordId: string): RecordDraft | undefined {
  return useSyncExternalStore(
    subscribe,
    () => state.drafts[draftKey(datasetId, recordId)],
  );
}

export function useCreateDraft(datasetId: string): CreateDraft | undefined {
  return useSyncExternalStore(
    subscribe,
    () => state.createDrafts[datasetId],
  );
}

export function setRecordDraft(datasetId: string, recordId: string, draft: RecordDraft): void {
  state = {
    ...state,
    drafts: { ...state.drafts, [draftKey(datasetId, recordId)]: draft },
  };
  emit();
}

export function setRecordConflict(
  datasetId: string,
  recordId: string,
  conflict: { currentRevision: number; currentRecord?: DatasetRecord },
): void {
  const key = draftKey(datasetId, recordId);
  const existing = state.drafts[key];
  if (!existing) return;
  state = {
    ...state,
    drafts: { ...state.drafts, [key]: { ...existing, conflict } },
  };
  emit();
}

export function clearRecordDraft(datasetId: string, recordId: string): void {
  const key = draftKey(datasetId, recordId);
  if (!(key in state.drafts)) return;
  const next = { ...state.drafts };
  delete next[key];
  state = { ...state, drafts: next };
  emit();
}

export function setCreateDraft(datasetId: string, draft: CreateDraft): void {
  state = {
    ...state,
    createDrafts: { ...state.createDrafts, [datasetId]: draft },
  };
  emit();
}

export function clearCreateDraft(datasetId: string): void {
  if (!(datasetId in state.createDrafts)) return;
  const next = { ...state.createDrafts };
  delete next[datasetId];
  state = { ...state, createDrafts: next };
  emit();
}

export function setSelectedRecord(viewId: string, recordId: string): void {
  state = {
    ...state,
    selectedByView: { ...state.selectedByView, [viewId]: recordId },
  };
  emit();
}

export function useSelectedRecord(viewId: string): string | undefined {
  return useSyncExternalStore(subscribe, () => state.selectedByView[viewId]);
}
