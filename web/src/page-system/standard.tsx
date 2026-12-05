import type { ComponentProps, ComponentRegistration } from './types';
import { useLayoutEffect, useRef, useState } from 'react';
import Stat from '../components/Stat';
import Table from '../components/DataTable';
import Bars from '../components/BarChart';
import { mdToHtml } from '../lib/markdown';
import { Empty } from '../components/States';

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
const Card = ({data}:ComponentProps) => <div className="whitespace-pre-wrap">{typeof data === 'string' ? data : JSON.stringify(data,null,2)}</div>;
export const standard: ComponentRegistration[] = [
  {id:'Metric', dataSchema:{type:['number','string','null']}, minSize:[2,2], render:Metric},
  {id:'Markdown',dataSchema:{type:'string'},render:Markdown},
  {id:'DataTable',dataSchema:{type:'array',items:{type:'object'}},render:DataTable},
  {id:'BarChart',dataSchema:{type:'array',items:{type:'object',required:['label','value'],properties:{label:{type:'string'},value:{type:'number',minimum:0}}}},render:BarChart},
  {id:'Progress',dataSchema:{type:'number',minimum:0,maximum:100},render:Progress},
  {id:'StatusList',dataSchema:{type:'array',items:{type:'object',required:['label','status'],properties:{label:{type:'string'},status:{type:'string'}}}},render:StatusList},
  {id:'Card',dataSchema:{},render:Card},
];
