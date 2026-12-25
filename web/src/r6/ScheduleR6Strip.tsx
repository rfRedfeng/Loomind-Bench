import { useEffect, useState } from 'react';
import { Link } from 'react-router-dom';
import { r6Api, type R6Schedule } from './api';
import { TimeTag } from './time';
import './r6.css';

const KIND_META: Record<string, { label: string; dot: string }> = {
  delivery: { label: '交付', dot: 'bad' },
  verification: { label: '验证', dot: 'ok' },
  review: { label: '审阅', dot: 'info' },
  handoff: { label: '交接', dot: 'warn' },
  task: { label: '任务', dot: 'unknown' },
};

function addDays(isoDate: string, days: number): string {
  const d = new Date(`${isoDate}T00:00:00`);
  d.setDate(d.getDate() + days);
  const y = d.getFullYear();
  const m = String(d.getMonth() + 1).padStart(2, '0');
  const day = String(d.getDate()).padStart(2, '0');
  return `${y}-${m}-${day}`;
}

export default function ScheduleR6Strip() {
  const [data, setData] = useState<R6Schedule | null>(null);
  const [selectedDate, setSelectedDate] = useState('');
  const [weekOffset, setWeekOffset] = useState(0);

  useEffect(() => {
    r6Api.schedule().then(res => {
      setData(res);
      setSelectedDate(res.today);
    }).catch(() => setData(null));
  }, []);

  if (!data || (data.items.length === 0 && data.unscheduled.length === 0)) {
    return null;
  }

  const base = new Date(`${data.today}T00:00:00`);
  const dayOffset = (base.getDay() + 6) % 7; // Monday start
  const mondayIso = addDays(data.today, -dayOffset + weekOffset * 7);
  const weekDays = Array.from({ length: 7 }, (_, i) => {
    const iso = addDays(mondayIso, i);
    const d = new Date(`${iso}T00:00:00`);
    const label = ['周一', '周二', '周三', '周四', '周五', '周六', '周日'][i];
    const items = data.items.filter(it => it.date === iso);
    return { iso, dayNum: d.getDate(), label, items };
  });

  const shownItems = selectedDate ? data.items.filter(it => it.date === selectedDate) : data.items;
  const upcomingDeliveries = data.items
    .filter(it => (it.kind === 'delivery' || it.kind === 'verification') && it.date >= data.today)
    .slice(0, 4);

  return (
    <section className="r6-card r6-panel-host mb-5" aria-label="R6 周日程与交付风险">
      <div className="r6-card-head">
        <div className="flex flex-wrap items-center gap-2">
          <button type="button" className="r6-btn" aria-label="上一周" onClick={() => setWeekOffset(v => v - 1)}>‹</button>
          <button type="button" className="r6-btn" aria-label="下一周" onClick={() => setWeekOffset(v => v + 1)}>›</button>
          <div className="r6-card-title ml-1">
            <TimeTag iso={`${weekDays[0].iso}T00:00:00`} mode="short" /> — <TimeTag iso={`${weekDays[6].iso}T00:00:00`} mode="short" />
          </div>
          <button type="button" className="r6-btn" onClick={() => { setWeekOffset(0); setSelectedDate(data.today); }}>今天</button>
        </div>
        <div className="flex flex-wrap items-center gap-3 r6-muted" aria-label="日程分类图例">
          {(['delivery', 'review', 'verification', 'handoff'] as const).map(k => (
            <span key={k} className="inline-flex items-center gap-1">
              <span className={`r6-dot ${KIND_META[k].dot}`} />{KIND_META[k].label}
            </span>
          ))}
        </div>
      </div>

      <div className="r6-schedule-grid mb-4">
        {weekDays.map(day => (
          <button
            key={day.iso}
            type="button"
            className={`r6-day-cell ${day.iso === data.today ? 'is-today' : ''} ${day.iso === selectedDate ? 'is-selected' : ''}`}
            onClick={() => setSelectedDate(day.iso)}
          >
            <div className="r6-muted">{day.iso === data.today ? '今天' : day.label}</div>
            <div className="font-semibold text-base">{day.dayNum}</div>
            <div className="flex flex-wrap gap-1 mt-1">
              {day.items.slice(0, 5).map(it => (
                <span key={it.id} className={`r6-dot ${(KIND_META[it.kind] || KIND_META.task).dot}`} />
              ))}
            </div>
          </button>
        ))}
      </div>

      <div className="r6-sched-cols">
        <div className="flex flex-col gap-2">
          <div className="flex items-center justify-between">
            <strong className="text-sm"><TimeTag iso={`${selectedDate}T00:00:00`} mode="date" /></strong>
            <span className="r6-muted">{shownItems.length} 项安排</span>
          </div>
          {shownItems.length === 0 ? (
            <div className="r6-muted py-3">所选日期暂无安排。</div>
          ) : shownItems.map(it => {
            const km = KIND_META[it.kind] || KIND_META.task;
            return (
              <Link
                key={it.id}
                to={`/collaboration?project=${encodeURIComponent(it.project_slug)}&task=${encodeURIComponent(it.task_id)}&wf=${encodeURIComponent(it.workflow_id)}`}
                className="r6-list-item"
                style={{ textDecoration: 'none', color: 'inherit' }}
              >
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <div className="flex items-center gap-2 text-sm">
                    <span className={`r6-dot ${km.dot}`} />
                    <TimeTag iso={it.due} mode="time" className="r6-mono" fallback="--:--" />
                    <strong>{it.title}</strong>
                  </div>
                  <div className="flex items-center gap-1.5">
                    {it.at_risk && <span className="r6-pill conflict">风险</span>}
                    {it.slipped && (
                      <span className="r6-pill waiting">
                        已改期（原 <TimeTag iso={it.original_due} mode="short" />）
                      </span>
                    )}
                    <span className="r6-pill unknown">{km.label}</span>
                  </div>
                </div>
                <div className="r6-muted">
                  {it.project_name} · <span className="r6-mono">{it.task_id}</span>{it.actor ? ` · ${it.actor}` : ''}
                </div>
              </Link>
            );
          })}
        </div>

        <aside className="flex flex-col gap-3">
          <div className="text-sm font-semibold">接下来要交付的成果</div>
          {upcomingDeliveries.length === 0 ? (
            <div className="r6-muted">近期暂无交付或验证里程碑。</div>
          ) : upcomingDeliveries.map((ms, idx) => (
            <div key={ms.id} className="r6-milestone-card">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <strong className="text-sm" style={{ color: idx === 0 && ms.at_risk ? 'rgb(var(--c-bad))' : 'rgb(var(--c-ink))' }}>
                  <TimeTag iso={ms.due} mode="datetime" />
                </strong>
                <Link className="r6-muted hover:underline" to={`/projects/${ms.project_slug}`}>{ms.project_name} ↗</Link>
              </div>
              <div className="font-semibold text-sm">{ms.title}</div>
              {ms.at_risk && (
                <div className="text-xs" style={{ color: 'rgb(var(--c-warn))' }}>前置任务存在等待或冲突，需留意排期风险。</div>
              )}
              <Link
                className="r6-btn"
                to={`/collaboration?project=${encodeURIComponent(ms.project_slug)}&task=${encodeURIComponent(ms.task_id)}&wf=${encodeURIComponent(ms.workflow_id)}`}
              >
                查看关联任务 {ms.task_id} →
              </Link>
            </div>
          ))}

          {data.unscheduled.length > 0 && (
            <div className="r6-muted mt-1">
              未排期任务：{data.unscheduled.map(u => `${u.task_id} ${u.title}`).join('、')}
            </div>
          )}
        </aside>
      </div>
    </section>
  );
}
