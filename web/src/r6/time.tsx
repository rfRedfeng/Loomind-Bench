/** R6 shared time formatting built strictly on <time dateTime> + Intl.DateTimeFormat. */

const FMT_DATETIME = new Intl.DateTimeFormat('zh-CN', {
  month: '2-digit',
  day: '2-digit',
  hour: '2-digit',
  minute: '2-digit',
  hour12: false,
});

const FMT_TIME = new Intl.DateTimeFormat('zh-CN', {
  hour: '2-digit',
  minute: '2-digit',
  hour12: false,
});

const FMT_DATE = new Intl.DateTimeFormat('zh-CN', {
  year: 'numeric',
  month: '2-digit',
  day: '2-digit',
});

const FMT_SHORT_DATE = new Intl.DateTimeFormat('zh-CN', {
  month: 'numeric',
  day: 'numeric',
});

function parseIso(iso: string): Date | null {
  if (!iso) return null;
  const d = new Date(iso);
  return Number.isNaN(d.getTime()) ? null : d;
}

export function formatIso(iso: string, mode: 'datetime' | 'time' | 'date' | 'short' = 'datetime'): string {
  const d = parseIso(iso);
  if (!d) return iso || '未设';
  if (mode === 'time') return FMT_TIME.format(d);
  if (mode === 'date') return FMT_DATE.format(d);
  if (mode === 'short') return FMT_SHORT_DATE.format(d);
  return FMT_DATETIME.format(d);
}

export function TimeTag({
  iso,
  mode = 'datetime',
  className,
  fallback = '未设',
}: {
  iso?: string | null;
  mode?: 'datetime' | 'time' | 'date' | 'short';
  className?: string;
  fallback?: string;
}) {
  if (!iso) return <span className={className}>{fallback}</span>;
  return (
    <time dateTime={iso} className={className} title={formatIso(iso, 'datetime')}>
      {formatIso(iso, mode)}
    </time>
  );
}

export function formatDueCountdown(due: string, nowMs = Date.now()): { text: string; overdue: boolean } {
  const d = parseIso(due);
  if (!d) return { text: '未排期', overdue: false };
  const diffMin = Math.round((d.getTime() - nowMs) / 60000);
  if (diffMin < 0) {
    const abs = Math.abs(diffMin);
    if (abs < 60) return { text: `逾期 ${abs} 分`, overdue: true };
    if (abs < 1440) return { text: `逾期 ${Math.floor(abs / 60)} 时 ${abs % 60} 分`, overdue: true };
    return { text: `逾期 ${Math.floor(abs / 1440)} 天`, overdue: true };
  }
  if (diffMin < 60) return { text: `剩 ${diffMin} 分`, overdue: false };
  if (diffMin < 1440) return { text: `剩 ${Math.floor(diffMin / 60)} 时 ${diffMin % 60} 分`, overdue: false };
  return { text: `剩 ${Math.floor(diffMin / 1440)} 天`, overdue: false };
}

export function formatAgo(seconds: number): string {
  if (seconds < 60) return '刚刚';
  if (seconds < 3600) return `${Math.floor(seconds / 60)} 分钟前`;
  if (seconds < 86400) return `${Math.floor(seconds / 3600)} 小时前`;
  return `${Math.floor(seconds / 86400)} 天前`;
}

export function formatMinutesZh(seconds: number): string {
  const totalMin = Math.max(0, Math.floor(seconds / 60));
  if (totalMin < 60) return `${totalMin} 分`;
  const h = Math.floor(totalMin / 60);
  const m = totalMin % 60;
  return m > 0 ? `${h} 时 ${m} 分` : `${h} 时`;
}
