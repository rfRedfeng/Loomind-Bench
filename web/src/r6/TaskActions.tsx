import { useState } from 'react';
import { request } from '../api';
import { useApi } from '../hooks/useApi';
import { DateTimeFields } from '../r8/ProjectControls';
import { r6Api, type R6TaskDetail } from './api';
import { TimeTag } from './time';

const post = (url: string, data: unknown) => request(url, {
  method: 'POST', headers: { 'X-Loomind-CSRF': '1' }, body: JSON.stringify(data),
});

function uniqueId() {
  return Array.from(crypto.getRandomValues(new Uint8Array(16)), b => b.toString(16).padStart(2,'0')).join('');
}

function browserId() {
  const key = 'loomind.task.instance';
  const id = sessionStorage.getItem(key) || 'web-' + uniqueId();
  sessionStorage.setItem(key, id);
  return id;
}

function TaskDue({detail:d,reload}:{detail:R6TaskDetail;reload:()=>void}) {
  const [due,setDue]=useState(d.task.due||'');
  const [open,setOpen]=useState(false);
  const [busy,setBusy]=useState(false);
  const [error,setError]=useState('');
  async function save(){
    setBusy(true);setError('');
    try {
      await r6Api.patchWorkflow(d.project_slug,d.workflow_id,{expected_revision:d.workflow_revision,
        changes:[{op:'update_task',id:d.task.task_id,set:{due}}],auto_approve:true,review_note:'调整任务截止时间',request_id:uniqueId()});
      setOpen(false); reload();
    } catch(e) {setError(e instanceof Error?e.message:'修改失败');}
    finally {setBusy(false);}
  }
  if(!open) return <div><button type="button" className="r6-btn" onClick={()=>setOpen(true)}>调整任务截止时间</button></div>;
  return <div>
    <DateTimeFields id="task-due" label="任务截止（北京时间）" value={due} onChange={setDue} disabled={busy}/>
    <p className="r6-muted">保存将发布工作流新版本，受影响的任务可能需要复核。</p>
    <button className="r6-btn primary" disabled={busy||due===(d.task.due||'')} onClick={save}>确认修改截止时间</button>
    <button className="r6-btn" disabled={busy} onClick={()=>{setDue(d.task.due||'');setError('');setOpen(false);}}>取消</button>
    {error && <p role="alert">{error}</p>}
  </div>;
}

export default function TaskActions({ detail: d, reload }: { detail: R6TaskDetail; reload: () => void }) {
  const [eta,setEta]=useState('');
  const [instance] = useState(browserId);
  const [mode, setMode] = useState('');
  const [text, setText] = useState('');
  const [next, setNext] = useState('');
  const [impact, setImpact] = useState('info');
  const [outputs, setOutputs] = useState<Record<string,string>>({});
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const run = d.runs.find(r => !r.ended_at && r.timing.lease_remaining_seconds > 0);
  const mine = run && run.instance_id === instance && run.principal_id === d.viewer_id;
  const review = !!(d.preflight.change_seq || run?.input_changed);
  const choices: Record<string,string> = {};
  if (!run && !review && d.preflight.state === 'ready' && !['submitted','verified','accepted'].includes(d.task.status)) choices.claim = '我来领取';
  if (mine && !review) {
    choices.progress = run.status === 'paused' ? '恢复工作' : '更新动作';
    if (run.status === 'working') choices.pause = '暂停';
    choices.submit = '提交成果';
  }
  if (mine) choices.release = '归还任务';
  if (review && (mine || !run)) choices.recheck = '复核依据';
  if (!review && run && !mine && d.can_approve) choices.takeover = '接手任务';
  choices.record_change = '登记修改';
  const active = choices[mode] ? mode : '';
  const events = d.events.filter(e => ['record_change','recheck','takeover'].includes(e.kind));
  const hints: Record<string,string> = {
    claim:'准备做什么', progress:'现在正在做什么', submit:'交付说明与核验情况', pause:'暂停原因',
    release:'交接说明或未完成事项', takeover:'接手原因，确认后原执行者将失去写入权',
    record_change:'实际修改了什么，影响哪些输入', recheck:'已核对哪些变化，接下来依据什么继续',
  };
  async function perform() {
    setBusy(true);
    setError('');
    const action = ({ takeover:'claim', pause:'progress', record_change:'change', recheck:'change' } as Record<string,string>)[active] || active;
    try {
      await post('/api/v1/r6/tasks/' + encodeURIComponent(d.project_slug) + '/' + encodeURIComponent(d.task.task_id) + '/' + action, {
        workflow_id:d.workflow_id, expected_revision:d.workflow_revision, request_id:uniqueId(),
        instance_id:instance, run_id:run?.run_id, lease_epoch:run?.lease_epoch,
        eta:['claim','progress','takeover'].includes(active) ? eta : undefined,
        action:active, text, note:text, next_step:next, recovery_note:text, summary:text, outputs,
        state:active === 'pause' ? 'paused' : 'working', impact, change_seq:d.preflight.change_seq,
        takeover_run:active === 'takeover' ? run?.run_id : undefined, release_after:true,
      });
      setMode(''); setText(''); setNext(''); setOutputs({}); setImpact('info');
      reload();
    } catch (e) { setError(e instanceof Error ? e.message : '保存失败，请刷新任务'); }
    finally { setBusy(false); }
  }
  return <div className="r7-task">
    {d.can_approve && <TaskDue key={d.workflow_revision} detail={d} reload={reload}/>}
    {run?.eta && <p>预计完成 · <TimeTag iso={run.eta} mode="datetime"/></p>}
    {review && <p className="r7-warn">依据待复核 · {d.task.recheck_reason || run?.input_changed_reason}</p>}
    {d.can_work && <div className="flex flex-wrap gap-2">{Object.entries(choices).map(([key,title]) =>
      <button key={key} className={'r6-btn r6-btn-sm' + (key === active ? ' primary' : '')} disabled={busy}
        type="button" onClick={() => {setEta(key==='progress'?run?.eta||'':'');setMode(key === active ? '' : key); setError(''); setText(''); setNext(''); setImpact('info');}}>{title}</button>)}</div>}
    {active && d.can_work && <form className="r7-editor" onSubmit={e => {e.preventDefault(); void perform();}}>
      {active === 'record_change' && <select aria-label="变更影响" className="r6-input" value={impact} onChange={e => setImpact(e.target.value)}>
        <option value="info">补充说明 · 仅通知</option><option value="input">输入变化 · 要求复核</option>
        <option value="acceptance">验收依据变化 · 要求复核</option>
      </select>}
      <label>{hints[active]}<textarea required className="r6-input" maxLength={300} rows={2} value={text} onChange={e => setText(e.target.value)}/></label>
      {['claim','progress','takeover'].includes(active) && <DateTimeFields id="task-eta" label="预计完成（北京时间）" value={eta} onChange={setEta}/>}
      {active === 'progress' && <input aria-label="下一步" placeholder="下一步" className="r6-input" value={next} onChange={e => setNext(e.target.value)}/>}
      {active === 'submit' && d.task.outputs?.map(key => <label key={key}>{key}<input required className="r6-input" placeholder="版本、链接或交付说明"
        value={outputs[key] || ''} onChange={e => setOutputs({...outputs,[key]:e.target.value})}/></label>)}
      <button className="r6-btn primary" disabled={busy || !text.trim()}>{busy ? '提交中…' : '确认' + choices[active]}</button>
      {error && <p role="alert" className="r7-warn">{error}</p>}
    </form>}
    {!!events.length && <details open={review}><summary>变更与交接 · {events.length}</summary>
      {events.map(e => <div key={e.seq} className="r7-event">
        <span className="r6-muted"><TimeTag iso={e.detail?.occurred_at || e.created_at} mode="datetime"/> · {e.kind === 'recheck' ? '复核' : e.kind === 'takeover' ? '接手' : e.detail?.source === 'reported' ? '转述，未核实' : '本人登记'}</span>
        <p>{e.summary}</p>
        <div className="r6-muted">{e.detail?.changed_by && '修改人 ' + e.detail.changed_by + ' · '}登记人 {e.detail?.registered_by || e.actor_label}
          {e.detail?.executor && ' · 执行人 ' + e.detail.executor}</div>
        {e.detail?.expected_action && <p>后续 · {e.detail.expected_action}</p>}
      </div>)}</details>}
  </div>;
}

export function Delegation({ slug }: { slug: string }) {
  const url = '/api/v1/r6/projects/' + encodeURIComponent(slug) + '/delegation';
  const {data,reload} = useApi(() => request<{agents:{id:string;enabled:boolean}[]}>(url),[url]);
  const [error,setError] = useState('');
  if (!data?.agents.length) return null;
  return <details className="r7-task"><summary>工作流发布委托 · {data.agents.filter(a => a.enabled).length} 个 Agent</summary>
    <p className="r6-muted">仅限本项目新建工作流和追加独立任务。变更既有要求与人工验收仍需单独确认。</p>
    {data.agents.map(a => <label className="flex items-center gap-2" key={a.id}>
      <input type="checkbox" checked={a.enabled} onChange={async e => {
        try {await post(url,{agent:a.id,enabled:e.target.checked}); setError(''); reload();}
        catch {setError('委托更新失败');}
      }}/>{a.id}</label>)}
    {error && <p role="alert">{error}</p>}
  </details>;
}
