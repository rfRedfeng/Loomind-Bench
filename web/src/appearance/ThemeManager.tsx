import {useEffect,useRef,useState} from 'react';
import Card from '../components/Card';
import {isStatic} from '../page-system/transport';
import {builtinThemes} from './builtins';
import {readAppearance,saveAppearance} from './api';
import {applyAppearance,getAppearance} from './runtime';
import {validateTheme} from './validation';
import type {Appearance,ThemeMode,ThemePackage} from './types';
import ThemeCard from './ThemeCard';
import './themes.css';
export default function ThemeManager(){
 const [state,setState]=useState<Appearance>(getAppearance());
 const [saved,setSaved]=useState(state),[staged,setStaged]=useState<ThemePackage>(),[error,setError]=useState(''),[notice,setNotice]=useState(''),[busy,setBusy]=useState(false);
 const input=useRef<HTMLInputElement>(null);
 const selected=state.packages.find(theme=>theme.id===state.active)!;
 useEffect(()=>{let active=true;readAppearance().then(value=>{if(active){setState(value);setSaved(value);}}).catch(e=>setError(e.message));return()=>{active=false;};},[]);
 const preview=(next:Appearance)=>{try{applyAppearance(next,false);setState(next);setError('');setNotice('正在预览，应用后保存。');}catch(e){setError((e as Error).message);}};
 const withStaged=(next:Appearance,theme?:ThemePackage)=>theme?{...next,active:theme.id,packages:[...next.packages.filter(item=>item.id!==theme.id),theme]}:next;
 const save=async(next=state,theme?:ThemePackage)=>{
  setBusy(true);
  setError('');
  const candidate=withStaged(next,theme);
  try {
   const result=await saveAppearance({...candidate,revision:saved.revision});
   if(result.mode==='system') localStorage.removeItem('loomind:appearance:mode');
   else localStorage.setItem('loomind:appearance:mode',result.mode);
   applyAppearance(result);
   setState(result);
   setSaved(result);
   setStaged(undefined);
   setNotice(isStatic ? '外观已保存在此浏览器。' : '外观已保存到工作空间。');
  } catch (error) {
   setError((error as Error).message);
  } finally {
   setBusy(false);
  }
 };
 const exportTheme=()=>{const url=URL.createObjectURL(new Blob([JSON.stringify(selected,null,2)],{type:'application/json'}));const a=document.createElement('a');a.href=url;a.download=`${selected.id}.theme.json`;a.click();URL.revokeObjectURL(url);};
 return <Card header="外观与主题"><div className="theme-manager">
  <div className="theme-manager-header"><div><h2>选择你的工作空间</h2><p>主题包统一管理配色、背景、字体与卡片样式。</p></div><button className="btn" onClick={()=>input.current?.click()}>安装主题包</button></div>
  <label className="theme-mode"><span>外观模式</span><select className="input" aria-label="外观模式" value={state.mode} onChange={e=>preview({...state,mode:e.target.value as ThemeMode})}><option value="system">跟随系统</option><option value="light">浅色</option><option value="dark">深色</option></select></label>
  <div className="theme-gallery">{state.packages.map(theme=><ThemeCard key={theme.id} theme={theme} mode={state.mode} active={theme.id===state.active} onSelect={()=>preview({...state,active:theme.id})}/>)}</div>
  <div className="theme-actions"><button className="btn-primary" disabled={busy} onClick={()=>save()}>{busy?'保存中…':'应用主题'}</button><button className="btn" disabled={busy} onClick={()=>{setState(saved);applyAppearance(saved);setNotice('已恢复上次保存的外观。');}}>取消预览</button><button className="btn" onClick={exportTheme}>导出当前主题</button>{!builtinThemes.some(theme=>theme.id===state.active)&&<button className="btn text-bad" onClick={()=>{const next={...state,active:'studio',packages:state.packages.filter(theme=>theme.id!==state.active)};preview(next);}}>删除此主题</button>}</div>
  {staged&&<section role="region" aria-label="主题安装预览" className="theme-install"><h3>安装 {staged.name}</h3><p>v{staged.version}{staged.author?` · ${staged.author}`:''} · {Object.keys(staged.schemes).join(' / ')}</p><ThemeCard theme={staged} mode={state.mode} active onSelect={()=>{}}/>{state.packages.some(theme=>theme.id===staged.id)&&<p>将更新已安装的同名主题。</p>}<div className="theme-actions"><button className="btn-primary" disabled={busy} onClick={()=>save(state,staged)}>安装并启用</button><button className="btn" onClick={()=>setStaged(undefined)}>取消安装</button></div></section>}
  {error&&<p role="alert" className="text-sm text-bad">{error}</p>}{notice&&<p role="status" className="text-sm text-dim">{notice}</p>}
  <input ref={input} type="file" accept=".json,application/json" className="hidden" aria-label="安装 JSON 主题包" onChange={async e=>{const file=e.target.files?.[0];e.target.value='';if(!file)return;try{const value=JSON.parse(await file.text());validateTheme(value);setStaged(value);setError('');}catch(e){setError((e as Error).message);}}}/>
  <details className="theme-format"><summary>主题包格式</summary><p>导出任一内置主题即可作为模板；一个 JSON 文件可以包含浅色和深色方案。安装前会检查字段及文字对比度。</p><pre>{JSON.stringify({formatVersion:1,id:'my-theme',name:'My Theme',version:'1.0.0',schemes:{light:{colors:'完整语义配色',background:{type:'solid'},typography:{font:'system',scale:1},shape:{radius:14},effects:{shadow:'subtle'}}}},null,2)}</pre></details>
 </div></Card>;
}
