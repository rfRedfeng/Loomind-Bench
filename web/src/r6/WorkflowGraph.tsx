import { useEffect, useMemo, useState } from 'react';
import type { R6TaskCard, R6Workflow } from './api';
import WorkflowDiagram, { TaskCard } from './WorkflowDiagram';
import WorkflowInput from './WorkflowInput';
import { conditions, fromPreview, fromWorkflow, indexFlow, label, type Node, type Preview } from './workflowModel';
import './workflow.css';

const views = ['focus','full','list','mermaid'] as const;
type Mode = typeof views[number];

export default function WorkflowGraph({ workflow, selectedTaskId, onSelectTask, onModeChange, historical }: {
  historical?: boolean; workflow: R6Workflow; selectedTaskId: string; onSelectTask: (task: R6TaskCard) => void;
  onModeChange?: (mode: Mode) => void;
}) {
  const [mode, setMode] = useState<Mode>('focus');
  const [preview, setPreview] = useState<Preview>();
  const [version, setVersion] = useState(1);
  const [editing, setEditing] = useState(false);
  const [anchorId, setAnchor] = useState(selectedTaskId);
  const [history, setHistory] = useState<string[]>([]);
  const [pages, setPages] = useState([0, 0]);
  const [all, setAll] = useState(false);
  const [details, setDetails] = useState(false);
  const flow = useMemo(() => preview ? fromPreview(preview) : fromWorkflow(workflow), [preview, workflow]);
  const { nodes, layers, incoming, outgoing, first } = useMemo(() => indexFlow(flow), [flow]);
  const anchor = nodes.get(anchorId) || first;
  const revision = preview ? version : workflow.revision;
  const src = incoming.get(anchor?.id) || [], dst = outgoing.get(anchor?.id) || [];
  const runs = flow.nodes.filter(n => n.actor && (n.source?.active_run || ['working','claimed','unknown'].includes(n.state)));
  const conflicts = flow.nodes.filter(n => n.state === 'conflict');
  const links = useMemo(() => [
    ...flow.edges,
    ...flow.nodes.flatMap(n => {
      const holder = n.source?.preflight;
      const from = holder?.held_by_task;
      // A matching ID alone is not evidence that the resource owner is on this graph.
      if (n.state !== 'conflict' || !from || from === n.id || holder?.held_project !== workflow.project_slug || holder.held_workflow !== workflow.workflow_id) return [];
      const run = nodes.get(from)?.source?.active_run;
      return run && run.actor_label === holder.held_by ? [{from,to:n.id,conflict:true}] : [];
    }),
  ], [flow, nodes, workflow.project_slug, workflow.workflow_id]);

  useEffect(() => {
    if (!preview && selectedTaskId) {
      setAnchor(selectedTaskId);
      setPages([0,0]);
    }
  }, [selectedTaskId, preview]);
  useEffect(() => {
    if (anchor && anchor.id !== anchorId) {
      setAnchor(anchor.id);
      setPages([0,0]);
    }
  }, [anchorId, anchor]);
  function switchView(view: Mode) {
    setMode(view);
    onModeChange?.(view);
  }
  function choose(n: Node, locate = false, back = false) {
    if (n !== anchor && !back) setHistory(prev => [...prev.slice(-49), anchor.id]);
    setAnchor(n.id);
    setPages([0,0]);
    setDetails(n === anchor && !locate ? !details : false);
    if (historical) setDetails(true);
    if (!historical && n.source && !locate) onSelectTask(n.source);
  }
  const previous = history.filter(id => nodes.has(id));
  const focus = mode === 'focus';
  const pageSize = 3;
  const page = (index: number, count: number) => Math.min(pages[index], Math.max(0, Math.ceil(count/pageSize)-1));
  const visible = (index: number) => {
    const items = index ? dst : src;
    const offset = page(index, items.length) * pageSize;
    return items.slice(offset, offset + pageSize).map(e => nodes.get(index ? e.to : e.from)!);
  };
  function pager(index: number, count: number) {
    if (!focus || count <= pageSize) return null;
    const total = Math.ceil(count/pageSize);
    const current = page(index,count);
    return <button type="button" key={index} className="r6-btn" onClick={() => setPages(pages.map((p,i) => i === index ? (current+1)%total : p))}>
      {index ? '后续' : '前置'} {current+1}/{total} ›
    </button>;
  }
  const toolbar = <>
    <button type="button" className="r6-btn" disabled={!previous.length} aria-label="返回上个任务" onClick={() => {
      choose(nodes.get(previous[previous.length-1])!, true, true);
      setHistory(previous.slice(0,-1));
    }}>←</button>
    {pager(0,src.length)}{pager(1,dst.length)}
    {!focus && <button type="button" className="r6-btn" aria-pressed={all}
      onClick={() => setAll(!all)}>{all ? '仅看相关连线' : '显示全部连线'}</button>}
  </>;
  const tabNames = ['聚焦','整图 (' + flow.nodes.length + ')','列表','Mermaid'];
  return <div className="r6-workflow">
    <div className="flow-row">
      <div><strong>{flow.title}</strong> <span className="r6-muted">v{revision} · {nodes.size} 任务 · {flow.edges.length} 依赖</span></div>
      {!historical && <button type="button" className="r6-btn" onClick={() => setEditing(!editing)}>{editing ? '收起输入' : preview ? '统一输入 · 增量更新' : '统一输入'}</button>}
    </div>
    {preview && <div className="flow-simulation flow-row" role="status">
      <b>模拟预览 · 未写入项目</b>
      <span>{Object.keys(preview.incomplete_fields).length ? Object.keys(preview.incomplete_fields).length + ' 项待补执行条件' : '定义校验通过'}</span>
      <button type="button" className="r6-btn" onClick={() => {
        setPreview(undefined); setEditing(false); setAnchor(selectedTaskId); setHistory([]); setPages([0,0]); setDetails(false);
      }}>返回实际工作流</button>
    </div>}
    {editing && <WorkflowInput workflow={workflow} preview={preview} revision={revision} anchor={anchor}
      close={() => setEditing(false)} apply={(value, delta) => {
        setEditing(false); setPreview(value); setVersion(delta ? revision+1 : 1);
        if (!delta) {setAnchor(''); setHistory([]); setPages([0,0]); setDetails(false);}
        switchView('focus');
      }}/>}
    {!editing && anchor && <>
      <div className="flow-row mt-3">
        <div className="flex flex-wrap gap-1" role="tablist" aria-label="工作流视图模式">
          {views.map((v,i) => <button type="button" key={v} role="tab" aria-selected={v===mode}
            className={'r6-btn r6-btn-sm' + (v === mode ? ' primary' : '')} onClick={() => switchView(v)}>{tabNames[i]}</button>)}
        </div>
        <span className="r6-muted">{historical ? "历史定义 · 不含执行状态" : <>{runs.filter(n=>n.state==='working').length} 工作中 · {conflicts.length} 冲突</>}</span>
      </div>
      {mode === 'mermaid' ? <pre className="r6-code-box">{flow.mermaid}</pre>
        : mode === 'list' ? <div className="flow-list">
          {flow.nodes.map(n => <div key={n.id}>
            <TaskCard node={n} gates={incoming.get(n.id)!} selected={n===anchor} choose={() => choose(n)}/>
            {incoming.get(n.id)!.map(g => <div key={g.from} className="r6-muted">{g.from} · {conditions[g.requires]} · {g.outputs.join('、')}</div>)}
          </div>)}
        </div> : <>
          <WorkflowDiagram key={mode} nodes={flow.nodes} layers={focus ? [visible(0),[anchor],visible(1)] : layers}
            anchor={anchor} focus={focus} incoming={incoming} links={links} select={choose} toolbar={toolbar} all={all}/>
          <div className="r6-graph-hint">
            <span><b>{anchor.id} · {anchor.title}</b>　前置 {src.length} · 后续 {dst.length}</span>
            <div className="flex gap-3 flex-wrap">
              {!focus && <button type="button" className="r6-link-btn" onClick={() => switchView('focus')}>聚焦上下游</button>}
              <button type="button" className="r6-link-btn" onClick={() => setDetails(!details)}>{details ? '收起交接' : '要求与交接'}</button>
              {!historical && anchor.source && <button type="button" className="r6-link-btn" onClick={() => {
                onSelectTask(anchor.source!);
                requestAnimationFrame(() => document.getElementById('r6-task-detail')?.focus());
              }}>查看任务详情 ↑</button>}
            </div>
          </div>
          <div className="flow-legend r6-muted">
            <span data-tone="done"><i/>已验证或验收</span><span data-tone="live"><i/>工作中</span>
            <span data-tone="wait"><i/>等待</span><span data-tone="risk"><i/>需处理</span>
            <span>{focus ? '虚线为待满足依赖' : all ? '全部依赖' : '仅显示所选任务的依赖和冲突'}</span>
          </div>
        </>}
      {details && <div className="flow-info">
        <b>{anchor.id} · {anchor.title} · {label(anchor)}</b>
        <p>{anchor.acceptance || '尚未登记验收要求'}</p>
        {anchor.outputs?.length ? <p>预期产出 · {anchor.outputs.join('、')}</p> : null}
        {[...src,...dst].map(e => {
          const n = nodes.get(e.from === anchor.id ? e.to : e.from)!;
          return <button className="flow-row" key={n.id} type="button" onClick={() => {choose(n,true);switchView('focus');}}>
            <span>{e.from} → {e.to} · {n.title}</span>
            <span>需{conditions[e.requires]} {e.outputs.join('、')} · {e.met == null ? '待核对' : e.met ? '已满足' : '未满足'}</span>
            {!!e.missing?.length && <span>缺少 {e.missing.join('、')}</span>}
          </button>;
        })}
      </div>}
      {conflicts.map(n => <div key={n.id} className="r6-conflict-banner mt-2">
        <span><strong>{n.id} 写入已拦截</strong>　{n.notice || n.action}</span>
        <button type="button" className="r6-btn danger r6-btn-sm" onClick={() => {choose(n);switchView('focus');}}>处理冲突 →</button>
      </div>)}
      {!!runs.length && <div className="flow-workers">
        <b>执行记录 · {runs.length}</b>
        {runs.map(n => <button key={n.id} type="button" onClick={() => {choose(n,true);switchView('focus');}}>
          <span>{n.actor}</span><span>{n.id} · {n.title}</span><span>{n.action || '尚未回报动作'}</span>
          <span>{label(n)} · {n.duration}</span>
        </button>)}
      </div>}
    </>}
    {!editing && !anchor && <p className="r6-muted">此工作流还没有任务。</p>}
  </div>;
}
