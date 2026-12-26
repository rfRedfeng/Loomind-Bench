import { type ReactNode } from 'react';
import { Link } from 'react-router-dom';
import Layout from '../components/Layout';
import { ErrorBox, Loading } from '../components/States';
import { useApi } from '../hooks/useApi';
import { useLiveRefresh } from '../hooks/useLiveRefresh';
import { isStatic, readPage } from '../page-system/transport';
import ComponentBoundary from '../page-system/ComponentBoundary';
import Widget from '../page-system/Widget';
import WidgetHeading from '../page-system/WidgetHeading';
import { resolveBinding } from '../page-system/validation';
import { r5Api, type R5Home, type TimelineRow } from './api';
import {
  Icon, StateMessage, addDays, dayDiff, dueLabel, dueState,
  dueStateLabel, formatDateTime, formatMonthDay, formatWeekday,
} from './ui';

const KIND_LABEL: Record<string, string> = {
  personal: '日程',
  delivery: '交付',
  review: '审阅',
  verification: '验证',
  handoff: '交接',
  deadline: '截止',
  task: '任务',
};

function TimelineGrid({ timeline, today }: { timeline: NonNullable<R5Home['timeline']>; today: string }) {
  const days: string[] = [];
  let cursor = timeline.start_date;
  for (let i = 0; i < 10 && cursor <= timeline.end_date; i++) {
    days.push(cursor);
    cursor = addDays(cursor, 1);
  }
  if (!days.length) return <StateMessage>尚未设置交付时间线。</StateMessage>;
  const indexOf = (dateStr: string) => dayDiff(dateStr, days[0]);
  const rows: TimelineRow[] = timeline.rows || [];
  return (
    <div className="r5-timeline-scroll">
      <table className="r5-timeline" aria-label={`${formatMonthDay(timeline.start_date)} 至 ${formatMonthDay(timeline.end_date)} 交付时间线`}>
        <thead>
          <tr>
            <th scope="col" className="r5-tl-corner">项目 / 负责人</th>
            {days.map((d) => (
              <th key={d} scope="col" className={`r5-tl-day ${d === today ? 'is-today' : ''}`}>
                <time dateTime={d}>
                  <span>{d === today ? '今天' : formatWeekday(d, 'short')}</span>
                  <strong>{Number(d.slice(8, 10))}</strong>
                </time>
              </th>
            ))}
          </tr>
        </thead>
        <tbody>
          {rows.length === 0 && (
            <tr><td className="r5-tl-empty" colSpan={days.length + 1}>近 7 天没有排定交付期限。</td></tr>
          )}
          {rows.map((row, rowIndex) => {
            const covered = new Set<number>();
            const cells: ReactNode[] = [];
            for (let i = 0; i < days.length; i++) {
              if (covered.has(i)) continue;
              const bar = row.bars.find((b) => indexOf(b.start_date) === i);
              if (!bar) {
                cells.push(<td key={i} className="r5-tl-cell" />);
                continue;
              }
              const startIdx = Math.max(0, indexOf(bar.start_date));
              const endIdx = Math.max(startIdx, Math.min(days.length - 1, indexOf(bar.end_date)));
              const span = endIdx - startIdx + 1;
              for (let j = startIdx; j <= endIdx; j++) covered.add(j);
              cells.push(
                <td key={i} colSpan={span} className="r5-tl-cell">
                  <Link
                    to={`/projects/${row.project_slug}`}
                    className={`r5-tl-bar tone-${bar.tone} v${rowIndex % 3}`}
                    title={`${bar.title} · ${dueStateLabel(bar.due_delivery || bar.due_review, today)}`}
                  >
                    <span className="r5-tl-bar-title">{bar.title}</span>
                    <Icon name="flag" size={13} />
                  </Link>
                </td>,
              );
            }
            const primaryBar = row.bars[0];
            const rowState = primaryBar ? dueState(primaryBar.due_delivery || primaryBar.due_review, today) : 'unset';
            const rowStateText = rowState === 'overdue' ? '已逾期' : rowState === 'today' ? '今天' : rowState === 'future' ? '未来' : '未设期限';
            const shortName = row.project_name.split(' · ')[0] || row.project_name;
            return (
              <tr key={row.project_slug}>
                <th scope="row">
                  <div className="r5-tl-project" title={row.project_name}>{shortName}</div>
                  <div className="r5-tl-owner">
                    <span>{row.owner ? `${row.owner} 负责` : '负责人未定'}</span>
                    <span className={`r5-tl-state r5-tl-state-${rowState}`}>{rowStateText}</span>
                  </div>
                </th>
                {cells}
              </tr>
            );
          })}
        </tbody>
      </table>
    </div>
  );
}

function HomeContent({ data }: { data: R5Home }) {
  const { featured, timeline, today, scene } = data;
  const featuredDoc = data.featured_doc || featured?.doc || null;
  const weekEnd = timeline?.end_date || addDays(today, 6);
  const unscheduled = timeline?.unscheduled || [];
  const homeTitle = scene?.home_title || '今日总览';
  const briefLabel = scene?.home_brief_label || '当前简报';

  const projectRows = data.all_projects && data.all_projects.length > 0
    ? data.all_projects
    : [featured, ...(data.projects || [])].filter(Boolean).map((c) => ({
      slug: c!.slug, name: c!.name, status: c!.status, domain: c!.domain, owner: c!.owner,
      brief_short: c!.brief_short || c!.what || '', current_step: c!.current_step || '',
      due_delivery: c!.due_delivery || '', image_url: c!.image_url || '',
      is_main: Boolean(c!.is_main), doc_review_pending: Boolean(c!.doc && c!.doc.review_status === 'pending'),
    }));
  const totalProjects = data.total_projects ?? projectRows.length;
  const decisionsOpen = data.decisions_open || [];
  const recentEvents = data.recent_events || [];
  const ideasRecent = data.ideas_recent || [];
  const upcoming = data.upcoming_schedule || [];
  const collab = data.collab_summary;
  const pendingCount = (collab?.pending_submissions?.length || 0) + (collab?.draft_count || 0) + (featuredDoc?.review_status === 'pending' ? 1 : 0);
  const workingCount = collab?.state_counts?.working ?? 0;
  const claimedCount = collab?.state_counts?.claimed ?? 0;
  const unknownCount = collab?.state_counts?.unknown ?? 0;
  const conflictCount = collab?.conflict_count ?? 0;

  return (
    <div className="r5-page r5-home">
      <header className="r5-home-head">
        <div className="min-w-0">
          <h1>{homeTitle}</h1>
          <p className="r5-home-brief">{data.headline || '还没有可展示的当前简报。'}</p>
          <div className="r5-home-brief-meta">
            <span className="r5-pill">{briefLabel}</span>
            {data.as_of && <time dateTime={data.as_of}>截至 {formatDateTime(data.as_of)}</time>}
            {featured?.brief_legacy && <span className="r5-legacy-chip">旧简介回退 · 待核对</span>}
          </div>
        </div>
        <span className="r5-date-label">
          <Icon name="calendar" size={17} />
          <time dateTime={today}>{formatMonthDay(today)} <span>{formatWeekday(today)}</span></time>
        </span>
      </header>

      {/* Compact global KPI strip */}
      <section className="grid grid-cols-2 sm:grid-cols-4 gap-3" aria-label="全局状态概览">
        <Link to="/projects" className="r5-materials-card hover:border-[rgb(var(--c-accent))] transition-colors" style={{ textDecoration: 'none' }}>
          <div className="text-xs text-faint">活跃项目</div>
          <div className="text-xl font-semibold mt-1">{totalProjects}</div>
        </Link>
        <Link to={decisionsOpen[0] ? `/projects/${decisionsOpen[0].project_slug}#documents` : '/projects'} className="r5-materials-card hover:border-[rgb(var(--c-accent))] transition-colors" style={{ textDecoration: 'none' }}>
          <div className="text-xs text-faint">待拍板决定</div>
          <div className="text-xl font-semibold mt-1" style={decisionsOpen.some(d => d.blocking) ? { color: 'rgb(var(--c-bad))' } : undefined}>
            {decisionsOpen.length}
          </div>
        </Link>
        <Link to="/collaboration" className="r5-materials-card hover:border-[rgb(var(--c-accent))] transition-colors" style={{ textDecoration: 'none' }}>
          <div className="text-xs text-faint">待审阅 / 待验收</div>
          <div className="text-xl font-semibold mt-1">{pendingCount}</div>
        </Link>
        <Link to="/collaboration" className="r5-materials-card hover:border-[rgb(var(--c-accent))] transition-colors" style={{ textDecoration: 'none' }}>
          <div className="text-xs text-faint">协作状态</div>
          <div className="text-sm font-semibold mt-1.5 flex flex-wrap gap-x-2 gap-y-1">
            <span style={{ color: workingCount > 0 ? 'rgb(var(--c-ok))' : undefined }}>工作 {workingCount}</span>
            <span>领取 {claimedCount}</span>
            {unknownCount > 0 && <span style={{ color: 'rgb(var(--c-warn))' }}>未知 {unknownCount}</span>}
            {conflictCount > 0 && <span style={{ color: 'rgb(var(--c-bad))' }}>冲突 {conflictCount}</span>}
          </div>
        </Link>
      </section>

      {/* Screen 1: Left project progress list (2/3) + Right action inbox (1/3) */}
      <section className="grid grid-cols-1 lg:grid-cols-3 gap-4 items-start" aria-label="项目进展与待办">
        <div className="lg:col-span-2 r5-materials-card">
          <div className="r5-section-head mb-3">
            <h2>项目推进</h2>
            <Link to="/projects" className="r5-link-arrow">查看全部 {totalProjects} 个项目 <Icon name="arrow-right" size={14} /></Link>
          </div>
          {projectRows.length === 0 ? (
            <StateMessage>当前没有项目记录。</StateMessage>
          ) : (
            <div className="flex flex-col divide-y divide-[rgb(var(--c-line))]">
              {projectRows.slice(0, 6).map((p) => {
                const st = dueState(p.due_delivery, today);
                return (
                  <Link
                    key={p.slug}
                    to={`/projects/${p.slug}`}
                    className="py-3 flex items-start gap-3 hover:opacity-90 transition-opacity"
                    style={{ textDecoration: 'none', color: 'inherit' }}
                  >
                    {p.image_url && (
                      <img
                        src={p.image_url}
                        alt=""
                        className="w-12 h-12 rounded-lg object-cover shrink-0 border border-[rgb(var(--c-line))]"
                      />
                    )}
                    <div className="min-w-0 flex-1">
                      <div className="flex flex-wrap items-center gap-2">
                        <strong className="text-sm">{p.name}</strong>
                        {p.status && <span className="r5-pill">{p.status}</span>}
                        {p.doc_review_pending && <span className="r5-pill r5-pill-warn">待审阅</span>}
                      </div>
                      <p className="text-xs text-dim mt-1 line-clamp-2">{p.brief_short || p.current_step || '暂无简报'}</p>
                      <div className="text-xs text-faint mt-1 flex flex-wrap gap-x-3 gap-y-0.5">
                        {p.owner && <span>{p.owner}</span>}
                        {p.current_step && <span>下一步：{p.current_step}</span>}
                      </div>
                    </div>
                    <div className="shrink-0 text-right">
                      <div className={`text-xs font-medium r5-due r5-due-${st}`}>
                        {p.due_delivery ? dueLabel(p.due_delivery, today) : '未设期限'}
                      </div>
                    </div>
                  </Link>
                );
              })}
            </div>
          )}
        </div>

        <aside className="r5-materials-card" aria-label="待我处理">
          <div className="r5-section-head mb-3">
            <h2>待我处理</h2>
            <span className="text-xs text-faint">{decisionsOpen.length + pendingCount + conflictCount} 项</span>
          </div>
          {decisionsOpen.length === 0 && pendingCount === 0 && conflictCount === 0 ? (
            <StateMessage>当前没有阻塞决策、冲突或待验收项。</StateMessage>
          ) : (
            <div className="flex flex-col gap-2.5">
              {decisionsOpen.slice(0, 4).map((dec) => (
                <Link
                  key={dec.id}
                  to={`/projects/${dec.project_slug}#documents`}
                  className="block rounded-lg border border-[rgb(var(--c-line))] p-2.5 hover:border-[rgb(var(--c-accent))]"
                  style={{ textDecoration: 'none', color: 'inherit' }}
                >
                  <div className="flex items-center justify-between gap-2 text-xs">
                    <span className="font-medium text-dim">{dec.project_label}</span>
                    <span className={`r5-pill ${dec.blocking ? 'r5-pill-warn' : ''}`}>{dec.blocking ? '阻塞决策' : '待拍板'}</span>
                  </div>
                  <div className="text-sm font-medium mt-1">{dec.question}</div>
                </Link>
              ))}
              {(collab?.conflicts || []).slice(0, 2).map((c) => (
                <Link
                  key={`${c.project_slug}/${c.task_id}`}
                  to={`/collaboration?project=${encodeURIComponent(c.project_slug)}&task=${encodeURIComponent(c.task_id)}&wf=${encodeURIComponent(c.workflow_id)}`}
                  className="block rounded-lg border border-[rgb(var(--c-bad)/0.4)] p-2.5"
                  style={{ textDecoration: 'none', color: 'inherit' }}
                >
                  <div className="text-xs font-medium" style={{ color: 'rgb(var(--c-bad))' }}>写入冲突 · {c.task_id}</div>
                  <div className="text-xs text-dim mt-0.5">{c.task_title}（与 {c.held_by_task} 争抢范围）</div>
                </Link>
              ))}
              {(collab?.pending_submissions || []).slice(0, 2).map((s) => (
                <Link
                  key={`${s.project_slug}/${s.task_id}`}
                  to={`/collaboration?project=${encodeURIComponent(s.project_slug)}&task=${encodeURIComponent(s.task_id)}&wf=${encodeURIComponent(s.workflow_id)}`}
                  className="block rounded-lg border border-[rgb(var(--c-line))] p-2.5 hover:border-[rgb(var(--c-accent))]"
                  style={{ textDecoration: 'none', color: 'inherit' }}
                >
                  <div className="text-xs font-medium text-dim">{s.project_name} · 待验收</div>
                  <div className="text-sm mt-0.5">{s.task_id} {s.title}</div>
                </Link>
              ))}
              {featuredDoc && featured && (
                <Link
                  to={`/projects/${featured.slug}/review/${featuredDoc.id}`}
                  className="block rounded-lg border border-[rgb(var(--c-line))] p-2.5 hover:border-[rgb(var(--c-accent))]"
                  style={{ textDecoration: 'none', color: 'inherit' }}
                >
                  <div className="text-xs font-medium text-dim">文稿审阅 · {featuredDoc.version_label}</div>
                  <div className="text-sm mt-0.5">{featuredDoc.title}（{featuredDoc.annotation_count} 条批注）</div>
                </Link>
              )}
              {(collab?.draft_count || 0) > 0 && (
                <Link to="/collaboration" className="text-xs font-medium hover:underline">
                  查看 {collab!.draft_count} 份待审核工作流草案 →
                </Link>
              )}
            </div>
          )}
        </aside>
      </section>

      {/* Screen 2: Left delivery timeline & upcoming schedule + Right recent changes & ideas */}
      <section className="grid grid-cols-1 lg:grid-cols-2 gap-4 items-start" aria-label="近期安排与动态">
        <div className="r5-timeline-section" style={{ marginTop: 0 }}>
          <div className="r5-section-head">
            <h2 id="r5-timeline-title">交付时间线与近期安排</h2>
            <Link to="/calendar" className="r5-link-arrow">{formatMonthDay(timeline?.start_date || today)} — {formatMonthDay(weekEnd)} <Icon name="arrow-right" size={14} /></Link>
          </div>
          {timeline ? <TimelineGrid timeline={timeline} today={timeline.today || today} /> : <StateMessage>尚未设置交付时间线。</StateMessage>}
          {upcoming.length > 0 && (
            <ul className="mt-3 pt-3 border-t border-[rgb(var(--c-line))] flex flex-col gap-1.5">
              {upcoming.slice(0, 4).map((it) => (
                <li key={it.id} className="text-xs flex items-center justify-between gap-2">
                  <Link
                    to={it.target_route || '/calendar'}
                    className="min-w-0 truncate hover:underline"
                    style={{ color: 'rgb(var(--c-ink))' }}
                  >
                    <span className="text-faint mr-1.5">[{KIND_LABEL[it.source_kind || it.kind] || '安排'}]</span>
                    {it.title}
                  </Link>
                  <time dateTime={it.date} className="text-faint shrink-0">{it.date.slice(5)}{it.time ? ` ${it.time}` : ''}</time>
                </li>
              ))}
            </ul>
          )}
          {unscheduled.length > 0 && (
            <p className="r5-unscheduled">
              <Icon name="info" size={14} />未设期限：{unscheduled.map((u) => `${u.project_name} · ${u.title}`).join('；')}
            </p>
          )}
        </div>

        <div className="flex flex-col gap-4">
          <div className="r5-materials-card">
            <div className="r5-section-head mb-2">
              <h2>近期变化</h2>
              <Link to="/activity" className="r5-link-arrow">全部动态 <Icon name="arrow-right" size={14} /></Link>
            </div>
            {recentEvents.length === 0 ? (
              <p className="r5-muted">近 14 天暂无新动态。</p>
            ) : (
              <ul className="flex flex-col gap-2">
                {recentEvents.slice(0, 6).map((ev, idx) => (
                  <li key={`${ev.created_at}-${idx}`} className="text-xs flex items-start justify-between gap-2">
                    <span className="min-w-0">
                      {ev.slug && (
                        <Link to={`/projects/${ev.slug}`} className="font-medium mr-1.5 hover:underline">{ev.slug}</Link>
                      )}
                      <span>{ev.summary}</span>
                    </span>
                    <time dateTime={ev.created_at} className="text-faint shrink-0">
                      {ev.created_at ? ev.created_at.slice(5, 16).replace('T', ' ') : ''}
                    </time>
                  </li>
                ))}
              </ul>
            )}
          </div>

          <div className="r5-materials-card">
            <div className="r5-section-head mb-2">
              <h2>最新想法</h2>
              <Link to="/ideas" className="r5-link-arrow">进入想法 <Icon name="arrow-right" size={14} /></Link>
            </div>
            {ideasRecent.length === 0 ? (
              <p className="r5-muted">还没有想法记录。</p>
            ) : (
              <ul className="flex flex-col gap-2">
                {ideasRecent.map((idea) => (
                  <li key={idea.slug} className="text-xs">
                    <Link to="/ideas" className="font-medium hover:underline">{idea.title}</Link>
                    {idea.stage && <span className="text-faint ml-1.5">· {idea.stage}</span>}
                    {idea.summary && <p className="text-dim mt-0.5 line-clamp-1">{idea.summary}</p>}
                  </li>
                ))}
              </ul>
            )}
          </div>
        </div>
      </section>
    </div>
  );
}

function CustomOverviewViews() {
  const overview = useApi(() => readPage('overview'), []);
  const page = overview.data;
  const viewRefs = (page?.definition?.components || []).filter((c) => c.type === 'ViewRef');
  if (!page || viewRefs.length === 0) return null;
  return (
    <section className="r5-section" aria-label="自定义总览视图">
      <div className="r5-section-head mb-2">
        <h2>自定义总览视图</h2>
        <span className="r5-section-sub">{viewRefs.length} 个自定义面板卡片</span>
      </div>
      <div className="grid grid-cols-1 lg:grid-cols-2 gap-4">
        {viewRefs.map((instance) => {
          const bindings = page.bindings?.[instance.id] || (instance.bind !== undefined ? { data: instance.bind } : {});
          let data: unknown;
          try { data = resolveBinding(page.data, bindings.data || ''); } catch { data = undefined; }
          return (
            <section
              key={instance.id}
              className="dashboard-widget"
              data-widget-id={instance.id}
              data-widget-type={instance.type}
              data-frame={String(instance.props?.frame || 'card')}
              data-auto-height="1"
            >
              <WidgetHeading instance={instance} data={data} />
              <div className="widget-content">
                <ComponentBoundary
                  resetKey={JSON.stringify([instance, bindings, page.revision, page.config_revision])}
                  dataRef={page.data}
                >
                  <Widget
                    instance={instance}
                    page={page}
                    bindings={bindings}
                    auto
                    showSample={false}
                    refresh={overview.reload}
                  />
                </ComponentBoundary>
              </div>
            </section>
          );
        })}
      </div>
    </section>
  );
}

export default function HomePage() {
  const state = useApi(() => r5Api.home(), []);
  useLiveRefresh(state.reload, !isStatic);
  if (state.error && state.data === null) {
    return <Layout><div className="r5-page"><ErrorBox message={state.error} onRetry={state.reload} /></div></Layout>;
  }
  if (state.data === null) {
    return <Layout><div className="r5-page"><Loading what="载入总览" /></div></Layout>;
  }
  return (
    <Layout>
      {state.error && <p role="status" className="r5-inline-note">后台更新暂不可用，正在显示上次内容。</p>}
      <HomeContent data={state.data} />
      {!isStatic && <div className="r5-page" style={{ paddingTop: 0 }}><CustomOverviewViews /></div>}
    </Layout>
  );
}
