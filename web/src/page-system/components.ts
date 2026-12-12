import { standard } from './standard';
import { assetUrl } from './transport';
import type { ComponentRegistration } from './types';
const registry = new Map(standard.map(c=>[c.id,c]));
const pending = new Map<string,Promise<ComponentRegistration>>();
export async function loadComponent(type:string): Promise<ComponentRegistration> {
  const known = registry.get(type);
  if (known) return known;
  if (!/^[A-Za-z][A-Za-z0-9_-]*$/.test(type)) throw new Error('无效组件标识');
  if (!pending.has(type)) pending.set(type,(async()=>{
    const path=assetUrl(`custom-components/${type}/`);
    const res=await fetch(`${path}component.json`);
    if(!res.ok) throw new Error(`找不到组件声明 ${type}`);
    const manifest=await res.json();
    const schema=manifest.dataSchema||(manifest.inputs||{}).data||{};
    if(manifest.id!==type || !schema) throw new Error(`组件声明无效：${type}`);
    await new Promise<void>((resolve,reject)=>{
      const script=document.createElement('script');script.src=`${path}index.js?v=${encodeURIComponent(manifest.version || '1')}`;
      script.onload=()=>resolve();script.onerror=()=>reject(new Error(`组件加载失败：${type}`));document.head.append(script);
    });
    const custom=(window as unknown as {__LOOMIND_COMPONENTS__?:Record<string,ComponentRegistration['render']>}).__LOOMIND_COMPONENTS__?.[type];
    if(!custom) throw new Error(`组件没有注册：${type}`);
    // 自定义清单可能只声明 inputs，没写 dataSchema。
    const entry={...manifest,dataSchema:schema,render:custom} as ComponentRegistration; registry.set(type,entry);return entry;
  })().catch(e=>{pending.delete(type);throw e;}));
  return pending.get(type)!;
}
