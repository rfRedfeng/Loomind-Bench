import { useEffect, useLayoutEffect, useMemo, useRef, useState } from 'react';
import type { R6TaskCard, R6Workflow } from './api';

const STATE_LABEL: Record<string, string> = {
  working: '执行中',
  unknown: '状态未知',
  waiting_dependency: '等待前置',
  conflict: '写入冲突',
  blocked_decision: '决策阻塞',
  submitted: '已提交',
  verified: '已验证',
  accepted: '已验收',
  returned: '退回返工',
  open: '待领取',
};

function shortTargetName(scope: string): string {
  const s = (scope || '').trim();
  if (!s) return '';
  const withoutNs = s.includes(':') ? s.split(':').slice(1).join(':') : s;
  const parts = withoutNs.split('/').filter(Boolean);
  return parts[parts.length - 1] || withoutNs;
}

function summarizeTask(task: R6TaskCard): string {
  if (task.ui_state === 'conflict') {
    const held = task.preflight.held_by_task || '占用者';
    const target = shortTargetName(task.preflight.scope || task.writes[0] || '');
    return target ? `与 ${held} 争抢 ${target}` : `与 ${held} 写入冲突`;
  }
  if (task.active_run) {
    const who = task.active_run.actor_label;
    const target = shortTargetName(task.writes[0] || '');
    if (task.active_run.liveness === 'unmonitored') return `${who} · 未启用心跳`;
    if (task.active_run.liveness === 'unknown') return `${who} · 状态待确认`;
    return target ? `${who} · 修改 ${target}` : who;
  }
  if (task.ui_state === 'waiting_dependency') {
    const from = task.preflight.from;
    const fromText = Array.isArray(from) ? from.join('、') : from;
    return fromText ? `等待 ${fromText} 交付` : '等待前置完成';
  }
  if (task.ui_state === 'blocked_decision') return '等待人工决策';
  if (task.ui_state === 'accepted') return '已验收完成';
  if (task.ui_state === 'verified') return '验证已通过';
  if (task.ui_state === 'submitted') return '待验证 / 验收';
  if (task.ui_state === 'returned') return '退回待返工';
  if (task.read_only) return '只读复核';
  return '可领取';
}

function dotClass(state: string) {
  if (state === 'working' || state === 'verified' || state === 'accepted') return 'r6-dot ok';
  if (state === 'conflict' || state === 'returned') return 'r6-dot bad';
  if (state === 'waiting_dependency' || state === 'blocked_decision' || state === 'paused') return 'r6-dot warn';
  return 'r6-dot unknown';
}

function nodeClass(state: string, selected: boolean) {
  const base = state === 'working' || state === 'verified' || state === 'accepted'
    ? 'r6-node is-working'
    : state === 'conflict' || state === 'returned'
      ? 'r6-node is-conflict'
      : state === 'waiting_dependency' || state === 'blocked_decision'
        ? 'r6-node is-waiting'
        : 'r6-node';
  return selected ? `${base} is-selected` : base;
}

function computeLayers(tasks: R6TaskCard[], edges: R6Workflow['edges']): R6TaskCard[][] {
  const ids = new Set(tasks.map(t => t.task_id));
  const indeg = new Map<string, number>();
  const children = new Map<string, string[]>();
  for (const t of tasks) {
    indeg.set(t.task_id, 0);
    children.set(t.task_id, []);
  }
  for (const e of edges) {
    if (!ids.has(e.from) || !ids.has(e.to)) continue;
    indeg.set(e.to, (indeg.get(e.to) || 0) + 1);
    children.get(e.from)?.push(e.to);
  }
  const layerOf = new Map<string, number>();
  const queue = tasks.filter(t => (indeg.get(t.task_id) || 0) === 0).map(t => t.task_id);
  for (const id of queue) layerOf.set(id, 0);
  let head = 0;
  while (head < queue.length) {
    const cur = queue[head++];
    const curL = layerOf.get(cur) || 0;
    for (const nxt of children.get(cur) || []) {
      const cand = curL + 1;
      if (cand > (layerOf.get(nxt) ?? -1)) layerOf.set(nxt, cand);
      indeg.set(nxt, (indeg.get(nxt) || 0) - 1);
      if ((indeg.get(nxt) || 0) <= 0) queue.push(nxt);
    }
  }
  const buckets = new Map<number, R6TaskCard[]>();
  for (const t of tasks) {
    const l = layerOf.get(t.task_id) ?? 0;
    const arr = buckets.get(l) || [];
    arr.push(t);
    buckets.set(l, arr);
  }
  return Array.from(buckets.entries())
    .sort((a, b) => a[0] - b[0])
    .map(([, arr]) => arr);
}

type SvgEdge = {
  key: string;
  x1: number;
  y1: number;
  x2: number;
  y2: number;
  conflict: boolean;
  label: string;
};

export default function WorkflowGraph({
  workflow,
  selectedTaskId,
  onSelectTask,
  onModeChange,
}: {
  workflow: R6Workflow;
  selectedTaskId: string;
  onSelectTask: (task: R6TaskCard) => void;
  onModeChange?: (mode: 'focus' | 'full' | 'list' | 'mermaid') => void;
}) {
  // Default to "focus" so the workflow is immediately legible (never overloaded!)
  const [mode, setMode] = useState<'focus' | 'full' | 'list' | 'mermaid'>(
    workflow.tasks.length <= 3 ? 'full' : 'focus'
  );
  const stageRef = useRef<HTMLDivElement>(null);
  const nodeRefs = useRef<Record<string, HTMLButtonElement | null>>({});
  const [svgEdges, setSvgEdges] = useState<SvgEdge[]>([]);

  const switchMode = (next: 'focus' | 'full' | 'list' | 'mermaid') => {
    setMode(next);
    onModeChange?.(next);
  };

  // Pick a smart default focus anchor: selected task -> conflicted pair holder -> first active -> first task
  const anchorTaskId = useMemo(() => {
    if (selectedTaskId && workflow.tasks.some(t => t.task_id === selectedTaskId)) return selectedTaskId;
    const conflictTask = workflow.tasks.find(
      t => !t.active_run && t.preflight.state === 'conflict' && t.preflight.held_by_task && t.preflight.held_by_task !== t.task_id
    );
    if (conflictTask?.preflight.held_by_task) return conflictTask.preflight.held_by_task;
    const active = workflow.tasks.find(t => t.active_run && t.active_run.liveness === 'live') || workflow.tasks.find(t => t.active_run);
    return active?.task_id || workflow.tasks[0]?.task_id || '';
  }, [selectedTaskId, workflow.tasks]);

  const visibleTasks = useMemo(() => {
    if (mode !== 'focus' || !anchorTaskId) return workflow.tasks;
    const keep = new Set<string>([anchorTaskId]);
    for (const e of workflow.edges) {
      if (e.from === anchorTaskId) keep.add(e.to);
      if (e.to === anchorTaskId) keep.add(e.from);
    }
    for (const t of workflow.tasks) {
      if (!t.active_run && t.preflight.state === 'conflict' && t.preflight.held_by_task && t.preflight.held_by_task !== t.task_id) {
        if (keep.has(t.preflight.held_by_task) || t.task_id === anchorTaskId) {
          keep.add(t.task_id);
          keep.add(t.preflight.held_by_task);
        }
      }
    }
    return workflow.tasks.filter(t => keep.has(t.task_id));
  }, [mode, anchorTaskId, workflow.tasks, workflow.edges]);

  const hiddenCount = Math.max(0, workflow.tasks.length - visibleTasks.length);
  const visibleIds = useMemo(() => new Set(visibleTasks.map(t => t.task_id)), [visibleTasks]);
  const layers = useMemo(() => computeLayers(visibleTasks, workflow.edges), [visibleTasks, workflow.edges]);

  const conflictPairs = useMemo(() => {
    const out: Array<{ from: string; to: string; scope: string; task: R6TaskCard }> = [];
    for (const t of visibleTasks) {
      if (
        !t.active_run &&
        t.preflight.state === 'conflict' &&
        t.preflight.held_by_task &&
        t.preflight.held_by_task !== t.task_id &&
        visibleIds.has(t.preflight.held_by_task)
      ) {
        out.push({ from: t.preflight.held_by_task, to: t.task_id, scope: t.preflight.scope || '', task: t });
      }
    }
    return out;
  }, [visibleTasks, visibleIds]);

  const measureEdges = () => {
    const stage = stageRef.current;
    if (!stage || (mode !== 'focus' && mode !== 'full')) {
      setSvgEdges([]);
      return;
    }
    const base = stage.getBoundingClientRect();
    const next: SvgEdge[] = [];
    for (const e of workflow.edges) {
      if (!visibleIds.has(e.from) || !visibleIds.has(e.to)) continue;
      const a = nodeRefs.current[e.from];
      const b = nodeRefs.current[e.to];
      if (!a || !b) continue;
      const ra = a.getBoundingClientRect();
      const rb = b.getBoundingClientRect();
      next.push({
        key: `${e.from}->${e.to}`,
        x1: ra.right - base.left,
        y1: ra.top + ra.height / 2 - base.top,
        x2: rb.left - base.left,
        y2: rb.top + rb.height / 2 - base.top,
        conflict: false,
        label: e.requires === 'accepted' ? '需验收' : '前置',
      });
    }
    for (const cp of conflictPairs) {
      const a = nodeRefs.current[cp.from];
      const b = nodeRefs.current[cp.to];
      if (!a || !b) continue;
      const ra = a.getBoundingClientRect();
      const rb = b.getBoundingClientRect();
      const sameCol = Math.abs(ra.left - rb.left) < 40;
      next.push({
        key: `conflict-${cp.from}-${cp.to}`,
        x1: sameCol ? ra.left + ra.width / 2 - base.left : ra.right - base.left,
        y1: sameCol ? ra.bottom - base.top : ra.top + ra.height / 2 - base.top,
        x2: sameCol ? rb.left + rb.width / 2 - base.left : rb.left - base.left,
        y2: sameCol ? rb.top - base.top : rb.top + rb.height / 2 - base.top,
        conflict: true,
        label: '写入冲突',
      });
    }
    setSvgEdges(next);
  };

  useLayoutEffect(() => {
    measureEdges();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [mode, visibleTasks, workflow.edges, conflictPairs.length]);

  useEffect(() => {
    const onResize = () => measureEdges();
    window.addEventListener('resize', onResize);
    return () => window.removeEventListener('resize', onResize);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [mode, visibleTasks]);

  // Strict 3-line minimal card — details appear ONLY in the drawer after clicking!
  const renderCard = (task: R6TaskCard) => {
    const isConflict = task.ui_state === 'conflict';
    const statusText = STATE_LABEL[task.ui_state] || task.ui_state;
    return (
      <button
        key={task.task_id}
        ref={el => { nodeRefs.current[task.task_id] = el; }}
        type="button"
        className={nodeClass(task.ui_state, selectedTaskId === task.task_id)}
        onClick={() => onSelectTask(task)}
        title="点击查看详情与 AI 交接"
      >
        <div className="r6-node-top">
          <span className="r6-mono font-semibold">{task.task_id}</span>
          <span className={`r6-node-state ${isConflict ? 'is-bad' : ''}`}>
            <span className={dotClass(task.ui_state)} aria-hidden="true" />
            {statusText}
          </span>
        </div>
        <div className="r6-node-title">{task.title}</div>
        <div className={`r6-node-sub ${isConflict ? 'is-bad' : ''}`}>{summarizeTask(task)}</div>
      </button>
    );
  };

  return (
    <div>
      <div className="flex flex-wrap items-center justify-between gap-2 mb-3">
        <div className="text-sm">
          <strong>{workflow.title || workflow.workflow_id}</strong>
          <span className="r6-muted ml-2">v{workflow.revision}</span>
        </div>
        <div className="flex flex-wrap items-center gap-1" role="tablist" aria-label="工作流视图模式">
          <button type="button" role="tab" aria-selected={mode === 'focus'} className={`r6-btn r6-btn-sm ${mode === 'focus' ? 'primary' : ''}`} onClick={() => switchMode('focus')}>
            聚焦
          </button>
          <button type="button" role="tab" aria-selected={mode === 'full'} className={`r6-btn r6-btn-sm ${mode === 'full' ? 'primary' : ''}`} onClick={() => switchMode('full')}>
            整图 ({workflow.tasks.length})
          </button>
          <button type="button" role="tab" aria-selected={mode === 'list'} className={`r6-btn r6-btn-sm ${mode === 'list' ? 'primary' : ''}`} onClick={() => switchMode('list')}>
            列表
          </button>
          <button type="button" role="tab" aria-selected={mode === 'mermaid'} className={`r6-btn r6-btn-sm ${mode === 'mermaid' ? 'primary' : ''}`} onClick={() => switchMode('mermaid')}>
            Mermaid
          </button>
        </div>
      </div>

      {mode === 'mermaid' ? (
        <pre className="r6-code-box">{workflow.mermaid}</pre>
      ) : mode === 'list' ? (
        <div className="flex flex-col gap-2">
          {workflow.tasks.map(task => renderCard(task))}
        </div>
      ) : (
        <div className="r6-dag-scroll">
          <div ref={stageRef} className={`r6-dag-stage ${mode === 'full' ? 'is-full' : 'is-focus'}`}>
            <svg className="r6-dag-svg" aria-hidden="true">
              <defs>
                <marker id="r6-arrow" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="6" markerHeight="6" orient="auto-start-reverse">
                  <path d="M 0 0 L 10 5 L 0 10 z" fill="rgb(var(--c-dim))" />
                </marker>
                <marker id="r6-arrow-bad" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="6" markerHeight="6" orient="auto-start-reverse">
                  <path d="M 0 0 L 10 5 L 0 10 z" fill="rgb(var(--c-bad))" />
                </marker>
              </defs>
              {svgEdges.map(edge => {
                const mx = (edge.x1 + edge.x2) / 2;
                const my = (edge.y1 + edge.y2) / 2;
                const isVert = edge.conflict && Math.abs(edge.x1 - edge.x2) < 16;
                const d = isVert
                  ? `M ${edge.x1} ${edge.y1} L ${edge.x2} ${edge.y2}`
                  : `M ${edge.x1} ${edge.y1} C ${mx} ${edge.y1}, ${mx} ${edge.y2}, ${edge.x2} ${edge.y2}`;
                return (
                  <g key={edge.key}>
                    <path
                      d={d}
                      fill="none"
                      stroke={edge.conflict ? 'rgb(var(--c-bad))' : 'rgb(var(--c-dim) / 0.55)'}
                      strokeWidth={edge.conflict ? 1.8 : 1.5}
                      strokeDasharray={edge.conflict ? '5 4' : undefined}
                      markerEnd={edge.conflict ? 'url(#r6-arrow-bad)' : 'url(#r6-arrow)'}
                    />
                    <rect
                      x={mx - 18}
                      y={my - 9}
                      width={edge.conflict ? 52 : 36}
                      height={18}
                      rx={6}
                      fill="rgb(var(--c-panel))"
                    />
                    <text
                      x={mx + (edge.conflict ? 8 : 0)}
                      y={my + 4}
                      textAnchor="middle"
                      fontSize="11"
                      fill={edge.conflict ? 'rgb(var(--c-bad))' : 'rgb(var(--c-dim))'}
                    >
                      {edge.conflict ? '⚠ 冲突' : edge.label}
                    </text>
                  </g>
                );
              })}
            </svg>
            {layers.map((layer, idx) => (
              <div key={idx} className="r6-dag-layer">
                {layer.map(task => renderCard(task))}
              </div>
            ))}
          </div>
        </div>
      )}

      {mode === 'focus' && hiddenCount > 0 && (
        <div className="r6-graph-hint">
          <span>当前只展示与 <strong>{anchorTaskId}</strong> 直接相关的上下游和冲突，另有 {hiddenCount} 项已折叠。</span>
          <button type="button" className="r6-link-btn" onClick={() => switchMode('full')}>
            查看整图 →
          </button>
        </div>
      )}

      {conflictPairs.length > 0 && (
        <div className="flex flex-col gap-2 mt-3">
          {conflictPairs.map(cp => (
            <div key={`banner-${cp.from}-${cp.to}`} className="r6-conflict-banner">
              <span>
                <strong style={{ color: 'rgb(var(--c-bad))' }}>与 {cp.from} 写入同一文件：</strong>
                {cp.to} 和 {cp.from} 都要改 <span className="r6-mono">{shortTargetName(cp.scope)}</span>，已拦截 {cp.to}。
              </span>
              <button type="button" className="r6-btn danger r6-btn-sm" onClick={() => onSelectTask(cp.task)}>
                处理冲突 →
              </button>
            </div>
          ))}
        </div>
      )}
    </div>
  );
}
