import { useState, type FormEvent } from 'react';
import { request } from '../api';
import { newRequestId } from '../r5/api';
import { r6Api, type ArchitectureSource, type R6TaskCard } from '../r6/api';
import { DateTimeFields } from './ProjectControls';

function nextId(prefix:string, items:{id:string}[]) {
  let i=1;
  while(items.some(item=>item.id===prefix+i)) i++;
  return prefix+i;
}

export default function RequirementEditor({slug, source, tasks, canPublish, initialTask, saved, close}:{
  slug:string; source?:ArchitectureSource; tasks:R6TaskCard[]; canPublish:boolean; initialTask:string|null;
  saved:(workflow:string,feature:string,published:boolean)=>void; close:()=>void;
}) {
  // Pin the revision the author actually saw, including during live updates.
  const [base]=useState(source);
  const [available]=useState(tasks);
  const [requestId]=useState(()=>newRequestId('requirements'));
  const [draft,setDraft]=useState('');
  const workflow=base?.workflow_id||'development';
  const features=base?.architecture?.features||[];
  const [group,setGroup]=useState('');
  const [req,setReq]=useState('');
  const [name,setName]=useState('');
  const [text,setText]=useState('');
  const [links,setLinks]=useState<string[]>(()=>available.filter(t=>t.task_id===initialTask).map(t=>t.task_id));
  const [create,setCreate]=useState(false);
  const [taskId,setTaskId]=useState(()=>nextId('T',available.map(t=>({id:t.task_id}))));
  const [taskTitle,setTaskTitle]=useState('');
  const [scope,setScope]=useState('');
  const [accept,setAccept]=useState('');
  const [due,setDue]=useState('');
  const [before,setBefore]=useState('');
  const [busy,setBusy]=useState(false);
  const [error,setError]=useState('');
  const feature=features.find(f=>f.id===group);
  const featureId=feature?.id||nextId('F',features);
  const reqId=req||nextId('R',feature?.requirements||[]);
  function choose(id:string,requirement:string) {
    const f=features.find(row=>row.id===id);
    const r=f?.requirements.find(row=>row.id===requirement);
    setGroup(id); setName(f?.title||''); setReq(requirement);
    setText(r?.text||''); setLinks(r?.tasks||[]); setError('');
  }
  async function submit(e:FormEvent) {
    e.preventDefault();
    if(busy)return;
    setBusy(true); setError('');
    try {
      const id=taskId.trim();
      if(create && available.some(t=>t.task_id===id)) throw new Error('任务编号已存在，请更换编号。');
      const task={id,title:taskTitle.trim(),writes:[scope.trim()],acceptance:accept.trim(),due};
      const requirement={id:reqId,text:text.trim(),tasks:create?[...links,id]:links};
      const newFeature={id:featureId,title:name.trim(),requirements:[requirement]};
      if(!base) {
        let ticket=draft;
        if(!ticket) {
          const result=await request<{draft_id:string;status:string}>('/api/v1/r6/workflows/'+encodeURIComponent(slug)+'/development/propose',{
            method:'POST',body:JSON.stringify({expected_revision:0,request_id:requestId,format:'graph',
              graph:{schema_version:1,title:'开发计划',tasks:create?[task]:[],edges:[],architecture:{features:[newFeature]}}}),
          });
          if(result.status==='incomplete') throw new Error('执行条件尚未补齐，请到协作页核对草案。');
          ticket=result.draft_id;
          setDraft(ticket);
        }
        if(canPublish) await r6Api.approveDraft(ticket,'项目需求图首次发布');
      } else {
        const changes:unknown[]=[];
        if(create) {
          changes.push({op:'add_task',task});
          if(before) changes.push({op:'add_edge',from:before,to:id,requires:'verified',outputs:[]});
        }
        if(!feature)changes.push({op:'add_feature',feature:newFeature});
        else {
          if(feature.title!==name.trim())changes.push({op:'update_feature',id:featureId,set:{title:name.trim()}});
          changes.push(req?{op:'update_requirement',feature_id:featureId,id:req,set:{text:requirement.text,tasks:requirement.tasks}}
            :{op:'add_requirement',feature_id:featureId,requirement});
        }
        await r6Api.patchWorkflow(slug,workflow,{expected_revision:base.revision,changes,auto_approve:canPublish,
          request_id:requestId,review_note:'更新开发需求和任务关联'});
      }
      saved(workflow,featureId,canPublish);
    } catch(e) {setError(e instanceof Error?e.message:'需求保存失败');}
    finally {setBusy(false);}
  }
  return <form className="plan-editor" aria-label="编辑开发需求" onSubmit={submit}>
    <p>{base?base.title+' · v'+base.revision:'新建开发计划'} · {canPublish?'确认后发布到工作流':'保存后由项目负责人在协作页审核'}</p>
    <fieldset disabled={busy||!!draft}>
      {!!features.length && <label>功能分组<select value={group} onChange={e=>choose(e.target.value,'')}>
        <option value="">新建功能</option>
        {features.map(f=><option value={f.id} key={f.id}>{f.title}</option>)}
      </select></label>}
      <label>功能名称<input required maxLength={200} value={name} onChange={e=>setName(e.target.value)}/></label>
      {feature && <label>需求条目<select value={req} onChange={e=>choose(group,e.target.value)}>
        <option value="">新增需求</option>
        {feature.requirements.map(r=><option key={r.id} value={r.id}>{r.id} · {r.text.slice(0,45)}</option>)}
      </select></label>}
      <label>需求说明<textarea required rows={3} maxLength={4000} value={text} onChange={e=>setText(e.target.value)}/></label>
      {!!available.length && <fieldset className="plan-choices"><legend>关联已有任务</legend>
        {available.map(t=><label key={t.task_id}><input type="checkbox" checked={links.includes(t.task_id)}
          onChange={e=>setLinks(e.target.checked?[...links,t.task_id]:links.filter(id=>id!==t.task_id))}/>
          {t.task_id} · {t.title}</label>)}
      </fieldset>}
      <label className="plan-check"><input type="checkbox" checked={create} onChange={e=>setCreate(e.target.checked)}/>同时新建开发任务</label>
      {create && <>
        <label>任务编号<input required maxLength={32} value={taskId} onChange={e=>setTaskId(e.target.value)}/></label>
        <label>任务标题<input required maxLength={200} value={taskTitle} onChange={e=>setTaskTitle(e.target.value)}/></label>
        <label>写入范围<input required placeholder={'repo:'+slug+'/src/'} value={scope} onChange={e=>setScope(e.target.value)}/></label>
        <label>验收条件<textarea required rows={2} value={accept} onChange={e=>setAccept(e.target.value)}/></label>
        {!!available.length && <label>前置任务<select value={before} onChange={e=>setBefore(e.target.value)}>
          <option value="">无前置</option>
          {available.map(t=><option key={t.task_id} value={t.task_id}>{t.task_id} · {t.title}（验证通过后）</option>)}
        </select></label>}
        <DateTimeFields id="plan-expected" label="预期完成（北京时间）" value={due} onChange={setDue}/>
      </>}
    </fieldset>
    {error && <p role="alert" className="r5-inline-error">{error}</p>}
    {draft && error && <p>草案已保存，可重试发布或到协作页核对。</p>}
    <div className="flex flex-wrap gap-2">
      <button className="r6-btn primary" disabled={busy||!text.trim()||!name.trim()}>{busy?'保存中…':canPublish?'确认发布需求':'提交需求草案'}</button>
      <button className="r6-btn" type="button" onClick={close} disabled={busy}>取消</button>
    </div>
  </form>
}
