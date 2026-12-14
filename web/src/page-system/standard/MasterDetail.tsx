import { useCallback, useEffect, useRef, useState, type FormEvent } from 'react';
import { useSearchParams } from 'react-router-dom';
import type { ComponentProps } from '../types';
import { Empty, ErrorBox, Loading } from '../../components/States';
import { mdToHtml } from '../../lib/markdown';
import {
  ActionError,
  describeDataset,
  executeDatasetAction,
  newRequestId,
  readCollection,
  readDatasetRecord,
  type DatasetDefinition,
  type DatasetRecord,
} from '../actions';
import {
  clearCreateDraft,
  clearRecordDraft,
  setCreateDraft,
  setRecordConflict,
  setRecordDraft,
  setSelectedRecord,
  useCreateDraft,
  useRecordDraft,
  useSelectedRecord,
} from '../appStore';
import { dateOnly, keys, str, type Row } from './shared';

type Config = {
  listTitle?: string;
  detailTitle?: string;
  detailTags?: string | string[];
  detailBody?: string;
  detailSummary?: string;
  filterBy?: string;
  source?: string;
  actions?: string[];
  titleField?: string;
  bodyField?: string;
  childSource?: string;
  childRefField?: string;
  childTextField?: string;
  childActions?: string[];
};

const DATE_FMT = new Intl.DateTimeFormat('zh-CN', {
  year: 'numeric',
  month: '2-digit',
  day: '2-digit',
  hour: '2-digit',
  minute: '2-digit',
});

function formatTimestamp(iso?: string): string {
  if (!iso) return '';
  const d = new Date(iso);
  return Number.isNaN(d.getTime()) ? iso : DATE_FMT.format(d);
}

function DatasetMasterDetail({ cfg, autoHeight }: { cfg: Config; autoHeight?: boolean }) {
  const source = String(cfg.source || '');
  const titleField = String(cfg.titleField || 'title');
  const bodyField = String(cfg.bodyField || 'body');
  const configuredActions = Array.isArray(cfg.actions) ? cfg.actions.map(String) : ['create', 'update'];
  const childSource = cfg.childSource ? String(cfg.childSource) : '';
  const childRefField = String(cfg.childRefField || 'project_id');
  const childTextField = String(cfg.childTextField || 'note');
  const childConfiguredActions = Array.isArray(cfg.childActions) ? cfg.childActions.map(String) : ['create'];

  const [def, setDef] = useState<DatasetDefinition | null>(null);
  const [childDef, setChildDef] = useState<DatasetDefinition | null>(null);
  const [list, setList] = useState<DatasetRecord[]>([]);
  const [detail, setDetail] = useState<DatasetRecord | null>(null);
  const [progress, setProgress] = useState<DatasetRecord[]>([]);
  const [query, setQuery] = useState('');
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState('');
  const [actionError, setActionError] = useState('');
  const [creating, setCreating] = useState(false);
  const [savingBody, setSavingBody] = useState(false);
  const [appending, setAppending] = useState(false);

  const selectedFromStore = useSelectedRecord(source);
  const selectedId = selectedFromStore || list[0]?.id || '';
  const fetchSeqRef = useRef(0);

  const createDraft = useCreateDraft(source);
  const newTitle = String(createDraft?.fields[titleField] ?? '');
  const childCreateDraftKey = childSource ? `${childSource}::${selectedId}` : '';
  const childDraft = useCreateDraft(childCreateDraftKey);
  const newProgressText = String(childDraft?.fields[childTextField] ?? '');

  const editDraft = useRecordDraft(source, selectedId);

  const listSeq = useRef(0);
  const loadList = useCallback(async () => {
    const seq = ++listSeq.current;
    try {
      const requests: [Promise<DatasetDefinition>, Promise<DatasetRecord[]>, Promise<DatasetDefinition | null>] = [
        describeDataset(source),
        readCollection(source),
        childSource ? describeDataset(childSource) : Promise.resolve(null),
      ];
      const [d, l, cd] = await Promise.all(requests);
      if (seq !== listSeq.current) return;
      setDef(d);
      setList(l);
      setChildDef(cd);
      setError('');
    } catch (err) {
      if (seq !== listSeq.current) return;
      setDef(null);
      setError((err as Error).message || '加载列表失败');
    } finally {
      setLoading(false);
    }
  }, [source, childSource]);

  const currentId = useRef(selectedId);
  currentId.current = selectedId;
  const loadDetail = useCallback(
    async (id: string) => {
      if (id !== currentId.current) return;
      const seq = ++fetchSeqRef.current;
      if (!id) {
        setDetail(null);
        setProgress([]);
        return;
      }
      try {
        const [recResp, progResp] = await Promise.all([
          readDatasetRecord(source, id),
          childSource ? readCollection(childSource, { [childRefField]: id }) : Promise.resolve(null),
        ]);
        if (fetchSeqRef.current !== seq) return; // Stale response guard
        setDetail(recResp.data);
        setProgress(progResp || []);
      } catch (err) {
        if (fetchSeqRef.current !== seq) return;
        setDetail(null);
        setProgress([]);
        setActionError((err as Error).message || '加载详情失败');
      }
    },
    [source, childSource, childRefField],
  );

  useEffect(() => {
    setLoading(true);
    void loadList();
  }, [loadList]);

  useEffect(() => {
    void loadDetail(selectedId);
    const refresh = () => {
      void loadList();
      void loadDetail(selectedId);
    };
    window.addEventListener('loomind:live-update', refresh);
    return () => window.removeEventListener('loomind:live-update', refresh);
  }, [selectedId, loadDetail, loadList]);

  const available = new Set(def?.availableOperations || []);
  const canCreate = configuredActions.includes('create') && available.has('create');
  const canUpdate = configuredActions.includes('update') && available.has('update');
  const childAvailable = new Set(childDef?.availableOperations || []);
  const canAppendChild = Boolean(childSource) && childConfiguredActions.includes('create') && childAvailable.has('create');

  const visibleList = list.filter((row) => {
    if (!query.trim()) return true;
    const needle = query.trim().toLowerCase();
    return String(row.fields[titleField] ?? '').toLowerCase().includes(needle);
  });

  const handleCreateProject = async (e: FormEvent) => {
    e.preventDefault();
    const trimmed = newTitle.trim();
    if (!trimmed || !canCreate || creating) return;
    const reqId = createDraft?.pendingRequestId || newRequestId();
    setCreateDraft(source, { fields: { [titleField]: newTitle }, pendingRequestId: reqId });
    setCreating(true);
    setActionError('');
    try {
      const created = await executeDatasetAction(source, {
        operation: 'create',
        request_id: reqId,
        data: { [titleField]: trimmed, [bodyField]: '' },
      });
      clearCreateDraft(source);
      setSelectedRecord(source, created.id);
      await loadList();
    } catch (err) {
      setActionError((err as Error).message || '创建失败');
    } finally {
      setCreating(false);
    }
  };

  const handleSaveBody = async (e: FormEvent, overrideRevision?: number) => {
    e.preventDefault();
    if (!detail || !editDraft || !canUpdate || savingBody) return;
    const reqId = overrideRevision === undefined && editDraft.pendingRequestId || newRequestId();
    setRecordDraft(source, detail.id, { ...editDraft, pendingRequestId: reqId });
    setSavingBody(true);
    setActionError('');
    try {
      await executeDatasetAction(source, {
        operation: 'update',
        id: detail.id,
        expected_revision: overrideRevision ?? editDraft.baseRevision,
        request_id: reqId,
        data: { [bodyField]: String(editDraft.fields[bodyField] ?? '') },
      });
      clearRecordDraft(source, detail.id);
      await loadDetail(detail.id);
    } catch (err) {
      if (err instanceof ActionError && err.status === 409) {
        setRecordConflict(source, detail.id, {
          currentRevision: err.currentRevision ?? detail.revision,
          currentRecord: err.currentRecord,
        });
        setActionError(err.reason === 'external_file_conflict' ? '正文文件已被外部修改，已保留您的草稿。' : '保存时发生版本冲突，您的草稿已保留。');
      } else {
        setActionError((err as Error).message || '保存正文失败');
      }
    } finally {
      setSavingBody(false);
    }
  };

  const handleAppendProgress = async (e: FormEvent) => {
    e.preventDefault();
    if (!detail || !childSource || !canAppendChild || appending) return;
    const trimmed = newProgressText.trim();
    if (!trimmed) return;
    const reqId = childDraft?.pendingRequestId || newRequestId();
    setCreateDraft(childCreateDraftKey, { fields: { [childTextField]: newProgressText }, pendingRequestId: reqId });
    setAppending(true);
    setActionError('');
    try {
      await executeDatasetAction(childSource, {
        operation: 'create',
        request_id: reqId,
        data: { [childRefField]: detail.id, [childTextField]: trimmed },
      });
      clearCreateDraft(childCreateDraftKey);
      await loadDetail(detail.id);
    } catch (err) {
      setActionError((err as Error).message || '追加进度失败');
    } finally {
      setAppending(false);
    }
  };

  if (loading && !def) return <Loading what="载入内容" />;
  if (error && !def) return <ErrorBox message={error} onRetry={() => void loadList()} />;

  const createForm = canCreate && (
    <form className="mt-2 flex gap-1.5" onSubmit={(e) => void handleCreateProject(e)} aria-busy={creating}>
      <input
        type="text"
        className="input min-w-0 flex-1"
        required
        enterKeyHint="done"
        autoComplete="off"
        aria-label="新建条目" disabled={creating}
        placeholder="新建条目名称…"
        value={newTitle}
        onChange={(e) =>
          setCreateDraft(source, { fields: { [titleField]: e.target.value }, pendingRequestId: undefined })
        }
      />
      <button type="submit" className="btn-primary shrink-0 text-xs" disabled={creating}>
        {creating ? '…' : '新建'}
      </button>
    </form>
  );
  const currentTitle = detail ? String(detail.fields[titleField] ?? '') : '';
  const currentBody = detail ? String(detail.fields[bodyField] ?? '') : '';

  return (
    <div className={`master-detail ${autoHeight ? 'is-auto' : ''}`}>
      <div className="master-mobile-selector">
        <div className="master-controls">
          <input
            className="input"
            aria-label="搜索条目"
            placeholder="搜索标题"
            value={query}
            onChange={(e) => setQuery(e.target.value)}
          />
        </div>
        <label className="editor-field">
          选择条目
          <select
            className="input"
            aria-label="选择条目"
            value={selectedId}
            onChange={(e) => setSelectedRecord(source, e.target.value)}
          >
            {visibleList.map((row) => (
              <option key={row.id} value={row.id}>
                {String(row.fields[titleField] ?? row.id)}
              </option>
            ))}
          </select>
        </label>
        {createForm}
      </div>

      <div className="master-list">
        <div className="master-controls">
          <input
            className="input"
            aria-label="搜索条目"
            placeholder="搜索标题"
            value={query}
            onChange={(e) => setQuery(e.target.value)}
          />
          {createForm}
        </div>
        <div className="master-records">
          {visibleList.length === 0 ? (
            <Empty>暂无条目。</Empty>
          ) : (
            visibleList.map((row) => (
              <button
                type="button"
                key={row.id}
                className={`master-record ${row.id === selectedId ? 'is-active' : ''}`}
                aria-pressed={row.id === selectedId}
                onClick={() => setSelectedRecord(source, row.id)}
              >
                <strong>{String(row.fields[titleField] ?? row.id)}</strong>
                <time dateTime={row.updated_at}>{formatTimestamp(row.updated_at)}</time>
              </button>
            ))
          )}
        </div>
      </div>

      <article className="master-body">
        {actionError && (
          <p role="alert" className="mb-3 text-xs text-bad">
            {actionError}
          </p>
        )}
        {detail && detail.id === selectedId ? (
          <>
            <div className="flex flex-wrap items-center justify-between gap-2">
              <h3>{currentTitle}</h3>
              {canUpdate && !editDraft && (
                <button
                  type="button"
                  className="btn text-xs"
                  onClick={() => {
                    setActionError('');
                    setRecordDraft(source, detail.id, {
                      fields: { [bodyField]: currentBody },
                      baseRevision: detail.revision,
                      dirty: false,
                    });
                  }}
                >
                  编辑介绍
                </button>
              )}
            </div>
            <p className="master-metadata">
              版本 r{detail.revision} · 更新于{' '}
              <time dateTime={detail.updated_at}>{formatTimestamp(detail.updated_at)}</time>
            </p>

            {editDraft ? (
              <form className="mt-4 flex flex-col gap-2" onSubmit={(e) => void handleSaveBody(e)} aria-busy={savingBody}>
                <textarea
                  className="input dataset-doc-editor"
                  aria-label="编辑 Markdown 正文" disabled={savingBody}
                  rows={8}
                  value={String(editDraft.fields[bodyField] ?? '')}
                  onChange={(e) =>
                    setRecordDraft(source, detail.id, {
                      ...editDraft,
                      fields: { ...editDraft.fields, [bodyField]: e.target.value },
                      dirty: true,
                      pendingRequestId: undefined,
                    })
                  }
                />
                {editDraft.conflict && (
                  <div role="alert" className="rounded border border-bad/40 bg-bad/5 p-2 text-xs">
                    <p>检测到版本冲突（最新 r{editDraft.conflict.currentRevision}）。</p>
                    <div className="mt-1 flex gap-2">
                      <button
                        type="button"
                        className="btn-primary text-xs"
                        onClick={(e) => void handleSaveBody(e, editDraft.conflict!.currentRevision)}
                      >
                        保留草稿并覆盖保存
                      </button>
                      <button
                        type="button"
                        className="btn text-xs"
                        onClick={() => {
                          clearRecordDraft(source, detail.id);
                          void loadDetail(detail.id);
                        }}
                      >
                        放弃草稿并加载最新版
                      </button>
                    </div>
                  </div>
                )}
                <div className="flex gap-2">
                  <button type="submit" className="btn-primary text-xs" disabled={savingBody}>
                    {savingBody ? '保存中…' : '保存正文'}
                  </button>
                  <button
                    type="button"
                    className="btn text-xs"
                    disabled={savingBody}
                    onClick={() => clearRecordDraft(source, detail.id)}
                  >
                    取消
                  </button>
                </div>
              </form>
            ) : currentBody ? (
              <div className="prose-loomind" dangerouslySetInnerHTML={{ __html: mdToHtml(currentBody) }} />
            ) : (
              <p className="mt-4 text-sm text-dim">暂无正文介绍。</p>
            )}

            {childSource && (
              <section className="mt-6 border-t border-line pt-4" aria-label="进度记录">
                <h4 className="mb-2 text-sm font-semibold">进度记录（{progress.length}）</h4>
                {canAppendChild && (
                  <form className="mb-3 flex gap-2" onSubmit={(e) => void handleAppendProgress(e)} aria-busy={appending}>
                    <input
                      type="text"
                      className="input"
                      required
                      enterKeyHint="done"
                      autoComplete="off"
                      aria-label="追加进度" disabled={appending}
                      placeholder="记录最新进度…"
                      value={newProgressText}
                      onChange={(e) =>
                        setCreateDraft(childCreateDraftKey, {
                          fields: { [childTextField]: e.target.value },
                          pendingRequestId: undefined,
                        })
                      }
                    />
                    <button type="submit" className="btn-primary shrink-0 text-xs" disabled={appending}>
                      {appending ? '提交中…' : '追加进度'}
                    </button>
                  </form>
                )}
                {progress.length === 0 ? (
                  <p className="text-xs text-dim">尚无进度记录。</p>
                ) : (
                  <ul className="timeline-events">
                    {progress.map((entry) => (
                      <li key={entry.id} className="timeline-event">
                        <div className="timeline-event-head">
                          <span className="text-xs text-dim">
                            <time dateTime={entry.created_at}>{formatTimestamp(entry.created_at)}</time>
                          </span>
                        </div>
                        <p>{String(entry.fields[childTextField] ?? '')}</p>
                      </li>
                    ))}
                  </ul>
                )}
              </section>
            )}
          </>
        ) : (
          <Empty>请选择或新建条目。</Empty>
        )}
      </article>
    </div>
  );
}

export default function MasterDetail({ data, config, autoHeight }: ComponentProps) {
  const cfg = config as Config;
  if (typeof cfg.source === 'string' && cfg.source.startsWith('dataset.')) {
    return <DatasetMasterDetail cfg={cfg} autoHeight={autoHeight} />;
  }

  const all = (data as Row[]) || [];
  const [params, setParams] = useSearchParams();
  const [active, setActive] = useState(params.get('selected') || '');
  const [query, setQuery] = useState('');
  const [filter, setFilter] = useState('');
  const keyOf = (row: Row) => str(row.slug || row.id || all.indexOf(row));
  const rows = all.filter(
    (row) =>
      (!query || Object.values(row).some((value) => str(value).toLowerCase().includes(query.toLowerCase()))) &&
      (!filter || !cfg.filterBy || str(row[cfg.filterBy]) === filter),
  );
  const current = rows.find((row) => keyOf(row) === active) || rows[0];
  const select = (key: string) => {
    setActive(key);
    setParams(
      (previous) => {
        previous.set('selected', key);
        return previous;
      },
      { replace: true },
    );
  };
  const stages = cfg.filterBy ? [...new Set(all.map((row) => str(row[cfg.filterBy!])).filter(Boolean))] : [];
  const controls = (
    <div className="master-controls">
      <input
        className="input"
        aria-label="搜索条目"
        placeholder="搜索标题或正文"
        value={query}
        onChange={(e) => setQuery(e.target.value)}
      />
      {stages.length > 0 && (
        <div className="master-filters">
          <button type="button" aria-pressed={!filter} className={`chip ${filter ? '' : 'is-active'}`} onClick={() => setFilter('')}>
            全部
          </button>
          {stages.map((stage) => (
            <button
              type="button"
              aria-pressed={filter === stage}
              key={stage}
              className={`chip ${filter === stage ? 'is-active' : ''}`}
              onClick={() => setFilter(stage)}
            >
              {stage}
            </button>
          ))}
        </div>
      )}
    </div>
  );
  if (!all.length) return <Empty>暂无内容。</Empty>;
  const tags = keys(cfg.detailTags);
  const body = current && cfg.detailBody ? str(current[cfg.detailBody]) : '';
  const summary = current && cfg.detailSummary ? str(current[cfg.detailSummary]) : '';
  return (
    <div className={`master-detail ${autoHeight ? 'is-auto' : ''}`}>
      <div className="master-mobile-selector">
        {controls}
        <label className="editor-field">
          选择条目
          <select className="input" aria-label="选择条目" value={current ? keyOf(current) : ''} onChange={(e) => select(e.target.value)}>
            {rows.map((row) => (
              <option key={keyOf(row)} value={keyOf(row)}>
                {str(row[cfg.listTitle || 'title'])}
              </option>
            ))}
          </select>
        </label>
      </div>
      <div className="master-list">
        {controls}
        <div className="master-records">
          {rows.map((row) => (
            <button
              type="button"
              key={keyOf(row)}
              className={`master-record ${row === current ? 'is-active' : ''}`}
              aria-pressed={row === current}
              onClick={() => select(keyOf(row))}
            >
              <strong>{str(row[cfg.listTitle || 'title'])}</strong>
              <span>{tags.slice(0, 2).map((key) => str(row[key])).filter(Boolean).join(' · ')}</span>
              {tags[2] && <time>{dateOnly(row[tags[2]])}</time>}
            </button>
          ))}
        </div>
      </div>
      <article className="master-body">
        {current ? (
          <>
            <h3>{str(current[cfg.detailTitle || 'title'])}</h3>
            <p className="master-metadata">{tags.map((key) => dateOnly(current[key])).filter(Boolean).join(' · ')}</p>
            {summary && (
              <aside className="master-summary">
                <span>重点</span>
                <p>{summary}</p>
              </aside>
            )}
            {body && <div className="prose-loomind" dangerouslySetInnerHTML={{ __html: mdToHtml(body) }} />}
          </>
        ) : (
          <Empty>没有匹配的条目。</Empty>
        )}
      </article>
    </div>
  );
}
