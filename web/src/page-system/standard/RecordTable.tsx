import { BoundTask } from '../../r6/PanelBindings';
import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import type { ComponentProps } from '../types';
import {
  ActionError,
  describeDataset,
  executeDatasetAction,
  newRequestId,
  queryDataset,
  type DatasetDefinition,
  type DatasetRecord,
} from '../actions';
import { Empty } from '../../components/States';
import { AnnotationControls } from '../../components/AnnotationControls';
import { useAnnotations } from '../../hooks/useAnnotations';
import { useSessionActor } from '../../hooks/useSessionActor';
import { annotationKey } from '../annotations';
import { fieldDisplayLabel, recordFieldText } from './fields';
import RecordCard, { type RecordConfig } from './RecordCard';

type FieldDef = DatasetDefinition['fields'][number];

function parseFieldValue(field: FieldDef, raw: string | boolean): unknown {
  if (field.type === 'boolean') return Boolean(raw);
  const str = String(raw);
  if (field.type === 'number') {
    if (!str.trim()) return null;
    const n = Number(str);
    return Number.isFinite(n) ? n : str;
  }
  if (field.type === 'tags') {
    return str.split(/[,，]/).map((s) => s.trim()).filter(Boolean);
  }
  if (field.type === 'date' || field.type === 'datetime') {
    return str.trim() ? str.trim() : null;
  }
  return str;
}

function formatCellValue(field: FieldDef, val: unknown, record?: DatasetRecord): string {
  if (field.type === 'ref') return record ? recordFieldText(field, record) : '—';
  if (val == null || val === '') return '—';
  if (field.type === 'boolean') return val ? '是' : '否';
  if (Array.isArray(val)) return val.length ? val.join(', ') : '—';
  return String(val);
}

export default function RecordTable({ config }: ComponentProps) {
  const source = String(config.source || '');
  const canSwitchPresentation = config.display === 'list';
  const [presentation, setPresentation] = useState<'list' | 'table'>('list');
  const listMode = canSwitchPresentation && presentation === 'list';
  const cardMode = !canSwitchPresentation && (
    config.display === 'cards' || (config.card !== null && typeof config.card === 'object')
  );
  const usesCardFields = canSwitchPresentation || cardMode;
  const cardConfig = useMemo<RecordConfig>(() => (
    config.card && typeof config.card === 'object' ? (config.card as RecordConfig) : {}
  ), [config.card]);
  const cardFieldIds = useMemo(() => {
    if (!usesCardFields) return [] as string[];
    const values: unknown[] = [
      cardConfig.title, cardConfig.subtitle, cardConfig.meta, cardConfig.suffix,
      cardConfig.footer, cardConfig.metadata, cardConfig.linkTo,
    ];
    if (Array.isArray(cardConfig.tags)) values.push(...cardConfig.tags);
    else if (typeof cardConfig.tags === 'string') values.push(cardConfig.tags);
    return Array.from(new Set(values.filter((v): v is string => typeof v === 'string' && Boolean(v))));
  }, [usesCardFields, cardConfig]);
  const cardColumns = Math.min(4, Math.max(1, Number(cardConfig.columns) || 2));
  const actions = config.readonly === true
    ? []
    : Array.isArray(config.actions) ? config.actions.map(String) : [];
  const configuredCols = useMemo(
    () => Array.isArray(config.columns) ? config.columns.map(String) : null,
    [config.columns],
  );
  const configuredSort = useMemo(() => {
    const raw = Array.isArray(config.defaultSort) ? config.defaultSort : [];
    for (const entry of raw) {
      if (!entry || typeof entry !== 'object') continue;
      const item = entry as Record<string, unknown>;
      const field = typeof item.field === 'string' ? item.field : '';
      if (!field) continue;
      const dirRaw = String(item.dir || item.direction || 'desc').toLowerCase();
      return { field, dir: (dirRaw === 'asc' ? 'asc' : 'desc') as 'asc' | 'desc' };
    }
    return { field: 'created_at', dir: 'desc' as const };
  }, [config.defaultSort]);
  const configuredLimit = useMemo(() => {
    const n = Number(config.limit);
    return Number.isFinite(n) && n >= 1 ? Math.min(Math.floor(n), 100) : 20;
  }, [config.limit]);

  const [def, setDef] = useState<DatasetDefinition | null>(null);
  const [records, setRecords] = useState<DatasetRecord[]>([]);
  const [total, setTotal] = useState(0);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState('');

  const [q, setQ] = useState('');
  const [filters, setFilters] = useState<Record<string, string>>({});
  const [sortField, setSortField] = useState(configuredSort.field);
  const [sortDir, setSortDir] = useState<'asc' | 'desc'>(configuredSort.dir);
  const [offset, setOffset] = useState(0);
  const limit = configuredLimit;

  const [creating, setCreating] = useState(false);
  const [createForm, setCreateForm] = useState<Record<string, string | boolean>>({});
  const [editingId, setEditingId] = useState<string | null>(null);
  const [editRev, setEditRev] = useState<number>(0);
  const [editForm, setEditForm] = useState<Record<string, string | boolean>>({});
  const [original, setOriginal] = useState<Record<string, string | boolean>>({});
  const [conflict, setConflict] = useState<DatasetRecord | null>(null);
  const [busy, setBusy] = useState(false);

  const seqRef = useRef(0);

  const { session } = useSessionActor();
  const annotationsEnabled = config.annotations === true || (usesCardFields && config.annotations !== false);
  const annotationsProjectSlug = useMemo(() => {
    if (def && typeof def.project_slug === 'string' && def.project_slug) return def.project_slug;
    return typeof config.project_slug === 'string' ? config.project_slug : '';
  }, [def, config.project_slug]);
  const annotationRecordIds = useMemo(() => records.map((record) => record.id), [records]);
  const annotationState = useAnnotations({
    enabled: annotationsEnabled && Boolean(session?.principal_id),
    projectSlug: annotationsProjectSlug,
    sourceResource: source,
    recordIds: annotationRecordIds,
    authorId: session?.principal_id,
    canWrite: Boolean(session?.can_write_annotations),
  });

  useEffect(() => {
    setSortField(configuredSort.field);
    setSortDir(configuredSort.dir);
    setOffset(0);
  }, [configuredSort.field, configuredSort.dir, limit]);

  const load = useCallback(async () => {
    if (!source) return;
    const seq = ++seqRef.current;
    try {
      const d = await describeDataset(source);
      const active = d.fields.filter((f) => !f.archived && f.type !== 'markdown' && f.role !== 'body');
      const queryFields = (configuredCols
        ? configuredCols.map((cid) => active.find((f) => f.id === cid)).filter((f): f is FieldDef => Boolean(f))
        : active
      );
      if (usesCardFields) {
        for (const cid of cardFieldIds) {
          const field = active.find((f) => f.id === cid);
          if (field && !queryFields.some((f) => f.id === field.id)) queryFields.push(field);
        }
      }
      const fieldIds = queryFields.map((f) => f.id);
      const filterObj: Record<string, unknown> = {};
      for (const [k, v] of Object.entries(filters)) {
        if (v) filterObj[k] = v;
      }
      const res = await queryDataset(source, {
        q: q.trim() || undefined,
        filter: Object.keys(filterObj).length ? filterObj : undefined,
        sort: [{ field: sortField, dir: sortDir }],
        offset,
        limit,
        ...(fieldIds.length ? { fields: fieldIds } : {}),
      });
      if (seq !== seqRef.current) return;
      setDef(d);
      setRecords(res.data.records);
      setTotal(res.data.total);
      setError('');
    } catch (err) {
      if (seq !== seqRef.current) return;
      if (err instanceof ActionError && (err.status === 401 || err.status === 403 || err.status === 404)) {
        setDef(null);
        setConflict(null);
        setEditingId(null);
        setEditForm({});
        setOriginal({});
        setRecords([]);
        setTotal(0);
      }
      setError((err as Error)?.message || '加载数据表失败');
    } finally {
      if (seq === seqRef.current) setLoading(false);
    }
  }, [source, q, filters, sortField, sortDir, offset, limit, configuredCols, usesCardFields, cardFieldIds]);

  useEffect(() => {
    void load();
    const onLive = () => { void load(); };
    window.addEventListener('loomind:live-update', onLive);
    return () => window.removeEventListener('loomind:live-update', onLive);
  }, [load]);

  const fields = useMemo(() => {
    if (!def) return [];
    const active = def.fields.filter((f) => !f.archived && f.type !== 'markdown');
    if (configuredCols) {
      return configuredCols
        .map((cid) => active.find((f) => f.id === cid))
        .filter((f): f is FieldDef => Boolean(f));
    }
    return active;
  }, [def, configuredCols]);

  const enumFields = useMemo(() => fields.filter((f) => f.type === 'enum'), [fields]);

  const canCreate = actions.includes('create') && Boolean(def?.availableOperations.includes('create'));
  const canUpdate = actions.includes('update') && Boolean(def?.availableOperations.includes('update'));
  const canDelete = actions.includes('delete') && Boolean(def?.availableOperations.includes('delete'));

  const submitCreate = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!canCreate || busy) return;
    setBusy(true);
    setError('');
    try {
      const data: Record<string, unknown> = {};
      for (const f of fields) {
        const raw = createForm[f.id];
        if (f.type === 'boolean') {
          data[f.id] = Boolean(raw ?? f.default ?? false);
        } else if (raw !== undefined && String(raw).trim() !== '') {
          data[f.id] = parseFieldValue(f, raw);
        } else if (f.default !== undefined) {
          data[f.id] = f.default;
        }
      }
      await executeDatasetAction(source, { operation: 'create', request_id: newRequestId(), data });
      setCreateForm({});
      setCreating(false);
      await load();
    } catch (err) {
      setError((err as Error)?.message || '创建记录失败');
    } finally {
      setBusy(false);
    }
  };

  const startEdit = (rec: DatasetRecord) => {
    const initial: Record<string, string | boolean> = {};
    for (const f of fields) {
      const val = rec.fields[f.id];
      if (f.type === 'boolean') initial[f.id] = Boolean(val);
      else if (Array.isArray(val)) initial[f.id] = val.join(', ');
      else initial[f.id] = val == null ? '' : String(val);
    }
    setOriginal(initial);
    setConflict(null);
    setEditingId(rec.id);
    setEditRev(rec.revision);
    setEditForm(initial);
    setError('');
  };

  const saveEdit = async (e: React.FormEvent, revision = editRev) => {
    e.preventDefault();
    if (!canUpdate || !editingId || busy) return;
    setBusy(true);
    setError('');
    try {
      const data: Record<string, unknown> = {};
      for (const f of fields) {
        if (editForm[f.id] !== original[f.id]) data[f.id] = parseFieldValue(f, editForm[f.id]);
      }
      if (!Object.keys(data).length) {
        if (conflict) {
          setRecords((prev) => prev.map((r) => (r.id === conflict.id ? conflict : r)));
          void load();
        }
        setEditingId(null);
        setConflict(null);
        return;
      }
      await executeDatasetAction(source, {
        operation: 'update',
        id: editingId,
        expected_revision: revision,
        request_id: newRequestId(),
        data,
      });
      setEditingId(null);
      setConflict(null);
      await load();
    } catch (err) {
      if (err instanceof ActionError && err.status === 409 && err.currentRecord) {
        setConflict(err.currentRecord);
      } else {
        setError((err as Error)?.message || '更新失败');
      }
    } finally {
      setBusy(false);
    }
  };

  const removeRecord = async (rec: DatasetRecord) => {
    if (!canDelete || busy) return;
    setBusy(true);
    setError('');
    try {
      await executeDatasetAction(source, {
        operation: 'delete',
        id: rec.id,
        expected_revision: rec.revision,
        request_id: newRequestId(),
      });
      await load();
    } catch (err) {
      setError((err as Error)?.message || '删除失败');
    } finally {
      setBusy(false);
    }
  };

  const renderInput = (
    field: FieldDef,
    value: string | boolean | undefined,
    onChange: (next: string | boolean) => void,
    ariaLabel: string,
  ) => {
    if (field.type === 'boolean') {
      return (
        <input
          type="checkbox"
          aria-label={ariaLabel}
          checked={Boolean(value)}
          onChange={(e) => onChange(e.target.checked)}
        />
      );
    }
    if (field.type === 'enum') {
      const opts = field.options || [];
      return (
        <select
          className="input p1-compact-input"
          aria-label={ariaLabel}
          value={String(value ?? field.default ?? opts[0] ?? '')}
          onChange={(e) => onChange(e.target.value)}
        >
          {value === '' && <option value="" disabled>未设置</option>}
          {opts.map((opt) => (
            <option key={opt} value={opt}>{opt}</option>
          ))}
        </select>
      );
    }
    return (
      <input
        type={field.type === 'number' ? 'number' : field.type === 'date' ? 'date' : 'text'}
        step={field.type === 'number' ? 'any' : undefined}
        className="input p1-compact-input"
        aria-label={ariaLabel}
        placeholder={field.type === 'tags' ? '逗号分隔标签' : fieldDisplayLabel(field)}
        value={String(value ?? '')}
        onChange={(e) => onChange(e.target.value)}
      />
    );
  };

  const buildCardRow = (rec: DatasetRecord): Record<string, unknown> => {
    const row: Record<string, unknown> = {
      id: rec.id,
      created_at: rec.created_at,
      updated_at: rec.updated_at,
    };
    for (const field of def?.fields || []) {
      row[field.id] = field.type === 'ref' ? recordFieldText(field, rec) : rec.fields[field.id];
    }
    return row;
  };

  const renderCardEditActions = (rec: DatasetRecord) => {
    const isEdit = editingId === rec.id;
    if (isEdit) {
      const hasFields = fields.length > 0;
      return (
        <form className="p1-card-edit" onSubmit={(e) => void saveEdit(e)}>
          {hasFields && (
            <div className="p1-create-fields">
              {fields.map((f) => (
                <label key={f.id} className="p1-field-label">
                  <span>{fieldDisplayLabel(f)}</span>
                  {renderInput(
                    f,
                    editForm[f.id],
                    (next) => setEditForm((prev) => ({ ...prev, [f.id]: next })),
                    `编辑 ${fieldDisplayLabel(f)}`,
                  )}
                </label>
              ))}
            </div>
          )}
          <div className="p1-form-actions">
            <button type="submit" className="btn-primary p1-btn-sm" disabled={busy || Boolean(conflict)}>保存</button>
            <button
              type="button"
              className="btn p1-btn-sm"
              disabled={busy}
              onClick={() => {
                if (conflict) {
                  setRecords((prev) => prev.map((r) => (r.id === conflict.id ? conflict : r)));
                }
                setEditingId(null);
                setConflict(null);
              }}
            >
              取消
            </button>
          </div>
        </form>
      );
    }
    if (!canUpdate && !canDelete) return null;
    return (
      <div className="p1-card-actions">
        {canUpdate && <button type="button" className="btn p1-btn-sm" disabled={busy || !!editingId} onClick={() => startEdit(rec)}>编辑</button>}
        {canDelete && <button type="button" className="btn p1-btn-sm text-bad" disabled={busy} onClick={() => void removeRecord(rec)}>删除</button>}
      </div>
    );
  };

  if (loading && !def) {
    return <p className="text-sm text-dim">正在加载数据表…</p>;
  }

  const renderAnnotationControls = (record: DatasetRecord) => {
    if (!annotationsEnabled) return null;
    const key = annotationKey(source, record.id);
    return (
      <AnnotationControls
        compact={canSwitchPresentation}
        annotation={annotationState.getAnnotation(record.id)}
        canEdit={annotationState.canEdit}
        saving={Boolean(annotationState.saving[key])}
        error={annotationState.errors[key] || ''}
        onToggleFlag={(flagged) => annotationState.toggleFlag(record.id, flagged)}
        onSaveNote={(note) => annotationState.saveNote(record.id, note)}
      />
    );
  };

  return (
    <div className={canSwitchPresentation ? 'p1-table-shell record-collection record-inspection' : 'p1-table-shell record-collection'}>
      <div className="p1-toolbar">
        <input
          type="search"
          className="input p1-search-input"
          aria-label={canSwitchPresentation ? '搜索记录' : '搜索表格记录'}
          placeholder="搜索关键词…"
          value={q}
          onChange={(e) => { setQ(e.target.value); setOffset(0); }}
        />
        {enumFields.map((ef) => (
          <select
            key={ef.id}
            className="input p1-filter-select"
            aria-label={`按${fieldDisplayLabel(ef)}筛选`}
            value={filters[ef.id] || ''}
            onChange={(e) => {
              setFilters((prev) => ({ ...prev, [ef.id]: e.target.value }));
              setOffset(0);
            }}
          >
            <option value="">全部{fieldDisplayLabel(ef)}</option>
            {(ef.options || []).map((opt) => (
              <option key={opt} value={opt}>{opt}</option>
            ))}
          </select>
        ))}
        <select
          className="input p1-filter-select"
          aria-label="排序字段"
          value={`${sortField}:${sortDir}`}
          onChange={(e) => {
            const [f, d] = e.target.value.split(':');
            setSortField(f || 'created_at');
            setSortDir(d === 'asc' ? 'asc' : 'desc');
            setOffset(0);
          }}
        >
          <option value="created_at:desc">最新创建</option>
          <option value="created_at:asc">最早创建</option>
          {canSwitchPresentation && <option value="updated_at:desc">最近更新</option>}
          {fields.map((f) => (
            <option key={`${f.id}:asc`} value={`${f.id}:asc`}>{fieldDisplayLabel(f)} ↑</option>
          ))}
          {fields.map((f) => (
            <option key={`${f.id}:desc`} value={`${f.id}:desc`}>{fieldDisplayLabel(f)} ↓</option>
          ))}
        </select>
        {canCreate && (
          <button type="button" className="btn-primary" onClick={() => setCreating((v) => !v)}>
            {creating ? '收起' : '新增记录'}
          </button>
        )}
        {canSwitchPresentation && (
          <div className="record-view-switch" role="group" aria-label="记录视图">
            <button type="button" aria-pressed={listMode} onClick={() => setPresentation('list')}>巡查列表</button>
            <button type="button" aria-pressed={!listMode} onClick={() => setPresentation('table')}>表格</button>
          </div>
        )}
      </div>

      {error && <p role="alert" className="text-xs text-bad">{error}</p>}
      {annotationsEnabled && annotationState.error && (
        <p role="alert" className="text-xs text-bad">{annotationState.error}</p>
      )}

      {conflict && editingId === conflict.id && canUpdate && (
        <section role="alert" className="p1-inline-create">
          <strong>记录已更新，草稿已保留。请核对后选择如何处理。</strong>
          {fields.filter((f) => {
            const localChanged = original[f.id] !== editForm[f.id];
            const remoteChanged = formatCellValue(f, conflict.fields[f.id], conflict) !== formatCellValue(f, parseFieldValue(f, original[f.id]));
            return localChanged || remoteChanged;
          }).map((f) => {
            const localChanged = original[f.id] !== editForm[f.id];
            return (
              <p key={f.id} className="break-words">
                {fieldDisplayLabel(f)} · 最新值：{formatCellValue(f, conflict.fields[f.id], conflict)}
                {localChanged
                  ? ` · 草稿：${formatCellValue(f, parseFieldValue(f, editForm[f.id]))}`
                  : ` · 他人已修改（原值：${formatCellValue(f, parseFieldValue(f, original[f.id]))}）`}
              </p>
            );
          })}
          <button
            type="button"
            className="btn"
            disabled={busy}
            onClick={() => {
              setRecords((prev) => prev.map((r) => (r.id === conflict.id ? conflict : r)));
              startEdit(conflict);
            }}
          >
            载入最新值
          </button>
          <button type="button" className="btn-primary" disabled={busy}
            onClick={(e) => void saveEdit(e, conflict.revision)}>仅覆盖我修改的字段</button>
        </section>
      )}

      {creating && canCreate && (
        <form className="p1-inline-create" onSubmit={(e) => void submitCreate(e)}>
          <div className="p1-create-fields">
            {fields.map((f) => (
              <label key={f.id} className="p1-field-label">
                <span>{fieldDisplayLabel(f)}</span>
                {renderInput(
                  f,
                  createForm[f.id],
                  (next) => setCreateForm((prev) => ({ ...prev, [f.id]: next })),
                  `新增 ${fieldDisplayLabel(f)}`,
                )}
              </label>
            ))}
          </div>
          <div className="p1-form-actions">
            <button type="submit" className="btn-primary" disabled={busy}>提交新增</button>
            <button type="button" className="btn" onClick={() => setCreating(false)}>取消</button>
          </div>
        </form>
      )}

      {!records.length ? (
        <Empty>暂无匹配记录。</Empty>
      ) : listMode ? (
        <ul className="record-inspection-list" role="list" aria-label={String(config.heading || '巡查列表')}>
          {records.map((rec) => (
            <li className="record-inspection-item" key={rec.id}>
              <RecordCard row={buildCardRow(rec)} config={cardConfig} compact />
              {renderAnnotationControls(rec)}
            </li>
          ))}
        </ul>
      ) : cardMode ? (
        <div
          className="record-cards p1-record-cards"
          data-cols={String(cardColumns)}
          style={{ gridTemplateColumns: `repeat(${cardColumns}, minmax(0, 1fr))` }}
        >
          {records.map((rec) => (
            <div className="p1-record-card-item" key={rec.id}>
              <RecordCard row={buildCardRow(rec)} config={cardConfig} />
              {renderAnnotationControls(rec)}
              {renderCardEditActions(rec)}
            </div>
          ))}
        </div>
      ) : (
        <div className="p1-table-scroll" tabIndex={0} role="region" aria-label={String(config.heading || '记录表')}>
          <table className="p1-data-table">
            <thead>
              <tr>
                {fields.map((f) => (
                  <th scope="col" key={f.id}>{fieldDisplayLabel(f)}</th>
                ))}
                {annotationsEnabled && <th scope="col">人工反馈</th>}
                {(canUpdate || canDelete) && <th scope="col" className="p1-col-actions">操作</th>}
              </tr>
            </thead>
            <tbody>
              {records.map((rec) => {
                const isEdit = editingId === rec.id;
                return (
                  <tr key={rec.id}>
                    {fields.map((f) => (
                      <td key={f.id}>
                        {isEdit ? (
                          renderInput(
                            f,
                            editForm[f.id],
                            (next) => setEditForm((prev) => ({ ...prev, [f.id]: next })),
                            `编辑 ${fieldDisplayLabel(f)}`,
                          )
                        ) : f.type === 'enum' && rec.fields[f.id] ? (
                          <span className="chip">{String(rec.fields[f.id])}</span>
                        ) : f.type === 'tags' && Array.isArray(rec.fields[f.id]) ? (
                          <span className="p1-tag-list">
                            {(rec.fields[f.id] as string[]).map((tag) => (
                              <span key={tag} className="chip">{tag}</span>
                            ))}
                          </span>
                        ) : (
                          <BoundTask source={source} field={f.id} value={rec.fields[f.id]}>
                            {formatCellValue(f, rec.fields[f.id], rec)}
                          </BoundTask>
                        )}
                      </td>
                    ))}
                    {annotationsEnabled && <td>{renderAnnotationControls(rec)}</td>}
                    {(canUpdate || canDelete) && (
                      <td className="p1-col-actions">
                        {isEdit ? (
                          <span className="p1-row-actions">
                            <button type="button" className="btn-primary p1-btn-sm" disabled={busy || Boolean(conflict)} onClick={(e) => void saveEdit(e)}>保存</button>
                            <button
                              type="button"
                              className="btn p1-btn-sm"
                              disabled={busy}
                              onClick={() => {
                                if (conflict) {
                                  setRecords((prev) => prev.map((r) => (r.id === conflict.id ? conflict : r)));
                                }
                                setEditingId(null);
                                setConflict(null);
                              }}
                            >
                              取消
                            </button>
                          </span>
                        ) : (
                          <span className="p1-row-actions">
                            {canUpdate && <button type="button" className="btn p1-btn-sm" disabled={busy || !!editingId} onClick={() => startEdit(rec)}>编辑</button>}
                            {canDelete && <button type="button" className="btn p1-btn-sm text-bad" disabled={busy} onClick={() => void removeRecord(rec)}>删除</button>}
                          </span>
                        )}
                      </td>
                    )}
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      )}

      {total > limit && (
        <div className="p1-pagination">
          <span className="text-xs text-dim">共 {total} 条</span>
          <div className="p1-row-actions">
            <button type="button" className="btn p1-btn-sm" disabled={offset === 0} onClick={() => setOffset((o) => Math.max(0, o - limit))}>上一页</button>
            <button type="button" className="btn p1-btn-sm" disabled={offset + records.length >= total} onClick={() => setOffset((o) => o + limit)}>下一页</button>
          </div>
        </div>
      )}
    </div>
  );
}
