/**
 * 区域级布局的前端部分。
 *
 * 后端把 layout.json 统一成区域数组再返回（`core/regions.py` 的 normalize），
 * 这里只负责两件事：
 *   1. 把区域摊平成盒子列表，给现有的编辑逻辑用
 *   2. 把摊平后的盒子套回单区域，保存时用
 *
 * 渲染时按区域循环：grid 区域还是原来的 GridLayout，columns 区域是列容器。
 */

export type GridBox = { id: string; x: number; y: number; w: number; h: number; hidden?: boolean };

export type ColumnItem = { id: string; h: number | 'auto'; maxH?: number | null; w?: number; align?: 'start' | 'center' | 'end'; hidden?: boolean };

export type Column = { width: number; items: ColumnItem[] };

export type GridRegion = { id: string; mode: 'grid'; items: GridBox[] };
export type ColumnsRegion = { id: string; mode: 'columns'; columns: Column[]; placement?: 'header' };

export type LayoutRegion =
  | GridRegion
  | ColumnsRegion;

export type Regions = LayoutRegion[];

export const DEFAULT_REGION_ID = 'default';

export function isRegional(value: unknown): value is Regions {
  return Array.isArray(value) && value.length > 0 && value.every(
    (r) => r && typeof r === 'object' && 'mode' in (r as object),
  );
}

/** 任意布局 → 区域数组。平数组包成单个 grid 区域。 */
export function normalizeRegions(value: unknown): Regions {
  if (isRegional(value)) return value as Regions;
  if (Array.isArray(value)) {
    return [{
      id: DEFAULT_REGION_ID,
      mode: 'grid',
      items: (value as GridBox[]).filter((b) => b && typeof b === 'object'),
    }];
  }
  return [];
}

/** 区域数组 → 盒子列表。给编辑逻辑用，区域信息在编辑时被抹平。 */
export function flattenBoxes(regions: Regions): GridBox[] {
  const out: GridBox[] = [];
  for (const region of regions) {
    if (region.mode === 'columns') {
      for (const col of region.columns || []) {
        for (const item of col.items || []) {
          out.push({
            id: item.id,
            x: 0,
            y: 0,
            w: typeof item.w === 'number' ? item.w : col.width,
            h: typeof item.h === 'number' ? item.h : 4,
            hidden: item.hidden,
          });
        }
      }
    } else {
      for (const box of region.items || []) out.push({ ...box });
    }
  }
  return out;
}

/** 盒子列表 → 单 grid 区域。保存时用；只有原本就是单 grid 的页面才会走到这里。 */
export function boxesToSingleRegion(boxes: GridBox[]): Regions {
  return [{ id: DEFAULT_REGION_ID, mode: 'grid', items: boxes }];
}

/** 区域里所有组件的 id。 */
export function regionIds(regions: Regions): string[] {
  const out: string[] = [];
  for (const region of regions) {
    if (region.mode === 'columns') {
      for (const col of region.columns || []) {
        for (const item of col.items || []) out.push(item.id);
      }
    } else {
      for (const box of region.items || []) out.push(box.id);
    }
  }
  return out;
}

/**
 * 把平数组形式的布局按原来的区域形状套回去。
 *
 * 编辑时位置只在 grid 区域里改，columns 区域的顺序和列宽保持不变，只更新
 * 那些区域里的组件是否存在。
 */
export function mergeBoxesIntoRegions(regions: Regions, boxes: GridBox[]): Regions {
  if (regions.length === 0) return boxesToSingleRegion(boxes);
  if (regions.length === 1 && regions[0].mode === 'grid') {
    return boxesToSingleRegion(boxes);
  }

  const byId = new Map(boxes.map((b) => [b.id, b]));
  return regions.map((region) => {
    if (region.mode === 'columns') {
      return {
        ...region,
        columns: (region.columns || []).map((col) => ({
          ...col,
          items: (col.items || []).filter((item) => byId.has(item.id)),
        })),
      };
    }
    return {
      ...region,
      items: (region.items || [])
        .map((box) => byId.get(box.id))
        .filter((box): box is GridBox => Boolean(box)),
    };
  });
}
