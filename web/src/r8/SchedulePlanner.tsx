import { useMemo, useRef } from 'react';
import { Link } from 'react-router-dom';
import { Icon } from '../r5/ui';
import {
  daysInView, labels, nextPeriod, reminders, reminderText, statusText, tone, weekday,
  type CalendarItem, type UnifiedSchedule,
} from './calendar';

const weekdays = Array.from('一二三四五六日');
// The service has already converted timestamps to a civil date. Keep browser time zones out.
const monthDay = new Intl.DateTimeFormat('zh-CN', { month: 'numeric', day: 'numeric', timeZone: 'UTC' });

function formatMonthDay(iso: string) {
  return monthDay.format(new Date(iso)).replace('月', ' 月 ').replace('日', ' 日');
}

function ItemDetails({ item, onEdit, onCancel, busy }: {
  item: CalendarItem;
  onEdit: () => void;
  onCancel: () => void;
  busy: boolean;
}) {
  const kind = labels[item.kind] || item.kind;
  return (
    <article className="cal-item">
      <h3>{item.target_route ? <Link to={item.target_route}>{item.title} ↗</Link> : item.title}</h3>
      <p>
        <time dateTime={item.due}>{item.time || '全天'}</time>
        {' · '}{[kind, item.task_id && item.project_name, item.task_id, item.actor, statusText(item)].filter(Boolean).join(' · ')}
      </p>
      {item.note && <p className="cal-note">{item.note}</p>}
      <div className="cal-tags">
        {item.overdue && <span className="r6-pill conflict">已逾期</span>}
        {item.at_risk && <span className="r6-pill conflict">风险</span>}
        {item.slipped && <span className="r6-pill waiting">
          {item.delayed ? '已延期' : '已改期'}
        </span>}
        {item.slipped && <small>原定 <time dateTime={item.original_due}>{item.original_due}</time></small>}
        {item.editable && item.kind === 'personal' && (
          <>
            <button type="button" disabled={busy} onClick={onEdit}>编辑</button>
            <button type="button" disabled={busy} onClick={onCancel}>取消日程</button>
          </>
        )}
      </div>
    </article>
  );
}

type Props = {
  data: UnifiedSchedule;
  items: CalendarItem[];
  selected: string;
  weekly: boolean;
  busy: boolean;
  onSelect: (iso: string) => void;
  onEdit: (item: CalendarItem) => void;
  onCancel: (id: string) => void;
};

export function SchedulePlanner({ data, items, selected, weekly, busy, onSelect, onEdit, onCancel }: Props) {
  const [year, month] = selected.split('-');
  const days = daysInView(selected, weekly);
  const today = data.today;
  const byDate = useMemo(() => {
    const index = new Map<string, CalendarItem[]>();
    for (const item of items) {
      const entries = index.get(item.date) || [];
      entries.push(item);
      index.set(item.date, entries);
    }
    return index;
  }, [items]);
  const daily = byDate.get(selected) || [];
  const nearby = reminders(items, today, selected);
  const next = nearby.find(item => !item.overdue);
  const period = weekly ? '周' : '月';
  const caption = useRef<HTMLDivElement>(null);
  return (
    <div className="cal-planner">
      <section className="cal-month" aria-label={`${period}视图`}>
        <div className="cal-row">
          <h2 aria-live="polite">{weekly
            ? `${days[0].slice(0, 4)} 年 ${days[0].slice(5)} – ${days[6].slice(5)}`
            : `${year} 年 ${Number(month)} 月`}</h2>
          <div className="cal-controls">
            <button type="button" aria-label={`上一${period}`} onClick={() => onSelect(nextPeriod(selected, weekly, -1))}>‹</button>
            <button type="button" onClick={() => onSelect(today)}>今天</button>
            <button type="button" aria-label={`下一${period}`} onClick={() => onSelect(nextPeriod(selected, weekly, 1))}>›</button>
          </div>
        </div>
        <div className="cal-grid">
          {weekdays.map(label => <small key={label}>{label}</small>)}
          {days.map((iso, i) => {
            const entries = byDate.get(iso) || [];
            const priority = entries.find(item => item.overdue) || entries[0];
            return (
              <button type="button" key={iso} data-date={iso} data-tone={priority && tone(priority)}
                style={i === 0 ? { gridColumnStart: weekday(iso) + 1 } : undefined}
                aria-pressed={selected === iso} aria-current={iso === today ? 'date' : undefined}
                aria-label={`${formatMonthDay(iso)}，${entries.length} 项安排`}
                onClick={() => onSelect(iso)}>
                <time dateTime={iso}>{Number(iso.slice(-2))}</time>
                <span aria-hidden="true">
                  {entries.slice(0, 3).map(it => <i key={it.kind + it.id} data-tone={tone(it)} />)}
                </span>
              </button>
            );
          })}
        </div>
        <div className="cal-legend">
          <small data-tone="personal"><i />个人日程</small>
          <small data-tone="bad"><i />逾期</small>
          <small data-tone="accent"><i />项目截止</small>
        </div>
      </section>
      <section className="cal-plan" aria-label="当日安排明细">
        <div className="cal-caption" tabIndex={-1} ref={caption}>
          <Icon name="calendar" /><time dateTime={selected}>{formatMonthDay(selected)}　周{weekdays[weekday(selected)]}</time>
          {selected === today && ' · 今天'}{daily.length > 1 && ` · ${daily.length} 项`}
        </div>
        {!daily.length && <>
          <h3>当天暂无安排</h3>
          {next && <p>下一个到期日是 <time dateTime={next.date}>{formatMonthDay(next.date)}</time>。</p>}
        </>}
        {daily.map(item => <ItemDetails key={item.kind + item.id} item={item} busy={busy}
          onEdit={() => onEdit(item)} onCancel={() => onCancel(item.id)} />)}
        <aside aria-label="近期关键交付">
          {nearby.map(item => (
            <button type="button" className="cal-milestone" key={item.kind + item.id}
              data-tone={tone(item)} onClick={() => {
                onSelect(item.date);
                caption.current?.focus({ preventScroll: true });
                caption.current?.scrollIntoView({ block: 'nearest' });
              }}>
              <time className="cal-stamp" dateTime={item.date}>
                <small>{Number(item.date.slice(5, 7))} 月</small>{Number(item.date.slice(-2))}
              </time>
              <span>
                <span className="cal-caption">{reminderText(item, today)}{item.time && ` · ${item.time}`}</span>
                <b>{item.kind === 'deadline' ? item.project_name : item.title}</b>
                <small>{[labels[item.kind], statusText(item), item.at_risk && '风险',
                  item.slipped && (item.delayed ? '已延期' : '已改期')].filter(Boolean).join(' · ')}</small>
              </span>
              <Icon name="chevron-right" size={14} />
            </button>
          ))}
        </aside>
      </section>
    </div>
  );
}
