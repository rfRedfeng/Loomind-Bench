import {Link} from 'react-router-dom';
import Chip from '../../components/Chip';
import {dateOnly,keys,str,type Row} from './shared';
export type RecordConfig={title?:string;subtitle?:string;tags?:string|string[];meta?:string;suffix?:string;linkTo?:string;linkPrefix?:string;footer?:string;metadata?:string;view?:'rows'|'cards';columns?:number;searchable?:boolean;groupBy?:string};
export default function RecordCard({row,config,compact=false}:{row:Row;config:RecordConfig;compact?:boolean}) {
 const cfg=config,title=str(row[cfg.title||'title']),raw=str(cfg.linkTo?row[cfg.linkTo]:''),href=raw?(raw.startsWith('/')?raw:(cfg.linkPrefix||'')+encodeURIComponent(raw)):'';
 const meta=cfg.meta?row[cfg.meta]:null;
 const body=<><div className="record-card-head"><h3>{title}</h3>{keys(cfg.tags).map(key=>row[key]?<Chip key={key}>{str(row[key])}</Chip>:null)}</div><div className="record-card-meta">{cfg.metadata&&str(row[cfg.metadata])}{meta!==null&&meta!==undefined&&meta!==''&&<span>{dateOnly(meta)}{cfg.suffix||''}</span>}</div>{cfg.subtitle&&row[cfg.subtitle]?<p className="record-card-description">{str(row[cfg.subtitle])}</p>:null}{(cfg.footer&&row[cfg.footer]||href)&&<div className="record-card-footer">{cfg.footer&&row[cfg.footer]?<p>下一步 · {str(row[cfg.footer])}</p>:<span/>}{href&&<span className="shrink-0">工作空间 →</span>}</div>}</>;
 const className = compact ? 'record-card record-card-compact' : 'record-card';
 return href?<Link className={className} to={href}>{body}</Link>:<article className={className}>{body}</article>;
}
