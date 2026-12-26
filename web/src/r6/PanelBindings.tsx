import { createContext, useContext, useEffect, type ReactNode } from 'react';
import { Link, useNavigate } from 'react-router-dom';
import { request } from '../api';
import { useApi } from '../hooks/useApi';
import type { R6ProjectPanel, R6Workflow } from './api';
import ProjectArchitecture from './ProjectArchitecture';
import WorkflowGraph from './WorkflowGraph';
import './r6.css';

type Binding = {
  id:string; project_slug:string; workflow_id:string; revision?:number; source?:string;
  task_ref_field?:string; task_ids?:string[]; workflow?:R6Workflow; panel?:R6ProjectPanel;
};
const Bindings = createContext<Binding[]>([]);
const taskUrl = (b:Binding,task:string) =>
  '/collaboration?' + new URLSearchParams({project:b.project_slug,wf:b.workflow_id,task});

function artifactText(text: string) {
  const parts = text.split(/((?:https?:\/\/[^\s/]+)?\/api\/v1\/r6\/artifacts\/[A-Za-z0-9._-]+\/download)(?=\s|$)/g);
  return parts.map((part, i) => {
    if (i % 2 === 0 || (!part.startsWith('/') && !part.startsWith(location.origin + '/'))) return part;
    const path = part.slice(part.indexOf('/api/'));
    return <a key={i} href={path} download className="r6-link-btn">下载成果 · {path.split('/')[5]}</a>;
  });
}

export function BoundTask({source,field,value,children}:{source:string;field:string;value:unknown;children:ReactNode}) {
  const bindings = useContext(Bindings);
  const b = bindings.find(v => v.source===source && v.task_ref_field===field);
  if (!b && typeof children === 'string' && children.includes('/api/v1/r6/artifacts/') &&
      bindings.some(v => v.source === source)) return <>{artifactText(children)}</>;
  if (!b || !value) return <>{children}</>;
  if (!b.task_ids?.includes(String(value))) return <span title="当前定义中无此任务">{children} · 历史引用</span>;
  return b.revision ? <span>{children} · v{b.revision}</span> :
    <Link className="r6-link-btn" to={taskUrl(b,String(value))}>{children} ↗</Link>;
}

function LivePanel({id,children}:{id:string;children:ReactNode}) {
  const navigate = useNavigate();
  const {data,error,reload} = useApi(() => request<{bindings:Binding[]}>('/api/v1/r6/bindings/'+encodeURIComponent(id)),[id]);
  useEffect(() => {
    window.addEventListener('loomind:live-update',reload);
    return () => window.removeEventListener('loomind:live-update',reload);
  },[reload]);
  const entries = error ? [] : data?.bindings || [];
  return <Bindings.Provider value={entries}>
    {children}
    {entries.map(b => b.panel ? <ProjectArchitecture key={b.id} historical={!!b.revision} data={b.panel}/> :
      b.workflow ? <section className="r6-card r7-panel" key={b.id} aria-label="任务流程">
        <WorkflowGraph historical={!!b.revision} workflow={b.workflow} selectedTaskId=""
          onSelectTask={t => navigate(taskUrl(b,t.task_id))}/>
      </section> : null)}
  </Bindings.Provider>;
}

export default function PanelBindings(props:{id:string;children:ReactNode}) {
  return document.documentElement.dataset.loomindMode === 'static' ? <>{props.children}</> : <LivePanel {...props}/>;
}
