import { useState } from 'react';
import { r5Api, newRequestId, type R5Proposal } from './api';
import { Icon } from './ui';

const CREATE_KEYS = ['name', 'owner', 'deliverable_title', 'due_delivery', 'due_review', 'overview_md', 'brief_md'];
const UPDATE_POOL = ['due_delivery', 'due_review', 'owner', 'overview_md', 'brief_md'];
const LABELS: Record<string, string> = {
  name: '项目 / 面板名称',
  owner: '负责人',
  deliverable_title: '交付物',
  due_delivery: '交付期限',
  due_review: '审阅期限',
  overview_md: '项目概述',
  brief_md: '当前简报',
};

function initialValues(proposal: R5Proposal): Record<string, string> {
  const values: Record<string, string> = {};
  for (const [key, value] of Object.entries(proposal.fields || {})) {
    if (key === 'existing_conflict_slug' || key === 'template') continue;
    values[key] = value == null ? '' : String(value);
  }
  return values;
}

export default function ProposalCard({ proposal, onChanged }: { proposal: R5Proposal; onChanged: () => void }) {
  const isCreate = proposal.kind === 'create_project';
  const allowedKeys = isCreate ? CREATE_KEYS : UPDATE_POOL.filter((key) => key in (proposal.fields || {}));
  const [values, setValues] = useState<Record<string, string>>(() => initialValues(proposal));
  const [busy, setBusy] = useState('');
  const [error, setError] = useState('');
  const [notice, setNotice] = useState('');

  const setValue = (key: string, value: string) => setValues((prev) => ({ ...prev, [key]: value }));

  const confirm = async () => {
    if (busy) return;
    if (isCreate && !values.name?.trim()) { setError('请填写项目名称。'); return; }
    setBusy('confirm'); setError(''); setNotice('');
    const fields: Record<string, string> = {};
    for (const key of allowedKeys) {
      if (key in values) fields[key] = (values[key] || '').trim();
    }
    try {
      const res = await r5Api.confirmProposal(proposal.id, {
        fields, expected_revision: proposal.revision, request_id: newRequestId('confirm'),
      });
      const slug = String(res.result?.project_slug || proposal.project_slug || '');
      setNotice(isCreate ? `已创建项目${slug ? ` ${slug}` : ''}。` : '已写入更新。');
      onChanged();
    } catch (err) {
      setError((err as Error).message || '确认失败');
    } finally {
      setBusy('');
    }
  };

  const cancel = async () => {
    if (busy) return;
    setBusy('cancel'); setError('');
    try {
      await r5Api.cancelProposal(proposal.id);
      setNotice('已取消提案。');
      onChanged();
    } catch (err) {
      setError((err as Error).message || '取消失败');
    } finally {
      setBusy('');
    }
  };

  const title = isCreate ? '新建项目提案' : '更新项目提案';
  const target = isCreate ? String(values.name || proposal.title || '') : (proposal.project_slug || proposal.title);
  return (
    <section className="r5-proposal-card" aria-label={`${title}：${target}`}>
      <div className="r5-proposal-head">
        <div>
          <span className="r5-pill r5-pill-warn"><Icon name="doc" size={12} />{title}</span>
          <h3>{target || '待命名项目'}</h3>
        </div>
        <span className="r5-proposal-meta">提案 {proposal.id.slice(-6)} · 待确认</span>
      </div>
      {proposal.sources?.length > 0 && (
        <div className="r5-proposal-sources">
          <span className="r5-kicker">来源</span>
          {proposal.sources.slice(0, 3).map((source, idx) => (
            <p key={idx}>{source.excerpt || source.ref || '用户原话'}</p>
          ))}
        </div>
      )}
      {proposal.missing?.length > 0 && (
        <ul className="r5-proposal-missing" aria-label="待确认项">
          {proposal.missing.map((item, idx) => <li key={idx}><Icon name="info" size={13} />{item}</li>)}
        </ul>
      )}
      <form className="r5-proposal-fields" onSubmit={(e) => { e.preventDefault(); void confirm(); }} aria-busy={busy === 'confirm'}>
        {allowedKeys.map((key) => {
          const id = `proposal-${proposal.id}-${key}`;
          const isLong = key === 'overview_md' || key === 'brief_md';
          return (
            <div key={key} className={`r5-proposal-field ${isLong ? 'is-long' : ''}`}>
              <label htmlFor={id}>{LABELS[key] || key}</label>
              {isLong ? (
                <textarea id={id} className="r5-textarea" rows={3} value={values[key] || ''}
                  onChange={(e) => setValue(key, e.target.value)} disabled={Boolean(busy)} />
              ) : (
                <input id={id} className="r5-input" value={values[key] || ''}
                  placeholder={key.startsWith('due_') ? 'YYYY-MM-DD 或 YYYY-MM-DDTHH:mm+08:00' : ''}
                  onChange={(e) => setValue(key, e.target.value)} disabled={Boolean(busy)} />
              )}
            </div>
          );
        })}
        {error && <p role="alert" className="r5-inline-error">{error}</p>}
        {notice && <p role="status" className="r5-inline-note">{notice}</p>}
        <div className="r5-proposal-actions">
          <button type="submit" className="r5-btn r5-btn-accent" disabled={Boolean(busy)}>
            {busy === 'confirm' ? '写入中…' : isCreate ? '确认创建项目' : '确认更新'}
          </button>
          <button type="button" className="r5-btn r5-btn-ghost" disabled={Boolean(busy)} onClick={() => void cancel()}>
            {busy === 'cancel' ? '取消中…' : '取消提案'}
          </button>
        </div>
      </form>
    </section>
  );
}
