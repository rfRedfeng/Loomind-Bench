import { api, request } from '../api';
import type { PageEntry, PageLayout, PagePayload } from './types';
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
export function readPage(id: string): Promise<PagePayload> {
  return isStatic ? json(`workspace/${encodeURIComponent(id)}.json`) : request(`/api/v1/pages/${encodeURIComponent(id)}`);
}
export async function saveLayout(id: string, layout: PageLayout, revision: number): Promise<number> {
  const result = await request<{revision:number}>(`/api/v1/pages/${encodeURIComponent(id)}/layout`, {method:'PUT', body:JSON.stringify({layout,revision})});
  return result.revision;
}
export async function writeData(id: string, data: unknown, revision: number): Promise<number> {
  const result = await request<{revision:number}>(`/api/v1/pages/${encodeURIComponent(id)}/data`, {method:'PUT', body:JSON.stringify({data,revision})});
  return result.revision;
}

export function readTheme(): Promise<{version:number; colors:import('../theme').ThemeColors}> {
  if(!isStatic)return request('/api/v1/theme');
  return fetch(assetUrl('workspace/theme.json')).then(async res=>{
    if(res.status===404)return {version:1,colors:{}};
    if(!res.ok)throw new Error('无法读取主题');
    return res.json();
  });
}

export type ComponentCatalogEntry = {
  id: string;
  name?: string;
  description?: string;
  source?: string;
  inputs?: Record<string, unknown>;
  minSize?: [number, number];
  maxSize?: [number, number];
};

/** 组件目录：标准 + 自定义。静态版本没有后端，退回内置清单。 */
export function readComponents(): Promise<{components: ComponentCatalogEntry[]}> {
  if (isStatic) return Promise.resolve({ components: [] });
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
