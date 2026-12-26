import { useCallback, useEffect, useMemo, useRef, useState, type FormEvent } from 'react';
import { Link } from 'react-router-dom';
import { request } from '../api';
import Layout from '../components/Layout';
import { ErrorBox, Loading } from '../components/States';
import { useLiveRefresh } from '../hooks/useLiveRefresh';
import { TimeTag } from '../r6/time';
import '../r6/r6.css';

type UnifiedItem = {
  id: string;
  date: string;
  time: string;
  due: string;
  original_due: string;
  title: string;
  kind: string;
  source_kind?: string;
  project_slug: string;
  project_name: string;
  workflow_id: string;
  task_id: string;
  target_route?: string;
  editable?: boolean;
  note?: string;
  status: string;
  state: string;
  actor: string;
  at_risk: boolean;
  slipped: boolean;
};

type UnifiedSchedule = {
  ok: boolean;
  timezone: string;
  today: string;
  schedule_revision?: number;
  items: UnifiedItem[];
  unscheduled: UnifiedItem[];
};

const CSRF = { 'X-Loomind-CSRF': '1' };

const KIND_META: Record<string, { label: string; dot: string }> = {
  personal: { label: '个人日程', dot: 'info' },
  delivery: { label: '交付', dot: 'bad' },
  verification: { label: '验证', dot: 'ok' },
  review: { label: '审阅', dot: 'info' },
  handoff: { label: '交接', dot: 'warn' },
  deadline: { label: '项目截止', dot: 'bad' },
  task: { label: '工程任务', dot: 'unknown' },
};

function addDays(isoDate: string, days: number): string {
  const d = new Date(`${isoDate}T00:00:00`);
  d.setDate(d.getDate() + days);
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`;
}

function monthMatrix(anchorIso: string): Array<{ iso: string; dayNum: number; inMonth: boolean }> {
  const anchor = new Date(`${anchorIso}T00:00:00`);
  const year = anchor.getFullYear();
  const month = anchor.getMonth();
  const first = new Date(year, month, 1);
  const startOffset = (first.getDay() + 6) % 7; // Monday start
  const cells: Array<{ iso: string; dayNum: number; inMonth: boolean }> = [];
  for (let i = 0; i < 42; i++) {
    const d = new Date(year, month, 1 - startOffset + i);
    const iso = `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`;
    cells.push({ iso, dayNum: d.getDate(), inMonth: d.getMonth() === month });
  }
  return cells;
}

export default function UnifiedSchedulePage() {
  const [data, setData] = useState<UnifiedSchedule | null>(null);
  const [error, setError] = useState('');
  const [viewMode, setViewMode] = useState<'week' | 'month'>('week');
  const [kindFilter, setKindFilter] = useState('');
  const [selectedDate, setSelectedDate] = useState('');
  const [anchorDate, setAnchorDate] = useState('');
  const [busy, setBusy] = useState(false);
  const [actionErr, setActionErr] = useState('');

  // Personal schedule dialog (create / edit)
  const dialogRef = useRef<HTMLDialogElement>(null);
  const [editingId, setEditingId] = useState('');
  const [formDate, setFormDate] = useState('');
  const [formTime, setFormTime] = useState('');
  const [formTitle, setFormTitle] = useState('');
  const [formNote, setFormNote] = useState('');

  const load = useCallback(async () => {
    try {
      setError('');
      const res = await request<UnifiedSchedule>('/api/v1/r6/schedule?timezone=Asia%2FShanghai');
      setData(res);
      setSelectedDate((cur) => cur || res.today);
      setAnchorDate((cur) => cur || res.today);
    } catch (e) {
      setError(e instanceof Error ? e.message : '加载统一日程失败');
    }
  }, []);

  useEffect(() => { void load(); }, [load]);
  useLiveRefresh(() => void load(), true);

  const items = useMemo(() => {
    return (data?.items || []).filter((it) => {
      if (!kindFilter) return true;
      return (it.source_kind || it.kind) === kindFilter;
    });
  }, [data, kindFilter]);

  const weekDays = useMemo(() => {
    if (!data || !anchorDate) return [];
    const base = new Date(`${anchorDate}T00:00:00`);
    const offset = (base.getDay() + 6) % 7;
    const monday = addDays(anchorDate, -offset);
    return Array.from({ length: 7 }, (_, i) => {
      const iso = addDays(monday, i);
      const d = new Date(`${iso}T00:00:00`);
      return {
        iso,
        dayNum: d.getDate(),
        label: ['周一', '周二', '周三', '周四', '周五', '周六', '周日'][i],
        items: items.filter((it) => it.date === iso),
      };
    });
  }, [data, anchorDate, items]);

  const monthCells = useMemo(() => {
    if (!anchorDate) return [];
    return monthMatrix(anchorDate).map((cell) => ({
      ...cell,
      items: items.filter((it) => it.date === cell.iso),
    }));
  }, [anchorDate, items]);

  const dayItems = useMemo(
    () => (selectedDate ? items.filter((it) => it.date === selectedDate) : items),
    [items, selectedDate],
  );

  const upcomingMilestones = useMemo(() => {
    if (!data) return [];
    return (data.items || [])
      .filter((it) => ['delivery', 'verification', 'review', 'deadline'].includes(it.source_kind || it.kind) && it.date >= data.today)
      .slice(0, 6);
  }, [data]);

  const shiftPeriod = (dir: -1 | 1) => {
    if (!anchorDate) return;
    if (viewMode === 'week') {
      setAnchorDate(addDays(anchorDate, dir * 7));
    } else {
      const d = new Date(`${anchorDate}T00:00:00`);
      d.setMonth(d.getMonth() + dir);
      setAnchorDate(`${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-01`);
    }
  };

  const openCreate = () => {
    setEditingId('');
    setFormDate(selectedDate || data?.today || '');
    setFormTime('');
    setFormTitle('');
    setFormNote('');
    setActionErr('');
    dialogRef.current?.showModal();
  };

  const openEdit = (it: UnifiedItem) => {
    setEditingId(it.id);
    setFormDate(it.date);
    setFormTime(it.time || '');
    setFormTitle(it.title);
    setFormNote(it.note || '');
    setActionErr('');
    dialogRef.current?.showModal();
  };

  const submitPersonal = async (e: FormEvent) => {
    e.preventDefault();
    if (!formDate || !formTitle.trim() || busy) return;
    setBusy(true); setActionErr('');
    try {
      await request('/api/v1/data/schedules/operations', {
        method: 'POST',
        headers: CSRF,
        body: JSON.stringify({
          operation: editingId ? 'update' : 'create',
          ...(editingId ? { id: editingId } : {}),
          request_id: `sched-${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 8)}`,
          expected_revision: data?.schedule_revision ?? 0,
          data: {
            date: formDate,
            time: formTime.trim(),
            title: formTitle.trim(),
            note: formNote.trim(),
          },
        }),
      });
      dialogRef.current?.close();
      setSelectedDate(formDate);
      await load();
    } catch (ex) {
      setActionErr(ex instanceof Error ? ex.message : '保存日程失败');
    } finally {
      setBusy(false);
    }
  };

  const cancelPersonal = async (id: string) => {
    if (busy) return;
    setBusy(true); setActionErr('');
    try {
      await request('/api/v1/data/schedules/operations', {
        method: 'POST',
        headers: CSRF,
        body: JSON.stringify({
          operation: 'cancel',
          id,
          request_id: `sched-${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 8)}`,
          expected_revision: data?.schedule_revision ?? 0,
        }),
      });
      await load();
    } catch (ex) {
      setError(ex instanceof Error ? ex.message : '取消日程失败');
    } finally {
      setBusy(false);
    }
  };

  return (
    <Layout
      title="日程"
      actions={
        <div className="flex flex-wrap items-center gap-2">
          <button type="button" className={`r6-btn r6-btn-sm ${viewMode === 'week' ? 'primary' : ''}`} onClick={() => setViewMode('week')}>周视图</button>
          <button type="button" className={`r6-btn r6-btn-sm ${viewMode === 'month' ? 'primary' : ''}`} onClick={() => setViewMode('month')}>月视图</button>
          <button type="button" className="r6-btn primary r6-btn-sm" onClick={openCreate}>+ 记日程</button>
        </div>
      }
    >
      <div className="r6-page">
        {error && <ErrorBox message={error} onRetry={load} />}
        {!data && !error && <Loading what="载入统一日程" />}

        {data && (
          <>
            <div className="r6-card">
              <div className="r6-card-head">
                <div className="flex flex-wrap items-center gap-2">
                  <button type="button" className="r6-btn r6-btn-sm" aria-label="上一周期" onClick={() => shiftPeriod(-1)}>‹</button>
                  <button type="button" className="r6-btn r6-btn-sm" aria-label="下一周期" onClick={() => shiftPeriod(1)}>›</button>
                  <div className="r6-card-title ml-1">
                    {viewMode === 'week' && weekDays.length === 7
                      ? (<><TimeTag iso={`${weekDays[0].iso}T00:00:00`} mode="short" /> — <TimeTag iso={`${weekDays[6].iso}T00:00:00`} mode="short" /></>)
                      : anchorDate.slice(0, 7)}
                  </div>
                  <button type="button" className="r6-btn r6-btn-sm" onClick={() => { setAnchorDate(data.today); setSelectedDate(data.today); }}>今天</button>
                </div>

                <div className="flex flex-wrap items-center gap-1.5" role="group" aria-label="按来源筛选">
                  <button
                    type="button"
                    className={`r6-state-chip ${kindFilter === '' ? 'is-active' : ''}`}
                    onClick={() => setKindFilter('')}
                  >
                    全部 <strong>{data.items.length}</strong>
                  </button>
                  {(['personal', 'task', 'review', 'delivery', 'handoff', 'deadline'] as const).map((k) => (
                    <button
                      key={k}
                      type="button"
                      className={`r6-state-chip ${kindFilter === k ? 'is-active' : ''}`}
                      onClick={() => setKindFilter((cur) => (cur === k ? '' : k))}
                    >
                      <span className={`r6-dot ${KIND_META[k].dot}`} />
                      <span>{KIND_META[k].label}</span>
                    </button>
                  ))}
                </div>
              </div>

              {viewMode === 'week' ? (
                <div className="r6-schedule-grid">
                  {weekDays.map((day) => (
                    <button
                      key={day.iso}
                      type="button"
                      className={`r6-day-cell ${day.iso === data.today ? 'is-today' : ''} ${day.iso === selectedDate ? 'is-selected' : ''}`}
                      onClick={() => setSelectedDate(day.iso)}
                    >
                      <div className="r6-muted">{day.iso === data.today ? '今天' : day.label}</div>
                      <div className="font-semibold text-base">{day.dayNum}</div>
                      <div className="flex flex-wrap gap-1 mt-1">
                        {day.items.slice(0, 6).map((it) => (
                          <span key={it.id} className={`r6-dot ${(KIND_META[it.source_kind || it.kind] || KIND_META.task).dot}`} />
                        ))}
                      </div>
                    </button>
                  ))}
                </div>
              ) : (
                <div className="grid grid-cols-7 gap-1.5">
                  {['一', '二', '三', '四', '五', '六', '日'].map((w) => (
                    <div key={w} className="text-center text-xs text-faint py-1">周{w}</div>
                  ))}
                  {monthCells.map((cell) => (
                    <button
                      key={cell.iso}
                      type="button"
                      className={`r6-day-cell ${cell.iso === data.today ? 'is-today' : ''} ${cell.iso === selectedDate ? 'is-selected' : ''}`}
                      style={!cell.inMonth ? { opacity: 0.45 } : undefined}
                      onClick={() => setSelectedDate(cell.iso)}
                    >
                      <div className="text-xs font-medium">{cell.dayNum}</div>
                      <div className="flex flex-wrap gap-1 mt-1">
                        {cell.items.slice(0, 4).map((it) => (
                          <span key={it.id} className={`r6-dot ${(KIND_META[it.source_kind || it.kind] || KIND_META.task).dot}`} />
                        ))}
                      </div>
                    </button>
                  ))}
                </div>
              )}
            </div>

            <div className="r6-sched-cols">
              <section className="r6-card" aria-label="当日安排明细">
                <div className="r6-card-head">
                  <strong className="text-sm"><TimeTag iso={`${selectedDate || data.today}T00:00:00`} mode="date" /></strong>
                  <span className="r6-muted">{dayItems.length} 项安排</span>
                </div>
                {dayItems.length === 0 ? (
                  <div className="r6-muted py-4">所选日期暂无安排。可点击右上角「+ 记日程」新增个人日程。</div>
                ) : (
                  <div className="flex flex-col gap-2">
                    {dayItems.map((it) => {
                      const km = KIND_META[it.source_kind || it.kind] || KIND_META.task;
                      const isCancelled = it.status === 'cancelled';
                      const route = it.target_route || (it.task_id ? `/collaboration?project=${encodeURIComponent(it.project_slug)}&task=${encodeURIComponent(it.task_id)}&wf=${encodeURIComponent(it.workflow_id)}` : (it.project_slug ? `/projects/${it.project_slug}` : ''));
                      return (
                        <div key={it.id} className="r6-list-item" style={isCancelled ? { opacity: 0.55 } : undefined}>
                          <div className="flex flex-wrap items-center justify-between gap-2">
                            <div className="flex items-center gap-2 text-sm min-w-0">
                              <span className={`r6-dot ${km.dot}`} />
                              <span className="r6-mono text-xs text-faint">{it.time || '全天'}</span>
                              {route ? (
                                <Link to={route} className="font-semibold hover:underline truncate">{it.title}</Link>
                              ) : (
                                <strong className={isCancelled ? 'line-through' : ''}>{it.title}</strong>
                              )}
                            </div>
                            <div className="flex items-center gap-1.5">
                              {it.at_risk && <span className="r6-pill conflict">风险</span>}
                              {it.slipped && <span className="r6-pill waiting">已改期</span>}
                              {isCancelled && <span className="r6-pill unknown">已取消</span>}
                              <span className="r6-pill unknown">{km.label}</span>
                            </div>
                          </div>
                          <div className="flex flex-wrap items-center justify-between gap-2 mt-1">
                            <span className="r6-muted">
                              {it.project_name}{it.task_id ? ` · ${it.task_id}` : ''}{it.actor ? ` · ${it.actor}` : ''}
                              {it.note ? ` · ${it.note}` : ''}
                            </span>
                            {it.editable && !isCancelled && (
                              <span className="flex gap-2 text-xs">
                                <button type="button" className="r6-link-btn" onClick={() => openEdit(it)}>编辑</button>
                                <button type="button" className="r6-link-btn" disabled={busy} onClick={() => cancelPersonal(it.id)}>取消</button>
                              </span>
                            )}
                          </div>
                        </div>
                      );
                    })}
                  </div>
                )}
              </section>

              <aside className="r6-card flex flex-col gap-3" aria-label="近期关键交付">
                <div className="text-sm font-semibold">近期交付与审阅安排</div>
                {upcomingMilestones.length === 0 ? (
                  <div className="r6-muted">近期暂无交付或审阅里程碑。</div>
                ) : upcomingMilestones.map((ms) => {
                  const route = ms.target_route || (ms.project_slug ? `/projects/${ms.project_slug}` : '/collaboration');
                  return (
                    <div key={ms.id} className="r6-milestone-card">
                      <div className="flex flex-wrap items-center justify-between gap-2 text-xs">
                        <strong style={ms.at_risk ? { color: 'rgb(var(--c-bad))' } : undefined}>
                          {ms.date}{ms.time ? ` ${ms.time}` : ''}
                        </strong>
                        <span className="r6-muted">{ms.project_name}</span>
                      </div>
                      <Link to={route} className="text-sm font-semibold hover:underline">{ms.title}</Link>
                      {ms.at_risk && <div className="text-xs" style={{ color: 'rgb(var(--c-warn))' }}>存在依赖等待、冲突或逾期风险。</div>}
                    </div>
                  );
                })}
                {data.unscheduled.length > 0 && (
                  <div className="pt-2 border-t border-[rgb(var(--c-line))] r6-muted">
                    未排期任务：{data.unscheduled.map((u) => `${u.task_id} ${u.title}`).join('、')}
                  </div>
                )}
              </aside>
            </div>
          </>
        )}
      </div>

      <dialog ref={dialogRef} className="r6-dialog" aria-labelledby="sched-dlg-title">
        <div className="r6-dialog-head">
          <h2 id="sched-dlg-title" className="text-base font-semibold">{editingId ? '编辑个人日程' : '新增个人日程'}</h2>
          <button type="button" className="r6-btn r6-btn-sm" onClick={() => dialogRef.current?.close()}>取消</button>
        </div>
        <form onSubmit={submitPersonal} className="flex flex-col gap-3">
          <div className="grid grid-cols-1 sm:grid-cols-2 gap-2">
            <label className="flex flex-col gap-1 text-sm">
              <span>日期</span>
              <input className="r6-input" type="date" required value={formDate} onChange={(e) => setFormDate(e.target.value)} />
            </label>
            <label className="flex flex-col gap-1 text-sm">
              <span>时间（可选）</span>
              <input className="r6-input" type="time" value={formTime} onChange={(e) => setFormTime(e.target.value)} />
            </label>
          </div>
          <label className="flex flex-col gap-1 text-sm">
            <span>事项标题</span>
            <input className="r6-input" required placeholder="例如：评审双屏交互稿" value={formTitle} onChange={(e) => setFormTitle(e.target.value)} />
          </label>
          <label className="flex flex-col gap-1 text-sm">
            <span>备注（可选）</span>
            <textarea className="r6-textarea" rows={3} value={formNote} onChange={(e) => setFormNote(e.target.value)} />
          </label>
          {actionErr && <div className="text-xs" style={{ color: 'rgb(var(--c-bad))' }}>{actionErr}</div>}
          <div className="r6-dialog-actions">
            <button type="button" className="r6-btn r6-btn-sm" onClick={() => dialogRef.current?.close()}>取消</button>
            <button type="submit" className="r6-btn primary r6-btn-sm" disabled={busy || !formTitle.trim()}>保存日程</button>
          </div>
        </form>
      </dialog>
    </Layout>
  );
}
