import type { ReactNode } from 'react';
import { mdToHtml } from '../lib/markdown';

export type IconName =
  | 'sparkle' | 'arrow-right' | 'arrow-up-right' | 'calendar' | 'clock' | 'comment'
  | 'flag' | 'check' | 'chevron-down' | 'chevron-right' | 'sliders' | 'lock'
  | 'close' | 'edit' | 'trash' | 'refresh' | 'info' | 'doc' | 'palette' | 'plus';

const PATHS: Record<IconName, ReactNode> = {
  sparkle: <path d="M12 3l1.7 5.1L19 9.8l-5.3 1.7L12 16.6l-1.7-5.1L5 9.8l5.3-1.7L12 3zm6.5 11l.9 2.6 2.6.9-2.6.9-.9 2.6-.9-2.6-2.6-.9 2.6-.9.9-2.6z" />,
  'arrow-right': <path d="M5 12h14m-6-6l6 6-6 6" />,
  'arrow-up-right': <path d="M7 17L17 7m-8 0h8v8" />,
  calendar: <><rect x="3.5" y="5" width="17" height="15.5" rx="2.5" /><path d="M8 3.5v3M16 3.5v3M3.5 10h17" /></>,
  clock: <><circle cx="12" cy="12" r="8.5" /><path d="M12 7.5V12l3 2" /></>,
  comment: <path d="M20 12a7.5 7.5 0 01-7.5 7.5H7l-3.5 2v-5.2A7.5 7.5 0 1112.5 4.5 7.5 7.5 0 0120 12z" />,
  flag: <path d="M6 21V4m0 1c3.2-2 6.2 2 11 0v9c-4.8 2-7.8-2-11 0" />,
  check: <path d="M5 12.5l4.3 4.3L19 6.8" />,
  'chevron-down': <path d="M6 9l6 6 6-6" />,
  'chevron-right': <path d="M9 6l6 6-6 6" />,
  sliders: <><path d="M4 7h10M18 7h2M4 17h2M10 17h10" /><circle cx="16" cy="7" r="2" /><circle cx="8" cy="17" r="2" /></>,
  lock: <><rect x="5" y="10.5" width="14" height="10" rx="2.5" /><path d="M8.5 10.5V8a3.5 3.5 0 017 0v2.5" /></>,
  close: <path d="M6 6l12 12M18 6L6 18" />,
  edit: <><path d="M4 20h4l10.5-10.5a2.1 2.1 0 00-3-3L5 17v3z" /><path d="M13.5 6.5l4 4" /></>,
  trash: <><path d="M4 7h16M9 7V4.5h6V7M6.5 7l1 13h9l1-13" /><path d="M10 11v5M14 11v5" /></>,
  refresh: <path d="M20 11a8 8 0 10-2.3 5.7M20 4v7h-7" />,
  info: <><circle cx="12" cy="12" r="8.5" /><path d="M12 11v5M12 7.6v.4" /></>,
  doc: <><path d="M6.5 3.5h7l4 4v13h-11z" /><path d="M13.5 3.5v4h4M9 12h6M9 15.5h6" /></>,
  palette: <><path d="M12 3.5a8.5 8.5 0 100 17c1.2 0 2-.8 2-1.8 0-1.1-.8-1.7-.8-2.7 0-1 .8-1.7 2-1.7h1.9a3.4 3.4 0 003.4-3.4C20 6.7 16.4 3.5 12 3.5z" /><circle cx="7.8" cy="11.5" r="1" fill="currentColor" stroke="none" /><circle cx="10.2" cy="7.6" r="1" fill="currentColor" stroke="none" /><circle cx="15" cy="7.6" r="1" fill="currentColor" stroke="none" /></>,
  plus: <path d="M12 5v14M5 12h14" />,
};

export function Icon({ name, size = 16, className = '' }: { name: IconName; size?: number; className?: string }) {
  return (
    <svg className={`r5-icon ${className}`} width={size} height={size} viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.7" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
      {PATHS[name]}
    </svg>
  );
}

export function BrandMark({ size = 26 }: { size?: number }) {
  return (
    <svg className="r5-brand-mark" width={size} height={size} viewBox="0 0 32 32" aria-hidden="true">
      <g transform="translate(6 0) skewX(-14)">
        <rect x="5" y="5" width="5.5" height="22" rx="2.4" fill="currentColor" opacity="0.95" />
        <rect x="13" y="5" width="5.5" height="22" rx="2.4" fill="currentColor" opacity="0.72" />
        <rect x="21" y="5" width="5.5" height="22" rx="2.4" fill="currentColor" opacity="0.48" />
      </g>
    </svg>
  );
}

export function Markdown({ markdown, className = '' }: { markdown: string; className?: string }) {
  return <div className={`prose-loomind r5-prose ${className}`} dangerouslySetInnerHTML={{ __html: mdToHtml(markdown || '') }} />;
}

export function dateOnly(value?: string | null): string {
  if (!value) return '';
  const m = /^(\d{4}-\d{2}-\d{2})/.exec(value);
  return m ? m[1] : '';
}

export function timeOf(value?: string | null): string {
  if (!value) return '';
  const m = /T(\d{2}:\d{2})/.exec(value);
  return m ? m[1] : '';
}

export function hasTime(value?: string | null): boolean {
  return Boolean(value && /T\d{2}:\d{2}/.test(value));
}

export function todayInZone(tz = 'Asia/Shanghai'): string {
  try {
    return new Intl.DateTimeFormat('en-CA', { timeZone: tz, year: 'numeric', month: '2-digit', day: '2-digit' }).format(new Date());
  } catch {
    const d = new Date();
    return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`;
  }
}

export function addDays(dateStr: string, days: number): string {
  const [y, m, d] = dateStr.split('-').map(Number);
  const date = new Date(Date.UTC(y, m - 1, d + days));
  return `${date.getUTCFullYear()}-${String(date.getUTCMonth() + 1).padStart(2, '0')}-${String(date.getUTCDate()).padStart(2, '0')}`;
}

export function dayDiff(a: string, b: string): number {
  if (!a || !b) return NaN;
  const [ay, am, ad] = a.split('-').map(Number);
  const [by, bm, bd] = b.split('-').map(Number);
  return Math.round((Date.UTC(ay, am - 1, ad) - Date.UTC(by, bm - 1, bd)) / 86400000);
}

export function formatMonthDay(value?: string | null): string {
  const d = dateOnly(value);
  if (!d) return '';
  const [, m, day] = d.split('-');
  return `${Number(m)} 月 ${Number(day)} 日`;
}

export function formatSlashDate(value?: string | null): string {
  const d = dateOnly(value);
  if (!d) return '';
  const [, m, day] = d.split('-');
  return `${m}/${day}`;
}

export function formatWeekday(dateStr: string, style: 'long' | 'short' = 'long'): string {
  if (!dateStr) return '';
  const date = new Date(`${dateStr}T00:00:00Z`);
  if (Number.isNaN(date.getTime())) return '';
  return new Intl.DateTimeFormat('zh-CN', { weekday: style, timeZone: 'UTC' }).format(date);
}

export function formatDateTime(value?: string | null): string {
  const d = dateOnly(value);
  if (!d) return '';
  const t = timeOf(value);
  return `${formatMonthDay(d)}${t ? ` ${t}` : ''}`;
}

export function relativeDay(value: string | null | undefined, today: string): string {
  const d = dateOnly(value);
  if (!d) return '';
  const diff = dayDiff(d, today);
  if (diff === 0) return '今天';
  if (diff === 1) return '明天';
  if (diff === -1) return '昨天';
  return `${Number(d.slice(5, 7))} 月 ${Number(d.slice(8, 10))} 日`;
}

export function dueState(value: string | null | undefined, today: string): 'unset' | 'overdue' | 'today' | 'future' {
  const d = dateOnly(value);
  if (!d) return 'unset';
  if (d < today) return 'overdue';
  if (d > today) return 'future';
  if (hasTime(value)) {
    const ts = new Date(value as string).getTime();
    if (!Number.isNaN(ts) && ts < Date.now()) return 'overdue';
  }
  return 'today';
}

export function dueLabel(value: string | null | undefined, today: string): string {
  const d = dateOnly(value);
  if (!d) return '未设期限';
  const rel = relativeDay(value, today);
  return `${rel}${timeOf(value) ? ` ${timeOf(value)}` : ''}`;
}

export function dueStateLabel(value: string | null | undefined, today: string): string {
  const state = dueState(value, today);
  if (state === 'unset') return '未设期限';
  if (state === 'overdue') return '已逾期';
  if (state === 'today') return '今天';
  return '未来';
}

export function initials(name: string): string {
  const trimmed = (name || '').trim();
  if (!trimmed) return '·';
  if (/^[\u4e00-\u9fff]/.test(trimmed)) return trimmed.slice(0, 1);
  const parts = trimmed.split(/\s+/).filter(Boolean);
  return (parts.length > 1 ? parts[0][0] + parts[1][0] : trimmed.slice(0, 2)).toUpperCase();
}

export function avatarTone(name: string): number {
  let sum = 0;
  for (let i = 0; i < name.length; i++) sum = (sum + name.charCodeAt(i) * (i + 3)) % 5;
  return sum;
}

export function Avatar({ name, size = 'md' }: { name: string; size?: 'sm' | 'md' | 'lg' }) {
  return (
    <span className={`r5-avatar r5-avatar-${size} r5-avatar-t${avatarTone(name || '·')}`} aria-hidden="true">
      {initials(name)}
    </span>
  );
}

export function StateMessage({ children, tone = 'empty' }: { children: ReactNode; tone?: 'empty' | 'error' }) {
  return <div className={`r5-state r5-state-${tone}`}>{children}</div>;
}

export function ProjectCover({ slug, name, imageUrl, className = '' }: { slug: string; name: string; imageUrl?: string; className?: string }) {
  if (imageUrl) {
    return <img className={`r5-cover-img ${className}`} src={imageUrl} alt={`${name} 预览图`} loading="lazy" />;
  }
  const tone = avatarTone(slug || name) % 3;
  return (
    <div className={`r5-cover-fallback r5-cover-t${tone} ${className}`} aria-hidden="true">
      <span>{initials(name)}</span>
    </div>
  );
}
