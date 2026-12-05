import Ajv from 'ajv';
import type { ComponentInstance, GridBox, PageLayout, Schema } from './types';
const ajv = new Ajv({ allErrors: true, strict: false, allowUnionTypes: true });
const validators = new WeakMap<Schema, ReturnType<typeof ajv.compile>>();
export function validateData(schema: Schema, data: unknown): void {
  let validate = validators.get(schema);
  if (!validate) { validate = ajv.compile(schema); validators.set(schema, validate); }
  if (!validate(data)) throw new Error(ajv.errorsText(validate.errors, { separator: '；' }));
}
export function resolveBinding(data: unknown, pointer = ''): unknown {
  if (pointer === '') return data;
  if (!pointer.startsWith('/') || /~(?![01])/u.test(pointer)) throw new Error(`无效 JSON Pointer：${pointer}`);
  let value = data;
  for (const part of pointer.slice(1).split('/')) {
    const key = part.replace(/~1/g, '/').replace(/~0/g, '~');
    if (value === null || typeof value !== 'object' || !Object.prototype.hasOwnProperty.call(value, key)) throw new Error(`绑定路径不存在：${pointer}`);
    value = (value as Record<string, unknown>)[key];
  }
  return value;
}
export function validateLayout(layout: PageLayout, components: ComponentInstance[]): void {
  if (!layout || !Array.isArray(layout.desktop) || !Array.isArray(layout.mobile)) throw new Error('布局需要 desktop 和 mobile 两个断点');
  for (const bp of ['desktop', 'mobile'] as const) {
    const boxes = layout[bp];
    const ids = new Set<string>();
    for (const box of boxes) {
      if (!box || typeof box !== 'object') throw new Error(`${bp} 包含无效的组件布局`);
      const comp = components.find(c => c.id === box.id);
      if (!comp || ids.has(box.id)) throw new Error(`${bp} 包含未知或重复组件 ${box.id}`);
      ids.add(box.id);
      if (box.hidden !== undefined && typeof box.hidden !== 'boolean') throw new Error(`${box.id} 的 hidden 必须为布尔值`);
      if (![box.x,box.y,box.w,box.h].every(Number.isInteger) || box.x < 0 || box.y < 0 || box.w < 1 || box.h < 1 || box.x + box.w > 12) throw new Error(`${box.id} 超出网格边界`);
      const min = comp.minSize || [1,1], max = comp.maxSize || [12,100];
      if (box.h < min[1] || box.h > max[1] || (bp === 'desktop' && (box.w < min[0] || box.w > max[0]))) throw new Error(`${box.id} 不符合尺寸限制`);
    }
    const visible=boxes.filter(box=>!box.hidden);
    for (let i=0;i<visible.length;i++) for (let j=i+1;j<visible.length;j++) if (overlaps(visible[i],visible[j])) throw new Error(`${visible[i].id} 与 ${visible[j].id} 重叠`);
  }
}
function overlaps(a: GridBox,b: GridBox) { return a.x < b.x+b.w && b.x < a.x+a.w && a.y < b.y+b.h && b.y < a.y+a.h; }
