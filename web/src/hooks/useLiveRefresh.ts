import {useEffect} from 'react';

/** Keep one authenticated SSE connection per visible page; polling is a fallback. */
export function useLiveRefresh(refresh:()=>void,enabled=true){
 useEffect(()=>{
  if(!enabled)return;
  let stopped=false,controller:AbortController|undefined,retry:number|undefined,queued:number|undefined,attempt=0;
  const schedule=()=>{if(document.visibilityState!=='visible'||queued!==undefined)return;queued=window.setTimeout(()=>{queued=undefined;window.dispatchEvent(new CustomEvent('loomind:live-update'));refresh();},180);};
  const connect=async()=>{
   if(stopped||document.visibilityState!=='visible')return;
   controller?.abort();controller=new AbortController();
   const wasRetry=attempt>0;
   try{
    const response=await fetch('/api/v1/stream',{credentials:'same-origin',signal:controller.signal,priority:'low'} as RequestInit);
    if(!response.ok||!response.body)throw new Error('实时通道暂不可用');
    attempt=0;
    if(wasRetry)schedule();
    const reader=response.body.getReader(),decoder=new TextDecoder();let pending='';
    while(!stopped){const {done,value}=await reader.read();if(done)break;pending+=decoder.decode(value,{stream:true}).replace(/\r\n/g,'\n');let end:number;while((end=pending.indexOf('\n\n'))>=0){const event=pending.slice(0,end);pending=pending.slice(end+2);if(/^event:\s*update$/m.test(event))schedule();}}
   }catch(error){if((error as Error).name==='AbortError')return;}
   if(!stopped&&document.visibilityState==='visible')retry=window.setTimeout(connect,Math.min(30000,1000*2**attempt++));
  };
  const visibility=()=>{controller?.abort();window.clearTimeout(retry);if(document.visibilityState==='visible'){schedule();void connect();}};
  const poll=window.setInterval(schedule,30000);
  document.addEventListener('visibilitychange',visibility);window.addEventListener('focus',schedule);void connect();
  return()=>{stopped=true;controller?.abort();window.clearInterval(poll);window.clearTimeout(retry);window.clearTimeout(queued);document.removeEventListener('visibilitychange',visibility);window.removeEventListener('focus',schedule);};
 },[refresh,enabled]);
}
