import { useLayoutEffect, useRef, useState, type PointerEvent, type ReactNode } from 'react';

type Point = { x: number; y: number };
type View = Point & { scale: number };
type Bounds = { width: number; height: number; graphWidth: number; graphHeight: number };
const clamp = (n: number, min: number, max: number) => Math.max(min, Math.min(n, max));
const center = (b: Bounds) => ({ x: b.width / 2, y: b.height / 2 });
const fitScale = (b: Bounds) => Math.min(1, (b.width - 12) / b.graphWidth, (b.height - 12) / b.graphHeight);

function fit(b: Bounds): View {
  const scale = fitScale(b);
  return { scale, x: (b.width - b.graphWidth * scale) / 2, y: (b.height - b.graphHeight * scale) / 2 };
}

// Leave some of the diagram in reach, even after a fast fling or resize.
function constrain(view: View, b: Bounds): View {
  const axis = (offset: number, size: number, content: number) => {
    const visible = Math.min(size / 3, content * view.scale / 2, 96);
    return clamp(offset, visible - content * view.scale, size - visible);
  };
  return { scale: view.scale, x: axis(view.x, b.width, b.graphWidth), y: axis(view.y, b.height, b.graphHeight) };
}

function zoom(view: View, b: Bounds, target: number, at = center(b), to = at): View {
  const scale = clamp(target, Math.min(.2, fitScale(b)), 2.5);
  return constrain({
    x: to.x - (at.x - view.x) * scale / view.scale,
    y: to.y - (at.y - view.y) * scale / view.scale,
    scale,
  }, b);
}

function gesture(points: Map<number, Point>) {
  const [a, b = a] = points.values();
  return { x: (a.x + b.x) / 2, y: (a.y + b.y) / 2, span: Math.hypot(a.x - b.x, a.y - b.y) };
}

export default function WorkflowCanvas({ nodes, children, kind = '任务', onLocate, reading, toolbar }: {
  nodes: { id: string; title: string }[];
  children: ReactNode;
  kind?: '任务' | '组件' | '节点';
  onLocate?: (id: string) => void;
  reading?: boolean;
  toolbar?: ReactNode;
}) {
  const viewport = useRef<HTMLDivElement>(null);
  const [bounds, setBounds] = useState<Bounds>({ width: 13, height: 13, graphWidth: 1, graphHeight: 1 });
  // null tracks fit on resizes and live changes. Preserve an inspected area on status refresh.
  const [manual, setManual] = useState<View | null>(null);
  const view = manual || fit(bounds);
  const pointers = useRef(new Map<number, Point>());
  const moved = useRef(false);
  const [dragging, setDragging] = useState(false);

  useLayoutEffect(() => {
    const el = viewport.current!;
    const stage = el.querySelector<HTMLElement>('.r6-dag-stage')!;
    const measure = () => {
      const b = { width: el.clientWidth, height: el.clientHeight, graphWidth: stage.offsetWidth, graphHeight: stage.offsetHeight };
      if (b.width <= 12 || b.height <= 12 || !b.graphWidth || !b.graphHeight) return;
      // Leave room for inspecting nearby branches when zoomed in.
      const scaledHeight = b.graphHeight * Math.min(1, (b.width - 12) / b.graphWidth);
      el.style.setProperty('--diagram-height', Math.min(b.graphHeight + 14, scaledHeight + 120) + 'px');
      setBounds(b);
      setManual(prev => prev && constrain(prev, b));
    };
    measure();
    const observer = new ResizeObserver(measure);
    observer.observe(el);
    observer.observe(stage);
    return () => observer.disconnect();
  }, []);

  useLayoutEffect(() => {
    const el = viewport.current!;
    const wheel = (event: WheelEvent) => {
      // Keep normal document scrolling until the canvas is activated.
      if (!event.ctrlKey && !el.contains(document.activeElement)) return;
      event.preventDefault();
      const rect = el.getBoundingClientRect();
      const at = { x: event.clientX - rect.left, y: event.clientY - rect.top };
      const delta = event.deltaY * (event.deltaMode === 1 ? 16 : event.deltaMode === 2 ? bounds.height : 1);
      const factor = Math.exp(clamp(-delta * .002, -.45, .45));
      setManual(prev => {
        const current = prev || fit(bounds);
        return zoom(current, bounds, current.scale * factor, at);
      });
    };
    el.addEventListener('wheel', wheel, { passive: false });
    return () => el.removeEventListener('wheel', wheel);
  }, [bounds]);

  function locate(node: HTMLElement) {
    const frame = viewport.current!.getBoundingClientRect();
    const card = node.getBoundingClientRect();
    const at = { x: card.left + card.width / 2 - frame.left, y: card.top + card.height / 2 - frame.top };
    setManual(zoom(view, bounds, Math.min(1, (bounds.width - 16) / node.offsetWidth), at, center(bounds)));
  }

  function point(e: PointerEvent<HTMLDivElement>) {
    const rect = e.currentTarget.getBoundingClientRect();
    return { x: e.clientX - rect.left, y: e.clientY - rect.top };
  }

  function move(e: PointerEvent<HTMLDivElement>) {
    const active = pointers.current;
    const prior = active.get(e.pointerId);
    if (!prior) return;
    const next = point(e);
    if (!moved.current && Math.hypot(next.x - prior.x, next.y - prior.y) < 4) return;
    moved.current = true;
    setDragging(true);
    const before = gesture(active);
    active.set(e.pointerId, next);
    const after = gesture(active);
    const factor = before.span > 1 ? after.span / before.span : 1;
    setManual(prev => {
      const current = prev || fit(bounds);
      return zoom(current, bounds, current.scale * factor, before, after);
    });
  }

  const zoomBy = (factor: number) => setManual(zoom(view, bounds, view.scale * factor));
  const percent = Math.max(1, Math.round(view.scale * 100));
  return (
    <div className={'r6-canvas' + (reading ? ' flow-reading' : '')}>
      <div className="r6-canvas-controls">
        {toolbar}
        <div className="flex items-center gap-1">
          <button type="button" className="r6-btn" aria-label="缩小" onClick={() => zoomBy(.8)}>−</button>
          <button type="button" className="r6-btn r6-scale" title="恢复 100%" aria-label="恢复 100%" onClick={() => setManual(zoom(view, bounds, 1))}>{percent}%</button>
          <button type="button" className="r6-btn" aria-label="放大" onClick={() => zoomBy(1.25)}>+</button>
          <button type="button" className="r6-btn" onClick={() => setManual(null)}>适应画布</button>
        </div>
        <select aria-label={`定位${kind}`} value="" onChange={e => {
          const index = e.target.value;
          if (!index) return;
          const id = nodes[Number(index)].id;
          const node = Array.from(viewport.current!.querySelectorAll<HTMLElement>('[data-canvas-node]'))
            .find(el => el.dataset.canvasNode === id);
          onLocate?.(id);
          if (node && !reading) locate(node);
          else setManual(null);
        }}>
          <option value="">定位{kind}</option>
          {nodes.map((node, i) => <option value={i} key={node.id}>{node.id} · {node.title}</option>)}
        </select>
        <span className="r6-muted">点击后滚轮缩放 · 拖动平移 · 双指缩放</span>
      </div>
      <div className={'r6-viewport' + (dragging ? ' dragging' : '')} ref={viewport}
        role="region" tabIndex={0} aria-label={`${kind === '任务' ? '工作流' : '项目架构'}画布，方向键平移，加减键缩放，0 适应画布`}
        onPointerDown={e => {
          const active = pointers.current;
          if (e.button !== 0 || active.size >= 2) return;
          moved.current = active.size > 0;
          active.set(e.pointerId, point(e));
          const handle = (e.target as Element).closest<HTMLElement>('button,[data-canvas-node]') || e.currentTarget;
          handle.setPointerCapture(e.pointerId);
          if (handle === e.currentTarget) handle.focus({ preventScroll: true });
        }}
        onPointerMove={move}
        onLostPointerCapture={e => {
          pointers.current.delete(e.pointerId);
          if (!pointers.current.size) setDragging(false);
        }}
        onClickCapture={e => {
          if (moved.current && e.detail > 0) {
            e.stopPropagation();
            e.preventDefault();
          }
        }}
        onFocus={e => {
          const node = e.target;
          if (node.matches('[data-canvas-node]:focus-visible') && !pointers.current.size) locate(node);
        }}
        onKeyDown={e => {
          if (e.ctrlKey || e.metaKey || e.altKey) return;
          const step = 48;
          const pan = (x: number, y: number) => setManual(constrain({ ...view, x: view.x + x, y: view.y + y }, bounds));
          switch (e.key) {
            case '+': case '=': zoomBy(1.25); break;
            case '-': zoomBy(.8); break;
            case '0': setManual(null); break;
            case 'ArrowLeft': pan(step, 0); break;
            case 'ArrowRight': pan(-step, 0); break;
            case 'ArrowUp': pan(0, step); break;
            case 'ArrowDown': pan(0, -step); break;
            case 'Escape': e.currentTarget.blur(); break;
            default: return;
          }
          e.preventDefault();
        }}
      >
        <div className={'r6-canvas-content' + (view.scale < .36 ? ' is-overview' : view.scale < .68 ? ' is-overview with-titles' : '')}
          data-density={view.scale < .68 ? 'marks' : view.scale >= 1.6 ? 'titles' : 'ids'}
          style={{ transform: `translate(${view.x}px, ${view.y}px) scale(${view.scale})`,
            ['--flow-font' as string]: Math.min(17, Math.max(6, 13 / view.scale)) + 'px' }}>
          {children}
        </div>
      </div>
    </div>
  );
}
