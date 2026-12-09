import { api, request } from '../api';
import type { PageEntry, PageLayout, PagePayload } from './types';
import type { EditorDocument } from './editor';
import { standard } from './standard';
// A static export includes this manifest beside index.html. No backend probes.
export const isStatic = document.documentElement.dataset.loomindMode === 'static';
export const base = isStatic ? new URL('.', document.baseURI).pathname : import.meta.env.BASE_URL;
export const assetUrl = (path: string) => `${base}${path.replace(/^\//, '')}`;
async function json<T>(path: string): Promise<T> {
  const res = await fetch(assetUrl(path));
  if (!res.ok) throw new Error(`无法读取 ${path}（${res.status}）`);
  return res.json();
}
export function listPages(): Promise<{pages: PageEntry[]}> {
  return isStatic ? json('workspace/pages.json') : api.pages();
}
const localKey = (id:string) => `loomind:panel:${base}:${id}`;
export async function readPage(id: string): Promise<PagePayload> {
  if (!isStatic) return request<PagePayload>(`/api/v1/pages/${encodeURIComponent(id)}`);
  const page = await json<PagePayload>(`workspace/${encodeURIComponent(id)}.json`);
  page.bindings = page.bindings || (page.definition as unknown as {bindings?:PagePayload['bindings']})?.bindings || {};
  const stored = localStorage.getItem(localKey(id));
  page.config_revision = stored || 'initial';
  if (stored) {
    const doc = JSON.parse(stored) as EditorDocument;
    page.definition = {...page.definition!,components:doc.components};page.bindings=doc.bindings;page.layout=doc.layout;
  }
  return page;
}
export async function saveEditor(id:string, doc:EditorDocument, revision?:string):Promise<{config_revision:string}> {
  if (isStatic) {
    const current = localStorage.getItem(localKey(id)) || 'initial';
    if (current !== revision) throw new Error('配置版本冲突：另一个窗口已修改面板，请重新读取后再保存。');
    const value = JSON.stringify(doc);localStorage.setItem(localKey(id),value);return {config_revision:value};
  }
  return request(`/api/v1/pages/${encodeURIComponent(id)}/edit`,{method:'PUT',body:JSON.stringify({...doc,revision})});
}
export async function saveLayout(id: string, layout: PageLayout, revision: number): Promise<number> {
  const result = await request<{revision:number}>(`/api/v1/pages/${encodeURIComponent(id)}/layout`, {method:'PUT', body:JSON.stringify({layout,revision})});
  return result.revision;
}
export async function writeData(id: string, data: unknown, revision: number): Promise<number> {
  const result = await request<{revision:number}>(`/api/v1/pages/${encodeURIComponent(id)}/data`, {method:'PUT', body:JSON.stringify({data,revision})});
  return result.revision;
}

export type ComponentCatalogEntry = {
  id: string;
  name?: string;
  description?: string;
  source?: string;
  inputs?: Record<string, unknown>;
  minSize?: [number, number];
  maxSize?: [number, number | null];
  defaultSize?: [number,number];
};

/** 组件目录：标准 + 自定义。静态版本没有后端，退回内置清单。 */
export function readComponents(): Promise<{components: ComponentCatalogEntry[]}> {
  if (isStatic) {
    return json<{components:ComponentCatalogEntry[]}>('workspace/components.json').catch(() => ({components:standard}));
  }
  return request("/api/v1/components");
}

export async function addComponent(id: string, type: string): Promise<{ id: string }> {
  if (isStatic) throw new Error('静态版本不能新增组件');
  return request(`/api/v1/pages/${encodeURIComponent(id)}/components`, {
    method: 'POST',
    body: JSON.stringify({ type }),
  });
}

export async function removeComponent(id: string, componentId: string): Promise<void> {
  if (isStatic) throw new Error('静态版本不能删除组件');
  await request(`/api/v1/pages/${encodeURIComponent(id)}/components/${encodeURIComponent(componentId)}`, {
    method: 'DELETE',
  });
}
