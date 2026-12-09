import { useEffect, useRef, useState } from 'react';
import { flushSync } from 'react-dom';
import type { PagePayload } from './types';
import { isStatic, readComponents, readPage, saveEditor } from './transport';
import { validateLayout } from './validation';
import {
  append,
  capability,
  compactGridRegion,
  constrained,
  detach,
  effectiveWidthBounds,
  locate,
  makeDocument,
  nextRegionId,
  rehomeColumns,
  reorderGridItem,
  type Breakpoint,
  type Catalog,
  type EditorDocument,
} from './editor';
import { standard } from './standard';
import { viewportBreakpoint } from './breakpoints';
import type { ColumnItem, GridBox } from './regions';

export type PendingMove = {
  id: string;
  targetRi: number;
  targetCi: number;
  canSwitchToFixed: boolean;
  columnsOptions: { ri: number; ci: number; label: string }[];
} | null;

export function usePanelEditor(page: PagePayload, refresh: () => void, canvasBp?: Breakpoint) {
  const [catalog, setCatalog] = useState<Catalog[]>(standard);
  const [doc, setDoc] = useState<EditorDocument>(() => makeDocument(page, standard));
  const [editing, setEditing] = useState(false);
  const [preview, setPreview] = useState(false);
  const [busy, setBusy] = useState(false);
  const [selected, setSelected] = useState('');
  const [error, setError] = useState('');
  const [notice, setNotice] = useState('');
  const [announcement, setAnnouncement] = useState('');
  const viewBp = canvasBp || viewportBreakpoint();
  const [bp, setBp] = useState<Breakpoint>(viewBp);
  const [mobilePreviewWidth, setMobilePreviewWidth] = useState<390 | 420>(390);
  const [pendingMove, setPendingMove] = useState<PendingMove>(null);
  const [lastUndoDoc, setLastUndoDoc] = useState<EditorDocument | null>(null);

  const snapshot = useRef(doc);
  const baseRevision = useRef(page.config_revision);
  const docRef = useRef(doc);
  const instanceSequences = useRef(new Map<string, number>());
  docRef.current = doc;
  const editingRef = useRef(false);
  editingRef.current = editing;

  const dirtyDesktop =
    editing && JSON.stringify(doc.layout.desktop) !== JSON.stringify(snapshot.current.layout.desktop);
  const dirtyMobile =
    editing && JSON.stringify(doc.layout.mobile) !== JSON.stringify(snapshot.current.layout.mobile);
  const dirtyConfig =
    editing &&
    (JSON.stringify(doc.components) !== JSON.stringify(snapshot.current.components) ||
      JSON.stringify(doc.bindings) !== JSON.stringify(snapshot.current.bindings));
  const dirty = editing && (dirtyDesktop || dirtyMobile || dirtyConfig);
  const dirtyRef = useRef(dirty);
  dirtyRef.current = dirty;
  const externalConflict =
    editing && Boolean(page.config_revision) && Boolean(baseRevision.current) && page.config_revision !== baseRevision.current;

  const input = useRef<HTMLInputElement>(null);

  const announce = (msg: string) => {
    setAnnouncement('');
    requestAnimationFrame(() => setAnnouncement(msg));
  };

  useEffect(() => {
    readComponents()
      .then((r) => setCatalog(r.components as Catalog[]))
      .catch((e) => setNotice(`组件库读取失败：${e.message}`));
  }, []);

  useEffect(() => {
    if (!editingRef.current) {
      const next = makeDocument(page, catalog);
      setDoc(next);
      snapshot.current = next;
      baseRevision.current = page.config_revision;
    }
  }, [page, catalog]);

  useEffect(() => {
    const unload = (e: BeforeUnloadEvent) => {
      if (dirtyRef.current) {
        e.preventDefault();
        e.returnValue = '';
      }
    };
    const click = (e: MouseEvent) => {
      const anchor = (e.target as Element).closest?.('a[href]');
      if (
        dirtyRef.current &&
        anchor &&
        anchor.getAttribute('href')?.[0] !== '#' &&
        !window.confirm('有未保存的面板修改，确定离开并放弃修改？')
      ) {
        e.preventDefault();
        e.stopPropagation();
      }
    };
    window.addEventListener('beforeunload', unload);
    document.addEventListener('click', click, true);
    return () => {
      window.removeEventListener('beforeunload', unload);
      document.removeEventListener('click', click, true);
    };
  }, []);

  const commit = (mutate: (next: EditorDocument) => void, animate = false) => {
    try {
      const next = structuredClone(docRef.current);
      mutate(next);
      validateLayout(next.layout, constrained(next.components, catalog));
      const previous = docRef.current;
      const changedStructure =
        previous.components.length !== next.components.length ||
        JSON.stringify(previous.layout[bp]) !== JSON.stringify(next.layout[bp]);
      const canvas = document.querySelector<HTMLElement>('.dashboard-grid') as
        | (HTMLElement & { startViewTransition?: (update: () => void) => unknown })
        | null;
      const update = () => flushSync(() => setDoc(next));
      if (animate && changedStructure && !window.matchMedia('(prefers-reduced-motion: reduce)').matches) {
        try {
          if (canvas?.startViewTransition) canvas.startViewTransition(update);
          else if (document.startViewTransition) document.startViewTransition(update);
          else setDoc(next);
        } catch {
          setDoc(next);
        }
      } else {
        setDoc(next);
      }
      docRef.current = next;
      setLastUndoDoc(null);
      setError('');
      setNotice('');
      return true;
    } catch (e) {
      setError((e as Error).message);
      return false;
    }
  };

  const add = (type: string) => {
    const cap = catalog.find((c) => c.id === type);
    if (!cap) {
      setError('组件尚未注册');
      return;
    }
    const prefix =
      type
        .replace(/([A-Z])/g, '-$1')
        .toLowerCase()
        .replace(/^-/, '')
        .replace(/[^a-z0-9_-]/g, '-')
        .replace(/^[^a-z]+/, '')
        .slice(0, 24) || 'component';
    const used = docRef.current.components.map((c) => c.id);
    let sequence = instanceSequences.current.get(prefix) || 0;
    for (const id of used) {
      if (!id.startsWith(prefix + '-')) continue;
      const suffix = id.slice(prefix.length + 1);
      if (/^\d{1,12}$/.test(suffix)) sequence = Math.max(sequence, Number(suffix));
    }
    const id = `${prefix}-${sequence + 1}`;
    const added = commit((next) => {
      const component = { id, type };
      next.components.push(component);
      for (const breakpoint of ['desktop', 'mobile'] as const) {
        append(next.layout[breakpoint], component, breakpoint, catalog);
      }
    }, true);
    if (added) {
      instanceSequences.current.set(prefix, sequence + 1);
      setSelected(id);
      announce(`已添加 ${cap.name || type}`);
    }
  };

  const cancel = () => {
    setDoc(structuredClone(snapshot.current));
    setLastUndoDoc(null);
    setEditing(false);
    setPreview(false);
    setPendingMove(null);
    setSelected('');
    setError('');
    setNotice('已取消本次修改。');
  };

  const save = async () => {
    setBusy(true);
    setError('');
    try {
      validateLayout(doc.layout, constrained(doc.components, catalog));
      const result = await saveEditor(page.id, doc, baseRevision.current);
      baseRevision.current = result.config_revision;
      snapshot.current = structuredClone(doc);
      setLastUndoDoc(null);
      setEditing(false);
      setPreview(false);
      setPendingMove(null);
      setNotice(isStatic ? '已保存到此浏览器；可导出配置备份。' : '面板已保存。');
      refresh();
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy(false);
    }
  };

  const exportConfig = () => {
    const url = URL.createObjectURL(new Blob([JSON.stringify(doc, null, 2)], { type: 'application/json' }));
    const a = document.createElement('a');
    a.href = url;
    a.download = `${page.id}-panel.json`;
    a.click();
    URL.revokeObjectURL(url);
  };

  const c = doc.components.find((item) => item.id === selected);
  const activeBp = editing ? bp : viewBp;

  const moveItem = (id: string, ri: number, ci: number, mode?: 'fixed' | 'auto') => {
    const comp = docRef.current.components.find((item) => item.id === id);
    if (!comp) return false;
    return commit((next) => {
      const old = locate(next.layout[bp], id);
      const desired = mode || (old?.item.h === 'auto' ? 'auto' : 'fixed');
      detach(next.layout[bp], id);
      append(next.layout[bp], comp, bp, catalog, { ri, ci }, desired);
    }, true);
  };

  const requestMove = (id: string, ri: number, ci: number, mode?: 'fixed' | 'auto') => {
    const regions = docRef.current.layout[bp];
    const target = regions[ri];
    const comp = docRef.current.components.find((item) => item.id === id);
    const old = locate(regions, id);
    if (!target || !comp || !old) return false;

    if (target.mode === 'grid' && old.item.h === 'auto' && mode !== 'fixed') {
      const cap = capability(comp, catalog);
      const { min } = effectiveWidthBounds(cap, bp);
      const columnsOptions: { ri: number; ci: number; label: string }[] = [];
      regions.forEach((r, rIdx) => {
        if (r.mode === 'columns') {
          r.columns.forEach((col, cIdx) => {
            if (col.width >= min) {
              columnsOptions.push({ ri: rIdx, ci: cIdx, label: `${r.id} · 第 ${cIdx + 1} 列（宽 ${col.width}）` });
            }
          });
        }
      });
      setPendingMove({
        id,
        targetRi: ri,
        targetCi: ci,
        canSwitchToFixed: Boolean(cap.heightModes?.includes('fixed')),
        columnsOptions,
      });
      return false;
    }
    return moveItem(id, ri, ci, mode);
  };

  const confirmMoveToGrid = () => {
    if (!pendingMove || !pendingMove.canSwitchToFixed) return;
    const { id, targetRi, targetCi } = pendingMove;
    setPendingMove(null);
    moveItem(id, targetRi, targetCi, 'fixed');
  };

  const move = (ri: number, ci: number, mode?: 'fixed' | 'auto') =>
    selected ? requestMove(selected, ri, ci, mode) : false;

  const setHeight = (h: number | 'auto', targetId = selected) => {
    const comp = docRef.current.components.find((item) => item.id === targetId);
    const pos = locate(docRef.current.layout[bp], targetId);
    if (!pos || !comp) return false;
    if (h === 'auto' && pos.ci < 0) {
      return commit((next) => {
        detach(next.layout[bp], targetId);
        append(next.layout[bp], comp, bp, catalog, undefined, 'auto');
      }, true);
    }
    return commit((next) => {
      locate(next.layout[bp], targetId)!.item.h = h as number;
    });
  };

  const orderItem = (id: string, delta: number) =>
    commit((next) => {
      const pos = locate(next.layout[bp], id);
      if (!pos) return;
      const r = next.layout[bp][pos.ri];
      if (r.mode === 'columns') {
        const items = r.columns[pos.ci].items;
        const target = pos.index + delta;
        if (target >= 0 && target < items.length) {
          [items[pos.index], items[target]] = [items[target], items[pos.index]];
          announce(`${id} 已${delta < 0 ? '上移' : '下移'}`);
        }
      } else {
        if (reorderGridItem(r, id, delta)) {
          announce(`${id} 已${delta < 0 ? '上移' : '下移'}`);
        }
      }
    }, true);

  const toggleHidden = (id: string) =>
    commit((next) => {
      const pos = locate(next.layout[bp], id);
      if (!pos) return;
      const item = pos.item as { hidden?: boolean };
      item.hidden = !item.hidden;
    }, true);

  const setColumnItemWidth = (id: string, w: number | undefined) =>
    commit((next) => {
      const pos = locate(next.layout[bp], id);
      if (!pos || pos.ci < 0) return;
      const item = pos.item as ColumnItem;
      if (w === undefined) delete item.w;
      else item.w = w;
    });

  const setColumnItemAlign = (id: string, align: 'start' | 'center' | 'end' | undefined) =>
    commit((next) => {
      const pos = locate(next.layout[bp], id);
      if (!pos || pos.ci < 0) return;
      const item = pos.item as ColumnItem;
      if (!align || align === 'start') delete item.align;
      else item.align = align;
    });

  const updateColumns = (ri: number, widths: number[]) =>
    commit((next) => {
      const target = next.layout[bp][ri];
      if (!target || target.mode !== 'columns') return;
      next.layout[bp][ri] = rehomeColumns(target, widths, next.components, catalog, bp);
    });

  const reorderRegion = (ri: number, delta: number) =>
    commit((next) => {
      const rs = next.layout[bp];
      const target = ri + delta;
      if (target >= 0 && target < rs.length) {
        [rs[ri], rs[target]] = [rs[target], rs[ri]];
      }
    }, true);

  const deleteComponent = (id: string) => {
    const prev = structuredClone(docRef.current);
    const ok = commit((next) => {
      next.components = next.components.filter((item) => item.id !== id);
      delete next.bindings[id];
      for (const bkp of ['desktop', 'mobile'] as const) {
        detach(next.layout[bkp], id);
      }
    }, true);
    if (ok) {
      if (selected === id) setSelected('');
      setLastUndoDoc(prev);
      setNotice('已删除组件实例。');
      announce('已删除组件实例');
    }
    return ok;
  };

  const undoDelete = () => {
    if (!lastUndoDoc) return false;
    const restored = structuredClone(lastUndoDoc);
    setDoc(restored);
    docRef.current = restored;
    setLastUndoDoc(null);
    setError('');
    setNotice('已撤销删除。');
    announce('已撤销删除');
    return true;
  };

  const makeFullWidth = (id: string) =>
    commit((next) => {
      const comp = next.components.find((item) => item.id === id);
      const pos = locate(next.layout[bp], id);
      if (!comp || !pos) return;
      const cap = capability(comp, catalog);
      const bounds = effectiveWidthBounds(cap, bp);
      if (bounds.max < 12) {
        throw new Error(`该组件最大允许宽度为 ${bounds.max}，无法设为独占整行`);
      }

      const rs = next.layout[bp];
      const r = rs[pos.ri];
      if (!r) return;

      if (r.mode === 'grid') {
        const box = pos.item as GridBox;
        box.x = 0;
        box.w = 12;
        compactGridRegion(r, id);
        announce(`${id} 已设为独占整行`);
        return;
      }

      if (r.columns.length === 1) {
        const colItem = pos.item as ColumnItem;
        delete colItem.w;
        delete colItem.align;
        announce(`${id} 已设为独占整行`);
        return;
      }

      const origId = r.id;
      const aboveCols = r.columns.map((col) => ({
        width: col.width,
        items: col.items.slice(0, pos.index).map((it) => ({ ...it })),
      }));
      const belowCols = r.columns.map((col, ci) => ({
        width: col.width,
        items: col.items.slice(ci === pos.ci ? pos.index + 1 : pos.index).map((it) => ({ ...it })),
      }));
      const soloItem: ColumnItem = { ...(pos.item as ColumnItem) };
      delete soloItem.w;
      delete soloItem.align;

      const others = rs.filter((_, idx) => idx !== pos.ri);
      const allocId = (preferOrig: boolean, created: typeof rs) => {
        if (preferOrig && !created.some((x) => x.id === origId)) return origId;
        return nextRegionId([...others, ...created], origId);
      };

      const replacement: typeof rs = [];
      if (aboveCols.some((c) => c.items.length > 0)) {
        replacement.push({ id: allocId(true, replacement), mode: 'columns', columns: aboveCols });
      }
      replacement.push({
        id: allocId(replacement.length === 0, replacement),
        mode: 'columns',
        columns: [{ width: 12, items: [soloItem] }],
      });
      if (belowCols.some((c) => c.items.length > 0)) {
        replacement.push({ id: allocId(false, replacement), mode: 'columns', columns: belowCols });
      }
      rs.splice(pos.ri, 1, ...replacement);
      announce(`${id} 已拆分为独占整行`);
    }, true);

  const toggleRegionMode = (ri: number) =>
    commit((next) => {
      const r = next.layout[bp][ri];
      if (!r) return;
      if (r.mode === 'columns') {
        const colStartX: number[] = [];
        let acc = 0;
        for (const col of r.columns) {
          colStartX.push(acc);
          acc += col.width;
        }
        const boxes: GridBox[] = [];
        for (let ci = 0; ci < r.columns.length; ci++) {
          const col = r.columns[ci];
          let y = 0;
          for (const item of col.items) {
            const comp = next.components.find((cItem) => cItem.id === item.id);
            if (!comp) continue;
            const cap = capability(comp, catalog);
            if (!cap.heightModes?.includes('fixed')) {
              throw new Error(`组件「${String(comp.props?.heading || item.id)}」仅支持自然高度，无法转为自由网格`);
            }
            const bounds = effectiveWidthBounds(cap, bp);
            const w = Math.min(bounds.max, Math.max(bounds.min, item.w ?? col.width));
            const rawH = typeof item.h === 'number' ? item.h : (item.maxH ?? cap.defaultSize![1]);
            const h = Math.min(cap.maxSize![1] ?? Infinity, Math.max(cap.minSize![1], rawH));
            const x = Math.max(0, Math.min(colStartX[ci], 12 - w));
            const box: GridBox = { id: item.id, x, y, w, h };
            if (item.hidden) box.hidden = true;
            else y += h;
            boxes.push(box);
          }
        }
        const placed: GridBox[] = [];
        for (const box of [...boxes].sort((a, b) => a.y - b.y || a.x - b.x)) {
          if (!box.hidden) {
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
        next.layout[bp][ri] = { id: r.id, mode: 'grid', items: boxes };
        announce(`${r.id} 已切换为自由网格`);
      } else {
        const sorted = [...r.items].sort((a, b) => a.y - b.y || a.x - b.x);
        const items: ColumnItem[] = sorted.map((box) => {
          const item: ColumnItem = { id: box.id, h: box.h };
          if (box.hidden) item.hidden = true;
          return item;
        });
        next.layout[bp][ri] = { id: r.id, mode: 'columns', columns: [{ width: 12, items }] };
        announce(`${r.id} 已切换为流式分列`);
      }
    }, true);

  const deleteRegion = (ri: number, mode: 'move' | 'delete' = 'delete', targetRi?: number) => {
    const prev = mode === 'delete' ? structuredClone(docRef.current) : null;
    let deletedSelected = false;
    const ok = commit((next) => {
      const rs = next.layout[bp];
      const source = rs[ri];
      if (!source) return;
      const ids =
        source.mode === 'grid'
          ? source.items.map((b) => b.id)
          : source.columns.flatMap((col) => col.items.map((it) => it.id));

      if (!ids.length) {
        rs.splice(ri, 1);
        return;
      }

      if (mode === 'move') {
        if (targetRi === undefined || targetRi === ri || !rs[targetRi]) {
          throw new Error('请选择有效的目标区域');
        }
        const targetRegion = rs[targetRi];
        const targetId = targetRegion.id;
        for (const id of ids) {
          const comp = next.components.find((item) => item.id === id);
          const pos = locate(rs, id);
          if (!comp || !pos) continue;
          const desired = pos.item.h === 'auto' ? 'auto' : 'fixed';
          detach(rs, id);
          const resolvedIdx = rs.findIndex((r) => r.id === targetId);
          append(
            rs,
            comp,
            bp,
            catalog,
            { ri: resolvedIdx, ci: targetRegion.mode === 'columns' ? 0 : -1 },
            targetRegion.mode === 'grid' ? 'fixed' : desired,
          );
        }
        const removeIdx = rs.findIndex((r) => r.id === source.id);
        if (removeIdx >= 0) rs.splice(removeIdx, 1);
      } else {
        if (ids.includes(selected)) deletedSelected = true;
        next.components = next.components.filter((item) => !ids.includes(item.id));
        for (const id of ids) {
          delete next.bindings[id];
          for (const bkp of ['desktop', 'mobile'] as const) {
            detach(next.layout[bkp], id);
          }
        }
        rs.splice(ri, 1);
      }
    }, true);
    if (ok) {
      if (deletedSelected) setSelected('');
      if (prev) {
        setLastUndoDoc(prev);
        setNotice('已删除区域。');
      }
    }
    return ok;
  };

  let layoutError = '';
  try {
    validateLayout(doc.layout, constrained(doc.components, catalog));
  } catch (e) {
    layoutError = (e as Error).message;
  }

  const repair = () =>
    commit((next) => {
      for (const bkp of ['desktop', 'mobile'] as const) {
        for (const r of next.layout[bkp]) {
          if (r.mode === 'grid') {
            const arranged: typeof r.items = [];
            for (const box of r.items) {
              const instance = next.components.find((item) => item.id === box.id);
              if (!instance) continue;
              const cap = capability(instance, catalog);
              const bounds = effectiveWidthBounds(cap, bkp);
              box.w = Math.min(bounds.max, Math.max(bounds.min, box.w));
              box.h = Math.min(cap.maxSize![1] ?? Infinity, Math.max(cap.minSize![1], box.h));
              box.x = Math.max(0, Math.min(box.x, 12 - box.w));
              box.y = Math.max(0, box.y);
              if (!box.hidden) {
                while (
                  arranged.some(
                    (b) => box.x < b.x + b.w && b.x < box.x + box.w && box.y < b.y + b.h && b.y < box.y + box.h,
                  )
                ) {
                  box.y = Math.max(...arranged.map((b) => b.y + b.h));
                }
                arranged.push(box);
              }
            }
          } else {
            for (const col of r.columns) {
              for (const item of col.items) {
                const instance = next.components.find((cItem) => cItem.id === item.id);
                if (!instance) continue;
                const cap = capability(instance, catalog);
                if (item.h !== 'auto') {
                  item.h = Math.min(cap.maxSize![1] ?? Infinity, Math.max(cap.minSize![1], item.h));
                }
              }
            }
          }
        }
      }
    });

  const editControls = editing && !preview;

  const addRegion = (mode: 'grid' | 'columns') =>
    commit((next) => {
      const id = nextRegionId(next.layout[bp], mode);
      next.layout[bp].push(
        mode === 'grid'
          ? { id, mode, items: [] }
          : { id, mode, columns: bp === 'mobile' ? [{ width: 12, items: [] }] : [{ width: 6, items: [] }, { width: 6, items: [] }] },
      );
    }, true);

  const begin = () => {
    snapshot.current = structuredClone(doc);
    baseRevision.current = page.config_revision;
    setLastUndoDoc(null);
    setBp(viewBp);
    setPendingMove(null);
    setEditing(true);
    setError('');
    setNotice('');
  };

  const reload = async () => {
    if (dirty && !window.confirm('重新读取将放弃当前修改，继续？')) return;
    try {
      const latest = await readPage(page.id);
      const next = makeDocument(latest, catalog);
      setDoc(next);
      snapshot.current = next;
      baseRevision.current = latest.config_revision;
      setLastUndoDoc(null);
      setPendingMove(null);
      setError('');
      setNotice('已重新加载最新配置。');
    } catch (e) {
      setError((e as Error).message);
    }
  };

  return {
    page,
    doc,
    catalog,
    editing,
    preview,
    busy,
    selected,
    error,
    notice,
    announcement,
    bp,
    viewBp,
    mobilePreviewWidth,
    dirty,
    dirtyDesktop,
    dirtyMobile,
    externalConflict,
    pendingMove,
    input,
    c,
    activeBp,
    layoutError,
    editControls,
    commit,
    add,
    cancel,
    save,
    exportConfig,
    move,
    moveItem,
    requestMove,
    confirmMoveToGrid,
    cancelPendingMove: () => setPendingMove(null),
    setHeight,
    orderItem,
    toggleHidden,
    setColumnItemWidth,
    setColumnItemAlign,
    updateColumns,
    reorderRegion,
    deleteRegion,
    deleteComponent,
    undoDelete,
    canUndoDelete: Boolean(lastUndoDoc),
    makeFullWidth,
    toggleRegionMode,
    repair,
    addRegion,
    begin,
    reload,
    announce,
    setPreview,
    setBp,
    setMobilePreviewWidth,
    setSelected,
    setNotice,
    setError,
  };
}

export type PanelEditor = ReturnType<typeof usePanelEditor>;
