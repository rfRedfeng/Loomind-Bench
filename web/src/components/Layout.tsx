import { useCallback, useEffect, useRef, useState, type ReactNode } from 'react';
import { Link, NavLink, useLocation } from 'react-router-dom';
import { usePageRegistry } from '../page-system/PageRegistry';
import { isStatic } from '../page-system/transport';
import NavIcon from './NavIcon';
import {toggleAppearance} from '../appearance/runtime';

/** Shared shell: centered top navigation and a page that grows in normal flow. */
export default function Layout({title,subtitle,actions,statistics,sidebar,children}:{title?:ReactNode;subtitle?:ReactNode;actions?:ReactNode;statistics?:ReactNode;sidebar?:ReactNode;children:ReactNode}) {
 const pages=usePageRegistry();
 const location=useLocation();
 const primary=pages.filter(p=>p.kind!=='system');
 const secondary=pages.filter(p=>p.kind==='system');
 const navRef=useRef<HTMLElement>(null);
 const [overflow,setOverflow]=useState({left:false,right:false});

 const syncOverflow=useCallback(()=>{
  const el=navRef.current;
  if(!el)return;
  const maxLeft=el.scrollWidth-el.clientWidth;
  setOverflow({left:el.scrollLeft>2,right:maxLeft-el.scrollLeft>2});
 },[]);

 useEffect(()=>{
  const el=navRef.current;
  if(!el)return;
  syncOverflow();
  const onWheel=(e:WheelEvent)=>{
   if(el.scrollWidth<=el.clientWidth+1)return;
   if(Math.abs(e.deltaY)>Math.abs(e.deltaX)){
    e.preventDefault();
    el.scrollLeft+=e.deltaY;
   }
  };
  el.addEventListener('scroll',syncOverflow,{passive:true});
  el.addEventListener('wheel',onWheel,{passive:false});
  const ro=new ResizeObserver(syncOverflow);
  ro.observe(el);
  window.addEventListener('resize',syncOverflow);
  return()=>{
   el.removeEventListener('scroll',syncOverflow);
   el.removeEventListener('wheel',onWheel);
   ro.disconnect();
   window.removeEventListener('resize',syncOverflow);
  };
 },[syncOverflow,primary.length]);

 useEffect(()=>{
  const el=navRef.current;
  if(!el)return;
  const active=el.querySelector('.workspace-nav-link.is-active') as HTMLElement|null;
  active?.scrollIntoView({block:'nearest',inline:'nearest'});
  syncOverflow();
 },[location.pathname,primary.length,syncOverflow]);

 const scrollNav=(dir:-1|1)=>{
  const el=navRef.current;
  if(!el)return;
  const step=Math.max(160,Math.round(el.clientWidth*0.65));
  el.scrollBy({left:dir*step,behavior:'smooth'});
 };

 const link=(p:typeof pages[number])=><NavLink key={p.id} to={p.route} end={p.route==='/'} className={({isActive})=>`workspace-nav-link ${isActive?'is-active':''}`}><NavIcon id={p.id}/><span>{p.id==='overview'?'总览':p.label}</span></NavLink>;
 return <div className="workspace-shell">
  <a className="sr-only focus:not-sr-only" href="#main-content">跳至主内容</a>
  <header className="workspace-topbar"><div className="workspace-topbar-inner">
   <Link className="workspace-brand" to={primary[0]?.route||'/'}>Loomind<span className="text-accent">.</span></Link>
   <span className="workspace-date"><i/>{new Intl.DateTimeFormat('zh-CN',{month:'2-digit',day:'2-digit'}).format(new Date())}</span>
   <div className="workspace-nav-wrap">
    {overflow.left&&<button type="button" className="workspace-nav-arrow" aria-label="向左滚动导航" onClick={()=>scrollNav(-1)}>‹</button>}
    <nav ref={navRef} className="workspace-nav" aria-label="主导航">{primary.map(link)}</nav>
    {overflow.right&&<button type="button" className="workspace-nav-arrow" aria-label="向右滚动导航" onClick={()=>scrollNav(1)}>›</button>}
   </div>
   <nav className="workspace-nav workspace-nav-secondary" aria-label="设置导航">{secondary.map(link)}<button type="button" className="btn px-2" aria-label="切换明暗主题" onClick={toggleAppearance}>◐</button>{isStatic&&<span className="chip">本地快照</span>}</nav>
  </div></header>
  <main id="main-content" className="workspace-main">
   {(title||actions)&&<header className="workspace-page-heading">
    <div className="workspace-page-title"><h1>{title==='协作总览'?'总览':title}</h1>{subtitle&&<p>{subtitle}</p>}</div>
    {actions&&<div className="workspace-page-actions">{actions}</div>}
    {statistics&&<div className="workspace-page-statistics">{statistics}</div>}
   </header>}
   {sidebar&&<aside>{sidebar}</aside>}{children}
  </main>
 </div>;
}
