import { useCallback, useEffect, useMemo, useRef, useState, type FormEvent } from 'react';
import { ApiError, request } from '../api';
import { newRequestId } from '../r5/api';
import Layout from '../components/Layout';
import { ErrorBox, Loading } from '../components/States';
import { useLiveRefresh } from '../hooks/useLiveRefresh';
import { labels, visibleItems, type CalendarItem, type UnifiedSchedule } from '../r8/calendar';
import { ScheduleBacklog } from '../r8/ScheduleBacklog';
import { SchedulePlanner } from '../r8/SchedulePlanner';
import '../r6/r6.css';
import '../r8/calendar.css';

type PersonalDraft = {
  id: string;
  revision: number;
  date: string;
  time: string;
  title: string;
  note: string;
  timezone: string;
};

export default function UnifiedSchedulePage() {
  const [data, setData] = useState<UnifiedSchedule | null>(null);
  const [error, setError] = useState('');
  const [weekly, setWeekly] = useState(false);
  const [kindFilter, setKindFilter] = useState('');
  const [selected, setSelected] = useState('');
  const [busy, setBusy] = useState(false);
  const [actionError, setActionError] = useState('');
  const dialog = useRef<HTMLDialogElement>(null);
  const [draft, setDraft] = useState<PersonalDraft | null>(null);
  const loadVersion = useRef(0);
  const locateId = useRef('');

  const load = useCallback(async () => {
    const version = ++loadVersion.current;
    try {
      const result = await request<UnifiedSchedule>('/api/v1/r6/schedule');
      if (version !== loadVersion.current) return;
      setError('');
      setData(result);
      if (locateId.current) {
        const saved = result.items.find(item => item.kind === 'personal' && item.id === locateId.current);
        if (saved) setSelected(saved.date);
        locateId.current = '';
      }
    } catch (e) {
      if (version !== loadVersion.current) return;
      setError(e instanceof Error ? e.message : '加载统一日程失败');
      setData(null);
    }
  }, []);

  useEffect(() => { void load(); }, [load]);
  useLiveRefresh(load);

  const visible = useMemo(() => visibleItems(data?.items || []), [data]);
  const items = useMemo(() => visible.filter(it => !kindFilter || it.kind === kindFilter), [visible, kindFilter]);
  const stale = draft && data && draft.revision !== data.schedule_revision;
  const latest = stale && draft?.id ? visible.find(it => it.kind === 'personal' && it.id === draft.id) : undefined;

  function openPersonal(item?: CalendarItem) {
    if (!data?.can_edit_personal) return;
    setDraft({
      id: item?.id || '', revision: data.schedule_revision,
      date: item?.due.slice(0, 10) || selected || data.today,
      time: item?.due.slice(11, 16) || '',
      title: item?.title || '', note: item?.note || '',
      timezone: item?.timezone || data.timezone,
    });
    setActionError('');
  }

  useEffect(() => {
    if (draft && !dialog.current?.open) dialog.current?.showModal();
  }, [draft]);

  async function savePersonal(e: FormEvent<HTMLFormElement>) {
    e.preventDefault();
    if (busy || stale || !draft || !data?.can_edit_personal) return;
    const values = new FormData(e.currentTarget);
    setBusy(true);
    setActionError('');
    try {
      const result = await request<{ id: string }>('/api/v1/data/schedules/operations', {
        method: 'POST',
        body: JSON.stringify({
          operation: draft.id ? 'update' : 'create', id: draft.id || undefined,
          request_id: newRequestId('sched'), expected_revision: draft.revision,
          data: { ...Object.fromEntries(values), timezone: draft.timezone },
        }),
      });
      dialog.current?.close();
      setKindFilter('');
      locateId.current = result.id;
      await load();
    } catch (ex) {
      if (ex instanceof ApiError && ex.status === 409) {
        setActionError('个人日程已更新，正在读取最新版本。');
        await load();
      } else setActionError(ex instanceof Error ? ex.message : '保存日程失败');
    } finally {
      setBusy(false);
    }
  }

  async function cancelPersonal(id: string) {
    if (!data?.can_edit_personal || busy) return;
    setBusy(true);
    try {
      await request('/api/v1/data/schedules/operations', {
        method: 'POST',
        body: JSON.stringify({
          operation: 'cancel', id, request_id: newRequestId('sched'),
          expected_revision: data.schedule_revision,
        }),
      });
      await load();
    } catch (ex) {
      setError(ex instanceof Error ? ex.message : '取消日程失败');
    } finally {
      setBusy(false);
    }
  }

  return (
    <Layout>
      <div className="r8-calendar">
        <header className="cal-row cal-header">
          <div className="cal-title">
            <h1>日程</h1>
            {data && <small>{visible.length} 项已定日期 · {data.unscheduled.length} 项待排期</small>}
          </div>
          {data && <div className="cal-controls">
            <select aria-label="按来源筛选已定日期" value={kindFilter} onChange={e => setKindFilter(e.target.value)}>
              <option value="">全部来源</option>
              {Object.entries(labels).map(([kind, label]) => <option key={kind} value={kind}>{label}</option>)}
            </select>
            <button type="button" aria-pressed={!weekly} onClick={() => setWeekly(false)}>月视图</button>
            <button type="button" aria-pressed={weekly} onClick={() => setWeekly(true)}>周视图</button>
            {data.can_edit_personal && <button type="button" className="cal-add" onClick={() => openPersonal()}>+ 记日程</button>}
          </div>}
        </header>
        {error && <ErrorBox message={error} onRetry={load} />}
        {!data && !error && <Loading what="载入统一日程" />}
        {data && <>
          <SchedulePlanner data={data} selected={selected || data.today} items={items} weekly={weekly}
            busy={busy} onSelect={setSelected} onEdit={openPersonal} onCancel={cancelPersonal} />
          <ScheduleBacklog data={data} />
          <small className="cal-zone">日程时区 · {data.timezone}</small>
        </>}
      </div>

      <dialog ref={dialog} className="r6-dialog" aria-labelledby="sched-dlg-title" onClose={() => setDraft(null)}>
        <div className="r6-dialog-head">
          <h2 id="sched-dlg-title" className="text-base font-semibold">{draft?.id ? '编辑个人日程' : '新增个人日程'}</h2>
        </div>
        {draft && <form onSubmit={savePersonal} aria-busy={busy} autoComplete="off" className="flex flex-col gap-3">
          <div className="grid grid-cols-1 sm:grid-cols-2 gap-2">
            <label className="flex flex-col gap-1 text-sm">
              日期
              <input className="r6-input" type="date" name="date" required defaultValue={draft.date} />
            </label>
            <label className="flex flex-col gap-1 text-sm">
              时间（可选）
              <input className="r6-input" type="time" name="time" defaultValue={draft.time} />
            </label>
          </div>
          <span className="r6-muted">时区 · {draft.timezone}，留空时间即为全天</span>
          <label className="flex flex-col gap-1 text-sm">
            事项标题
            <input className="r6-input" name="title" required pattern=".*\S.*" maxLength={240}
              enterKeyHint="next" defaultValue={draft.title} />
          </label>
          <label className="flex flex-col gap-1 text-sm">
            备注（可选）
            <textarea className="r6-textarea" name="note" rows={3} maxLength={10000} defaultValue={draft.note} />
          </label>
          {stale && data ? <div className="text-sm break-words" role="alert">
            <p>个人日程已更新，本次输入已保留。</p>
            {latest && <p>最新记录为 {latest.title} · {latest.due} {latest.timezone} {latest.note}</p>}
            {draft.id && !latest ? <p>原日程已取消、删除或不可访问。</p> :
              <button type="button" className="r6-link-btn" disabled={busy || !data.can_edit_personal}
                onClick={() => {
                  setDraft({ ...draft, revision: data.schedule_revision });
                  setActionError('');
                }}>已核对最新版本，继续编辑</button>}
          </div> : (actionError || error) && <div className="text-xs text-bad" role="alert">{actionError || error}</div>}
          <div className="r6-dialog-actions">
            <button type="button" className="r6-btn r6-btn-sm" onClick={() => dialog.current?.close()}>取消</button>
            <button type="submit" className="r6-btn primary r6-btn-sm" disabled={busy || !!stale || !data?.can_edit_personal}>保存日程</button>
          </div>
        </form>}
      </dialog>
    </Layout>
  );
}
