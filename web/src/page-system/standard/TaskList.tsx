import { useCallback, useEffect, useRef, useState, type FormEvent } from 'react';
import type { ComponentProps } from '../types';
import { Empty, ErrorBox, Loading } from '../../components/States';
import {
  ActionError,
  aggregateDataset,
  describeDataset,
  executeDatasetAction,
  newRequestId,
  readCollection,
  type DatasetAggregateResult,
  type DatasetDefinition,
  type DatasetRecord,
} from '../actions';
import {
  clearCreateDraft,
  clearRecordDraft,
  setCreateDraft,
  setRecordConflict,
  setRecordDraft,
  useCreateDraft,
  useRecordDraft,
} from '../appStore';
import { fieldBaseLabel, recordFieldText, type FieldDef } from './fields';
import '../styles/tasks.css';

function TaskRow({
  source,
  record,
  titleField,
  completedField,
  titleLabel,
  metaFields,
  canUpdate,
  canDelete,
  onChanged,
  onError,
}: {
  source: string;
  record: DatasetRecord;
  titleField: string;
  completedField: string;
  titleLabel: string;
  metaFields: FieldDef[];
  canUpdate: boolean;
  canDelete: boolean;
  onChanged: () => void;
  onError: (msg: string) => void;
}) {
  const draft = useRecordDraft(source, record.id);
  const [busy, setBusy] = useState(false);

  const title = String(record.fields[titleField] ?? '');
  const completed = Boolean(record.fields[completedField]);
  const isEditing = Boolean(draft);

  const toggleCompleted = async () => {
    if (!canUpdate || busy) return;
    setBusy(true);
    onError('');
    const requestId = newRequestId();
    try {
      await executeDatasetAction(source, {
        operation: 'update',
        id: record.id,
        expected_revision: record.revision,
        request_id: requestId,
        data: { [completedField]: !completed },
      });
      onChanged();
    } catch (err) {
      if (err instanceof ActionError && err.status === 409) {
        onError('该条目已被其他会话修改，已刷新最新状态。');
        onChanged();
      } else {
        onError((err as Error).message || '更新状态失败');
      }
    } finally {
      setBusy(false);
    }
  };

  const beginEdit = () => {
    if (!canUpdate) return;
    onError('');
    setRecordDraft(source, record.id, {
      fields: { [titleField]: title },
      baseRevision: record.revision,
      dirty: false,
    });
  };

  const saveEdit = async (event: FormEvent, overrideRevision?: number) => {
    event.preventDefault();
    if (!canUpdate || !draft || busy) return;
    const nextTitle = String(draft.fields[titleField] ?? '').trim();
    if (!nextTitle) {
      onError('任务标题不能为空。');
      return;
    }
    const requestId = draft.pendingRequestId || newRequestId();
    setRecordDraft(source, record.id, { ...draft, pendingRequestId: requestId });
    setBusy(true);
    onError('');
    try {
      await executeDatasetAction(source, {
        operation: 'update',
        id: record.id,
        expected_revision: overrideRevision ?? draft.baseRevision,
        request_id: requestId,
        data: { [titleField]: nextTitle },
      });
      clearRecordDraft(source, record.id);
      onChanged();
    } catch (err) {
      if (err instanceof ActionError && err.status === 409) {
        setRecordConflict(source, record.id, {
          currentRevision: err.currentRevision ?? record.revision,
          currentRecord: err.currentRecord,
        });
        onError('保存时发生版本冲突，您的草稿已保留。');
      } else {
        onError((err as Error).message || '保存失败，可重试提交。');
      }
    } finally {
      setBusy(false);
    }
  };

  const handleDelete = async () => {
    if (!canDelete || busy || !window.confirm(`确认删除任务「${title}」？`)) return;
    setBusy(true);
    onError('');
    try {
      await executeDatasetAction(source, {
        operation: 'delete',
        id: record.id,
        expected_revision: record.revision,
        request_id: newRequestId(),
      });
      clearRecordDraft(source, record.id);
      onChanged();
    } catch (err) {
      if (err instanceof ActionError && err.status === 409) {
        onError('该条目版本已变化，已刷新最新列表。');
        onChanged();
      } else {
        onError((err as Error).message || '删除失败');
      }
    } finally {
      setBusy(false);
    }
  };

  return (
    <li className={`task-list-item ${completed ? 'is-done' : ''}`}>
      <div className="task-row-main">
        <input
          type="checkbox"
          className="task-checkbox"
          checked={completed}
          disabled={!canUpdate || busy}
          aria-label={`标记「${title}」为${completed ? '未完成' : '已完成'}`}
          onChange={toggleCompleted}
        />

        {isEditing ? (
          <form className="task-inline-form" onSubmit={(e) => void saveEdit(e)} aria-busy={busy}>
            <input
              type="text"
              className="input task-inline-input"
              required
              enterKeyHint="done"
              autoComplete="off"
              aria-label={`编辑${titleLabel}`}
              value={String(draft?.fields[titleField] ?? '')}
              onChange={(e) => {
                if (!draft) return;
                setRecordDraft(source, record.id, {
                  ...draft,
                  fields: { ...draft.fields, [titleField]: e.target.value },
                  dirty: true,
                  pendingRequestId: undefined,
                });
              }}
              onKeyDown={(e) => {
                if (e.key === 'Escape') {
                  e.preventDefault();
                  clearRecordDraft(source, record.id);
                }
              }}
            />
            <div className="task-row-actions">
              <button type="submit" className="btn-primary text-xs" disabled={busy}>
                {busy ? '保存中…' : '保存'}
              </button>
              <button
                type="button"
                className="btn text-xs"
                disabled={busy}
                onClick={() => clearRecordDraft(source, record.id)}
              >
                取消
              </button>
            </div>
          </form>
        ) : (
          <>
            <span className="task-title">
              {title}
              <span className="task-meta-pills">
                {metaFields.map((field) => {
                  const v = record.fields[field.id];
                  if (v === null || v === undefined || v === '' || (Array.isArray(v) && v.length === 0)) return null;
                  const label = fieldBaseLabel(field);
                  if (field.type === 'tags' && Array.isArray(v)) {
                    return v.map((tag) => (
                      <span key={`${field.id}:${String(tag)}`} className="chip">{label}：{String(tag)}</span>
                    ));
                  }
                  return (
                    <span key={field.id} className="chip">
                      {label}：{recordFieldText(field, record, { includeUnit: true })}
                    </span>
                  );
                })}
              </span>
            </span>
            {(canUpdate || canDelete) && (
              <div className="task-row-actions">
                {canUpdate && (
                  <button type="button" className="btn text-xs" disabled={busy} onClick={beginEdit}>
                    编辑
                  </button>
                )}
                {canDelete && (
                  <button
                    type="button"
                    className="btn text-xs text-bad"
                    disabled={busy}
                    onClick={() => void handleDelete()}
                  >
                    删除
                  </button>
                )}
              </div>
            )}
          </>
        )}
      </div>

      {draft?.conflict && (
        <div role="alert" className="task-conflict-box">
          <p>
            服务端最新版本（r{draft.conflict.currentRevision}）：
            <strong>{String(draft.conflict.currentRecord?.fields?.[titleField] ?? title)}</strong>
          </p>
          <div className="task-row-actions">
            <button
              type="button"
              className="btn-primary text-xs"
              disabled={busy}
              onClick={(e) => void saveEdit(e, draft.conflict!.currentRevision)}
            >
              保留草稿并基于最新版保存
            </button>
            <button
              type="button"
              className="btn text-xs"
              disabled={busy}
              onClick={() => {
                clearRecordDraft(source, record.id);
                onChanged();
              }}
            >
              采用最新版
            </button>
          </div>
        </div>
      )}
    </li>
  );
}

export default function TaskList({ config }: ComponentProps) {
  const source = String(config.source || '').trim();
  const titleField = String(config.titleField || 'title');
  const completedField = String(config.completedField || 'completed');
  const configuredActions = Array.isArray(config.actions)
    ? config.actions.map(String)
    : ['create', 'update'];
  const defaultFilter =
    config.defaultFilter && typeof config.defaultFilter === 'object' && !Array.isArray(config.defaultFilter)
      ? (config.defaultFilter as Record<string, unknown>)
      : undefined;

  const [definition, setDefinition] = useState<DatasetDefinition | null>(null);
  const [records, setRecords] = useState<DatasetRecord[]>([]);
  const [total, setTotal] = useState(0);
  const [ratio, setRatio] = useState<DatasetAggregateResult['data'] | null>(null);
  const [applyDefaultFilter, setApplyDefaultFilter] = useState(Boolean(defaultFilter));
  const [loading, setLoading] = useState(true);
  const [loadError, setLoadError] = useState('');
  const [actionError, setActionError] = useState('');
  const [creating, setCreating] = useState(false);

  const createDraft = useCreateDraft(source);
  const newTitle = String(createDraft?.fields[titleField] ?? '');

  const loadSeq = useRef(0);
  const loadAll = useCallback(async () => {
    const seq = ++loadSeq.current;
    if (!source) {
      setLoadError('未配置数据来源 source。');
      setLoading(false);
      return;
    }
    try {
      const activeFilter = applyDefaultFilter ? defaultFilter : undefined;
      const def = await describeDataset(source);
      if (seq !== loadSeq.current) return;
      const readFields = def.fields
        .filter((f) => !f.archived && f.type !== 'markdown' && f.role !== 'body')
        .map((f) => f.id);
      const [list, agg] = await Promise.all([
        readCollection(source, activeFilter, readFields),
        aggregateDataset(source, { op: 'ratio', field: completedField, label: '全部任务完成率' }),
      ]);
      if (seq !== loadSeq.current) return;
      setDefinition(def);
      setRecords(list);
      setTotal(list.length);
      setRatio(agg.data);
      setLoadError('');
    } catch (err) {
      if (seq !== loadSeq.current) return;
      if (err instanceof ActionError && [401,403,404].includes(err.status)) {
        setDefinition(null);
        setRecords([]);
        setRatio(null);
      }
      setLoadError((err as Error).message || '加载任务失败');
    } finally {
      setLoading(false);
    }
  }, [source, completedField, applyDefaultFilter, defaultFilter]);

  useEffect(() => {
    setLoading(true);
    void loadAll();
    const refresh = () => void loadAll();
    window.addEventListener('loomind:live-update', refresh);
    return () => window.removeEventListener('loomind:live-update', refresh);
  }, [loadAll]);

  const available = new Set(definition?.availableOperations || []);
  const canCreate = configuredActions.includes('create') && available.has('create');
  const canUpdate = configuredActions.includes('update') && available.has('update');
  const canDelete = configuredActions.includes('delete') && available.has('delete');
  const readOnly = Boolean(definition) && !canCreate && !canUpdate && !canDelete;
  const activeFields = (definition?.fields || []).filter(
    (f) => !f.archived && f.type !== 'markdown' && f.role !== 'body',
  );
  const metaFields = activeFields.filter((f) => f.id !== titleField && f.id !== completedField);
  const rawTitleLabel = fieldBaseLabel(
    activeFields.find((f) => f.id === titleField) || { id: titleField, type: 'text' },
  );
  const titleLabel = rawTitleLabel === 'title' ? '任务标题' : rawTitleLabel;

  const handleCreate = async (event: FormEvent) => {
    event.preventDefault();
    if (!canCreate || creating) return;
    const trimmed = newTitle.trim();
    if (!trimmed) {
      setActionError('请输入任务标题。');
      return;
    }
    const requestId = createDraft?.pendingRequestId || newRequestId();
    setCreateDraft(source, {
      fields: { [titleField]: newTitle },
      pendingRequestId: requestId,
    });
    setCreating(true);
    setActionError('');
    try {
      await executeDatasetAction(source, {
        operation: 'create',
        request_id: requestId,
        data: { [titleField]: trimmed, [completedField]: false },
      });
      clearCreateDraft(source);
      await loadAll();
    } catch (err) {
      setActionError(
        err instanceof ActionError && err.status === 403
          ? '无权新增任务。'
          : (err as Error).message || '新增任务失败，可重试提交。',
      );
    } finally {
      setCreating(false);
    }
  };

  if (config.apiVersion !== undefined && String(config.apiVersion) !== '1') {
    return <ErrorBox message={`能力协议版本不兼容，已保留原引用（${source}），未自动切换数据源。`} />;
  }
  if (loading && !definition) return <Loading what="载入任务" />;
  if (loadError && !definition) return <ErrorBox message={loadError} onRetry={() => void loadAll()} />;

  return (
    <div className="task-list-shell">
      <div className="task-summary">
        <span className="task-summary-count tabular-nums">
          {applyDefaultFilter && defaultFilter
            ? `当前筛选 ${total} 条 · 全部 ${ratio?.total ?? total} 条`
            : `共 ${total} 条`}
        </span>
        {ratio?.defined && ratio.percent !== null && ratio.percent !== undefined ? (
          <div className="task-summary-progress" title="全部任务完成率">
            <progress value={ratio.matched ?? 0} max={Math.max(1, ratio.total)} aria-label="全部任务完成率" />
            <span className="tabular-nums">
              全部完成 {ratio.matched}/{ratio.total}（{Math.round(ratio.percent)}%）
            </span>
          </div>
        ) : (
          <span className="text-xs text-dim">全部任务完成率：—</span>
        )}
        {defaultFilter && (
          <button
            type="button"
            className="btn p1-btn-sm"
            onClick={() => setApplyDefaultFilter((v) => !v)}
          >
            {applyDefaultFilter ? '显示全部' : '仅看未完成'}
          </button>
        )}
        {readOnly && <span className="chip">只读</span>}
      </div>

      {loadError && (
        <p role="status" className="text-xs text-bad">
          刷新失败（{loadError}），当前显示上次已加载内容。
        </p>
      )}
      {actionError && (
        <p role="alert" className="text-xs text-bad">
          {actionError}
        </p>
      )}

      {canCreate && (
        <form className="task-create-form" onSubmit={(e) => void handleCreate(e)} aria-busy={creating}>
          <input
            type="text"
            className="input"
            required
            enterKeyHint="done"
            autoComplete="off"
            aria-label="新增任务"
            placeholder={titleLabel === '任务标题' ? '输入新的待办任务…' : `输入新的${titleLabel}…`}
            value={newTitle}
            onChange={(e) =>
              setCreateDraft(source, {
                fields: { [titleField]: e.target.value },
                pendingRequestId: undefined,
              })
            }
          />
          <button type="submit" className="btn-primary shrink-0" disabled={creating}>
            {creating ? '添加中…' : '添加'}
          </button>
        </form>
      )}

      {records.length === 0 ? (
        <Empty>尚无任务。</Empty>
      ) : (
        <ul className="task-list">
          {records.map((rec) => (
            <TaskRow
              key={rec.id}
              source={source}
              record={rec}
              titleField={titleField}
              completedField={completedField}
              titleLabel={titleLabel}
              metaFields={metaFields}
              canUpdate={canUpdate}
              canDelete={canDelete}
              onChanged={() => void loadAll()}
              onError={setActionError}
            />
          ))}
        </ul>
      )}
    </div>
  );
}
