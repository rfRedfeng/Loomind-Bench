import { useRef, useState, type FormEvent } from 'react';
import { Link, useSearchParams } from 'react-router-dom';
import { request } from '../api';
import { useApi } from '../hooks/useApi';
import { r6Api } from '../r6/api';
import Cover, { type CoverSpec } from './Cover';

type Fields = { title: string; type: string; stage: string; project_slug: string; body: string };
type Note = { id: number; revision: number; date: string; source: string; text: string };
export type Idea = Fields & {
  slug: string; revision: number; summary: string; summary_source: string;
  updated_at: string; chars: number; shelved: number; source: string; cover?: CoverSpec | null;
  notes: Note[]; note_count: number;
};
type Project = { slug: string; name: string };
type Draft = Fields & { revision: number };
const blank: Draft = { title: '', type: '', stage: '想法', project_slug: '', body: '', revision: 0 };
const stages = ['想法', '构思中', '方案', '成稿', '待整理'];

// Only unsent form values live in memory. Scope them to this tab and identity,
// never serialize article text into URLs, history state or persistent storage.
const drafts = new Map<string, Draft>();
const notes = new Map<string, string>();
function useDraft<T>(store: Map<string, T>, key: string) {
  const [value, setValue] = useState(() => store.get(key));
  function save(next?: T) {
    if (next === undefined) store.delete(key);
    else store.set(key, next);
    setValue(next);
  }
  return [value, save] as const;
}

function message(error: unknown) {
  return error instanceof Error ? error.message : '操作未完成，请稍后重试。';
}
function conflict(error: unknown) {
  return error instanceof Error && 'status' in error && error.status === 409;
}
function operation(payload: Record<string, unknown>) {
  const request_id = 'idea-' + (globalThis.crypto?.randomUUID?.() || Date.now() + '-' + Math.random());
  return request<{ id: string }>('/api/v1/data/ideas/operations', {
    method: 'POST', body: JSON.stringify({ ...payload, request_id }),
  });
}

function ProjectOptions({ projects, current }: { projects: Project[]; current: string }) {
  return <>
    {current && !projects.some(p => p.slug === current) && <option value={current}>{current}</option>}
    {projects.map(p => <option key={p.slug} value={p.slug}>{p.name}</option>)}
  </>;
}

function Editor({ draft, change, done, cancel, idea, reload, categories }: {
  draft: Draft; change: (next: Draft) => void; done: (slug: string) => void; cancel: () => void;
  idea?: Idea; reload?: () => void; categories?: string[];
}) {
  const { data, error } = useApi(r6Api.collaboration);
  const [busy, setBusy] = useState(false);
  const [failure, setFailure] = useState('');
  const stale = !!idea && idea.revision !== draft.revision;
  async function submit(event: FormEvent) {
    event.preventDefault();
    if (busy || stale || !draft.title.trim()) return;
    setBusy(true);
    setFailure('');
    const { revision, ...fields } = draft;
    try {
      const result = await operation(idea ? {
        operation: 'update', id: idea.slug, expected_revision: revision,
        data: { ...fields, recompute_summary: fields.body !== idea.body && (!idea.summary || idea.summary_source === 'derived') },
      } : { operation: 'create', data: { ...fields, type: fields.type.trim() || '待整理' } });
      done(result.id);
    } catch (e) {
      if (conflict(e)) {
        setFailure(idea ? '版本已变化，草稿已保留。' : '这个标题已存在，请换个标题。');
        reload?.();
      } else setFailure(message(e));
    } finally { setBusy(false); }
  }
  return <form className="idea-form" onSubmit={submit}>
    {stale && idea && <div className="idea-box" role="alert">
      已有新版本（{draft.revision} → {idea.revision}）。请对照最新内容后再保存。
      <details open>
        <summary>查看最新内容</summary>
        <strong>{idea.title}</strong>
        <div>{idea.type} · {idea.stage} · {idea.project_slug || '未关联项目'}</div>
        <p className="idea-plain">{idea.body || idea.summary}</p>
      </details>
      <button type="button" className="r6-btn" onClick={() => {
        change({ ...draft, revision: idea.revision }); setFailure('');
      }}>已核对，保留我的草稿</button>
    </div>}
    <input className="r6-input" required aria-label="想法标题" placeholder="想法标题" maxLength={240}
      value={draft.title} onChange={e => change({ ...draft, title: e.target.value })} />
    <div className="idea-options">
      <input className="r6-input" aria-label="分类" placeholder="分类（默认待整理）" maxLength={200} list="idea-types"
        value={draft.type} onChange={e => change({ ...draft, type: e.target.value })} />
      <datalist id="idea-types">{categories?.map(c => <option key={c}>{c}</option>)}</datalist>
      <select className="r6-select" aria-label="阶段" value={draft.stage}
        onChange={e => change({ ...draft, stage: e.target.value })}>
        {stages.map(stage => <option key={stage}>{stage}</option>)}
      </select>
      <select className="r6-select" aria-label="关联项目" value={draft.project_slug}
        onChange={e => change({ ...draft, project_slug: e.target.value })}>
        <option value="">暂不关联项目</option>
        <ProjectOptions projects={data?.projects || []} current={draft.project_slug} />
      </select>
    </div>
    {error && <small>项目列表加载失败。{error}</small>}
    <textarea className="r6-textarea" rows={idea ? 12 : 6} aria-label="正文" maxLength={20000}
      placeholder="写下想法、背景或待验证的假设…" value={draft.body}
      onChange={e => change({ ...draft, body: e.target.value })} />
    {failure && <div role="alert">{failure}</div>}
    <div className="idea-group">
      <button type="submit" disabled={busy || stale || !draft.title.trim()} className="r6-btn primary">
        {idea ? '保存修改' : '创建想法'}
      </button>
      <button type="button" disabled={busy} className="r6-btn" onClick={cancel}>取消</button>
    </div>
  </form>;
}

export function CreateIdea({ principal, categories }: { principal: string; categories: string[] }) {
  const dialog = useRef<HTMLDialogElement>(null);
  const [draft, change] = useDraft(drafts, JSON.stringify([principal]));
  const [params, setParams] = useSearchParams();
  const [open, setOpen] = useState(false);
  return <>
    <button type="button" className="r6-btn idea-new"
      onClick={() => { setOpen(true); dialog.current?.showModal(); }}>＋ 新建想法</button>
    <dialog className="r6-dialog r6-dialog-wide" ref={dialog} aria-labelledby="new-idea"
      onClose={() => setOpen(false)}>
      <h2 id="new-idea">新建想法</h2>
      {open && <Editor draft={draft || blank} change={change} categories={categories}
        cancel={() => dialog.current?.close()} done={slug => {
          change();
          dialog.current?.close();
          const next = new URLSearchParams(params);
          next.set('id', slug);
          setParams(next, { state: { fromLibrary: true } });
        }} />}
    </dialog>
  </>;
}

function Verification({ idea, writable }: { idea: Idea; writable: boolean }) {
  const [query, setQuery] = useState(idea.title.slice(0, 12));
  const [search, setSearch] = useState(query);
  const clues = useApi(() => r6Api.discover(search, idea.project_slug || '', 4), [search, idea.project_slug]);
  const dialog = useRef<HTMLDialogElement>(null);
  const [projects, setProjects] = useState<Project[]>([]);
  const [project, setProject] = useState('');
  const [due, setDue] = useState('');
  const [busy, setBusy] = useState(false);
  const [failure, setFailure] = useState('');
  const [result, setResult] = useState<Awaited<ReturnType<typeof r6Api.convertIdea>>>();
  async function open() {
    setFailure('');
    setBusy(true);
    dialog.current?.showModal();
    try {
      const { projects } = await r6Api.collaboration();
      setProjects(projects);
      setProject(projects.find(p => p.slug === idea.project_slug)?.slug || projects[0]?.slug || '');
      if (!projects.length) setFailure('暂时没有可用的项目。');
    } catch (e) { setFailure(message(e)); }
    finally { setBusy(false); }
  }
  async function convert(event: FormEvent) {
    event.preventDefault();
    if (busy || !project) return;
    setBusy(true);
    setFailure('');
    try {
      setResult(await r6Api.convertIdea(idea.slug, project, due ? due + ':00+08:00' : ''));
      setDue('');
      dialog.current?.close();
    } catch (e) { setFailure(message(e)); }
    finally { setBusy(false); }
  }
  return <section className="idea-box" aria-label="验证与跨项目线索">
    <div className="idea-line">
      <h2>验证与跨项目线索</h2>
      {writable && <button className="r6-btn" onClick={open} disabled={busy}>转成验证任务 ↗</button>}
    </div>
    {result && <div role="status">{result.duplicate ? '已存在对应验证任务' : '已创建验证任务'} {result.task_id}　
      <Link className="idea-link" to={'/collaboration?' + new URLSearchParams({
        project: result.project_slug, task: result.task_id, wf: result.workflow_id,
      })}>查看验证任务 →</Link>
    </div>}
    <form className="idea-group" onSubmit={e => { e.preventDefault(); setSearch(query.trim()); }}>
      <input className="r6-input" type="search" aria-label="搜索跨项目线索" value={query}
        onChange={e => setQuery(e.target.value)} placeholder="查找跨项目能力…" />
      <button className="r6-btn">查线索</button>
    </form>
    {clues.error && <small role="alert">{clues.error}</small>}
    {clues.data?.projects.length === 0 && <small>没有匹配的跨项目线索。</small>}
    {clues.data?.projects.map(item => {
      const cap = item.capabilities[0];
      return <Link key={item.slug} to={'/projects/' + encodeURIComponent(item.slug)} className="idea-clue">
        <strong>{item.name} ↗</strong> · {item.match_kind === 'capability_match' ? '能力匹配' : '参考'}
        <small>{cap ? cap.name + (cap.version ? ' v' + cap.version : '') : item.what}</small>
      </Link>;
    })}
    <dialog ref={dialog} className="r6-dialog" aria-labelledby="convert-idea">
      <h2 id="convert-idea">转成验证任务</h2>
      <p>保留原想法「{idea.title}」，在项目中建立验证任务。</p>
      <form className="idea-form" onSubmit={convert}>
        <label>目标项目<select className="r6-select" required value={project} onChange={e => setProject(e.target.value)}>
          <ProjectOptions projects={projects} current={project} />
        </select></label>
        <label>截止时间（可选，北京时间）<input className="r6-input" type="datetime-local" value={due}
          onChange={e => setDue(e.target.value)} /></label>
        {failure && <div role="alert">{failure}</div>}
        <div className="idea-group">
          <button className="r6-btn primary" disabled={busy || !project}>确认转入</button>
          <button type="button" className="r6-btn" onClick={() => dialog.current?.close()}>取消</button>
        </div>
      </form>
    </dialog>
  </section>;
}

export function IdeaReader({ idea, principal, writable, reload }: {
  idea: Idea; principal: string; writable: boolean; reload: () => void;
}) {
  const key = JSON.stringify([principal, idea.slug]);
  const [draft, change] = useDraft(drafts, key);
  const [note, setNote] = useDraft(notes, key);
  const [busy, setBusy] = useState(false);
  const [failure, setFailure] = useState('');
  const [notice, setNotice] = useState('');
  const [params] = useSearchParams();
  function edit() {
    const { title, type, stage, project_slug, body, revision } = idea;
    change({ title, type, stage, project_slug: project_slug || '', body: body || '', revision });
    setNotice('');
    setFailure('');
  }
  async function apply(action: string, item?: Note) {
    if (busy) return;
    setBusy(true);
    setFailure('');
    setNotice('');
    try {
      await operation({
        operation: action, id: idea.slug, expected_revision: item?.revision ?? idea.revision,
        data: item ? { note_id: item.id } : action === 'add_note' ? { text: note?.trim() } : {},
      });
      if (action === 'add_note') setNote();
      setNotice(({ add_note: '已追加补记', delete_note: '已删除补记', archive: '已搁置', restore: '已恢复' } as Record<string, string>)[action]);
      reload();
    } catch (e) {
      setFailure(conflict(e) ? '内容已更新，请核对后重试。' : message(e));
      if (conflict(e)) reload();
    } finally { setBusy(false); }
  }
  const same = new URLSearchParams(params);
  for (const name of ['q', 'stage', 'id', 'slug', 'page']) same.delete(name);
  same.set('type', idea.type);
  return <>
    <div className="idea-line idea-reader-tools">
      <div className="idea-cap">{idea.type} · {idea.stage}{!!idea.shelved && ' · 已搁置'}</div>
      {writable && !draft && <div className="idea-group">
        <button className="r6-btn" onClick={edit} disabled={busy}>编辑</button>
        <button className="r6-btn" disabled={busy} onClick={() => apply(idea.shelved ? 'restore' : 'archive')}>
          {idea.shelved ? '恢复' : '搁置'}
        </button>
      </div>}
    </div>
    <h1 tabIndex={-1} id="idea-heading">{idea.title}</h1>
    <small>更新于 {idea.updated_at.slice(0, 16).replace('T', ' ')} · {idea.chars.toLocaleString('zh-CN')} 字
      {idea.source && ' · 来源 ' + idea.source}</small>
    {draft && writable ? <Editor idea={idea} draft={draft} change={change} reload={reload}
      done={() => { change(); setNotice('已保存修改'); reload(); }} cancel={() => change()} /> : <>
      {idea.cover && <div className="idea-reader-art"><Cover cover={idea.cover} title={idea.title} /></div>}
      {idea.body && idea.summary && idea.summary_source === 'user' && !idea.body.startsWith(idea.summary) &&
        <p className="idea-abstract">{idea.summary}</p>}
      <div className="idea-plain">{idea.body || idea.summary || '尚未填写正文。'}</div>
    </>}
    <section className="idea-box" aria-label="探索笔记">
      <div className="idea-line">
        <h2>补记 · {idea.notes.length}</h2>
        {idea.project_slug ? <Link className="idea-link" to={'/projects/' + encodeURIComponent(idea.project_slug)}>
          关联项目 {idea.project_slug} ↗
        </Link> : <Link className="idea-link" to={'?' + same}>同类想法 →</Link>}
      </div>
      {notice && <div role="status">{notice}</div>}
      {failure && <div role="alert">{failure}</div>}
      {writable && <form className="idea-form" onSubmit={e => { e.preventDefault(); void apply('add_note'); }}>
        <textarea className="r6-textarea" id="idea-note" aria-label="追加笔记" placeholder="补充观察、反例或灵感…"
          maxLength={20000} required rows={2} value={note || ''} disabled={busy}
          onChange={e => setNote(e.target.value || undefined)} />
        <button className="r6-btn primary" disabled={!note?.trim() || busy}>追加笔记</button>
      </form>}
      <ul>{idea.notes.map(item => <li className="idea-note" key={item.id}>
        <div className="idea-line">
          <small>{item.date}{item.source && ' · 来源 ' + item.source}</small>
          {writable && <button className="idea-link" disabled={busy} onClick={() => {
            if (window.confirm('删除这条补记？')) void apply('delete_note', item);
          }}>删除</button>}
        </div>
        <p>{item.text}</p>
      </li>)}</ul>
    </section>
    <Verification idea={idea} writable={writable} />
  </>;
}
