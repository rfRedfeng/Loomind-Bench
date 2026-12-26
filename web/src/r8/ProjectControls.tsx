import { useState } from 'react';
import { request } from '../api';

export type Preferences = { flagged?:boolean; tracking?:boolean };
export function ProjectControls({slug,prefs,refresh,layout}:{slug?:string; prefs?:Preferences; refresh:()=>void; layout?:string}) {
  const [pending,setPending] = useState(false);
  const [error,setError] = useState('');
  async function set(field:string,value:string|boolean) {
    setPending(true); setError('');
    try {
      await request('/api/v1/r5/project-preferences',{method:'PUT',body:JSON.stringify({slug,field,value})});
      refresh();
    } catch (e) {setError(e instanceof Error ? e.message : '偏好保存失败');}
    finally { setPending(false); }
  }
  return <div className="pg-controls" aria-busy={pending}>
    {layout ? <>
      <span>排版</span>
      {['gallery','list'].map((mode,i)=><button type="button" disabled={pending} key={mode}
        aria-pressed={layout===mode} onClick={()=>void set('layout',mode)}>{i?'列表':'卡片'}</button>)}
    </> : <>
      <button type="button" disabled={pending} aria-pressed={!!prefs?.tracking}
        onClick={()=>void set('tracking',!prefs?.tracking)}>{prefs?.tracking?'已跟踪':'跟踪'}</button>
      <button type="button" disabled={pending} aria-pressed={!!prefs?.flagged}
        onClick={()=>void set('flagged',!prefs?.flagged)}>{prefs?.flagged?'★ 已标记':'☆ 标记'}</button>
    </>}
    {error && <span role="alert">{error}</span>}
  </div>;
}

// Preserve a date without a clock. A chosen clock is a China Standard Time wall time.
export function DateTimeFields({id,label,value,onChange,disabled}:{id:string;label:string;value:string;onChange:(v:string)=>void;disabled?:boolean}) {
  let raw=value;
  if (/T.*(Z|[+-]\d\d:\d\d)$/.test(value) && Number.isFinite(Date.parse(value))) {
    raw=new Date(Date.parse(value)+8*3600000).toISOString();
  }
  const date=raw.slice(0,10), clock=raw.slice(11,16);
  const update=(day:string,time:string)=>onChange(day && time ? day+'T'+time+'+08:00' : day);
  return <fieldset className="project-time">
    <legend>{label}</legend>
    <input className="r5-input" id={id} type="date" aria-label={label+'日期'} value={date}
      disabled={disabled} onChange={e=>update(e.target.value,clock)}/>
    <input className="r5-input" type="time" aria-label={label+'时间'} value={clock}
      disabled={disabled||!date} onChange={e=>update(date,e.target.value)}/>
    <button type="button" className="r5-btn r5-btn-sm" disabled={disabled||!date} aria-label={'清除'+label} onClick={()=>onChange('')}>清除</button>
  </fieldset>;
}
