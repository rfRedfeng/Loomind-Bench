import { useState } from 'react';
import { Link } from 'react-router-dom';
import Chip from '../components/Chip';
import { Empty } from '../components/States';
import FitEntries from './FitEntries';
import type { Project, Decision, TimelineItem, Idea, CalendarMonth as Month } from '../api';
import type { ComponentProps, ComponentRegistration } from './types';

export function daysChip(p:Project) { return typeof p.days_left === 'number' ? <Chip tone={p.days_left<=7?'bad':'default'}>{p.days_left} 天</Chip> : null; }
const ProjectFocus = ({data,autoHeight}:ComponentProps) => {
  const p = data as Project | null;
  if(!p)return <Empty>还没有设置主攻项目。</Empty>;
  const items=[{id:'project',content:<div className="flex flex-wrap items-center gap-2"><Link to={`/projects/${p.slug}`} className="text-lg font-semibold text-accent">{p.name}</Link><Chip>{p.status}</Chip>{p.deadline&&<Chip>截止 {p.deadline}</Chip>}{daysChip(p)}</div>}];
  if(p.doing)items.push({id:'doing',content:<p className="text-dim">{p.doing}</p>});
  if(p.next)items.push({id:'next',content:<p><span className="text-dim">下一步：</span>{p.next}</p>});
  return <FitEntries items={items} fit={!autoHeight} />;
};
function ProjectRow({project:p}:{project:Project}) {
  return <Link to={`/projects/${p.slug}`} className="block border-b border-line py-2 hover:bg-panel2"><div className="flex flex-wrap items-center gap-2"><span className="font-medium">{p.name}</span><Chip>{p.status}</Chip>{daysChip(p)}</div>{(p.doing||p.what)&&<p className="mt-2 text-sm text-dim">{p.doing||p.what}</p>}</Link>;
}
const ProjectList = ({data,autoHeight}:ComponentProps) => (data as Project[]).length ? <FitEntries items={(data as Project[]).map(p=>({id:p.slug,content:<ProjectRow project={p} />}))} fit={!autoHeight} /> : <Empty>暂无项目。</Empty>;
const ProjectGroups = ({data,autoHeight}:ComponentProps) => {
  const projects=data as Project[];
  const groups=new Map<string,Project[]>();
  for(const p of projects){const key=p.status||'未分类';groups.set(key,[...(groups.get(key)||[]),p]);}
  const items=[...groups].flatMap(([status,list])=>list.map((p,index)=>({id:p.slug,content:<section>{index===0&&<h3 className="mb-2 text-sm font-medium">{status}（{list.length}）</h3>}<ProjectRow project={p} /></section>})));
  return items.length?<FitEntries items={items} fit={!autoHeight} />:<Empty>暂无其他项目。</Empty>;
};
const Decisions = ({data,autoHeight}:ComponentProps) => (data as Decision[]).length ? <FitEntries items={(data as Decision[]).map((d,i)=>({id:i,content:<div className="border-b border-line py-3"><p>{d.question}</p>{d.options&&<div className="mt-2 flex flex-wrap gap-1">{d.options.map(o=><Chip key={o}>{o}</Chip>)}</div>}</div>}))} fit={!autoHeight} /> : <Empty>没有待拍板事项。</Empty>;
const Timeline = ({data,autoHeight}:ComponentProps) => {
  const groups=new Map<string,TimelineItem[]>();
  for(const item of data as TimelineItem[]){const date=item.date||'—';groups.set(date,[...(groups.get(date)||[]),item]);}
  const items=[...groups].flatMap(([date,list])=>list.map((it,i)=>({id:`${date}-${i}`,content:<section>{i===0&&<h3 className="mb-2 text-sm font-medium">{date}</h3>}<div className="flex gap-3 border-b border-line py-3 text-sm"><span className="shrink-0 tabular-nums text-dim">{it.at}</span><div className="min-w-0"><span className="mr-2 text-accent">{it.kind}</span>{it.project_name&&<b className="mr-2">{it.project_name}</b>}{it.summary}{it.hash&&<code className="ml-2 text-dim">{it.hash}</code>}</div></div></section>})));
  return items.length?<FitEntries items={items} fit={!autoHeight} />:<Empty>还没有动态。</Empty>;
};
const IdeaBrowser = ({data}:ComponentProps) => {
  const ideas=data as Idea[];const [active,setActive]=useState('');
  if(!ideas.length)return <Empty>还没有想法。</Empty>;
  const cur=ideas.find(i=>i.slug===active)||ideas[0];
  const details=[{id:'title',content:<div><h3 className="text-lg font-semibold">{cur.title}</h3><div className="mt-2 flex flex-wrap gap-1">{cur.type&&<Chip>{cur.type}</Chip>}{cur.stage&&<Chip tone="accent">{cur.stage}</Chip>}{cur.updated_at&&<Chip>{cur.updated_at.slice(0,10)}</Chip>}</div></div>}];
  if(cur.summary)details.push({id:'summary',content:<p className="text-dim">{cur.summary}</p>});
  (cur.body||'').split(/\n\s*\n/).filter(Boolean).forEach((body,index)=>details.push({id:`body-${index}`,content:<p className="whitespace-pre-wrap">{body}</p>}));
  return <div className="flex h-full min-h-0 flex-col gap-3"><div className="min-h-0 shrink-0" style={{height:'30%',maxHeight:160}}><FitEntries role="tablist" label="想法清单" items={ideas.map(it=>({id:it.slug,content:<button role="tab" aria-selected={it.slug===cur.slug} className={`btn w-full text-left ${it.slug===cur.slug?'border-accent text-accent':''}`} onClick={()=>setActive(it.slug)}>{it.title}</button>}))} /></div><div className="min-h-0 flex-1"><FitEntries role="tabpanel" items={details} /></div></div>;
};
const CalendarMonth = ({data}:ComponentProps) => {
  const m=data as Month;
  const cells=[...m.cells,...Array.from({length:Math.max(0,42-m.cells.length)},()=>({out:true} as Month['cells'][number]))];
  return <div className="flex h-full min-h-0 min-w-0 flex-col calendar-month"><h3 className="mb-2 shrink-0 font-medium">{m.label}</h3><div className="grid shrink-0 grid-cols-7 gap-1 text-center text-xs text-dim">{m.weeks.map(w=><div key={w} className="min-w-0">{w}</div>)}</div><div className="mt-2 grid min-h-0 flex-1 grid-cols-7 grid-rows-6 gap-1">{cells.map((c,i)=><div key={i} data-calendar-cell title={c.events?.map(e=>e.label).join('\n')} className={`min-h-0 min-w-0 overflow-hidden rounded border p-0.5 text-xs leading-tight ${c.out?'border-transparent':c.today?'border-accent bg-accent/5':c.past?'border-line text-dim':'border-line'}`}>{!c.out&&<div className="tabular-nums">{c.day}</div>}{c.events?.[0]&&<div className={`mt-0.5 flex min-w-0 gap-0.5 rounded ${c.events[0].kind==='deadline'?'bg-bad/10 text-bad':'bg-accent/10 text-accent'}`}><span className="min-w-0 flex-1 truncate">{c.events[0].label}</span>{c.events.length>1&&<span className="shrink-0">+{c.events.length-1}</span>}</div>}</div>)}</div></div>;
};
const array={type:'array',items:{type:'object'}};
export const business: ComponentRegistration[] = [
  {id:'ProjectFocus',dataSchema:{type:['object','null']},render:ProjectFocus},
  {id:'ProjectList',dataSchema:array,render:ProjectList},
  {id:'ProjectGroups',dataSchema:array,render:ProjectGroups},
  {id:'Decisions',dataSchema:array,render:Decisions},
  {id:'Timeline',dataSchema:array,render:Timeline},
  {id:'IdeaBrowser',dataSchema:array,render:IdeaBrowser},
  {id:'CalendarMonth',dataSchema:{type:'object',required:['label','weeks','cells']},render:CalendarMonth},
];
