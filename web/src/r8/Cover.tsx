import { useId, useRef, useState } from 'react';
import { Link } from 'react-router-dom';
import './cover.css';

export type CoverSpec = {
  type: 'template' | 'asset' | 'evidence';
  template?: string;
  color?: string;
  version?: string | number;
  thumbnail_url?: string;
  url?: string;
  source_url?: string;
  kind?: string;
  label?: string;
  status?: string;
  acceptance?: string;
  evidence_id?: string;
  asset_id?: string;
};

const surface = 'rgb(var(--c-panel))';
const ink = 'currentColor';
const list = (n: number) => Array.from({length:n}, (_,i) => i);

function Drawing({name}: {name: string}) {
  switch (name) {
    case 'piano': return <>
      <circle cx="188" cy="123" r="96" fill={ink} opacity=".11" />
      {list(6).map(i => <circle key={i} cx="188" cy="123" r={43+16*i} stroke={ink} opacity=".25"/>)}
      <g transform="translate(65 83) rotate(-16 120 40)">
        <rect x="-7" y="-20" width="246" height="126" rx="10" fill={surface} stroke={ink}/>
        {list(11).map(i => <rect key={i} x={21*i} width="19" height="96" rx="3" fill={ink}/>)}
        {list(10).map(i => ![2,6,9].includes(i) && <rect key={i} x={14+21*i} width="12" height="56" rx="2" fill={surface}/>)}
        <path stroke={ink} strokeWidth="3" d="M5-10h32m152 0h36"/>
      </g>
    </>;
    case 'circuit': return <>
      {[2,1,0].map(i => <g key={i} transform={`translate(0 ${42*i})`} stroke={ink}>
        <path d="m69 84 113-60 110 59v10l-113 62L69 94Z" fill={surface}/>
        <path d="m69 84 113-60 110 59-113 62Z" fill={ink} fillOpacity={.33-.1*i}/>
        {list(6).map(x => <circle key={x} cx={200+x*10} cy={139-x*5.45} r="2" fill={ink}/>)}
      </g>)}
      <g transform="matrix(1 .54 -1 .54 182 35)" stroke={ink}>
        {list(7).map(i => <path key={i} d={`M${21+i*8} 5v78M4 ${21+i*8}h84`} strokeWidth="2"/>)}
        <rect x="16" y="16" width="58" height="58" rx="4" fill={surface}/>
        <rect x="22" y="22" width="46" height="46" rx="3" fill={ink} fillOpacity=".21"/>
        <path d="M33 32h23v24H33z" fill={ink}/>
      </g>
      <path stroke={ink} strokeDasharray="3 4" d="M69 50v162M292 40v166M182 2v24M179 146v94"/>
    </>;
    case 'workflow': return <g stroke={ink} strokeWidth="2">
      <path d="M22 123H96Q110 123 110 109V85Q110 71 124 71H220Q234 71 234 85V109Q234 123 248 123H338M96 123Q110 123 110 137V161Q110 175 124 175H220Q234 175 234 161V137Q234 123 248 123"/>
      {[[61,123],[171,71],[171,175],[286,123]].map(([x,y]) => <g key={y+x}><rect x={x-31} y={y-20} width="62" height="40" rx="9" fill={surface}/><circle cx={x} cy={y} r="6" fill={ink}/></g>)}
    </g>;
    case 'book': return <g stroke={ink} strokeWidth="3">
      <path d="M180 76Q126 41 55 58V186Q126 166 180 203Q234 166 305 186V58Q234 41 180 76V203" fill={surface}/>
      {list(5).map(i=><path key={i} transform={`translate(0 ${i*19})`} d="M78 81Q116 72 156 91M204 91Q244 72 282 81" opacity=".55"/>)}
      <path fill={ink} d="M240 53v55l14-14 14 9V52Z"/>
    </g>;
    case 'weather': return <g stroke={ink} strokeWidth="3" strokeLinecap="round">
      <circle cx="143" cy="97" r="42" fill={ink} fillOpacity=".45"/>
      {list(12).map(i=><path key={i} d="M143 25v15" transform={`rotate(${30*i} 143 97)`}/>)}
      <path d="M124 175a33 33 0 0 1 5-65 55 55 0 0 1 107 2 32 32 0 1 1 4 63Z" fill={surface}/>
      {list(6).map(i=><path key={i} d={`M${138+19*i} 190l-9 16`}/>)}
    </g>;
    case 'eink-display': return <g transform="rotate(-8 180 123)" stroke={ink} strokeWidth="2">
      <rect x="64" y="40" width="232" height="166" rx="16" fill={surface}/>
      <rect x="76" y="52" width="208" height="142" rx="8" fill={ink} fillOpacity=".08"/>
      <path d="M94 74H263M94 91H190M94 160l45-44 29 20 29-30 66 54Z" fill={ink} fillOpacity=".42"/>
      <circle cx="239" cy="98" r="13" fill={ink}/>
      {list(6).map(i=><path key={i} d={`M${97+i*9} 176h4`}/>)}
    </g>;
    case 'landscape': return <g fill={ink}>
      <circle cx="246" cy="69" r="31"/>
      <path d="M0 160 83 80 129 120 202 56 310 158 360 112V246H0Z" opacity=".4"/>
      <path d="M0 128Q65 99 164 160T360 132V246H0Z" opacity=".62"/>
      <path d="M0 185Q134 213 220 171T360 190V246H0Z" opacity=".78"/>
    </g>;
    case 'waveform': return <g stroke={ink} strokeWidth="6" strokeLinecap="round">
      {list(37).map(i=>{const h=6+Math.abs(Math.sin(i*.71)*Math.sin(i*.18))*79;return <path key={i} d={`M${18+9*i} ${123-h}v${h*2}`} opacity={.5+h/170}/>;})}
    </g>;
    default: return null;
  }
}

export default function Cover({cover,title,compact=false,card=false}: {cover?:CoverSpec|null; title:string; compact?:boolean; card?:boolean}) {
  const id = useId().replace(/:/g,'');
  const dialog = useRef<HTMLDialogElement>(null);
  const [broken,setBroken] = useState('');
  const [open,setOpen] = useState(false);
  if (!cover) return null;
  if (cover.type === 'template') return <div className="r8-cover" data-color={cover.color}>
    <svg viewBox="0 0 360 246" fill="none" aria-hidden="true">
      <defs><pattern id={id} width="23" height="23" patternUnits="userSpaceOnUse"><path d="M0 23V0H23" stroke={ink} opacity=".17"/><circle r="1.5" fill={ink} opacity=".4"/></pattern></defs>
      <rect width="360" height="246" fill={`url(#${id})`}/><Drawing name={cover.template || ''} />
    </svg>
  </div>;
  const thumb=cover.thumbnail_url;
  if (!thumb?.startsWith('/api/v1/r8/covers/') || broken===thumb || !cover.url?.startsWith('/api/v1/r8/covers/')) return null;
  const kind=({target:'目标稿',design:'设计稿',actual:'实际成果',file:'素材'} as Record<string,string>)[cover.kind||''];
  const info=[kind,cover.version && (/^\d/.test(String(cover.version)) ? 'v'+cover.version : cover.version),cover.status!==kind && cover.status].filter(Boolean).join(' · ');
  const image=<img alt={cover.label || title} loading="lazy" src={thumb} onError={()=>setBroken(thumb)} />;
  if(compact) return <div className="r8-cover">{image}</div>;
  return <>
    {card && <div className="r8-cover">{image}</div>}
    <button type="button" className={card?"r8-cover pg-preview":"r8-cover"} onClick={()=>{setOpen(true);dialog.current?.showModal();}} aria-label={'查看完整封面 · '+title}>
      {!card && image}<span>{info||"查看封面"}</span>
    </button>
    <dialog ref={dialog} className="r8-preview" aria-label={'查看封面 · '+title} onClose={()=>setOpen(false)}>
      <header><strong>{cover.label || title}</strong><button className="btn" onClick={()=>dialog.current?.close()}>关闭</button></header>
      {open && <img src={cover.url} alt={cover.label || title} onError={()=>{dialog.current?.close();setBroken(thumb);}}/>}
      <footer>{info}
        {cover.source_url?.startsWith('/projects/') ? <Link to={cover.source_url}>查看成果版本 ↗</Link> :
         cover.source_url?.startsWith('/api/v1/r8/covers/') && <a href={cover.source_url} download>下载原图</a>}
      </footer>
    </dialog>
  </>;
}
