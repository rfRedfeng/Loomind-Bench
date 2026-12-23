import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { ActionError } from '../page-system/actions';
import {
  annotationKey,
  indexAnnotations,
  isAnnotationStale,
  mutateAnnotation,
  readAnnotations,
  type AnnotationRecord,
} from '../page-system/annotations';

export type UseAnnotationsOptions = {
  enabled: boolean;
  projectSlug: string;
  sourceResource: string;
  recordIds: string[];
  authorId?: string;
  canWrite?: boolean;
};

export type UseAnnotationsResult = {
  annotations: Record<string, AnnotationRecord>;
  loading: boolean;
  error: string;
  forbidden: boolean;
  canEdit: boolean;
  saving: Record<string, boolean>;
  errors: Record<string, string>;
  getAnnotation: (recordId: string) => AnnotationRecord | undefined;
  toggleFlag: (recordId: string, nextFlagged: boolean) => Promise<AnnotationRecord>;
  saveNote: (recordId: string, note: string) => Promise<AnnotationRecord | null>;
  reload: () => void;
};

function statusOf(error: unknown): number {
  return error instanceof ActionError ? error.status : 0;
}

function messageOf(error: unknown, fallback: string): string {
  return error instanceof Error && error.message ? error.message : fallback;
}

export function useAnnotations(options: UseAnnotationsOptions): UseAnnotationsResult {
  const { enabled, projectSlug, sourceResource, recordIds, authorId, canWrite } = options;
  const recordIdsKey = useMemo(() => recordIds.join('\u0000'), [recordIds]);
  const [byKey, setByKey] = useState<Record<string, AnnotationRecord>>({});
  const byKeyRef = useRef<Record<string, AnnotationRecord>>({});
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState('');
  const [forbidden, setForbidden] = useState(false);
  const forbiddenRef = useRef(false);
  const [saving, setSaving] = useState<Record<string, boolean>>({});
  const [errors, setErrors] = useState<Record<string, string>>({});
  const [reloadNonce, setReloadNonce] = useState(0);
  const seqRef = useRef(0);
  const controllerRef = useRef<AbortController | null>(null);

  const replaceMap = useCallback((next: Record<string, AnnotationRecord>) => {
    byKeyRef.current = next;
    setByKey(next);
  }, []);

  const setKeyError = useCallback((key: string, message: string) => {
    setErrors((prev) => {
      const next = { ...prev };
      if (message) next[key] = message;
      else delete next[key];
      return next;
    });
  }, []);

  const setKeySaving = useCallback((key: string, value: boolean) => {
    setSaving((prev) => {
      const next = { ...prev };
      if (value) next[key] = true;
      else delete next[key];
      return next;
    });
  }, []);

  const updateForbidden = useCallback((value: boolean) => {
    forbiddenRef.current = value;
    setForbidden(value);
  }, []);

  useEffect(() => {
    if (!enabled || !sourceResource || !recordIdsKey) {
      seqRef.current += 1;
      controllerRef.current?.abort();
      replaceMap({});
      setLoading(false);
      setError('');
      setErrors({});
      updateForbidden(false);
      return;
    }
    const ids = recordIdsKey.split('\u0000');
    const seq = ++seqRef.current;
    controllerRef.current?.abort();
    const controller = new AbortController();
    controllerRef.current = controller;
    setLoading(true);
    setError('');

    const params: Parameters<typeof readAnnotations>[0] = {
      sources: [{ source_resource: sourceResource, record_ids: ids }],
      include_inactive: true,
    };
    if (projectSlug) params.project_slug = projectSlug;
    if (authorId) params.author_id = authorId;

    readAnnotations(params, { signal: controller.signal })
      .then((response) => {
        if (seq !== seqRef.current) return;
        const next: Record<string, AnnotationRecord> = {};
        for (const [key, record] of indexAnnotations(response.data?.records || [])) {
          next[key] = record;
        }
        replaceMap(next);
        setErrors({});
        updateForbidden(false);
        setError('');
        setLoading(false);
      })
      .catch((err: unknown) => {
        if (seq !== seqRef.current) return;
        if ((err as Error)?.name === 'AbortError') return;
        const status = statusOf(err);
        if (status === 401 || status === 403) {
          replaceMap({});
          updateForbidden(true);
          setErrors({});
          setError(messageOf(err, '当前会话无权读取标注'));
        } else {
          setError(messageOf(err, '加载标注失败'));
        }
        setLoading(false);
      });

    return () => {
      controller.abort();
    };
  }, [
    enabled,
    projectSlug,
    sourceResource,
    recordIdsKey,
    authorId,
    reloadNonce,
    replaceMap,
    updateForbidden,
  ]);

  const cancelPendingLoad = useCallback(() => {
    seqRef.current += 1;
    controllerRef.current?.abort();
    setLoading(false);
  }, []);

  const placeholder = useCallback(
    (recordId: string, overrides: Partial<AnnotationRecord>): AnnotationRecord => ({
      id: '',
      project_slug: projectSlug,
      source_resource: sourceResource,
      record_id: recordId,
      source_status: 'active',
      valid: true,
      stale: false,
      version_changed: false,
      location: {
        project_slug: projectSlug,
        source_resource: sourceResource,
        record_id: recordId,
      },
      author_id: authorId || '',
      author_label: '',
      flagged: false,
      note: '',
      revision: 0,
      created_at: '',
      updated_at: '',
      ...overrides,
    }),
    [projectSlug, sourceResource, authorId],
  );

  const toggleFlag = useCallback(
    async (recordId: string, nextFlagged: boolean): Promise<AnnotationRecord> => {
      const key = annotationKey(sourceResource, recordId);
      if (!enabled) throw new ActionError('标注未启用', 400, 'annotations_disabled');
      if (forbiddenRef.current || canWrite === false) {
        throw new ActionError('当前会话无权修改标注', 403, 'forbidden');
      }
      const previous = byKeyRef.current[key];
      const expectedRevision = previous?.revision ?? 0;
      cancelPendingLoad();
      setKeyError(key, '');
      setKeySaving(key, true);
      const optimistic = previous
        ? { ...previous, flagged: nextFlagged }
        : placeholder(recordId, { flagged: nextFlagged });
      replaceMap({ ...byKeyRef.current, [key]: optimistic });

      try {
        const response = await mutateAnnotation({
          operation: nextFlagged ? 'flag' : 'unflag',
          project_slug: projectSlug || undefined,
          source_resource: sourceResource,
          record_id: recordId,
          expected_revision: expectedRevision,
        });
        const updated =
          response.data && response.data.record_id
            ? response.data
            : {
                ...optimistic,
                id: response.id || optimistic.id,
                revision: typeof response.revision === 'number' ? response.revision : optimistic.revision,
              };
        replaceMap({ ...byKeyRef.current, [key]: updated });
        updateForbidden(false);
        return updated;
      } catch (err: unknown) {
        const current = { ...byKeyRef.current };
        if (previous) current[key] = previous;
        else delete current[key];
        replaceMap(current);
        const status = statusOf(err);
        if (status === 401 || status === 403) {
          replaceMap({});
          updateForbidden(true);
          setError(messageOf(err, '当前会话无权修改标注'));
          setKeyError(key, messageOf(err, '无权修改标注'));
        } else if (status === 409) {
          setKeyError(key, '标注已被更新，已刷新最新状态，请重试');
          setReloadNonce((value) => value + 1);
        } else {
          setKeyError(key, messageOf(err, '保存标记失败'));
        }
        throw err;
      } finally {
        setKeySaving(key, false);
      }
    },
    [
      enabled,
      canWrite,
      sourceResource,
      projectSlug,
      authorId,
      cancelPendingLoad,
      setKeyError,
      setKeySaving,
      replaceMap,
      placeholder,
      updateForbidden,
    ],
  );

  const saveNote = useCallback(
    async (recordId: string, note: string): Promise<AnnotationRecord | null> => {
      const key = annotationKey(sourceResource, recordId);
      if (!enabled) throw new ActionError('标注未启用', 400, 'annotations_disabled');
      if (forbiddenRef.current || canWrite === false) {
        throw new ActionError('当前会话无权修改标注', 403, 'forbidden');
      }
      const previous = byKeyRef.current[key];
      const trimmed = note.trim();
      if (trimmed === (previous?.note ?? '')) return previous ?? null;
      if (!previous && !trimmed) return null;
      const expectedRevision = previous?.revision ?? 0;
      cancelPendingLoad();
      setKeyError(key, '');
      setKeySaving(key, true);
      const optimistic = {
        ...(previous || placeholder(recordId, {})),
        note: trimmed,
      };
      replaceMap({ ...byKeyRef.current, [key]: optimistic });

      try {
        const response = await mutateAnnotation({
          operation: trimmed ? 'note' : 'update',
          project_slug: projectSlug || undefined,
          source_resource: sourceResource,
          record_id: recordId,
          expected_revision: expectedRevision,
          note: trimmed,
        });
        const updated =
          response.data && response.data.record_id
            ? response.data
            : {
                ...optimistic,
                id: response.id || optimistic.id,
                revision: typeof response.revision === 'number' ? response.revision : optimistic.revision,
              };
        replaceMap({ ...byKeyRef.current, [key]: updated });
        updateForbidden(false);
        return updated;
      } catch (err: unknown) {
        const current = { ...byKeyRef.current };
        if (previous) current[key] = previous;
        else delete current[key];
        replaceMap(current);
        const status = statusOf(err);
        if (status === 401 || status === 403) {
          replaceMap({});
          updateForbidden(true);
          setError(messageOf(err, '当前会话无权修改标注'));
          setKeyError(key, messageOf(err, '无权修改标注'));
        } else if (status === 409) {
          setKeyError(key, '标注已被更新，已刷新最新状态，请重试');
          setReloadNonce((value) => value + 1);
        } else {
          setKeyError(key, messageOf(err, '保存备注失败'));
        }
        throw err;
      } finally {
        setKeySaving(key, false);
      }
    },
    [
      enabled,
      canWrite,
      sourceResource,
      projectSlug,
      authorId,
      cancelPendingLoad,
      setKeyError,
      setKeySaving,
      replaceMap,
      placeholder,
      updateForbidden,
    ],
  );

  const getAnnotation = useCallback(
    (recordId: string) => byKey[annotationKey(sourceResource, recordId)],
    [byKey, sourceResource],
  );

  const canEdit = enabled && !forbidden && canWrite !== false;

  return {
    annotations: byKey,
    loading,
    error,
    forbidden,
    canEdit,
    saving,
    errors,
    getAnnotation,
    toggleFlag,
    saveNote,
    reload: () => setReloadNonce((value) => value + 1),
  };
}

export function annotationIsStale(annotation: AnnotationRecord): boolean {
  return isAnnotationStale(annotation);
}
