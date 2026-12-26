import { useEffect, useState, type FormEvent } from 'react';
import { r5Api, type R5Proposal, type R5Request } from './api';
import ProposalCard from './ProposalCard';
import { Icon } from './ui';

export default function AgentRequests({ slug, requests, proposals, canWrite, onChanged }: {
  slug?: string; requests: R5Request[]; proposals: R5Proposal[]; canWrite: boolean; onChanged: () => void;
}) {
  const [message, setMessage] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [notice, setNotice] = useState('');
  const [localRequests, setLocalRequests] = useState<R5Request[]>(requests);
  const [localProposals, setLocalProposals] = useState<R5Proposal[]>(proposals);
  const [withdrawing, setWithdrawing] = useState('');
  useEffect(() => { setLocalRequests(requests); }, [requests]);
  useEffect(() => { setLocalProposals(proposals); }, [proposals]);
  const submit = async (event: FormEvent) => {
    event.preventDefault();
    const text = message.trim();
    if (!text) { setError('请先填写协作指令。'); return; }
    if (busy) return;
    setBusy(true); setError(''); setNotice('');
    try {
      const res = await r5Api.createRequest(slug ? 'project_command' : 'create_panel', text, slug);
      setLocalRequests((prev) => [res.request, ...prev]);
      setMessage('');
      setNotice('指令已登记，等待外部 Agent 通过 MCP 领取。');
      onChanged();
    } catch (err) {
      setError((err as Error).message || '提交失败');
    } finally {
      setBusy(false);
    }
  };
  const withdraw = async (id: string) => {
    setWithdrawing(id); setError('');
    try {
      await r5Api.withdrawRequest(id);
      setLocalRequests((prev) => prev.filter((r) => r.id !== id));
      setLocalProposals((prev) => prev.filter((p) => p.request_id !== id));
      setNotice('已撤销待处理指令。');
      onChanged();
    } catch (err) {
      setError((err as Error).message || '撤销失败');
    } finally {
      setWithdrawing('');
    }
  };
  const statusText = (status: string) => status === 'claimed' ? '已由 Agent 读取' : status === 'proposed' ? '提案待确认' : '待 Agent 读取';
  return (
    <section className="r5-agent-requests" aria-label="项目协作备忘与提案">
      <h2>项目协作备忘与提案</h2>
      {canWrite && <form className="r5-request-form" onSubmit={submit} aria-busy={busy}>
        <input className="r5-request-input" aria-label="协作备忘" placeholder={slug ? "记录项目备注或修改需求（持久化供外部 Agent 下次读取）" : "记录工作区备忘（持久化供外部 Agent 下次读取）"}
          value={message} onChange={(e) => setMessage(e.target.value)} maxLength={200} disabled={!canWrite} />
        <span className="r5-request-hint">持久化留存，不会主动唤醒 Agent</span>
        <button className="r5-btn r5-btn-accent" type="submit" disabled={busy || !canWrite}>保存备忘</button>
      </form>}
      {error && <p role="alert" className="r5-inline-error">{error}</p>}
      {notice && <p role="status" className="r5-inline-note">{notice}</p>}
      {localRequests.length === 0 && <p className="r5-inline-note">暂无待处理指令。</p>}
      {localRequests.length > 0 && (
        <div className="r5-request-strip" role="status">
          <span className="r5-request-title"><Icon name="clock" size={14} />待处理指令 {localRequests.length} 条</span>
          <ul>
            {localRequests.map((r) => {
              const linked = localProposals.find((p) => p.request_id === r.id) || (r.proposal_id ? localProposals.find((p) => p.id === r.proposal_id) : null);
              const active = r.status !== 'withdrawn' && r.status !== 'processed';
              return (
                <li key={r.id}>
                  <span className="r5-request-message">{r.project_slug && <strong>{r.project_slug} · </strong>}{r.message} <em className="r5-request-state">{statusText(r.status)}</em></span>
                  <span className="r5-request-actions">
                    {linked && <a className="r5-text-btn" href={`#agent-proposal-${linked.id}`}>查看提案</a>}
                    {canWrite && active && <button type="button" className="r5-text-btn" disabled={withdrawing === r.id} onClick={() => void withdraw(r.id)}>撤销</button>}
                  </span>
                </li>
              );
            })}
          </ul>
        </div>
      )}
      {localProposals.length > 0 && (
        <div className="r5-proposal-list">
          {localProposals.map((proposal) => (
            <div key={`${proposal.id}-${proposal.revision}`} id={`agent-proposal-${proposal.id}`}>
              <ProposalCard proposal={proposal} onChanged={onChanged} />
            </div>
          ))}
        </div>
      )}
    </section>
  );
}
