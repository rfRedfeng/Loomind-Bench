import type {Appearance,ThemeMode,ThemePackage} from './types';
import {builtinThemes} from './builtins';
import {validateTheme} from './validation';
const CACHE='loomind:appearance:v2';
/** A theme enabled with a read-only token lives in this browser only. */
const LOCAL='loomind:appearance:local';
const preference=window.matchMedia('(prefers-color-scheme: dark)');
let current:Appearance={version:2,active:'studio',mode:'system',packages:builtinThemes,revision:'initial'};
const fonts={system:'-apple-system, BlinkMacSystemFont, "Segoe UI", "Noto Sans SC", "PingFang SC", "Microsoft YaHei", sans-serif',serif:'"Noto Serif SC", "Songti SC", Georgia, serif',mono:'ui-monospace, "SFMono-Regular", Consolas, monospace'};
export function activeScheme(theme:ThemePackage,mode:ThemeMode){const preferred=mode==='system'?(preference.matches?'dark':'light'):mode;const key=theme.schemes[preferred]?preferred:theme.schemes.light?'light':'dark';return {key,scheme:theme.schemes[key]!};}
export function applyAppearance(state:Appearance,persist=true){
 const theme=state.packages.find(theme=>theme.id===state.active)||builtinThemes[0];validateTheme(theme);
 current=state;const {key,scheme}=activeScheme(theme,state.mode),root=document.documentElement;
 root.dataset.theme=key==='dark'?'dark':'warm';root.dataset.themePackage=theme.id;root.style.colorScheme=key;
 const meta=document.querySelector<HTMLMetaElement>('meta[name="color-scheme"]');if(meta)meta.content=state.mode==='system'?'light dark':key;
 for(const [key,color] of Object.entries(scheme.colors)){const name=key==='onAccent'?'on-accent':key;root.style.setProperty('--c-'+name,[1,3,5].map(i=>parseInt(color.slice(i,i+2),16)).join(' '));}
 root.style.setProperty('--font-sans',fonts[scheme.typography?.font||'system']);root.style.setProperty('--font-size-base',`${14*(scheme.typography?.scale||1)}px`);root.style.setProperty('--radius-card',`${scheme.shape?.radius??14}px`);
 root.style.setProperty('--theme-shadow',scheme.effects?.shadow==='none'?'none':scheme.effects?.shadow==='raised'?'0 8px 24px rgb(0 0 0 / .10)':'0 1px 3px rgb(0 0 0 / .06)');
 const background=scheme.background;
 root.style.setProperty('--bg-image',background?.type==='gradient'?`linear-gradient(${background.angle??135}deg,${background.colors!.join(',')})`:background?.type==='image'?`url(${JSON.stringify(background.url)})`:'none');
 root.style.setProperty('--bg-size','cover');root.style.setProperty('--bg-attachment','fixed');root.style.setProperty('--bg-blend','normal');
 if(persist)localStorage.setItem(CACHE,JSON.stringify(state));window.dispatchEvent(new Event('loomind:appearance'));
}
export function getAppearance(){return current;}
export function readLocalAppearance():Pick<Appearance,'active'|'packages'>|null{
 try{const raw=JSON.parse(localStorage.getItem(LOCAL)||'null');if(raw&&typeof raw.active==='string'&&Array.isArray(raw.packages))return raw;}catch{ /* 未设置或已损坏 */ }
 return null;
}
export function writeLocalAppearance(state:Appearance|null){
 if(!state)localStorage.removeItem(LOCAL);else localStorage.setItem(LOCAL,JSON.stringify({active:state.active,packages:state.packages}));
}
export function restoreAppearance(){try{const raw=JSON.parse(localStorage.getItem(CACHE)||'null');if(raw?.version===2&&Array.isArray(raw.packages))applyAppearance(raw,false);else applyAppearance(current,false);}catch{applyAppearance(current,false);}}
export function toggleAppearance(){
 const actual=activeScheme(current.packages.find(t=>t.id===current.active)||builtinThemes[0],current.mode).key;
 const opposite=actual==='dark'?'light':'dark';
 const mode:ThemeMode=opposite===(preference.matches?'dark':'light')?'system':opposite;
 if(mode==='system')localStorage.removeItem('loomind:appearance:mode');else localStorage.setItem('loomind:appearance:mode',mode);
 applyAppearance({...current,mode});
}
window.addEventListener('storage',event=>{if(event.key===CACHE)restoreAppearance();if(event.key==='loomind:appearance:mode')applyAppearance({...current,mode:(event.newValue||'system') as ThemeMode},false);});
preference.addEventListener('change',()=>{if(current.mode==='system')applyAppearance(current,false);});
