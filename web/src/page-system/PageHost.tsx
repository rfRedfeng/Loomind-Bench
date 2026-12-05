import { useEffect, useMemo, useRef, useState, type ReactNode, type RefObject } from 'react';
import GridLayout, { useContainerWidth, noCompactor, verticalCompactor, type Layout as GridItems } from 'react-grid-layout';
import 'react-grid-layout/css/styles.css';
import 'react-resizable/css/styles.css';
import Layout from '../components/Layout';
import { ErrorBox, Loading, Empty } from '../components/States';
import { useApi } from '../hooks/useApi';
import { request } from '../api';
import type { ComponentInstance, ComponentProps, ComponentRegistration, GridBox, PageLayout, PagePayload } from './types';
import { readPage, writeData, addComponent, removeComponent, isStatic } from './transport';
import { validateData, validateLayout, resolveBinding } from './validation';
import { loadComponent } from './components';
import ComponentBoundary from './ComponentBoundary';
import ComponentPanel from './ComponentPanel';


/**
 * A component added from the catalogue has no `bind` yet, so there is nothing
 * to resolve. Handing it `undefined` makes every list component throw on
 * `.length`, which surfaces as "组件错误" on a card the user just placed.
 *
 * The empty value for its declared type renders as the component's own empty
 * state instead — "暂无记录" rather than a stack trace.
 */
function emptyFor(schema: Record<string, unknown>): unknown {
  const t = schema?.type;
  if (Array.isArray(t)) {
    if (t.includes('array')) return [];
    if (t.includes('number')) return 0;
    if (t.includes('string')) return '';
    return null;
  }
  if (t === 'array') return [];
  if (t === 'number' || t === 'integer') return 0;
  if (t === 'string') return '';
  if (t === 'object') return {};
  return null;
}

function Widget({instance, page, refresh, write}: {instance:ComponentInstance;page:PagePayload;refresh:()=>void;write?:ComponentProps['writeData']}) {
  const [entry,setEntry]=useState<ComponentRegistration>();
  const [error,setError]=useState('');
  useEffect(()=>{
    let active=true;
    loadComponent(instance.type).then(c=>{if(active)setEntry(c);}).catch(e=>{if(active)setError(e.message);});
    return ()=>{active=false;};
  },[instance.type]);
  if(error) throw new Error(error);
  if(!entry) return <Loading what="加载组件" />;
  // Binding lives in binding.json now. The old `instance.bind` is still read
  // as a fallback so pages that have not been migrated keep working.
  const binding: Record<string,string> =
    (page.bindings && page.bindings[instance.id]) ||
    (instance.bind ? { data: instance.bind } : {});

  const names = Object.keys(binding);
  const bound = names.length > 0;
  const inputs: Record<string,unknown> = {};
  for (const name of names) inputs[name] = resolveBinding(page.data, binding[name]);

  const data = bound
    ? inputs.data
    : emptyFor(entry.dataSchema as Record<string,unknown>);

  // Only check the shape when this component declares what it wants.
  if (bound && inputs.data !== undefined) validateData(entry.dataSchema, data);

  const View = entry.render;
  return <View inputs={inputs} data={data} config={instance.props||{}} autoHeight={instance.autoHeight} refresh={refresh} reload={refresh} writeData={write} />;
}

/**
 * Pull every box back inside its component's size limits.
 *
 * Only sizes change — positions stay. If the result still overlaps we leave the
 * layout alone and let the normal error path report it, because moving cards
 * around on the user's behalf is worse than asking them to fix it.
 */
function clampLayout(layout:PageLayout, components:ComponentInstance[]):{layout:PageLayout;repaired:number} {
  let repaired=0;
  const next:PageLayout={...layout};
  for(const bp of ['desktop','mobile'] as const) {
    const boxes=layout[bp]||[];
    next[bp]=boxes.map(box=>{
      const comp=components.find(c=>c.id===box.id);
      if(!comp) return box;
      const min=comp.minSize||[1,1], max=comp.maxSize||[12,100];
      const mobile=bp==='mobile';
      const w=Math.min(max[0],Math.max(min[0],box.w));
      const fixedW=mobile?12:w;
      const h=Math.min(max[1],Math.max(min[1],box.h));
      const x=mobile?0:Math.min(box.x,12-fixedW);
      if(fixedW!==box.w||h!==box.h||x!==box.x) repaired+=1;
      return {...box,x,w:fixedW,h};
    });
  }
  return {layout:next,repaired};
}

function Dashboard({page,refresh,onSidebar}:{page:PagePayload;refresh:()=>void;onSidebar?:(node:ReactNode|null)=>void}) {
  const definition=page.definition!;
  const {width,containerRef,mounted}=useContainerWidth();
  const breakpoint=width<720?'mobile':'desktop';
  const storageKey=`loomind:layout:${import.meta.env.BASE_URL}:${page.id}`;
  const initial=useMemo(()=>{
    // Declared outside the try so the repair path can still reach it.
    let layout=page.layout;
    try {
      if(isStatic) {
        const local=localStorage.getItem(storageKey);
        if(local) layout=JSON.parse(local);
      }
      validateLayout(layout,definition.components);
      return {layout,error:'',repaired:0};
    } catch(e) {
      // A saved layout predates a size-rule change. Clamping to the component's
      // own min/max keeps the page usable; anything else stays an error, because
      // silently relocating cards would hide a real layout problem.
      const fixed=clampLayout(layout,definition.components);
      if(fixed.repaired>0) {
        try { validateLayout(fixed.layout,definition.components); return {layout:fixed.layout,error:'',repaired:fixed.repaired}; }
        catch { /* fall through to the original error */ }
      }
      return {layout:page.layout,error:(e as Error).message,repaired:0};
    }
  // Data refresh never reinitializes a user's draft layout.
  // components.length belongs here: adding or removing one changes the layout
  // the same way a new revision does, and the draft must follow.
  },[page.id, definition.revision, definition.components.length, storageKey]);
  const [saved,setSaved]=useState<PageLayout>(initial.layout);
  const [draft,setDraft]=useState<PageLayout>(initial.layout);
  const draftRef=useRef(draft);
  const [gridEpoch,setGridEpoch]=useState(0);
  const gridEpochRef=useRef(0);
  const [interacting,setInteracting]=useState(false);
  const resetGrid=()=>{
    setInteracting(false);
    gridEpochRef.current+=1;
    setGridEpoch(gridEpochRef.current);
  };
  const updateDraft=(layout:PageLayout)=>{
    draftRef.current=layout;
    setDraft(layout);
  };
  const [revision,setRevision]=useState(page.layout_revision);
  const [editing,setEditing]=useState(false);
  const [busy,setBusy]=useState(false);
  const [error,setError]=useState(initial.error);
  const [notice,setNotice]=useState('');
  const [compatible,setCompatible]=useState(!initial.error);
  const [repairedNote,setRepairedNote]=useState(initial.repaired||0);
  // Edit mode swaps the nav for the component panel. Rendered through a callback
  // because Layout sits above Dashboard and owns the column.
  useEffect(()=>{
    if(!onSidebar) return;
    if(!editing){ onSidebar(null); return; }
    onSidebar(
      <ComponentPanel
        components={definition.components}
        boxes={draft[breakpoint]||[]}
        onAddType={addType}
        onToggle={id=>placement(id,'toggle')}
        onRemove={dropComponent}
        disabled={busy}
      />
    );
    return ()=>{ onSidebar(null); };
  },[editing,draft,breakpoint,definition.components,busy]);
  // Content height per component, in px, reported by Widget.
  const [measured,setMeasured]=useState<Record<string,number>>({});
  const rowStep=48+16; // rowHeight + vertical margin from gridConfig
  useEffect(()=>{ setRepairedNote(initial.repaired||0); },[initial]);
  // Auto-height: only components that declare `autoHeight` follow their content.
  // Everything else keeps the row span it was given — a metric that grows to
  // fill a number is just a large empty box, and a chart needs a stable height.
  //
  // Measured from `.widget-content`'s scrollHeight, which reflects real content
  // even while the box is clipped, so the value does not depend on the current
  // row span (which would feed back into itself).
  useEffect(()=>{
    if(busy||!editing&&!mounted) return;
    const id=window.setTimeout(()=>{
      const next:Record<string,number>={};
      document.querySelectorAll<HTMLElement>('.dashboard-widget[data-widget-id]').forEach(el=>{
        const wid=el.dataset.widgetId;
        const content=el.querySelector<HTMLElement>('.widget-content');
        if(wid&&content) next[wid]=content.scrollHeight;
      });
      setMeasured(prev=>{
        const keys=Object.keys(next);
        if(!keys.length) return prev;
        const same=keys.every(k=>prev[k]===next[k]);
        return same?prev:next;
      });
    },60);
    return ()=>window.clearTimeout(id);
  },[page.data,breakpoint,mounted,page.revision]);

  useEffect(()=>{
    if(busy||!Object.keys(measured).length) return;
    let changed=false;
    const next={...draftRef.current};
    for(const bp of ['desktop','mobile'] as const) {
      const boxes=next[bp]||[];
      next[bp]=boxes.map(box=>{
        const comp=definition.components.find(c=>c.id===box.id);
        if(!comp?.autoHeight) return box;
        const px=measured[box.id];
        if(!px) return box;
        const min=comp.minSize||[1,1], max=comp.maxSize||[12,100];
        // widget-content has 16px padding top and bottom.
        const want=Math.max(min[1], Math.min(max[1], Math.ceil((px+16)/rowStep)));
        if(want===box.h) return box;
        changed=true;
        return {...box, h:want};
      });
    }
    if(!changed) return;
    try { validateLayout(next, definition.components); updateDraft(next); }
    catch { /* grew into another card — keep the previous layout */ }
  },[measured, definition.components]);
  const [imported,setImported]=useState<PageLayout|null>(null);
  const input=useRef<HTMLInputElement>(null);
  const [dataRevision,setDataRevision]=useState(page.revision);
  useEffect(()=>setDataRevision(page.revision),[page.revision]);
  // `initial` is a useMemo keyed on the page, so it changes when the route does.
  // State does not follow a memo on its own: without this the draft keeps the
  // previous page's boxes, every lookup against the new components returns
  // undefined, and the whole tree unmounts.
  useEffect(()=>{
    draftRef.current=initial.layout;
    setSaved(initial.layout);
    setDraft(initial.layout);
    setRevision(page.layout_revision);
    setCompatible(!initial.error);
    setError(initial.error);
    setEditing(false);
    setNotice('');
    setImported(null);
  // Rewriting state on every page fetch would discard whatever the user is
  // dragging, so this only runs when the page identity changes.
  },[initial]);
  useEffect(()=>{
    try {validateLayout(draft,definition.components);}
    catch(e){setCompatible(false);setError((e as Error).message);}
  },[definition.components,draft]);
  const reloadLayout=async()=>{
    try {
      const latest=await readPage(page.id);
      const layout=isStatic?JSON.parse(localStorage.getItem(storageKey)||JSON.stringify(latest.layout)):latest.layout;
      validateLayout(layout,definition.components);
      setSaved(layout);updateDraft(layout);setRevision(latest.layout_revision);setEditing(false);setCompatible(true);setError('');
      resetGrid();
    } catch(e){setError((e as Error).message);}
  };
  const updateData:ComponentProps['writeData']=async data=>{
    validateData(definition.schema,data);
    const rev=await writeData(page.id,data,dataRevision);setDataRevision(rev);refresh();
  };
  const save=async()=>{
    setBusy(true);setError('');setNotice('');
    try {
      const submitted=structuredClone(draftRef.current);
      validateLayout(submitted,definition.components);
      let rev=revision+1;
      if(!isStatic) {
        const result=await request<{ok?:boolean;revision?:number;reason?:string;message?:string;detail?:string}>(
          `/api/v1/pages/${encodeURIComponent(page.id)}/layout`,
          {method:'PUT',body:JSON.stringify({layout:submitted,revision})}
        );
        if(result?.ok!==true) throw new Error(result?.message||result?.detail||result?.reason||'布局保存失败');
        const serverRevision=result.revision;
        if(typeof serverRevision!=='number'||!Number.isInteger(serverRevision)||serverRevision<=revision) throw new Error('布局保存失败：服务端未返回有效的新 revision');
        rev=serverRevision;
      }
      const next={...submitted,revision:String(rev)};
      if(isStatic) localStorage.setItem(storageKey,JSON.stringify(next));
      setRevision(rev);setSaved(next);updateDraft(next);setEditing(false);setCompatible(true);
      setNotice(isStatic?'布局已保存在此浏览器。':'布局已保存。');
    } catch(e) {setError((e as Error).message);}
    finally {setBusy(false);}
  };
  const exportLayout=()=>{
    const url=URL.createObjectURL(new Blob([JSON.stringify(draft,null,2)],{type:'application/json'}));
    const a=document.createElement('a');a.href=url;a.download=`${page.id}-layout.json`;a.click();URL.revokeObjectURL(url);
  };
  const importLayout=async(file?:File)=>{
    if(!file)return;
    try {const value=JSON.parse(await file.text());validateLayout(value,definition.components);setImported(value);setError('');}
    catch(e){setError((e as Error).message);}
  };
  const rejectLayout=(cause:unknown)=>{
    setError((cause as Error).message);
    setNotice('');
    resetGrid();
  };
  const applyLayout=(next:PageLayout,remount=false)=>{
    try {
      validateLayout(next,definition.components);
      if(JSON.stringify(next)!==JSON.stringify(draftRef.current)) {
        updateDraft(next);
        setError('');setNotice('');
        if(remount)resetGrid();
      }
    } catch(cause) {rejectLayout(cause);}
  };
  const change=(items:GridItems)=>{
    // Ignore callbacks from a grid replaced by a component placement action.
    if(!editing||busy||gridEpoch!==gridEpochRef.current)return;
    const previous=draftRef.current;
    const current=previous[breakpoint];
    const moved=new Map(items.map(({i,x,y,w,h})=>[i,{id:i,x,y,w,h}]));
    if(items.length!==current.filter(box=>!box.hidden).length||items.some(item=>!current.some(box=>box.id===item.i&&!box.hidden))) {
      rejectLayout(new Error('网格与当前已放置组件不一致'));return;
    }
    // Hidden boxes keep their exact coordinates and metadata through a drag.
    const boxes=current.map(box=>box.hidden?box:{...box,...moved.get(box.id)});
    applyLayout({...previous,[breakpoint]:boxes});
  };
  // Adding a type changes page.json on the server, so the whole page has to be
  // refetched — the component list, the layout and the data all shift together.
  const addType=async(type:string)=>{
    if(busy)return;
    setBusy(true);setError('');
    try {
      await addComponent(page.id,type);
      refresh();
    } catch(e) { setError((e as Error).message); }
    finally { setBusy(false); }
  };
  const dropComponent=async(id:string)=>{
    if(busy)return;
    setBusy(true);setError('');
    try {
      await removeComponent(page.id,id);
      refresh();
    } catch(e) { setError((e as Error).message); }
    finally { setBusy(false); }
  };
  const placement=(id:string,action:'add'|'toggle'|'remove')=>{
    if(!editing||busy)return;
    const previous=draftRef.current;
    let boxes=previous[breakpoint];
    if(action==='add') {
      const instance=definition.components.find(component=>component.id===id);
      if(!instance||boxes.some(box=>box.id===id))return;
      const minimum=instance.minSize||[1,1],maximum=instance.maxSize||[12,100];
      const size=instance.defaultSize||[4,4];
      const w=breakpoint==='mobile'?12:Math.min(maximum[0],12,Math.max(minimum[0],size[0]));
      const h=Math.min(maximum[1],Math.max(minimum[1],size[1]));
      const box:GridBox={id,x:0,y:Math.max(0,...boxes.map(box=>box.y+box.h)),w,h};
      boxes=[...boxes,box];
    } else if(action==='remove') {
      boxes=boxes.filter(box=>box.id!==id);
    } else {
      boxes=boxes.map(box=>{
        if(box.id!==id)return box;
        if(!box.hidden)return {...box,hidden:true};
        const {hidden,...visible}=box;
        return visible;
      });
    }
    applyLayout({...previous,[breakpoint]:boxes},true);
  };
  const placed=draft[breakpoint];
  const visible=placed.filter(box=>!box.hidden);
  const unused=definition.components.filter(component=>!placed.some(box=>box.id===component.id));
  const labelFor=(id:string)=>{
    const instance=definition.components.find(component=>component.id===id);
    return String(instance?.props?.title||instance?.props?.label||id);
  };
  const previewMinimumSizes=()=>{
    try {
      const next=structuredClone(draftRef.current);
      for(const bp of ['desktop','mobile'] as const) {
        const boxes=next[bp];
        for(const box of boxes) {
          const instance=definition.components.find(component=>component.id===box.id);
          if(!instance)throw new Error(`未知组件 ${box.id}`);
          const minimum=instance.minSize||[1,1];
          box.w=Math.max(box.w,bp==='desktop'?minimum[0]:1);
          box.h=Math.max(box.h,minimum[1]);
          box.x=Math.min(box.x,12-box.w);
        }
        const arranged:GridBox[]=[];
        for(const box of [...boxes].filter(box=>!box.hidden).sort((a,b)=>a.y-b.y||a.x-b.x)) {
          let collisions:GridBox[];
          while((collisions=arranged.filter(other=>box.x<other.x+other.w&&other.x<box.x+box.w&&box.y<other.y+other.h&&other.y<box.y+box.h)).length) {
            box.y=Math.max(...collisions.map(other=>other.y+other.h));
          }
          arranged.push(box);
        }
      }
      validateLayout(next,definition.components);
      updateDraft(next);setCompatible(true);setEditing(true);setError('');resetGrid();
      setNotice('已按最小尺寸生成布局预览，保存后生效。');
    } catch(cause) {rejectLayout(cause);}
  };
  let dataError='';
  try {validateData(definition.schema,page.data);} catch(e) {dataError=(e as Error).message;}
  return <>
    {editing&&<div className="page-toolbar mb-5 flex flex-wrap items-center justify-between gap-3 rounded-card border border-line bg-panel p-3">
      <p className="text-sm text-dim">拖动标题栏移动，拉伸右下角调整大小</p>
      <div className="ml-auto flex flex-wrap items-center gap-2">
        <button className="btn" onClick={refresh} disabled={busy}>刷新数据</button>
        <button className="btn" onClick={exportLayout}>导出布局</button>
        <button className="btn" onClick={()=>input.current?.click()} disabled={busy}>导入布局</button>
        <button className="btn" disabled={busy} onClick={()=>{updateDraft(saved);setEditing(false);setError(initial.error);resetGrid();}}>取消</button>
        <button className="btn-primary" disabled={busy} onClick={save}>{busy?'保存中…':'保存布局'}</button>
        <input ref={input} type="file" accept="application/json,.json" className="hidden" aria-label="导入布局文件" onChange={e=>{void importLayout(e.target.files?.[0]);e.target.value='';}} />
      </div>
    </div>}
    {!editing&&<button type="button" className="btn-primary fixed bottom-6 right-6 z-30 flex h-12 w-12 items-center justify-center rounded-full p-0 shadow-sm" style={{bottom:'calc(1.5rem + env(safe-area-inset-bottom))'}} aria-label="编辑布局" title="编辑布局" disabled={!compatible} onClick={()=>{setEditing(true);setNotice('');}}><svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true"><path d="m16 3 5 5M4 15 15.5 3.5a3.5 3.5 0 0 1 5 5L9 20l-6 1 1-6Z" /></svg></button>}
    {notice&&<p role="status" className="mb-4 text-sm text-ok">{notice}</p>}
    {repairedNote>0&&!error&&<p role="status" className="mb-4 text-sm text-dim">有 {repairedNote} 个组件的尺寸被调整到这个页面要求的最小值，拖到合适大小后保存即可固定。</p>}
    {error&&<div className="mb-4"><ErrorBox message={error} /><div className="mt-2 flex flex-wrap gap-2"><button className="btn" onClick={reloadLayout}>重新读取已保存布局</button>{!compatible&&error.includes('尺寸限制')&&<button className="btn" onClick={previewMinimumSizes}>按最小尺寸预览</button>}</div></div>}
    {dataError&&<div className="mb-4"><ErrorBox message={`页面数据不符合 Schema：${dataError}`} /></div>}
    {imported&&<section role="dialog" aria-label="布局导入预览" className="mb-4 rounded-card border border-accent bg-panel p-4"><h2 className="font-semibold">布局导入预览</h2><p className="my-2 text-sm text-dim">包含宽屏 {imported.desktop.length} 个、窄屏 {imported.mobile.length} 个组件。应用后可预览，保存才会替换已有布局。</p><div className="max-h-48 overflow-auto"><table className="w-full text-left text-sm"><thead><tr><th>断点</th><th>组件</th><th>位置</th><th>尺寸</th></tr></thead><tbody>{(['desktop','mobile'] as const).flatMap(bp=>imported[bp].map(b=><tr key={`${bp}-${b.id}`}><td>{bp}</td><td>{b.id}</td><td>{b.x}, {b.y}</td><td>{b.w} × {b.h}</td></tr>))}</tbody></table></div><div className="mt-3 flex gap-2"><button className="btn" onClick={()=>setImported(null)}>取消导入</button><button className="btn-primary" onClick={()=>{updateDraft({...imported,revision:String(revision)});resetGrid();setImported(null);setEditing(true);setCompatible(true);setError('');}}>应用到预览</button></div></section>}
    <div ref={containerRef as RefObject<HTMLDivElement>} className={`dashboard-grid ${editing?'is-editing':''}`}>
      {mounted&&compatible&&visible.length>0&&<GridLayout key={gridEpoch} width={width} layout={visible.flatMap(b=>{
        const c=definition.components.find(c=>c.id===b.id);
        // A box left behind by another page must not take the whole app down.
        if(!c) return [];
        return [{i:b.id,x:b.x,y:b.y,w:b.w,h:b.h,minW:breakpoint==='mobile'?1:c.minSize?.[0]||1,minH:c.minSize?.[1]||1,maxW:breakpoint==='mobile'?12:c.maxSize?.[0]||12,maxH:c.maxSize?.[1]||100}];
      })} gridConfig={{cols:12,rowHeight:48,margin:[16,16],containerPadding:[0,0]}} dragConfig={{enabled:editing&&!busy,handle:'.widget-handle',allowMobileScroll:true}} resizeConfig={{enabled:editing&&!busy,handles:['e']}} compactor={editing&&interacting?verticalCompactor:noCompactor} onLayoutChange={change} onDragStart={()=>setInteracting(true)} onResizeStart={()=>setInteracting(true)} onDragStop={items=>{change(items);setInteracting(false);}} onResizeStop={items=>{change(items);setInteracting(false);}}>
        {visible.map(box=>{
          const instance=definition.components.find(component=>component.id===box.id);
          if(!instance) return null;
          return <section key={instance.id} data-widget-id={instance.id} data-auto-height={instance.autoHeight?'1':undefined} className={`dashboard-widget ${instance.type==='Metric'?'widget-metric':''}`} aria-label={String(instance.props?.heading||instance.props?.label||instance.id)}>
          {(instance.type!=='Metric'||editing)&&<div className={`widget-heading ${editing?'widget-handle':''}`}><h2 className="truncate text-sm font-medium">{editing&&<span aria-hidden="true" className="mr-2 text-accent">⠿</span>}{String(instance.props?.heading||instance.props?.label||instance.id)}</h2>{editing&&<span className="text-xs text-dim">{draft[breakpoint].find(b=>b.id===instance.id)?.w} × {draft[breakpoint].find(b=>b.id===instance.id)?.h}</span>}</div>}
          <div className="widget-content"><ComponentBoundary resetKey={`${instance.type}:${instance.bind}:${page.revision}:${JSON.stringify(page.data)}`}><Widget instance={instance} page={page} refresh={refresh} write={!isStatic&&page.capabilities.writeData?updateData:undefined} /></ComponentBoundary></div>
        </section>;})}
      </GridLayout>}
      {compatible&&visible.length===0&&<Empty>{editing?'从未使用的组件中添加组件，或显示已隐藏的组件。':'页面暂无显示中的组件，点击右下角铅笔调整。'}</Empty>}
    </div>
  </>;
}
export default function PageHost({id}:{id:string}) {
  const page=useApi(()=>readPage(id),[id]);
  useEffect(()=>{
    if(isStatic)return;
    const refresh=()=>{if(document.visibilityState==='visible')page.reload();};
    const timer=window.setInterval(refresh,30000);
    window.addEventListener('focus',refresh);
    return()=>{window.clearInterval(timer);window.removeEventListener('focus',refresh);};
  },[page.reload]);
  const [sidebar,setSidebar]=useState<ReactNode|null>(null);
  return <Layout title={page.data?.label||'页面'} sidebar={sidebar}>{page.error?<ErrorBox message={page.error} onRetry={page.reload} />:page.data?.definition?<Dashboard key={id} page={page.data} refresh={page.reload} onSidebar={setSidebar} />:<Loading />}</Layout>;
}
