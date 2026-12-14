import {useState} from 'react';
import {useSearchParams} from 'react-router-dom';
import type {ComponentProps} from '../types';
import {Empty} from '../../components/States';
import {mdToHtml} from '../../lib/markdown';
import {dateOnly,keys,str,type Row} from './shared';

type Config={listTitle?:string;detailTitle?:string;detailTags?:string|string[];detailBody?:string;detailSummary?:string;filterBy?:string};
export default function MasterDetail({data,config,autoHeight}:ComponentProps) {
 const all=(data as Row[])||[],cfg=config as Config;
 const [params,setParams]=useSearchParams();
 const [active,setActive]=useState(params.get('selected')||'');
 const [query,setQuery]=useState(''),[filter,setFilter]=useState('');
 const keyOf=(row:Row)=>str(row.slug||row.id||all.indexOf(row));
 const rows=all.filter(row=>(!query||Object.values(row).some(value=>str(value).toLowerCase().includes(query.toLowerCase())))&&(!filter||!cfg.filterBy||str(row[cfg.filterBy])===filter));
 const current=rows.find(row=>keyOf(row)===active)||rows[0];
 const select=(key:string)=>{setActive(key);setParams(previous=>{previous.set('selected',key);return previous;},{replace:true});};
 const stages=cfg.filterBy?[...new Set(all.map(row=>str(row[cfg.filterBy!])).filter(Boolean))]:[];
 const controls=<div className="master-controls"><input className="input" aria-label="搜索条目" placeholder="搜索标题或正文" value={query} onChange={e=>setQuery(e.target.value)}/>{stages.length>0&&<div className="master-filters"><button type="button" aria-pressed={!filter} className={`chip ${filter?'':'is-active'}`} onClick={()=>setFilter('')}>全部</button>{stages.map(stage=><button type="button" aria-pressed={filter===stage} key={stage} className={`chip ${filter===stage?'is-active':''}`} onClick={()=>setFilter(stage)}>{stage}</button>)}</div>}</div>;
 if(!all.length)return <Empty>暂无内容。</Empty>;
 const tags=keys(cfg.detailTags);
 const body=current&&cfg.detailBody?str(current[cfg.detailBody]):'';
 const summary=current&&cfg.detailSummary?str(current[cfg.detailSummary]):'';
 return <div className={`master-detail ${autoHeight?'is-auto':''}`}>
  <div className="master-mobile-selector">{controls}<label className="editor-field">选择条目<select className="input" aria-label="选择条目" value={current?keyOf(current):''} onChange={e=>select(e.target.value)}>{rows.map(row=><option key={keyOf(row)} value={keyOf(row)}>{str(row[cfg.listTitle||'title'])}</option>)}</select></label></div>
  <div className="master-list">{controls}<div className="master-records">{rows.map(row=><button type="button" key={keyOf(row)} className={`master-record ${row===current?'is-active':''}`} aria-pressed={row===current} onClick={()=>select(keyOf(row))}><strong>{str(row[cfg.listTitle||'title'])}</strong><span>{tags.slice(0,2).map(key=>str(row[key])).filter(Boolean).join(' · ')}</span>{tags[2]&&<time>{dateOnly(row[tags[2]])}</time>}</button>)}</div></div>
  <article className="master-body">{current?<><h3>{str(current[cfg.detailTitle||'title'])}</h3><p className="master-metadata">{tags.map(key=>dateOnly(current[key])).filter(Boolean).join(' · ')}</p>{summary&&<aside className="master-summary"><span>重点</span><p>{summary}</p></aside>}{body&&<div className="prose-loomind" dangerouslySetInnerHTML={{__html:mdToHtml(body)}}/>}</>:<Empty>没有匹配的条目。</Empty>}</article>
 </div>;
}
