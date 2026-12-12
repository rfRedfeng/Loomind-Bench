import type { ComponentInstance, ComponentRegistration, PagePayload, Schema } from './types';
import { isRegional, normalizeRegions, regionIds, type ColumnItem, type ColumnsRegion, type GridBox, type GridRegion, type Regions } from './regions';
import { standard } from './standard';
import { mobileMinWidth } from './validation';

export type Breakpoint = 'desktop' | 'mobile';

export type EditorDocument = {
  components: ComponentInstance[];
  bindings: Record<string, Record<string, string>>;
  layout: {
    revision: string;
    desktop: Regions;
    mobile: Regions;
  };
};

export type Catalog = Pick<
  ComponentRegistration,
  'id' | 'name' | 'description' | 'inputs' | 'dataSchema' | 'minSize' | 'maxSize' | 'defaultSize' | 'heightModes' | 'defaultHeightMode' | 'autoMaxHeight' | 'configFields' | 'inputAlternatives'
> & {
  source?: string;
};

export function capability(c: ComponentInstance, catalog: Catalog[] = standard): ComponentRegistration {
  const entry = catalog.find((e) => e.id === c.type) || standard.find((e) => e.id === c.type);
  const min: [number, number] = [
    Math.max(entry?.minSize?.[0] || 1, c.minSize?.[0] || 1),
    Math.max(entry?.minSize?.[1] || 1, c.minSize?.[1] || 1),
  ];
  const max: [number, number | null] = [
    Math.min(12, entry?.maxSize?.[0] ?? 12, c.maxSize?.[0] ?? 12),
    Math.min(entry?.maxSize?.[1] ?? Infinity, c.maxSize?.[1] ?? Infinity),
  ];
  if (!Number.isFinite(max[1])) max[1] = null;
  const rawAuto = [entry?.autoMaxHeight, c.autoMaxHeight].filter((v): v is number => typeof v === 'number');
  const autoMaxHeight = rawAuto.length ? Math.min(...rawAuto) : null;
  return {
    ...entry,
    minSize: min,
    maxSize: max,
    defaultSize: c.defaultSize || entry?.defaultSize || min,
    heightModes: entry?.heightModes || ['fixed', 'auto'],
    autoMaxHeight,
  } as ComponentRegistration;
}

export function constrained(components: ComponentInstance[], catalog: Catalog[]) {
  return components.map((c) => {
    const cap = capability(c, catalog);
    return { ...c, minSize: cap.minSize, maxSize: cap.maxSize, heightModes: cap.heightModes, autoMaxHeight: cap.autoMaxHeight };
  });
}

export function effectiveWidthBounds(cap: ComponentRegistration, bp: Breakpoint, colWidth?: number): { min: number; max: number } {
  const min = bp === 'mobile' ? mobileMinWidth(cap.minSize?.[0] || 1) : (cap.minSize?.[0] || 1);
  const capMax = bp === 'mobile' ? 12 : (cap.maxSize?.[0] ?? 12);
  const max = colWidth !== undefined ? Math.min(colWidth, capMax) : capMax;
  return { min, max };
}

export function locate(regions: Regions, id: string) {
  for (let ri = 0; ri < regions.length; ri++) {
    const r = regions[ri];
    if (r.mode === 'grid') {
      const index = r.items.findIndex((b) => b.id === id);
      if (index >= 0) return { ri, ci: -1, index, item: r.items[index] };
    } else {
      for (let ci = 0; ci < r.columns.length; ci++) {
        const index = r.columns[ci].items.findIndex((b) => b.id === id);
        if (index >= 0) return { ri, ci, index, item: r.columns[ci].items[index] };
      }
    }
  }
}

export function detach(regions: Regions, id: string) {
  for (const r of regions) {
    if (r.mode === 'grid') {
      r.items = r.items.filter((b) => b.id !== id);
    } else {
      for (const col of r.columns) {
        col.items = col.items.filter((b) => b.id !== id);
      }
    }
  }
}

export function nextRegionId(regions: Regions, prefix: string): string {
  const used = new Set(regions.map((r) => r.id));
  let n = 1;
  while (used.has(`${prefix}-${n}`)) n++;
  return `${prefix}-${n}`;
}

export function append(
  regions: Regions,
  c: ComponentInstance,
  bp: Breakpoint,
  catalog: Catalog[],
  target?: { ri: number; ci: number },
  mode?: 'fixed' | 'auto',
) {
  const cap = capability(c, catalog);
  const size = cap.defaultSize!;
  const h = Math.min(cap.maxSize?.[1] ?? Infinity, Math.max(cap.minSize![1], size[1]));
  const auto = mode ? mode === 'auto' : c.autoHeight ?? cap.defaultHeightMode === 'auto';
  const reqMin = bp === 'mobile' ? mobileMinWidth(cap.minSize![0]) : cap.minSize![0];
  const capMax = bp === 'mobile' ? 12 : cap.maxSize![0];

  let ri =
    target?.ri ??
    regions.findIndex((r) =>
      auto
        ? r.mode === 'columns' && !r.placement && r.columns.some((col) => col.width >= reqMin)
        : r.mode === 'grid',
    );
  if (ri < 0) {
    ri = regions.length;
    regions.push(
      auto
        ? { id: nextRegionId(regions, 'flow'), mode: 'columns', columns: [{ width: 12, items: [] }] }
        : { id: nextRegionId(regions, 'grid'), mode: 'grid', items: [] },
    );
  }

  const r = regions[ri];
  if (r.mode === 'grid') {
    if (auto || !cap.heightModes!.includes('fixed')) {
      throw new Error('自然高度组件请选择分列区域，或先切换为固定高度');
    }
    const w = bp === 'mobile' ? 12 : Math.min(cap.maxSize![0], Math.max(cap.minSize![0], size[0]));
    const visibleItems = r.items.filter((b) => !b.hidden);
    const y = Math.max(0, ...visibleItems.map((b) => b.y + b.h));
    r.items.push({ id: c.id, x: 0, y, w, h });
  } else {
    const ci = target?.ci ?? r.columns.findIndex((col) => col.width >= reqMin);
    if (ci < 0 || !r.columns[ci] || r.columns[ci].width < reqMin) {
      throw new Error('列宽不符合组件尺寸要求，请调整列宽或新建分列区域');
    }
    const col = r.columns[ci];
    const item: ColumnItem = { id: c.id, h: auto ? 'auto' : h };
    if (col.width > capMax) {
      item.w = capMax;
    }
    col.items.push(item);
  }
}

export function deriveMobileFromDesktop(desktop: Regions): Regions {
  const out: Regions = [];
  for (const r of desktop) {
    if (r.mode === 'grid') {
      const sorted = [...r.items].sort((a, b) => a.y - b.y || a.x - b.x);
      let y = 0;
      const items: GridBox[] = sorted.map((box) => {
        const next: GridBox = { id: box.id, x: 0, y, w: 12, h: box.h };
        if (box.hidden) next.hidden = true;
        else y += box.h;
        return next;
      });
      out.push({ id: r.id, mode: 'grid', items });
    } else {
      const collected: ColumnItem[] = [];
      for (const col of r.columns) {
        for (const item of col.items) {
          const next: ColumnItem = { id: item.id, h: item.h };
          if (item.maxH !== undefined && item.maxH !== null) next.maxH = item.maxH;
          if (item.hidden) next.hidden = true;
          collected.push(next);
        }
      }
      const nextRegion: ColumnsRegion = {
        id: r.id,
        mode: 'columns',
        columns: [{ width: 12, items: collected }],
      };
      if (r.placement) nextRegion.placement = r.placement;
      out.push(nextRegion);
    }
  }
  return out;
}

export function compactGridRegion(region: GridRegion, anchorId: string): void {
  const anchor = region.items.find((b) => b.id === anchorId);
  if (!anchor || anchor.hidden) return;
  if (Number.isInteger(anchor.w) && anchor.x + anchor.w > 12) {
    anchor.x = Math.max(0, 12 - anchor.w);
  }
  const visible = region.items
    .filter((b) => !b.hidden && b.id !== anchorId)
    .sort((a, b) => a.y - b.y || a.x - b.x);
  const placed: GridBox[] = [anchor];
  for (const box of visible) {
    while (
      placed.some(
        (p) => box.x < p.x + p.w && p.x < box.x + box.w && box.y < p.y + p.h && p.y < box.y + box.h,
      )
    ) {
      box.y += 1;
    }
    placed.push(box);
  }
}

export function reorderGridItem(region: GridRegion, id: string, delta: number): boolean {
  const visible = [...region.items]
    .filter((b) => !b.hidden)
    .sort((a, b) => a.y - b.y || a.x - b.x);
  const idx = visible.findIndex((b) => b.id === id);
  const targetIdx = idx + delta;
  if (idx < 0 || targetIdx < 0 || targetIdx >= visible.length) return false;

  const reordered = [...visible];
  [reordered[idx], reordered[targetIdx]] = [reordered[targetIdx], reordered[idx]];

  let x = 0;
  let y = 0;
  let rowH = 0;
  const packed = reordered.map((box) => {
    if (x + box.w > 12) {
      x = 0;
      y += rowH;
      rowH = 0;
    }
    const next: GridBox = { ...box, x, y };
    x += box.w;
    rowH = Math.max(rowH, box.h);
    return next;
  });

  const hidden = region.items.filter((b) => b.hidden);
  region.items = [...packed, ...hidden];
  return true;
}

export function rehomeColumns(
  region: ColumnsRegion,
  newWidths: number[],
  components: ComponentInstance[],
  catalog: Catalog[],
  bp: Breakpoint,
): ColumnsRegion {
  if (
    !newWidths.length ||
    newWidths.some((w) => !Number.isInteger(w) || w < 1) ||
    newWidths.reduce((a, b) => a + b, 0) !== 12
  ) {
    throw new Error('列宽必须是正整数，合计为 12');
  }
  if (bp === 'mobile' && (newWidths.length > 2 || newWidths.some((w) => w < 6))) {
    throw new Error('窄屏分列区域仅支持单列（12）或等宽双列（6, 6）');
  }

  const nextCols = newWidths.map((width) => ({ width, items: [] as ColumnItem[] }));
  const overflowItems: ColumnItem[] = [];

  const placeInCol = (item: ColumnItem, preferredCi: number): boolean => {
    const comp = components.find((c) => c.id === item.id);
    if (!comp) return false;
    const cap = capability(comp, catalog);
    const { min, max: capMax } = effectiveWidthBounds(cap, bp);

    const tryOrder = [preferredCi, ...nextCols.map((_, idx) => idx).filter((idx) => idx !== preferredCi)];
    for (const ci of tryOrder) {
      if (ci < 0 || ci >= nextCols.length) continue;
      const colW = nextCols[ci].width;
      if (colW < min) continue;
      const clone: ColumnItem = { ...item };
      if (clone.w !== undefined) {
        if (clone.w > colW) {
          if (colW <= capMax) delete clone.w;
          else clone.w = Math.min(clone.w, colW);
        }
      }
      if (clone.w === undefined && colW > capMax) {
        clone.w = capMax;
      }
      nextCols[ci].items.push(clone);
      return true;
    }
    return false;
  };

  region.columns.forEach((col, ci) => {
    for (const item of col.items) {
      if (ci < nextCols.length) {
        if (!placeInCol(item, ci)) {
          overflowItems.push(item);
        }
      } else {
        overflowItems.push(item);
      }
    }
  });

  for (const item of overflowItems) {
    if (!placeInCol(item, 0)) {
      throw new Error(`列宽不足以容纳组件 ${item.id}，请先将其移至更宽的区域或增加列宽`);
    }
  }

  const out: ColumnsRegion = { id: region.id, mode: 'columns', columns: nextCols };
  if (region.placement) out.placement = region.placement;
  return out;
}

export function makeDocument(page: PagePayload, catalog: Catalog[]): EditorDocument {
  const components = structuredClone(page.definition!.components);
  const bindings = structuredClone(page.bindings || {});
  for (const c of components) {
    if (!(c.id in bindings) && c.bind !== undefined) {
      bindings[c.id] = { data: c.bind };
    }
  }
  const desktopWasRegional = isRegional(page.layout.desktop);
  const mobileEmpty = !Array.isArray(page.layout.mobile) || page.layout.mobile.length === 0;
  const desktop = normalizeRegions(structuredClone(page.layout.desktop));
  let mobile = normalizeRegions(structuredClone(page.layout.mobile));

  if (desktop.length > 0 && mobileEmpty) {
    mobile = deriveMobileFromDesktop(desktop);
  }
  void desktopWasRegional;

  const layout = { revision: String(page.layout_revision), desktop, mobile };
  for (const bp of ['desktop', 'mobile'] as const) {
    const placed = new Set(regionIds(layout[bp]));
    for (const c of components) {
      if (!placed.has(c.id)) {
        append(layout[bp], c, bp, catalog);
      }
    }
  }
  return { components, bindings, layout };
}

const escape = (key: string) => key.replace(/~/g, '~0').replace(/\//g, '~1');

export function dataPaths(
  data: unknown,
  schema: Schema,
  pointer = '',
  depth = 0,
): { path: string; value: unknown; schema: Schema }[] {
  const rows = [{ path: pointer, value: data, schema }];
  if (depth >= 5) return rows;
  const props = (schema.properties || {}) as Record<string, Schema>;
  const keys = new Set([
    ...Object.keys(props),
    ...(data && typeof data === 'object' ? Object.keys(data).slice(0, 40) : []),
  ]);
  for (const key of keys) {
    const sub = props[key] || (Array.isArray(data) ? (schema.items as Schema) : {}) || {};
    rows.push(
      ...dataPaths(
        data && typeof data === 'object' ? (data as Record<string, unknown>)[key] : undefined,
        sub,
        `${pointer}/${escape(key)}`,
        depth + 1,
      ),
    );
  }
  return rows;
}

export function schemaAt(schema: Schema, pointer: string): Schema | undefined {
  if (pointer === '') return schema;
  let s: Schema | undefined = schema;
  for (const part of pointer.slice(1).split('/')) {
    const key = part.replace(/~1/g, '/').replace(/~0/g, '~');
    s =
      (s?.properties as Record<string, Schema> | undefined)?.[key] ||
      (/^(0|[1-9]\d*)$/.test(key) ? (s?.items as Schema) : undefined);
  }
  return s;
}

export function previewValue(value: unknown): string {
  if (value === undefined) return '当前数据暂缺';
  const text = JSON.stringify(value);
  return text.length > 180 ? text.slice(0, 180) + '…' : text;
}
