import { useId, useLayoutEffect, useRef, useState } from 'react';
import WorkflowCanvas from './WorkflowCanvas';
import { label, tone, type Gate, type Node } from './workflowModel';
import { formatIso } from './time';

type Line = { d: string; related: boolean; color: string; dashed: boolean; conflict: boolean };
type Box = { left: number; right: number; y: number; height: number; layer: number };
type Link = Pick<Gate, 'from' | 'to' | 'met'> & { conflict?: boolean };

function route(stage: HTMLElement, links: Link[], anchor: string, focus: boolean) {
  const boxes = new Map<string, Box>();
  stage.querySelectorAll<HTMLElement>('.r6-dag-layer').forEach((col, layer) => {
    col.querySelectorAll<HTMLElement>('[data-task]').forEach(el => {
      const left = col.offsetLeft + el.offsetLeft;
      boxes.set(el.dataset.task!, {
        layer, left, right: left + el.offsetWidth, height: el.offsetHeight,
        y: col.offsetTop + el.offsetTop + el.offsetHeight / 2,
      });
    });
  });
  const paths: Line[] = [];
  const visible = links.filter(e => boxes.has(e.from) && boxes.has(e.to));
  const siblings = (id: string, side: 'from' | 'to') => visible
    .filter(e => e[side] === id && !e.conflict)
    .sort((a,b) => {
      const other = side === 'from' ? 'to' : 'from';
      return boxes.get(a[other])!.y - boxes.get(b[other])!.y;
    });
  for (const edge of visible) {
    const a = boxes.get(edge.from)!, b = boxes.get(edge.to)!;
    const related = edge.from === anchor || edge.to === anchor;
    const color = edge.conflict ? 'bad' : edge.met ? 'ok' : 'dim';
    let d: string;
    if (edge.conflict) {
      const x = a.left - 10, u = b.left - 10;
      d = 'M' + a.left + ' ' + a.y + ' H' + x + (a.layer === b.layer ? '' : ' V6 H' + u) + ' V' + b.y + ' H' + b.left;
    } else {
      const x = a.right + 1, u = b.left - 3, mid = (x+u)/2;
      const port = (box: Box, edges: Link[]) => !focus ? box.y :
        box.y + box.height * ((edges.indexOf(edge)+1)/(edges.length+1)-.5);
      const outgoing = siblings(edge.from, 'from'), incoming = siblings(edge.to, 'to');
      const y = port(a, outgoing), v = port(b, incoming);
      d = 'M' + x + ' ' + y;
      if (b.layer > a.layer + 1) {
        // Long links only turn in column gutters and travel outside all cards.
        const lane = stage.offsetHeight - (edge.to === anchor ? 9 : 17);
        d += ' H' + (x+11) + ' V' + lane + ' H' + (u-10) + ' V' + v + ' H' + u;
      } else if (!focus && (outgoing.length > 2 || incoming.length > 2)) {
        d += ' H' + mid + ' V' + v + ' H' + u;
      } else {
        d += ' C' + mid + ' ' + y + ' ' + mid + ' ' + v + ' ' + u + ' ' + v;
      }
    }
    paths.push({ d, related, color, conflict: !!edge.conflict, dashed: !!edge.conflict || !edge.met });
  }
  return paths.sort((a,b) => Number(a.related)-Number(b.related));
}

export function TaskCard({ node: n, gates, selected, compact, choose }: {
  node: Node; gates: Gate[]; selected: boolean; compact?: boolean; choose: () => void;
}) {
  const met = gates.filter(g => g.met).length;
  const unknown = gates.some(g => g.met == null);
  const missing = gates.filter(g => g.met === false);
  const text = [n.id, n.title, label(n), n.actor, n.action, n.duration].filter(Boolean).join(' · ');
  return <button type="button" data-task={n.id} data-canvas-node={n.id} data-tone={tone(n.state)}
    onClick={choose} aria-pressed={selected} aria-label={text} title={text}
    className={'flow-node ' + (compact ? 'flow-mini' : 'flow-card')}>
    {compact ? <>
      <i/><span className="flow-id">{n.id}</span><span className="flow-name">{n.title}</span>
    </> : <>
      <span className="flow-row"><b className="r6-mono">{n.id}</b><span className="flow-badge"><i/>{label(n)}</span></span>
      <strong>{n.title}</strong>
      {n.actor && <span className="flow-row"><b>{n.actor}</b><span>{n.duration}</span></span>}
      {n.action && <span className="flow-brief">{n.state === 'working' ? '' : '上次回报 · '}{n.action}</span>}
      {!!gates.length && <>
        <span className="flow-row"><span>已满足前置</span><b>{unknown ? '待核对' : met + ' / ' + gates.length}</b></span>
        {selected && !unknown && <progress value={met} max={gates.length}/>}
        {selected && !!missing.length && <span>等待 {missing.slice(0,3).map(e => e.from).join('、')}{missing.length > 3 && ' 等 ' + missing.length + ' 项'}</span>}
      </>}
      {n.notice && <span className="flow-brief">{n.notice}</span>}
      {n.due && <span>截止 {formatIso(n.due)}</span>}
      {selected && <span className="flow-more">要求与交接 ↗</span>}
    </>}
  </button>;
}

export default function WorkflowDiagram({ nodes, layers, anchor, incoming, select, focus, toolbar, links, all }: {
  nodes: Node[]; layers: Node[][]; anchor: Node; incoming: Map<string, Gate[]>;
  select: (node: Node, locate?: boolean) => void; focus: boolean; toolbar: React.ReactNode;
  links: Link[]; all: boolean;
}) {
  const ref = useRef<HTMLDivElement>(null);
  const marker = useId();
  const [paths, setPaths] = useState<Line[]>([]);
  useLayoutEffect(() => {
    const stage = ref.current!;
    const update = () => setPaths(route(stage, links, anchor.id, focus));
    update();
    const watcher = new ResizeObserver(update);
    watcher.observe(stage);
    stage.querySelectorAll('[data-task]').forEach(n => watcher.observe(n));
    return () => watcher.disconnect();
  }, [links, anchor, focus, layers]);
  const neighbors = new Set(links.filter(l => l.from === anchor.id || l.to === anchor.id).flatMap(l => [l.from, l.to]));
  const columns = layers.length;
  return <WorkflowCanvas nodes={nodes} reading={focus} toolbar={toolbar}
    onLocate={id => select(nodes.find(n => n.id === id)!, true)}>
    <div ref={ref} className={'r6-dag-stage flow-stage ' + (focus ? 'flow-local' : 'flow-map')}
      style={focus ? undefined : { width: 'max-content', ['--flow-cols' as string]: columns }}>
      <svg aria-hidden="true" className="r6-dag-svg">
        <defs>{['dim','ok'].map(c => <marker key={c} id={marker + c} markerWidth="6" markerHeight="6" refX="5" refY="3" orient="auto">
          <path d="M0 0 L6 3 L0 6Z" fill={'rgb(var(--c-' + c + '))'}/>
        </marker>)}</defs>
        {paths.map((p,i) => <path key={i} d={p.d} fill="none" stroke={'rgb(var(--c-' + p.color + '))'}
          strokeWidth={focus ? 1.8 : 1.4} strokeDasharray={p.dashed ? '5 4' : undefined}
          opacity={p.related || p.conflict ? 1 : all ? .4 : 0}
          markerEnd={p.conflict ? undefined : 'url(#' + marker + p.color + ')'}/>)}
      </svg>
      {layers.map((layer, i) => <div className="r6-dag-layer" key={i}>
        <div className="flow-layer-name">{focus ? ['直接前置','当前任务','直接后续'][i] : '第 ' + (i+1) + ' 层'}</div>
        {!layer.length && <span className="r6-muted text-center">无{!i ? '前置' : '后续'}任务</span>}
        {layer.map(n => <div key={n.id} className={!focus && !all && !neighbors.has(n.id) && n !== anchor ? 'flow-faded' : ''}>
          <TaskCard node={n} gates={incoming.get(n.id)!} compact={!focus} selected={n === anchor} choose={() => select(n)}/>
        </div>)}
      </div>)}
    </div>
  </WorkflowCanvas>;
}
