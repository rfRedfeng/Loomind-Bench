import {request} from '../api';
import {assetUrl,isStatic} from '../page-system/transport';
import type {Appearance} from './types';
import {builtinThemes} from './builtins';
import {readLocalAppearance,writeLocalAppearance} from './runtime';
const LOCAL='loomind:static:appearance';
/** A theme enabled with a read-only token overrides the workspace one in this browser only. */
function withLocalTheme(value:Appearance):Appearance{
 const local=readLocalAppearance();
 if(!local)return value;
 const known=new Set(value.packages.map(theme=>theme.id));
 return {...value,active:local.active,packages:[...value.packages,...local.packages.filter(theme=>!known.has(theme.id))]};
}
export async function readAppearance():Promise<Appearance>{
 if(!isStatic){const value=await request<Appearance>('/api/v1/theme');const mode=localStorage.getItem('loomind:appearance:mode');if(mode==='light'||mode==='dark'||mode==='system')value.mode=mode;return withLocalTheme(value);}
 const local=localStorage.getItem(LOCAL);if(local)return JSON.parse(local);
 const res=await fetch(assetUrl('workspace/theme.json'));
 if(res.ok){const raw=await res.json();if(raw.version===2)return raw;}
 return {version:2,active:'studio',mode:'system',packages:builtinThemes,revision:'initial'};
}
export async function saveAppearance(state:Appearance):Promise<Appearance>{
 if(!isStatic){const saved=await request<Appearance>('/api/v1/theme',{method:'PUT',body:JSON.stringify(state)});writeLocalAppearance(null);return saved;}
 const current=await readAppearance();if(current.revision!==state.revision)throw new Error('主题版本冲突，请重新读取。');
 const next={...state,revision:crypto.randomUUID()};localStorage.setItem(LOCAL,JSON.stringify(next));return next;
}
