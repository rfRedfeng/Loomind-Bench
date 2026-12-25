import { type ReactNode } from 'react';
import { Link } from 'react-router-dom';
import Layout from '../components/Layout';
import { ErrorBox, Loading } from '../components/States';
import { useApi } from '../hooks/useApi';
import { useLiveRefresh } from '../hooks/useLiveRefresh';
import { isStatic } from '../page-system/transport';
import { r5Api, type ProjectCard, type R5Home, type TimelineRow } from './api';
import {
  Avatar, Icon, ProjectCover, StateMessage, addDays, dateOnly, dayDiff, dueLabel, dueState,
  dueStateLabel, formatDateTime, formatMonthDay, formatWeekday, relativeDay, timeOf,
} from './ui';

function FeaturedCard({ card, today }: { card: ProjectCard; today: string }) {
  const state = dueState(card.due_delivery, today);
  const owner = card.owner ? `${card.owner} 负责` : '负责人未定';
  const sub = card.deliverable_title || card.tagline || card.what;
  return (
    <Link to={`/projects/${card.slug}`} className="r5-feature-card">
      <div className="r5-feature-media">
        <ProjectCover slug={card.slug} name={card.name} imageUrl={card.image_url} className="r5-feature-cover" />
        {card.badge && (
          <span className="r5-feature-badge">
            <Icon name="doc" size={14} />{card.badge}
          </span>
        )}
      </div>
      <div className="r5-feature-body">
        <div className="r5-feature-main">
          <h2>{card.name}</h2>
          <p>{sub} <span className="r5-dot">·</span> {owner}</p>
        </div>
        <div className="r5-feature-side">
          <strong className={`r5-due r5-due-${state}`}>{card.due_delivery ? dueLabel(card.due_delivery, today) : '未设期限'}</strong>
          <span className="r5-link-arrow">进入项目 <Icon name="arrow-right" size={15} /></span>
        </div>
      </div>
    </Link>
  );
}

function SideCard({ card, today }: { card: ProjectCard; today: string }) {
  const state = dueState(card.due_delivery, today);
  const meta = card.owner ? `${card.owner} 负责` : card.tagline;
  return (
    <Link to={`/projects/${card.slug}`} className="r5-project-card">
      <div className="r5-project-thumb">
        <ProjectCover slug={card.slug} name={card.name} imageUrl={card.image_url} className="r5-project-cover" />
      </div>
      <div className="r5-project-body">
        <div className="r5-project-top">
          <span className={`r5-project-due r5-due-${state}`}>
            {card.due_delivery ? `${formatMonthDay(card.due_delivery)} 交付` : '期限未设'}
            {card.owner ? ` · ${card.owner}` : ''}
          </span>
          <Icon name="arrow-up-right" size={17} />
        </div>
        <h3>{card.name}</h3>
        <p>{card.brief_short || card.what || meta}</p>
      </div>
    </Link>
  );
}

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
              const state = dueState(bar.due_delivery || bar.due_review, today);
              for (let j = startIdx; j <= endIdx; j++) covered.add(j);
              cells.push(
                <td key={i} colSpan={span} className="r5-tl-cell">
                  <Link to={`/projects/${row.project_slug}`} className={`r5-tl-bar tone-${bar.tone} v${rowIndex % 3}`} title={`${bar.title} · ${dueStateLabel(bar.due_delivery || bar.due_review, today)}`}>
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
  const { featured, projects, timeline, today, scene } = data;
  const featuredDoc = data.featured_doc || featured?.doc || null;
  const weekEnd = timeline?.end_date || addDays(today, 6);
  const unscheduled = timeline?.unscheduled || [];
  const homeTitle = scene?.home_title || '今日总览';
  const briefLabel = scene?.home_brief_label || '当前简报';

  return (
    <div className="r5-page r5-home">
      <header className="r5-home-head">
        <div>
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

      {featured && (
        <section className="r5-home-grid" aria-label="当前项目">
          <FeaturedCard card={featured} today={today} />
          <div className="r5-side-cards">
            {projects.slice(0, 3).map((card) => <SideCard key={card.slug} card={card} today={today} />)}
            {projects.length === 0 && <StateMessage>还没有其他项目。</StateMessage>}
          </div>
        </section>
      )}

      <section className="r5-timeline-section" aria-labelledby="r5-timeline-title">
        <div className="r5-section-head">
          <h2 id="r5-timeline-title">交付时间线</h2>
          <span className="r5-timeline-range">
            {formatMonthDay(timeline?.start_date || today)} — {formatMonthDay(weekEnd)}
          </span>
        </div>
        {timeline ? <TimelineGrid timeline={timeline} today={timeline.today || today} /> : <StateMessage>尚未设置交付时间线。</StateMessage>}
        {unscheduled.length > 0 && (
          <p className="r5-unscheduled">
            <Icon name="info" size={14} />未设期限：{unscheduled.map((u) => `${u.project_name} · ${u.title}`).join('；')}
          </p>
        )}
      </section>

      {featuredDoc && featured && (
        <div className="r5-home-doc-line">
          <span className="r5-home-doc-main">
            <Icon name="doc" size={16} />
            <span>{featuredDoc.title}</span>
            <span className="r5-dot">·</span>
            <span>{featuredDoc.version_label}</span>
            <span className="r5-dot">·</span>
            <span>{featuredDoc.annotation_count} 条批注</span>
          </span>
          <Link to={`/projects/${featured.slug}`} className="r5-link-arrow">查看项目 <Icon name="arrow-right" size={15} /></Link>
        </div>
      )}
    </div>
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
    </Layout>
  );
}
