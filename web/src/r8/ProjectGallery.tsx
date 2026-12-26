import { useLayoutEffect } from 'react';
import { Link, useLocation, useSearchParams } from 'react-router-dom';
import Cover, { type CoverSpec } from './Cover';
import { ProjectControls, type Preferences } from './ProjectControls';
import './projects.css';

type Project = {
  slug: string;
  name: string;
  is_main: boolean | number;
  status: string;
  parent?: string;
  domain?: string;
  what?: string;
  doing?: string;
  next?: string;
  deadline?: string;
  due_delivery?:string;
  preferences?:Preferences;
  days_left?: number | null;
  unscheduled_count?: number;
  cover?: CoverSpec | null;
};
const size = 6;
const positions = new Map<string, number>();
const path = (p:Project) => '/projects/' + encodeURIComponent(p.slug);

function Backlog({p}:{p:Project}) {
  return p.unscheduled_count ? <Link className="pg-backlog" to={'/calendar?project='+encodeURIComponent(p.slug)}>
    {p.unscheduled_count} 项待排期
  </Link> : null;
}

function Deadline({p}:{p:Project}) {
  const due=p.due_delivery||p.deadline;
  if (!due) return null;
  const days = p.days_left;
  const late = typeof days === 'number' && days < 0 && !/完成|归档/.test(p.status);
  return <time dateTime={due} className={late?'pg-late':''}>
    {due.slice(0,16).replace('T',' ')} 截止{late && ' · 逾期 '+Math.abs(days)+' 天'}
  </time>;
}

function ProjectCard({p,main=false,refresh}:{p:Project;main?:boolean;refresh?:(()=>void)}) {
  const current = p.doing || p.what;
  return <article data-project={p.slug} className={main?'pg-main':'pg-item'}>
    {p.cover && <div className="pg-art"><Cover card cover={p.cover} title={p.name}/></div>}
    <div className="pg-copy">
      <div className="pg-label">
        {main && <strong>主攻项目</strong>}
        {p.parent && <small>子项目</small>}
        <span>{p.status}</span>
        {p.domain && <small>{p.domain}</small>}
      </div>
      <h3><Link className="pg-hit" to={path(p)}>{p.name}</Link></h3>
      {current && <p>{current}</p>}
      {p.next && p.next !== current && <p className="pg-next">下一步 · {p.next}</p>}
    </div>
    <footer>
      <Deadline p={p}/>
      {refresh && <ProjectControls slug={p.slug} prefs={p.preferences} refresh={refresh}/>}
      <Link className="pg-arch" to={path(p)+'#architecture'}>架构图</Link>
      <Link className="pg-arch" to={path(p)+'#requirements'}>需求图</Link>
      {main && <Link className="pg-open" to={path(p)}>进入项目　→</Link>}
      <Backlog p={p}/>
      {!main && <Link className="pg-arrow" aria-label={'进入项目 '+p.name} to={path(p)}>↗</Link>}
    </footer>
  </article>;
}

// Both default List bindings share one filter and pagination cursor.
// Custom page definitions and layouts continue to use ReadOnlyCanvas.
export default function ProjectGallery({data,refresh}:{data:unknown;refresh:()=>void}) {
  const {main,others,children=[],layout='gallery',can_personalize} = data as {main:Project[]; others:Project[];children?:Project[];layout?:string;can_personalize?:boolean};
  const reload=can_personalize?refresh:undefined;
  const { key } = useLocation();
  const [params,setParams] = useSearchParams();
  const q=params.get('q')||'';
  const filter=params.get('status')||'';
  const focus=main.find(p=>p.slug===params.get('focus')) || main[0];
  const personal=params.get('show');
  const includeChildren=params.get('children')==='1'||!!personal;
  const all=[...main,...others,...(includeChildren?children:[])];
  const statuses=Array.from(new Set(all.map(p=>p.status).filter(Boolean)));
  const match = (p:Project) => [p.slug,p.name,p.doing,p.next,p.domain,p.what,p.status].join(' ').toLowerCase().includes(q.trim().toLowerCase());
  const candidates = all.filter(match).filter(p=>personal==='tracking'?p.preferences?.tracking:personal==='flagged'?p.preferences?.flagged:true);
  const showMain=Boolean(focus && !filter && !personal && !q.trim());
  const visible=candidates.filter(p=>(!filter||filter===p.status) && (!showMain||p.slug!==focus.slug));
  const pages=Math.max(1, Math.ceil(visible.length/size));
  const page=Math.max(1,Math.min(pages, Math.floor(Number(params.get('page'))||1)));
  const start=(page-1)*size;
  const change=(field:string,value:string,replace=false)=>{
    const next=new URLSearchParams(params);
    next.delete('page');
    if(value) next.set(field,value); else next.delete(field);
    setParams(next,{replace});
  };
  useLayoutEffect(()=>{
    const y=positions.get(key);
    if(y!==undefined) window.scrollTo(0,y);
    return ()=>{
      if(positions.size>=80)positions.delete(positions.keys().next().value!);
      positions.set(key,window.scrollY);
    };
  },[key]);
  return <section className="r8-projects" data-layout={layout} aria-label="项目画廊">
    <div className="pg-tools">
      <span>共 {all.length} 个项目{main.length>0 && ' · '+main.length+' 个主攻'}</span>
      {!!children.length && !personal && <div className="pg-controls">
        <button type="button" aria-pressed={includeChildren} onClick={()=>change('children',includeChildren?'':'1')}>含子项目 · {children.length}</button>
      </div>}
      {reload && <div className="pg-controls">
        <button type="button" aria-pressed={personal==='tracking'} onClick={()=>change('show',personal==='tracking'?'':'tracking')}>我的跟踪</button>
        <button type="button" aria-pressed={personal==='flagged'} onClick={()=>change('show',personal==='flagged'?'':'flagged')}>我的标记</button>
        <ProjectControls refresh={reload} layout={layout}/>
      </div>}
      <input type="search" className="pg-search" aria-label="搜索项目" value={q}
        onChange={e=>change('q',e.currentTarget.value,true)} placeholder="搜索项目、进展或下一步"/>
    </div>
    {showMain && page===1 && <>
      {main.length>1 && <label className="pg-switch">主攻项目
        <select value={focus.slug} onChange={e=>change('focus',e.target.value)}>
          {main.map(p=><option key={p.slug} value={p.slug}>{p.name}</option>)}
        </select>
      </label>}
      <ProjectCard refresh={reload} key={focus.slug} p={focus} main/>
    </>}
    <div className="pg-tools">
      <h2>项目空间</h2>
      <div className="pg-tabs" role="group" aria-label="项目状态">
        {['',...statuses].map(status=><button key={status} type="button" aria-pressed={filter===status} onClick={()=>change('status',status)}>
          {status||'全部'} <span>{status?candidates.filter(p=>p.status===status).length:candidates.length}</span>
        </button>)}
      </div>
    </div>
    <div className="pg-grid">
      {visible.slice(start,start+size).map(p=><ProjectCard refresh={reload} key={p.slug} p={p}/>)}
    </div>
    {!visible.length && <p role="status">{!all.length?'还没有项目':showMain?'暂无其他项目':'没有匹配的项目'}</p>}
    {visible.length>0 && <nav className="pg-pager" aria-label="项目翻页">
      <button type="button" disabled={page===1} aria-label="上一页" onClick={()=>change('page',String(page-1))}>‹</button>
      <span aria-live="polite">{start+1} – {Math.min(start+size,visible.length)} / {showMain?'其余 ':''}{visible.length}</span>
      <button type="button" disabled={page>=pages} aria-label="下一页" onClick={()=>change('page',String(page+1))}>›</button>
    </nav>}
  </section>;
}
