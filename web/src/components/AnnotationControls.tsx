import { useEffect, useId, useRef, useState } from 'react';
import type { KeyboardEvent } from 'react';
import type { AnnotationRecord } from '../page-system/annotations';
import { isAnnotationStale } from '../page-system/annotations';

export type AnnotationControlsProps = {
  annotation?: AnnotationRecord | null;
  canEdit: boolean;
  saving?: boolean;
  error?: string;
  compact?: boolean;
  onToggleFlag: (nextFlagged: boolean) => unknown;
  onSaveNote: (note: string) => unknown;
};

function serverNoteOf(result: unknown, fallback: string): { note: string; saved: boolean } {
  if (result && typeof result === 'object' && 'note' in result) {
    return { note: String((result as AnnotationRecord).note || ''), saved: true };
  }
  return { note: fallback.trim(), saved: true };
}

export function AnnotationControls({
  annotation,
  canEdit,
  saving = false,
  error = '',
  compact = false,
  onToggleFlag,
  onSaveNote,
}: AnnotationControlsProps) {
  const serverNote = annotation?.note ?? '';
  const [baseline, setBaseline] = useState(serverNote);
  const baselineRef = useRef(serverNote);
  const [draft, setDraft] = useState(serverNote);
  const draftRef = useRef(serverNote);
  const [editing, setEditing] = useState(false);
  const editingRef = useRef(false);
  const [localSaving, setLocalSaving] = useState(false);
  const [localError, setLocalError] = useState('');
  const noteId = useId();
  const noteToggleRef = useRef<HTMLButtonElement>(null);

  const updateEditing = (next: boolean) => {
    editingRef.current = next;
    setEditing(next);
  };

  useEffect(() => {
    baselineRef.current = serverNote;
    setBaseline(serverNote);
    // While the editor is open, server echoes (including optimistic save and
    // rollback on failure) must never discard the user's in-progress draft.
    if (editingRef.current) return;
    draftRef.current = serverNote;
    setDraft(serverNote);
  }, [serverNote]);

  const flagged = Boolean(annotation?.flagged);
  const stale = annotation ? isAnnotationStale(annotation) : false;
  const versionChanged = Boolean(annotation?.version_changed);
  const dirty = draft !== baseline;
  const busy = saving || localSaving;
  const visibleError = error || localError;

  const updateDraft = (value: string) => {
    draftRef.current = value;
    setDraft(value);
  };

  const handleFlag = async () => {
    if (!canEdit || busy) return;
    setLocalError('');
    try {
      await onToggleFlag(!flagged);
    } catch (err: unknown) {
      setLocalError(err instanceof Error ? err.message : '保存标记失败');
    }
  };

  const handleSaveNote = async () => {
    if (!canEdit || busy) return;
    setLocalError('');
    setLocalSaving(true);
    try {
      const submitted = draftRef.current;
      const result = await onSaveNote(submitted);
      const saved = serverNoteOf(result, submitted);
      baselineRef.current = saved.note;
      setBaseline(saved.note);
      updateDraft(saved.note);
      if (!compact) updateEditing(false);
    } catch (err: unknown) {
      // Keep the draft intact so the user can retry without retyping.
      setLocalError(err instanceof Error ? err.message : '保存备注失败');
    } finally {
      setLocalSaving(false);
    }
  };

  const handleKeyDown = (event: KeyboardEvent<HTMLTextAreaElement>) => {
    if (event.key === 'Escape') {
      event.preventDefault();
      updateDraft(baselineRef.current);
      return;
    }
    if (event.key === 'Enter' && (event.metaKey || event.ctrlKey)) {
      event.preventDefault();
      void handleSaveNote();
    }
  };

  return (
    <div className={compact ? 'annotation-controls annotation-controls-compact' : 'annotation-controls'} data-annotation-state={stale ? 'stale' : 'valid'}>
      <div className="annotation-row">
        {canEdit ? (
          <button
            type="button"
            className="btn p1-btn-sm annotation-flag"
            aria-pressed={flagged}
            aria-label={compact ? '标记' : flagged ? '取消标记' : '标记'}
            disabled={busy}
            onClick={() => void handleFlag()}
          >
            {flagged ? '已标记' : '标记'}
          </button>
        ) : (!compact || flagged) && (
          <span className="annotation-flag-state" aria-label={flagged ? '已标记' : '未标记'}>
            {flagged ? '已标记' : '未标记'}
          </span>
        )}
        {annotation?.stale || stale ? (
          <span className="annotation-badge is-stale" role="status">
            来源已失效
          </span>
        ) : null}
        {versionChanged ? (
          <span className="annotation-badge is-stale" role="status">
            来源已更新
          </span>
        ) : null}
        {canEdit || (compact && serverNote) ? (
          <button
            type="button"
            className="btn p1-btn-sm annotation-note-toggle"
            ref={noteToggleRef}
            aria-expanded={editing}
            aria-controls={noteId}
            onClick={() => updateEditing(!editing)}
            disabled={busy}
          >
            {editing ? '收起备注' : serverNote ? (compact ? '备注 · 1' : '编辑备注') : '添加备注'}
          </button>
        ) : null}
        {saving ? <span className="annotation-hint">保存中…</span> : null}
      </div>

      {!compact && !editing && serverNote ? <p className="annotation-note">{serverNote}</p> : null}
      {!compact && !editing && !serverNote && !canEdit ? (
        <p className="annotation-hint">暂无备注</p>
      ) : null}

      <div id={noteId} className="annotation-detail" hidden={!editing}>
        {editing && !canEdit && serverNote ? <p className="annotation-note">{serverNote}</p> : null}
        {canEdit && editing ? (
          <div className="annotation-editor">
            <textarea
              className="p1-input annotation-textarea"
              aria-label="备注"
              value={draft}
              rows={3}
              maxLength={2000}
              disabled={busy}
              onChange={(event) => updateDraft(event.target.value)}
              onKeyDown={handleKeyDown}
            />
            <div className="annotation-row">
              <button
                type="button"
                className="btn btn-primary p1-btn-sm annotation-save"
                disabled={busy || !dirty}
                onClick={() => void handleSaveNote()}
              >
                {saving || localSaving ? '保存中…' : '保存备注'}
              </button>
              <button
                type="button"
                className="btn p1-btn-sm annotation-cancel"
                disabled={busy}
                onClick={() => {
                  updateEditing(false);
                  noteToggleRef.current?.focus();
                }}
              >
                收起
              </button>
              <span className="annotation-hint">Ctrl/Cmd+Enter 保存，Esc 还原</span>
            </div>
          </div>
        ) : null}
      </div>

      {visibleError ? (
        <p className="annotation-error" role="alert">
          {visibleError}
        </p>
      ) : null}
    </div>
  );
}
