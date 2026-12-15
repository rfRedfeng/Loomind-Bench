import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import type { ComponentProps } from '../types';
import {
  ActionError,
  describeDataset,
  executeDatasetAction,
  newRequestId,
  readCollection,
  type DatasetDefinition,
  type DatasetRecord,
} from '../actions';

export default function KanbanBoard({ config }: ComponentProps) {
  const source = String(config.source || '');
  const groupField = String(config.groupField || 'status');
  const titleField = String(config.titleField || 'title');
  const metaFields = Array.isArray(config.metaFields) ? config.metaFields.map(String) : [];
  const actions = Array.isArray(config.actions) ? config.actions.map(String) : [];

  const [def, setDef] = useState<DatasetDefinition | null>(null);
  const [records, setRecords] = useState<DatasetRecord[]>([]);
  const [quickTitles, setQuickTitles] = useState<Record<string, string>>({});
  const [draggingId, setDraggingId] = useState<string | null>(null);
  const [busyId, setBusyId] = useState<string | null>(null);
  const [error, setError] = useState('');
  const seqRef = useRef(0);

  const load = useCallback(async () => {
    if (!source) return;
    const seq = ++seqRef.current;
    try {
      const [d, rows] = await Promise.all([describeDataset(source), readCollection(source)]);
      if (seq !== seqRef.current) return;
      setDef(d);
      setRecords(rows);
      setError('');
    } catch (err) {
      if (seq !== seqRef.current) return;
      if (err instanceof ActionError && (err.status === 401 || err.status === 403 || err.status === 404)) {
        setRecords([]);
      }
      setError((err as Error)?.message || '加载看板失败');
    }
  }, [source]);

  useEffect(() => {
    void load();
    const onLive = () => { void load(); };
    window.addEventListener('loomind:live-update', onLive);
    return () => window.removeEventListener('loomind:live-update', onLive);
  }, [load]);

  const options = useMemo(() => {
    const gf = def?.fields.find((f) => f.id === groupField);
    return gf?.options || [];
  }, [def, groupField]);

  const canCreate = actions.includes('create') && Boolean(def?.availableOperations.includes('create'));
  const canUpdate = actions.includes('update') && Boolean(def?.availableOperations.includes('update'));
  const canDelete = actions.includes('delete') && Boolean(def?.availableOperations.includes('delete'));

  const moveRecord = async (rec: DatasetRecord, nextStage: string) => {
    if (!canUpdate || rec.fields[groupField] === nextStage) return;
    setBusyId(rec.id);
    setError('');
    try {
      await executeDatasetAction(source, {
        operation: 'update',
        id: rec.id,
        expected_revision: rec.revision,
        request_id: newRequestId(),
        data: { [groupField]: nextStage },
      });
      await load();
    } catch (err) {
      setError((err as Error)?.message || '更新状态失败');
      await load();
    } finally {
      setBusyId(null);
      setDraggingId(null);
    }
  };

  const quickCreate = async (e: React.FormEvent, stage: string) => {
    e.preventDefault();
    const title = (quickTitles[stage] || '').trim();
    if (!canCreate || !title) return;
    setBusyId(`create:${stage}`);
    setError('');
    try {
      await executeDatasetAction(source, {
        operation: 'create',
        request_id: newRequestId(),
        data: { [titleField]: title, [groupField]: stage },
      });
      setQuickTitles((prev) => ({ ...prev, [stage]: '' }));
      await load();
    } catch (err) {
      setError((err as Error)?.message || '创建卡片失败');
    } finally {
      setBusyId(null);
    }
  };

  const removeCard = async (rec: DatasetRecord) => {
    if (!canDelete) return;
    setBusyId(rec.id);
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
      setError((err as Error)?.message || '删除卡片失败');
    } finally {
      setBusyId(null);
    }
  };

  if (!def && !error) {
    return <p className="text-sm text-dim">正在加载看板…</p>;
  }

  // Defaults apply to new records only. Keep pre-evolution records visible.
  const grouped = new Map<string, DatasetRecord[]>(options.map((key) => [key, []]));
  for (const record of records) {
    const value = record.fields[groupField];
    const key = typeof value === 'string' && grouped.has(value) ? value : '';
    if (!grouped.has(key)) grouped.set(key, []);
    grouped.get(key)!.push(record);
  }

  return (
    <div className="p1-kanban-shell">
      {error && <p role="alert" className="text-xs text-bad">{error}</p>}
      <div className="p1-kanban-columns">
        {Array.from(grouped, ([stage, cards]) => {
          return (
            <div
              key={stage}
              className="p1-kanban-col"
              data-kanban-col={stage || "未设置"}
              onDragOver={(e) => { if (stage && canUpdate) e.preventDefault(); }}
              onDrop={(e) => {
                e.preventDefault();
                if (!stage || !draggingId) return;
                const rec = records.find((r) => r.id === draggingId);
                if (rec) void moveRecord(rec, stage);
              }}
            >
              <div className="p1-kanban-col-head">
                <strong>{stage || '未设置'}</strong>
                <span className="chip">{cards.length}</span>
              </div>

              {stage && canCreate && (
                <form className="p1-kanban-add" onSubmit={(e) => void quickCreate(e, stage)}>
                  <input
                    type="text"
                    className="input p1-compact-input"
                    aria-label={`在${stage}新建卡片`}
                    placeholder={`添加到 ${stage}…`}
                    value={quickTitles[stage] || ''}
                    onChange={(e) => setQuickTitles((prev) => ({ ...prev, [stage]: e.target.value }))}
                  />
                </form>
              )}

              <ul className="p1-kanban-list">
                {cards.map((rec) => {
                  const title = String(rec.fields[titleField] || rec.id);
                  return (
                    <li
                      key={rec.id}
                      className="p1-kanban-card"
                      draggable={canUpdate}
                      onDragStart={() => setDraggingId(rec.id)}
                      onDragEnd={() => setDraggingId(null)}
                    >
                      <div className="p1-kanban-card-title">{title}</div>
                      {metaFields.length > 0 && (
                        <div className="p1-kanban-meta">
                          {metaFields.map((mf) => {
                            const val = rec.fields[mf];
                            if (val == null || val === '' || (Array.isArray(val) && !val.length)) return null;
                            return (
                              <span key={mf} className="chip">
                                {Array.isArray(val) ? val.join(', ') : String(val)}
                              </span>
                            );
                          })}
                        </div>
                      )}
                      {(canUpdate || canDelete) && (
                        <div className="p1-kanban-card-foot">
                          {canUpdate && (
                            <select
                              className="input p1-compact-input"
                              aria-label={`切换「${title}」状态`}
                              disabled={busyId === rec.id}
                              value={stage}
                              onChange={(e) => void moveRecord(rec, e.target.value)}
                            >
                              {!stage && <option value="" disabled>未设置</option>}
                              {options.map((opt) => (
                                <option key={opt} value={opt}>{opt}</option>
                              ))}
                            </select>
                          )}
                          {canDelete && (
                            <button
                              type="button"
                              className="btn p1-btn-sm text-bad"
                              disabled={busyId === rec.id}
                              onClick={() => void removeCard(rec)}
                            >
                              删除
                            </button>
                          )}
                        </div>
                      )}
                    </li>
                  );
                })}
              </ul>
            </div>
          );
        })}
      </div>
    </div>
  );
}
