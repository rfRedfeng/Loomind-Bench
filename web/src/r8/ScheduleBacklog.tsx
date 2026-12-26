import { useEffect, useRef } from 'react';
import { Link, useSearchParams } from 'react-router-dom';
import { labels, statusText, type UnifiedSchedule } from './calendar';

const PAGE_SIZE = 5;

export function ScheduleBacklog({ data }: { data: UnifiedSchedule }) {
  const [params, setParams] = useSearchParams();
  const selected = params.get('project');
  const groups = data.unscheduled_groups;
  const group = groups.find(g => g.project_slug === selected);
  const rows = group ? data.unscheduled.filter(item => item.project_slug === selected) : [];
  const pages = Math.ceil(rows.length / PAGE_SIZE);
  const page = Math.min(pages, Math.max(1, Number.parseInt(params.get('batch') || '', 10) || 1));
  const total = data.unscheduled.length;
  const deliveries = groups.reduce((n, g) => n + g.deliveries, 0);
  const working = groups.reduce((n, g) => n + g.working, 0);
  const detail = useRef<HTMLDivElement>(null);

  useEffect(() => {
    if (selected === null || !detail.current) return;
    detail.current.focus({ preventScroll: true });
    detail.current.scrollIntoView({ block: 'nearest' });
  }, [selected, page]);

  function show(slug: string | null, batch = 1) {
    const next = new URLSearchParams(params);
    if (slug === null) next.delete('project');
    else next.set('project', slug);
    if (batch === 1) next.delete('batch');
    else next.set('batch', String(batch));
    setParams(next, { replace: true, preventScrollReset: true });
  }

  return (
    <section aria-label="待排期">
      <div className="cal-row cal-backlog">
        <h2>待排期 <small>{total} 项</small></h2>
        <small>{total - deliveries} 个任务　·　{deliveries} 份交付　·　{working} 项执行中</small>
      </div>
      {!total && selected === null && <p>暂无待排期的任务或交付。</p>}
      <div className="cal-groups">
        {groups.map(g => (
          <button type="button" className="cal-group" key={g.project_slug}
            aria-expanded={selected === g.project_slug} aria-controls="cal-group-detail"
            onClick={() => show(selected === g.project_slug ? null : g.project_slug)}>
            <b>{g.project_name}</b>
            <span className="cal-row"><strong>{g.total}</strong>
              <small>{g.working ? `执行中 ${g.working}` : '待安排'}</small>
            </span>
            <span className="cal-meter" aria-hidden="true">
              {g.tasks > 0 && <i style={{ flex: g.tasks }} />}
              {g.deliveries > 0 && <i className="cal-delivery" style={{ flex: g.deliveries }} />}
            </span>
            <small>{g.tasks} 任务{g.deliveries > 0 && ` · ${g.deliveries} 交付`}</small>
          </button>
        ))}
      </div>
      <div className="cal-detail" id="cal-group-detail" tabIndex={-1} ref={detail} hidden={selected === null}>
        {group ? <>
          <div className="cal-row">
            <h3>{group.project_name}</h3>
            {group.project_slug && <Link to={`/projects/${encodeURIComponent(group.project_slug)}`}>进入项目 →</Link>}
          </div>
          {rows.slice((page - 1) * PAGE_SIZE, page * PAGE_SIZE).map(item => (
            <div key={item.id} className="cal-task">
              <span className={`r6-pill ${item.kind === 'delivery' ? 'waiting' : 'claimed'}`}>
                {labels[item.kind] || '任务'}
              </span>
              <Link to={item.target_route}>{item.title}<small>{item.workflow_id} · {item.task_id}</small></Link>
              {item.at_risk && <span className="r6-pill conflict">风险</span>}
              <small>{statusText(item)}</small>
            </div>
          ))}
          {pages > 1 && <nav className="cal-controls" aria-label="待排期分页">
            <button type="button" disabled={page === 1} onClick={() => show(selected, page - 1)}>上一页</button>
            <span aria-live="polite">{page} / {pages}</span>
            <button type="button" disabled={page === pages} onClick={() => show(selected, page + 1)}>下一页</button>
          </nav>}
        </> : selected !== null && <p>该项目暂无可见的待排期事项。</p>}
      </div>
    </section>
  );
}
