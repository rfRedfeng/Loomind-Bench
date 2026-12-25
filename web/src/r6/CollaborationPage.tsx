import { useCallback, useEffect, useMemo, useRef, useState, type FormEvent } from 'react';
import { Link, useSearchParams } from 'react-router-dom';
import Layout from '../components/Layout';
import { ErrorBox, Loading } from '../components/States';
import { useLiveRefresh } from '../hooks/useLiveRefresh';
import CollaborationInbox from '../r5/CollaborationInbox';
import { r6Api, type R6Collaboration, type R6Draft, type R6TaskCard, type R6TaskDetail } from './api';
import McpBridgeDialog from './McpBridgeDialog';
import { TimeTag, formatAgo, formatDueCountdown, formatMinutesZh } from './time';
import WorkflowGraph from './WorkflowGraph';
import './r6.css';

function livenessMeta(liveness: string) {
  if (liveness === 'live') return { dot: 'ok', pill: 'working', label: '工作中' };
  if (liveness === 'unknown') return { dot: 'unknown', pill: 'unknown', label: '状态未知' };
  if (liveness === 'expired') return { dot: 'bad', pill: 'conflict', label: '租期过期' };
  // unmonitored => neutral, NEVER green!
  return { dot: 'unknown', pill: 'unmonitored', label: '无心跳' };
}

function actorInitial(label: string): string {
  const s = (label || 'A').trim();
  return s.slice(0, 2).toUpperCase();
}

type ConfirmState =
  | { kind: 'patch_readonly'; title: string; detail: string; heldByTask: string; scope: string }
  | { kind: 'draft_approve'; title: string; detail: string; draft: R6Draft }
  | { kind: 'draft_reject'; title: string; detail: string; draft: R6Draft }
  | { kind: 'submission_accept'; title: string; detail: string; submissionId: string }
  | { kind: 'submission_return'; title: string; detail: string; submissionId: string };

export default function CollaborationPage() {
  const [searchParams, setSearchParams] = useSearchParams();
  const initialProject = searchParams.get('project') || '';
  const initialTask = searchParams.get('task') || '';
  const initialWf = searchParams.get('wf') || '';

  const [projectFilter, setProjectFilter] = useState(initialProject);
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
  const [copiedTask, setCopiedTask] = useState(false);
  const [activeWfKey, setActiveWfKey] = useState('');
  const [wideGraph, setWideGraph] = useState(false);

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

  const load = useCallback(async () => {
    try {
      setError('');
      const res = await r6Api.collaboration(projectFilter);
      setData(res);
      // Also refresh currently opened task drawer on live SSE updates
      const cur = selectedRef.current;
      if (cur) {
        r6Api.taskDetail(cur.project, cur.task, cur.wf).then(setDetail).catch(() => {});
      }
    } catch (e) {
      setError(e instanceof Error ? e.message : '加载协作视图失败');
    }
  }, [projectFilter]);

  useEffect(() => { load(); }, [load]);
  // Live SSE refresh via /api/v1/stream — external AI/MCP actions update the UI automatically!
  useLiveRefresh(load, true);

  const openTask = useCallback(async (project: string, wf: string, task: string) => {
    setSelected({ project, wf, task });
    setActiveWfKey(`${project}/${wf}`);
    setDetailErr('');
    setActionNote('');
    try {
      const res = await r6Api.taskDetail(project, task, wf);
      setDetail(res);
    } catch (e) {
      setDetail(null);
      setDetailErr(e instanceof Error ? e.message : '读取任务详情失败');
    }
  }, []);

  // Support deep linking from Project / Idea / Schedule pages
  useEffect(() => {
    if (initialProject && initialTask && !selected) {
      openTask(initialProject, initialWf, initialTask);
    }
  }, [initialProject, initialTask, initialWf, selected, openTask]);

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

  const openConfirm = (state: ConfirmState) => {
    setConfirmState(state);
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
      if (confirmState.kind === 'patch_readonly' && detail && selected) {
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
      if (selected) setDetailErr(msg);
      else setError(msg);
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

  const handleCopyTaskPrompt = async () => {
    if (!detail || !selected) return;
    const mcpUrl = `${window.location.origin}/mcp`;
    const prompt = [
      `请连接 Loomind-Bench MCP：${mcpUrl}`,
      `接手任务：project_slug="${selected.project}", workflow_id="${selected.wf}", task_id="${selected.task}"（${detail.task.title}）`,
      `1. 先调用 loomind_work(action="resume_pack", project_slug="${selected.project}", workflow_id="${selected.wf}", task_id="${selected.task}") 获取交接上下文`,
      `2. 调用 loomind_work(action="preflight", ...) 确认可领取后再 claim`,
      `3. 执行期间用 progress 上报真实进展，完成后用 submit 提交产物与验证依据`,
    ].join('\n');
    try {
      await navigator.clipboard.writeText(prompt);
      setCopiedTask(true);
      window.setTimeout(() => setCopiedTask(false), 2000);
    } catch {
      setActionNote('无法访问剪贴板，请检查浏览器权限');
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
    setProjectFilter(slug);
    const next = new URLSearchParams(searchParams);
    if (slug) next.set('project', slug);
    else next.delete('project');
    setSearchParams(next, { replace: true });
  };

  const events = data?.recent_events || [];

  return (
    <Layout
      title="协作"
      actions={
        <div className="flex flex-wrap items-center gap-2">
          <button
            type="button"
            className="r6-mcp-pill"
            onClick={() => setMcpOpen(true)}
            title="查看 MCP 接入配置与真实握手测试"
          >
            <span className="r6-dot ok" aria-hidden="true" />
            <span>MCP 已就绪 · /mcp</span>
          </button>
          <button type="button" className="r6-btn" onClick={() => setShowInbox(v => !v)}>
            {showInbox ? '收起指令' : '指令与提案'}
          </button>
          <button
            type="button"
            className="r6-btn primary"
            onClick={() => {
              setNewProj(projectFilter || data?.projects[0]?.slug || '');
              setCreateErr('');
              createDialogRef.current?.showModal();
            }}
          >
            + 发布任务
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
            <button type="button" className="r6-btn" onClick={load}>刷新</button>
          </div>
          {data && (
            <span className="r6-muted">
              实时同步 · 快照 <TimeTag iso={data.snapshot_at} mode="time" />
            </span>
          )}
        </div>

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
                    新增 {draft.diff.added_tasks.length} / 变更 {draft.diff.changed_tasks.length} / 移除 {draft.diff.removed_tasks.length} 任务
                    {draft.diff.preserved_runs.length > 0 && ` · 保留执行中: ${draft.diff.preserved_runs.join(', ')}`}
                    {draft.diff.impacted_runs.length > 0 && ` · 受影响执行: ${draft.diff.impacted_runs.join(', ')}`}
                  </div>
                  {Object.keys(draft.incomplete_fields).length > 0 && (
                    <div className="text-xs" style={{ color: 'rgb(var(--c-warn))' }}>
                      缺项：{Object.entries(draft.incomplete_fields).map(([k, v]) => `${k}(${v.join('/')})`).join('、')}
                    </div>
                  )}
                  {data.can_approve && (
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
          <section className="r6-drawer" aria-label="任务详情">
            <div className="r6-card-head">
              <div className="flex flex-wrap items-center gap-2">
                <Link className="r6-muted hover:underline" to={`/projects/${selected.project}`}>
                  {detail?.project_name || selected.project} ↗
                </Link>
                <span className="r6-mono font-semibold">{selected.task}</span>
                <strong>{detail?.task.title || ''}</strong>
                {detail && (
                  <span className={`r6-pill ${detail.preflight.state === 'conflict' && detail.preflight.held_by_task !== selected.task ? 'conflict' : detail.preflight.state === 'waiting_dependency' ? 'waiting' : 'unknown'}`}>
                    {detail.preflight.state === 'conflict' && detail.preflight.held_by_task !== selected.task ? '⚠ 写入冲突' : detail.preflight.state === 'waiting_dependency' ? '等待前置' : detail.task.status}
                  </span>
                )}
              </div>
              <div className="flex flex-wrap gap-2">
                {detail && (
                  <button type="button" className="r6-btn r6-btn-sm" onClick={handleCopyTaskPrompt}>
                    {copiedTask ? '已复制指令' : '复制给 AI 执行'}
                  </button>
                )}
                <button type="button" className="r6-btn r6-btn-sm" onClick={() => { setSelected(null); setDetail(null); setActionNote(''); }}>收起</button>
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
                      <strong className="text-sm">{livenessMeta(detail.runs[0].liveness).label}</strong>
                    </div>
                  </div>
                )}

                {detail.preflight.state === 'conflict' && detail.preflight.held_by_task && detail.preflight.held_by_task !== selected.task && (
                  <div className="r6-conflict-banner">
                    <div>
                      <strong style={{ color: 'rgb(var(--c-bad))' }}>写入冲突：</strong>
                      与 <strong className="r6-mono">{detail.preflight.held_by_task}</strong>（{detail.preflight.held_by}）申请同一范围 <span className="r6-mono">{detail.preflight.scope}</span>，已拦住写入申请。
                    </div>
                    {detail.can_approve && (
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
                  <div className="text-xs font-semibold mb-2 r6-muted">任务间留言（{detail.messages.length}）</div>
                  <div className="flex flex-col gap-2 mb-2">
                    {detail.messages.length === 0 && <div className="r6-muted">暂无留言。</div>}
                    {detail.messages.map(m => (
                      <div key={m.message_id} className={`r6-msg ${m.kind}`}>
                        <strong>{m.from_task || m.sender_label} → {m.to_task}</strong>
                        <span className="r6-muted ml-2">
                          <TimeTag iso={m.created_at} mode="time" /> · {m.status}
                        </span>
                        <div className="mt-0.5">{m.body}</div>
                      </div>
                    ))}
                  </div>
                  <form onSubmit={handleSendMessage} className="flex flex-wrap gap-2">
                    <input
                      className="r6-input flex-1 min-w-[200px]"
                      required
                      aria-label="任务留言内容"
                      placeholder="写下协作留言或协调说明..."
                      value={msgText}
                      onChange={e => setMsgText(e.target.value)}
                      enterKeyHint="send"
                    />
                    <button type="submit" className="r6-btn primary" aria-busy={busy} disabled={busy}>发送留言</button>
                  </form>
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
                          {s.verification_evidence && <div className="r6-muted">验证依据：{s.verification_evidence}</div>}
                          {detail.can_approve && s.accepted_status === 'pending' && (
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

        {/* Active Agents table */}
        {data && (
          <section className="r6-card" aria-label="正在工作的 Agent">
            <div className="r6-card-head">
              <div className="r6-card-title">
                <span className={`r6-dot ${data.active_runs.some(r => r.liveness === 'live') ? 'ok' : 'unknown'}`} />
                正在工作 <span className="r6-muted font-normal">{data.active_runs.length} 个 Agent</span>
              </div>
              <button type="button" className="r6-link-btn" onClick={() => setMcpOpen(true)}>
                连接外部 Agent →
              </button>
            </div>

            {data.active_runs.length === 0 ? (
              <div className="r6-muted py-4">当前没有执行中的 Agent。可点击右上角「MCP 已就绪」复制配置给外部 AI。</div>
            ) : (
              <div className="r6-table-scroll">
                <table className="r6-runs-table">
                  <thead>
                    <tr>
                      <th>执行者</th>
                      <th>项目 / 任务依据</th>
                      <th>当前动作</th>
                      <th>已执行</th>
                      <th>今日截止</th>
                      <th>最近回报</th>
                    </tr>
                  </thead>
                  <tbody>
                    {data.active_runs.map(run => {
                      const lm = livenessMeta(run.liveness);
                      const countdown = formatDueCountdown(run.due || run.eta || '');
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
                            <div className="r6-muted">{run.workflow_id} v{run.workflow_revision}</div>
                          </td>
                          <td>
                            <div>{run.current_action}</div>
                            <div className="r6-muted">{run.task_title}</div>
                          </td>
                          <td>
                            <div className="font-semibold">
                              {run.timing.heartbeat_enabled
                                ? run.timing.active_display
                                : (run.timing.claimed_display || `已领取 ${Math.floor(run.timing.claimed_elapsed_seconds / 60)} 分`)}
                            </div>
                            <div className="r6-muted">
                              {run.timing.waiting_dependency_seconds + run.timing.waiting_human_seconds > 0
                                ? `等待 ${formatMinutesZh(run.timing.waiting_dependency_seconds + run.timing.waiting_human_seconds)}`
                                : (<>领取 <TimeTag iso={run.started_at} mode="time" /></>)}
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

        {/* Two-column (auto-expands to full width when user toggles "整图"!) */}
        {data && (
          <div className={`r6-two-col ${wideGraph ? 'is-wide' : ''}`}>
            <section className="r6-card" aria-label="依赖与冲突">
              <div className="r6-card-head">
                <div className="r6-card-title">依赖与冲突</div>
                <div className="flex flex-wrap items-center gap-2">
                  {data.conflicts.length > 0 && (
                    <span className="r6-pill conflict">⚠ {data.conflicts.length} 处冲突</span>
                  )}
                  {activeWorkflow && (
                    <Link className="r6-muted hover:underline" to={`/projects/${activeWorkflow.project_slug}`}>
                      {activeWorkflow.project_name} ↗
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
                        onClick={() => { setActiveWfKey(key); setWideGraph(false); }}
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
                  onModeChange={m => setWideGraph(m === 'full')}
                />
              )}
            </section>

            <section className="r6-card" aria-label="成果交接">
              <div className="r6-card-head">
                <div className="r6-card-title">成果交接</div>
                <span className="r6-muted">{data.handoffs.length} 条记录</span>
              </div>
              {data.handoffs.length === 0 ? (
                <div className="r6-muted">尚无交接记录。上游任务提交并满足依赖条件后自动生成。</div>
              ) : (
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
              )}
            </section>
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
      <McpBridgeDialog open={mcpOpen} onClose={() => setMcpOpen(false)} projectSlug={projectFilter} />

      {/* Native <dialog> for creating a new task instruction */}
      <dialog ref={createDialogRef} className="r6-dialog" aria-labelledby="r6-new-task-title">
        <div className="r6-dialog-head">
          <h2 id="r6-new-task-title" className="text-base font-semibold">发布协作任务指令</h2>
          <button type="button" className="r6-btn" onClick={() => createDialogRef.current?.close()}>取消</button>
        </div>
        <p className="r6-muted mb-3">
          登记一条协作指令，外部 Agent 会通过 MCP 拉取并整理成可执行任务或工作流草案供您确认。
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
            <span>目标与交付要求</span>
            <textarea
              className="r6-textarea"
              required
              placeholder="例如：明天下午六点前完成双屏预览验证并交付演示包"
              value={newText}
              onChange={e => setNewText(e.target.value)}
            />
          </label>
          {createErr && <div className="text-xs" style={{ color: 'rgb(var(--c-bad))' }}>{createErr}</div>}
          <div className="r6-dialog-actions">
            <button type="button" className="r6-btn" onClick={() => createDialogRef.current?.close()}>取消</button>
            <button type="submit" className="r6-btn primary" aria-busy={busy} disabled={busy}>提交指令</button>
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
              className={`r6-btn ${confirmState?.kind === 'submission_return' || confirmState?.kind === 'draft_reject' ? 'danger' : 'primary'}`}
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
