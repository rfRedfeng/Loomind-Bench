import type { R6Edge, R6TaskCard, R6Workflow } from './api';

export type Gate = R6Edge & { met?: boolean; missing?: string[] };
export type Activity = {
  task: string; state: string; by?: string; kind?: 'agent' | 'human';
  minutes?: number; action?: string; outputs?: string[];
};
export type Graph = {
  title: string; tasks: { id: string; title: string; acceptance?: string; due?: string; outputs?: string[] }[];
  edges: R6Edge[]; activity?: Activity[];
};
export type Preview = {
  ok: true; graph: Graph; gates: Gate[]; mermaid: string; incomplete_fields: Record<string, string[]>;
};
export type Node = {
  id: string; title: string; state: string; acceptance?: string; due?: string; outputs?: string[];
  actor?: string; action?: string; duration?: string; notice?: string; source?: R6TaskCard;
};
export type Flow = { title: string; nodes: Node[]; edges: Gate[]; mermaid: string };
export const conditions: Record<string, string> = { verified: '验证', accepted: '验收', submitted: '提交' };
const labels: Record<string, string> = {
  definition: '版本定义', working: '工作中', claimed: '已领取', unknown: '状态未知', waiting_dependency: '等待前置',
  project_claimed: '项目独占', blocked_decision: '决策阻塞', conflict: '写入冲突', review: '待复核', submitted: '已提交',
  verified: '已验证', accepted: '已验收', returned: '退回返工', open: '待领取', ready: '前置满足',
  needs_scope: '缺少范围', paused: '已暂停', waiting_human: '等待人工', offline: '离线', pending: '未开始',
};
export const label = (n: Node) => labels[n.state] || n.state;
export function tone(state: string) {
  if (['verified', 'accepted'].includes(state)) return 'done';
  if (state === 'working') return 'live';
  if (['conflict', 'review', 'returned'].includes(state)) return 'risk';
  if (['waiting_dependency', 'waiting_human', 'blocked_decision'].includes(state)) return 'wait';
  return 'idle';
}

function liveNode(t: R6TaskCard): Node {
  const run = t.active_run;
  let state = t.ui_state;
  if (state === 'submitted' && t.state_reason === 'verified') state = 'verified';
  if (run && ['paused', 'waiting_human', 'waiting_dependency', 'offline'].includes(run.status)) state = run.status;
  if (t.needs_recheck || run?.input_changed) state = 'review';
  const conflict = state === 'conflict' && !run;
  return {
    id: t.task_id, title: t.title, acceptance: t.acceptance, due: t.due, outputs: t.outputs,
    state, source: t, actor: run?.actor_label, action: run?.current_action,
    duration: run ? (state === 'claimed' ? '尚未开工' : run.timing.active_display) : undefined,
    notice: conflict ? [t.preflight.held_by_task || t.preflight.held_by, '占用', t.preflight.scope].filter(Boolean).join(' ')
      : t.recheck_reason || run?.input_changed_reason || (t.preflight.missing?.length ? '缺少 · ' + t.preflight.missing.join('、') : ''),
  };
}

export function fromWorkflow(w: R6Workflow): Flow {
  const tasks = new Map(w.tasks.map(t => [t.task_id, t]));
  return {
    title: w.title || w.workflow_id, nodes: w.tasks.map(liveNode), mermaid: w.mermaid,
    edges: w.edges.map(e => {
      const gate = tasks.get(e.to)?.preflight.prerequisites?.find(g => g.from === e.from);
      return { ...e, met: gate?.met, missing: gate?.missing };
    }),
  };
}

export function fromPreview(p: Preview): Flow {
  const records = new Map(p.graph.activity?.map(a => [a.task, a]));
  return {
    title: p.graph.title || '未命名工作流', edges: p.gates, mermaid: p.mermaid,
    nodes: p.graph.tasks.map(t => {
      const activity = records.get(t.id);
      const incoming = p.gates.filter(g => g.to === t.id);
      const state = activity?.state || (incoming.some(e => !e.met) ? 'waiting_dependency' : incoming.length ? 'ready' : 'pending');
      return {
        ...t, state: state === 'running' ? 'working' : state,
        actor: activity?.by && activity.by + (activity.kind === 'human' ? ' · 人工' : ''),
        action: activity?.action, duration: activity?.minutes != null ? activity.minutes + ' 分钟' : undefined,
      };
    }),
  };
}

export function indexFlow(flow: Flow) {
  const nodes = new Map(flow.nodes.map(n => [n.id, n]));
  const incoming = new Map(flow.nodes.map(n => [n.id, [] as Gate[]]));
  const outgoing = new Map(flow.nodes.map(n => [n.id, [] as Gate[]]));
  for (const e of flow.edges) {
    if (!nodes.has(e.from) || !nodes.has(e.to)) throw Error('依赖引用不存在的任务');
    incoming.get(e.to)!.push(e);
    outgoing.get(e.from)!.push(e);
  }
  // A layer is a traversal depth. It is never a claim or concurrency grant.
  const left = new Map(flow.nodes.map(n => [n.id, incoming.get(n.id)!.length]));
  const layers: Node[][] = [];
  const order = new Map(flow.nodes.map((n,i) => [n.id, i]));
  let row = flow.nodes.filter(n => !left.get(n.id));
  while (row.length) {
    layers.push(row);
    const next: Node[] = [];
    for (const n of row) for (const { to } of outgoing.get(n.id)!) {
      const remaining = left.get(to)! - 1;
      left.set(to, remaining);
      if (remaining === 0) next.push(nodes.get(to)!);
    }
    row = next.sort((a,b) => order.get(a.id)! - order.get(b.id)!);
  }
  if (layers.flat().length !== flow.nodes.length) throw Error('存在循环依赖');
  const score = (n: Node) => {
    const src = incoming.get(n.id)!;
    return src.filter(e => nodes.get(e.from)?.state === 'working').length * 20
      + src.length * 2 + Math.min(4, outgoing.get(n.id)!.length) + Number(n.state === 'working');
  };
  const first = [...flow.nodes].sort((a,b) => score(b) - score(a))[0];
  return { nodes, incoming, outgoing, layers, first };
}
