import { useEffect, useLayoutEffect, useState } from 'react';
import { Link, useLocation, useNavigate, useSearchParams } from 'react-router-dom';
import { request } from '../api';
import Layout from '../components/Layout';
import { ErrorBox, Loading } from '../components/States';
import { useApi } from '../hooks/useApi';
import { useLiveRefresh } from '../hooks/useLiveRefresh';
import { formatMonthDay, Icon } from '../r5/ui';
import Cover, { type CoverSpec } from '../r8/Cover';
import { CreateIdea, IdeaReader, type Idea } from '../r8/IdeaReader';
import '../r6/r6.css';
import '../r8/ideas.css';

type Card = Omit<Idea, 'notes' | 'body' | 'source' | 'summary_source'> & { cover?: CoverSpec | null };
type Access = { can_write: boolean; principal_id: string };
type Library = Access & {
  featured: Card | null;
  records: Card[];
  categories: { name: string; count: number }[];
  stages: string[];
  total: number;
  remaining: number;
  page: number;
  pages: number;
  limit: number;
};
const API = '/api/v1/r8/ideas';
const filters = ['q', 'type', 'stage', 'shelved', 'page'];

function updated(params: URLSearchParams, changes: Record<string, string>) {
  const next = new URLSearchParams(params);
  for (const [key, value] of Object.entries(changes)) {
    if (value) next.set(key, value);
    else next.delete(key);
  }
  return next;
}

// Restore after asynchronous rendering, including a trip to a project and back.
const positions = new Map<string, { y: number; focus: string }>();
function useReadingPosition(ready: boolean) {
  const { key } = useLocation();
  useLayoutEffect(() => {
    if (!ready) return;
    const position = positions.get(key);
    const target = position?.focus && document.getElementById(position.focus);
    if (document.activeElement === document.body) {
      (target || document.getElementById('idea-heading'))?.focus({ preventScroll: true });
    }
    window.scrollTo(0, position?.y ?? 0);
    return () => {
      if (positions.size >= 100) positions.delete(positions.keys().next().value!);
      positions.set(key, { y: window.scrollY, focus: document.activeElement?.id || '' });
    };
  }, [key, ready]);
}

function countLabel(idea: Card) {
  return idea.chars ? idea.chars.toLocaleString('zh-CN') + ' 字' : idea.summary ? '仅摘要' : '仅标题';
}

function CardLink({ idea, featured = false }: { idea: Card; featured?: boolean }) {
  const [params] = useSearchParams();
  const categoryColors: Record<string, string> = {
    技术思考: 'blue', 文章构思: 'mint', 生活记录: 'gold', 待整理: 'purple', 社会观察: 'rose',
  };
  const to = '?' + updated(params, { id: idea.slug });
  const linkProps = { to, state: { fromLibrary: true }, id: 'idea-card-' + idea.slug };
  const meta = <small>
    {countLabel(idea)}{idea.note_count > 0 && ' · ' + idea.note_count + ' 条补记'}
  </small>;
  const date = <time dateTime={idea.updated_at} title={idea.updated_at}>{formatMonthDay(idea.updated_at)}</time>;
  if (featured) return (
    <article className="idea-feature">
      {idea.cover && <div className="idea-art"><Cover cover={idea.cover} title={idea.title} /></div>}
      <div className="idea-story">
        <div className="idea-cap">
          <Icon name="doc" />最近更新　·　{idea.type}<span className="idea-stage">{idea.stage}</span>
        </div>
        <h2>{idea.title}</h2>
        {idea.summary && <p>{idea.summary}</p>}
        <div className="idea-line idea-foot">
          <Link {...linkProps} className="r6-btn primary">阅读全文　→</Link>
          <div>{date} · {meta}</div>
        </div>
      </div>
    </article>
  );
  return (
    <Link {...linkProps} className="idea-leaf" data-tone={categoryColors[idea.type]}>
      <div className="idea-cap">
        {idea.type}<small>· {idea.stage}{!!idea.shelved && ' · 已搁置'}</small>
      </div>
      <h3>{idea.title}</h3>
      <p>{idea.summary || (idea.project_slug && '关联 · ' + idea.project_slug)}</p>
      <div className="idea-line">{date}{meta}</div>
    </Link>
  );
}

function IdeaLibrary() {
  const [params, setParams] = useSearchParams();
  const q = params.get('q') || '';
  const category = params.get('type') || '';
  const stage = params.get('stage') || '';
  const shelved = params.get('shelved') || '';
  const [input, setInput] = useState(q);
  const [composing, setComposing] = useState(false);
  const query = new URLSearchParams();
  for (const key of filters) if (params.get(key)) query.set(key, params.get(key)!);
  const path = API + '?' + query;
  const { data, error, reload } = useApi(
    async () => ({ path, result: await request<Library>(path) }), [path]);
  useLiveRefresh(reload);
  const library = !error && data?.path === path ? data.result : null;
  useReadingPosition(!!library);
  const change = (patch: Record<string, string>) =>
    setParams(updated(params, { page: '', ...patch }));
  useEffect(() => setInput(q), [q]);
  useEffect(() => {
    if (input === q || composing) return;
    const timer = window.setTimeout(() => {
      setParams(updated(params, { q: input, page: '' }), { replace: true });
    }, 220);
    return () => window.clearTimeout(timer);
  }, [input, composing, q, params, setParams]);

  const categories = library?.categories || [];
  const all = categories.reduce((n, c) => n + c.count, 0);
  const start = library ? (library.page - 1) * library.limit : 0;
  const filterBy = (type: string, count: number, label = type) => (
    <button key={type} type="button" className="idea-pill" aria-pressed={category === type}
      onClick={() => change({ type })}>{label}<b>{count}</b></button>
  );
  return <>
    <header className="idea-line idea-header">
      <div className="idea-group">
        <h1 id="idea-heading" tabIndex={-1}>想法</h1>
        <small role="status">{library && <>共 {library.total} 条 · {category ? (library.total ? 1 : 0) : categories.length} 个分类</>}</small>
      </div>
      <label className="idea-search">
        <svg width="16" height="16" viewBox="0 0 20 20" stroke="currentColor" strokeWidth="1.6" fill="none" aria-hidden="true">
          <circle cx="8.5" cy="8.5" r="6.5" /><path d="m14 14 5 5" />
        </svg>
        <input type="search" maxLength={500} aria-label="搜索想法" placeholder="搜索标题、正文、分类或项目"
          value={input} onChange={e => setInput(e.target.value)}
          onCompositionStart={() => setComposing(true)}
          onCompositionEnd={e => { setComposing(false); setInput(e.currentTarget.value); }} />
      </label>
      {library?.can_write && <CreateIdea key={library.principal_id} principal={library.principal_id}
        categories={categories.map(c => c.name)} />}
    </header>
    {error && <ErrorBox message={error} onRetry={reload} />}
    {!error && !library && <Loading what="载入想法" />}
    {library && <>
      {library.featured && <CardLink idea={library.featured} featured />}
      <section aria-label="想法库">
        <div className="idea-line idea-tools">
          <div className="idea-group">
            <h2>想法库</h2>
            {library.remaining < library.total && <small>其余 {library.remaining} 条</small>}
          </div>
          <div className="idea-pills">
            {filterBy('', all, '全部')}
            {categories.slice(0, 3).map(c => filterBy(c.name, c.count))}
            {(categories.length > 3 || category && !categories.some(c => c.name === category)) &&
              <select aria-label="更多想法分类" value={categories.slice(0, 3).some(c => c.name === category) ? '' : category}
                onChange={e => change({ type: e.target.value })}>
                <option value="">更多分类</option>
                {categories.slice(3).map(c => <option key={c.name} value={c.name}>{c.name} {c.count}</option>)}
                {category && !categories.some(c => c.name === category) && <option value={category}>{category} 0</option>}
              </select>}
            <select aria-label="按阶段筛选" value={stage} onChange={e => change({ stage: e.target.value })}>
              <option value="">全部阶段</option>
              {[...new Set([...library.stages, stage])].filter(Boolean).map(s => <option key={s}>{s}</option>)}
            </select>
            <select aria-label="搁置筛选" value={shelved} onChange={e => change({ shelved: e.target.value })}>
              <option value="">未搁置</option><option value="all">含已搁置</option><option value="only">仅已搁置</option>
            </select>
          </div>
        </div>
        {library.total === 0 && <div className="idea-box">
          {q || category || stage || shelved ? <>没有匹配的想法。 <button className="r6-btn"
            onClick={() => change({ q: '', type: '', stage: '', shelved: '' })}>清除筛选</button></> :
            '暂时没有未搁置的想法。'}
        </div>}
        <div className="idea-shelf">
          {library.records.map(idea => <CardLink key={idea.slug} idea={idea} />)}
        </div>
        {library.pages > 1 && <nav className="idea-pager" aria-label="想法分页">
          <button className="r6-btn" aria-label="上一页" disabled={library.page <= 1}
            onClick={() => change({ page: String(library.page - 1) })}>‹</button>
          <small>{start + 1} – {start + library.records.length} / {library.remaining}</small>
          <button className="r6-btn" aria-label="下一页" disabled={library.page >= library.pages}
            onClick={() => change({ page: String(library.page + 1) })}>›</button>
        </nav>}
      </section>
    </>}
  </>;
}

function Reading({ slug }: { slug: string }) {
  const [params] = useSearchParams();
  const navigate = useNavigate();
  const location = useLocation();
  const { data, error, reload } = useApi(
    () => request<Access & { idea: Idea }>(API + '/' + encodeURIComponent(slug)), [slug]);
  useLiveRefresh(reload);
  useReadingPosition(!!data && !error);
  const back = () => location.state?.fromLibrary ? navigate(-1)
    : navigate({ search: updated(params, { id: '', slug: '' }).toString() });
  return <article className="idea-article">
    <button type="button" className="idea-link" onClick={back}>← 想法库</button>
    {error ? <ErrorBox message={error} onRetry={reload} /> : data ?
      <IdeaReader key={data.principal_id} principal={data.principal_id} idea={data.idea}
        writable={data.can_write} reload={reload} /> : <Loading what="载入正文" />}
  </article>;
}

export default function IdeasPage() {
  const [params] = useSearchParams();
  const slug = params.get('id') || params.get('slug');
  return <Layout><div className="r8-ideas">
    {slug ? <Reading key={slug} slug={slug} /> : <IdeaLibrary />}
  </div></Layout>;
}
