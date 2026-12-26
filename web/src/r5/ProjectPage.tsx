import { useEffect, useMemo, useRef, useState, type FormEvent } from 'react';
import { Link, useLocation, useParams } from 'react-router-dom';
import { api, request } from '../api';
import Layout from '../components/Layout';
import { ErrorBox, Loading } from '../components/States';
import { useApi } from '../hooks/useApi';
import { useLiveRefresh } from '../hooks/useLiveRefresh';
import { isStatic } from '../page-system/transport';
import { r5Api, newRequestId, type DeliverableItem, type DocumentSummary, type EvidenceItem, type R5Member, type R5Project, type R5Scene } from './api';
import AgentRequests from './AgentRequests';
import { ProjectControls, DateTimeFields } from '../r8/ProjectControls';
import ProjectR6Panel from '../r6/ProjectR6Panel';
import {
  Avatar, Icon, Markdown, ProjectCover, StateMessage, dateOnly, dayDiff, dueLabel, dueState,
  dueStateLabel, formatDateTime, formatMonthDay, formatSlashDate, relativeDay, todayInZone,
} from './ui';

function NoteDialog({ open, initial, busy, error, onClose, onSave }: {
  open: boolean; initial: string; busy: boolean; error: string;
  onClose: () => void; onSave: (text: string) => void;
}) {
  const ref = useRef<HTMLDialogElement>(null);
  const [text, setText] = useState(initial);
  useEffect(() => {
    const dialog = ref.current;
    if (!dialog) return;
    if (open && !dialog.open) dialog.showModal();
    else if (!open && dialog.open) dialog.close();
  }, [open]);
  useEffect(() => { if (open) setText(initial); }, [open, initial]);
  return (
    <dialog ref={ref} className="r5-dialog" aria-labelledby="r5-note-title" onClose={onClose}
      onCancel={(e) => { e.preventDefault(); onClose(); }}>
      <form className="r5-dialog-body" onSubmit={(e) => { e.preventDefault(); onSave(text); }}>
        <div className="r5-dialog-head">
          <h2 id="r5-note-title">给样机留备注</h2>
          <button type="button" className="r5-icon-btn" aria-label="关闭备注窗口" onClick={onClose}><Icon name="close" /></button>
        </div>
        <label htmlFor="r5-note-text" className="r5-field-label">备注会随当前样机版本保存，便于复核时对照。</label>
        <textarea id="r5-note-text" className="r5-textarea" rows={4} value={text}
          onChange={(e) => setText(e.target.value)} disabled={busy} maxLength={1000}
          placeholder="例如：先保留完整构图，再对照两种尺寸的实拍。" />
        {error && <p role="alert" className="r5-inline-error">{error}</p>}
        <div className="r5-dialog-actions">
          <button type="button" className="r5-btn" onClick={onClose} disabled={busy}>取消</button>
          <button type="submit" className="r5-btn r5-btn-accent" disabled={busy} aria-busy={busy}>{busy ? '保存中…' : '保存备注'}</button>
        </div>
      </form>
    </dialog>
  );
}

function UploadDialog({ slug, open, onClose, onDone }: {
  slug: string; open: boolean; onClose: () => void; onDone: () => void;
}) {
  const ref = useRef<HTMLDialogElement>(null);
  const [file, setFile] = useState<File | null>(null);
  const [label, setLabel] = useState('');
  const [kind, setKind] = useState('actual');
  const [version, setVersion] = useState('');
  const [caption, setCaption] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  useEffect(() => {
    const dialog = ref.current;
    if (!dialog) return;
    if (open && !dialog.open) dialog.showModal();
    else if (!open && dialog.open) dialog.close();
  }, [open]);
  useEffect(() => {
    if (!open) return;
    setFile(null); setLabel(''); setKind('actual'); setVersion(''); setCaption(''); setError('');
  }, [open]);

  const readFile = (selected: File) => new Promise<string>((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => resolve(String(reader.result || ''));
    reader.onerror = () => reject(new Error('无法读取所选文件'));
    reader.readAsDataURL(selected);
  });

  const submit = async (event: FormEvent) => {
    event.preventDefault();
    if (busy) return;
    if (!file) { setError('请选择要上传的图片。'); return; }
    if (!label.trim()) { setError('请填写成果版本名称。'); return; }
    setBusy(true); setError('');
    try {
      const data = await readFile(file);
      await r5Api.uploadEvidence(slug, {
        filename: file.name, mime: file.type, data_base64: data,
        label: label.trim(), kind, version: version.trim(), caption: caption.trim(),
        request_id: newRequestId('upload'),
      });
      onDone();
      onClose();
    } catch (err) {
      setError((err as Error).message || '上传失败，原有成果版本保持不变。');
    } finally {
      setBusy(false);
    }
  };

  return (
    <dialog ref={ref} className="r5-dialog" aria-labelledby="r5-upload-title" onClose={onClose}
      onCancel={(e) => { e.preventDefault(); if (!busy) onClose(); }}>
      <form className="r5-dialog-body" onSubmit={submit} aria-busy={busy}>
        <div className="r5-dialog-head">
          <h2 id="r5-upload-title">上传成果图</h2>
          <button type="button" className="r5-icon-btn" aria-label="关闭上传窗口" onClick={onClose} disabled={busy}><Icon name="close" /></button>
        </div>
        <label className="r5-field-label" htmlFor="r5-upload-file">图片（PNG / JPEG / WebP / SVG，最大 2 MB）</label>
        <input id="r5-upload-file" className="r5-input r5-file-input" type="file" accept="image/png,image/jpeg,image/webp,image/svg+xml"
          onChange={(e) => setFile(e.target.files?.[0] || null)} disabled={busy} />
        <label className="r5-field-label" htmlFor="r5-upload-label">版本名称</label>
        <input id="r5-upload-label" className="r5-input" value={label} onChange={(e) => setLabel(e.target.value)}
          placeholder="例如：样机 R2" disabled={busy} required maxLength={120} />
        <div className="r5-dialog-grid">
          <div>
            <label className="r5-field-label" htmlFor="r5-upload-kind">类型</label>
            <select id="r5-upload-kind" className="r5-input" value={kind} onChange={(e) => setKind(e.target.value)} disabled={busy}>
              <option value="actual">实拍 / 样机</option>
              <option value="design">设计稿</option>
              <option value="target">目标图</option>
            </select>
          </div>
          <div>
            <label className="r5-field-label" htmlFor="r5-upload-version">版本号</label>
            <input id="r5-upload-version" className="r5-input" value={version} onChange={(e) => setVersion(e.target.value)} disabled={busy} maxLength={40} />
          </div>
        </div>
        <label className="r5-field-label" htmlFor="r5-upload-caption">说明</label>
        <input id="r5-upload-caption" className="r5-input" value={caption} onChange={(e) => setCaption(e.target.value)}
          placeholder="例如：12/24 · 第二次实拍" disabled={busy} maxLength={240} />
        <p className="r5-side-hint">上传会生成新的成果版本，旧版本及其验收结论保持独立，不会自动继承。</p>
        {error && <p role="alert" className="r5-inline-error">{error}</p>}
        <div className="r5-dialog-actions">
          <button type="button" className="r5-btn" onClick={onClose} disabled={busy}>取消</button>
          <button type="submit" className="r5-btn r5-btn-accent" disabled={busy} aria-busy={busy}>{busy ? '上传中…' : '上传并生成版本'}</button>
        </div>
      </form>
    </dialog>
  );
}

function RescheduleDialog({ slug, open, deliverable, onClose, onDone }: {
  slug: string; open: boolean; deliverable?: DeliverableItem; onClose: () => void; onDone: () => void;
}) {
  const ref = useRef<HTMLDialogElement>(null);
  const [dueReview, setDueReview] = useState('');
  const [dueDelivery, setDueDelivery] = useState('');
  const [source, setSource] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  useEffect(() => {
    const dialog = ref.current;
    if (!dialog) return;
    if (open && !dialog.open) dialog.showModal();
    else if (!open && dialog.open) dialog.close();
  }, [open]);
  useEffect(() => {
    if (!open) return;
    setDueReview(deliverable?.due_review || '');
    setDueDelivery(deliverable?.due_delivery || '');
    setSource(''); setError('');
  }, [open, deliverable?.due_review, deliverable?.due_delivery]);
  const submit = async (event: FormEvent) => {
    event.preventDefault();
    if (busy) return;
    setBusy(true); setError('');
    try {
      await r5Api.reschedule(slug, {
        due_review: dueReview.trim(), due_delivery: dueDelivery.trim(),
        deliverable_id: deliverable?.id, source: source.trim() || '面板调整期限',
        request_id: newRequestId('reschedule'),
      });
      onDone();
      onClose();
    } catch (err) {
      setError((err as Error).message || '改期失败');
    } finally {
      setBusy(false);
    }
  };
  return (
    <dialog ref={ref} className="r5-dialog" aria-labelledby="r5-reschedule-title" onClose={onClose}
      onCancel={(e) => { e.preventDefault(); if (!busy) onClose(); }}>
      <form className="r5-dialog-body" onSubmit={submit} aria-busy={busy}>
        <div className="r5-dialog-head">
          <h2 id="r5-reschedule-title">调整期限</h2>
          <button type="button" className="r5-icon-btn" aria-label="关闭改期窗口" onClick={onClose} disabled={busy}><Icon name="close" /></button>
        </div>
        <p className="r5-side-hint">时间为北京时间（UTC+8），可只选日期。保存后同步更新项目和日程。</p>
        <DateTimeFields id="r5-reschedule-delivery" label="预期交付" value={dueDelivery} onChange={setDueDelivery} disabled={busy}/>
        <DateTimeFields id="r5-reschedule-review" label="预期审阅" value={dueReview} onChange={setDueReview} disabled={busy}/>
        <label className="r5-field-label" htmlFor="r5-reschedule-source">改期依据 / 来源</label>
        <input id="r5-reschedule-source" className="r5-input" value={source} onChange={(e) => setSource(e.target.value)}
          placeholder="例如：用户原话“改到 25 日 12 点交，审阅照旧”" disabled={busy} maxLength={500} />
        {error && <p role="alert" className="r5-inline-error">{error}</p>}
        <div className="r5-dialog-actions">
          <button type="button" className="r5-btn" onClick={onClose} disabled={busy}>取消</button>
          <button type="submit" className="r5-btn r5-btn-accent" disabled={busy} aria-busy={busy}>{busy ? '保存中…' : '保存期限'}</button>
        </div>
      </form>
    </dialog>
  );
}

function VersionStrip({ evidence, leftId, rightId, onSelect, onUpload, canWrite }: {
  evidence: EvidenceItem[]; leftId: string; rightId: string;
  onSelect: (ev: EvidenceItem) => void; onUpload: () => void; canWrite: boolean;
}) {
  return (
    <div className="r5-version-strip">
      <div className="r5-version-strip-head">
        <h3>效果版本</h3>
        <span className="r5-strip-actions">
          {canWrite && (
            <button type="button" className="r5-link-arrow" onClick={onUpload}>上传成果图 <Icon name="plus" size={15} /></button>
          )}
          {leftId && rightId && leftId !== rightId && <button type="button" className="r5-link-arrow" onClick={() => {
            const slider = document.querySelector<HTMLInputElement>('.r5-compare-range');
            slider?.scrollIntoView({block:"center"});
            slider?.focus();
          }}>滑动对照 <Icon name="sliders" size={16} /></button>}
        </span>
      </div>
      <div className="r5-version-grid">
        {evidence.map((ev) => {
          const active = ev.id === leftId || ev.id === rightId;
          const side = ev.id === leftId ? '左' : ev.id === rightId ? '右' : '';
          return (
            <button key={ev.id} type="button" className={`r5-evidence-card ${active ? 'is-selected' : ''}`}
              aria-pressed={active} onClick={() => onSelect(ev)}>
              <span className="r5-evidence-thumb">
                {ev.image_url ? <img src={ev.image_url} alt="" loading="lazy" /> : <span className="r5-thumb-fallback">{ev.label.slice(0, 1)}</span>}
              </span>
              <span className="r5-evidence-meta">
                <strong>{ev.label}</strong>
                <span>{ev.caption || formatSlashDate(ev.date)}</span>
              </span>
              {active && <span className="r5-evidence-badge">对照 · {side}</span>}
            </button>
          );
        })}
      </div>
    </div>
  );
}

function EvidenceSection({ data, slug, today, onReload }: { data: R5Project; slug: string; today: string; onReload: () => void }) {
  const evidence = data.evidence || [];
  const deliverable = data.deliverables?.[0] || null;
  const doc = data.documents?.[0] || null;
  const targets = evidence.filter((e) => e.kind === 'target');
  const actuals = evidence.filter((e) => e.kind === 'actual');
  const latestActual = actuals[actuals.length - 1] || null;
  const initialLeft = (targets[0] || evidence.find((e) => e.kind !== 'actual') || evidence[0])?.id || '';
  const initialRight = (latestActual || evidence.find((e) => e.id !== initialLeft) || evidence[0])?.id || '';
  const [leftId, setLeftId] = useState(initialLeft);
  const [rightId, setRightId] = useState(initialRight);
  const [split, setSplit] = useState(50);
  const [noteOpen, setNoteOpen] = useState(false);
  const [noteBusy, setNoteBusy] = useState(false);
  const [noteError, setNoteError] = useState('');
  const [acceptBusy, setAcceptBusy] = useState('');
  const [acceptError, setAcceptError] = useState('');
  const [acceptNotice, setAcceptNotice] = useState('');
  const [uploadOpen, setUploadOpen] = useState(false);
  const canWrite = Boolean(data.can_write);
  const canAccept = Boolean(data.can_accept);

  useEffect(() => {
    if (!evidence.length) { setLeftId(''); setRightId(''); return; }
    if (!evidence.some((e) => e.id === leftId)) setLeftId(initialLeft);
    if (!evidence.some((e) => e.id === rightId)) setRightId(initialRight);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [evidence.map((e) => e.id).join(','), leftId, rightId]);

  const evidenceKey = evidence.map((e) => e.id).join(',');
  const previousEvidenceKey = useRef(evidenceKey);
  useEffect(() => {
    if (previousEvidenceKey.current === evidenceKey) return;
    previousEvidenceKey.current = evidenceKey;
    const fresh = evidence[evidence.length - 1];
    if (fresh && fresh.kind === 'actual') setRightId(fresh.id);
  }, [evidenceKey, evidence]);

  const left = evidence.find((e) => e.id === leftId) || evidence[0] || null;
  const right = evidence.find((e) => e.id === rightId) || evidence[1] || evidence[0] || null;
  // Only expose review actions for the sample currently on screen.
  const actual = right?.kind === 'actual' ? right : left?.kind === 'actual' ? left : null;
  const comparing = Boolean(left && right && left.id !== right.id);
  const acceptState = actual?.acceptance || '';

  const selectEvidence = (ev: EvidenceItem) => {
    if (ev.kind === 'actual') {
      if (left?.id === ev.id) {
        const nextLeft = evidence.find((e) => e.id !== ev.id && e.kind !== 'actual') || evidence.find((e) => e.id !== ev.id);
        if (nextLeft) setLeftId(nextLeft.id);
      }
      setRightId(ev.id);
    } else {
      if (right?.id === ev.id) {
        const nextRight = evidence.find((e) => e.id !== ev.id);
        if (nextRight) setRightId(nextRight.id);
      }
      setLeftId(ev.id);
    }
  };

  const evidenceId = new URLSearchParams(useLocation().search).get('evidence');
  useEffect(() => {
    const selected = evidence.find(ev => ev.id === evidenceId);
    if (!selected) return;
    selectEvidence(selected);
    document.getElementById('evidence')?.scrollIntoView({ block: 'start' });
  }, [evidenceId, evidenceKey]);

  const saveNote = async (text: string) => {
    if (!actual || noteBusy) return;
    setNoteBusy(true); setNoteError('');
    try {
      await r5Api.updateEvidenceNote(actual.id, text.trim(), actual.revision);
      setNoteOpen(false);
      onReload();
    } catch (err) {
      setNoteError((err as Error).message || '备注保存失败');
    } finally {
      setNoteBusy(false);
    }
  };

  const accept = async (decision: 'accepted' | 'revise') => {
    if (!actual || acceptBusy || !canAccept) return;
    setAcceptBusy(decision); setAcceptError(''); setAcceptNotice('');
    try {
      const res = await r5Api.acceptEvidence(actual.id, decision, '');
      setAcceptNotice(decision === 'accepted' ? '已记录验收：满意。' : '已记录：继续调整，样机仍需新版本。');
      onReload();
      return res;
    } catch (err) {
      setAcceptError((err as Error).message || '验收记录保存失败');
      return null;
    } finally {
      setAcceptBusy('');
    }
  };

  return (
    <section id="evidence" className="r5-section r5-evidence-section" aria-labelledby="r5-evidence-title">
      <div className="r5-section-head">
        <h2 id="r5-evidence-title">{data.scene?.nav_labels?.evidence || '成果与证据'}</h2>
        {deliverable && <span className="r5-section-sub">{deliverable.title}{deliverable.owner ? ` · ${deliverable.owner} 负责` : ''}</span>}
      </div>
      {evidence.length === 0 ? (
        <StateMessage>尚未上传成果版本或对照图。</StateMessage>
      ) : (
        <div className="r5-evidence-grid">
          <div className="r5-compare-card">
            <div className="r5-compare-stage">
              {comparing && left && right ? (
                <>
                  {right.image_url && <img className="r5-compare-img" src={right.image_url} alt={`${right.label} 对照图`} />}
                  <div className="r5-compare-left" style={{ clipPath: `inset(0 ${100 - split}% 0 0)` }}>
                    {left.image_url && <img className="r5-compare-img" src={left.image_url} alt={`${left.label} 对照图`} />}
                  </div>
                  <span className="r5-compare-tag r5-tag-left">{left.label}</span>
                  <span className="r5-compare-tag r5-tag-right">{right.label}</span>
                  <div className="r5-compare-handle" style={{ left: `${split}%` }} aria-hidden="true"><span>↔</span></div>
                  <input className="r5-compare-range" type="range" min="0" max="100" step="1" value={split}
                    aria-label="左右拖动分隔线对照两份成果版本"
                    aria-valuetext={`左侧 ${left.label}，右侧 ${right.label}，分隔线 ${split}%`}
                    onChange={(e) => setSplit(Number(e.target.value))} />
                </>
              ) : (
                <>
                  <img className="r5-compare-img r5-compare-single" src={(left || right)?.image_url} alt="" />
                  <span className="r5-compare-tag r5-tag-left">{(left || right)?.label}</span>
                </>
              )}
            </div>
            <div className="r5-compare-foot">
              <span className="r5-note-line"><Icon name="info" size={15} />{actual?.note || '还没有给样机留备注。'}</span>
              {actual && canWrite && (
                <button type="button" className="r5-link-arrow" onClick={() => { setNoteError(''); setNoteOpen(true); }}>
                  给样机留备注 <Icon name="comment" size={15} />
                </button>
              )}
            </div>
            {actual && (
              <div className="r5-accept-row" aria-live="polite">
                <span className="r5-accept-label">样机 {actual.label} 验收</span>
                {acceptState === 'accepted' && <span className="r5-pill r5-pill-ok"><Icon name="check" size={13} />已验收</span>}
                {acceptState === 'revise' && <span className="r5-pill r5-pill-warn">继续调整</span>}
                {acceptState === '' && <span className="r5-pill">待验收</span>}
                {acceptState !== 'accepted' && canAccept && (
                  <div className="r5-accept-actions">
                    <button type="button" className="r5-btn r5-btn-sm" disabled={Boolean(acceptBusy)} onClick={() => accept('revise')}>{acceptBusy === 'revise' ? '保存中…' : '继续调整'}</button>
                    <button type="button" className="r5-btn r5-btn-sm r5-btn-accent" disabled={Boolean(acceptBusy)} onClick={() => accept('accepted')}>{acceptBusy === 'accepted' ? '保存中…' : '满意，验收'}</button>
                  </div>
                )}
              </div>
            )}
            {acceptError && <p role="alert" className="r5-inline-error">{acceptError}</p>}
            {acceptNotice && <p role="status" className="r5-inline-note">{acceptNotice}</p>}
          </div>
          <aside className="r5-review-card" aria-label="当前复核与方案">
            <div className="r5-review-top">
              <span className="r5-pill r5-pill-warn"><span className="r5-pulse-dot" />待复核</span>
              {deliverable?.owner && <span className="r5-owner-chip"><Avatar name={deliverable.owner} size="sm" />{deliverable.owner} 负责</span>}
            </div>
            <div className="r5-review-stage">
              <h3>{data.content.stage.title || '当前阶段'}</h3>
              <p>{data.content.stage.detail || data.project.what}</p>
            </div>
            <div className="r5-review-divider" />
            {doc ? <DocumentLinkCard slug={slug} doc={doc} today={today} /> : <StateMessage>尚未建立方案文稿。</StateMessage>}
            {actual && acceptState === 'accepted' && <p className="r5-review-footnote">样机已验收。通过方向审阅不会自动验收成果。</p>}
          </aside>
        </div>
      )}
      {evidence.length > 0 && <VersionStrip evidence={evidence} leftId={left?.id || ''} rightId={right?.id || ''} onSelect={selectEvidence} onUpload={() => setUploadOpen(true)} canWrite={canWrite} />}
      <NoteDialog open={noteOpen} initial={actual?.note || ''} busy={noteBusy} error={noteError}
        onClose={() => { if (!noteBusy) { setNoteOpen(false); setNoteError(''); } }} onSave={saveNote} />
      <UploadDialog slug={slug} open={uploadOpen} onClose={() => setUploadOpen(false)} onDone={onReload} />
      <Milestones milestones={data.milestones || []} />
    </section>
  );
}

function Milestones({ milestones }: { milestones: { date: string; label: string; status: string }[] }) {
  if (!milestones.length) return null;
  return (
    <div className="r5-milestones" aria-label="里程碑">
      {milestones.map((m, i) => (
        <div key={`${m.date}-${m.label}`} className={`r5-milestone is-${m.status || 'pending'}`}>
          <span className="r5-milestone-bar" />
          <div className="r5-milestone-meta">
            <time dateTime={m.date}>{m.date.slice(5).replace('-', '/')}</time>
            <span>{m.label}</span>
          </div>
        </div>
      ))}
    </div>
  );
}

function DocumentLinkCard({ slug, doc, today }: { slug: string; doc: DocumentSummary; today: string }) {
  const state = doc.review_status;
  const chip = state === 'approved' ? '方向已同意' : state === 'returned' ? '已退回' : '待审阅';
  const tone = state === 'approved' ? 'ok' : state === 'returned' ? 'warn' : 'warn';
  const reviewState = dueState(doc.review_due, today);
  return (
    <div className="r5-doc-card">
      <div className="r5-doc-meta-row">
        <span className="r5-kicker">关联方案</span>
        <span className="r5-doc-id">{doc.id}</span>
        <span className={`r5-pill r5-pill-${tone}`}>{chip}</span>
      </div>
      <h3>{doc.title}</h3>
      <p className="r5-doc-meta">{doc.version_label} <span className="r5-dot">·</span> {doc.word_count} 字 <span className="r5-dot">·</span> {doc.annotation_count} 条批注</p>
      {doc.review_due && (
        <p className={`r5-doc-due ${reviewState === 'overdue' ? 'is-overdue' : ''}`}>
          {reviewState === 'overdue' ? `已于 ${formatDateTime(doc.review_due)} 到期` : `${dueLabel(doc.review_due, today)} 前请确认适配方向`}
        </p>
      )}
      <Link className="r5-btn r5-btn-accent r5-btn-block" to={`/projects/${slug}/review/${doc.id}`}>审阅方案 <Icon name="arrow-right" size={16} /></Link>
    </div>
  );
}

function MaintenancePanel({ slug, data, today, onReload }: { slug: string; data: R5Project; today: string; onReload: () => void }) {
  const [note, setNote] = useState('');
  const [text, setText] = useState('');
  const [nextStep, setNextStep] = useState('');
  const [releaseOnSave, setReleaseOnSave] = useState(false);
  const [busy, setBusy] = useState('');
  const [error, setError] = useState('');
  const [notice, setNotice] = useState('');
  const canWrite = data.can_write !== false;
  const claim = data.active_claim || null;
  const run = async (key: string, fn: () => Promise<unknown>, message: string) => {
    if (busy) return;
    setBusy(key); setError(''); setNotice('');
    try {
      await fn();
      setNotice(message);
      setNote(''); setText(''); setNextStep('');
      onReload();
    } catch (err) {
      setError((err as Error).message || '操作失败');
    } finally {
      setBusy('');
    }
  };
  return (
    <details className="r5-maintenance">
      <summary><Icon name="sliders" size={15} />项目维护：认领与进展</summary>
      <div className="r5-maintenance-body">
        {!canWrite && <p className="r5-inline-note">当前身份只读，不能认领或记录进展。</p>}
        <div className="r5-claim-row">
          {claim ? (
            <>
              <p><strong>已认领</strong> · {claim.by || '成员'}{claim.expires_in_min != null ? ` · 剩余约 ${claim.expires_in_min} 分钟` : ''}</p>
              <button type="button" className="r5-btn r5-btn-sm" disabled={!canWrite || !claim.mine || Boolean(busy)}
                onClick={() => run('release', () => api.release(slug), '已释放认领。')}>释放认领</button>
            </>
          ) : (
            <>
              <label className="r5-field-label" htmlFor="r5-claim-note">认领备注</label>
              <input id="r5-claim-note" className="r5-input" value={note} onChange={(e) => setNote(e.target.value)} placeholder="准备复核画面完整性" disabled={!canWrite} />
              <button type="button" className="r5-btn r5-btn-sm" disabled={!canWrite || Boolean(busy)}
                onClick={() => run('claim', () => api.claim(slug, note.trim()), '已认领项目。')}>认领项目</button>
            </>
          )}
        </div>
        <form className="r5-progress-form" onSubmit={(e) => {
          e.preventDefault();
          if (!text.trim()) { setError('请填写进展内容。'); return; }
          run('progress', () => api.progress(slug, text.trim(), nextStep.trim() || undefined, 'web', releaseOnSave), '进展已记录。');
        }}>
          <label className="r5-field-label" htmlFor="r5-progress-text">记录进展</label>
          <textarea id="r5-progress-text" className="r5-textarea" rows={2} value={text} required
            onChange={(e) => setText(e.target.value)} placeholder="今天确认了什么、还缺什么" disabled={!canWrite} maxLength={1000} />
          <label className="r5-field-label" htmlFor="r5-progress-next">下一步</label>
          <input id="r5-progress-next" className="r5-input" value={nextStep} onChange={(e) => setNextStep(e.target.value)}
            placeholder="下一步由谁做什么" disabled={!canWrite} maxLength={300} />
          <label className="r5-check-row"><input type="checkbox" checked={releaseOnSave} onChange={(e) => setReleaseOnSave(e.target.checked)} disabled={!canWrite} />记录后释放认领</label>
          <button type="submit" className="r5-btn r5-btn-sm" disabled={!canWrite || Boolean(busy) || !text.trim()}>{busy === 'progress' ? '保存中…' : '记录进展'}</button>
        </form>
        {error && <p role="alert" className="r5-inline-error">{error}</p>}
        {notice && <p role="status" className="r5-inline-note">{notice}</p>}
        {!claim && data.project.status && <p className="r5-muted">当前状态：{data.project.status}</p>}
      </div>
    </details>
  );
}

function DecisionRow({ dec, canWrite, onReload }: {
  dec: R5Project['decisions'][number]; canWrite: boolean; onReload: () => void;
}) {
  const [open, setOpen] = useState(false);
  const [mode, setMode] = useState<'resolve' | 'withdraw'>('resolve');
  const [value, setValue] = useState('');
  const [confirmation, setConfirmation] = useState('人工面板确认');
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState('');

  const submit = async (e: FormEvent) => {
    e.preventDefault();
    if (!dec.id || !value.trim() || busy) return;
    setBusy(true); setErr('');
    try {
      await request('/api/v1/data/decisions/operations', {
        method: 'POST',
        headers: { 'X-Loomind-CSRF': '1' },
        body: JSON.stringify(
          mode === 'resolve'
            ? {
              operation: 'resolve',
              id: dec.id,
              request_id: newRequestId('dec'),
              expected_revision: dec.revision ?? 1,
              data: { resolution: value.trim(), confirmation: confirmation.trim() || '人工面板确认' },
            }
            : {
              operation: 'withdraw',
              id: dec.id,
              request_id: newRequestId('dec'),
              expected_revision: dec.revision ?? 1,
              data: { reason: value.trim() },
            },
        ),
      });
      setOpen(false); setValue('');
      onReload();
    } catch (ex) {
      setErr((ex as Error).message || '提交决定失败');
    } finally {
      setBusy(false);
    }
  };

  const isClosed = dec.status === 'resolved' || dec.status === 'withdrawn';
  return (
    <div className="r5-decision-row">
      <div className="r5-decision-head">
        <strong>{dec.question}</strong>
        <span className="flex items-center gap-1.5">
          {dec.blocking && !isClosed && <span className="r5-pill r5-pill-warn">阻塞中</span>}
          {isClosed && <span className="r5-pill r5-pill-ok">{dec.status === 'resolved' ? '已决定' : '已撤回'}</span>}
          {canWrite && dec.id && !isClosed && (
            <button type="button" className="r5-btn r5-btn-sm" onClick={() => { setOpen((v) => !v); setMode('resolve'); setErr(''); }}>
              {open ? '收起' : '拍板处理'}
            </button>
          )}
        </span>
      </div>
      {dec.evidence && <p>{dec.evidence}</p>}
      {dec.resolution && <p className="text-xs text-dim mt-1">结论：{dec.resolution}</p>}
      {Array.isArray(dec.options) && dec.options.length > 0 && (
        <div className="r5-option-list">
          {dec.options.map((opt, oi) => (
            <button
              key={oi}
              type="button"
              className="r5-option"
              onClick={() => {
                if (canWrite && dec.id && !isClosed) {
                  setOpen(true); setMode('resolve'); setValue(opt);
                }
              }}
            >
              {opt}
            </button>
          ))}
        </div>
      )}
      {open && (
        <form className="mt-3 flex flex-col gap-2" onSubmit={submit}>
          <div className="flex flex-wrap gap-2 text-xs">
            <button type="button" className={`r5-btn r5-btn-sm ${mode === 'resolve' ? 'r5-btn-accent' : ''}`} onClick={() => setMode('resolve')}>确认决定</button>
            <button type="button" className={`r5-btn r5-btn-sm ${mode === 'withdraw' ? 'r5-btn-accent' : ''}`} onClick={() => setMode('withdraw')}>撤回待决</button>
          </div>
          <input
            className="r5-input"
            required
            placeholder={mode === 'resolve' ? '填写最终决定内容（或点击上方选项填入）' : '填写撤回原因'}
            value={value}
            onChange={(e) => setValue(e.target.value)}
          />
          {mode === 'resolve' && (
            <input
              className="r5-input"
              placeholder="依据说明（默认：人工面板确认）"
              value={confirmation}
              onChange={(e) => setConfirmation(e.target.value)}
            />
          )}
          {err && <p role="alert" className="r5-inline-error">{err}</p>}
          <div>
            <button type="submit" className="r5-btn r5-btn-sm r5-btn-accent" disabled={busy || !value.trim()}>
              {busy ? '保存中…' : (mode === 'resolve' ? '确认并保存决定' : '确认撤回')}
            </button>
          </div>
        </form>
      )}
    </div>
  );
}

function MembersPanel({ slug, members, canManage, myRole, onReload }: {
  slug: string; members: R5Member[]; canManage: boolean; myRole?: string; onReload: () => void;
}) {
  const [principalId, setPrincipalId] = useState('');
  const [displayName, setDisplayName] = useState('');
  const [role, setRole] = useState('viewer');
  const [busy, setBusy] = useState('');
  const [error, setError] = useState('');
  const [notice, setNotice] = useState('');
  const addMember = async (event: FormEvent) => {
    event.preventDefault();
    if (busy) return;
    if (!principalId.trim()) { setError('请填写成员身份标识（例如 human:student-b）。'); return; }
    setBusy('add'); setError(''); setNotice('');
    try {
      await r5Api.saveMember(slug, { principal_id: principalId.trim(), display_name: displayName.trim(), role });
      setPrincipalId(''); setDisplayName(''); setRole('viewer');
      setNotice('成员权限已保存。');
      onReload();
    } catch (err) {
      setError((err as Error).message || '保存成员失败');
    } finally {
      setBusy('');
    }
  };
  const removeMember = async (id: string) => {
    if (busy) return;
    setBusy(`remove:${id}`); setError(''); setNotice('');
    try {
      await r5Api.removeMember(slug, id);
      setNotice('已移除成员权限。');
      onReload();
    } catch (err) {
      setError((err as Error).message || '移除成员失败');
    } finally {
      setBusy('');
    }
  };
  const roleLabels: Record<string, string> = { viewer: '只读成员', commenter: '评论者', editor: '编辑者', reviewer: '审阅者', acceptor: '验收者', owner: '所有者' };
  return (
    <details className="r5-maintenance r5-members-panel">
      <summary><Icon name="lock" size={15} />成员与权限{myRole ? ` · 我的角色：${roleLabels[myRole] || myRole}` : ''}</summary>
      <div className="r5-maintenance-body">
        {members.length === 0 && <p className="r5-muted">尚未登记项目成员；非成员只能访问公开项目，且看不到私密批注。</p>}
        {members.length > 0 && (
          <ul className="r5-member-list">
            {members.map((member) => (
              <li key={member.principal_id}>
                <span className="r5-member-who"><strong>{member.display_name || member.principal_id}</strong><code>{member.principal_id}</code></span>
                <span className="r5-pill">{roleLabels[member.role] || member.role}</span>
                {canManage && (
                  <button type="button" className="r5-text-btn" disabled={Boolean(busy)} onClick={() => void removeMember(member.principal_id)}>
                    {busy === `remove:${member.principal_id}` ? '移除中…' : '移除'}</button>
                )}
              </li>
            ))}
          </ul>
        )}
        {canManage ? (
          <form className="r5-member-form" onSubmit={addMember} aria-busy={busy === 'add'}>
            <label className="r5-field-label" htmlFor="r5-member-id">成员身份标识</label>
            <input id="r5-member-id" className="r5-input" value={principalId} onChange={(e) => setPrincipalId(e.target.value)}
              placeholder="例如 human:student-b" disabled={Boolean(busy)} />
            <label className="r5-field-label" htmlFor="r5-member-name">显示名称</label>
            <input id="r5-member-name" className="r5-input" value={displayName} onChange={(e) => setDisplayName(e.target.value)}
              placeholder="例如 学生乙" disabled={Boolean(busy)} maxLength={120} />
            <label className="r5-field-label" htmlFor="r5-member-role">项目角色</label>
            <select id="r5-member-role" className="r5-input" value={role} onChange={(e) => setRole(e.target.value)} disabled={Boolean(busy)}>
              {Object.entries(roleLabels).map(([value, label]) => <option key={value} value={value}>{label}</option>)}
            </select>
            <button type="submit" className="r5-btn r5-btn-sm" disabled={Boolean(busy) || !principalId.trim()}>
              {busy === 'add' ? '保存中…' : '添加 / 更新成员'}</button>
          </form>
        ) : <p className="r5-muted">只有项目所有者可以添加、调整或移除成员。</p>}
        {error && <p role="alert" className="r5-inline-error">{error}</p>}
        {notice && <p role="status" className="r5-inline-note">{notice}</p>}
      </div>
    </details>
  );
}

function ProjectContent({ slug, data }: { slug: string; data: R5Project }) {
  const today = useMemo(() => todayInZone(data.content.timezone || 'Asia/Shanghai'), [data.content.timezone]);
  const deliverable: DeliverableItem | undefined = data.deliverables?.[0];
  const due = deliverable?.due_delivery || data.project.deadline || '';
  const dueSt = dueState(due, today);
  const owner = data.content.owner;
  const primaryDocs = data.documents || [];
  const onReload = () => { window.dispatchEvent(new Event('r5:reload-project')); };
  const scene = data.scene;
  const nav = scene?.nav_labels || { overview: '项目概述', weekly: '项目周讯', evidence: '成果', documents: '方案与决定', materials: '全部资料' };
  const canWrite = Boolean(data.can_write);
  const canManage = Boolean(data.can_manage);
  const [rescheduleOpen, setRescheduleOpen] = useState(false);
  const [quickOpen, setQuickOpen] = useState<'progress' | 'claim' | null>(null);
  const [quickText, setQuickText] = useState('');
  const [quickNext, setQuickNext] = useState('');
  const [quickBusy, setQuickBusy] = useState(false);
  const [quickMsg, setQuickMsg] = useState('');
  const [quickErr, setQuickErr] = useState('');
  const activeClaim = data.active_claim || null;
  const blocks = data.blocks || [];
  const children = data.children || [];
  const actions = data.actions || [];
  const recent = data.recent || [];
  const { overview, brief, weekly, stage, tagline } = data.content;
  const dueDateOnly = dateOnly(due);
  const dueInDays = dueDateOnly ? dayDiff(dueDateOnly, today) : NaN;
  const bigDue = dueSt === 'overdue' ? '已逾期' : dueSt === 'today' ? '今天' : due && dueInDays === 1 ? '明天' : due && dueInDays > 1 ? `${dueInDays} 天后` : '未设期限';

  const submitQuickProgress = async (e: FormEvent) => {
    e.preventDefault();
    if (!quickText.trim() || quickBusy) return;
    setQuickBusy(true); setQuickErr(''); setQuickMsg('');
    try {
      await request('/api/v1/progress', {
        method: 'POST',
        headers: { 'X-Loomind-CSRF': '1' },
        body: JSON.stringify({
          slug, text: quickText.trim(), next: quickNext.trim() || undefined,
          by: 'web', release: false,
        }),
      });
      setQuickText(''); setQuickNext(''); setQuickOpen(null); setQuickMsg('进展已记录。');
      onReload();
    } catch (ex) {
      setQuickErr((ex as Error).message || '记录进展失败');
    } finally {
      setQuickBusy(false);
    }
  };
  const toggleClaim = async () => {
    if (quickBusy) return;
    setQuickBusy(true); setQuickErr(''); setQuickMsg('');
    try {
      if (activeClaim) {
        await request('/api/v1/release', {
          method: 'POST',
          headers: { 'X-Loomind-CSRF': '1' },
          body: JSON.stringify({ slug, by: 'web' }),
        });
        setQuickMsg('已结束跟进。');
      } else {
        await request('/api/v1/claim', {
          method: 'POST',
          headers: { 'X-Loomind-CSRF': '1' },
          body: JSON.stringify({ slug, by: 'web', note: '网页跟进' }),
        });
        setQuickMsg('已认领该项目，结束跟进后即可释放。');
      }
      onReload();
    } catch (ex) {
      setQuickErr((ex as Error).message || '操作失败');
    } finally {
      setQuickBusy(false);
    }
  };

  return (
    <div className="r5-page r5-project-page">
      <div className="flex flex-wrap items-center justify-between gap-2 text-xs text-faint">
        <div className="flex flex-wrap items-center gap-2">
          {data.parent ? (
            <Link to={`/projects/${encodeURIComponent(data.parent.slug)}`} className="r5-btn r5-btn-sm">
              ← 父项目：{data.parent.name}
            </Link>
          ) : (
            <Link to="/projects" className="r5-btn r5-btn-sm">← 项目列表</Link>
          )}
          {data.can_personalize && <ProjectControls slug={slug} prefs={data.preferences} refresh={onReload}/>}
          {activeClaim && (
            <span className="r5-pill">{activeClaim.by || '当前'} 跟进中</span>
          )}
        </div>
        {data.project.updated_at && (
          <span>最近更新：{formatDateTime(data.project.updated_at)}</span>
        )}
      </div>

      <header className="r5-project-head">
        <div className="r5-project-head-main">
          <h1>{data.project.name}</h1>
          <p className="r5-project-sub">
            {owner ? `${owner} 负责` : (data.project.domain || '负责人未定')}
            <span className="r5-slash">/</span>
            {stage.detail || tagline || data.project.what}
          </p>
        </div>
        <div className="r5-project-head-side">
          <div className={`r5-project-deadline r5-deadline-${dueSt}`}>
            <strong>{bigDue}</strong>
            {due ? (
              <span>
                <time dateTime={due}>{formatDateTime(due)}</time>
                <small>交付 {deliverable?.title || '项目成果'}</small>
              </span>
            ) : <span><small>尚未设置交付期限</small></span>}
          </div>
          {canWrite && (
            <div className="flex flex-wrap gap-1.5">
              <button type="button" className="r5-btn r5-btn-sm r5-btn-accent" onClick={() => { setQuickOpen((c) => c === 'progress' ? null : 'progress'); setQuickErr(''); }}>+ 记录进展</button>
              {!data.project.parent_slug && (!activeClaim || activeClaim.mine) &&
                <button type="button" title="临时独占项目，结束跟进后释放" className="r5-btn r5-btn-sm" disabled={quickBusy} onClick={() => void toggleClaim()}>
                  {activeClaim ? '结束跟进' : '开始跟进'}
                </button>}
              <button type="button" className="r5-btn r5-btn-sm r5-due-edit-btn" onClick={() => setRescheduleOpen(true)}>调整期限</button>
            </div>
          )}
        </div>
      </header>

      {quickMsg && <p role="status" className="r5-inline-note">{quickMsg}</p>}
      {quickErr && <p role="alert" className="r5-inline-error">{quickErr}</p>}
      {canWrite && quickOpen === 'progress' && (
        <form className="r5-materials-card flex flex-col gap-2" onSubmit={submitQuickProgress}>
          <strong className="text-sm">记录项目进展</strong>
          <textarea
            className="r5-input"
            rows={2}
            required
            placeholder="简要说明完成了什么、关键结论或产出"
            value={quickText}
            onChange={(e) => setQuickText(e.target.value)}
          />
          <input
            className="r5-input"
            placeholder="下一步计划（可选）"
            value={quickNext}
            onChange={(e) => setQuickNext(e.target.value)}
          />
          <div className="flex gap-2">
            <button type="submit" className="r5-btn r5-btn-sm r5-btn-accent" disabled={quickBusy || !quickText.trim()}>
              {quickBusy ? '保存中…' : '保存进展'}
            </button>
            <button type="button" className="r5-btn r5-btn-sm" onClick={() => setQuickOpen(null)}>取消</button>
          </div>
        </form>
      )}

      <nav className="r5-project-toc" aria-label="项目内容导航">
        <a href="#overview">{nav.overview}</a>
        <a href="#weekly">{nav.weekly}</a>
        {(blocks.length > 0 || children.length > 0) && <a href="#roadmap">路线与模块</a>}
        <Link to="#architecture">项目架构</Link>
        <Link to="#requirements">开发需求图</Link>
        <a href="#collab">协作与复用</a>
        {!isStatic && <Link to={'/calendar?project=' + encodeURIComponent(slug)}>项目日程</Link>}
        <a href="#documents">{nav.documents}</a>
        <a href="#evidence">{nav.evidence}</a>
        <a href="#materials">{nav.materials}</a>
      </nav>

      <article className="r5-reading-sheet" aria-label="项目正文">
        <section id="overview" className="r5-read-section">
          <div className="r5-read-kicker">{nav.overview}</div>
          {overview.legacy && <span className="r5-legacy-chip">来自旧项目简介 · 待整理</span>}
          <Markdown markdown={overview.markdown || '尚未整理项目概述。'} />
        </section>
        <section className="r5-read-section r5-brief-section">
          <div className="r5-read-kicker-row">
            <span className="r5-read-kicker">{scene?.home_brief_label || '当前简报'}</span>
            {brief.as_of && <time className="r5-read-asof" dateTime={brief.as_of}>截至 {formatDateTime(brief.as_of)}</time>}
            {brief.legacy && <span className="r5-legacy-chip">旧简介回退 · 待核对</span>}
            {brief.needs_review && <span className="r5-legacy-chip r5-stale-chip">期限已更新 · 简报待核对</span>}
          </div>
          <Markdown markdown={brief.markdown || '尚未整理当前简报。'} />
          {brief.needs_review && (
            <p className="r5-stale-banner" role="status"><Icon name="info" size={14} />交付或审阅期限已更新，简报仍引用旧日期；请在确认后更新简报。概述与已发布周讯保持原值。</p>
          )}
        </section>
        {weekly ? (
          <section id="weekly" className="r5-read-section r5-weekly-section">
            <div className="r5-read-kicker-row">
              <span className="r5-read-kicker">{weekly.title || nav.weekly}</span>
              <span className="r5-weekly-period">
                {formatMonthDay(weekly.period_start)} — {formatMonthDay(weekly.period_end)}
                {weekly.status ? ` · ${weekly.status}` : ''}
              </span>
            </div>
            <Markdown markdown={weekly.markdown} />
          </section>
        ) : (
          <section id="weekly" className="r5-read-section r5-weekly-section">
            <div className="r5-read-kicker-row"><span className="r5-read-kicker">{nav.weekly}</span></div>
            <p className="r5-muted">{scene?.empty_weekly || '本期尚未整理。可以先阅读概述和简报，或手工补写周讯。'}</p>
          </section>
        )}
      </article>

      <section className="r5-stage-callout" aria-label={scene?.sections?.stage || '当前阶段'}>
        <span className="r5-pill r5-pill-warn"><span className="r5-pulse-dot" />{stage.title || scene?.sections?.stage || '当前阶段'}</span>
        <p>{stage.detail || '尚未填写当前阶段说明。'}</p>
      </section>

      {(blocks.length > 0 || children.length > 0) && (
        <section id="roadmap" className="r5-section" aria-label="技术路线与模块进展">
          <div className="r5-section-head">
            <h2>技术路线与模块进展</h2>
            <span className="r5-section-sub">
              {blocks.length > 0 ? `${blocks.length} 个模块分组` : ''}
              {children.length > 0 ? `${blocks.length > 0 ? ' · ' : ''}${children.length} 个子项目` : ''}
            </span>
          </div>
          {children.length > 0 && (
            <div className="grid grid-cols-1 sm:grid-cols-2 gap-3 mb-3">
              {children.map((ch) => (
                <Link key={ch.slug} to={`/projects/${ch.slug}`} className="r5-materials-card hover:border-[rgb(var(--c-accent))]" style={{ textDecoration: 'none', color: 'inherit' }}>
                  <div className="flex items-center justify-between gap-2">
                    <strong className="text-sm">{ch.name}</strong>
                    <span className="r5-pill">{ch.status || '进行'}</span>
                  </div>
                  {ch.doing && <p className="text-xs text-dim mt-1">{ch.doing}</p>}
                </Link>
              ))}
            </div>
          )}
          {blocks.length > 0 && (
            <div className="grid grid-cols-1 md:grid-cols-2 gap-3">
              {blocks.map((blk, bi) => (
                <div key={`${blk.title || 'blk'}-${bi}`} className="r5-materials-card">
                  {blk.title && <h3 className="text-sm font-semibold mb-2">{blk.title}</h3>}
                  {blk.markdown && <Markdown markdown={blk.markdown} />}
                  {blk.text && <p className="text-xs text-dim">{blk.text}</p>}
                  {Array.isArray(blk.items) && blk.items.length > 0 && (
                    <ul className="flex flex-col gap-1.5 mt-1">
                      {blk.items.map((it, ii) => (
                        <li key={ii} className="text-xs flex items-start justify-between gap-2">
                          <span>{it.label || it.text || ''}</span>
                          {(it.status || it.done) && <span className="r5-pill">{it.done ? '已完成' : it.status}</span>}
                        </li>
                      ))}
                    </ul>
                  )}
                </div>
              ))}
            </div>
          )}
        </section>
      )}

      <ProjectR6Panel key={slug} projectSlug={slug} project={data} />

      <section id="documents" className="r5-section r5-docs-section">
        <div className="r5-section-head"><h2>{nav.documents}</h2><span className="r5-section-sub">{primaryDocs.length} 份文稿{data.decisions.length ? ` · ${data.decisions.length} 项决定` : ''}</span></div>
        {primaryDocs.length === 0 && data.decisions.length === 0 ? (
          <StateMessage>还没有方案文稿或待拍板决定。</StateMessage>
        ) : (
          <div className="r5-doc-list">
            {primaryDocs.map((doc) => (
              <Link key={doc.id} to={`/projects/${slug}/review/${doc.id}`} className="r5-doc-row">
                <span className="r5-doc-row-icon"><Icon name="doc" size={18} /></span>
                <span className="r5-doc-row-main"><strong>{doc.title}</strong><small>{doc.id} · {doc.version_label} · {doc.annotation_count} 条批注</small></span>
                <span className={`r5-pill r5-pill-${doc.review_status === 'approved' ? 'ok' : doc.review_status === 'returned' ? 'warn' : 'warn'}`}>
                  {doc.review_status === 'approved' ? '方向已同意' : doc.review_status === 'returned' ? '已退回' : '待审阅'}
                </span>
                <Icon name="chevron-right" size={17} />
              </Link>
            ))}
            {data.decisions.map((dec, i) => (
              <DecisionRow key={dec.id || dec.slug || i} dec={dec} canWrite={canWrite} onReload={onReload} />
            ))}
          </div>
        )}
      </section>

      <EvidenceSection data={data} slug={slug} today={today} onReload={onReload} />

      <section id="materials" className="r5-section r5-materials-section">
        <div className="r5-section-head"><h2>{nav.materials}</h2><span className="r5-section-sub">资料入口、变更记录、近 30 天动态与协作备忘</span></div>
        <div className="r5-materials-grid">
          <div className="r5-materials-card">
            <h3>资料与工作入口</h3>
            <ul>
              {data.project.path && <li><span>工作目录</span><code>{data.project.path}</code></li>}
              {(data.resources || []).map((res, i) => (
                <li key={`${res.name || 'res'}-${i}`}><span>{res.name || '资料'}</span><code>{res.path || res.value || res.kind || ''}</code></li>
              ))}
              {!data.project.path && (data.resources || []).length === 0 && <li className="r5-muted">尚未登记资料入口。</li>}
            </ul>
            {actions.length > 0 && (
              <div className="mt-3 pt-2 border-t border-[rgb(var(--c-line))]">
                <h3 className="mb-1.5">项目待办</h3>
                <ul className="flex flex-col gap-1 text-xs">
                  {actions.slice(0, 6).map((act, ai) => (
                    <li key={act.id || ai} className="flex items-center justify-between gap-2">
                      <span>{act.title || act.text || ''}</span>
                      {act.status && <span className="r5-pill">{act.status}</span>}
                    </li>
                  ))}
                </ul>
              </div>
            )}
          </div>
          <div className="r5-materials-card">
            <h3>进展、已知问题与近 30 天动态</h3>
            {data.progress.length > 0 ? (
              <ul className="r5-progress-list">
                {data.progress.slice(-5).reverse().map((p, i) => <li key={i}><time dateTime={p.date}>{p.date}</time><span>{p.text}</span></li>)}
              </ul>
            ) : <p className="r5-muted">暂无进展记录。</p>}
            {data.issues.length > 0 && (
              <ul className="r5-issue-list">
                {data.issues.slice(0, 4).map((issue, i) => <li key={i}><strong>{issue.title}</strong>{issue.status && <span className="r5-pill">{issue.status}</span>}{issue.detail && <p>{issue.detail}</p>}</li>)}
              </ul>
            )}
            {recent.length > 0 && (
              <ul className="r5-progress-list mt-2 pt-2 border-t border-[rgb(var(--c-line))]">
                {recent.slice(0, 6).map((ev, ei) => (
                  <li key={ei}>
                    <time dateTime={ev.created_at || ''}>{(ev.created_at || '').slice(5, 16).replace('T', ' ')}</time>
                    <span>{ev.summary || ev.detail || ''}</span>
                  </li>
                ))}
              </ul>
            )}
          </div>
        </div>
        {(data.changes || []).length > 0 && (
          <div className="r5-materials-card r5-changes-card">
            <h3>变更记录</h3>
            <ul className="r5-change-list">
              {(data.changes || []).slice(0, 8).map((change) => (
                <li key={change.id}>
                  <time dateTime={change.created_at}>{formatDateTime(change.created_at)}</time>
                  <span><strong>{change.field}</strong>：{change.old_value || '空'} → {change.new_value || '空'}</span>
                  <small>{change.actor} · {change.source}</small>
                </li>
              ))}
            </ul>
          </div>
        )}
        <MaintenancePanel slug={slug} data={data} today={today} onReload={onReload} />
        <MembersPanel slug={slug} members={data.members || []} canManage={canManage} myRole={data.my_role} onReload={onReload} />
      </section>
      <AgentRequests slug={slug} requests={data.requests || []} proposals={data.proposals || []} canWrite={canWrite}
        onChanged={onReload} />
      <RescheduleDialog slug={slug} open={rescheduleOpen} deliverable={deliverable} onClose={() => setRescheduleOpen(false)} onDone={onReload} />
    </div>
  );
}

export default function ProjectPage() {
  const { slug = '' } = useParams();
  const state = useApi(() => r5Api.project(slug), [slug]);
  useLiveRefresh(state.reload, !isStatic);
  useEffect(() => {
    const handler = () => state.reload();
    const sceneHandler = () => state.reload();
    window.addEventListener('r5:reload-project', handler);
    window.addEventListener('r5:scene-changed', sceneHandler);
    return () => {
      window.removeEventListener('r5:reload-project', handler);
      window.removeEventListener('r5:scene-changed', sceneHandler);
    };
  }, [state.reload]);
  if (state.error && state.data === null) {
    return <Layout><div className="r5-page"><ErrorBox message={state.error} onRetry={state.reload} /></div></Layout>;
  }
  if (state.data === null) {
    return <Layout><div className="r5-page"><Loading what="载入项目" /></div></Layout>;
  }
  return (
    <Layout>
      {state.error && <p role="status" className="r5-inline-note">后台更新暂不可用，正在显示上次内容。</p>}
      <ProjectContent key={slug} slug={slug} data={state.data} />
    </Layout>
  );
}
