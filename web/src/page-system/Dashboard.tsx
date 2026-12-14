import { useEffect, useId, useLayoutEffect, useRef, useState, type PointerEvent as ReactPointerEvent, type ReactNode } from 'react';
import type { PanelEditor } from './usePanelEditor';
import { ErrorBox } from '../components/States';
import { locate, type Breakpoint } from './editor';
import { useCompactViewport } from './breakpoints';
import Canvas from './PanelCanvas';
import ComponentPanel from './ComponentPanel';
import RegionTools from './RegionTools';
import SelectedComponent from './SelectedComponent';
import ConfigurationFiles from './ConfigurationFiles';

function NativeModalDialog({
  open,
  onClose,
  className,
  ariaLabelledBy,
  children,
}: {
  open: boolean;
  onClose: () => void;
  className: string;
  ariaLabelledBy: string;
  children: ReactNode;
}) {
  const ref = useRef<HTMLDialogElement>(null);

  useLayoutEffect(() => {
    const dialog = ref.current;
    if (!dialog) return;
    if (open && !dialog.open) {
      dialog.showModal();
    } else if (!open && dialog.open) {
      dialog.close();
    }
  }, [open]);

  // Light-dismiss fallback for browsers lacking <dialog closedby="any">
  useEffect(() => {
    const dialog = ref.current;
    if (!dialog || 'closedBy' in HTMLDialogElement.prototype) return;
    let pressedOutside = false;
    const outside = (e: PointerEvent) => {
      const r = dialog.getBoundingClientRect();
      return e.clientX < r.left || e.clientX > r.right || e.clientY < r.top || e.clientY > r.bottom;
    };
    const onDown = (e: PointerEvent) => {
      pressedOutside = outside(e);
    };
    const onUp = (e: PointerEvent) => {
      if (pressedOutside && outside(e) && dialog.open) dialog.close();
    };
    dialog.addEventListener('pointerdown', onDown);
    dialog.addEventListener('pointerup', onUp);
    return () => {
      dialog.removeEventListener('pointerdown', onDown);
      dialog.removeEventListener('pointerup', onUp);
    };
  }, []);

  return (
    <dialog
      ref={ref}
      className={className}
      aria-labelledby={ariaLabelledBy}
      onClose={onClose}
      {...({ closedby: 'any' } as Record<string, unknown>)}
    >
      {open ? children : null}
    </dialog>
  );
}

function FloatingOverlay({
  title,
  id,
  defaultSide,
  onClose,
  children,
}: {
  title: string;
  id?: string;
  defaultSide: 'left' | 'right';
  onClose: () => void;
  children: ReactNode;
}) {
  const ref = useRef<HTMLElement>(null);
  const [side, setSide] = useState<'left' | 'right'>(defaultSide);
  const [pos, setPos] = useState<{ left: number; top: number } | null>(null);

  const clampPos = (left: number, top: number) => {
    const el = ref.current;
    const w = el?.offsetWidth || 340;
    const h = el?.offsetHeight || 420;
    const maxLeft = Math.max(8, window.innerWidth - w - 8);
    const maxTop = Math.max(66, window.innerHeight - h - 8);
    return {
      left: Math.max(8, Math.min(left, maxLeft)),
      top: Math.max(66, Math.min(top, maxTop)),
    };
  };

  useEffect(() => {
    const onResize = () => {
      setPos((prev) => (prev ? clampPos(prev.left, prev.top) : prev));
    };
    window.addEventListener('resize', onResize);
    return () => window.removeEventListener('resize', onResize);
  }, []);

  const dockStyle = pos
    ? { left: `${pos.left}px`, top: `${pos.top}px` }
    : side === 'left'
      ? { left: '16px', top: '164px' }
      : { right: '16px', top: '164px' };

  const startDrag = (e: ReactPointerEvent<HTMLButtonElement>) => {
    if (e.button !== 0 || !ref.current) return;
    const handle = e.currentTarget;
    const rect = ref.current.getBoundingClientRect();
    const offsetX = e.clientX - rect.left;
    const offsetY = e.clientY - rect.top;
    const pointerId = e.pointerId;
    handle.setPointerCapture(pointerId);

    const onMove = (ev: PointerEvent) => {
      if (ev.pointerId !== pointerId) return;
      setPos(clampPos(ev.clientX - offsetX, ev.clientY - offsetY));
    };
    const onDone = (ev: PointerEvent) => {
      if (ev.pointerId !== pointerId) return;
      handle.removeEventListener('pointermove', onMove);
      handle.removeEventListener('lostpointercapture', onDone);
      handle.removeEventListener('pointerup', onDone);
    };
    handle.addEventListener('pointermove', onMove);
    handle.addEventListener('lostpointercapture', onDone);
    handle.addEventListener('pointerup', onDone);
  };

  const nudge = (dx: number, dy: number) => {
    const rect = ref.current?.getBoundingClientRect();
    if (!rect) return;
    setPos(clampPos(rect.left + dx, rect.top + dy));
  };

  return (
    <aside ref={ref} id={id} aria-label={title} className="editor-floating" style={dockStyle}>
      <div className="editor-floating-head">
        <button
          type="button"
          className="floating-drag-handle"
          aria-label={`${title}，按住拖动或使用方向键移动浮层`}
          onPointerDown={startDrag}
          onKeyDown={(e) => {
            if (e.key === 'ArrowLeft') { e.preventDefault(); nudge(-16, 0); }
            if (e.key === 'ArrowRight') { e.preventDefault(); nudge(16, 0); }
            if (e.key === 'ArrowUp') { e.preventDefault(); nudge(0, -16); }
            if (e.key === 'ArrowDown') { e.preventDefault(); nudge(0, 16); }
          }}
        >
          <span aria-hidden="true">⠿</span>
          <span>{title}</span>
        </button>
        <button
          type="button"
          className="btn px-2 py-1 text-xs"
          onClick={() => {
            setPos(null);
            setSide((s) => (s === 'left' ? 'right' : 'left'));
          }}
        >
          {side === 'left' && !pos ? '靠右' : '靠左'}
        </button>
        <button
          type="button"
          className="btn px-2 py-1 text-xs"
          aria-label={`关闭${title}`}
          onClick={onClose}
        >
          ✕
        </button>
      </div>
      <div className="editor-floating-body">{children}</div>
    </aside>
  );
}

export default function Dashboard({
  editor,
  refresh,
  headerSlot,
  libraryOpen,
  setLibraryOpen,
  settingsOpen,
  setSettingsOpen,
}: {
  editor: PanelEditor;
  refresh: () => void;
  headerSlot: HTMLDivElement | null;
  libraryOpen: boolean;
  setLibraryOpen: (open: boolean) => void;
  settingsOpen: boolean;
  setSettingsOpen: (open: boolean) => void;
}) {
  const {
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
    dirtyDesktop,
    dirtyMobile,
    externalConflict,
    pendingMove,
    activeBp,
    layoutError,
    editControls,
    commit,
    add,
    requestMove,
    confirmMoveToGrid,
    cancelPendingMove,
    orderItem,
    updateColumns,
    deleteComponent,
    makeFullWidth,
    canUndoDelete,
    undoDelete,
    setPreview,
    setBp,
    setMobilePreviewWidth,
    setSelected,
    setNotice,
  } = editor;

  const compactViewport = useCompactViewport();
  const [settingsTab, setSettingsTab] = useState<'component' | 'regions' | 'files'>('component');
  const settingsTabBaseId = useId();
  const settingsTabs: readonly ('component' | 'regions' | 'files')[] = ['component', 'regions', 'files'];
  const sheetTitleId = useId();
  const moveModalTitleId = useId();

  const selectOnly = (id: string) => {
    setSelected(id);
  };

  const configureWidget = (id: string) => {
    setSelected(id);
    setSettingsTab('component');
    if (compactViewport) setLibraryOpen(false);
    setSettingsOpen(true);
  };

  const openLibrary = () => {
    if (compactViewport) setSettingsOpen(false);
    setLibraryOpen(!libraryOpen);
  };

  const openSettings = () => {
    if (compactViewport) setLibraryOpen(false);
    setSettingsOpen(!settingsOpen);
  };

  const handleAdd = (type: string) => {
    add(type);
    setSettingsTab('component');
    if (compactViewport) {
      setLibraryOpen(false);
    }
    setSettingsOpen(true);
  };

  // Determine canvas framing without CSS zoom/transform
  const isMobilePreviewOnWide = editing && bp === 'mobile' && viewBp === 'desktop';
  const isDesktopPreviewOnNarrow = editing && bp === 'desktop' && viewBp === 'mobile';

  const settingsContent = (
    <>
      <div className="editor-tabs" role="tablist" aria-label="设置分类">
        {settingsTabs.map((tab, idx) => {
          const labels = { component: '组件配置', regions: '布局区域', files: `清单 (${doc.components.length})` };
          const active = settingsTab === tab;
          return (
            <button
              key={tab}
              type="button"
              role="tab"
              id={`${settingsTabBaseId}-tab-${tab}`}
              aria-selected={active}
              aria-controls={`${settingsTabBaseId}-panel-${tab}`}
              tabIndex={active ? 0 : -1}
              className={`editor-tab ${active ? 'is-active' : ''}`}
              onClick={() => setSettingsTab(tab)}
              onKeyDown={(e) => {
                let nextIdx = idx;
                if (e.key === 'ArrowRight') nextIdx = (idx + 1) % settingsTabs.length;
                else if (e.key === 'ArrowLeft') nextIdx = (idx - 1 + settingsTabs.length) % settingsTabs.length;
                else if (e.key === 'Home') nextIdx = 0;
                else if (e.key === 'End') nextIdx = settingsTabs.length - 1;
                else return;
                e.preventDefault();
                const nextTab = settingsTabs[nextIdx];
                setSettingsTab(nextTab);
                document.getElementById(`${settingsTabBaseId}-tab-${nextTab}`)?.focus();
              }}
            >
              {labels[tab]}
            </button>
          );
        })}
      </div>

      <div
        role="tabpanel"
        id={`${settingsTabBaseId}-panel-${settingsTab}`}
        aria-labelledby={`${settingsTabBaseId}-tab-${settingsTab}`}
      >
        {settingsTab === 'component' && <SelectedComponent editor={editor} />}
        {settingsTab === 'regions' && <RegionTools editor={editor} />}
        {settingsTab === 'files' && (
          <div>
            <p className="mb-2 text-xs text-dim">点击组件选中并配置，被隐藏的实例可在此恢复。</p>
            <div className="flex flex-wrap gap-1.5">
              {doc.components.map((c) => {
                const pos = locate(doc.layout[bp], c.id);
                const hidden = Boolean(pos && 'hidden' in pos.item && pos.item.hidden);
                return (
                  <button
                    key={c.id}
                    type="button"
                    className={`btn text-xs ${selected === c.id ? 'text-accent' : ''}`}
                    onClick={() => configureWidget(c.id)}
                  >
                    {String(c.props?.heading || c.props?.label || c.id)}
                    {hidden ? ' · 已隐藏' : ''}
                  </button>
                );
              })}
            </div>
            <ConfigurationFiles editor={editor} />
          </div>
        )}
      </div>
    </>
  );

  const canvasNode = (
    <Canvas
      showSamples={editing}
      headerSlot={headerSlot}
      doc={doc}
      bp={activeBp}
      editing={editControls && !busy}
      selected={selected}
      catalog={catalog}
      onSelect={selectOnly}
      onConfigure={configureWidget}
      onDelete={deleteComponent}
      onFullWidth={makeFullWidth}
      onRegions={(regions) =>
        commit((next) => {
          next.layout[bp] = regions;
        })
      }
      onRequestMove={(id, ri, ci) => requestMove(id, ri, ci)}
      onOrder={(id, delta) => orderItem(id, delta)}
      onColumnWidths={(ri, widths) => updateColumns(ri, widths)}
      onColumnItemResize={(id, patch) =>
        commit((next) => {
          const pos = locate(next.layout[bp], id);
          if (!pos || pos.ci < 0) return;
          if (patch.h !== undefined) pos.item.h = patch.h;
          if ('w' in patch) {
            if (patch.w === undefined) delete (pos.item as { w?: number }).w;
            else (pos.item as { w?: number }).w = patch.w;
          }
        })
      }
      onAnnounce={editor.announce}
      page={page}
      refresh={refresh}
      onDropType={handleAdd}
      onNotice={setNotice}
    />
  );

  return (
    <>
      <div className="visually-hidden" aria-live="polite">
        {announcement}
      </div>

      {externalConflict && (
        <div role="status" className="mb-3 flex flex-wrap items-center justify-between gap-2 rounded-card border border-warn bg-panel p-3 text-xs">
          <span>检测到外部配置更新（版本已变化）；保存时将进行冲突校验，不会丢失当前草稿。</span>
          <button type="button" className="btn px-2 py-1 text-xs" onClick={editor.reload}>
            重新读取最新配置
          </button>
        </div>
      )}

      {error && !editing && (
        <div role="alert" className="mb-4">
          <ErrorBox message={error} />
          <button type="button" className="btn mt-2" onClick={editor.reload}>
            重新读取已保存配置
          </button>
        </div>
      )}

      {layoutError && (
        <div className="mb-4 rounded border border-line p-3">
          <p className="text-sm text-bad">已有布局需要修正：{layoutError}</p>
          <button
            type="button"
            className="btn mt-2"
            onClick={() => {
              if (!editing) editor.begin();
              editor.repair();
            }}
          >
            按尺寸约束修正预览
          </button>
        </div>
      )}

      {notice && !editing && (
        <p role="status" className="mb-3 text-sm text-dim">
          {notice}
        </p>
      )}

      {editing && (error || notice) && (
        <div className="editor-toast">
          <div
            role={error ? 'alert' : 'status'}
            className={`editor-toast-card ${error ? 'is-error text-bad' : 'text-dim'}`}
          >
            <span className="min-w-0 flex-1">{error || notice}</span>
            {!error && canUndoDelete && (
              <button type="button" className="btn px-2 py-1 text-xs" onClick={undoDelete}>
                撤销
              </button>
            )}
            {error && (
              <button type="button" className="btn px-2 py-1 text-xs" onClick={editor.reload}>
                重新读取
              </button>
            )}
            <button
              type="button"
              className="btn px-2 py-1 text-xs"
              aria-label="关闭提示"
              onClick={() => {
                editor.setError('');
                editor.setNotice('');
              }}
            >
              ✕
            </button>
          </div>
        </div>
      )}

      <div className={`editor-canvas ${isMobilePreviewOnWide ? `canvas-mobile-frame ${mobilePreviewWidth === 420 ? 'is-alt-width' : ''}` : ''} ${isDesktopPreviewOnNarrow ? 'canvas-desktop-scroll' : ''}`}>
        {isMobilePreviewOnWide && (
          <div className="canvas-mobile-banner">
            窄屏预览参考宽度：{mobilePreviewWidth}px（画布 {mobilePreviewWidth - 32}px）
          </div>
        )}
        {isDesktopPreviewOnNarrow ? (
          <div className="canvas-desktop-inner">{canvasNode}</div>
        ) : (
          canvasNode
        )}
      </div>

      {editing && (
        <div className="editor-dock" role="region" aria-label="面板编辑工具栏">
          <div className="editor-dock-bar">
            <label className="flex items-center gap-1.5 text-xs">
              <span className="text-dim">正在编辑</span>
              <select
                aria-label="编辑断点"
                className="editor-select"
                value={bp}
                onChange={(e) => setBp(e.target.value as Breakpoint)}
              >
                <option value="desktop">宽屏布局{dirtyDesktop ? ' ●' : ''}</option>
                <option value="mobile">窄屏布局{dirtyMobile ? ' ●' : ''}</option>
              </select>
            </label>

            {isMobilePreviewOnWide && (
              <select
                aria-label="窄屏预览参考宽度"
                className="editor-select"
                value={mobilePreviewWidth}
                onChange={(e) => setMobilePreviewWidth(Number(e.target.value) as 390 | 420)}
              >
                <option value={390}>390px</option>
                <option value={420}>420px</option>
              </select>
            )}

            {!preview && (
              <>
                <button
                  type="button"
                  className="btn"
                  aria-expanded={libraryOpen}
                  onClick={openLibrary}
                >
                  ＋ 组件库
                </button>
                <button
                  type="button"
                  className="btn"
                  aria-expanded={settingsOpen}
                  aria-controls="panel-settings"
                  onClick={openSettings}
                >
                  ⚙ 配置与区域
                </button>
              </>
            )}

            <button
              type="button"
              className="btn"
              onClick={() => setPreview(!preview)}
            >
              {preview ? '继续编辑' : '预览'}
            </button>
          </div>
        </div>
      )}

      {/* Desktop floating overlay panels */}
      {editControls && !compactViewport && libraryOpen && (
        <FloatingOverlay title="组件库" defaultSide="left" onClose={() => setLibraryOpen(false)}>
          <ComponentPanel catalog={catalog} onAddType={handleAdd} disabled={busy} />
        </FloatingOverlay>
      )}

      {editControls && !compactViewport && settingsOpen && (
        <FloatingOverlay
          title="面板设置"
          id="panel-settings"
          defaultSide="right"
          onClose={() => setSettingsOpen(false)}
        >
          {settingsContent}
        </FloatingOverlay>
      )}

      {/* Mobile & short-landscape single modal sheet */}
      <NativeModalDialog
        open={editControls && compactViewport && (libraryOpen || settingsOpen)}
        onClose={() => {
          setLibraryOpen(false);
          setSettingsOpen(false);
        }}
        className="editor-sheet-dialog"
        ariaLabelledBy={sheetTitleId}
      >
        <div className="editor-sheet-head">
          <h2 id={sheetTitleId}>{libraryOpen ? '组件库' : '面板设置'}</h2>
          <button
            type="button"
            autoFocus
            className="btn editor-sheet-close"
            onClick={() => {
              setLibraryOpen(false);
              setSettingsOpen(false);
            }}
          >
            完成
          </button>
        </div>
        <div className="editor-sheet-body">
          {libraryOpen ? (
            <ComponentPanel catalog={catalog} onAddType={handleAdd} disabled={busy} />
          ) : (
            settingsContent
          )}
        </div>
      </NativeModalDialog>

      {/* Cross-mode move confirmation dialog (auto-height -> grid) */}
      <NativeModalDialog
        open={Boolean(pendingMove)}
        onClose={cancelPendingMove}
        className="editor-modal-dialog"
        ariaLabelledBy={moveModalTitleId}
      >
        <div className="editor-modal-body">
          <h2 id={moveModalTitleId}>移入网格区域</h2>
          {pendingMove?.canSwitchToFixed ? (
            <p className="text-sm text-dim">
              组件 <strong>{pendingMove.id}</strong> 当前处于自然高度模式，固定网格区域要求明确高度。是否切换为固定高度并移入该区域？
            </p>
          ) : (
            <p className="text-sm text-dim">
              组件 <strong>{pendingMove?.id}</strong> 仅支持自然高度，无法放入固定网格区域。请选择下方的分列区域或新建分列区域：
            </p>
          )}
          {!pendingMove?.canSwitchToFixed && pendingMove && pendingMove.columnsOptions.length > 0 && (
            <div className="flex flex-wrap gap-2">
              {pendingMove.columnsOptions.map((opt) => (
                <button
                  key={`${opt.ri}:${opt.ci}`}
                  type="button"
                  className="btn text-xs"
                  onClick={() => {
                    const id = pendingMove.id;
                    cancelPendingMove();
                    editor.moveItem(id, opt.ri, opt.ci, 'auto');
                  }}
                >
                  移至 {opt.label}
                </button>
              ))}
            </div>
          )}
          <div className="editor-modal-actions">
            <button type="button" autoFocus className="btn" onClick={cancelPendingMove}>
              取消
            </button>
            {pendingMove?.canSwitchToFixed && (
              <button type="button" className="btn-primary" onClick={confirmMoveToGrid}>
                切换为固定高度并移入
              </button>
            )}
          </div>
        </div>
      </NativeModalDialog>
    </>
  );
}
