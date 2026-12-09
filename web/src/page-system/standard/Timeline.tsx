import type {ComponentProps} from '../types';
import {Empty} from '../../components/States';
import {dateOnly, localDate, str, type Row} from './shared';

type Config = {date?: string; time?: string; title?: string; kind?: string; meta?: string; code?: string; limit?: number; collapseDays?: boolean; grouped?: boolean};
const kindLabels: Record<string, string> = {
  progress: '进展', decision: '决定', idea: '想法', claim: '认领', release: '归还',
  update: '更新', create: '新建', schedule: '日程', delivery: '交付', heartbeat: '心跳', event: '事件',
};

export default function Timeline({data, config}: ComponentProps) {
  const cfg = config as Config;
  const all = data as Row[];
  const rows = cfg.limit && cfg.limit > 0 ? all.slice(0, cfg.limit) : all;
  if (!rows.length) return <Empty>还没有动态。</Empty>;
  const now = new Date();
  const today = localDate(now);
  now.setDate(now.getDate() - 1);
  const yesterday = localDate(now);
  const groups = new Map<string, Row[]>();
  for (const row of rows) {
    const day = cfg.grouped === false ? '' : dateOnly(row[cfg.date || 'date']) || '未标注日期';
    const group = groups.get(day) || [];
    group.push(row);
    groups.set(day, group);
  }

  return <div className="timeline-groups">{[...groups].map(([date, items]) => {
    const recent = date === today || date === yesterday;
    const label = date === today ? '今天' : date === yesterday ? '昨天' :
      /^\d{4}-\d{2}-\d{2}$/.test(date) ? `${Number(date.slice(5, 7))}月${Number(date.slice(8, 10))}日` : date;
    const events = <div className="timeline-events">{items.map((row, i) => {
      const kind = str(row[cfg.kind || 'kind']);
      const time = str(row[cfg.time || 'at']).match(/\d{2}:\d{2}/)?.[0];
      return <article className="timeline-event" key={str(row.id || row.hash || i)}>
        <div className="timeline-event-head">
          <strong>{str(row[cfg.meta || 'project_name']) || kindLabels[kind] || '动态'}</strong>
          <span>{[time, kindLabels[kind] || kind].filter(Boolean).join(' · ')}</span>
        </div>
        <p>{str(row[cfg.title || 'summary'])}{cfg.code && row[cfg.code] ? <code className="ml-2 text-xs text-dim">{str(row[cfg.code])}</code> : null}</p>
      </article>;
    })}</div>;
    if (!date) return <div key="recent">{events}</div>;
    if (cfg.collapseDays && !recent) return <details className="timeline-day" key={date}>
      <summary>{label}<span className="ml-2 text-xs text-dim">{items.length} 条</span></summary>{events}
    </details>;
    return <section className="timeline-day" key={date}><h3 className="timeline-date">{label}</h3>{events}</section>;
  })}</div>;
}
