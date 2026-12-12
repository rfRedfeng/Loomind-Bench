import type {ThemePackage,ThemeMode} from './types';
import {activeScheme} from './runtime';
export default function ThemeCard({theme,mode,active,onSelect}:{theme:ThemePackage;mode:ThemeMode;active:boolean;onSelect:()=>void}){
 const {scheme}=activeScheme(theme,mode),c=scheme.colors;
 return <button type="button" className={`theme-card ${active?'is-selected':''}`} onClick={onSelect} aria-pressed={active}>
  <div className="theme-card-preview" style={{background:c.bg,borderColor:c.line,color:c.ink}}><div style={{background:c.panel2}}/><div className="theme-preview-body"><div style={{background:c.panel,borderColor:c.line}}><i style={{background:c.accent}}/><span style={{background:c.ink}}/><span style={{background:c.dim}}/></div><div style={{background:c.panel,borderColor:c.line}}><i style={{background:c.accent,opacity:.55}}/><span style={{background:c.ink}}/><span style={{background:c.dim}}/></div></div></div>
  <span className="theme-card-label"><strong>{theme.name}</strong>{active&&<span className="text-accent">已选择</span>}</span><span className="theme-card-description">{theme.description||`v${theme.version}`}</span><span className="theme-swatches">{[c.bg,c.panel,c.accent,c.ink].map((color,i)=><i key={i} style={{background:color,borderColor:c.line}}/>)}</span>
 </button>;
}
