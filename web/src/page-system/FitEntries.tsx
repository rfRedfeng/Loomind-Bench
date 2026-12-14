import { useLayoutEffect, useRef, useState, type Key, type ReactNode } from 'react';
import { createPortal } from 'react-dom';

type Entry = { id: Key; content: ReactNode };
/** Measure whole entries at the card's width, reserving room for the remainder. */
export default function FitEntries({items,limit=5,fit=true,role,label}:{items:Entry[];limit?:number;fit?:boolean;role?:'tablist'|'tabpanel';label?:string}) {
  const container=useRef<HTMLDivElement>(null);
  const probe=useRef<HTMLDivElement>(null);
  const remainder=useRef<HTMLParagraphElement>(null);
  const [width,setWidth]=useState(0);
  const [count,setCount]=useState(0);
  const candidates=fit?items.slice(0,limit):items;
  useLayoutEffect(()=>{
    if(!fit){ setCount(items.length); return; }
    const root=container.current,measurement=probe.current;
    if(!root||!measurement)return;
    const measure=()=>{
      const availableWidth=root.clientWidth;
      setWidth(previous=>previous===availableWidth?previous:availableWidth);
      if(!availableWidth||Math.abs(measurement.getBoundingClientRect().width-availableWidth)>1)return;
      const heights=Array.from(measurement.children).slice(0,candidates.length).map(child=>child.getBoundingClientRect().height);
      const gap=12;
      const noticeHeight=remainder.current?.getBoundingClientRect().height||20;
      let next=heights.length;
      for(;next>0;next--) {
        const hasMore=next<items.length;
        const needed=heights.slice(0,next).reduce((sum,height)=>sum+height,0)+gap*(next-1)+(hasMore?gap+noticeHeight:0);
        if(needed<=root.clientHeight)break;
      }
      setCount(previous=>previous===next?previous:next);
    };
    const observer=new ResizeObserver(measure);
    observer.observe(root);observer.observe(measurement);
    measure();
    return()=>observer.disconnect();
  },[items,limit,width,candidates.length]);
  const remaining=items.length-count;
  return <>
    <div ref={container} className="fit-entries h-full min-h-0" role={role} aria-label={label}>
      <div className="flex flex-col gap-3">
        {items.slice(0,count).map(item=><div key={item.id} data-fit-entry className="shrink-0">{item.content}</div>)}
        {remaining>0&&<p className="text-xs text-dim" data-fit-more>还有 {remaining} 条</p>}
      </div>
    </div>
    {createPortal(<div aria-hidden="true" style={{position:'fixed',left:0,top:0,width,height:0,overflow:'hidden',visibility:'hidden',pointerEvents:'none',overflowWrap:'anywhere'}}>
      <div ref={probe} className="flex flex-col gap-3">
        {candidates.map(item=><div key={item.id} className="shrink-0">{item.content}</div>)}
        <p ref={remainder} className="text-xs text-dim">还有 {items.length} 条</p>
      </div>
    </div>,document.body)}
  </>;
}
