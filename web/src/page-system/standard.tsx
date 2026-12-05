import type { ComponentProps, ComponentRegistration } from './types';
import { useLayoutEffect, useRef, useState } from 'react';
import Stat from '../components/Stat';
import Table from '../components/DataTable';
import Bars from '../components/BarChart';
import { mdToHtml } from '../lib/markdown';
import { Empty } from '../components/States';
import Chip from '../components/Chip';

export function formatValue(value: unknown, format: unknown): string {
  if (value === null || value === undefined) return '—';
  if ((format === 'currency' || format === 'compact') && (typeof value !== 'number' || !Number.isFinite(value))) throw new Error('数值格式化需要有效数字');
  if (format === 'currency') return new Intl.NumberFormat('en-US',{style:'currency',currency:'USD'}).format(Number(value));
  if (format === 'compact') return new Intl.NumberFormat('en-US',{notation:'compact',maximumFractionDigits:2}).format(Number(value));
  return String(value ?? '—');
}
const Metric = ({data,config}:ComponentProps) => <Stat label={String(config.label || '')} value={formatValue(data,config.format)} hint={config.hint as string} tone={config.tone as 'default' | 'warn'} />;
const Markdown = ({data}:ComponentProps) => <div className="prose-loomind" dangerouslySetInnerHTML={{__html:mdToHtml(String(data))}} />;
const DataTable = ({data,config}:ComponentProps) => {
  const rows = data as Record<string,unknown>[];
  const columns = (config.columns || (rows[0] ? Object.keys(rows[0]).map(key => ({key,label:key})) : [])) as {key:string;label:string;format?:string}[];
  return rows.length ? <Table columns={columns.map(c => ({...c, render:r=>formatValue(r[c.key],c.format)}))} rows={rows} /> : <Empty>暂无记录。</Empty>;
};
const BarChart = ({data,config}:ComponentProps) => {
  const container=useRef<HTMLDivElement>(null);
  const [height,setHeight]=useState(0);
  useLayoutEffect(()=>{
    const root=container.current;
    if(!root)return;
    const measure=()=>setHeight(root.clientHeight);
    const observer=new ResizeObserver(measure);observer.observe(root);measure();
    return()=>observer.disconnect();
  },[]);
  return <div ref={container} className="h-full min-h-0">{(data as unknown[]).length?<Bars data={data as {label:string;value:number}[]} height={Math.max(24,Math.min(Number(config.height||150),height-24))} format={n=>formatValue(n,config.format)} />:<Empty>暂无趋势数据。</Empty>}</div>;
};
const Progress = ({data,config}:ComponentProps) => <div><div className="mb-3 flex justify-between gap-3"><span>{String(config.label || '进度')}</span><span className="tabular-nums">{String(data)}%</span></div><progress className="w-full" max={100} value={Number(data)} /></div>;
const StatusList = ({data}:ComponentProps) => <ul className="divide-y divide-line">{(data as {label:string;status:string}[]).map((item,i)=><li key={i} className="flex justify-between gap-3 py-3"><span>{item.label}</span><span className="text-dim">{item.status}</span></li>)}</ul>;
const Card = ({data}:ComponentProps) => data == null
  ? <p className="text-sm text-dim">空白卡片。</p>
  : <div className="whitespace-pre-wrap">{typeof data === 'string' ? data : JSON.stringify(data,null,2)}</div>;

// ── 通用展示组件 ──────────────────────────────────────────────────

/**
 * Generic display components.
 *
 * Each one renders a shape and reads field names from `config`, so a list of
 * projects and a list of decisions use the same component with different
 * config. Nothing here knows what a project is.
 */

type Row = Record<string, unknown>;

const str = (v: unknown) => (v === null || v === undefined ? '' : String(v));

function keys(config: unknown): string[] {
  return Array.isArray(config) ? config.map(String) : [];
}

// ── List ─────────────────────────────────────────────────────────────────────
type ListConfig = {
  title?: string;
  subtitle?: string;
  tags?: string | string[];
  meta?: string;
  groupBy?: string;
  linkTo?: string;      // field holding the id/path; wraps the title in a link
  linkPrefix?: string;  // prepended to linkTo, e.g. /projects/
  suffix?: string;      // appended to meta, e.g. "天"
};

function ListRowView({ row, cfg }: { row: Row; cfg: ListConfig }) {
  const title = str(row[cfg.title || 'title']);
  const tagFields = keys(cfg.tags);
  const metaVal = cfg.meta ? row[cfg.meta] : undefined;
  const subtitle = cfg.subtitle ? str(row[cfg.subtitle]) : '';
  const rawHref = cfg.linkTo ? str(row[cfg.linkTo]) : '';
  // 老版本的项目卡整张是链接，点进去看详情。这里用前缀拼出同样的路径，
  // 只给有 slug 的行链接，其余保持纯文本。
  const href = rawHref
    ? (rawHref.startsWith('/') ? rawHref : (cfg.linkPrefix || '') + rawHref)
    : '';

  return (
    <div className="border-b border-line py-2 last:border-0">
      <div className="flex flex-wrap items-center gap-2">
        {href ? (
          <a href={href} className="font-medium text-accent hover:underline">{title}</a>
        ) : (
          <span className="font-medium">{title}</span>
        )}
        {tagFields.map((f) =>
          row[f] !== undefined && row[f] !== '' ? <Chip key={f}>{str(row[f])}</Chip> : null
        )}
        {metaVal !== undefined && metaVal !== '' && (
          <span className="ml-auto shrink-0 text-xs tabular-nums text-dim">
            {str(metaVal)}{cfg.suffix || ''}
          </span>
        )}
      </div>
      {subtitle && <p className="mt-1 text-sm text-dim">{subtitle}</p>}
    </div>
  );
}

const List = ({ data, config }: ComponentProps) => {
  const rows = (data as Row[]) || [];
  const cfg = (config || {}) as ListConfig;
  if (!rows.length) return <Empty>暂无内容。</Empty>;

  if (cfg.groupBy) {
    const groups = new Map<string, Row[]>();
    for (const r of rows) {
      const k = str(r[cfg.groupBy]) || '未分类';
      groups.set(k, [...(groups.get(k) || []), r]);
    }
    return (
      <div className="flex flex-col gap-4">
        {[...groups].map(([g, list]) => (
          <section key={g}>
            <h3 className="mb-1 text-xs uppercase tracking-wide text-faint">
              {g}（{list.length}）
            </h3>
            {list.map((r, i) => <ListRowView key={i} row={r} cfg={cfg} />)}
          </section>
        ))}
      </div>
    );
  }

  return <div>{rows.map((r, i) => <ListRowView key={i} row={r} cfg={cfg} />)}</div>;
};

// ── Timeline ─────────────────────────────────────────────────────────────────
type TimelineConfig = {
  date?: string;
  time?: string;
  title?: string;
  kind?: string;
  meta?: string;
  code?: string;
};

const Timeline = ({ data, config }: ComponentProps) => {
  const rows = (data as Row[]) || [];
  const cfg = (config || {}) as TimelineConfig;
  if (!rows.length) return <Empty>还没有动态。</Empty>;

  const groups = new Map<string, Row[]>();
  for (const r of rows) {
    const d = str(r[cfg.date || 'date']) || '—';
    groups.set(d, [...(groups.get(d) || []), r]);
  }

  return (
    <div className="flex flex-col gap-4">
      {[...groups].map(([date, list]) => (
        <section key={date}>
          <h3 className="mb-1 text-xs uppercase tracking-wide text-faint">{date}</h3>
          {list.map((r, i) => (
            <div key={i} className="flex gap-3 border-b border-line py-2 text-sm last:border-0">
              <span className="shrink-0 tabular-nums text-dim">{str(r[cfg.time || 'at'])}</span>
              <div className="min-w-0">
                {cfg.kind && r[cfg.kind] ? <span className="mr-2 text-accent">{str(r[cfg.kind])}</span> : null}
                {cfg.meta && r[cfg.meta] ? <b className="mr-2">{str(r[cfg.meta])}</b> : null}
                {str(r[cfg.title || 'summary'])}
                {cfg.code && r[cfg.code] ? (
                  <code className="ml-2 text-xs text-dim">{str(r[cfg.code])}</code>
                ) : null}
              </div>
            </div>
          ))}
        </section>
      ))}
    </div>
  );
};

// ── Calendar ─────────────────────────────────────────────────────────────────
type CalendarCell = {
  out?: boolean;
  day?: number;
  today?: boolean;
  past?: boolean;
  events?: { label: string; kind?: string }[];
};

const Calendar = ({ data }: ComponentProps) => {
  const m = data as { label?: string; weeks?: string[]; cells?: CalendarCell[] } | null;
  if (!m || !m.cells) return <Empty>暂无日历数据。</Empty>;

  const cells = [...m.cells];
  while (cells.length < 42) cells.push({ out: true });

  return (
    <div className="calendar-month flex h-full min-h-0 min-w-0 flex-col">
      {m.label && <h3 className="mb-2 shrink-0 font-medium">{m.label}</h3>}
      <div className="grid shrink-0 grid-cols-7 gap-1 text-center text-xs text-dim">
        {(m.weeks || ['一', '二', '三', '四', '五', '六', '日']).map((w) => (
          <div key={w} className="min-w-0">{w}</div>
        ))}
      </div>
      <div className="mt-2 grid min-h-0 flex-1 grid-cols-7 grid-rows-6 gap-1">
        {cells.slice(0, 42).map((c, i) => (
          <div
            key={i}
            data-calendar-cell
            title={(c.events || []).map((e) => e.label).join('\n')}
            className={[
              'min-h-0 min-w-0 overflow-hidden rounded border p-0.5 text-xs leading-tight',
              c.out ? 'border-transparent' : c.today ? 'border-accent bg-accent/5' : c.past ? 'border-line text-dim' : 'border-line',
            ].join(' ')}
          >
            {!c.out && <div className="tabular-nums">{c.day}</div>}
            {c.events && c.events[0] && (
              <div className={`mt-0.5 flex min-w-0 gap-0.5 rounded ${c.events[0].kind === 'deadline' ? 'bg-bad/10 text-bad' : 'bg-accent/10 text-accent'}`}>
                <span className="min-w-0 flex-1 truncate">{c.events[0].label}</span>
                {c.events.length > 1 && <span className="shrink-0">+{c.events.length - 1}</span>}
              </div>
            )}
          </div>
        ))}
      </div>
    </div>
  );
};

// ── Detail ───────────────────────────────────────────────────────────────────
type DetailConfig = {
  title?: string;
  tags?: string | string[];
  fields?: { key: string; label?: string; markdown?: boolean }[];
};

const Detail = ({ data, config }: ComponentProps) => {
  const row = data as Row | null;
  const cfg = (config || {}) as DetailConfig;
  if (!row) return <Empty>暂无内容。</Empty>;

  const tags = keys(cfg.tags);

  return (
    <div className="flex flex-col gap-3">
      <div className="flex flex-wrap items-center gap-2">
        <span className="text-lg font-semibold">{str(row[cfg.title || 'title'])}</span>
        {tags.map((f) =>
          row[f] !== undefined && row[f] !== '' ? <Chip key={f}>{str(row[f])}</Chip> : null
        )}
      </div>
      {(cfg.fields || []).map((f) => {
        const v = row[f.key];
        if (v === undefined || v === null || v === '') return null;
        return (
          <div key={f.key}>
            {f.label && <span className="text-xs text-faint">{f.label}：</span>}
            {f.markdown ? (
              <span className="prose-loomind" dangerouslySetInnerHTML={{ __html: mdToHtml(str(v)) }} />
            ) : (
              <span className="text-sm">{str(v)}</span>
            )}
          </div>
        );
      })}
    </div>
  );
};

// ── MasterDetail ─────────────────────────────────────────────────────────────
type MasterDetailConfig = {
  listTitle?: string;
  detailTitle?: string;
  detailTags?: string | string[];
  detailBody?: string;
  detailSummary?: string;
};

const MasterDetail = ({ data, config }: ComponentProps) => {
  const rows = (data as Row[]) || [];
  const cfg = (config || {}) as MasterDetailConfig;
  const [active, setActive] = useState('');

  if (!rows.length) return <Empty>暂无内容。</Empty>;

  const keyOf = (r: Row, i: number) => str(r.slug || r.id || i);
  const current = rows.find((r, i) => keyOf(r, i) === active) || rows[0];
  const body = cfg.detailBody ? str(current[cfg.detailBody]) : '';
  const summary = cfg.detailSummary ? str(current[cfg.detailSummary]) : '';

  return (
    <div className="flex h-full min-h-0 flex-col gap-3">
      <div className="shrink-0" style={{ maxHeight: 160 }}>
        <div className="flex flex-col gap-1 overflow-y-auto">
          {rows.map((r, i) => {
            const k = keyOf(r, i);
            return (
              <button
                key={k}
                type="button"
                aria-selected={k === active}
                className={`btn w-full text-left ${k === active ? 'border-accent text-accent' : ''}`}
                onClick={() => setActive(k)}
              >
                {str(r[cfg.listTitle || 'title'])}
              </button>
            );
          })}
        </div>
      </div>
      <div className="min-h-0 flex-1 overflow-y-auto">
        <h3 className="text-lg font-semibold">{str(current[cfg.detailTitle || 'title'])}</h3>
        <div className="mt-2 flex flex-wrap gap-1">
          {keys(cfg.detailTags).map((f) =>
            current[f] ? <Chip key={f}>{str(current[f])}</Chip> : null
          )}
        </div>
        {summary && <p className="mt-3 text-sm text-dim">{summary}</p>}
        {body && (
          <div
            className="prose-loomind mt-3"
            dangerouslySetInnerHTML={{ __html: mdToHtml(body) }}
          />
        )}
      </div>
    </div>
  );
};

export const standard: ComponentRegistration[] = [
  {id:'Metric', dataSchema:{type:['number','string','null']}, minSize:[2,2], render:Metric},
  {id:'Markdown',dataSchema:{type:'string'},render:Markdown},
  {id:'DataTable',dataSchema:{type:'array',items:{type:'object'}},render:DataTable},
  {id:'BarChart',dataSchema:{type:'array',items:{type:'object',required:['label','value'],properties:{label:{type:'string'},value:{type:'number',minimum:0}}}},render:BarChart},
  {id:'Progress',dataSchema:{type:'number',minimum:0,maximum:100},render:Progress},
  {id:'StatusList',dataSchema:{type:'array',items:{type:'object',required:['label','status'],properties:{label:{type:'string'},status:{type:'string'}}}},render:StatusList},
  {id:'Card',dataSchema:{},render:Card},
  {id:'List',        dataSchema:{type:'array',items:{type:'object'}}, minSize:[3,4], render:List},
  {id:'Timeline',    dataSchema:{type:'array',items:{type:'object'}}, minSize:[3,4], render:Timeline},
  {id:'Calendar',    dataSchema:{type:'object',required:['cells'],properties:{cells:{type:'array'}}}, minSize:[4,6], render:Calendar},
  {id:'Detail',      dataSchema:{type:['object','null']}, minSize:[3,2], render:Detail},
  {id:'MasterDetail',dataSchema:{type:'array',items:{type:'object'}}, minSize:[4,6], render:MasterDetail},
];
