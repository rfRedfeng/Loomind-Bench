import { useEffect, useLayoutEffect, useRef, useState, type PointerEvent as ReactPointerEvent, type RefObject } from 'react';
import { createPortal } from 'react-dom';
import GridLayout, { noCompactor, verticalCompactor, useContainerWidth, type Layout as GridItems } from 'react-grid-layout';
import 'react-grid-layout/css/styles.css';
import 'react-resizable/css/styles.css';
import type { PagePayload } from './types';
import { Empty } from '../components/States';
import {
  capability,
  constrained,
  detach,
  effectiveWidthBounds,
  locate,
  type Breakpoint,
  type Catalog,
  type EditorDocument,
} from './editor';
import { flattenBoxes, type ColumnItem, type Regions } from './regions';
import { resolveBinding, validateData, validateLayout } from './validation';
import { isStatic, writeData } from './transport';
import { useCoarsePointer } from './breakpoints';
import ComponentBoundary from './ComponentBoundary';
import { DRAG_MIME } from './ComponentPanel';
import Widget from './Widget';
import WidgetHeading, { widgetTitle } from './WidgetHeading';

type FlowDropSlot =
  | { kind: 'flow'; ri: number; ci: number; index: number }
  | { kind: 'grid'; ri: number };

export default function Canvas({
  doc,
  bp,
  editing,
  selected,
  catalog,
  onSelect,
  onConfigure,
  onDelete,
  onFullWidth,
  onRegions,
  onRequestMove,
  onOrder,
  onColumnWidths,
  onColumnItemResize,
  onAnnounce,
  refresh,
  page,
  onDropType,
  onNotice,
  headerSlot,
  showSamples,
}: {
  showSamples: boolean;
  headerSlot: HTMLDivElement | null;
  doc: EditorDocument;
  bp: Breakpoint;
  editing: boolean;
  selected: string;
  catalog: Catalog[];
  onSelect: (id: string) => void;
  onConfigure: (id: string) => void;
  onDelete: (id: string) => void;
  onFullWidth: (id: string) => void;
  onRegions: (regions: Regions) => boolean;
  onRequestMove: (id: string, ri: number, ci: number) => void;
  onOrder: (id: string, delta: number) => void;
  onColumnWidths: (ri: number, widths: number[]) => boolean;
  onColumnItemResize: (id: string, patch: { w?: number; h?: number }) => boolean;
  onAnnounce: (msg: string) => void;
  refresh: () => void;
  page: PagePayload;
  onDropType: (type: string) => void;
  onNotice: (message: string) => void;
}) {
  const { width, containerRef, mounted } = useContainerWidth();
  const coarse = useCoarsePointer();
  const [epoch, setEpoch] = useState(0);
  const [draggingId, setDraggingId] = useState('');
  const [dropGridRi, setDropGridRi] = useState<number | null>(null);
  const active = doc.layout[bp];

  // Abort active drags/resizes cleanly when viewport rotates or resizes.
  const cancelDragRef = useRef<(() => void) | null>(null);
  useEffect(() => {
    const onResize = () => {
      cancelDragRef.current?.();
      if (editing) setEpoch((n) => n + 1);
    };
    window.addEventListener('resize', onResize);
    window.addEventListener('orientationchange', onResize);
    return () => {
      window.removeEventListener('resize', onResize);
      window.removeEventListener('orientationchange', onResize);
    };
  }, [editing]);

  // FLIP animation on reorder (never during active drag).
  const positions = useRef(new Map<string, DOMRect>());
  useLayoutEffect(() => {
    if (!editing || draggingId) {
      positions.current.clear();
      return;
    }
    const nodes = containerRef.current?.querySelectorAll<HTMLElement>('[data-flow-item]');
    const next = new Map<string, DOMRect>();
    nodes?.forEach((node) => {
      node.getAnimations().forEach((animation) => animation.cancel());
      const id = node.dataset.flowItem!;
      const box = node.getBoundingClientRect();
      const old = positions.current.get(id);
      box.x += window.scrollX;
      box.y += window.scrollY;
      next.set(id, box);
      if (old && !window.matchMedia('(prefers-reduced-motion: reduce)').matches) {
        const dx = old.left - box.left;
        const dy = old.top - box.top;
        if (dx || dy) {
          node.animate(
            [{ transform: `translate(${dx}px,${dy}px)` }, { transform: 'translate(0,0)' }],
            { duration: 180, easing: 'cubic-bezier(.2,.7,.2,1)' },
          );
        }
      }
    });
    positions.current = next;
  }, [active, editing, draggingId, containerRef]);

  const computeDropSlot = (clientX: number, clientY: number, draggedId: string): FlowDropSlot | null => {
    const root = containerRef.current;
    if (!root) return null;

    // 1. Check columns containers
    const cols = [...root.querySelectorAll<HTMLElement>('[data-region-column]')];
    let bestCol: HTMLElement | null = null;
    let bestDist = Infinity;
    for (const col of cols) {
      const rect = col.getBoundingClientRect();
      if (clientX < rect.left - 12 || clientX > rect.right + 12) continue;
      if (clientY >= rect.top - 16 && clientY <= rect.bottom + 16) {
        bestCol = col;
        bestDist = 0;
        break;
      }
      const dist = clientY < rect.top ? rect.top - clientY : clientY - rect.bottom;
      if (dist < 48 && dist < bestDist) {
        bestCol = col;
        bestDist = dist;
      }
    }

    if (bestCol) {
      const [ri, ci] = bestCol.dataset.regionColumn!.split(':').map(Number);
      const colRect = bestCol.getBoundingClientRect();
      const children = [...bestCol.querySelectorAll<HTMLElement>(':scope > [data-flow-item]')];
      let insertIndex = children.length;
      for (let i = 0; i < children.length; i++) {
        const cr = children[i].getBoundingClientRect();
        if (clientY < cr.top + cr.height / 2) {
          insertIndex = i;
          break;
        }
      }

      // Check if drop is a no-op right at draggedId's own slot
      const source = locate(active, draggedId);
      const isNoOp =
        source &&
        source.ri === ri &&
        source.ci === ci &&
        (insertIndex === source.index || insertIndex === source.index + 1);

      if (isNoOp) {
        delete root.dataset.drop;
      } else {
        let markerY = colRect.top + 4;
        if (children.length > 0) {
          if (insertIndex === 0) {
            markerY = children[0].getBoundingClientRect().top - 8;
          } else if (insertIndex >= children.length) {
            markerY = children[children.length - 1].getBoundingClientRect().bottom + 6;
          } else {
            const prevR = children[insertIndex - 1].getBoundingClientRect();
            const nextR = children[insertIndex].getBoundingClientRect();
            markerY = (prevR.bottom + nextR.top) / 2 - 1.5;
          }
        }
        root.dataset.drop = 'flow';
        root.style.setProperty('--drop-x', `${Math.round(colRect.left)}px`);
        root.style.setProperty('--drop-y', `${Math.round(markerY)}px`);
        root.style.setProperty('--drop-w', `${Math.round(colRect.width)}px`);
        root.style.setProperty('--drop-h', '3px');
      }
      return { kind: 'flow', ri, ci, index: insertIndex };
    }

    // 2. Check grid regions
    delete root.dataset.drop;
    const grids = [...root.querySelectorAll<HTMLElement>('[data-region-mode="grid"]')];
    for (const grid of grids) {
      const rect = grid.getBoundingClientRect();
      if (clientX >= rect.left && clientX <= rect.right && clientY >= rect.top - 12 && clientY <= rect.bottom + 12) {
        return { kind: 'grid', ri: Number(grid.dataset.regionIndex) };
      }
    }
    return null;
  };

  const startFlowDrag = (event: ReactPointerEvent<HTMLElement>, id: string) => {
    if (!editing || event.button !== 0) return;
    const handle = event.currentTarget;
    const root = containerRef.current;
    if (!root) return;

    const pointerId = event.pointerId;
    const isTouch = event.pointerType === 'touch';
    const startX = event.clientX;
    const startY = event.clientY;
    let lastX = startX;
    let lastY = startY;
    let started = false;
    let finished = false;
    let currentDrop: FlowDropSlot | null = null;
    let rafId = 0;
    let longPressTimer: number | null = null;

    const cleanup = () => {
      if (finished) return;
      finished = true;
      if (longPressTimer !== null) window.clearTimeout(longPressTimer);
      if (rafId) window.cancelAnimationFrame(rafId);
      document.body.classList.remove('is-panel-dragging');
      delete root.dataset.drop;
      root.style.removeProperty('--drop-x');
      root.style.removeProperty('--drop-y');
      root.style.removeProperty('--drop-w');
      root.style.removeProperty('--drop-h');
      setDraggingId('');
      setDropGridRi(null);
      window.removeEventListener('pointermove', onMove, true);
      window.removeEventListener('pointerup', onUp, true);
      window.removeEventListener('pointercancel', onCancel, true);
      window.removeEventListener('keydown', onKeyDown, true);
      cancelDragRef.current = null;
    };

    const tickScroll = () => {
      if (!started || finished) return;
      const edge = 80;
      let delta = 0;
      if (lastY < edge) {
        delta = -Math.min(18, Math.max(3, (edge - lastY) * 0.28));
      } else if (lastY > window.innerHeight - edge) {
        delta = Math.min(18, Math.max(3, (lastY - (window.innerHeight - edge)) * 0.28));
      }
      if (delta !== 0) {
        window.scrollBy(0, delta);
        currentDrop = computeDropSlot(lastX, lastY, id);
        setDropGridRi(currentDrop?.kind === 'grid' ? currentDrop.ri : null);
      }
      rafId = window.requestAnimationFrame(tickScroll);
    };

    const beginActiveDrag = () => {
      if (started || finished) return;
      started = true;
      onSelect(id);
      setDraggingId(id);
      document.body.classList.add('is-panel-dragging');
      try {
        handle.setPointerCapture(pointerId);
      } catch {
        // Fallback document listeners stay active
      }
      currentDrop = computeDropSlot(lastX, lastY, id);
      setDropGridRi(currentDrop?.kind === 'grid' ? currentDrop.ri : null);
      rafId = window.requestAnimationFrame(tickScroll);
    };

    const onMove = (e: PointerEvent) => {
      if (e.pointerId !== pointerId) return;
      lastX = e.clientX;
      lastY = e.clientY;
      const dist = Math.hypot(lastX - startX, lastY - startY);
      if (!started) {
        if (isTouch) {
          if (dist > 8) cleanup();
          return;
        }
        if (dist > 4) {
          beginActiveDrag();
        }
        return;
      }
      e.preventDefault();
      currentDrop = computeDropSlot(lastX, lastY, id);
      setDropGridRi(currentDrop?.kind === 'grid' ? currentDrop.ri : null);
    };

    const onUp = (e: PointerEvent) => {
      if (e.pointerId !== pointerId) return;
      const wasStarted = started;
      const drop = currentDrop;
      cleanup();
      if (!wasStarted) {
        onSelect(id);
        return;
      }
      if (!drop) return;
      if (drop.kind === 'grid') {
        const source = locate(active, id);
        if (source && source.ri !== drop.ri) {
          onRequestMove(id, drop.ri, -1);
        }
        return;
      }
      const source = locate(active, id);
      if (!source) return;
      const targetRegion = active[drop.ri];
      if (!targetRegion || targetRegion.mode !== 'columns') return;
      let nextIndex = drop.index;
      if (source.ri === drop.ri && source.ci === drop.ci) {
        if (nextIndex === source.index || nextIndex === source.index + 1) return;
        if (nextIndex > source.index) nextIndex -= 1;
      }
      const next = structuredClone(active);
      const dstRegion = next[drop.ri];
      if (!dstRegion || dstRegion.mode !== 'columns') return;
      const srcItem = locate(next, id)?.item as ColumnItem | undefined;
      const comp = doc.components.find((c) => c.id === id);
      if (!srcItem || !comp) return;
      const cap = capability(comp, catalog);
      const colW = dstRegion.columns[drop.ci]?.width ?? 12;
      const bounds = effectiveWidthBounds(cap, bp, colW);
      const clonedItem: ColumnItem = { id, h: srcItem.h };
      if (srcItem.maxH !== undefined && srcItem.maxH !== null) clonedItem.maxH = srcItem.maxH;
      if (srcItem.hidden) clonedItem.hidden = srcItem.hidden;
      if (srcItem.align) clonedItem.align = srcItem.align;
      if (colW > bounds.max) clonedItem.w = bounds.max;
      else if (srcItem.w !== undefined && srcItem.w <= colW) clonedItem.w = srcItem.w;

      detach(next, id);
      const dstCol = dstRegion.columns[drop.ci];
      if (!dstCol) return;
      dstCol.items.splice(Math.min(nextIndex, dstCol.items.length), 0, clonedItem);
      try {
        validateLayout({ ...doc.layout, [bp]: next }, constrained(doc.components, catalog));
        onRegions(next);
        onAnnounce(`已将 ${id} 移动到 ${targetRegion.id} 第 ${drop.ci + 1} 列`);
      } catch {
        onNotice('该列宽度不符合组件尺寸要求。');
      }
    };

    const onCancel = (e: PointerEvent) => {
      if (e.pointerId !== pointerId) return;
      cleanup();
      onAnnounce('已取消移动');
    };

    const onKeyDown = (e: KeyboardEvent) => {
      if (e.key === 'Escape') {
        e.preventDefault();
        cleanup();
        onAnnounce('已取消移动');
      }
    };

    cancelDragRef.current = cleanup;
    if (isTouch) {
      longPressTimer = window.setTimeout(() => {
        longPressTimer = null;
        beginActiveDrag();
      }, 200);
    }
    window.addEventListener('pointermove', onMove, { capture: true, passive: false });
    window.addEventListener('pointerup', onUp, true);
    window.addEventListener('pointercancel', onCancel, true);
    window.addEventListener('keydown', onKeyDown, true);
  };

  const startColumnSplit = (event: ReactPointerEvent<HTMLButtonElement>, ri: number, ci: number) => {
    if (!editing || bp !== 'desktop' || event.button !== 0) return;
    event.preventDefault();
    event.stopPropagation();
    const r = active[ri];
    if (!r || r.mode !== 'columns' || ci + 1 >= r.columns.length) return;
    const regionEl = event.currentTarget.closest('[data-region-id]');
    const colEls = regionEl?.querySelectorAll<HTMLElement>(':scope > .region-columns > .region-column');
    if (!colEls || !colEls[ci] || !colEls[ci + 1]) return;

    const w0 = r.columns[ci].width;
    const w1 = r.columns[ci + 1].width;
    const combinedPx = colEls[ci].getBoundingClientRect().width + colEls[ci + 1].getBoundingClientRect().width + 16;
    const unitPx = combinedPx / (w0 + w1);
    const startX = event.clientX;
    const pointerId = event.pointerId;
    let lastApplied = 0;

    const onMove = (e: PointerEvent) => {
      if (e.pointerId !== pointerId) return;
      const delta = Math.round((e.clientX - startX) / unitPx);
      const clamped = Math.max(1 - w0, Math.min(w1 - 1, delta));
      if (clamped === lastApplied) return;
      const nextWidths = r.columns.map((c, idx) =>
        idx === ci ? w0 + clamped : idx === ci + 1 ? w1 - clamped : c.width,
      );
      if (onColumnWidths(ri, nextWidths)) {
        lastApplied = clamped;
      }
    };

    const done = (e: PointerEvent) => {
      if (e.pointerId !== pointerId) return;
      window.removeEventListener('pointermove', onMove, true);
      window.removeEventListener('pointerup', done, true);
      window.removeEventListener('pointercancel', done, true);
    };

    window.addEventListener('pointermove', onMove, true);
    window.addEventListener('pointerup', done, true);
    window.addEventListener('pointercancel', done, true);
  };

  const startFlowResize = (
    event: ReactPointerEvent<HTMLButtonElement>,
    id: string,
    axis: 'e' | 's',
    colWidth: number,
  ) => {
    if (!editing || event.button !== 0) return;
    event.preventDefault();
    event.stopPropagation();
    const itemEl = event.currentTarget.closest<HTMLElement>('[data-flow-item]');
    const colEl = event.currentTarget.closest<HTMLElement>('[data-region-column]');
    const comp = doc.components.find((c) => c.id === id);
    const pos = locate(active, id);
    if (!itemEl || !colEl || !comp || !pos || pos.ci < 0) return;

    const cap = capability(comp, catalog);
    const pointerId = event.pointerId;
    const startX = event.clientX;
    const startY = event.clientY;
    const startH = typeof pos.item.h === 'number' ? pos.item.h : cap.defaultSize![1];
    const startW = (pos.item as ColumnItem).w ?? colWidth;
    const unitPx = colEl.getBoundingClientRect().width / colWidth;
    const bounds = effectiveWidthBounds(cap, bp, colWidth);
    let lastVal = axis === 's' ? startH : startW;

    const onMove = (e: PointerEvent) => {
      if (e.pointerId !== pointerId) return;
      if (axis === 's') {
        const deltaRows = Math.round((e.clientY - startY) / 64);
        const nextH = Math.min(cap.maxSize![1] ?? Infinity, Math.max(cap.minSize![1], startH + deltaRows));
        if (nextH !== lastVal) {
          if (onColumnItemResize(id, { h: nextH })) lastVal = nextH;
        }
      } else {
        const deltaCols = Math.round((e.clientX - startX) / unitPx);
        const nextW = Math.min(bounds.max, Math.max(bounds.min, startW + deltaCols));
        if (nextW !== lastVal) {
          if (onColumnItemResize(id, { w: nextW === colWidth ? undefined : nextW })) lastVal = nextW;
        }
      }
    };

    const done = (e: PointerEvent) => {
      if (e.pointerId !== pointerId) return;
      window.removeEventListener('pointermove', onMove, true);
      window.removeEventListener('pointerup', done, true);
      window.removeEventListener('pointercancel', done, true);
    };

    window.addEventListener('pointermove', onMove, true);
    window.addEventListener('pointerup', done, true);
    window.addEventListener('pointercancel', done, true);
  };

  const renderWidget = (
    id: string,
    auto: boolean,
    maxH?: number | null,
    flow = false,
    colWidth = 12,
    itemIndex = 0,
    colLength = 1,
    regionIndex = 0,
  ) => {
    const c = doc.components.find((item) => item.id === id);
    if (!c) return null;
    const cap = capability(c, catalog);
    // auto height ignores fixed maxSize[1]; only respects explicit maxH or autoMaxHeight
    const limit = auto ? (maxH ?? cap.autoMaxHeight ?? null) : null;
    const bindings = doc.bindings[id] || {};
    let data: unknown;
    try {
      if (bindings.data !== undefined) data = resolveBinding(page.data, bindings.data);
    } catch {
      /* Widget displays the binding error. */
    }
    const title = widgetTitle(c, data) || id;
    const pos = editing ? locate(active, id) : undefined;
    const itemW = pos
      ? ('w' in pos.item && typeof pos.item.w === 'number' ? pos.item.w : colWidth)
      : 12;
    const canFullWidth =
      editing &&
      ((flow && (colWidth < 12 || itemW < 12)) || (!flow && itemW < 12)) &&
      effectiveWidthBounds(cap, bp).max >= 12;
    const showQuickOrder = editing && (selected === id || bp === 'mobile' || coarse);
    let canUp = false;
    let canDown = false;
    if (flow) {
      canUp = itemIndex > 0;
      canDown = itemIndex < colLength - 1;
    } else {
      const gridRegion = active[regionIndex];
      if (gridRegion?.mode === 'grid') {
        const vis = gridRegion.items.filter((b) => !b.hidden).sort((a, b) => a.y - b.y || a.x - b.x);
        const idx = vis.findIndex((b) => b.id === id);
        canUp = idx > 0;
        canDown = idx >= 0 && idx < vis.length - 1;
      }
    }

    return (
      <section
        style={{ viewTransitionName: `widget-${id}` }}
        data-widget-id={id}
        data-widget-type={c.type}
        data-frame={String(c.props?.frame || 'card')}
        data-auto-height={auto ? '1' : undefined}
        className={`dashboard-widget ${c.type === 'Metric' ? 'widget-metric ' : ''}${
          editing && selected === id ? 'widget-selected' : ''
        } ${draggingId === id ? 'widget-flow-dragging' : ''}`}
        onPointerDown={(e) => {
          if (!editing || !flow || coarse) return;
          const target = e.target as Element;
          if (!target.closest?.('.widget-heading') || target.closest?.('button, a, input, select, textarea')) return;
          startFlowDrag(e, id);
        }}
        onClick={(e) => {
          if (editing) {
            if ((e.target as Element).closest?.('a[href]')) e.preventDefault();
            onSelect(id);
          }
        }}
        aria-label={title}
      >
        {editing && (
          <div className="widget-edit-bar" onClick={(e) => e.stopPropagation()}>
            <button
              type="button"
              className="widget-handle"
              aria-label={`拖动移动 ${title}`}
              title="按住拖动移动"
              onPointerDown={flow ? (e) => startFlowDrag(e, id) : undefined}
            >
              ⠿
            </button>
            {showQuickOrder && (
              <>
                <button
                  type="button"
                  className="widget-edit-btn"
                  aria-label={`上移 ${title}`}
                  disabled={!canUp}
                  onClick={() => onOrder(id, -1)}
                >
                  ↑
                </button>
                <button
                  type="button"
                  className="widget-edit-btn"
                  aria-label={`下移 ${title}`}
                  disabled={!canDown}
                  onClick={() => onOrder(id, 1)}
                >
                  ↓
                </button>
              </>
            )}
            {canFullWidth && (
              <button
                type="button"
                className="widget-edit-btn"
                aria-label={`独占整行 ${title}`}
                onClick={() => onFullWidth(id)}
              >
                独占整行
              </button>
            )}
            <button
              type="button"
              className="widget-config-button"
              aria-label={`配置 ${title}`}
              onClick={() => onConfigure(id)}
            >
              配置
            </button>
            <button
              type="button"
              className="widget-edit-btn text-bad"
              aria-label={`删除 ${title}`}
              onClick={() => onDelete(id)}
            >
              删除
            </button>
          </div>
        )}
        <WidgetHeading instance={c} data={data} />
        <div
          className="widget-content"
          style={limit ? { maxHeight: limit * 64 - 16, overflowY: 'auto' } : undefined}
        >
          <ComponentBoundary
            resetKey={JSON.stringify([id, c.type, c.props, doc.bindings[id], page.revision, page.config_revision])}
            dataRef={page.data}
          >
            <Widget
              instance={c}
              page={page}
              bindings={bindings}
              auto={auto}
              showSample={showSamples}
              refresh={refresh}
              write={
                !isStatic && page.capabilities.writeData
                  ? async (nextData) => {
                      validateData(page.definition!.schema, nextData);
                      await writeData(page.id, nextData, page.revision);
                      refresh();
                    }
                  : undefined
              }
            />
          </ComponentBoundary>
        </div>
      </section>
    );
  };

  const changeGrid = (ri: number, items: GridItems) => {
    if (!editing) return;
    const regions = structuredClone(active);
    const r = regions[ri];
    if (!r || r.mode !== 'grid') return;
    r.items = r.items.map((box) => {
      const b = items.find((item) => item.i === box.id);
      return b ? { ...box, x: b.x, y: b.y, w: b.w, h: b.h } : box;
    });
    if (!onRegions(regions)) {
      setEpoch((n) => n + 1);
    } else {
      onNotice('已调整位置或尺寸。');
    }
  };

  return (
    <div
      ref={containerRef as RefObject<HTMLDivElement>}
      className={`dashboard-grid ${editing ? 'is-editing' : ''}`}
      onDragOver={(e) => {
        if (editing && e.dataTransfer.types.includes(DRAG_MIME)) {
          e.preventDefault();
          e.dataTransfer.dropEffect = 'copy';
        }
      }}
      onDrop={(e) => {
        const type = e.dataTransfer.getData(DRAG_MIME);
        if (editing && type) {
          e.preventDefault();
          onDropType(type);
        }
      }}
    >
      {active.map((r, ri) => {
        const region = (
          <div
            key={r.id}
            data-region-id={r.id}
            data-region-index={ri}
            data-region-mode={r.mode}
            data-layout={bp}
            className={`layout-region ${dropGridRi === ri ? 'is-grid-drop-target' : ''}`}
          >
            {editing && (
              <div className="region-caption">
                {r.id} · {r.mode === 'grid' ? '固定网格' : '分列'}
                {r.mode === 'columns' && r.placement === 'header' && ' · 标题行'}
                {!flattenBoxes([r]).length && ' · 空区域'}
              </div>
            )}
            {r.mode === 'columns' ? (
              <div
                className="region-columns"
                style={{ gridTemplateColumns: r.columns.map((c) => `minmax(0,${c.width}fr)`).join(' ') }}
              >
                {r.columns.map((col, ci) => {
                  const visibleItems = col.items.filter((item) => !item.hidden);
                  return (
                    <div className="region-column" key={ci} data-region-column={`${ri}:${ci}`}>
                      {visibleItems.map((item, index) => {
                        const itemStyle: Record<string, string | number> = {};
                        if (item.h !== 'auto') itemStyle.height = item.h * 64 - 16;
                        if (typeof item.w === 'number' && item.w < col.width) {
                          itemStyle.width = `${(item.w / col.width) * 100}%`;
                          itemStyle.alignSelf = item.align || 'start';
                        }
                        const comp = doc.components.find((cItem) => cItem.id === item.id);
                        const cap = comp ? capability(comp, catalog) : null;
                        const itemTitle = comp ? widgetTitle(comp, undefined) || item.id : item.id;
                        return (
                          <div
                            key={item.id}
                            data-flow-item={item.id}
                            data-flow-auto={item.h === 'auto' ? '1' : undefined}
                            style={itemStyle}
                          >
                            {renderWidget(
                              item.id,
                              item.h === 'auto',
                              item.maxH,
                              true,
                              col.width,
                              index,
                              visibleItems.length,
                              ri,
                            )}
                            {editing && cap && col.width > effectiveWidthBounds(cap, bp, col.width).min && (
                              <button
                                type="button"
                                className="flow-resize-e"
                                aria-label={`调整 ${itemTitle} 列内占宽`}
                                onPointerDown={(e) => startFlowResize(e, item.id, 'e', col.width)}
                              />
                            )}
                            {editing && item.h !== 'auto' && (
                              <button
                                type="button"
                                className="flow-resize-s"
                                aria-label={`调整 ${itemTitle} 固定高度`}
                                onPointerDown={(e) => startFlowResize(e, item.id, 's', col.width)}
                              />
                            )}
                          </div>
                        );
                      })}
                      {editing && visibleItems.length === 0 && (
                        <div className="flow-drop-empty">拖到此列排列</div>
                      )}
                      {editing && bp === 'desktop' && ci < r.columns.length - 1 && (
                        <button
                          type="button"
                          className="column-splitter"
                          role="separator"
                          aria-orientation="vertical"
                          aria-label={`拖动调整 ${r.id} 第 ${ci + 1} 列与第 ${ci + 2} 列宽度比例`}
                          aria-valuemin={1}
                          aria-valuemax={col.width + r.columns[ci + 1].width - 1}
                          aria-valuenow={col.width}
                          onPointerDown={(e) => startColumnSplit(e, ri, ci)}
                          onKeyDown={(e) => {
                            if (e.key !== 'ArrowLeft' && e.key !== 'ArrowRight') return;
                            e.preventDefault();
                            const delta = e.key === 'ArrowLeft' ? -1 : 1;
                            const nextW0 = col.width + delta;
                            const nextW1 = r.columns[ci + 1].width - delta;
                            if (nextW0 >= 1 && nextW1 >= 1) {
                              onColumnWidths(
                                ri,
                                r.columns.map((c, idx) =>
                                  idx === ci ? nextW0 : idx === ci + 1 ? nextW1 : c.width,
                                ),
                              );
                            }
                          }}
                        />
                      )}
                    </div>
                  );
                })}
              </div>
            ) : mounted && r.items.some((b) => !b.hidden) ? (
              <GridLayout
                key={`${bp}:${r.id}:${epoch}`}
                width={width}
                layout={r.items
                  .filter((b) => !b.hidden)
                  .flatMap((b) => {
                    const c = doc.components.find((item) => item.id === b.id);
                    if (!c) return [];
                    const cap = capability(c, catalog);
                    const bounds = effectiveWidthBounds(cap, bp);
                    return [
                      {
                        i: b.id,
                        x: b.x,
                        y: b.y,
                        w: b.w,
                        h: b.h,
                        minW: bounds.min,
                        maxW: bounds.max,
                        minH: cap.minSize![1],
                        maxH: cap.maxSize![1] ?? Infinity,
                      },
                    ];
                  })}
                gridConfig={{ cols: 12, rowHeight: 48, margin: [16, 16], containerPadding: [0, 0] }}
                dragConfig={{
                  enabled: editing,
                  handle: coarse ? '.widget-handle' : '.widget-handle, .widget-heading',
                  cancel: 'button:not(.widget-handle), a, input, select, textarea',
                  allowMobileScroll: true,
                }}
                resizeConfig={{ enabled: editing, handles: ['e', 's', 'se'] }}
                compactor={editing ? verticalCompactor : noCompactor}
                onDragStop={(items) => changeGrid(ri, items)}
                onResizeStop={(items) => changeGrid(ri, items)}
              >
                {r.items
                  .filter((b) => !b.hidden)
                  .map((b) => (
                    <div key={b.id} className="grid-widget-wrapper">
                      {renderWidget(b.id, false, null, false, 12, 0, 1, ri)}
                    </div>
                  ))}
              </GridLayout>
            ) : editing ? (
              <div className="flow-drop-empty">空网格区域 · 拖入或从设置中移入固定组件</div>
            ) : null}
          </div>
        );

        return headerSlot && r.mode === 'columns' && r.placement === 'header'
          ? createPortal(region, headerSlot, r.id)
          : region;
      })}
      {!doc.components.length && (
        <Empty>{editing ? '从组件库添加第一个组件。' : '页面暂无组件，点击编辑面板开始。'}</Empty>
      )}
    </div>
  );
}
