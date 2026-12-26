import { useCallback, useEffect, useMemo, useRef, useState, type FormEvent } from 'react';
import { Link } from 'react-router-dom';
import { request } from '../api';
import Layout from '../components/Layout';
import { ErrorBox, Loading } from '../components/States';
import { useLiveRefresh } from '../hooks/useLiveRefresh';
import { r6Api } from '../r6/api';
import '../r6/r6.css';

type IdeaNote = {
  id: number;
  idea_slug: string;
  date: string;
  text: string;
  source?: string;
  revision?: number;
};

type IdeaRecord = {
  slug: string;
  title: string;
  type?: string;
  stage?: string;
  project_slug?: string;
  summary?: string;
  body?: string;
  shelved?: number | boolean;
  updated_at?: string;
  revision?: number;
  notes?: IdeaNote[];
};

type ProjectOpt = { slug: string; name: string };
type DiscoverItem = {
  slug: string;
  name: string;
  what: string;
  match_kind: string;
  capabilities: Array<{ id: string; name: string; version?: string; limitations?: string }>;
};

const CSRF = { 'X-Loomind-CSRF': '1' };
const STAGES = ['想法', '构思中', '方案', '成稿', '待整理'];

function makeReqId(prefix = 'idea'): string {
  return typeof crypto !== 'undefined' && 'randomUUID' in crypto
    ? `${prefix}-${crypto.randomUUID()}`
    : `${prefix}-${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 8)}`;
}

async function ideaOp(payload: Record<string, unknown>) {
  return request<{ ok: boolean; data?: unknown; reason?: string; message?: string }>('/api/v1/data/ideas/operations', {
    method: 'POST',
    headers: CSRF,
    body: JSON.stringify({ request_id: makeReqId('idea'), ...payload }),
  });
}

export default function IdeasPage() {
  const [ideas, setIdeas] = useState<IdeaRecord[] | null>(null);
  const [error, setError] = useState('');
  const [query, setQuery] = useState('');
  const [stageFilter, setStageFilter] = useState('');
  const [showShelved, setShowShelved] = useState(false);
  const [selectedSlug, setSelectedSlug] = useState('');
  const [busy, setBusy] = useState(false);
  const [notice, setNotice] = useState<{ text: string; link?: string } | null>(null);
  const [actionErr, setActionErr] = useState('');

  // Create dialog
  const createRef = useRef<HTMLDialogElement>(null);
  const [newTitle, setNewTitle] = useState('');
  const [newStage, setNewStage] = useState('想法');
  const [newProject, setNewProject] = useState('');
  const [newBody, setNewBody] = useState('');

  // Inline edit state
  const [editing, setEditing] = useState(false);
  const [editTitle, setEditTitle] = useState('');
  const [editStage, setEditStage] = useState('');
  const [editProject, setEditProject] = useState('');
  const [editBody, setEditBody] = useState('');

  // Note composer
  const [noteText, setNoteText] = useState('');

  // Auxiliary R6 clues & convert dialog
  const [projects, setProjects] = useState<ProjectOpt[]>([]);
  const [clues, setClues] = useState<DiscoverItem[]>([]);
  const [clueQuery, setClueQuery] = useState('');
  const convertRef = useRef<HTMLDialogElement>(null);
  const [convertProject, setConvertProject] = useState('');
  const [convertDue, setConvertDue] = useState('');

  const loadIdeas = useCallback(async () => {
    try {
      setError('');
      const res = await request<{ data?: { records?: IdeaRecord[] }; ideas?: IdeaRecord[] }>('/api/v1/data/ideas');
      const list = Array.isArray(res?.data?.records)
        ? res.data!.records!
        : (Array.isArray(res?.ideas) ? res.ideas! : []);
      setIdeas(list);
      setSelectedSlug((cur) => {
        if (cur && list.some((i) => i.slug === cur)) return cur;
        return list.find((i) => !i.shelved)?.slug || list[0]?.slug || '';
      });
    } catch (e) {
      setError(e instanceof Error ? e.message : '加载想法列表失败');
    }
  }, []);

  useEffect(() => {
    void loadIdeas();
    r6Api.collaboration().then((res) => {
      setProjects(res.projects || []);
      if (res.projects?.[0]) setConvertProject(res.projects[0].slug);
    }).catch(() => {});
  }, [loadIdeas]);

  useLiveRefresh(() => void loadIdeas(), true);

  const filtered = useMemo(() => {
    const q = query.trim().toLowerCase();
    return (ideas || []).filter((it) => {
      if (!showShelved && Boolean(it.shelved)) return false;
      if (stageFilter && (it.stage || '') !== stageFilter) return false;
      if (!q) return true;
      return `${it.title} ${it.summary || ''} ${it.body || ''} ${it.project_slug || ''}`.toLowerCase().includes(q);
    });
  }, [ideas, query, stageFilter, showShelved]);

  const selected = useMemo(
    () => (ideas || []).find((i) => i.slug === selectedSlug) || filtered[0] || null,
    [ideas, selectedSlug, filtered],
  );

  // Sync clue suggestions softly when selected idea changes
  useEffect(() => {
    setEditing(false);
    setNoteText('');
    setActionErr('');
    if (!selected) {
      setClues([]);
      return;
    }
    const seed = selected.title.slice(0, 12);
    setClueQuery(seed);
    r6Api.discover(seed, selected.project_slug || '', 3)
      .then((res) => setClues(res.projects || []))
      .catch(() => setClues([]));
  }, [selected?.slug]);

  const handleCreate = async (e: FormEvent) => {
    e.preventDefault();
    if (!newTitle.trim() || busy) return;
    setBusy(true); setActionErr('');
    try {
      await ideaOp({
        operation: 'create',
        data: {
          title: newTitle.trim(),
          stage: newStage,
          project_slug: newProject,
          body: newBody.trim(),
        },
      });
      setNewTitle(''); setNewBody(''); setNewProject('');
      createRef.current?.close();
      setNotice({ text: '已创建新想法。' });
      await loadIdeas();
    } catch (ex) {
      setActionErr(ex instanceof Error ? ex.message : '创建失败');
    } finally {
      setBusy(false);
    }
  };

  const startEdit = () => {
    if (!selected) return;
    setEditTitle(selected.title);
    setEditStage(selected.stage || '想法');
    setEditProject(selected.project_slug || '');
    setEditBody(selected.body || selected.summary || '');
    setEditing(true);
    setActionErr('');
  };

  const handleUpdate = async (e: FormEvent) => {
    e.preventDefault();
    if (!selected || !editTitle.trim() || busy) return;
    setBusy(true); setActionErr('');
    try {
      await ideaOp({
        operation: 'update',
        id: selected.slug,
        expected_revision: selected.revision ?? 1,
        data: {
          title: editTitle.trim(),
          stage: editStage,
          project_slug: editProject,
          body: editBody,
          recompute_summary: true,
        },
      });
      setEditing(false);
      setNotice({ text: '已保存修改。' });
      await loadIdeas();
    } catch (ex) {
      setActionErr(ex instanceof Error ? ex.message : '保存失败');
    } finally {
      setBusy(false);
    }
  };

  const handleAddNote = async (e: FormEvent) => {
    e.preventDefault();
    if (!selected || !noteText.trim() || busy) return;
    setBusy(true); setActionErr('');
    try {
      await ideaOp({
        operation: 'add_note',
        id: selected.slug,
        expected_revision: selected.revision ?? 1,
        data: { text: noteText.trim() },
      });
      setNoteText('');
      setNotice({ text: '已追加探索笔记。' });
      await loadIdeas();
    } catch (ex) {
      setActionErr(ex instanceof Error ? ex.message : '追加笔记失败');
    } finally {
      setBusy(false);
    }
  };

  const handleDeleteNote = async (note: IdeaNote) => {
    if (!selected || busy) return;
    setBusy(true); setActionErr('');
    try {
      await ideaOp({
        operation: 'delete_note',
        id: selected.slug,
        expected_revision: note.revision ?? 1,
        data: { note_id: note.id },
      });
      await loadIdeas();
    } catch (ex) {
      setActionErr(ex instanceof Error ? ex.message : '删除笔记失败');
    } finally {
      setBusy(false);
    }
  };

  const handleToggleArchive = async () => {
    if (!selected || busy) return;
    setBusy(true); setActionErr('');
    try {
      await ideaOp({
        operation: selected.shelved ? 'restore' : 'archive',
        id: selected.slug,
        expected_revision: selected.revision ?? 1,
      });
      await loadIdeas();
    } catch (ex) {
      setActionErr(ex instanceof Error ? ex.message : '操作失败');
    } finally {
      setBusy(false);
    }
  };

  const handleConvert = async (e: FormEvent) => {
    e.preventDefault();
    if (!selected || !convertProject || busy) return;
    setBusy(true); setActionErr('');
    try {
      const res = await r6Api.convertIdea(selected.slug, convertProject, convertDue ? `${convertDue}:00+08:00` : '');
      convertRef.current?.close();
      setNotice({
        text: res.duplicate ? `已存在对应验证任务 ${res.task_id}（未重复创建）` : `已转成验证任务 ${res.task_id}（原想法已保留）`,
        link: `/collaboration?project=${encodeURIComponent(res.project_slug)}&task=${encodeURIComponent(res.task_id)}&wf=${encodeURIComponent(res.workflow_id)}`,
      });
    } catch (ex) {
      setActionErr(ex instanceof Error ? ex.message : '转换失败');
    } finally {
      setBusy(false);
    }
  };

  const searchClues = async (e: FormEvent) => {
    e.preventDefault();
    try {
      const res = await r6Api.discover(clueQuery.trim(), selected?.project_slug || '', 4);
      setClues(res.projects || []);
    } catch {
      setClues([]);
    }
  };

  return (
    <Layout
      title="想法"
      actions={
        <button
          type="button"
          className="r6-btn primary r6-btn-sm"
          onClick={() => { setActionErr(''); createRef.current?.showModal(); }}
        >
          + 新建想法
        </button>
      }
    >
      <div className="r6-page">
        <div className="r6-topbar">
          <div className="flex flex-wrap items-center gap-2">
            <input
              type="search"
              className="r6-input"
              placeholder="搜索想法标题、正文..."
              aria-label="搜索想法"
              value={query}
              onChange={(e) => setQuery(e.target.value)}
            />
            <select
              className="r6-select"
              aria-label="按阶段筛选"
              value={stageFilter}
              onChange={(e) => setStageFilter(e.target.value)}
            >
              <option value="">全部阶段</option>
              {STAGES.map((st) => <option key={st} value={st}>{st}</option>)}
            </select>
            <label className="text-xs text-dim inline-flex items-center gap-1.5 cursor-pointer">
              <input type="checkbox" checked={showShelved} onChange={(e) => setShowShelved(e.target.checked)} />
              显示已归档
            </label>
          </div>
          <span className="r6-muted">共 {filtered.length} 条想法</span>
        </div>

        {notice && (
          <div className="r6-handoff-item" role="status">
            <div className="flex flex-wrap items-center justify-between gap-2 text-sm">
              <span>{notice.text}</span>
              <span className="flex items-center gap-2">
                {notice.link && <Link className="r6-btn primary r6-btn-sm" to={notice.link}>查看验证任务 →</Link>}
                <button type="button" className="r6-btn r6-btn-sm" onClick={() => setNotice(null)}>知道了</button>
              </span>
            </div>
          </div>
        )}
        {error && <ErrorBox message={error} onRetry={loadIdeas} />}
        {!ideas && !error && <Loading what="载入想法" />}

        {ideas && (
          <div className="grid grid-cols-1 lg:grid-cols-12 gap-4 items-start">
            {/* Left list */}
            <aside className="lg:col-span-4 r6-card flex flex-col gap-2" aria-label="想法列表">
              {filtered.length === 0 ? (
                <div className="r6-muted py-4">没有匹配的想法。点击右上角「+ 新建想法」开始记录。</div>
              ) : filtered.map((it) => {
                const isSelected = selected?.slug === it.slug;
                return (
                  <button
                    key={it.slug}
                    type="button"
                    className={`r6-list-item text-left ${isSelected ? 'border-[rgb(var(--c-accent))]' : ''}`}
                    style={isSelected ? { background: 'rgb(var(--c-accent) / 0.06)' } : undefined}
                    onClick={() => setSelectedSlug(it.slug)}
                  >
                    <div className="flex items-start justify-between gap-2">
                      <strong className="text-sm">{it.title}</strong>
                      {it.stage && <span className="r6-pill">{it.stage}</span>}
                    </div>
                    {it.summary && <p className="r6-muted mt-1 line-clamp-2">{it.summary}</p>}
                    <div className="text-xs text-faint mt-1 flex flex-wrap gap-2">
                      {it.project_slug && <span>{it.project_slug}</span>}
                      <span>{(it.notes || []).length} 条笔记</span>
                      {Boolean(it.shelved) && <span>已归档</span>}
                    </div>
                  </button>
                );
              })}
            </aside>

            {/* Right main reader & explorer */}
            <section className="lg:col-span-8 flex flex-col gap-4" aria-label="想法正文与探索">
              {!selected ? (
                <div className="r6-card r6-muted">从左侧选择一条想法进行阅读与追记。</div>
              ) : (
                <>
                  <article className="r6-card">
                    {!editing ? (
                      <>
                        <div className="r6-card-head">
                          <div className="min-w-0">
                            <h2 className="text-lg font-semibold">{selected.title}</h2>
                            <div className="flex flex-wrap items-center gap-2 mt-1 text-xs text-faint">
                              {selected.stage && <span className="r6-pill">{selected.stage}</span>}
                              {selected.project_slug && (
                                <Link to={`/projects/${selected.project_slug}`} className="hover:underline">
                                  关联项目：{selected.project_slug} ↗
                                </Link>
                              )}
                              {selected.updated_at && <span>更新于 {selected.updated_at.slice(0, 16).replace('T', ' ')}</span>}
                            </div>
                          </div>
                          <div className="flex flex-wrap gap-1.5">
                            <button type="button" className="r6-btn r6-btn-sm" onClick={startEdit}>编辑</button>
                            <button type="button" className="r6-btn r6-btn-sm" disabled={busy} onClick={handleToggleArchive}>
                              {selected.shelved ? '恢复' : '归档'}
                            </button>
                          </div>
                        </div>

                        <div className="text-sm leading-7 whitespace-pre-wrap" style={{ color: 'rgb(var(--c-ink))' }}>
                          {selected.body || selected.summary || '尚未填写正文。点击「编辑」补充完整思路。'}
                        </div>
                      </>
                    ) : (
                      <form className="flex flex-col gap-3" onSubmit={handleUpdate}>
                        <div className="r6-card-head" style={{ marginBottom: 4 }}>
                          <strong className="text-sm">编辑想法</strong>
                          <button type="button" className="r6-btn r6-btn-sm" onClick={() => setEditing(false)}>取消</button>
                        </div>
                        <input
                          className="r6-input"
                          required
                          placeholder="想法标题"
                          value={editTitle}
                          onChange={(e) => setEditTitle(e.target.value)}
                        />
                        <div className="grid grid-cols-1 sm:grid-cols-2 gap-2">
                          <select className="r6-select" value={editStage} onChange={(e) => setEditStage(e.target.value)}>
                            {STAGES.map((st) => <option key={st} value={st}>{st}</option>)}
                          </select>
                          <select className="r6-select" value={editProject} onChange={(e) => setEditProject(e.target.value)}>
                            <option value="">暂不关联项目</option>
                            {projects.map((p) => <option key={p.slug} value={p.slug}>{p.name}</option>)}
                          </select>
                        </div>
                        <textarea
                          className="r6-textarea"
                          rows={6}
                          placeholder="写下完整的背景、假设、思路与参考..."
                          value={editBody}
                          onChange={(e) => setEditBody(e.target.value)}
                        />
                        {actionErr && <div className="text-xs" style={{ color: 'rgb(var(--c-bad))' }}>{actionErr}</div>}
                        <div className="flex gap-2">
                          <button type="submit" className="r6-btn primary r6-btn-sm" disabled={busy}>保存修改</button>
                          <button type="button" className="r6-btn r6-btn-sm" onClick={() => setEditing(false)}>取消</button>
                        </div>
                      </form>
                    )}

                    {/* Exploration Notes */}
                    <div className="mt-5 pt-4 border-t border-[rgb(var(--c-line))]">
                      <div className="text-xs font-semibold text-dim mb-2">探索笔记（{(selected.notes || []).length}）</div>
                      {(selected.notes || []).length === 0 ? (
                        <p className="r6-muted mb-3">暂无探索笔记，可以在下方随手记录实验观察或反例。</p>
                      ) : (
                        <ul className="flex flex-col gap-2 mb-3">
                          {(selected.notes || []).map((note) => (
                            <li key={note.id} className="r6-list-item">
                              <div className="flex items-start justify-between gap-2 text-xs text-faint">
                                <time dateTime={note.date}>{note.date}</time>
                                <button type="button" className="r6-link-btn" disabled={busy} onClick={() => handleDeleteNote(note)}>删除</button>
                              </div>
                              <div className="text-sm mt-1 whitespace-pre-wrap">{note.text}</div>
                            </li>
                          ))}
                        </ul>
                      )}
                      <form onSubmit={handleAddNote} className="flex flex-col gap-2">
                        <textarea
                          className="r6-textarea"
                          rows={2}
                          required
                          placeholder="追加一条探索记录、灵感或验证观察..."
                          value={noteText}
                          onChange={(e) => setNoteText(e.target.value)}
                        />
                        <div className="flex items-center justify-between gap-2">
                          <span className="text-xs text-faint">纯本地持久化保存，无需调用模型。</span>
                          <button type="submit" className="r6-btn primary r6-btn-sm" disabled={busy || !noteText.trim()}>追加笔记</button>
                        </div>
                      </form>
                    </div>
                  </article>

                  {/* Auxiliary section: verification conversion & reusable clues (secondary, below reader!) */}
                  <section className="r6-card" aria-label="验证任务与跨项目线索">
                    <div className="r6-card-head">
                      <div>
                        <div className="text-sm font-semibold">验证与跨项目线索</div>
                        <div className="r6-muted">辅助探索：保留原想法前提下转入验证任务，或查已有能力复用。</div>
                      </div>
                      <button
                        type="button"
                        className="r6-btn r6-btn-sm"
                        disabled={projects.length === 0}
                        onClick={() => {
                          setConvertProject(selected.project_slug || projects[0]?.slug || '');
                          setConvertDue('');
                          setActionErr('');
                          convertRef.current?.showModal();
                        }}
                      >
                        转成验证任务 ↗
                      </button>
                    </div>

                    <form onSubmit={searchClues} className="flex flex-wrap gap-2 mb-3">
                      <input
                        type="search"
                        className="r6-input flex-1 min-w-[180px]"
                        placeholder="按关键词查找跨项目可复用能力..."
                        value={clueQuery}
                        onChange={(e) => setClueQuery(e.target.value)}
                      />
                      <button type="submit" className="r6-btn r6-btn-sm">查线索</button>
                    </form>

                    {clues.length === 0 ? (
                      <div className="r6-muted">当前关键词未匹配到跨项目线索。</div>
                    ) : (
                      <div className="grid grid-cols-1 sm:grid-cols-2 gap-2">
                        {clues.map((item) => (
                          <Link
                            key={item.slug}
                            to={`/projects/${item.slug}`}
                            className="r6-list-item"
                            style={{ textDecoration: 'none', color: 'inherit' }}
                          >
                            <div className="flex items-center justify-between gap-2">
                              <strong className="text-xs">{item.name} ↗</strong>
                              <span className="r6-pill unknown">{item.match_kind === 'capability_match' ? '能力匹配' : '参考'}</span>
                            </div>
                            <div className="r6-muted mt-1 line-clamp-2">
                              {item.capabilities[0]
                                ? `${item.capabilities[0].name}${item.capabilities[0].version ? ` v${item.capabilities[0].version}` : ''}`
                                : item.what}
                            </div>
                          </Link>
                        ))}
                      </div>
                    )}
                  </section>
                </>
              )}
            </section>
          </div>
        )}
      </div>

      {/* Create Idea dialog */}
      <dialog ref={createRef} className="r6-dialog" aria-labelledby="idea-create-title">
        <div className="r6-dialog-head">
          <h2 id="idea-create-title" className="text-base font-semibold">新建想法</h2>
          <button type="button" className="r6-btn r6-btn-sm" onClick={() => createRef.current?.close()}>取消</button>
        </div>
        <form onSubmit={handleCreate} className="flex flex-col gap-3">
          <input
            className="r6-input"
            required
            placeholder="想法标题"
            value={newTitle}
            onChange={(e) => setNewTitle(e.target.value)}
          />
          <div className="grid grid-cols-1 sm:grid-cols-2 gap-2">
            <select className="r6-select" value={newStage} onChange={(e) => setNewStage(e.target.value)}>
              {STAGES.map((st) => <option key={st} value={st}>{st}</option>)}
            </select>
            <select className="r6-select" value={newProject} onChange={(e) => setNewProject(e.target.value)}>
              <option value="">暂不关联项目</option>
              {projects.map((p) => <option key={p.slug} value={p.slug}>{p.name}</option>)}
            </select>
          </div>
          <textarea
            className="r6-textarea"
            rows={5}
            placeholder="写下你的想法、场景或待验证假设..."
            value={newBody}
            onChange={(e) => setNewBody(e.target.value)}
          />
          {actionErr && <div className="text-xs" style={{ color: 'rgb(var(--c-bad))' }}>{actionErr}</div>}
          <div className="r6-dialog-actions">
            <button type="button" className="r6-btn r6-btn-sm" onClick={() => createRef.current?.close()}>取消</button>
            <button type="submit" className="r6-btn primary r6-btn-sm" disabled={busy || !newTitle.trim()}>创建想法</button>
          </div>
        </form>
      </dialog>

      {/* Convert to verification task dialog */}
      <dialog ref={convertRef} className="r6-dialog" aria-labelledby="idea-convert-title">
        <div className="r6-dialog-head">
          <h2 id="idea-convert-title" className="text-base font-semibold">转成验证任务</h2>
          <button type="button" className="r6-btn r6-btn-sm" onClick={() => convertRef.current?.close()}>取消</button>
        </div>
        <p className="r6-muted mb-3">
          原想法「{selected?.title}」将被完整保留，仅幂等创建一个关联原版本的验证任务。
        </p>
        <form onSubmit={handleConvert} className="flex flex-col gap-3">
          <label className="flex flex-col gap-1 text-sm">
            <span>目标项目</span>
            <select className="r6-select" required value={convertProject} onChange={(e) => setConvertProject(e.target.value)}>
              {projects.map((p) => <option key={p.slug} value={p.slug}>{p.name}</option>)}
            </select>
          </label>
          <label className="flex flex-col gap-1 text-sm">
            <span>截止时间（可选）</span>
            <input className="r6-input" type="datetime-local" value={convertDue} onChange={(e) => setConvertDue(e.target.value)} />
          </label>
          {actionErr && <div className="text-xs" style={{ color: 'rgb(var(--c-bad))' }}>{actionErr}</div>}
          <div className="r6-dialog-actions">
            <button type="button" className="r6-btn r6-btn-sm" onClick={() => convertRef.current?.close()}>取消</button>
            <button type="submit" className="r6-btn primary r6-btn-sm" disabled={busy}>确认转入</button>
          </div>
        </form>
      </dialog>
    </Layout>
  );
}
