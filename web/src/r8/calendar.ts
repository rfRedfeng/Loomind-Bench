import { addDays, dayDiff } from '../r5/ui';

export type CalendarItem = {
  id: string;
  kind: string;
  date: string;
  time: string;
  timezone?: string;
  due: string;
  original_due: string;
  title: string;
  project_slug: string;
  project_name: string;
  workflow_id: string;
  task_id: string;
  target_route: string;
  editable: boolean;
  note: string;
  state: string;
  actor: string;
  at_risk: boolean;
  slipped: boolean;
  delayed?: boolean;
  completed?: boolean;
  overdue?: boolean;
};

export type ScheduleGroup = {
  project_slug: string;
  project_name: string;
  total: number;
  tasks: number;
  deliveries: number;
  working: number;
};

export type UnifiedSchedule = {
  timezone: string;
  today: string;
  schedule_revision: number;
  can_edit_personal: boolean;
  items: CalendarItem[];
  unscheduled: CalendarItem[];
  unscheduled_groups: ScheduleGroup[];
};

export const labels: Record<string, string> = {
  personal: '个人日程', delivery: '交付', verification: '验证', review: '审阅',
  handoff: '交接', deadline: '项目截止', task: '工程任务',
};

const states: Record<string, string> = {
  working: '执行中', claimed: '已认领', submitted: '已提交', unknown: '状态未知',
  accepted: '已完成', cancelled: '已取消', scheduled: '', open: '', available: '可接收',
  unavailable: '不可用', pending: '待处理', completed: '已完成',
};

export function statusText(item: CalendarItem) {
  return item.completed ? '已完成' : (states[item.state] ?? item.state);
}

export function tone(item: CalendarItem) {
  if (item.completed) return 'ok';
  if (item.overdue) return 'bad';
  if (item.at_risk) return 'warn';
  return item.kind === 'personal' ? 'personal' : 'accent';
}

export function visibleItems(items: CalendarItem[]) {
  const seen = new Set<string>();
  return items.filter(item => {
    const key = `${item.kind}:${item.id}`;
    if (item.state === 'cancelled' || seen.has(key)) return false;
    seen.add(key);
    return true;
  });
}

export function weekday(iso: string) {
  return (new Date(iso).getUTCDay() + 6) % 7;
}

export function daysInView(selected: string, weekly: boolean) {
  const first = weekly ? addDays(selected, -weekday(selected)) : selected.slice(0, 8) + '01';
  const count = weekly ? 7 : new Date(Date.UTC(+first.slice(0, 4), +first.slice(5, 7), 0)).getUTCDate();
  return Array.from({ length: count }, (_, i) => addDays(first, i));
}

export function nextPeriod(iso: string, weekly: boolean, step: number) {
  if (weekly) return addDays(iso, step * 7);
  const first = iso.slice(0, 8) + '01';
  return addDays(first, step < 0 ? -1 : 31).slice(0, 8) + '01';
}

export function reminderText(item: CalendarItem, today: string) {
  const days = dayDiff(item.date, today);
  if (days < 0) return `已逾期 ${-days} 天`;
  if (item.overdue) return '已逾期';
  return days === 0 ? '今天到期' : `还剩 ${days} 天`;
}

export function reminders(items: CalendarItem[], today: string, selected: string) {
  // Keep the nearest future delivery visible even when many older tasks are late.
  const due = items.filter(item => !['personal', 'handoff'].includes(item.kind)
    && !item.completed && item.state !== 'cancelled' && item.date !== selected);
  const late = due.filter(item => item.overdue).slice(-2);
  const upcoming = due.filter(item => !item.overdue && item.date >= today);
  return [...late, ...upcoming.slice(0, Math.max(2, 3 - late.length))];
}
