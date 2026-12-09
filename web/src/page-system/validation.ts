import Ajv from 'ajv';
import type { ComponentInstance, PageLayout, Schema } from './types';
import { normalizeRegions, regionIds } from './regions';

const ajv = new Ajv({ allErrors: true, strict: false, allowUnionTypes: true });
const validators = new WeakMap<Schema, ReturnType<typeof ajv.compile>>();

export function mobileMinWidth(minW: number): number {
  return minW <= 4 ? 6 : 12;
}

export function validateData(schema: Schema, data: unknown): void {
  let check = validators.get(schema);
  if (!check) {
    check = ajv.compile(schema);
    validators.set(schema, check);
  }
  if (!check(data)) {
    throw new Error(ajv.errorsText(check.errors, { separator: '；' }));
  }
}

export function resolveBinding(data: unknown, pointer = ''): unknown {
  if (pointer === '') return data;
  if (!pointer.startsWith('/') || /~(?![01])/u.test(pointer)) {
    throw new Error(`无效 JSON Pointer：${pointer}`);
  }
  let value = data;
  for (const part of pointer.slice(1).split('/')) {
    const key = part.replace(/~1/g, '/').replace(/~0/g, '~');
    if (Array.isArray(value) && !/^(0|[1-9][0-9]*)$/.test(key)) {
      throw new Error(`绑定路径不存在：${pointer}`);
    }
    if (value === null || typeof value !== 'object' || !Object.prototype.hasOwnProperty.call(value, key)) {
      throw new Error(`绑定路径不存在：${pointer}`);
    }
    value = (value as Record<string, unknown>)[key];
  }
  return value;
}

export function validateLayout(layout: PageLayout, components: ComponentInstance[]): void {
  if (!layout || !Array.isArray(layout.desktop) || !Array.isArray(layout.mobile)) {
    throw new Error('布局需要宽屏和窄屏两个断点');
  }
  if (new Set(components.map((c) => c.id)).size !== components.length) {
    throw new Error('组件 ID 重复');
  }

  for (const bp of ['desktop', 'mobile'] as const) {
    const regions = normalizeRegions(layout[bp]);
    const seen = new Set<string>();
    for (const r of regions) {
      if (!r.id || seen.has(r.id)) {
        throw new Error('区域 ID 缺失或重复');
      }
      seen.add(r.id);

      const checkWidthAndHeight = (id: string, w: number, h: number | 'auto') => {
        const c = components.find((item) => item.id === id);
        if (!c) throw new Error(`未知组件 ${id}`);
        const min = c.minSize || [1, 1];
        const max = c.maxSize || [12, null];
        if (bp === 'desktop') {
          if (w < min[0] || w > max[0]) {
            throw new Error(`${id} 宽度需在 ${min[0]}–${max[0]} 之间`);
          }
        } else {
          const minMob = mobileMinWidth(min[0]);
          if (w < minMob || w > 12) {
            throw new Error(`${id} 窄屏宽度需在 ${minMob}–12 之间`);
          }
        }
        if (h === 'auto' && c.heightModes && !c.heightModes.includes('auto')) {
          throw new Error(`${id} 不支持自然高度`);
        }
        if (h !== 'auto' && (!Number.isInteger(h) || h < min[1] || h > (max[1] ?? Infinity))) {
          throw new Error(`${id} 高度需在 ${min[1]}–${max[1] ?? '不限'} 之间`);
        }
      };

      const checkAutoLimit = (id: string, limit: number) => {
        const c = components.find((item) => item.id === id);
        if (!c) throw new Error(`未知组件 ${id}`);
        const min = c.minSize || [1, 1];
        if (!Number.isInteger(limit) || limit < min[1]) {
          throw new Error(`${id} 自动高度上限需 >= ${min[1]}`);
        }
        if (c.autoMaxHeight != null && limit > c.autoMaxHeight) {
          throw new Error(`${id} 自动高度上限不能超过 ${c.autoMaxHeight}`);
        }
      };

      if (r.mode === 'grid') {
        for (const b of r.items) {
          if (![b.x, b.y, b.w, b.h].every(Number.isInteger) || b.x < 0 || b.y < 0 || b.w < 1 || b.x + b.w > 12) {
            throw new Error(`${b.id} 超出网格边界`);
          }
          if (b.hidden !== undefined && typeof b.hidden !== 'boolean') {
            throw new Error('hidden 必须为布尔值');
          }
          checkWidthAndHeight(b.id, b.w, b.h);
        }
        const visible = r.items.filter((b) => !b.hidden);
        for (let i = 0; i < visible.length; i++) {
          for (let j = i + 1; j < visible.length; j++) {
            const a = visible[i];
            const b = visible[j];
            if (a.x < b.x + b.w && b.x < a.x + a.w && a.y < b.y + b.h && b.y < a.y + a.h) {
              throw new Error(`${a.id} 与 ${b.id} 重叠`);
            }
          }
        }
      } else if (r.mode === 'columns') {
        if (
          !r.columns.length ||
          r.columns.some((c) => !Number.isInteger(c.width) || c.width < 1) ||
          r.columns.reduce((n, c) => n + c.width, 0) !== 12
        ) {
          throw new Error('列宽必须是正整数，合计为 12');
        }
        if (bp === 'mobile' && (r.columns.length > 2 || r.columns.some((c) => c.width < 6))) {
          throw new Error('窄屏分列区域仅支持单列（12）或等宽双列（6, 6）');
        }
        for (const col of r.columns) {
          for (const item of col.items) {
            if (item.hidden !== undefined && typeof item.hidden !== 'boolean') {
              throw new Error('hidden 必须为布尔值');
            }
            if (item.align !== undefined && !['start', 'center', 'end'].includes(item.align)) {
              throw new Error('align 必须为 start / center / end');
            }
            if (item.w !== undefined && item.w !== null) {
              if (!Number.isInteger(item.w) || item.w < 1 || item.w > col.width) {
                throw new Error(`${item.id} 占宽需在 1–${col.width} 之间`);
              }
            }
            const effectiveW = typeof item.w === 'number' ? item.w : col.width;
            checkWidthAndHeight(item.id, effectiveW, item.h);
            if (item.maxH !== undefined && item.maxH !== null) {
              checkAutoLimit(item.id, item.maxH);
            }
          }
        }
      } else {
        throw new Error('未知区域类型');
      }
    }

    const ids = regionIds(regions);
    if (new Set(ids).size !== ids.length) {
      throw new Error(`${bp} 有重复组件`);
    }
    const missing = components.filter((c) => !ids.includes(c.id));
    if (missing.length) {
      throw new Error(`${bp} 缺少组件：${missing.map((c) => c.id).join('、')}`);
    }
  }
}
