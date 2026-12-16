import { useCallback, useEffect, useRef, useState } from 'react';
import { Link } from 'react-router-dom';
import Bars from '../../components/BarChart';
import Stat from '../../components/Stat';
import { Empty } from '../../components/States';
import type { ComponentProps } from '../types';
import { readViewRef, type ViewRefResult } from '../actions';
import { formatValue } from './format';

export default function ViewRef({ config }: ComponentProps) {
  const targetApp = String(config.targetApp || '');
  const targetView = String(config.targetView || '');
  const heading = String(config.heading || '');
  const [data, setData] = useState<ViewRefResult | null>(null);
  const [error, setError] = useState<string>('');
  const seqRef = useRef(0);

  const load = useCallback(async () => {
    if (!targetApp || !targetView) {
      setData(null);
      setError('视图引用未配置目标');
      return;
    }
    const seq = ++seqRef.current;
    try {
      const res = await readViewRef(targetApp, targetView);
      if (seq !== seqRef.current) return;
      setData(res);
      setError('');
    } catch (err) {
      if (seq !== seqRef.current) return;
      setData(null);
      setError((err as Error)?.message || '引用来源不可用或无权限');
    }
  }, [targetApp, targetView]);

  useEffect(() => {
    void load();
    const onLive = () => { void load(); };
    window.addEventListener('loomind:live-update', onLive);
    return () => window.removeEventListener('loomind:live-update', onLive);
  }, [load]);

  if (error) {
    return <Stat label={heading || targetApp || '视图引用'} value="—" hint={error} tone="warn" />;
  }
  if (!data) {
    return <Stat label={heading || targetApp || '视图引用'} value="…" hint="加载实时引用中" />;
  }

  if (data.view_type === 'ChartCard' && data.chart) {
    const buckets = (data.chart.buckets || []).map((b) => ({ label: b.label, value: Number(b.value || 0) }));
    return (
      <div className="space-y-2">
        <div className="text-xs text-dim">
          来自 {data.app_label} · {data.chart.label}（共 {data.chart.total} 条）
        </div>
        {buckets.length ? (
          <Bars data={buckets} height={140} format={(n) => formatValue(n, config.format)} />
        ) : (
          <Empty>暂无分组数据。</Empty>
        )}
        {data.app_route && (
          <Link to={data.app_route} className="inline-block text-xs text-accent hover:underline">
            查看 {data.app_label}
          </Link>
        )}
      </div>
    );
  }

  const m = data.metric;
  if (!m) {
    return <Stat label={heading || targetApp || '视图引用'} value="—" hint="引用数据为空" tone="warn" />;
  }
  if (m.op === 'projection') {
    const ready = m.status === 'ready' && Boolean(m.data_available ?? m.defined) && m.value !== null && m.value !== undefined;
    const valueText = ready
      ? (m.unit === 'USD' ? `$${Number(m.value).toFixed(2)}` : `${formatValue(m.value ?? 0, config.format)} ${m.unit}`)
      : '—';
    const windowText = m.time_window === 'today' ? `今日 ${m.date || ''}` : '累计';
    const statusText = !ready
      ? (m.status === 'capability_unavailable' ? '来源已停用/未安装' : '采集失败或今日无样本')
      : `${windowText} · ${m.timezone}`;
    const hint = `来自 ${data.app_label} · usage · ${statusText}`;
    return (
      <div className="space-y-1">
        <Stat label={heading || m.label} value={valueText} hint={hint} tone={ready ? 'default' : 'warn'} />
        {data.app_route && (
          <Link to={data.app_route} className="inline-block text-xs text-accent hover:underline">
            查看 {data.app_label}
          </Link>
        )}
      </div>
    );
  }
  const value = !m.defined
    ? '—'
    : m.op === 'ratio'
      ? `${m.percent ?? 0}%`
      : (m.op === 'sum' || m.op === 'avg')
        ? formatValue(m.value ?? 0, config.format)
        : formatValue(m.count ?? 0, config.format);
  const hint = m.op === 'count'
    ? `来自 ${data.app_label} · ${m.label}（共 ${m.total} 条）`
    : m.op === 'ratio'
      ? (m.defined ? `来自 ${data.app_label} · ${m.label}（${m.matched ?? 0}/${m.total}）` : `来自 ${data.app_label} · 口径未定义`)
      : (m.defined ? `来自 ${data.app_label} · ${m.label}（样本 ${m.count ?? 0}/${m.total}）` : `来自 ${data.app_label} · 暂无数值样本`);

  return (
    <div className="space-y-1">
      <Stat label={heading || m.label} value={value} hint={hint} />
      {data.app_route && (
        <Link to={data.app_route} className="inline-block text-xs text-accent hover:underline">
          查看 {data.app_label}
        </Link>
      )}
    </div>
  );
}
