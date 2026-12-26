import { useCallback, useEffect, useMemo, useRef, useState, type FormEvent } from 'react';
import { Link, useSearchParams } from 'react-router-dom';
import Layout from '../components/Layout';
import { ErrorBox, Loading } from '../components/States';
import { useLiveRefresh } from '../hooks/useLiveRefresh';
import CollaborationInbox from '../r5/CollaborationInbox';
import { r6Api, type R6Collaboration, type R6DisplayState, type R6Draft, type R6Run, type R6TaskCard, type R6TaskDetail } from './api';
import McpBridgeDialog from './McpBridgeDialog';
import { TimeTag, formatAgo, formatDueCountdown, formatMinutesZh } from './time';
import TaskActions from './TaskActions';
import WorkflowGraph from './WorkflowGraph';
import './r6.css';

const SIX_STATE_META: Array<{ key: R6DisplayState; label: string; dot: string }> = [
  { key: 'open', label: '待领取', dot: 'unknown' },
  { key: 'claimed', label: '已领取', dot: 'info' },
  { key: 'working', label: '工作中', dot: 'ok' },
  { key: 'unknown', label: '状态未知', dot: 'warn' },
  { key: 'submitted', label: '已提交', dot: 'info' },
  { key: 'accepted', label: '已验收', dot: 'ok' },
];

function runDisplayBadge(run: R6Run) {
  const labels: Record<string, string> = {
    waiting_human: '等待人工', waiting_dependency: '等待前置', paused: '暂停',
    offline: '离线', ended: '已结束', stale_heartbeat: '心跳超时，已停计',
  };
  const label = labels[run.state_reason || ''] || labels[run.liveness];
  if (label) return { dot: 'warn', pill: 'unknown', label };
  const ds = run.display_state || (run.status === 'claimed' ? 'claimed' : run.liveness === 'live' ? 'working' : 'unknown');
  if (ds === 'working') return { dot: 'ok', pill: 'working', label: '工作中' };
  if (ds === 'claimed') return { dot: 'info', pill: 'claimed', label: '已领取（未开工）' };
  if (run.liveness === 'expired') return { dot: 'bad', pill: 'conflict', label: '租期过期' };
  if (run.liveness === 'unmonitored') return { dot: 'unknown', pill: 'unmonitored', label: '无心跳' };
  return { dot: 'warn', pill: 'unknown', label: '状态未知' };
}

function readableBasis(run: R6Run): string {
  const src = run.source_ref || {};
  const docTitle = typeof src.doc_title === 'string' ? src.doc_title : (typeof src.idea_slug === 'string' ? `想法 ${src.idea_slug}` : '');
  const wfTitle = run.workflow_title || run.workflow_id;
  if (docTitle) return `${wfTitle} · 依据：${docTitle}`;
  return `${wfTitle} · v${run.workflow_revision}`;
}

function actorInitial(label: string): string {
  const s = (label || 'A').trim();
  return s.slice(0, 2).toUpperCase();
}

type ConfirmState =
  | { kind: 'cleanup'; title: string; detail: string; project: string; revision: number; tasks: R6TaskCard[] }
  | { kind: 'patch_readonly'; title: string; detail: string; heldByTask: string; scope: string }
  | { kind: 'draft_approve'; title: string; detail: string; draft: R6Draft }
  | { kind: 'draft_reject'; title: string; detail: string; draft: R6Draft }
  | { kind: 'submission_accept'; title: string; detail: string; submissionId: string }
  | { kind: 'submission_return'; title: string; detail: string; submissionId: string };

function agentStep({ task, preflight: check }: R6TaskDetail) {
  if (check.state === 'review') return '请先复核最新依据。';
  if (task.status === 'accepted') return '已验收，可读取成果。';
  if (['submitted', 'verified'].includes(task.status)) return '已提交，等待验证或人工验收。';
  if (check.state === 'project_claimed') return `${check.held_by} 正在独占项目，归还后可重新检查。`;
  if (check.state === 'waiting_dependency') return '等待前置交付，暂不能领取。';
  if (check.state === 'blocked_decision') return '等待人工决策，暂不能领取。';
  if (check.state === 'needs_scope') return '先明确读写范围，再尝试领取。';
  if (check.state === 'conflict') return check.reason === 'already_claimed'
    ? `${check.held_by || '其他 Agent'} 已领取，请通过留言协作。`
    : '存在占用，请先协调写入范围。';
  return check.state === 'ready' ? '可申请领取，以服务端实时检查为准。' : '请先读取交接包并核对状态。';
}

export default function CollaborationPage() {
  const [searchParams, setSearchParams] = useSearchParams();
  const initialProject = searchParams.get('project') || '';
  const initialTask = searchParams.get('task') || '';
  const initialWf = searchParams.get('wf') || '';

  const projectFilter = initialProject;
  const [data, setData] = useState<R6Collaboration | null>(null);
  const [error, setError] = useState('');
  const [selected, setSelected] = useState<{ project: string; wf: string; task: string } | null>(null);
  const [detail, setDetail] = useState<R6TaskDetail | null>(null);
  const [detailErr, setDetailErr] = useState('');
  const [msgText, setMsgText] = useState('');
  const [actionNote, setActionNote] = useState('');
  const [showInbox, setShowInbox] = useState(false);
  const [showEvents, setShowEvents] = useState(false);
  const [mcpOpen, setMcpOpen] = useState(false);
  const [busy, setBusy] = useState(false);
  const [activeWfKey, setActiveWfKey] = useState(initialProject && initialWf ? initialProject + '/' + initialWf : '');
  const [wideGraph, setWideGraph] = useState(true);
  const [stateFilter, setStateFilter] = useState<R6DisplayState | ''>('');

  const selectedRef = useRef(selected);
  selectedRef.current = selected;

  // Native <dialog> for publishing a new collaboration request/task instruction
  const createDialogRef = useRef<HTMLDialogElement>(null);
  const [newProj, setNewProj] = useState(initialProject);
  const [newText, setNewText] = useState('');
  const [createErr, setCreateErr] = useState('');

  // Native <dialog> for high-risk confirmations (replaces window.confirm!)
  const confirmDialogRef = useRef<HTMLDialogElement>(null);
  const [confirmState, setConfirmState] = useState<ConfirmState | null>(null);
  const [confirmReason, setConfirmReason] = useState('');

  const generation = useRef(0);
  const [confirmError, setConfirmError] = useState('');
  const clearTask = useCallback(() => {
    selectedRef.current = null;
    setSelected(null);
    setDetail(null);
    setDetailErr('');
    setActionNote('');
    setMsgText('');
    if (initialTask) {
      const next = new URLSearchParams(searchParams);
      next.delete('task');
      next.delete('wf');
      setSearchParams(next, {replace:true});
    }
  }, [initialTask, searchParams, setSearchParams]);

  const load = useCallback(async () => {
    const request = ++generation.current;
    try {
      setError('');
      const res = await r6Api.collaboration(projectFilter);
      if (generation.current !== request) return;
      setData(res);
      const cur = selectedRef.current;
      if (cur) {
        // A successful snapshot owns membership. A superseded response
        // cannot restore a drawer after another client removed the task.
        const exists = res.tasks.some(t => t.project_slug === cur.project &&
          (!cur.wf || t.workflow_id === cur.wf) && t.task_id === cur.task);
        if (!exists) {
          clearTask();
          return;
        }
        r6Api.taskDetail(cur.project, cur.task, cur.wf).then(result => {
          if (generation.current === request && selectedRef.current === cur) {
            setDetail(result);
            setDetailErr('');
          }
        }).catch(err => {
          if (generation.current !== request || selectedRef.current !== cur) return;
          setDetail(null);
          setDetailErr(err instanceof Error ? err.message : '无法读取最新任务');
        });
      }
    } catch (e) {
      if (generation.current === request) setError(e instanceof Error ? e.message : '加载协作视图失败');
    }
  }, [projectFilter, clearTask]);

  useEffect(() => {
    void load();
    return () => { generation.current++; };
  }, [load]);
  // Live SSE refresh via /api/v1/stream — external AI/MCP actions update the UI automatically!
  useLiveRefresh(load, true);

  const openTask = useCallback(async (project: string, wf: string, task: string) => {
    const target = { project, wf, task };
    selectedRef.current = target;
    setSelected(target);
    setDetail(null);
    setActiveWfKey(`${project}/${wf}`);
    setDetailErr('');
    setActionNote('');
    try {
      const res = await r6Api.taskDetail(project, task, wf);
      if (selectedRef.current === target) setDetail(res);
    } catch (e) {
      if (selectedRef.current !== target) return;
      setDetail(null);
      setDetailErr(e instanceof Error ? e.message : '读取任务详情失败');
    }
  }, []);

  // Support deep linking from Project / Idea / Schedule pages
  useEffect(() => {
    if (initialProject && initialTask) {
      openTask(initialProject, initialWf, initialTask);
    }
  }, [initialProject, initialTask, initialWf, openTask]);

  // Smart default workflow tab: prefer one with conflicts, otherwise the largest DAG
  const activeWorkflow = useMemo(() => {
    const list = data?.workflows || [];
    if (list.length === 0) return null;
    const picked = list.find(w => `${w.project_slug}/${w.workflow_id}` === activeWfKey);
    if (picked) return picked;
    const withConflict = list.find(w =>
      (data?.conflicts || []).some(c => c.project_slug === w.project_slug && c.workflow_id === w.workflow_id)
    );
    if (withConflict) return withConflict;
    return [...list].sort((a, b) => b.tasks.length - a.tasks.length)[0];
  }, [data, activeWfKey]);

  const hasWorkflow = !!activeWorkflow;
  useEffect(() => {
    if (hasWorkflow && window.location.hash === '#workflow') {
      document.getElementById('workflow')?.scrollIntoView();
    }
  }, [hasWorkflow]);

  const openConfirm = (state: ConfirmState) => {
    setConfirmState(state);
    setConfirmError('');
    setConfirmReason('');
    confirmDialogRef.current?.showModal();
  };

  const executeConfirm = async (e: FormEvent) => {
    e.preventDefault();
    if (!confirmState) return;
    setBusy(true);
    setError('');
    setDetailErr('');
    try {
      if (confirmState.kind === 'cleanup') {
        await r6Api.patchWorkflow(confirmState.project, 'adhoc', {
          expected_revision: confirmState.revision, auto_approve: true,
          review_note: confirmState.title,
          changes: confirmState.tasks.map(t => ({op:'remove_task', id:t.task_id, expected_status:t.status})),
        });
      } else if (confirmState.kind === 'patch_readonly' && detail && selected) {
        await r6Api.patchWorkflow(selected.project, selected.wf, {
          expected_revision: detail.workflow_revision,
          auto_approve: true,
          review_note: `人工调整 ${selected.task} 为 ${confirmState.heldByTask} 完成后只读复核`,
          changes: [
            { op: 'update_task', id: selected.task, set: { writes: [], reads: [confirmState.scope], read_only: true } },
            { op: 'add_edge', from: confirmState.heldByTask, to: selected.task, requires: 'verified', outputs: [] },
          ],
        });
        setActionNote('已转为前置完成后的只读复核');
        await openTask(selected.project, selected.wf, selected.task);
      } else if (confirmState.kind === 'draft_approve') {
        await r6Api.approveDraft(confirmState.draft.draft_id, confirmReason.trim() || '确认发布');
      } else if (confirmState.kind === 'draft_reject') {
        await r6Api.rejectDraft(confirmState.draft.draft_id, confirmReason.trim() || '退回修改');
      } else if (confirmState.kind === 'submission_accept' && selected) {
        await r6Api.acceptSubmission(confirmState.submissionId, 'accepted', confirmReason.trim() || '验收通过');
        await openTask(selected.project, selected.wf, selected.task);
      } else if (confirmState.kind === 'submission_return' && selected) {
        await r6Api.acceptSubmission(confirmState.submissionId, 'returned', confirmReason.trim() || '请补充证据后重交');
        await openTask(selected.project, selected.wf, selected.task);
      }
      confirmDialogRef.current?.close();
      setConfirmState(null);
      await load();
    } catch (ex) {
      const msg = ex instanceof Error ? ex.message : '操作失败';
      setConfirmError(msg);
      await load();
    } finally {
      setBusy(false);
    }
  };

  const handleSendMessage = async (e: FormEvent) => {
    e.preventDefault();
    if (!selected || !msgText.trim()) return;
    setBusy(true);
    setDetailErr('');
    try {
      await r6Api.sendMessage(selected.project, selected.task, {
        workflow_id: selected.wf, body: msgText.trim(), kind: 'info',
      });
      setMsgText('');
      await openTask(selected.project, selected.wf, selected.task);
      await load();
    } catch (ex) {
      setDetailErr(ex instanceof Error ? ex.message : '留言失败');
    } finally {
      setBusy(false);
    }
  };

  const handleCreateTaskRequest = async (e: FormEvent) => {
    e.preventDefault();
    if (!newText.trim()) return;
    setBusy(true);
    setCreateErr('');
    try {
      await r6Api.createRequest({
        project_slug: newProj || undefined,
        text: newText.trim(),
      });
      setNewText('');
      createDialogRef.current?.close();
      setShowInbox(true);
      await load();
    } catch (ex) {
      setCreateErr(ex instanceof Error ? ex.message : '发布失败');
    } finally {
      setBusy(false);
    }
  };

  const handleAck = async (handoffId: string, targetTask: string) => {
    setBusy(true);
    try {
      await r6Api.ackHandoff(handoffId, targetTask);
      await load();
    } catch (ex) {
      setError(ex instanceof Error ? ex.message : '签收交接失败');
    } finally {
      setBusy(false);
    }
  };

  const handleSelectTaskCard = (t: R6TaskCard) => {
    openTask(t.project_slug, t.workflow_id, t.task_id);
  };

  const handleFilterChange = (slug: string) => {
    selectedRef.current = null;
    setSelected(null);
    setDetail(null);
    setMsgText('');
    setActiveWfKey('');
    setData(null);
    const next = new URLSearchParams(searchParams);
    next.delete('task');
    next.delete('wf');
    if (slug) next.set('project', slug);
    else next.delete('project');
    setSearchParams(next, { replace: true });
  };

  function cleanup(tasks: R6TaskCard[]) {
    const first = tasks[0];
    const flow = data?.workflows.find(w => w.project_slug === first?.project_slug && w.workflow_id === 'adhoc');
    if (!flow?.can_cleanup || !tasks.length) return;
    openConfirm({
      kind:'cleanup', project:flow.project_slug, revision:flow.revision, tasks,
      title: '移除临时任务',
      detail: `从「${flow.project_name}」移除 ${tasks.length} 项临时任务（${tasks.map(t=>t.task_id).join('、')}）。保留历史记录和附件，不会代为验收。`,
    });
  }
  const currentCard = data?.tasks.find(t => t.project_slug === selected?.project &&
    t.workflow_id === detail?.workflow_id && t.task_id === selected?.task);
  const finished = activeWorkflow?.tasks.filter(t => t.can_remove && t.status === 'accepted') || [];
  const scopeConflict = detail?.preflight.state === 'conflict' && detail.preflight.reason === 'scope_conflict';

    const events = data?.recent_events || [];
    const filteredRuns = (data?.active_runs || []).filter(run => {
      if (!stateFilter) return true;
      const ds = run.display_state || (run.status === 'claimed' ? 'claimed' : run.liveness === 'live' ? 'working' : 'unknown');
      return ds === stateFilter;
    });
    const stateCounts = data?.state_counts || {
      open: 0, claimed: 0, working: 0, unknown: 0, submitted: 0, accepted: 0,
    };
    const filteredTasks = stateFilter
      ? (data?.tasks || []).filter(t => (t.display_state || 'open') === stateFilter)
      : [];

    return (
      <Layout
        title="协作"
        actions={
          <div className="flex flex-wrap items-center gap-2">
            <button
              type="button"
              className="r6-btn r6-btn-sm"
              onClick={() => setMcpOpen(true)}
              title="查看外部 Agent 接入的 MCP 配置说明"
            >
              MCP 接入说明
            </button>
            <button type="button" className="r6-btn r6-btn-sm" onClick={() => setShowInbox(v => !v)}>
              {showInbox ? '收起备忘' : '协作备忘'}
            </button>
            <button
              type="button"
              className="r6-btn r6-btn-sm primary"
              onClick={() => {
                setNewProj(projectFilter || data?.projects[0]?.slug || '');
                setCreateErr('');
                createDialogRef.current?.showModal();
              }}
            >
              + 记协作备忘
            </button>
          </div>
        }
      >
        <div className="r6-page">
          <div className="r6-topbar">
            <div className="flex flex-wrap items-center gap-2">
              <select
                aria-label="筛选项目"
                className="r6-select"
                value={projectFilter}
                onChange={e => handleFilterChange(e.target.value)}
              >
                <option value="">全部项目</option>
                {(data?.projects || []).map(p => (
                  <option key={p.slug} value={p.slug}>{p.name}</option>
                ))}
              </select>
              <button type="button" className="r6-btn r6-btn-sm" onClick={load}>刷新</button>
            </div>
            {data && (
              <span className="r6-muted">
                人机共享信息中心 · 快照 <TimeTag iso={data.snapshot_at} mode="time" />
              </span>
            )}
          </div>

          {data && (
            <div className="r6-state-strip" role="group" aria-label="按任务状态筛选">
              {SIX_STATE_META.map(meta => {
                const count = stateCounts[meta.key] ?? 0;
                const active = stateFilter === meta.key;
                return (
                  <button
                    key={meta.key}
                    type="button"
                    className={`r6-state-chip ${active ? 'is-active' : ''}`}
                    aria-pressed={active}
                    onClick={() => setStateFilter(cur => (cur === meta.key ? '' : meta.key))}
                  >
                    <span className={`r6-dot ${meta.dot}`} aria-hidden="true" />
                    <span>{meta.label}</span>
                    <strong>{count}</strong>
                  </button>
                );
              })}
              {stateFilter && (
                <button type="button" className="r6-link-btn" onClick={() => setStateFilter('')}>清除筛选</button>
              )}
            </div>
          )}

        {data?.project_claims?.map(lock => (
          <div className="r6-handoff-item" key={lock.project_slug}>
            <strong>{lock.project_name} · 项目独占</strong>　{lock.held_by} 持有至 <TimeTag iso={new Date(lock.expires_at*1000).toISOString()} mode="short" />，归还后可领取子任务。
          </div>
        ))}
        {error && <ErrorBox message={error} onRetry={load} />}
        {!data && !error && <Loading what="加载协作状态" />}

        {/* Pending workflow drafts */}
        {data && data.drafts.length > 0 && (
          <section className="r6-card" aria-label="待审核工作流草案">
            <div className="r6-card-head">
              <div className="r6-card-title"><span className="r6-dot warn" />待审核工作流草案（{data.drafts.length}）</div>
            </div>
            <div className="flex flex-col gap-3">
              {data.drafts.map(draft => (
                <div key={draft.draft_id} className="r6-handoff-item">
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <div>
                      <strong>{draft.project_name}</strong>
                      <span className="r6-mono ml-2">{draft.workflow_id}</span>
                      <span className="r6-muted ml-2">基于 v{draft.base_revision} · {draft.draft_id}</span>
                    </div>
                    <span className={`r6-pill ${draft.status === 'incomplete' ? 'waiting' : 'unknown'}`}>
                      {draft.status === 'incomplete' ? '缺执行条件' : '待确认发布'}
                    </span>
                  </div>
                  <div className="r6-muted">
                    {draft.diff.architecture_changed && <strong>架构或功能要求有变更 · </strong>}
                    新增 {draft.diff.added_tasks.length} / 变更 {draft.diff.changed_tasks.length} / 移除 {draft.diff.removed_tasks.length} 任务
                    {draft.diff.preserved_runs.length > 0 && ` · 保留执行中: ${draft.diff.preserved_runs.join(', ')}`}
                    {draft.diff.impacted_runs.length > 0 && ` · 受影响执行: ${draft.diff.impacted_runs.join(', ')}`}
                  </div>
                  {Object.keys(draft.incomplete_fields).length > 0 && (
                    <div className="text-xs" style={{ color: 'rgb(var(--c-warn))' }}>
                      缺项：{Object.entries(draft.incomplete_fields).map(([k, v]) => `${k}(${v.join('/')})`).join('、')}
                    </div>
                  )}
                  {(draft.can_approve ?? data.can_approve) && (
                    <div className="flex gap-2">
                      <button
                        type="button"
                        className="r6-btn primary"
                        disabled={busy || draft.status === 'incomplete'}
                        onClick={() => openConfirm({
                          kind: 'draft_approve',
                          title: `确认发布工作流 ${draft.workflow_id}`,
                          detail: `基于 v${draft.base_revision}：新增 ${draft.diff.added_tasks.length} / 变更 ${draft.diff.changed_tasks.length} / 移除 ${draft.diff.removed_tasks.length} 任务。发布后未受影响的执行继续保留。`,
                          draft,
                        })}
                      >
                        确认发布
                      </button>
                      <button
                        type="button"
                        className="r6-btn"
                        disabled={busy}
                        onClick={() => openConfirm({
                          kind: 'draft_reject',
                          title: `退回草案 ${draft.draft_id}`,
                          detail: '退回后已发布版本与运行状态保持不变。',
                          draft,
                        })}
                      >
                        退回
                      </button>
                    </div>
                  )}
                </div>
              ))}
            </div>
          </section>
        )}

        {/* Expandable task / conflict detail drawer (details live HERE, never cluttering cards!) */}
        {selected && (
          <section id="r6-task-detail" className="r6-drawer" aria-label="任务详情" tabIndex={-1}>
            <div className="r6-card-head">
              <div className="flex flex-wrap items-center gap-2">
                <Link className="r6-muted hover:underline" to={`/projects/${selected.project}`}>
                  {detail?.project_name || selected.project} ↗
                </Link>
                <span className="r6-mono font-semibold">{selected.task}</span>
                <strong>{detail?.task.title || ''}</strong>
                {detail && (
                  <span className={`r6-pill ${scopeConflict ? 'conflict' : detail.preflight.state === 'waiting_dependency' ? 'waiting' : 'unknown'}`}>
                    {scopeConflict ? '⚠ 写入冲突' : detail.preflight.state === 'waiting_dependency' ? '等待前置' : detail.preflight.state === 'project_claimed' ? '项目独占' : detail.task.status}
                  </span>
                )}
              </div>
              <div className="flex flex-wrap gap-2">
                {currentCard?.can_remove && <button type="button" className="r6-btn r6-btn-sm danger"
                  disabled={busy} onClick={() => cleanup([currentCard])}>移除临时任务</button>}
                <button type="button" className="r6-btn r6-btn-sm" onClick={clearTask}>收起</button>
              </div>
            </div>
            {detailErr && <ErrorBox message={detailErr} />}
            {actionNote && <div role="status" className="text-sm mb-2" style={{ color: 'rgb(var(--c-ok))' }}>{actionNote}</div>}
            {detail && (
              <div className="flex flex-col gap-3">
                <div className="r6-muted">
                  范围：{detail.task.read_only ? `只读 (${detail.task.reads.join(', ') || '-'})` : (detail.task.writes.join(', ') || '未声明')}
                  {' · '}截止：<TimeTag iso={detail.task.due} mode="datetime" />
                  {' · '}工作流 v{detail.workflow_revision}
                </div>
                <div className="r6-handoff-item">
                  <strong>开工检查</strong> · {agentStep(detail)}
                  {detail.preflight.prerequisites?.map(gate => (
                    <div key={gate.from} className="r6-muted mt-1">
                      {gate.met ? '已满足' : '等待'} · {gate.from} {{ accepted: '人工验收', verified: '验证通过', submitted: '提交' }[gate.requires]}
                      {gate.outputs.length > 0 && ` · ${gate.outputs.join('、')}`}
                    </div>
                  ))}
                </div>
                <Link className="r6-link-btn" to={`/projects/${encodeURIComponent(detail.project_slug)}?wf=${encodeURIComponent(detail.workflow_id)}&task=${encodeURIComponent(detail.task.task_id)}&view=requirements#architecture`}>开发需求图 ↗</Link>
                <TaskActions key={[detail.project_slug,detail.workflow_id,detail.task.task_id,detail.runs[0]?.run_id].join('/')} detail={detail} reload={load}/>
                {detail.design && (detail.design.components.length > 0 || detail.design.requirements.length > 0) && (
                  <div className="text-sm">
                    <Link className="r6-link-btn" to={`/projects/${selected.project}?wf=${encodeURIComponent(detail.workflow_id)}&task=${encodeURIComponent(detail.task.task_id)}#architecture`}>
                      项目架构 · {detail.design.components.map(c => c.title).join('、') || '查看功能要求'} ↗
                    </Link>
                    {detail.design.requirements.map(r => <p className="mt-1" key={r.feature_id + '/' + r.id}>{r.title} · {r.id}　{r.text}</p>)}
                  </div>
                )}
                {!!detail.preflight.missing?.length && (
                  <div className="text-sm" style={{ color: 'rgb(var(--c-warn))' }}>
                    尚缺交付项：{detail.preflight.missing.join('、')}
                  </div>
                )}
                {detail.task.acceptance && <div className="text-sm"><strong>验收条件：</strong>{detail.task.acceptance}</div>}

                {detail.runs[0] && (
                  <div className="r6-timing-grid" aria-label="耗时构成">
                    <div className="r6-timing-box">
                      <div className="r6-muted">{detail.runs[0].timing.heartbeat_enabled ? '有效工作' : '已领取'}</div>
                      <strong className="text-sm">
                        {detail.runs[0].timing.heartbeat_enabled
                          ? detail.runs[0].timing.active_display
                          : (detail.runs[0].timing.claimed_display || formatMinutesZh(detail.runs[0].timing.claimed_elapsed_seconds))}
                      </strong>
                    </div>
                    <div className="r6-timing-box">
                      <div className="r6-muted">等待前置</div>
                      <strong className="text-sm">{formatMinutesZh(detail.runs[0].timing.waiting_dependency_seconds)}</strong>
                    </div>
                    <div className="r6-timing-box">
                      <div className="r6-muted">等待人工</div>
                      <strong className="text-sm">{formatMinutesZh(detail.runs[0].timing.waiting_human_seconds)}</strong>
                    </div>
                    <div className="r6-timing-box">
                      <div className="r6-muted">执行状态</div>
                      <strong className="text-sm">{runDisplayBadge(detail.runs[0]).label}</strong>
                      {detail.runs[0].timing.last_heartbeat_at ? (
                        <div className="r6-muted">最近心跳 <TimeTag iso={detail.runs[0].timing.last_heartbeat_at} /></div>
                      ) : !detail.runs[0].timing.heartbeat_enabled && (
                        <div className="r6-muted">未启用心跳，仅记录领取时长</div>
                      )}
                    </div>
                  </div>
                )}

                {scopeConflict && detail.preflight.held_by_task && (
                  <div className="r6-conflict-banner">
                    <div>
                      <strong style={{ color: 'rgb(var(--c-bad))' }}>写入冲突：</strong>
                      与 <strong className="r6-mono">{detail.preflight.held_by_task}</strong>（{detail.preflight.held_by}）申请同一范围 <span className="r6-mono">{detail.preflight.scope}</span>，已拦住写入申请。
                    </div>
                    {detail.preflight.held_project && detail.preflight.held_workflow && (
                      <button type="button" className="r6-btn" onClick={() => {
                        const params = new URLSearchParams({project:detail.preflight.held_project!,
                          wf:detail.preflight.held_workflow!,task:detail.preflight.held_by_task!});
                        setSearchParams(params);
                      }}>查看占用任务</button>
                    )}
                    {detail.can_approve && detail.preflight.held_project === selected.project &&
                      detail.preflight.held_workflow === detail.workflow_id && detail.preflight.held_by_task !== selected.task && (
                      <button
                        type="button"
                        className="r6-btn primary"
                        disabled={busy}
                        onClick={() => openConfirm({
                          kind: 'patch_readonly',
                          title: `调整 ${selected.task} 为只读复核`,
                          detail: `将 ${selected.task} 改为 ${detail.preflight.held_by_task} 验证完成后的只读复核（范围 ${detail.preflight.scope || detail.task.writes[0]}）。正在运行的其他任务不受影响。`,
                          heldByTask: detail.preflight.held_by_task || '',
                          scope: detail.preflight.scope || detail.task.writes[0] || '',
                        })}
                      >
                        改为 {detail.preflight.held_by_task} 完成后只读复核
                      </button>
                    )}
                  </div>
                )}

                <div>
                  <div className="text-xs font-semibold mb-2 r6-muted">人工批注与协作留言（{detail.messages.length}）</div>
                  <div className="flex flex-col gap-2 mb-2">
                    {detail.messages.length === 0 && <div className="r6-muted">暂无批注或留言。</div>}
                    {detail.messages.map(m => (
                      <div key={m.message_id} className={`r6-msg ${m.kind}`}>
                        <div className="flex flex-wrap items-center justify-between gap-2">
                          <span>
                            <strong>{m.from_task || m.sender_label} → {m.to_task}</strong>
                            <span className="r6-muted ml-2"><TimeTag iso={m.created_at} mode="time" /></span>
                          </span>
                          <span className={`r6-pill ${m.status === 'unread' ? 'waiting' : 'accepted'}`}>
                            {m.status === 'unread' ? '待 Agent 读取' : 'Agent 已读取'}
                          </span>
                        </div>
                        <div className="mt-0.5">{m.body}</div>
                      </div>
                    ))}
                  </div>
                  <form onSubmit={handleSendMessage} className="flex flex-wrap gap-2">
                    <input
                      className="r6-input flex-1 min-w-[200px]"
                      required
                      aria-label="人工批注或留言内容"
                      placeholder="写下批注、修改意见或约束说明（持久化供 Agent 下次访问 MCP 时读取）..."
                      value={msgText}
                      onChange={e => setMsgText(e.target.value)}
                      enterKeyHint="send"
                    />
                    <button type="submit" className="r6-btn primary" aria-busy={busy} disabled={busy}>保存批注</button>
                  </form>
                  <div className="r6-muted mt-1">以上反馈已持久化，外部 Agent 下次通过 MCP 拉取交接包或变更时将自动发现（面板不会主动唤醒 Agent）。</div>
                </div>

                {detail.submissions.length > 0 && (
                  <div>
                    <div className="text-xs font-semibold mb-2 r6-muted">提交与验证（{detail.submissions.length}）</div>
                    <div className="flex flex-col gap-2">
                      {detail.submissions.slice(0, 3).map(s => (
                        <div key={s.submission_id} className="r6-handoff-item">
                          <div className="flex flex-wrap items-center justify-between gap-2">
                            <strong className="text-sm">{s.summary}</strong>
                            <span className={`r6-pill ${s.accepted_status === 'accepted' ? 'accepted' : s.accepted_status === 'returned' ? 'returned' : s.verification_status === 'verified' ? 'verified' : 'unknown'}`}>
                              {s.accepted_status === 'accepted' ? '已验收' : s.accepted_status === 'returned' ? '已退回' : s.verification_status === 'verified' ? '已验证' : '已提交'}
                            </span>
                          </div>
                          {s.downloads?.map(file => (
                            <a key={file.artifact_id} className="r6-download" download
                              href={`/api/v1/r6/artifacts/${encodeURIComponent(file.artifact_id)}/download?version=${encodeURIComponent(file.version)}`}>
                              <strong>下载 {file.filename}</strong>
                              <span className="r6-muted">v{file.version} · {file.size_bytes.toLocaleString()} 字节</span>
                            </a>
                          ))}
                          {s.verification_evidence && <div className="r6-muted">验证依据：{s.verification_evidence}</div>}
                          {(detail.can_accept ?? detail.can_approve) && s.accepted_status === 'pending' && (
                            <div className="flex gap-2">
                              <button
                                type="button"
                                className="r6-btn primary"
                                disabled={busy}
                                onClick={() => openConfirm({
                                  kind: 'submission_accept',
                                  title: '确认验收通过',
                                  detail: `验收通过提交「${s.summary}」后，依赖验收条件的下游任务将可领取。`,
                                  submissionId: s.submission_id,
                                })}
                              >
                                验收通过
                              </button>
                              <button
                                type="button"
                                className="r6-btn danger"
                                disabled={busy}
                                onClick={() => openConfirm({
                                  kind: 'submission_return',
                                  title: '退回返工',
                                  detail: `退回提交「${s.summary}」，请说明需要补充的证据或修改项。`,
                                  submissionId: s.submission_id,
                                })}
                              >
                                退回返工
                              </button>
                            </div>
                          )}
                        </div>
                      ))}
                    </div>
                  </div>
                )}
              </div>
            )}
          </section>
        )}

        {/* Filtered state list (when user clicks a chip in the 6-state bar) */}
        {data && stateFilter && (
          <section className="r6-card" aria-label="按状态筛选的任务">
            <div className="r6-card-head">
              <div className="r6-card-title">
                状态筛选：{SIX_STATE_META.find(m => m.key === stateFilter)?.label || stateFilter}
                <span className="r6-muted font-normal">{filteredTasks.length} 项任务</span>
              </div>
              <button type="button" className="r6-btn r6-btn-sm" onClick={() => setStateFilter('')}>显示全部</button>
            </div>
            {filteredTasks.length === 0 ? (
              <div className="r6-muted">当前没有处于该状态的任务。</div>
            ) : (
              <div className="flex flex-col gap-2">
                {filteredTasks.map(t => (
                  <button
                    key={`${t.project_slug}/${t.workflow_id}/${t.task_id}`}
                    type="button"
                    className="r6-list-item text-left"
                    onClick={() => openTask(t.project_slug, t.workflow_id, t.task_id)}
                  >
                    <div className="flex flex-wrap items-center justify-between gap-2">
                      <span><strong>{t.project_name}</strong> · <span className="r6-mono">{t.task_id}</span> {t.title}</span>
                      <span className="flex items-center gap-1.5">
                        {Boolean(t.unread_feedback_count) && <span className="r6-pill waiting">{t.unread_feedback_count} 条待读批注</span>}
                        <span className={`r6-pill ${t.display_state || 'unknown'}`}>{SIX_STATE_META.find(m => m.key === t.display_state)?.label || t.display_state}</span>
                      </span>
                    </div>
                  </button>
                ))}
              </div>
            )}
          </section>
        )}

        {/* Active Agents table (strictly separating claimed vs working vs unknown) */}
        {data && (
          <section className="r6-card" aria-label="任务领取与执行状态">
            <div className="r6-card-head">
              <div className="r6-card-title">
                <span className={`r6-dot ${data.active_runs.some(r => r.display_state === 'working') ? 'ok' : data.active_runs.some(r => r.display_state === 'claimed') ? 'info' : 'unknown'}`} />
                任务领取与执行状态 <span className="r6-muted font-normal">{filteredRuns.length} 条记录</span>
              </div>
              <button type="button" className="r6-link-btn" onClick={() => setMcpOpen(true)}>
                查看 MCP 接入配置
              </button>
            </div>

            {filteredRuns.length === 0 ? (
              <div className="r6-muted py-4">当前没有匹配条件的已领取或执行中任务。外部 Agent 通过 MCP 主动发现与领取后将显示在此。</div>
            ) : (
              <div className="r6-table-scroll">
                <table className="r6-runs-table">
                  <thead>
                    <tr>
                      <th>执行者</th>
                      <th>项目与任务依据</th>
                      <th>当前状态与动作</th>
                      <th>工作 / 领取时长</th>
                      <th>任务期限</th>
                      <th>最近回报</th>
                    </tr>
                  </thead>
                  <tbody>
                    {filteredRuns.map(run => {
                      const lm = runDisplayBadge(run);
                      const countdown = formatDueCountdown(run.due || run.eta || '');
                      const isClaimedOnly = (run.display_state || run.status) === 'claimed';
                      return (
                        <tr
                          key={run.run_id}
                          className="r6-row-btn"
                          tabIndex={0}
                          onClick={() => openTask(run.project_slug, run.workflow_id, run.task_id)}
                          onKeyDown={e => {
                            if (e.key === 'Enter' || e.key === ' ') {
                              e.preventDefault();
                              openTask(run.project_slug, run.workflow_id, run.task_id);
                            }
                          }}
                        >
                          <td>
                            <div className="r6-actor-cell">
                              <span className="r6-actor-badge" aria-hidden="true">{actorInitial(run.actor_label)}</span>
                              <div>
                                <div className="font-semibold">{run.actor_label}</div>
                                <span className={`r6-pill ${lm.pill} mt-1`}>
                                  <span className={`r6-dot ${lm.dot}`} />{lm.label}
                                </span>
                              </div>
                            </div>
                          </td>
                          <td>
                            <div><strong>{run.project_name || run.project_slug}</strong> <span className="r6-mono">{run.task_id}</span></div>
                            <div className="r6-muted">{readableBasis(run)}</div>
                          </td>
                          <td>
                            <div>{isClaimedOnly ? '已领取，尚未上报开工动作' : run.current_action}</div>
                            <div className="r6-muted">{run.task_title}</div>
                          </td>
                          <td>
                            <div className="font-semibold">
                              {isClaimedOnly
                                ? '有效工作 0 分'
                                : (run.timing.heartbeat_enabled
                                  ? `工作 ${run.timing.active_display}`
                                  : run.timing.active_display)}
                            </div>
                            <div className="r6-muted">
                              {run.timing.claimed_display || `已领取 ${Math.floor(run.timing.claimed_elapsed_seconds / 60)} 分`}
                              {run.timing.waiting_dependency_seconds + run.timing.waiting_human_seconds > 0
                                ? ` · 等待 ${formatMinutesZh(run.timing.waiting_dependency_seconds + run.timing.waiting_human_seconds)}`
                                : ''}
                            </div>
                          </td>
                          <td>
                            <div className={countdown.overdue ? 'font-semibold' : ''} style={countdown.overdue ? { color: 'rgb(var(--c-bad))' } : undefined}>
                              <TimeTag iso={run.due || run.eta} mode="short" />
                            </div>
                            <div className="r6-muted">{countdown.text}</div>
                          </td>
                          <td>
                            <button
                              type="button"
                              className="r6-row-action r6-muted"
                              onClick={e => { e.stopPropagation(); openTask(run.project_slug, run.workflow_id, run.task_id); }}
                            >
                              {formatAgo(run.timing.last_report_ago_seconds)} ›
                            </button>
                          </td>
                        </tr>
                      );
                    })}
                  </tbody>
                </table>
              </div>
            )}
          </section>
        )}

        {/* Diagrams use the available width. Lists can share a row with handoffs. */}
        {data && (
          <div className={`r6-two-col ${wideGraph || data.handoffs.length === 0 ? 'is-wide' : ''}`}>
            <section id="workflow" className="r6-card" aria-label="依赖与冲突">
              <div className="r6-card-head">
                <div className="r6-card-title">依赖与冲突</div>
                <div className="flex flex-wrap items-center gap-2">
                  {finished.length > 0 && <button type="button" className="r6-btn r6-btn-sm"
                    disabled={busy} onClick={() => cleanup(finished)}>清理已验收临时任务（{finished.length}）</button>}
                  {data.conflicts.length > 0 && (
                    <span className="r6-pill conflict">⚠ {data.conflicts.length} 处冲突</span>
                  )}
                  {activeWorkflow && <Link className="r6-link-btn" to={`/projects/${activeWorkflow.project_slug}?wf=${encodeURIComponent(activeWorkflow.workflow_id)}#requirements`}>需求图 ↗</Link>}
                  {activeWorkflow && (
                    <Link className="r6-muted hover:underline" to={`/projects/${activeWorkflow.project_slug}?wf=${encodeURIComponent(activeWorkflow.workflow_id)}#architecture`}>
                      {activeWorkflow.project_name} · 项目架构 ↗
                    </Link>
                  )}
                </div>
              </div>

              {data.workflows.length > 1 && (
                <div className="r6-wf-tabs" role="tablist" aria-label="切换工作流">
                  {data.workflows.map(wf => {
                    const key = `${wf.project_slug}/${wf.workflow_id}`;
                    const isActive = activeWorkflow && `${activeWorkflow.project_slug}/${activeWorkflow.workflow_id}` === key;
                    const hasConflict = data.conflicts.some(c => c.project_slug === wf.project_slug && c.workflow_id === wf.workflow_id);
                    return (
                      <button
                        key={key}
                        type="button"
                        role="tab"
                        aria-selected={Boolean(isActive)}
                        className={`r6-btn r6-btn-sm ${isActive ? 'primary' : ''}`}
                        onClick={() => { setActiveWfKey(key); setWideGraph(true); }}
                      >
                        {wf.project_name} · {wf.title || wf.workflow_id}
                        {hasConflict ? ' ⚠' : ''}
                      </button>
                    );
                  })}
                </div>
              )}

              {!activeWorkflow ? (
                <div className="r6-muted">尚无工作流。外部 Agent 可通过 <code className="r6-mono">loomind_workflow</code> 提交 Mermaid 或 JSON 任务图。</div>
              ) : (
                <WorkflowGraph
                  key={`${activeWorkflow.project_slug}/${activeWorkflow.workflow_id}`}
                  workflow={activeWorkflow}
                  selectedTaskId={selected && selected.project === activeWorkflow.project_slug && selected.wf === activeWorkflow.workflow_id ? selected.task : ''}
                  onSelectTask={handleSelectTaskCard}
                  onModeChange={m => setWideGraph(m === 'full' || m === 'focus')}
                />
              )}
            </section>

            {data.handoffs.length === 0 ? (
              <div className="r6-empty-handoff-bar" aria-label="成果交接">
                <span><strong>成果交接</strong> · 暂无待接收交接记录</span>
                <span>上游任务提交并满足依赖条件后会自动生成交接单。</span>
              </div>
            ) : (
              <section className="r6-card" aria-label="成果交接">
                <div className="r6-card-head">
                  <div className="r6-card-title">成果交接</div>
                  <span className="r6-muted">{data.handoffs.length} 条记录</span>
                </div>
                <div className="flex flex-col gap-3">
                  {data.handoffs.map(hf => (
                    <div key={hf.handoff_id} className="r6-handoff-item">
                      <div className="flex flex-wrap items-center justify-between gap-2 text-xs r6-muted">
                        <span>{hf.source_project_name} · {hf.source_task || '外部'} → {hf.target_task}</span>
                        <span className={`r6-pill ${hf.status === 'accepted' ? 'accepted' : hf.status === 'unavailable' ? 'conflict' : 'waiting'}`}>
                          {hf.status === 'accepted' ? '已接收' : hf.status === 'unavailable' ? '不可用' : '可接收'}
                        </span>
                      </div>
                      <div className="text-sm font-medium">{hf.summary}</div>
                      {hf.limitations && <div className="r6-muted">限制：{hf.limitations}</div>}
                      <div className="flex flex-wrap items-center justify-between gap-2">
                        <span className="r6-muted"><TimeTag iso={hf.created_at} mode="datetime" /></span>
                        {hf.status === 'available' && (
                          <button type="button" className="r6-btn primary r6-btn-sm" disabled={busy} onClick={() => handleAck(hf.handoff_id, hf.target_task)}>
                            确认接收
                          </button>
                        )}
                      </div>
                    </div>
                  ))}
                </div>
              </section>
            )}
          </div>
        )}

        {/* Collapsible real-time AI/MCP event stream */}
        {data && (
          <section className="r6-card" aria-label="AI 与 MCP 实时调用动态">
            <div className="r6-card-head" style={{ marginBottom: showEvents ? 12 : 0 }}>
              <div className="r6-card-title">
                AI / MCP 实时调用动态
                <span className="r6-muted font-normal">{events.length} 条最近事件</span>
              </div>
              <button type="button" className="r6-btn r6-btn-sm" onClick={() => setShowEvents(v => !v)}>
                {showEvents ? '收起' : '展开'}
              </button>
            </div>
            {showEvents && (
              events.length === 0 ? (
                <div className="r6-muted">暂无 MCP 调用事件。</div>
              ) : (
                <div className="r6-event-feed">
                  {events.map(ev => (
                    <div key={ev.seq} className="r6-event-row">
                      <span>
                        <span className="r6-mono r6-muted mr-2">{ev.project_name}{ev.task_id ? ` / ${ev.task_id}` : ''}</span>
                        <strong>{ev.actor_label || '系统'}</strong>
                        <span className="ml-2">{ev.summary}</span>
                      </span>
                      <span className="r6-muted"><TimeTag iso={ev.created_at} mode="time" /></span>
                    </div>
                  ))}
                </div>
              )
            )}
          </section>
        )}

        {/* Secondary R5 instruction & proposal inbox (preserved!) */}
        {showInbox && (
          <section className="r6-card" aria-label="指令与提案">
            <CollaborationInbox />
          </section>
        )}
      </div>

      {/* Real AI / MCP Bridge Dialog */}
      <McpBridgeDialog open={mcpOpen} onClose={() => setMcpOpen(false)} />

      {/* Native <dialog> for persisting human collaboration notes */}
      <dialog ref={createDialogRef} className="r6-dialog" aria-labelledby="r6-new-task-title">
        <div className="r6-dialog-head">
          <h2 id="r6-new-task-title" className="text-base font-semibold">登记人工协作备忘</h2>
          <button type="button" className="r6-btn" onClick={() => createDialogRef.current?.close()}>取消</button>
        </div>
        <p className="r6-muted mb-3">
          备忘将持久化到项目协作收件箱，外部 Agent 下次通过 MCP 访问时将自动发现；面板不会主动唤醒、启动或调度外部 Agent。
        </p>
        <form onSubmit={handleCreateTaskRequest} className="flex flex-col gap-3">
          <label className="flex flex-col gap-1 text-sm">
            <span>所属项目（可选）</span>
            <select className="r6-select" value={newProj} onChange={e => setNewProj(e.target.value)}>
              <option value="">不限定项目</option>
              {(data?.projects || []).map(p => <option key={p.slug} value={p.slug}>{p.name}</option>)}
            </select>
          </label>
          <label className="flex flex-col gap-1 text-sm">
            <span>需求备注 / 验收关注点</span>
            <textarea
              className="r6-textarea"
              required
              placeholder="例如：希望本周内确认双屏预览边界，需要保留可复现的样图证据"
              value={newText}
              onChange={e => setNewText(e.target.value)}
            />
          </label>
          {createErr && <div className="text-xs" style={{ color: 'rgb(var(--c-bad))' }}>{createErr}</div>}
          <div className="r6-dialog-actions">
            <button type="button" className="r6-btn" onClick={() => createDialogRef.current?.close()}>取消</button>
            <button type="submit" className="r6-btn primary" aria-busy={busy} disabled={busy}>保存备忘</button>
          </div>
        </form>
      </dialog>

      {/* Native <dialog> for high-risk confirmations */}
      <dialog ref={confirmDialogRef} className="r6-dialog" aria-labelledby="r6-confirm-title">
        <div className="r6-dialog-head">
          <h2 id="r6-confirm-title" className="text-base font-semibold">{confirmState?.title || '确认操作'}</h2>
          <button type="button" className="r6-btn" onClick={() => confirmDialogRef.current?.close()}>取消</button>
        </div>
        <p className="text-sm mb-3">{confirmState?.detail}</p>
        {confirmError && <div role="alert" className="text-sm r7-warn">{confirmError}</div>}
        <form onSubmit={executeConfirm} className="flex flex-col gap-3">
          {(confirmState?.kind === 'submission_return' || confirmState?.kind === 'draft_reject' || confirmState?.kind === 'submission_accept') && (
            <label className="flex flex-col gap-1 text-sm">
              <span>{confirmState.kind === 'submission_return' ? '退回原因（必填）' : '备注（可选）'}</span>
              <textarea
                className="r6-textarea"
                required={confirmState.kind === 'submission_return'}
                placeholder={confirmState.kind === 'submission_return' ? '说明需要补充的证据或问题...' : '补充确认说明...'}
                value={confirmReason}
                onChange={e => setConfirmReason(e.target.value)}
              />
            </label>
          )}
          <div className="r6-dialog-actions">
            <button type="button" className="r6-btn" onClick={() => confirmDialogRef.current?.close()}>取消</button>
            <button
              type="submit"
              className={`r6-btn ${confirmState?.kind === 'cleanup' || confirmState?.kind === 'submission_return' || confirmState?.kind === 'draft_reject' ? 'danger' : 'primary'}`}
              aria-busy={busy}
              disabled={busy}
            >
              确认执行
            </button>
          </div>
        </form>
      </dialog>
    </Layout>
  );
}
