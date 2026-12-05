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
import {
  flattenBoxes, mergeBoxesIntoRegions, normalizeRegions,
  type ColumnsRegion, type GridRegion, type Regions,
} from './regions';
import { loadComponent } from './components';
import ComponentBoundary from './ComponentBoundary';
import ComponentPanel, { DRAG_MIME } from './ComponentPanel';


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

/**
 * 按区域渲染。
 *
 * grid 区域仍然是熟悉的 GridLayout；columns 区域是一组分栏，每栏从上往下
 * 排列，条目高度可以是固定行数或 auto。区域之间纵向排列，不嵌套。
 *
 * 只有页面确实用了多个区域或 columns 时才会走到这里——单 grid 的页面继续
 * 走原来那条路径，行为不变。
 */
function RegionsView({
  regions, components, breakpoint, editing, interacting, gridEpoch, width,
  containerRef, change, setInteracting, resetGrid, renderWidget,
}: {
  regions: Regions;
  components: ComponentInstance[];
  breakpoint: 'desktop' | 'mobile';
  editing: boolean;
  interacting: boolean;
  gridEpoch: number;
  width: number;
  containerRef: RefObject<HTMLDivElement>;
  change: (items: GridItems) => void;
  setInteracting: (v: boolean) => void;
  resetGrid: () => void;
  renderWidget: (instance: ComponentInstance, box: GridBox) => ReactNode;
}) {
  const rowHeight = 48;
  const gap = 16;

  return (
    <div ref={containerRef as RefObject<HTMLDivElement>} className={`dashboard-grid ${editing ? 'is-editing' : ''}`}>
      {regions.map((region) => {
        if (region.mode === 'columns') {
          return (
            <ColumnsView
              key={region.id}
              region={region}
              components={components}
              breakpoint={breakpoint}
              rowHeight={rowHeight}
              gap={gap}
              renderWidget={renderWidget}
            />
          );
        }
        const items = (region as GridRegion).items.filter((b) => !b.hidden);
        if (!items.length) return null;
        return (
          <GridLayout
            key={`${region.id}-${gridEpoch}`}
            width={width}
            layout={items.flatMap((b) => {
              const c = components.find((c) => c.id === b.id);
              if (!c) return [];
              return [{
                i: b.id, x: b.x, y: b.y, w: b.w, h: b.h,
                minW: breakpoint === 'mobile' ? 1 : c.minSize?.[0] || 1,
                minH: c.minSize?.[1] || 1,
                maxW: breakpoint === 'mobile' ? 12 : c.maxSize?.[0] || 12,
                maxH: c.maxSize?.[1] || 100,
              }];
            })}
            gridConfig={{ cols: 12, rowHeight, margin: [gap, gap], containerPadding: [0, 0] }}
            dragConfig={{ enabled: editing && !interacting ? false : false, handle: '.widget-handle' }}
            resizeConfig={{ enabled: false }}
            compactor={noCompactor}
            onLayoutChange={change}
          >
            {items.map((box) => {
              const instance = components.find((c) => c.id === box.id);
              if (!instance) return null;
              return renderWidget(instance, box);
            })}
          </GridLayout>
        );
      })}
    </div>
  );
}

/** 一栏到底的分栏容器。 */
function ColumnsView({
  region, components, breakpoint, rowHeight, gap, renderWidget,
}: {
  region: ColumnsRegion;
  components: ComponentInstance[];
  breakpoint: 'desktop' | 'mobile';
  rowHeight: number;
  gap: number;
  renderWidget: (instance: ComponentInstance, box: GridBox) => ReactNode;
}) {
  const columns = region.columns || [];
  return (
    <div
      className="grid gap-4"
      style={{ gridTemplateColumns: columns.map((c) => `${c.width}fr`).join(' ') }}
    >
      {columns.map((col, ci) => (
        <div key={ci} className="flex min-w-0 flex-col" style={{ gap }}>
          {(col.items || []).map((item) => {
            const instance = components.find((c) => c.id === item.id);
            if (!instance) return null;
            const fixedH = typeof item.h === 'number' ? item.h : null;
            const box: GridBox = {
              id: item.id, x: 0, y: 0, w: col.width,
              h: fixedH ?? 0,
            };
            return (
              <div
                key={item.id}
                style={fixedH !== null ? { height: fixedH * rowHeight } : undefined}
                data-fixed-height={fixedH !== null ? '1' : undefined}
              >
                {renderWidget(instance, box)}
              </div>
            );
          })}
        </div>
      ))}
    </div>
  );
}

function Dashboard({page,refresh,onSidebar}:{page:PagePayload;refresh:()=>void;onSidebar?:(node:ReactNode|null)=>void}) {
  const definition=page.definition!;
  const {width,containerRef,mounted}=useContainerWidth();
  const breakpoint=width<720?'mobile':'desktop';
  const storageKey=`loomind:layout:${import.meta.env.BASE_URL}:${page.id}`;
  const initial=useMemo(()=>{
    // The file may be a flat box list (old) or a region list (new). Both are
    // read into regions; the editor works on the flattened boxes, and saving
    // merges them back into the regions they came from.
    const readBreakpoint=(raw:unknown)=>{
      const regions=normalizeRegions(raw);
      return {regions,boxes:flattenBoxes(regions)};
    };
    let source:{desktop:unknown;mobile:unknown}=page.layout as unknown as {desktop:unknown;mobile:unknown};
    if(isStatic) {
      const local=localStorage.getItem(storageKey);
      if(local) { try { source=JSON.parse(local); } catch { /* keep server copy */ } }
    }
    const d=readBreakpoint(source.desktop);
    const m=readBreakpoint(source.mobile);
    const layout={revision:String(page.layout_revision),desktop:d.boxes,mobile:m.boxes} as PageLayout;
    const regions={desktop:d.regions,mobile:m.regions};
    // Check the regions, not the flattened boxes: a columns region has every
    // item at (0,0), so a flat check would report them as overlapping.
    const checkable={revision:String(page.layout_revision),desktop:d.regions,mobile:m.regions};
    try {
      validateLayout(checkable as unknown as PageLayout,definition.components);
      return {layout,regions,error:'',repaired:0};
    } catch(e) {
      // A saved layout predates a size-rule change. Clamping to the component's
      // own min/max keeps the page usable; anything else stays an error, because
      // silently relocating cards would hide a real layout problem.
      const fixed=clampLayout(layout,definition.components);
      if(fixed.repaired>0) {
        try {
          const fixedRegions={desktop:normalizeRegions(fixed.layout.desktop),mobile:normalizeRegions(fixed.layout.mobile)};
          validateLayout({...fixed.layout,desktop:fixedRegions.desktop,mobile:fixedRegions.mobile} as unknown as PageLayout,components);
          return {layout:fixed.layout,regions:fixedRegions,error:'',repaired:fixed.repaired};
        }
        catch { /* fall through to the original error */ }
      }
      return {layout,regions,error:(e as Error).message,repaired:0};
    }
  // Data refresh never reinitializes a user's draft layout.
  // components.length belongs here: adding or removing one changes the layout
  // the same way a new revision does, and the draft must follow.
  },[page.id, definition.revision, definition.components.length, storageKey]);
  const [saved,setSaved]=useState<PageLayout>(initial.layout);
  // 编辑模式下的增删只改这里，退出编辑时才提交。清空时机跟 initial 一致。
  const [added,setAdded]=useState<ComponentInstance[]>([]);
  const [removed,setRemoved]=useState<string[]>([]);
  const components=useMemo(
    ()=>[
      ...definition.components.filter((c)=>!removed.includes(c.id)),
      ...added,
    ],
    [definition.components,removed,added],
  );
  // Where each box came from. Saving merges the flattened boxes back into these
  // shapes so a page with columns regions is not silently collapsed to one grid.
  const regionsRef=useRef(initial.regions);
  useEffect(()=>{regionsRef.current=initial.regions;},[initial]);
  const [draft,setDraft]=useState<PageLayout>(initial.layout);
  const draftRef=useRef(draft);
  const [gridEpoch,setGridEpoch]=useState(0);
  const gridEpochRef=useRef(0);
  const [interacting,setInteracting]=useState(false);
  // 从侧栏拖进来时显示一个提示，说明松手会发生什么。
  const [dragHint,setDragHint]=useState('');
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
        components={components}
        boxes={draft[breakpoint]||[]}
        onAddType={addType}
        onToggle={id=>placement(id,'toggle')}
        onRemove={dropComponent}
        disabled={busy}
      />
    );
    return ()=>{ onSidebar(null); };
  },[editing,draft,breakpoint,components,busy]);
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
        const comp=components.find(c=>c.id===box.id);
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
    try { validateLayout(next, components); updateDraft(next); }
    catch { /* grew into another card — keep the previous layout */ }
  },[measured, components]);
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
    setAdded([]);
    setRemoved([]);
  // Rewriting state on every page fetch would discard whatever the user is
  // dragging, so this only runs when the page identity changes.
  },[initial]);
  useEffect(()=>{
    try {
      // 有 columns 区域的页面，draft 里的坐标是摊平后编的，不能直接校验。
      const rs=regionsRef.current;
      const multi=rs.desktop.length>1||rs.mobile.length>1||rs.desktop[0]?.mode==='columns'||rs.mobile[0]?.mode==='columns';
      if(multi) {
        validateLayout({...draft,desktop:mergeBoxesIntoRegions(rs.desktop,draft.desktop),mobile:mergeBoxesIntoRegions(rs.mobile,draft.mobile)} as unknown as PageLayout,components);
      } else {
        validateLayout(draft,components);
      }
    }
    catch(e){setCompatible(false);setError((e as Error).message);}
  },[components,draft]);
  const reloadLayout=async()=>{
    try {
      const latest=await readPage(page.id);
      const raw=latest.layout;
      const nextRegions={desktop:normalizeRegions(raw.desktop),mobile:normalizeRegions(raw.mobile)};
      const layout={revision:String(latest.layout_revision),desktop:flattenBoxes(nextRegions.desktop),mobile:flattenBoxes(nextRegions.mobile)} as PageLayout;
      validateLayout(layout,components);
      regionsRef.current=nextRegions;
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
      // 拍平后的盒子只在单 grid 页面上有正确坐标；有 columns 区域的页面按
      // 区域校验。
      const submittedRegions={desktop:mergeBoxesIntoRegions(regionsRef.current.desktop,submitted.desktop),mobile:mergeBoxesIntoRegions(regionsRef.current.mobile,submitted.mobile)};
      validateLayout({...submitted,desktop:submittedRegions.desktop,mobile:submittedRegions.mobile} as unknown as PageLayout,components);

      // 编辑期间的增删、移动、缩放都在本地，这里一次提交。
      const payload={
        components,
        bindings:page.bindings||{},
        layout:{...submitted,desktop:submittedRegions.desktop,mobile:submittedRegions.mobile},
      };
      const result=await request<{ok?:boolean;revision?:number;components?:number;detail?:{message?:string};message?:string}>(
        `/api/v1/pages/${encodeURIComponent(page.id)}/edit`,
        {method:'PUT',body:JSON.stringify(payload)}
      );
      if(result?.ok!==true) throw new Error(
        (result?.detail&&typeof result.detail==='object'?result.detail.message:undefined)
        ||result?.message||'保存失败'
      );

      setAdded([]);setRemoved([]);
      setEditing(false);
      refresh();
      setNotice('已保存。');
    } catch(e) {setError((e as Error).message);}
    finally {setBusy(false);}
  };

  const exportLayout=()=>{
    const url=URL.createObjectURL(new Blob([JSON.stringify(draft,null,2)],{type:'application/json'}));
    const a=document.createElement('a');a.href=url;a.download=`${page.id}-layout.json`;a.click();URL.revokeObjectURL(url);
  };
  const importLayout=async(file?:File)=>{
    if(!file)return;
    try {const value=JSON.parse(await file.text());validateLayout(value,components);setImported(value);setError('');}
    catch(e){setError((e as Error).message);}
  };
  const rejectLayout=(cause:unknown)=>{
    setError((cause as Error).message);
    setNotice('');
    resetGrid();
  };
  const applyLayout=(next:PageLayout,remount=false)=>{
    try {
      validateLayout(next,components);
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
  const addType=(type:string)=>{
    if(busy||!editing)return;
    setError('');
    // 本地生成 id：和后端一样的规则，提交时原样带上去。不进后端就不会有
    // 半截状态——用户加错了点取消，盘上什么都没写。
    const base=type.replace(/([A-Z])/g,'-$1').toLowerCase().replace(/^-/,'');
    const existing=new Set([...components,...added].map(c=>c.id));
    let n=1;
    while(existing.has(`${base}-${n}`))n+=1;
    const id=`${base}-${n}`;
    const inst:ComponentInstance={id,type} as ComponentInstance;
    setAdded(prev=>[...prev,inst]);
    const boxes=draftRef.current[breakpoint];
    const size=inst.defaultSize||[4,3];
    const w=breakpoint==='mobile'?12:Math.min(12,Math.max(1,size[0]));
    const h=Math.max(1,size[1]);
    const box:GridBox={id,x:0,y:Math.max(0,...boxes.map(b=>b.y+b.h)),w,h};
    updateDraft({...draftRef.current,[breakpoint]:[...boxes,box]});
    resetGrid();
  };
  const dropComponent=(id:string)=>{
    if(busy||!editing)return;
    setError('');
    if(added.some(c=>c.id===id)) {
      setAdded(prev=>prev.filter(c=>c.id!==id));
    } else {
      setRemoved(prev=>prev.includes(id)?prev:[...prev,id]);
    }
    const boxes=draftRef.current[breakpoint].filter(b=>b.id!==id);
    updateDraft({...draftRef.current,[breakpoint]:boxes});
    resetGrid();
  };
  const placement=(id:string,action:'add'|'toggle'|'remove')=>{
    if(!editing||busy)return;
    const previous=draftRef.current;
    let boxes=previous[breakpoint];
    if(action==='add') {
      const instance=components.find(component=>component.id===id);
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
  // 单 grid 的页面完全走老路径；只有真的用了多区域或 columns 才换渲染器。
  const useRegions=(()=>{
    const rs=regionsRef.current[breakpoint];
    if(!rs||rs.length===0) return false;
    if(rs.length>1) return true;
    return rs[0].mode==='columns';
  })();
  const placed=draft[breakpoint];
  const visible=placed.filter(box=>!box.hidden);
  const renderWidget=(instance:ComponentInstance,box:GridBox)=>(
    <section key={instance.id} data-widget-id={instance.id} data-auto-height={instance.autoHeight?'1':undefined} className={`dashboard-widget ${instance.type==='Metric'?'widget-metric':''}`} aria-label={String(instance.props?.heading||instance.props?.label||instance.id)}>
      {(instance.type!=='Metric'||editing)&&<div className={`widget-heading ${editing?'widget-handle':''}`}><h2 className="truncate text-sm font-medium">{editing&&<span aria-hidden="true" className="mr-2 text-accent">⠿</span>}{String(instance.props?.heading||instance.props?.label||instance.id)}</h2>{editing&&<span className="text-xs text-dim">{box.w} × {box.h}</span>}</div>}
      <div className="widget-content"><ComponentBoundary resetKey={`${instance.type}:${instance.id}:${page.revision}:${JSON.stringify(page.data)}`}><Widget instance={instance} page={page} refresh={refresh} write={!isStatic&&page.capabilities.writeData?updateData:undefined} /></ComponentBoundary></div>
    </section>
  );
  const unused=components.filter(component=>!placed.some(box=>box.id===component.id));
  const labelFor=(id:string)=>{
    const instance=components.find(component=>component.id===id);
    return String(instance?.props?.title||instance?.props?.label||id);
  };
  const previewMinimumSizes=()=>{
    try {
      const next=structuredClone(draftRef.current);
      for(const bp of ['desktop','mobile'] as const) {
        const boxes=next[bp];
        for(const box of boxes) {
          const instance=components.find(component=>component.id===box.id);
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
      validateLayout(next,components);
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
    {dragHint&&<div role="status" className="pointer-events-none mb-3 rounded-card border border-accent bg-accent/5 px-3 py-2 text-sm text-accent">{dragHint}</div>}
    {repairedNote>0&&!error&&<p role="status" className="mb-4 text-sm text-dim">有 {repairedNote} 个组件的尺寸被调整到这个页面要求的最小值，拖到合适大小后保存即可固定。</p>}
    {error&&<div className="mb-4"><ErrorBox message={error} /><div className="mt-2 flex flex-wrap gap-2"><button className="btn" onClick={reloadLayout}>重新读取已保存布局</button>{!compatible&&error.includes('尺寸限制')&&<button className="btn" onClick={previewMinimumSizes}>按最小尺寸预览</button>}</div></div>}
    {dataError&&<div className="mb-4"><ErrorBox message={`页面数据不符合 Schema：${dataError}`} /></div>}
    {imported&&<section role="dialog" aria-label="布局导入预览" className="mb-4 rounded-card border border-accent bg-panel p-4"><h2 className="font-semibold">布局导入预览</h2><p className="my-2 text-sm text-dim">包含宽屏 {imported.desktop.length} 个、窄屏 {imported.mobile.length} 个组件。应用后可预览，保存才会替换已有布局。</p><div className="max-h-48 overflow-auto"><table className="w-full text-left text-sm"><thead><tr><th>断点</th><th>组件</th><th>位置</th><th>尺寸</th></tr></thead><tbody>{(['desktop','mobile'] as const).flatMap(bp=>imported[bp].map(b=><tr key={`${bp}-${b.id}`}><td>{bp}</td><td>{b.id}</td><td>{b.x}, {b.y}</td><td>{b.w} × {b.h}</td></tr>))}</tbody></table></div><div className="mt-3 flex gap-2"><button className="btn" onClick={()=>setImported(null)}>取消导入</button><button className="btn-primary" onClick={()=>{updateDraft({...imported,revision:String(revision)});resetGrid();setImported(null);setEditing(true);setCompatible(true);setError('');}}>应用到预览</button></div></section>}
    {useRegions&&mounted&&compatible&&visible.length>0?(
      <RegionsView
        regions={regionsRef.current[breakpoint]}
        components={components}
        breakpoint={breakpoint}
        editing={editing}
        interacting={interacting}
        gridEpoch={gridEpoch}
        width={width}
        containerRef={containerRef as RefObject<HTMLDivElement>}
        change={change}
        setInteracting={setInteracting}
        resetGrid={resetGrid}
        renderWidget={renderWidget}
      />
    ):(
    <div
      ref={containerRef as RefObject<HTMLDivElement>}
      className={`dashboard-grid ${editing?'is-editing':''}`}
      onDragOver={e=>{
        if(!editing||!e.dataTransfer.types.includes(DRAG_MIME))return;
        e.preventDefault();
        e.dataTransfer.dropEffect='copy';
        if(!dragHint)setDragHint('松手加到这里最下方');
      }}
      onDragLeave={e=>{
        if(e.currentTarget.contains(e.relatedTarget as Node))return;
        setDragHint('');
      }}
      onDrop={e=>{
        if(!editing)return;
        const type=e.dataTransfer.getData(DRAG_MIME);
        if(!type)return;
        e.preventDefault();
        setDragHint('');
        addType(type);
      }}
    >
      {mounted&&compatible&&visible.length>0&&<GridLayout key={gridEpoch} width={width} layout={visible.flatMap(b=>{
        const c=components.find(c=>c.id===b.id);
        // A box left behind by another page must not take the whole app down.
        if(!c) return [];
        return [{i:b.id,x:b.x,y:b.y,w:b.w,h:b.h,minW:breakpoint==='mobile'?1:c.minSize?.[0]||1,minH:c.minSize?.[1]||1,maxW:breakpoint==='mobile'?12:c.maxSize?.[0]||12,maxH:c.maxSize?.[1]||100}];
      })} gridConfig={{cols:12,rowHeight:48,margin:[16,16],containerPadding:[0,0]}} dragConfig={{enabled:editing&&!busy,handle:'.widget-handle',allowMobileScroll:true}} resizeConfig={{enabled:editing&&!busy,handles:['e','s','se']}}
          compactor={noCompactor} onLayoutChange={change} onDragStart={()=>setInteracting(true)} onResizeStart={()=>setInteracting(true)}
          // 拖到左边栏外面就当作删除。网格用的是鼠标事件，不是 HTML5 拖放，
          // 所以只能从落点坐标判断。
          onDragStop={(items,_old,_next,_ph,event)=>{
            setInteracting(false);
            const panel=document.querySelector('[data-component-panel]');
            const x=(event as MouseEvent|undefined)?.clientX;
            if(panel&&typeof x==='number'&&x<panel.getBoundingClientRect().right){
              const dropped=items.find(it=>it.i===(_next as {i?:string})?.i);
              const id=(_next as {i?:string})?.i ?? dropped?.i;
              if(id){dropComponent(id);return;}
            }
            change(items);
          }}
          onResizeStop={items=>{change(items);setInteracting(false);}}>
        {visible.map(box=>{
          const instance=components.find(component=>component.id===box.id);
          if(!instance) return null;
          return renderWidget(instance,box);
        })}
      </GridLayout>}
      {compatible&&visible.length===0&&<Empty>{editing?'从未使用的组件中添加组件，或显示已隐藏的组件。':'页面暂无显示中的组件，点击右下角铅笔调整。'}</Empty>}
    </div>
    )}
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
