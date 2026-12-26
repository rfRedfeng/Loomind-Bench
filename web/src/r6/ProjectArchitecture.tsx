import type { R5Project } from '../r5/api';
import type { ArchitectureFeature } from './api';
import RequirementEditor from '../r8/RequirementEditor';
import { useEffect, useId, useRef, useState } from 'react';
import { Link, useLocation } from 'react-router-dom';
import type { ArchitectureComponent, ArchitectureLink, R6ProjectPanel, R6TaskCard } from './api';
import WorkflowCanvas from './WorkflowCanvas';

// Older workflows contain only declared resource access. Never infer runtime calls from task order.
function accessMap(tasks: R6TaskCard[]) {
  const components: ArchitectureComponent[] = [];
  const scopes = new Map<string, ArchitectureComponent>();
  const links: ArchitectureLink[] = [];
  for (const task of tasks) {
    components.push({ id: task.task_id, title: task.title, layer: '任务', description: task.acceptance, tasks: [task.task_id] });
    for (const scope of new Set([...task.reads, ...task.writes])) {
      const resource = scopes.get(scope) || {
        id: '#' + (scopes.size + 1), layer: '声明资源', title: scope.split('/').pop() || scope, description: scope, tasks: [],
      };
      resource.tasks.push(task.task_id);
      scopes.set(scope, resource);
      links.push({ from: task.task_id, to: resource.id, label: task.writes.includes(scope) ? '写入' : '读取' });
    }
  }
  return { components: [...components, ...scopes.values()], links };
}

const cardWidth = 202, cardHeight = 102, pitchX = 280, pitchY = 136;
function layout(components: ArchitectureComponent[]) {
  const layers = new Map<string, ArchitectureComponent[]>();
  for (const c of components) {
    const nodes = layers.get(c.layer) || [];
    nodes.push(c);
    layers.set(c.layer, nodes);
  }
  const rows = Math.max(...Array.from(layers.values(), col => col.length));
  const nodes = Array.from(layers.entries()).flatMap(([, col], i) => col.map((c, j) => ({
    ...c, x: 32 + i * pitchX, y: 58 + ((rows - col.length) / 2 + j) * pitchY,
  })));
  return { nodes, layers: [...layers.keys()], width: layers.size * pitchX - 14, height: rows * pitchY + 58 };
}

type Node = ReturnType<typeof layout>['nodes'][number];
function route(a: Node, b: Node, pair: boolean, lane: number) {
  const offset = pair ? (a.x < b.x ? -12 : 12) : 0;
  const y = a.y + cardHeight / 2 + offset, end = b.y + cardHeight / 2 + offset;
  if (a.x === b.x) {
    const x = a.y < b.y ? a.x : a.x + cardWidth;
    const side = (a.y < b.y ? -1 : 1) * (12 + lane % 5 * 4);
    return `M${x} ${y} h${side} V${end} H${x}`;
  }
  const right = a.x < b.x;
  const x = right ? a.x + cardWidth : a.x, dest = right ? b.x : b.x + cardWidth;
  if (Math.abs(a.x - b.x) === pitchX) {
    const mid = (x + dest) / 2;
    return `M${x} ${y} C${mid} ${y} ${mid} ${end} ${dest} ${end}`;
  }
  const side = (right ? 1 : -1) * (15 + lane % 5 * 4);
  return `M${x} ${y} h${side} V${30 + lane % 7 * 4} H${dest - side} V${end} H${dest}`;
}

function ArchitectureMap({ components, links, declared, selected, onSelect }: {
  components: ArchitectureComponent[]; links: ArchitectureLink[]; declared: boolean;
  selected: string; onSelect: (id: string) => void;
}) {
  const marker = useId();
  const { layers, nodes, width, height } = layout(components);
  const byId = new Map(nodes.map(n => [n.id, n]));
  const pairs = new Set(links.map(l => l.from + '/' + l.to));
  return (
    <WorkflowCanvas nodes={nodes} kind={declared ? '组件' : '节点'}>
      <div className="r6-dag-stage arch-stage" style={{ width, height }}>
        {layers.map((layer, i) => <div className="arch-layer" key={layer} style={{ left: 32 + i * pitchX, width: cardWidth }}>
          <span>{String(i + 1).padStart(2, '0')}</span> {layer}
        </div>)}
        <svg className="r6-dag-svg" aria-hidden="true">
          <defs>
            <marker id={marker} viewBox="0 0 10 10" refX="9" refY="5" markerWidth="5" markerHeight="5" orient="auto">
              <path d="M0 0 L10 5 L0 10 Z" fill="rgb(var(--c-dim))"/>
            </marker>
          </defs>
          {links.map((link, i) => {
            const a = byId.get(link.from), b = byId.get(link.to);
            if (!a || !b) return null;
            const related = a.id === selected || b.id === selected;
            return <path key={i} fill="none" d={route(a, b, pairs.has(link.to + '/' + link.from), i)}
              stroke={related ? 'rgb(var(--c-accent))' : 'rgb(var(--c-dim) / .65)'}
              strokeWidth={related ? 2.2 : 1.5} strokeLinejoin="round" markerEnd={`url(#${marker})`} />;
          })}
        </svg>
        {nodes.map(n => <button type="button" key={n.id} data-canvas-node={n.id} data-caption={n.title}
          className={'r6-node arch-node' + (selected === n.id ? ' is-selected' : '')}
          style={{ left: n.x, top: n.y, width: cardWidth, height: cardHeight }}
          aria-label={`${n.title} · ${n.layer}`} aria-pressed={selected === n.id} onClick={() => onSelect(n.id)}>
          <span className="arch-code">{n.id}</span>
          <span className="r6-node-title">{n.title}</span>
          <span className="r6-muted r7-responsibility" title={n.description}>{declared ? n.description : n.tasks.length + ' 项任务'}</span>
        </button>)}
      </div>
    </WorkflowCanvas>
  );
}

function structureMap({project, parent, children, blocks}:R5Project) {
  const components:ArchitectureComponent[] = [];
  const links:ArchitectureLink[] = [];
  if(parent) {
    components.push({id:'上级',title:parent.name,description:parent.slug,layer:'上级项目',tasks:[]});
    links.push({from:'上级',to:'当前',label:'包含'});
  }
  components.push({id:'当前',title:project.name,layer:'项目',tasks:[],
    description:[project.what,project.doing,project.next].filter(Boolean).join(' · ')||project.status});
  function append(id:string,title:string,description:string,layer:string) {
    components.push({id,title,description,layer,tasks:[]});
    links.push({from:'当前',to:id,label:layer});
  }
  children?.forEach((child,i)=>append('P'+(i+1),child.name,child.doing||child.status,'子项目'));
  blocks?.forEach((b,i)=>append('M'+(i+1),b.title||b.kind||'项目资料',
    b.markdown||b.text||b.items?.map(item=>item.text||item.label).join(' · ')||'','项目模块'));
  return {components,links};
}

function requirementMap(feature:ArchitectureFeature|undefined,tasks:R6TaskCard[]) {
  const components:ArchitectureComponent[] = [];
  const links:ArchitectureLink[] = [];
  if(feature) {
    const ids=new Set(feature.requirements.flatMap(r=>r.tasks));
    components.push({id:'功能 · '+feature.id,title:feature.title,layer:'功能',description:feature.requirements.length+' 条需求',tasks:[...ids]});
    for(const req of feature.requirements) {
      const id='需求 · '+req.id;
      components.push({id,title:req.text,description:req.tasks.length+' 项任务',layer:'需求',tasks:req.tasks});
      links.push({from:components[0].id,to:id,label:'包含'});
      for(const task of req.tasks) links.push({from:id,to:task,label:'由此任务实现'});
    }
    for(const t of tasks.filter(t=>ids.has(t.task_id))) {
      components.push({id:t.task_id,title:t.title,layer:'开发任务',tasks:[t.task_id],
        description:[t.acceptance,t.due].filter(Boolean).join(' · ')});
    }
  }
  return {components,links};
}

export default function ProjectArchitecture({ data, historical = false, project, reload }: {
  data: R6ProjectPanel; historical?: boolean; project?:R5Project; reload?:()=>void;
}) {
  const location = useLocation();
  const section = useRef<HTMLElement>(null);
  const sources = data.architecture_sources || [];
  const params = new URLSearchParams(location.search);
  const [workflow, setWorkflow] = useState(params.get('wf'));
  const taskId = params.get('task');
  const [focused,setFocused] = useState(false);
  const [selection, setSelection] = useState('');
  const [featureId, setFeatureId] = useState('');
  const [editing,setEditing] = useState(false);
  const [notice,setNotice] = useState('');
  const showRequirements=location.hash==='#requirements'||params.get('view')==='requirements';
  const [view,setView] = useState(showRequirements?'requirements':'');
  const source = sources.find(s=>s.workflow_id===workflow) || sources.find(s=>s.architecture?.components.length)
    || sources.find(s=>s.architecture?.features.length) || sources.find(s=>s.workflow_id!=='adhoc') || sources[0];
  const tasks = data.tasks.filter(t => t.workflow_id === source?.workflow_id);
  const declared = !!source?.architecture?.components.length;
  const features = source?.architecture?.features || [];
  const feature = features.find(f => f.id === featureId) || features.find(f => f.requirements.some(r => r.tasks.includes(taskId || ''))) || features[0];
  const tab=view || (declared || !project || (taskId && tasks.length) ? 'architecture' : 'structure');
  const requirements=tab==='requirements';
  const structure=tab==='structure' && !!project;
  const {components,links}=structure ? structureMap(project) : requirements ? requirementMap(feature,tasks)
    : declared ? source.architecture! : accessMap(tasks);
  const target=source?.workflow_id==='adhoc' ? sources.find(s=>s.workflow_id==='development') : source;
  function switchView(value:string) {
    setView(value); setSelection(''); setFocused(false);
  }
  const active = components.find(c => c.id === selection) || components.find(c => c.tasks.includes(taskId || '')) || components[0];
  const names = new Map(components.map(c => [c.id, c.title]));
  const related = links.filter(l => l.from === active?.id || l.to === active?.id);
  const neighbors = new Set([active?.id, ...related.flatMap(l => [l.from,l.to])]);
  const unowned = tasks.filter(t => !components.some(c => c.tasks.includes(t.task_id)));
  const taskLink = (id: string) => {
    const task = tasks.find(t => t.task_id === id);
    const query = new URLSearchParams({ project: data.project_slug, wf: source?.workflow_id || '', task: id });
    if (historical) return <span className="arch-task" key={id}>{id} · {task?.title}</span>;
    return <Link className="arch-task" key={id} to={`/collaboration?${query}`} title={task?.acceptance}>{id} · {task?.title} ↗</Link>;
  };
  useEffect(() => {
    if (location.hash === '#architecture' || location.hash === '#requirements') {
      switchView(showRequirements?'requirements':'');
      section.current?.scrollIntoView({block:'start'});
    }
  }, [location.key,location.hash,showRequirements]);
  return (
    <section className="r6-card r6-workflow arch-panel mt-5" id="architecture" aria-label="项目架构" ref={section}>
      <div className="r6-card-head">
        <h2 className="r6-card-title">项目架构</h2>
        {sources.length > 1 && <select disabled={editing} aria-label="架构来源" value={source.workflow_id} onChange={e => {
          setWorkflow(e.target.value); switchView(requirements?'requirements':''); setFeatureId(''); setNotice('');
        }}>
          {sources.map(s => <option key={s.workflow_id} value={s.workflow_id}>{s.title || s.workflow_id} · v{s.revision}</option>)}
        </select>}
        {sources.length === 1 && <span className="r6-muted">{source.title || source.workflow_id} · v{source.revision}</span>}
      </div>
      <div className="r7-arch-tools" id="requirements">
        {project && <button className="r6-btn" aria-pressed={structure} onClick={()=>switchView('structure')}>项目结构</button>}
        {(declared || !!tasks.length) && <button className="r6-btn" aria-pressed={tab==='architecture'} onClick={()=>switchView('architecture')}>{declared?'组件架构':'任务范围'}</button>}
        <button className="r6-btn" aria-pressed={requirements} onClick={()=>switchView('requirements')}>需求图</button>
        {requirements && features.length>1 && <select aria-label="查看功能需求" value={feature?.id} onChange={e=>{setFeatureId(e.target.value);switchView('requirements');}}>
          {features.map(f=><option key={f.id} value={f.id}>{f.title}</option>)}
        </select>}
        {project?.can_write && !editing && <button className="r6-btn primary" onClick={()=>{switchView('requirements');setNotice('');setEditing(true);}}>编写需求</button>}
      </div>
      {notice && <p role="status">{notice}</p>}
      {requirements && source?.workflow_id==='adhoc' && <p className="r6-muted">临时任务可以清理。需求将单独保存到「{target?.title||'开发计划'}」，可在其中关联或新建正式任务。</p>}
      {editing && project && <RequirementEditor slug={data.project_slug} source={target}
        tasks={data.tasks.filter(t=>t.workflow_id===target?.workflow_id)} canPublish={!!project.can_plan}
        initialTask={source===target?taskId:null} close={()=>setEditing(false)}
        saved={(wf,id,published)=>{
          setEditing(false); switchView('requirements');
          if(published){setWorkflow(wf); setFeatureId(id);}
          setNotice(published?'已发布，需求图已更新。':'草案已提交，审核发布后显示在需求图中。');
          reload?.();
        }}/>}
      <p className="r6-muted">{structure ? '按已登记的项目资料和父子关系展示。点击节点查看详情。'
        : requirements ? (feature?'功能 → 需求 → 开发任务 · 点击任务链接查看验收条件和进度。':'还没有已发布的需求。'+(project?.can_write?'点击「编写需求」添加第一条。':''))
        : !components.length ? '尚未登记组件和任务关系。' : declared
        ? `${components.length} 个组件 · ${links.length} 条关系 · 箭头表示组件间的调用或数据流，开发顺序见协作页。`
        : '下图展示任务声明的读写范围。'}</p>
      {active && <>
        <div className="r7-arch-tools">
          <button type="button" className="r6-btn" aria-pressed={focused} onClick={() => setFocused(!focused)}>{focused ? '返回分层总览' : '聚焦直接关系'}</button>
          <select aria-label="定位组件" value={active.id} onChange={e => setSelection(e.target.value)}>
            {components.map(c => <option key={c.id} value={c.id}>{c.layer} · {c.title}</option>)}
          </select>
        </div>
        <ArchitectureMap key={[source?.workflow_id,tab,feature?.id,focused ? active.id : ''].join('/')} components={focused ? components.filter(c => neighbors.has(c.id)) : components} links={focused ? related : links} declared={declared||structure||requirements}
          selected={active.id} onSelect={setSelection}/>
        <div className="arch-info">
          <div>
            <strong>{active.title}</strong>
            <p>{active.description}</p>
            <div className="arch-links">{active.tasks.map(taskLink)}</div>
            {!requirements && features.flatMap(f => f.requirements.filter(r => r.tasks.some(id => active.tasks.includes(id))).map(r =>
              <button type="button" className="arch-peer" key={f.id+'/'+r.id} onClick={() => {setFeatureId(f.id);switchView('requirements');}}>{f.title} · {r.id}　{r.text}</button>))}

          </div>
          <div>
            <strong>{structure ? '项目关系' : requirements ? '需求关联' : declared ? '组件关系' : '读写关系'}</strong>
            {!related.length && <p>暂无关联记录</p>}
            {related.map((link, i) => {
              const outgoing = link.from === active.id, peer = outgoing ? link.to : link.from;
              return <button type="button" key={i} onClick={() => setSelection(peer)} className="arch-peer">
                <span>{outgoing ? '→' : '←'} {names.get(peer)}</span> {link.label}
              </button>;
            })}
          </div>
        </div>
      </>}
      {!requirements && !structure && !!unowned.length && <div className="arch-coverage"><strong>未归属组件 · {unowned.length}</strong>
        <div className="arch-links">{unowned.map(t => taskLink(t.task_id))}</div></div>}
      {feature && <div className="arch-coverage">
        <div className="r6-card-head">
          <strong>功能要求 · {feature.title}</strong>
          {!requirements && features.length > 1 && <select aria-label="切换功能" value={feature.id} onChange={e => setFeatureId(e.target.value)}>
            {features.map(f => <option value={f.id} key={f.id}>{f.title}</option>)}
          </select>}
          <span className="r6-muted">已关联任务 {feature.requirements.filter(r => r.tasks.length).length} / {feature.requirements.length}</span>
        </div>
        {feature.requirements.map(r => <div className="arch-req" key={r.id}>
          <div><span className="arch-code">{r.id}</span> {r.text}</div>
          <div className="arch-links">{r.tasks.length ? r.tasks.map(taskLink) : <span>尚未分配任务</span>}</div>
        </div>)}
      </div>}
    </section>
  );
}
