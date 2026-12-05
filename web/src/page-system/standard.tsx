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
// 进度条。两种输入：一个 0–100 的数，或者 {label,right,pct,tone,note}。
// 老版用量页的「今天已用 / 近 7 天日均」就是后者——光给数字看不到对比。
const Progress = ({ data, config }: ComponentProps) => {
  const obj = data && typeof data === 'object' ? (data as Record<string, unknown>) : null;
  const pct = Math.max(0, Math.min(100, Number(obj ? (obj.pct ?? 0) : (data ?? 0))));
  const tone = String(obj?.tone || '');
  const color =
    tone === 'bad' ? 'rgb(var(--c-bad))'
    : tone === 'warn' ? 'rgb(var(--c-warn))'
    : 'rgb(var(--c-ok))';
  const label = String(obj?.label ?? config.label ?? '进度');
  const right = obj?.right ? String(obj.right) : `${pct}%`;
  const note = obj?.note ? String(obj.note) : '';

  return (
    <div className="flex h-full flex-col justify-center gap-2">
      <div className="flex flex-wrap items-baseline justify-between gap-2">
        <span className="text-sm">{label}</span>
        <span className="text-xs tabular-nums text-dim">{right}</span>
      </div>
      <div className="h-2 w-full overflow-hidden rounded-full bg-panel2">
        <div className="h-full rounded-full transition-[width]" style={{ width: `${pct}%`, background: color }} />
      </div>
      {note && <span className="text-xs text-faint">{note}</span>}
    </div>
  );
};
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
  const href = rawHref
    ? (rawHref.startsWith('/') ? rawHref : (cfg.linkPrefix || '') + rawHref)
    : '';

  const head = (
    <>
      <span className="font-medium">{title}</span>
      {tagFields.map((f) =>
        row[f] !== undefined && row[f] !== '' ? <Chip key={f}>{str(row[f])}</Chip> : null
      )}
      {metaVal !== undefined && metaVal !== '' && (
        <span className="ml-auto shrink-0 text-xs tabular-nums text-dim">
          {str(metaVal)}{cfg.suffix || ''}
        </span>
      )}
    </>
  );

  const body = (
    <>
      <div className="flex flex-wrap items-center gap-2">{head}</div>
      {subtitle && <p className="mt-1 text-sm text-dim">{subtitle}</p>}
    </>
  );

  // 有链接时整张卡可点：老版本的项目卡外面就是 <a class="proj-card">，
  // 点标题以外的空白处也能进去。只把标题做成链接的话，可点面积太小。
  if (href) {
    return (
      <a
        href={href}
        className="block rounded-card border border-line bg-panel2/40 px-3 py-2 transition-colors last:border-b hover:border-accent hover:bg-panel2"
      >
        {body}
      </a>
    );
  }

  return <div className="border-b border-line px-1 py-2 last:border-0">{body}</div>;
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

  return (
    <div className={cfg.linkTo ? "flex flex-col gap-2" : ""}>
      {rows.map((r, i) => <ListRowView key={i} row={r} cfg={cfg} />)}
    </div>
  );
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
    // 左列表、右正文，各自滚动。
    //
    // 之前是上下叠、列表给 maxHeight:160，但父元素没有 overflow，
    // 24 条按钮撑开后不滚动，直接画到下面的正文上——看起来两张卡叠在一起。
    <div className="flex h-full min-h-0 gap-4">
      <div className="w-56 shrink-0 overflow-y-auto border-r border-line pr-2">
        <div className="flex flex-col gap-1">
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
      <div className="min-h-0 flex-1 overflow-y-auto pl-1">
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

// ── Heatmap ──────────────────────────────────────────────────────────────────
// 日历热力图：列是周、行是星期几，色阶 0–4。每格 title 带当天明细。
type HeatCell = { date?: string; level?: number; title?: string };
type HeatData = { title?: string; hint?: string; cells?: HeatCell[] };

const HEAT_LEVELS = ['bg-panel2', 'bg-accent/20', 'bg-accent/40', 'bg-accent/65', 'bg-accent/90'];

const Heatmap = ({ data }: ComponentProps) => {
  const d = (data || {}) as HeatData;
  const cells = d.cells || [];
  if (!cells.length) return <Empty>暂无用量记录。</Empty>;

  const first = cells[0]?.date ? new Date(cells[0].date) : null;
  const offset = first ? (first.getDay() + 6) % 7 : 0;
  const padded: (HeatCell | null)[] = [...Array(offset).fill(null), ...cells];
  const weeks: (HeatCell | null)[][] = [];
  for (let i = 0; i < padded.length; i += 7) weeks.push(padded.slice(i, i + 7));

  return (
    <div className="flex h-full flex-col gap-2 overflow-hidden">
      <div className="flex shrink-0 items-baseline justify-between gap-2">
        <span className="text-sm font-medium">{d.title || '每日用量'}</span>
        <span className="text-xs text-faint">{d.hint || ''}</span>
      </div>
      <div className="flex min-h-0 flex-1 gap-1 overflow-hidden">
        {weeks.map((week, wi) => (
          <div key={wi} className="flex min-w-0 flex-1 flex-col gap-1">
            {week.map((cell, di) => (
              <div
                key={di}
                title={cell?.title || ''}
                className={`min-h-[8px] flex-1 rounded-sm ${cell ? HEAT_LEVELS[Math.min(4, Math.max(0, cell.level ?? 0))] : ''}`}
              />
            ))}
          </div>
        ))}
      </div>
      <div className="flex shrink-0 items-center justify-end gap-1 text-xs text-faint">
        <span className="mr-1">少</span>
        {HEAT_LEVELS.map((c, i) => <span key={i} className={`h-2.5 w-2.5 rounded-sm ${c}`} />)}
        <span className="ml-1">多</span>
      </div>
    </div>
  );
};

// ── StackedBars ──────────────────────────────────────────────────────────────
// 按 agent 分层的柱图：一根柱子由几段堆起来，底下配图例。
type BarSeg = { name?: string; color?: string; value?: number; height?: number; title?: string };
type BarCol = { label?: string; total?: string; segs?: BarSeg[] };
type StackedBarsData = { title?: string; hint?: string; cols?: BarCol[]; legend?: { name?: string; color?: string }[] };

const StackedBars = ({ data }: ComponentProps) => {
  const d = (data || {}) as StackedBarsData;
  const cols = d.cols || [];
  if (!cols.length) return <Empty>暂无趋势数据。</Empty>;

  return (
    <div className="flex h-full flex-col gap-3 overflow-hidden">
      <div className="flex shrink-0 items-baseline justify-between gap-2">
        <span className="text-sm font-medium">{d.title || '趋势'}</span>
        <span className="text-xs text-faint">{d.hint || ''}</span>
      </div>
      {/* items-end 会让每列高度收缩成内容高度，列里的 flex-1 就成了 0，
                柱子全塌到 min-height 2px。让列自己撑满即可。 */}
      <div className="flex min-h-0 flex-1 gap-1.5">
        {cols.map((col, i) => (
          <div key={i} className="flex min-w-0 flex-1 flex-col items-center gap-1" title={col.total || ''}>
            <span className="text-[10px] tabular-nums text-faint">{col.total || ''}</span>
            <div className="flex min-h-0 w-full flex-1 flex-col justify-end gap-px">
              {[...(col.segs || [])].reverse().map((seg, si) => (
                <div
                  key={si}
                  title={seg.title || ''}
                  className="w-full rounded-sm"
                  style={{
                    // 用 flexGrow 按比例撑开，不用 height:%——父元素高度来自
                    // flex，百分比高度解析为 0，柱子就整根消失。
                    flexGrow: Math.max(0.5, seg.height ?? 0),
                    flexBasis: 0,
                    minHeight: 2,
                    background: seg.color || 'rgb(var(--c-accent))',
                  }}
                />
              ))}
            </div>
            <span className="shrink-0 text-[10px] text-faint">{col.label || ''}</span>
          </div>
        ))}
      </div>
      {(d.legend || []).length > 0 && (
        <div className="flex shrink-0 flex-wrap items-center gap-x-3 gap-y-1 border-t border-line pt-2 text-xs text-dim">
          {(d.legend || []).map((item, i) => (
            <span key={i} className="inline-flex items-center gap-1.5">
              <span className="h-2 w-2 rounded-sm" style={{ background: item.color || '#666' }} />
              {item.name}
            </span>
          ))}
        </div>
      )}
    </div>
  );
};

// ── Tiles ────────────────────────────────────────────────────────────────────
// 一排指标卡：每个卡片有标签、大数字、涨跌、脚注。
// 老版用量页顶部就是这五块（今日/昨日/近7天/累计/日均），单个 Metric 只能
// 显示一个数，拼五个组件会各自占一条网格线，宽度还对不齐。
type Tile = { label?: string; value?: string | number; delta?: string; tone?: string; note?: string };

const Tiles = ({ data }: ComponentProps) => {
  const tiles = (data as Tile[]) || [];
  if (!tiles.length) return <Empty>暂无指标。</Empty>;

  const toneClass = (tone?: string) =>
    tone === 'up' ? 'text-ok'
    : tone === 'down' ? 'text-bad'
    : 'text-dim';

  return (
    <div className="grid h-full grid-cols-2 gap-2 sm:grid-cols-3 lg:grid-cols-5">
      {tiles.map((t, i) => (
        <div key={i} className="flex min-w-0 flex-col justify-center rounded-card border border-line bg-panel2/40 px-3 py-2">
          <span className="text-xs text-dim">{t.label}</span>
          <span className="mt-1 flex items-baseline gap-1.5">
            <span className="truncate text-lg font-semibold tabular-nums">{String(t.value ?? '')}</span>
            {t.delta && <span className={`shrink-0 text-xs ${toneClass(t.tone)}`}>{t.delta}</span>}
          </span>
          {t.note && <span className="mt-0.5 truncate text-[11px] text-faint">{t.note}</span>}
        </div>
      ))}
    </div>
  );
};

export const standard: ComponentRegistration[] = [
  {id:'Metric', dataSchema:{type:['number','string','null']}, minSize:[2,2], render:Metric},
  {id:'Tiles',dataSchema:{type:'array',items:{type:'object'}},minSize:[6,2],render:Tiles},
  {id:'Markdown',dataSchema:{type:'string'},render:Markdown},
  {id:'DataTable',dataSchema:{type:'array',items:{type:'object'}},render:DataTable},
  {id:'BarChart',dataSchema:{type:'array',items:{type:'object',required:['label','value'],properties:{label:{type:'string'},value:{type:'number',minimum:0}}}},render:BarChart},
  {id:'Progress',dataSchema:{type:['number','object','null']},render:Progress},
  {id:'Heatmap',dataSchema:{type:['object','null']},render:Heatmap},
  {id:'StackedBars',dataSchema:{type:['object','null']},render:StackedBars},
  {id:'StatusList',dataSchema:{type:'array',items:{type:'object',required:['label','status'],properties:{label:{type:'string'},status:{type:'string'}}}},render:StatusList},
  {id:'Card',dataSchema:{},render:Card},
  {id:'List',        dataSchema:{type:'array',items:{type:'object'}}, minSize:[3,4], render:List},
  {id:'Timeline',    dataSchema:{type:'array',items:{type:'object'}}, minSize:[3,4], render:Timeline},
  {id:'Calendar',    dataSchema:{type:'object',required:['cells'],properties:{cells:{type:'array'}}}, minSize:[4,6], render:Calendar},
  {id:'Detail',      dataSchema:{type:['object','null']}, minSize:[3,2], render:Detail},
  {id:'MasterDetail',dataSchema:{type:'array',items:{type:'object'}}, minSize:[4,6], render:MasterDetail},
];
