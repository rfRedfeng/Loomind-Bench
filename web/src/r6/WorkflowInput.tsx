import { useEffect, useState } from 'react';
import { r6Api, type R6Workflow } from './api';
import type { Activity, Node, Preview } from './workflowModel';

const examples = import.meta.env.VITE_WORKFLOW_EXAMPLES === "true";
const minimal = {
  title: '月刊交付',
  tasks: [{id:'A',title:'完成初稿'}, {id:'B',title:'绘制封面'}, {id:'C',title:'合并排版'}, {id:'D',title:'发给读者'}],
  edges: [{from:'A',to:'C'}, {from:'B',to:'C'}, {from:'C',to:'D'}],
  activity: [{task:'A',state:'verified'}, {task:'B',state:'running',by:'Claude',action:'调整封面留白',minutes:9}],
};

// Fixtures are only built on request in the read-only editor.
function sample(dense: boolean) {
  const areas = (dense ? '街巷 河岸 车站 老城 山林 工厂 桥梁 青年 夜市 校园 港口 家庭' :
    '连接 预览 调色 刷新 排版 固件 电源 引导').split(' ');
  const steps = (dense ? '选题 征集 初筛 策展 复审 布展 开幕 归档' : '需求 设计 原型 开发 联调 交付').split(' ');
  const agents = ['Codex','Claude','Gemini','林夏','Cursor','Atlas','Nova','安然'];
  const key = (i: number, j: number) => String.fromCharCode(65+i) + String(1+j%areas.length).padStart(2,'0');
  const tasks: {id:string;title:string;outputs:string[];writes:string[];acceptance:string}[] = [];
  const edges: {from:string;to:string;outputs:string[]}[] = [];
  const activity: Activity[] = [];
  steps.forEach((step,i) => areas.forEach((area,j) => {
    const id = key(i,j), title = area + ' · ' + step;
    tasks.push({id,title,outputs:['记录'],writes:['doc:sample/' + id],acceptance:title + '记录通过复核'});
    if (i) {
      const parents = [key(i-1,j),key(i-1,j+1)];
      if (dense) {
        parents.push(key(i-1,j+4));
        if (i>1 && j%3===0) parents.push(key(i-2,j+7));
      }
      const fromIds = dense && i===4 && j===0 ? areas.map((_,p) => key(i-1,p)) : parents;
      fromIds.forEach(from => edges.push({from,to:id,outputs:['记录']}));
    }
    if (i<3 || (i===3 && j===areas.length-2)) activity.push({task:id,state:'verified',outputs:['记录']});
    else if (i===3 && j<(dense?8:4)) activity.push({task:id,state:'running',by:agents[j],kind:j===3?'human':'agent',
      action: dense ? '核对'+area+'主题的参展授权' : '复查'+area+'模块的异常处理', minutes: 45-j*5});
    else if (i===3 && j===areas.length-1) activity.push({task:id,state:'review',action:'人工调整，待复核'});
  }));
  return { title: dense ? '城市影展 · 联合策展' : '双屏交付', tasks, edges, activity };
}

function format(obj: Record<string, unknown>) {
  const lines = Object.entries(obj).map(([k,v]) => {
    const text = Array.isArray(v) && v.length
      ? '[\n    ' + v.map(item => JSON.stringify(item)).join(',\n    ') + '\n  ]' : JSON.stringify(v);
    return '  ' + JSON.stringify(k) + ': ' + text;
  });
  return '{\n' + lines.join(',\n') + '\n}';
}

type Result = Preview | {ok:false; message:string; errors?:{message:string}[]};
export default function WorkflowInput({ workflow, preview, revision, anchor, apply, close }: {
  workflow: R6Workflow; preview?: Preview; revision: number; anchor?: Node;
  apply: (result: Preview, delta: boolean) => void; close: () => void;
}) {
  const [kind, setKind] = useState(preview ? 'add' : examples ? 'minimal' : 'current');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [drafts, setDrafts] = useState<Record<string,string>>({});
  const [base] = useState(revision);
  const [selected] = useState(anchor);
  const graph = preview?.graph;
  const delta = ['action','handoff','add'].includes(kind);
  const active = graph?.activity?.find(a => a.state === 'running' && graph.edges.some(e => e.to === selected?.id && e.from === a.task))
    || graph?.activity?.find(a => a.state === 'running');
  const target = graph?.tasks.find(t => t.id === active?.task);
  const [seed] = useState(() => {
    let num = 1;
    while (graph?.tasks.some(t => t.id === 'N' + num)) num++;
    return 'N' + num;
  });
  function example() {
    if (kind === 'minimal') return format(minimal);
    if (kind === 'parallel' || kind === 'dense') return format(sample(kind === 'dense'));
    if (kind === 'current') return graph ? format(graph) : '';
    const changes = kind === 'add'
      ? [{op:'add_task',id:seed,title:'复查交付材料'}, {op:'add_edge',from:selected?.id,to:seed,requires:'verified'}]
      : kind === 'action'
      ? [{op:'activity',task:active?.task,minutes:(active?.minutes || 0)+5,action:'复核交接材料'}]
      : [{op:'activity',task:active?.task,state:'verified',by:active?.by,kind:active?.kind,outputs:target?.outputs || []}];
    return format({expected_revision:base, changes});
  }
  const value = drafts[kind] ?? example();
  async function switchKind(next: string) {
    setError('');
    if (next === 'current' && !graph && drafts.current == null) {
      setBusy(true);
      try {
        const result = await r6Api.workflowInput(workflow.project_slug, workflow.workflow_id, base);
        setDrafts(prev => ({...prev, current:format(result.graph)}));
      } catch(e) { setError(String(e)); return; }
      finally {setBusy(false);}
    }
    setKind(next);
  }
  useEffect(() => { if (kind === 'current' && !preview) void switchKind('current'); }, []);
  async function submit() {
    setError('');
    setBusy(true);
    try {
      if (base !== revision) throw Error('基础版本已变化，请重新打开统一输入');
      const input = JSON.parse(value);
      if (!input || typeof input !== 'object' || Array.isArray(input)) throw Error('需要 JSON 对象');
      if (delta && input.expected_revision !== revision) throw Error('版本不符，当前为 v' + revision);
      if (delta && (!Array.isArray(input.changes) || !input.changes.length)) throw Error('需要非空 changes 数组');
      const result = await r6Api.previewWorkflow<Result>(workflow.project_slug, delta ? graph : input, delta ? input.changes : undefined);
      if (!result.ok) throw Error(result.errors?.map(e => e.message).join('、') || result.message);
      apply(result, delta);
    } catch(e) {setError(e instanceof Error ? e.message : String(e));}
    finally {setBusy(false);}
  }
  return <div className="flow-editor">
    <div className="flow-row">
      <strong>统一输入 · {delta ? '增量更新' : '完整登记'}</strong>
      <select disabled={busy} aria-label="输入示例" value={kind} onChange={e => switchKind(e.target.value)}>
        {examples && <><option value="minimal">最小示例 · 4 任务</option>
        <option value="parallel">双屏交付 · 48 任务</option>
        <option value="dense">联合策展 · 96 任务</option></>}
        <option value="current">{preview ? '当前预览' : '当前项目定义'}</option>
        {preview && <option value="add">增量 · 新增后续任务</option>}
        {examples && active && <option value="action">增量 · 更新当前动作</option>}
        {examples && active && <option value="handoff">增量 · 模拟交接</option>}
      </select>
      <button className="r6-btn" type="button" onClick={close}>取消</button>
    </div>
    <textarea spellCheck={false} aria-label="工作流 JSON" value={value} onChange={e => setDrafts({...drafts,[kind]:e.target.value})}/>
    {error && <p role="alert" className="flow-error">{error}</p>}
    <div className="flow-row">
      <span className="r6-muted">{new TextEncoder().encode(value).length} B · 仅校验和预览，不发布或领取</span>
      <button type="button" disabled={busy} className="r6-btn primary" onClick={submit}>应用到预览</button>
    </div>
  </div>;
}
