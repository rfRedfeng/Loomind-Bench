import { useCallback, useEffect, useRef, useState, type FormEvent } from 'react';
import { Link } from 'react-router-dom';
import { request } from '../api';
import { r6Api } from './api';
import './r6.css';

type IdeaItem = { slug: string; title: string; summary?: string; stage?: string; project_slug?: string };
type ProjectOpt = { slug: string; name: string };
type DiscoverItem = {
  slug: string;
  name: string;
  what: string;
  match_kind: string;
  capabilities: Array<{ id: string; name: string; version?: string; artifact_id?: string; limitations?: string; rationale?: string }>;
  verified_artifacts: Array<{ id: string; label: string; version: string }>;
};

export default function IdeaR6Panel() {
  const [ideas, setIdeas] = useState<IdeaItem[]>([]);
  const [projects, setProjects] = useState<ProjectOpt[]>([]);
  const [clues, setClues] = useState<DiscoverItem[]>([]);
  const [query, setQuery] = useState('');
  const [dialogIdea, setDialogIdea] = useState<IdeaItem | null>(null);
  const [targetProject, setTargetProject] = useState('');
  const [due, setDue] = useState('');
  const [busy, setBusy] = useState(false);
  const [notice, setNotice] = useState<{ text: string; link?: string } | null>(null);
  const [err, setErr] = useState('');
  const dialogRef = useRef<HTMLDialogElement>(null);

  useEffect(() => {
    request<{ ideas?: IdeaItem[]; data?: IdeaItem[] }>('/api/v1/ideas').then(res => {
      const list = Array.isArray(res) ? res : (res.ideas || res.data || []);
      setIdeas(list);
    }).catch(() => {});
    r6Api.collaboration().then(res => {
      setProjects(res.projects || []);
      if (res.projects?.[0]) setTargetProject(res.projects[0].slug);
    }).catch(() => {});
    r6Api.discover('', '', 4).then(res => setClues(res.projects || [])).catch(() => {});
  }, []);

  const searchClues = useCallback(async (e?: FormEvent) => {
    e?.preventDefault();
    try {
      const res = await r6Api.discover(query.trim(), '', 4);
      setClues(res.projects || []);
    } catch {
      setClues([]);
    }
  }, [query]);

  const openConvert = (idea: IdeaItem) => {
    setDialogIdea(idea);
    setTargetProject(idea.project_slug || projects[0]?.slug || '');
    setDue('');
    setErr('');
    dialogRef.current?.showModal();
  };

  const handleConvert = async (e: FormEvent) => {
    e.preventDefault();
    if (!dialogIdea || !targetProject) return;
    setBusy(true);
    setErr('');
    try {
      const res = await r6Api.convertIdea(dialogIdea.slug, targetProject, due ? `${due}:00+08:00` : '');
      dialogRef.current?.close();
      setNotice({
        text: res.duplicate ? `已存在对应验证任务 ${res.task_id}（未重复创建）` : `已转成验证任务 ${res.task_id}（原想法已保留）`,
        link: `/collaboration?project=${encodeURIComponent(res.project_slug)}&task=${encodeURIComponent(res.task_id)}&wf=${encodeURIComponent(res.workflow_id)}`,
      });
    } catch (ex) {
      setErr(ex instanceof Error ? ex.message : '转换失败');
    } finally {
      setBusy(false);
    }
  };

  if (ideas.length === 0 && clues.length === 0) return null;

  return (
    <section className="r6-card r6-panel-host mb-5" aria-label="关联线索与验证任务转换">
      <div className="r6-card-head">
        <div className="r6-card-title">关联线索与验证任务</div>
        <form onSubmit={searchClues} className="flex flex-wrap items-center gap-2">
          <input
            className="r6-input"
            type="search"
            placeholder="查跨项目能力线索..."
            value={query}
            onChange={e => setQuery(e.target.value)}
            enterKeyHint="search"
            aria-label="搜索跨项目线索"
          />
          <button type="submit" className="r6-btn">查找</button>
        </form>
      </div>

      {notice && (
        <div className="r6-handoff-item mb-3" role="status">
          <div className="flex flex-wrap items-center justify-between gap-2 text-sm">
            <span>{notice.text}</span>
            {notice.link && <Link className="r6-btn primary" to={notice.link}>查看任务 ↗</Link>}
          </div>
        </div>
      )}

      <div className="r6-two-col">
        <div className="flex flex-col gap-2">
          <div className="r6-muted font-semibold">可转入验证的想法（{ideas.length}）</div>
          {ideas.length === 0 ? (
            <div className="r6-muted">暂无想法记录。</div>
          ) : ideas.slice(0, 6).map(idea => (
            <div key={idea.slug} className="r6-list-item">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <strong className="text-sm">{idea.title}</strong>
                <button type="button" className="r6-btn" disabled={projects.length === 0} onClick={() => openConvert(idea)}>
                  转成验证任务 ↗
                </button>
              </div>
              {idea.summary && <div className="r6-muted">{idea.summary}</div>}
            </div>
          ))}
        </div>

        <div className="flex flex-col gap-2">
          <div className="r6-muted font-semibold">跨项目可复用线索（{clues.length}）</div>
          {clues.length === 0 ? (
            <div className="r6-muted">未匹配到可用线索。</div>
          ) : clues.map(item => (
            <div key={item.slug} className="r6-list-item">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <Link className="font-medium text-sm hover:underline" to={`/projects/${item.slug}`}>
                  {item.name} ↗
                </Link>
                <span className="r6-pill unknown">{item.match_kind === 'capability_match' ? '能力匹配' : '参考线索'}</span>
              </div>
              {item.capabilities[0] && (
                <div className="r6-muted">
                  {item.capabilities[0].name}{item.capabilities[0].version ? ` v${item.capabilities[0].version}` : ''}
                  {item.capabilities[0].limitations ? ` · 限制：${item.capabilities[0].limitations}` : ''}
                </div>
              )}
              {!item.capabilities[0] && item.what && <div className="r6-muted">{item.what}</div>}
            </div>
          ))}
        </div>
      </div>

      <dialog ref={dialogRef} className="r6-dialog" aria-labelledby="r6-convert-title">
        <div className="r6-dialog-head">
          <h2 id="r6-convert-title" className="text-base font-semibold">转成验证任务</h2>
          <button type="button" className="r6-btn" onClick={() => dialogRef.current?.close()}>取消</button>
        </div>
        <p className="r6-muted mb-3">
          原想法「{dialogIdea?.title}」将被完整保留，仅幂等创建一个关联原版本的验证任务。
        </p>
        <form onSubmit={handleConvert} className="flex flex-col gap-3">
          <label className="flex flex-col gap-1 text-sm">
            <span>目标项目</span>
            <select className="r6-select" required value={targetProject} onChange={e => setTargetProject(e.target.value)}>
              {projects.map(p => <option key={p.slug} value={p.slug}>{p.name}</option>)}
            </select>
          </label>
          <label className="flex flex-col gap-1 text-sm">
            <span>截止时间（可选）</span>
            <input className="r6-input" type="datetime-local" value={due} onChange={e => setDue(e.target.value)} />
          </label>
          {err && <div className="text-xs" style={{ color: 'rgb(var(--c-bad))' }}>{err}</div>}
          <div className="r6-dialog-actions">
            <button type="button" className="r6-btn" onClick={() => dialogRef.current?.close()}>取消</button>
            <button type="submit" className="r6-btn primary" aria-busy={busy} disabled={busy}>确认转入</button>
          </div>
        </form>
      </dialog>
    </section>
  );
}
