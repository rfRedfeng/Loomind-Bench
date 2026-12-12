import type { ComponentProps } from '../types';
import { Empty } from '../../components/States';
import Chip from '../../components/Chip';
import { str, keys, type Row } from './shared';
import { Link } from 'react-router-dom';
import {useState} from 'react';
import RecordCard from './RecordCard';
// ── List ─────────────────────────────────────────────────────────────────────
type ListConfig = {
  view?: 'rows'|'cards'; columns?:number;searchable?:boolean;footer?:string;metadata?:string;
  limit?: number;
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
    ? (rawHref.startsWith('/') ? rawHref : cfg.linkPrefix ? cfg.linkPrefix + encodeURIComponent(rawHref) : rawHref)
    : '';

  const head = (
    <>
      <span className="font-medium">{title}</span>
      {tagFields.map((f) =>
        row[f] !== undefined && row[f] !== '' ? <Chip key={f}>{str(row[f])}</Chip> : null
      )}
      {metaVal !== undefined && metaVal !== null && metaVal !== '' && (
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
      <Link
        to={href}
        className="block rounded-card border border-line bg-panel2/40 px-3 py-2 transition-colors last:border-b hover:border-accent hover:bg-panel2"
      >
        {body}
      </Link>
    );
  }

  return <div className="border-b border-line px-1 py-2 last:border-0">{body}</div>;
}

const List = ({ data, config }: ComponentProps) => {
  const allRows = (data as Row[]) || [];
  const [query,setQuery]=useState('');
  const cfg = (config || {}) as ListConfig;
  const matching=allRows.filter(row=>!query||Object.values(row).some(v=>str(v).toLowerCase().includes(query.toLowerCase())));
  const rows=cfg.limit && cfg.limit > 0 ? matching.slice(0, cfg.limit) : matching;
  if (!allRows.length) return <Empty>暂无内容。</Empty>;
  if(cfg.view==='cards'){const cols=Math.min(4,Math.max(1,Math.trunc(Number(cfg.columns)||2)));return <div className="record-collection">
    {cfg.searchable&&<label className="record-search"><span>搜索</span><input className="input" aria-label="搜索记录" placeholder="搜索名称、内容或状态" value={query} onChange={e=>setQuery(e.target.value)}/><span className="text-xs text-faint">{rows.length} 条</span></label>}
    {!rows.length?<Empty>没有匹配的记录。</Empty>:<div className="record-cards" data-cols={cols} style={{gridTemplateColumns:`repeat(${cols},minmax(0,1fr))`}}>{rows.map((row,i)=><RecordCard key={str(row.id||row.slug||i)} row={row} config={cfg}/>)}</div>}
  </div>;}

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
export default List;
