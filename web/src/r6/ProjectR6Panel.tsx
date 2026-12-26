import type { R5Project } from '../r5/api';
import { useCallback, useEffect, useRef, useState } from 'react';
import { Link } from 'react-router-dom';
import { r6Api, type R6ProjectPanel as PanelData } from './api';
import { Delegation } from './TaskActions';
import ProjectArchitecture from './ProjectArchitecture';
import './r6.css';

const STATE_LABEL: Record<string, string> = {
  working: '执行中',
  claimed: '已领取',
  unknown: '状态未知',
  waiting_dependency: '等待前置',
  conflict: '写入冲突',
  project_claimed: '项目独占',
  blocked_decision: '决策阻塞',
  accepted: '已验收',
  verified: '已验证',
  submitted: '已提交',
  returned: '退回返工',
  open: '待领取',
};

export default function ProjectR6Panel({ projectSlug, project }: { projectSlug: string; project: R5Project }) {
  const [data, setData] = useState<PanelData | null>(null);
  const [failed,setFailed] = useState(false);
  const [busyId, setBusyId] = useState('');

  const generation = useRef(0);
  const load = useCallback(() => {
    const id = ++generation.current;
    r6Api.projectPanel(projectSlug).then(res => {
      if (id === generation.current) {setData(res); setFailed(false);}
    }).catch(() => { if (id === generation.current) setFailed(true); });
  }, [projectSlug]);

  useEffect(() => { load(); }, [load]);
  useEffect(() => {
    window.addEventListener('loomind:live-update',load);
    return () => window.removeEventListener('loomind:live-update',load);
  }, [load]);

  if (!data) {
    return failed ? <button className="r6-btn" onClick={load}>项目架构加载失败，重试</button> : null;
  }

  const handleReuse = async (relationId: string, action: 'confirm' | 'reject') => {
    setBusyId(relationId);
    try {
      await r6Api.reviewReuse(relationId, action, action === 'confirm' ? '确认引用' : '拒绝引用');
      load();
    } finally {
      setBusyId('');
    }
  };

  return (
    <>
    <ProjectArchitecture data={data} project={project} reload={load} />
    <Delegation key={projectSlug} slug={projectSlug} />
    <section id="collab" className="r6-card r6-panel-host mt-5" aria-label="项目协作与跨项目关联">
      <div className="r6-card-head">
        <div className="r6-card-title">
          项目协作与复用
          {data.conflicts.length > 0 && (
            <span className="r6-pill conflict">⚠ {data.conflicts.length} 处冲突</span>
          )}
        </div>
        <Link className="r6-btn" to={`/collaboration?project=${encodeURIComponent(projectSlug)}`}>查看协作页 ↗</Link>
      </div>
      <div className="r6-two-col">
        <div className="flex flex-col gap-2">
          <div className="r6-muted font-semibold">项目协作（{data.tasks.length}）</div>
          {data.tasks.slice(0, 8).map(t => (
            <Link
              key={`${t.workflow_id}/${t.task_id}`}
              to={`/collaboration?project=${encodeURIComponent(projectSlug)}&task=${encodeURIComponent(t.task_id)}&wf=${encodeURIComponent(t.workflow_id)}`}
              className="r6-list-item hover:underline"
              style={{ textDecoration: 'none', color: 'inherit' }}
            >
              <div className="flex items-center justify-between gap-2 text-sm">
                <div>
                  <strong className="r6-mono mr-2">{t.task_id}</strong>
                  <span>{t.title}</span>
                </div>
                <span className={`r6-pill ${t.ui_state === 'working' || t.ui_state === 'verified' || t.ui_state === 'accepted' ? t.ui_state : t.ui_state === 'conflict' || t.ui_state === 'returned' ? 'conflict' : t.ui_state === 'waiting_dependency' ? 'waiting' : 'unknown'}`}>
                  {STATE_LABEL[t.ui_state] || '待领取'}
                </span>
              </div>
              <div className="r6-muted">
                {t.active_run ? `${t.active_run.actor_label} · ${t.active_run.current_action}` : (t.read_only ? '只读复核' : (t.writes[0] || '待领取'))}
              </div>
            </Link>
          ))}
        </div>

        <div className="flex flex-col gap-2">
          <div className="r6-muted font-semibold">跨项目关联（{data.reuse_links.length}）</div>
          {data.reuse_links.length === 0 ? (
            <div className="r6-muted">暂无已登记的跨项目复用记录。</div>
          ) : data.reuse_links.map(rel => {
            const unavailable = rel.status === 'unavailable';
            return (
              <div key={rel.relation_id} className="r6-handoff-item">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  {unavailable || !rel.other_project ? (
                    <span className="font-medium text-sm">{rel.other_project_name || '来源不可用'}</span>
                  ) : (
                    <Link className="font-medium text-sm hover:underline" to={`/projects/${rel.other_project}`}>
                      {rel.other_project_name} ↗
                    </Link>
                  )}
                  <span className={`r6-pill ${rel.status === 'confirmed' ? 'accepted' : rel.status === 'revoked' || unavailable ? 'conflict' : 'waiting'}`}>
                    {rel.status === 'confirmed' ? '已采用' : rel.status === 'candidate' ? '待核实' : rel.status === 'superseded' ? '有新版本' : rel.status === 'revoked' ? '已撤销' : unavailable ? '来源不可用' : '已拒绝'}
                  </span>
                </div>
                {!unavailable && rel.source_artifact_id && (
                  <div className="r6-muted">依据：{rel.source_artifact_id}{rel.source_version ? ` v${rel.source_version}` : ''}</div>
                )}
                <div className="r6-muted">{rel.rationale}</div>
                <div className="r6-muted">限制：{rel.limitations}</div>
                {rel.status === 'candidate' && (
                  <div className="flex gap-2">
                    <button type="button" className="r6-btn primary" disabled={busyId === rel.relation_id} onClick={() => handleReuse(rel.relation_id, 'confirm')}>确认采用</button>
                    <button type="button" className="r6-btn" disabled={busyId === rel.relation_id} onClick={() => handleReuse(rel.relation_id, 'reject')}>拒绝</button>
                  </div>
                )}
                {!unavailable && (
                  <Link className="r6-muted hover:underline" to={`/collaboration?project=${encodeURIComponent(projectSlug)}`}>
                    查看交接记录 ↗
                  </Link>
                )}
              </div>
            );
          })}
        </div>
      </div>
    </section>
    </>
  );
}
