import {useId, useState} from 'react';
import type {ComponentProps} from '../types';
import {Empty} from '../../components/States';

type Event = {
  id?: string;
  label: string;
  title?: string;
  kind?: string;
  date?: string;
  time?: string;
  timezone?: string;
  note?: string;
  source?: string;
};
type CalendarCell = {out?: boolean; day?: number; today?: boolean; past?: boolean; events?: Event[]};
type Month = {year?: number; month?: number; label?: string; weeks?: string[]; cells?: CalendarCell[]};

function CalendarAgenda({months}: {months: Month[]}) {
  const dates = months.flatMap(month => (month.cells || []).filter(cell => cell.events?.length).map(cell => ({
    date: `${month.year || ''}年${month.month || ''}月${cell.day}日`, events: cell.events!,
  })));
  if (!dates.length) return <Empty>未来两个月暂无安排。</Empty>;
  return <ul className="calendar-agenda">{dates.map(({date, events}, i) => <li key={i}>
    <strong>{date}</strong>
    <ul>{events.map((event, index) => <li key={`${event.kind || 'event'}-${event.id || index}`}>
      <EventDetails event={event}/>
    </li>)}</ul>
  </li>)}</ul>;
}

function EventLabel({event}: {event: Event}) {
  return <span className={event.kind === 'deadline' ? 'calendar-deadline' : 'calendar-plan'}>{event.label}</span>;
}

function EventDetails({event}: {event: Event}) {
  const title = event.title || event.label;
  return <div>
    <EventLabel event={event}/>
    {event.time && <p>
      <time dateTime={event.date ? `${event.date}T${event.time}` : undefined}>{event.time}</time>
      {event.timezone && <span> · {event.timezone}</span>}
    </p>}
    {title !== event.label && <p>{title}</p>}
    {event.note && <p>{event.note}</p>}
  </div>;
}

export default function Calendar({data, config}: ComponentProps) {
  const detailHeadingId = useId();
  const [selectedDay, setSelectedDay] = useState<number>();
  if (Array.isArray(data)) return <CalendarAgenda months={data}/>;
  const month = data as Month;
  if (!month?.cells) return <Empty>暂无日历数据。</Empty>;
  const cells = month.cells;
  const selected = cells.find(cell => cell.day === selectedDay && !cell.out);
  return <div className="calendar-month">
    {!config.heading && !config.monthHeading && month.label && <h3 className="mb-2 font-medium">{month.label}</h3>}
    {config.legend === true && <div className="calendar-legend"><EventLabel event={{kind: 'deadline', label: '项目截止'}}/><EventLabel event={{kind: 'plan', label: '计划安排'}}/></div>}
    <div className="calendar-weekdays">
      {(month.weeks || ['一', '二', '三', '四', '五', '六', '日']).map(day => <span key={day}>{day}</span>)}
    </div>
    <div className="calendar-cells">{cells.map((cell, i) => cell.out ? <span key={i} aria-hidden="true"/> :
      <button type="button" key={i} data-calendar-cell aria-pressed={cell === selected}
        aria-current={cell.today ? 'date' : undefined} onClick={() => setSelectedDay(cell.day)}
        aria-label={`${cell.day} 日 ${(cell.events || []).map(event => [event.title || event.label, event.time].filter(Boolean).join(' ')).join('，')}`}
        className={cell.today ? 'calendar-today' : cell.past ? 'text-dim' : undefined}>
        <span className="tabular-nums">{cell.day}</span>
        {cell.events?.slice(0, 1).map((event, index) => <EventLabel key={`${event.kind || 'event'}-${event.id || index}`} event={event}/>) }
        {(cell.events?.length || 0) > 1 && <span className="text-dim">另有 {cell.events!.length - 1} 项</span>}
      </button>)}
    </div>
    {selected && <section aria-labelledby={detailHeadingId} className="calendar-day-detail">
      <h4 id={detailHeadingId}>{selected.day} 日</h4>
      {selected.events?.length ? <ul>{selected.events.map((event, index) => <li key={`${event.kind || 'event'}-${event.id || index}`}>
        <EventDetails event={event}/>
      </li>)}</ul> : <p>当天暂无安排</p>}
    </section>}
  </div>;
}
