import { formatValue } from './format';

export type MetricSnapshot = {
  status?: string | null;
  reason?: string | null;
  data_available?: boolean | null;
  value?: number | string | null;
  value_is_zero?: boolean;
  unit?: string;
  time_window?: string;
  timezone?: string;
  date?: string;
  updated_at?: string | null;
  retained_snapshot?: boolean;
  health?: string;
  defined?: boolean;
};

export type MetricStatusOptions = {
  sourceLabel?: string;
  usageModule?: boolean;
};

export function metricDay(snapshot: MetricSnapshot): string {
  return ['今日', snapshot.date, snapshot.timezone].filter(Boolean).join(' · ');
}

export function metricWindowText(snapshot: MetricSnapshot): string {
  if (snapshot.time_window === 'today') return metricDay(snapshot);
  if (snapshot.time_window === 'cumulative') return '累计';
  return snapshot.time_window ? String(snapshot.time_window) : '当前';
}

export function metricStatusText(snapshot: MetricSnapshot, options: MetricStatusOptions = {}): string {
  const { sourceLabel = 'AI 用量', usageModule = false } = options;
  const status = String(snapshot.status || '');
  const reason = String(snapshot.reason || '');
  const day = metricDay(snapshot);
  const updated = snapshot.updated_at ? ` · 更新于 ${snapshot.updated_at}` : '';
  const ready =
    (status === 'ready' || !status) &&
    snapshot.data_available !== false &&
    snapshot.value !== null &&
    snapshot.value !== undefined;
  if (ready) return `${metricWindowText(snapshot)}${updated}`;
  switch (reason) {
    case 'disabled':
      return usageModule ? '用量模块已停用' : `${sourceLabel}已停用`;
    case 'uninstalled':
      return usageModule ? '用量采集器未安装' : `${sourceLabel}未安装`;
    case 'collection_failed':
      return '采集失败（数据不可用）';
    case 'stale':
      return `数据已过期${snapshot.updated_at ? `（最后更新于 ${snapshot.updated_at}）` : ''}`;
    case 'no_data_for_window':
    case 'empty':
      return `${day} · 暂无样本`;
    case 'invalid_window_value':
      return `${day} · 今日用量数据无效`;
    case 'no_total_tokens':
      return '累计用量暂无样本';
    case 'forbidden':
    case 'unauthorized':
      return '无权查看此指标';
    case 'not_found':
    case 'source_unavailable':
      return '来源不可用';
    default:
      if (status === 'capability_unavailable') return `${sourceLabel}不可用`;
      return `${metricWindowText(snapshot)} · 暂无样本`;
  }
}

export function metricErrorText(error: unknown, options: MetricStatusOptions = {}): string {
  const { sourceLabel = 'AI 用量', usageModule = false } = options;
  const err = error as { status?: number; reason?: string; message?: string } | null;
  const status = typeof err?.status === 'number' ? err.status : 0;
  const reason = String(err?.reason || '');
  if (status === 401 || status === 403 || reason === 'forbidden' || reason === 'unauthorized') {
    return '无权查看此指标';
  }
  if (status === 404 || reason === 'source_unavailable' || reason === 'not_found') {
    return '来源不可用';
  }
  if (reason === 'disabled' || reason === 'capability_unavailable') {
    return usageModule ? '用量模块已停用' : `${sourceLabel}已停用`;
  }
  if (reason === 'uninstalled') return usageModule ? '用量采集器未安装' : `${sourceLabel}未安装`;
  const raw = String(err?.message || '');
  if (!raw || /^请求失败（\d+）$/.test(raw)) return '加载失败';
  return raw;
}

export function formatMetricValue(value: number | string | null | undefined, unit?: string, format?: unknown): string {
  if (value === null || value === undefined) return '—';
  if (unit === 'USD') return `$${Number(value).toFixed(2)}`;
  const numeric = typeof value === 'number' ? value : Number(value);
  const formatted = Number.isFinite(numeric) ? formatValue(numeric, format) : String(value);
  return unit ? `${formatted} ${unit}` : formatted;
}

export function presentMetric(snapshot: MetricSnapshot | null | undefined, options: MetricStatusOptions & { format?: unknown } = {}) {
  const { sourceLabel = 'AI 用量', usageModule = false, format } = options;
  if (!snapshot) {
    return {
      available: false,
      valueText: '—',
      windowText: '当前',
      statusText: '加载中',
      hint: `${sourceLabel} · 加载中`,
      tone: 'default' as const,
    };
  }
  const status = String(snapshot.status || '');
  const available =
    (status === 'ready' || !status) &&
    snapshot.data_available !== false &&
    snapshot.value !== null &&
    snapshot.value !== undefined;
  const statusText = metricStatusText(snapshot, { sourceLabel, usageModule });
  return {
    available,
    valueText: available ? formatMetricValue(snapshot.value, snapshot.unit, format) : '—',
    windowText: metricWindowText(snapshot),
    statusText,
    hint: `${sourceLabel} · ${statusText}`,
    tone: available ? ('default' as const) : ('warn' as const),
  };
}
