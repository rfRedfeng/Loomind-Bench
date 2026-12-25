import { useEffect, useMemo, useRef, useState, type KeyboardEvent as ReactKeyboardEvent, type MouseEvent as ReactMouseEvent } from 'react';
import { Link, useParams } from 'react-router-dom';
import Layout from '../components/Layout';
import { ErrorBox, Loading } from '../components/States';
import { useApi } from '../hooks/useApi';
import { useLiveRefresh } from '../hooks/useLiveRefresh';
import { isStatic } from '../page-system/transport';
import {
  r5Api, newRequestId, type R5Annotation, type R5ContentBlock, type R5Document, type R5Version, type R5VersionResponse,
} from './api';
import {
  Avatar, Icon, StateMessage, dateOnly, dueLabel, dueState, formatDateTime, formatMonthDay,
  formatWeekday, relativeDay, timeOf, todayInZone,
} from './ui';

const INTENTS: [string, string][] = [
  ['comment', '讨论'], ['question', '提问'], ['idea', '想法'], ['request_change', '要求修改'],
];

function intentLabel(intent: string): string {
  return INTENTS.find(([value]) => value === intent)?.[1] || '讨论';
}

function statusLabel(status: string): string {
  if (status === 'approved') return '方向已同意';
  if (status === 'returned') return '已退回';
  return '待审阅';
}

function responseLabel(status: string): string {
  return status === 'accepted' ? '已采纳' : status === 'partial' ? '部分采纳' : status === 'rejected' ? '未采纳' : '需澄清';
}

function paragraphNumber(blocks: R5ContentBlock[], paragraphId: string): number | string {
  const block = blocks.find((b) => b.id === paragraphId);
  return block?.number ?? '—';
}

function locateAnnotation(block: R5ContentBlock, ann: R5Annotation): { ok: boolean; start: number; end: number; reason?: string } {
  const text = block.text || '';
  const { start_offset: start, end_offset: end, quote } = ann;
  if (typeof start === 'number' && typeof end === 'number' && start >= 0 && end <= text.length && text.slice(start, end) === quote) {
    return { ok: true, start, end };
  }
  const first = text.indexOf(quote);
  if (first < 0) return { ok: false, start: 0, end: 0, reason: '原句在当前稿中已不存在' };
  if (text.indexOf(quote, first + 1) >= 0) return { ok: false, start: 0, end: 0, reason: '原句在当前稿中重复出现，无法唯一定位' };
  return { ok: true, start: first, end: first + quote.length };
}

function sentenceDiff(oldText: string, newText: string): { type: 'same' | 'removed' | 'added'; text: string }[] {
  const split = (value: string) => value.match(/[^。！？!?\n]+[。！？!?\n]?/g) || [value];
  const a = split(oldText);
  const b = split(newText);
  const dp: number[][] = Array.from({ length: a.length + 1 }, () => Array(b.length + 1).fill(0));
  for (let i = a.length - 1; i >= 0; i--) {
    for (let j = b.length - 1; j >= 0; j--) {
      dp[i][j] = a[i] === b[j] ? dp[i + 1][j + 1] + 1 : Math.max(dp[i + 1][j], dp[i][j + 1]);
    }
  }
  const out: { type: 'same' | 'removed' | 'added'; text: string }[] = [];
  let i = 0; let j = 0;
  while (i < a.length && j < b.length) {
    if (a[i] === b[j]) { out.push({ type: 'same', text: a[i] }); i++; j++; }
    else if (dp[i + 1][j] >= dp[i][j + 1]) { out.push({ type: 'removed', text: a[i] }); i++; }
    else { out.push({ type: 'added', text: b[j] }); j++; }
  }
  while (i < a.length) { out.push({ type: 'removed', text: a[i] }); i++; }
  while (j < b.length) { out.push({ type: 'added', text: b[j] }); j++; }
  return out;
}

function normalizeVersionBlocks(blocks: R5ContentBlock[] | undefined): R5ContentBlock[] {
  let n = 0;
  return (blocks || []).map((b, i) => {
    const isHeading = b.kind === 'heading';
    if (!isHeading) n += 1;
    return { ...b, id: b.id || `b${i + 1}`, kind: b.kind || 'paragraph', text: b.text || '', number: isHeading ? null : (b.number ?? n) };
  });
}

function BlocksForVersion(docData: R5Document, version: number): R5ContentBlock[] {
  const map = docData.version_blocks || {};
  const fromMap = map[String(version)];
  if (Array.isArray(fromMap) && fromMap.length) return normalizeVersionBlocks(fromMap);
  if (version === docData.doc.view_version) return normalizeVersionBlocks(docData.blocks);
  return [];
}

function ReviewContent({ docId, docData, setDocData, reload }: {
  docId: string; docData: R5Document; setDocData: (next: R5Document) => void; reload: () => void;
}) {
  const { doc, annotations, review, versions, project, related_evidence } = docData;
  const today = useMemo(() => todayInZone('Asia/Shanghai'), []);
  const [viewMode, setViewMode] = useState<'full' | 'summary' | 'diff'>('full');
  const [viewVersion, setViewVersion] = useState<number | null>(null);
  const [composer, setComposer] = useState<{ paragraphId: string; quote: string; start: number; end: number; intent: string; comment: string; version: number; visibility: string } | null>(null);
  const [composerBusy, setComposerBusy] = useState(false);
  const [composerError, setComposerError] = useState('');
  const composerRef = useRef<HTMLTextAreaElement>(null);
  const reviewRef = useRef<HTMLTextAreaElement>(null);
  const [reviewNote, setReviewNote] = useState(review.note || '');
  const [reviewBusy, setReviewBusy] = useState('');
  const [reviewError, setReviewError] = useState('');
  const [reviewNotice, setReviewNotice] = useState('');
  const [notice, setNotice] = useState('');
  const [error, setError] = useState('');
  const [editing, setEditing] = useState(false);
  const [editBlocks, setEditBlocks] = useState<R5ContentBlock[]>([]);
  const [editSummary, setEditSummary] = useState('');
  const [editBusy, setEditBusy] = useState(false);
  const [editError, setEditError] = useState('');
  const [responses, setResponses] = useState<Record<string, { status: string; note: string }>>({});
  const [activeAnnId, setActiveAnnId] = useState('');

  const scene = docData.scene;
  const docLabel = scene?.doc_label || '方案审阅';
  const reviewEnabled = docData.review_enabled !== false && scene?.review_enabled !== false;
  const canEdit = docData.can_write !== false;
  const canComment = docData.can_comment !== false;
  const canReview = docData.can_review !== false && reviewEnabled;
  const viewedVersion = viewVersion ?? doc.version;
  const isViewingCurrent = viewedVersion === doc.version;
  const currentBlocks = useMemo(() => BlocksForVersion(docData, viewedVersion), [docData, viewedVersion]);
  const viewedVersionMeta: R5Version | undefined = versions.find((v) => v.version === viewedVersion);
  const versionAnnotations = annotations
    .filter((a) => a.version === viewedVersion && a.status === 'active')
    .sort((a, b) => {
      const ai = currentBlocks.findIndex((block) => block.id === a.paragraph_id);
      const bi = currentBlocks.findIndex((block) => block.id === b.paragraph_id);
      return ai - bi || (a.created_at || '').localeCompare(b.created_at || '');
    });
  const paragraphBlocks = currentBlocks.filter((b) => b.kind !== 'heading');
  const currentVersionAnnotations = annotations.filter((a) => a.version === doc.version && a.status === 'active');
  const prevAnnotations = annotations.filter((a) => a.version === viewedVersion - 1 && a.status === 'active');
  const responseMap = new Map<string, R5VersionResponse>();
  for (const item of viewedVersionMeta?.responses || []) {
    if (item.annotation_id) responseMap.set(item.annotation_id, item);
  }
  const responseItems = prevAnnotations
    .filter((a) => responseMap.has(a.id))
    .map((a) => ({ ann: a, response: responseMap.get(a.id) as R5VersionResponse }));

  useEffect(() => {
    setReviewNote(review.note || '');
  }, [review.note, review.status, review.version, review.updated_at]);
  useEffect(() => {
    if (composer) {
      const id = window.setTimeout(() => composerRef.current?.focus(), 30);
      return () => window.clearTimeout(id);
    }
    return undefined;
  }, [composer?.paragraphId]);
  useEffect(() => {
    setComposer(null); setEditing(false); setViewVersion(null); setViewMode('full');
    setNotice(''); setError(''); setReviewNotice(''); setReviewError('');
  }, [docId]);

  const announce = (message: string) => { setNotice(message); setError(''); };
  const fail = (err: unknown, fallback: string) => { setError((err as Error)?.message || fallback); setNotice(''); };

  const openComposer = (paragraphId: string, quote: string, start: number, end: number, intent = 'comment') => {
    if (!canComment) return;
    if (!isViewingCurrent) { fail(null, '请先回到当前稿再添加批注。'); return; }
    if (!quote.trim()) return;
    setComposer({ paragraphId, quote, start, end, intent, comment: '', version: viewedVersion, visibility: 'project' });
    setComposerError('');
  };

  const openComposerForBlock = (block: R5ContentBlock) => {
    const text = block.text || '';
    const match = /^.*?[。！？!?]/.exec(text);
    const quote = match ? match[0] : text;
    openComposer(block.id, quote, 0, quote.length);
  };

  const captureSelection = (block: R5ContentBlock, event: ReactMouseEvent<HTMLParagraphElement> | ReactKeyboardEvent<HTMLParagraphElement>) => {
    if (!canComment || !isViewingCurrent) return;
    const selection = window.getSelection();
    if (!selection || selection.isCollapsed || selection.rangeCount === 0) return;
    const range = selection.getRangeAt(0);
    const root = event.currentTarget;
    if (!root.contains(range.startContainer) || !root.contains(range.endContainer)) return;
    const pre = document.createRange();
    pre.setStart(root, 0);
    pre.setEnd(range.startContainer, range.startOffset);
    let start = pre.toString().length;
    const quote = selection.toString();
    if (!quote.trim()) return;
    if (block.text.slice(start, start + quote.length) !== quote) {
      const found = block.text.indexOf(quote);
      if (found < 0) return;
      start = found;
    }
    openComposer(block.id, quote, start, start + quote.length);
    selection.removeAllRanges();
  };

  const cancelComposer = () => {
    setComposer(null); setComposerError('');
    window.getSelection()?.removeAllRanges();
  };

  const saveAnnotation = async () => {
    if (!composer || composerBusy) return;
    const comment = composer.comment.trim();
    if (!comment) {
      setComposerError('请写下批注内容。');
      composerRef.current?.focus();
      return;
    }
    setComposerBusy(true); setComposerError('');
    try {
      const res = await r5Api.addAnnotation(docId, {
        version: composer.version,
        paragraph_id: composer.paragraphId,
        quote: composer.quote,
        start_offset: composer.start,
        end_offset: composer.end,
        comment,
        intent: composer.intent,
        visibility: composer.visibility,
        request_id: newRequestId('ann'),
      });
      setDocData(res.document);
      setComposer(null);
      announce('批注已保存。');
    } catch (err) {
      setComposerError((err as Error).message || '批注保存失败');
    } finally {
      setComposerBusy(false);
    }
  };

  const deleteAnnotation = async (annId: string) => {
    setError('');
    try {
      const res = await r5Api.deleteAnnotation(docId, annId);
      setDocData(res.document);
      announce('已撤回该条批注。');
    } catch (err) {
      fail(err, '撤回批注失败');
    }
  };

  const submitReview = async (action: 'approve' | 'return' | 'reopen') => {
    if (reviewBusy) return;
    if (!isViewingCurrent) { setReviewError('请回到当前稿后再提交审阅。'); return; }
    if (action === 'return' && !reviewNote.trim()) {
      setReviewError('退回时请写明原因。');
      reviewRef.current?.focus();
      return;
    }
    setReviewBusy(action); setReviewError(''); setReviewNotice('');
    try {
      const res = await r5Api.review(docId, action, reviewNote.trim(), newRequestId('review'), doc.version);
      setDocData(res.document);
      if (action === 'approve') setReviewNotice('已同意方向。成果仍需人工验收，不会自动通过。');
      else if (action === 'return') setReviewNotice('已退回修订。作者可以基于意见提交新稿。');
      else setReviewNotice('已重新打开审阅。');
    } catch (err) {
      setReviewError((err as Error).message || '审阅提交失败');
    } finally {
      setReviewBusy('');
    }
  };

  const startEditing = () => {
    if (!canEdit || !isViewingCurrent) return;
    setEditBlocks(currentBlocks.map((b) => ({ ...b })));
    const seed: Record<string, { status: string; note: string }> = {};
    for (const ann of annotations.filter((a) => a.version === doc.version && a.status === 'active')) {
      seed[ann.id] = { status: 'accepted', note: '' };
    }
    setResponses(seed);
    setEditSummary('');
    setEditError('');
    setEditing(true);
    setViewMode('full');
    setComposer(null);
  };

  const updateEditBlock = (index: number, text: string) => {
    setEditBlocks((prev) => prev.map((b, i) => (i === index ? { ...b, text } : b)));
  };

  const submitRevision = async (event: React.FormEvent) => {
    event.preventDefault();
    if (editBusy) return;
    if (editBlocks.every((b) => !b.text.trim())) { setEditError('正文至少保留一个段落。'); return; }
    setEditBusy(true); setEditError('');
    try {
      const responseList = Object.entries(responses)
        .filter(([annotationId]) => annotations.some((a) => a.id === annotationId))
        .map(([annotationId, value]) => ({ annotation_id: annotationId, status: value.status, note: value.note.trim() }));
      const res = await r5Api.createVersion(
        docId, doc.version,
        editBlocks.map((b) => ({ id: b.id, kind: b.kind, text: b.text })),
        editSummary.trim(), newRequestId('version'), responseList,
      );
      setDocData(res.document);
      setEditing(false); setResponses({}); setViewMode('full'); setViewVersion(null);
      announce(`已提交第 ${res.document.doc.version} 稿，等待审阅。`);
    } catch (err) {
      setEditError((err as Error).message || '提交新稿失败');
    } finally {
      setEditBusy(false);
    }
  };

  const jumpToAnnotation = (ann: R5Annotation) => {
    setActiveAnnId(ann.id);
    const target = document.querySelector<HTMLElement>(`[data-ann-id="${ann.id}"]`) || document.querySelector<HTMLElement>(`[data-paragraph-id="${ann.paragraph_id}"]`);
    target?.scrollIntoView({ behavior: 'smooth', block: 'center' });
  };

  const renderParagraph = (block: R5ContentBlock) => {
    const anns = versionAnnotations.filter((a) => a.paragraph_id === block.id);
    const located = anns.map((ann) => ({ ann, loc: locateAnnotation(block, ann) })).filter((x) => x.loc.ok).sort((a, b) => a.loc.start - b.loc.start);
    const segments: React.ReactNode[] = [];
    let cursor = 0;
    for (const item of located) {
      if (item.loc.start > cursor) segments.push(block.text.slice(cursor, item.loc.start));
      const end = Math.max(item.loc.start, item.loc.end);
      const text = block.text.slice(item.loc.start, end) || item.ann.quote;
      segments.push(
        <mark key={item.ann.id} className={`r5-mark ${activeAnnId === item.ann.id ? 'is-active' : ''}`} data-ann-id={item.ann.id} title={item.ann.comment}>{text}</mark>,
      );
      cursor = Math.max(cursor, end);
    }
    if (cursor < block.text.length) segments.push(block.text.slice(cursor));
    return (
      <div key={block.id} className="r5-doc-block" data-paragraph-id={block.id} data-paragraph-number={block.number ?? ''}>
        <p className="r5-doc-p" data-paragraph-text={block.id}
          onMouseUp={(e) => captureSelection(block, e)} onKeyUp={(e) => captureSelection(block, e)}>
          {segments}
        </p>
        {canComment && isViewingCurrent && !editing && (
          <button type="button" className="r5-para-comment" aria-label={`批注第 ${block.number ?? ''} 段`} title="选中文字后可批注；点击按钮引用本段首句"
            onClick={() => openComposerForBlock(block)}><Icon name="comment" size={15} /></button>
        )}
        {composer && composer.paragraphId === block.id && (
          <div className="r5-ann-composer" role="group" aria-label={`批注第 ${block.number ?? ''} 段`}>
            <div className="r5-ann-composer-head">批注 · 第 {block.number ?? ''} 段</div>
            <blockquote className="r5-ann-quote">{composer.quote}</blockquote>
            <textarea ref={composerRef} className="r5-textarea r5-annotation-text" aria-label="批注内容"
              placeholder="写下你的问题、想法或修改要求…" value={composer.comment} disabled={composerBusy}
              onChange={(e) => setComposer((prev) => prev ? { ...prev, comment: e.target.value } : prev)}
              onKeyDown={(e) => {
                if (e.key === 'Escape' && !composerBusy) { e.preventDefault(); cancelComposer(); }
                if (e.key === 'Enter' && (e.ctrlKey || e.metaKey) && !composerBusy) { e.preventDefault(); void saveAnnotation(); }
              }} />
            <div className="r5-ann-intents" role="group" aria-label="批注意图">
              {INTENTS.map(([value, label]) => (
                <button key={value} type="button" className={`r5-intent ${composer.intent === value ? 'is-active' : ''}`}
                  aria-pressed={composer.intent === value} disabled={composerBusy}
                  onClick={() => setComposer((prev) => prev ? { ...prev, intent: value } : prev)}>{label}</button>
              ))}
            </div>
            <label className="r5-check-row"><input type="checkbox" checked={composer.visibility === 'private'} disabled={composerBusy}
              onChange={(e) => setComposer((prev) => prev ? { ...prev, visibility: e.target.checked ? 'private' : 'project' } : prev)} />仅自己可见（私密批注）</label>
            {composerError && <p role="alert" className="r5-inline-error">{composerError}</p>}
            <div className="r5-ann-actions">
              <button type="button" className="r5-btn r5-btn-accent" disabled={composerBusy} aria-busy={composerBusy} onClick={() => void saveAnnotation()}>{composerBusy ? '保存中…' : '保存批注'}</button>
              <button type="button" className="r5-btn r5-btn-ghost" disabled={composerBusy} onClick={cancelComposer}>取消</button>
            </div>
          </div>
        )}
      </div>
    );
  };

  const renderDiff = () => {
    const previous = versions.find((v) => v.version === viewedVersion - 1);
    if (!previous) {
      return <StateMessage>第 {viewedVersion} 稿没有更早版本可对比。</StateMessage>;
    }
    const oldBlocks = BlocksForVersion(docData, previous.version);
    const newBlocks = currentBlocks;
    const oldById = new Map(oldBlocks.map((b) => [b.id, b]));
    const seen = new Set<string>();
    const items: React.ReactNode[] = [];
    newBlocks.forEach((block, idx) => {
      const old = oldById.get(block.id);
      seen.add(block.id);
      if (!old) {
        items.push(block.kind === 'heading'
          ? <h2 key={`add-h-${block.id}`} className="r5-doc-h">{block.text}</h2>
          : <div key={`add-${block.id}`} className="r5-diff-block is-added"><div className="r5-diff-body">{block.text}</div></div>);
        return;
      }
      if (old.text === block.text) {
        items.push(block.kind === 'heading'
          ? <h2 key={`same-h-${block.id}`} className="r5-doc-h">{block.text}</h2>
          : <div key={`same-${block.id}`} className="r5-diff-block"><div className="r5-diff-body">{block.text}</div></div>);
        return;
      }
      if (block.kind === 'heading') {
        items.push(<div key={`edit-h-${block.id}`} className="r5-diff-heading-change"><del>{old.text}</del><ins>{block.text}</ins></div>);
        return;
      }
      const parts = sentenceDiff(old.text, block.text);
      items.push(
        <div key={`edit-${block.id}`} className="r5-diff-block is-changed">
          <div className="r5-diff-body">
            {parts.map((part, pi) => part.type === 'same'
              ? <span key={pi}>{part.text}</span>
              : part.type === 'added' ? <ins key={pi}>{part.text}</ins> : <del key={pi}>{part.text}</del>)}
          </div>
        </div>,
      );
      void idx;
    });
    oldBlocks.forEach((old) => {
      if (seen.has(old.id)) return;
      items.push(old.kind === 'heading'
        ? <div key={`del-h-${old.id}`} className="r5-diff-heading-change"><del>{old.text}</del></div>
        : <div key={`del-${old.id}`} className="r5-diff-block is-removed"><div className="r5-diff-body"><del>{old.text}</del></div></div>);
    });
    return (
      <div className="r5-diff-view">
        <div className="r5-diff-legend">
          <span><del>上一版</del></span><span><ins>当前稿</ins></span>
          <span className="r5-muted">对比 第 {previous.version} 稿 → 第 {viewedVersion} 稿</span>
        </div>
        {items}
      </div>
    );
  };

  const reviewStatus = review.status || 'pending';
  const reviewChipTone = reviewStatus === 'approved' ? 'ok' : reviewStatus === 'returned' ? 'warn' : 'warn';
  const docDueState = dueState(doc.review_due, today);
  const docVersions = versions || [];
  const submitDate = viewedVersionMeta?.created_at || doc.updated_at;
  const fullTextEnd = viewMode === 'full' && !editing;
  const canReviewCurrent = isViewingCurrent && canReview;

  return (
    <div className="r5-page r5-review-page">
      <div className="r5-review-topbar">
        <nav className="r5-breadcrumb" aria-label="面包屑">
          <Link to="/">首页</Link>
          <Icon name="chevron-right" size={13} />
          <Link to={`/projects/${project.slug}`}>{project.name}</Link>
          <Icon name="chevron-right" size={13} />
          <span aria-current="page">{docLabel}</span>
        </nav>
        <div className="r5-tabs" role="tablist" aria-label="文稿视图">
          {(['full', 'summary', 'diff'] as const).map((mode) => (
            <button key={mode} type="button" role="tab" aria-selected={viewMode === mode}
              className={`r5-tab ${viewMode === mode ? 'is-active' : ''}`} onClick={() => { setViewMode(mode); setEditing(false); }}>
              {mode === 'full' ? '阅读全文' : mode === 'summary' ? '只看摘要' : '修订对照'}
            </button>
          ))}
        </div>
      </div>

      {(notice || error) && (
        <p role={error ? 'alert' : 'status'} className={error ? 'r5-inline-error' : 'r5-inline-note'}>{error || notice}</p>
      )}

      <div className="r5-review-layout">
        <article className="r5-doc-sheet" aria-label="文稿正文">
          <div className="r5-doc-head">
            <div className="r5-doc-kicker"><span>{docLabel}</span><span className="r5-slash">/</span><span>{doc.id}</span></div>
            <span className="r5-doc-version">{viewedVersionMeta?.label || `第 ${viewedVersion} 稿`}</span>
          </div>
          <h1 className="r5-doc-title">{doc.title}</h1>
          <div className="r5-doc-meta">
            <span>{doc.author || '林溪'} 提交</span>
            <span className="r5-dot">·</span>
            <time dateTime={submitDate}>{formatMonthDay(submitDate)}</time>
            <span className="r5-dot">·</span>
            <span>{viewedVersionMeta?.word_count ?? doc.word_count} 字</span>
            {doc.review_due && (
              <>
                <span className="r5-dot">·</span>
                <span className={docDueState === 'overdue' ? 'r5-overdue-text' : ''}>{dueLabel(doc.review_due, today)} 前审阅</span>
              </>
            )}
            {canEdit && isViewingCurrent && !editing && (
              <button type="button" className="r5-link-arrow r5-doc-edit-btn" onClick={startEditing}>
                <Icon name="edit" size={14} />编辑文稿
              </button>
            )}
          </div>

          {!isViewingCurrent && (
            <div className="r5-version-banner">
              <span>正在查看 {viewedVersionMeta?.label || `第 ${viewedVersion} 稿`}（只读）</span>
              <button type="button" className="r5-text-btn" onClick={() => setViewVersion(null)}>回到第 {doc.version} 稿</button>
            </div>
          )}

          {reviewStatus === 'returned' && isViewingCurrent && !editing && (
            <div className="r5-return-banner" role="status">
              <div><strong>第 {doc.version} 稿已退回</strong><p>{review.note || viewedVersionMeta?.return_reason || '请根据批注修改后提交新稿。'}</p></div>
              {canEdit && <button type="button" className="r5-btn r5-btn-accent r5-btn-sm" onClick={startEditing}>根据意见修订第 {doc.version + 1} 稿</button>}
            </div>
          )}

          {viewMode === 'full' && !editing && (
            <>
              <div className="r5-abstract">
                <span className="r5-abstract-label">方案摘要</span>
                <p>{doc.summary || '尚未填写摘要。'}</p>
              </div>
              <div className="r5-doc-body">
                {currentBlocks.map((block) => block.kind === 'heading'
                  ? <h2 key={block.id} className="r5-doc-h">{block.text}</h2>
                  : renderParagraph(block))}
                {currentBlocks.length === 0 && <StateMessage>这一版没有可读正文。</StateMessage>}
              </div>
            </>
          )}

          {viewMode === 'summary' && !editing && (
            <div className="r5-summary-view">
              <div className="r5-abstract">
                <span className="r5-abstract-label">方案摘要</span>
                <p>{doc.summary || '尚未填写摘要。'}</p>
              </div>
              <div className="r5-summary-outline">
                <h2>本稿结构</h2>
                <ul>{currentBlocks.filter((b) => b.kind === 'heading').map((b) => <li key={b.id}>{b.text}</li>)}</ul>
                <p className="r5-muted">仅展示摘要与结构；完整内容、引用和批注请切换到「阅读全文」。</p>
                <button type="button" className="r5-btn" onClick={() => setViewMode('full')}>阅读全文</button>
              </div>
            </div>
          )}

          {viewMode === 'diff' && !editing && renderDiff()}

          {editing && (
            <form className="r5-edit-form" onSubmit={submitRevision} aria-busy={editBusy}>
              <div className="r5-edit-head">
                <div><strong>编辑文稿</strong><p>基于第 {doc.version} 稿修订，提交后生成第 {doc.version + 1} 稿；旧稿、引用与批注保持不变。</p></div>
              </div>
              {editBlocks.map((block, index) => block.kind === 'heading' ? (
                <div key={block.id} className="r5-edit-block is-heading">
                  <label htmlFor={`edit-${block.id}`}>标题</label>
                  <input id={`edit-${block.id}`} className="r5-edit-heading-input" value={block.text} disabled={editBusy}
                    onChange={(e) => updateEditBlock(index, e.target.value)} />
                </div>
              ) : (
                <div key={block.id} className="r5-edit-block">
                  <label htmlFor={`edit-${block.id}`}>第 {block.number} 段</label>
                  <textarea id={`edit-${block.id}`} className="r5-textarea" rows={3} value={block.text} disabled={editBusy}
                    onChange={(e) => updateEditBlock(index, e.target.value)} />
                </div>
              ))}
              {currentVersionAnnotations.length > 0 && (
                <fieldset className="r5-edit-responses">
                  <legend>回应上一版意见（{currentVersionAnnotations.length} 条）</legend>
                  {currentVersionAnnotations.map((ann, index) => (
                    <div key={ann.id} className="r5-response-editor">
                      <blockquote className="r5-ann-quote">{ann.quote}</blockquote>
                      <p className="r5-response-comment"><strong>第 {paragraphNumber(currentBlocks, ann.paragraph_id)} 段</strong> · {ann.comment}</p>
                      <div className="r5-response-grid">
                        <div>
                          <label htmlFor={`resp-status-${index}`}>处理结果</label>
                          <select id={`resp-status-${index}`} className="r5-input" value={responses[ann.id]?.status || 'accepted'} disabled={editBusy}
                            onChange={(e) => setResponses((prev) => ({ ...prev, [ann.id]: { status: e.target.value, note: prev[ann.id]?.note || '' } }))}>
                            <option value="accepted">已采纳</option>
                            <option value="partial">部分采纳</option>
                            <option value="rejected">未采纳</option>
                            <option value="clarify">需澄清</option>
                          </select>
                        </div>
                        <div>
                          <label htmlFor={`resp-note-${index}`}>回应说明</label>
                          <input id={`resp-note-${index}`} className="r5-input" value={responses[ann.id]?.note || ''} disabled={editBusy}
                            onChange={(e) => setResponses((prev) => ({ ...prev, [ann.id]: { status: prev[ann.id]?.status || 'accepted', note: e.target.value } }))}
                            placeholder="说明如何回应这条意见" />
                        </div>
                      </div>
                    </div>
                  ))}
                </fieldset>
              )}
              <div className="r5-edit-block">
                <label htmlFor="r5-edit-summary">修订说明</label>
                <input id="r5-edit-summary" className="r5-input" value={editSummary} disabled={editBusy}
                  placeholder="本次修改了什么、回应了哪些意见" onChange={(e) => setEditSummary(e.target.value)} />
              </div>
              {editError && <p role="alert" className="r5-inline-error">{editError}</p>}
              <div className="r5-edit-actions">
                <button type="submit" className="r5-btn r5-btn-accent" disabled={editBusy} aria-busy={editBusy}>{editBusy ? '提交中…' : `提交第 ${doc.version + 1} 稿`}</button>
                <button type="button" className="r5-btn" disabled={editBusy} onClick={() => { setEditing(false); setEditError(''); }}>取消</button>
              </div>
            </form>
          )}

          {fullTextEnd && (
            <>
              <div className="r5-doc-end"><span>全文完</span></div>
              <div className="r5-doc-foot-actions">
                <button type="button" className="r5-btn r5-btn-sm" onClick={() => setViewMode('diff')}>查看修订对照</button>
                {reviewEnabled && <button type="button" className="r5-link-arrow" onClick={() => reviewRef.current?.focus()}>写审阅结论</button>}
              </div>
            </>
          )}
        </article>

        <aside className="r5-review-side" aria-label="审阅侧栏">
          <section className="r5-side-card r5-review-card-side" aria-labelledby="r5-review-title">
            <div className="r5-side-head">
              <h2 id="r5-review-title">{scene?.sections?.review || '审阅结论'}</h2>
              <span className={`r5-pill r5-pill-${reviewChipTone}`}>{statusLabel(reviewStatus)}</span>
            </div>
            <div className="r5-side-deadlines">
              {doc.review_due && <span className={docDueState === 'overdue' ? 'r5-overdue-text' : ''}>审阅 <time dateTime={doc.review_due}>{dueLabel(doc.review_due, today)}</time></span>}
              {doc.due_delivery && <span>交付 <time dateTime={doc.due_delivery}>{dueLabel(doc.due_delivery, today)}</time></span>}
            </div>

            {!reviewEnabled && (
              <div className="r5-review-record">
                <strong>无需送审</strong>
                <p>当前场景模板未启用送审，可以直接阅读、编辑与批注。</p>
              </div>
            )}
            {reviewEnabled && reviewStatus === 'pending' && (
              <>
                <textarea ref={reviewRef} className="r5-textarea r5-review-textarea" rows={4} aria-label="整体审阅意见"
                  placeholder="写下对整篇方案的意见…" value={reviewNote} disabled={!canReviewCurrent || Boolean(reviewBusy)}
                  onChange={(e) => setReviewNote(e.target.value)} />
                {!isViewingCurrent && <p className="r5-muted">正在查看旧稿，请回到当前稿后提交审阅。</p>}
                {isViewingCurrent && !canReview && <p className="r5-side-hint">当前角色可以阅读、编辑或批注，审阅结论由审阅人或项目所有者提交。</p>}
                {reviewError && <p role="alert" className="r5-inline-error">{reviewError}</p>}
                {reviewNotice && <p role="status" className="r5-inline-note">{reviewNotice}</p>}
                <div className="r5-review-actions">
                  <button type="button" className="r5-btn r5-btn-sm" disabled={!canReviewCurrent || Boolean(reviewBusy)}
                    onClick={() => void submitReview('return')}>{reviewBusy === 'return' ? '提交中…' : (scene?.return_label || '退回修订')}</button>
                  <button type="button" className="r5-btn r5-btn-accent r5-btn-sm" disabled={!canReviewCurrent || Boolean(reviewBusy)}
                    onClick={() => void submitReview('approve')}>{reviewBusy === 'approve' ? '提交中…' : (scene?.approve_label || '同意方向')}</button>
                </div>
                <p className="r5-side-hint">退回时请写明原因。批注只针对原句。</p>
              </>
            )}
            {reviewStatus !== 'pending' && (
              <>
                <div className={`r5-review-record is-${reviewStatus}`}>
                  <strong>{statusLabel(reviewStatus)}</strong>
                  <p>{review.note || (reviewStatus === 'approved' ? '方向已同意，成果仍需人工验收。' : '等待作者提交新稿。')}</p>
                  <small>{review.reviewer || '审阅人'} · {review.updated_at ? formatDateTime(review.updated_at) : ''}</small>
                </div>
                {reviewError && <p role="alert" className="r5-inline-error">{reviewError}</p>}
                {reviewNotice && <p role="status" className="r5-inline-note">{reviewNotice}</p>}
                {reviewStatus === 'approved' && <p className="r5-side-hint">方向通过不会把样机标记为验收；请到项目成果区单独验收。</p>}
                {canReviewCurrent && (
                  <button type="button" className="r5-text-btn" disabled={Boolean(reviewBusy)} onClick={() => void submitReview('reopen')}>
                    {reviewBusy === 'reopen' ? '处理中…' : '重新打开审阅'}
                  </button>
                )}
              </>
            )}
          </section>

          <section className="r5-side-card" aria-labelledby="r5-anns-title">
            <div className="r5-side-head">
              <h2 id="r5-anns-title">{scene?.sections?.annotations || '批注'} <span className="r5-count">{versionAnnotations.length}</span></h2>
              <Icon name="comment" size={17} />
            </div>
            {versionAnnotations.length === 0 ? (
              <p className="r5-muted r5-side-empty">还没有批注。选中正文中的原句即可添加，或点击段落右侧的批注按钮。</p>
            ) : (
              <div className="r5-ann-list">
                <p className="r5-side-hint">选中段内文字写批注，或点段落旁图标批整段。</p>
                {versionAnnotations.map((ann) => {
                  const block = paragraphBlocks.find((b) => b.id === ann.paragraph_id);
                  const locatable = block ? locateAnnotation(block, ann).ok : false;
                  return (
                    <article key={ann.id} id={`ann-item-${ann.id}`} className={`r5-ann-item ${activeAnnId === ann.id ? 'is-active' : ''}`}>
                      <button type="button" className="r5-ann-item-head" onClick={() => jumpToAnnotation(ann)}>
                        <span>第 {paragraphNumber(currentBlocks, ann.paragraph_id)} 段{ann.visibility === 'private' && <em className="r5-private-tag">私密</em>}</span>
                        <Icon name="arrow-up-right" size={14} />
                      </button>
                      <blockquote className="r5-ann-item-quote">{ann.quote}</blockquote>
                      <p className="r5-ann-item-comment">{ann.comment}</p>
                      <div className="r5-ann-item-foot">
                        <span>{intentLabel(ann.intent)} · {ann.author_label || '审阅人'}</span>
                        {canComment && isViewingCurrent && (
                          <button type="button" className="r5-icon-btn r5-ann-delete" aria-label={`撤回批注：${ann.quote}`} title="撤回批注" onClick={() => void deleteAnnotation(ann.id)}>
                            <Icon name="trash" size={13} />
                          </button>
                        )}
                      </div>
                      {!locatable && <p className="r5-ann-warning">原句在当前稿中无法唯一定位，已保留原稿引用。</p>}
                    </article>
                  );
                })}
              </div>
            )}
          </section>

          {responseItems.length > 0 && (
            <section className="r5-side-card" aria-labelledby="r5-responses-title">
              <div className="r5-side-head">
                <h2 id="r5-responses-title">{scene?.sections?.responses || '上一版意见'} <span className="r5-count">{responseItems.length}</span></h2>
              </div>
              <div className="r5-response-list">
                {responseItems.map(({ ann, response }) => (
                  <article key={ann.id} className="r5-response-item">
                    <blockquote className="r5-ann-item-quote">{ann.quote}</blockquote>
                    <p className="r5-ann-item-comment">{ann.comment}</p>
                    <div className="r5-response-meta">
                      <span className={`r5-pill ${response.status === 'accepted' ? 'r5-pill-ok' : 'r5-pill-warn'}`}>{responseLabel(response.status || 'clarify')}</span>
                      <span>{ann.author_label || '审阅人'} · 第 {paragraphNumber(BlocksForVersion(docData, viewedVersion - 1), ann.paragraph_id)} 段</span>
                    </div>
                    {response.note && <p className="r5-response-note">{response.note}</p>}
                  </article>
                ))}
              </div>
            </section>
          )}

          <section className="r5-side-card" aria-labelledby="r5-history-title">
            <div className="r5-side-head"><h2 id="r5-history-title">{scene?.sections?.versions || '历史版本'}</h2></div>
            <div className="r5-version-list">
              {docVersions.map((v) => (
                <button key={v.version} type="button" className={`r5-version-item ${viewedVersion === v.version ? 'is-active' : ''}`}
                  aria-pressed={viewedVersion === v.version} onClick={() => { setViewVersion(v.version); setViewMode('full'); setEditing(false); }}>
                  <span className="r5-version-label">{v.label}{v.is_current ? <em>当前</em> : null}</span>
                  <span className="r5-version-date">{formatMonthDay(v.created_at)}{v.annotation_count ? ` · ${v.annotation_count} 条批注` : ''}</span>
                  {v.summary && <span className="r5-version-summary">{v.summary}</span>}
                </button>
              ))}
            </div>
            <p className="r5-side-hint">每次提交保留当时的原文和意见。</p>
          </section>

        </aside>
      </div>
    </div>
  );
}

export default function ReviewPage() {
  const { slug = '', docId = '' } = useParams();
  const state = useApi(() => r5Api.document(docId), [docId]);
  useLiveRefresh(state.reload, !isStatic);
  const [live, setLive] = useState<R5Document | null>(null);
  useEffect(() => { if (state.data) setLive(state.data); }, [state.data]);
  useEffect(() => { setLive(null); }, [docId]);
  useEffect(() => {
    const sceneHandler = () => state.reload();
    window.addEventListener('r5:scene-changed', sceneHandler);
    return () => window.removeEventListener('r5:scene-changed', sceneHandler);
  }, [state.reload]);
  if (!slug) return null;
  if (state.error && state.data === null && live === null) {
    return <Layout><div className="r5-page"><ErrorBox message={state.error} onRetry={state.reload} /></div></Layout>;
  }
  if (live === null) {
    return <Layout><div className="r5-page"><Loading what="载入方案" /></div></Layout>;
  }
  return (
    <Layout>
      {state.error && <p role="status" className="r5-inline-note">后台更新暂不可用，正在显示上次内容。</p>}
      <ReviewContent docId={docId} docData={live} setDocData={setLive} reload={state.reload} />
    </Layout>
  );
}
