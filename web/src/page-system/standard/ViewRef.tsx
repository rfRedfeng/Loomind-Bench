import { useCallback, useEffect, useRef, useState } from 'react';
import { Link } from 'react-router-dom';
import Stat from '../../components/Stat';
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

  const m = data.metric;
  const value = !m.defined
    ? '—'
    : m.op === 'ratio'
      ? `${m.percent ?? 0}%`
      : formatValue(m.count ?? 0, config.format);
  const hint = m.op === 'count'
    ? `来自 ${data.app_label} · ${m.label}（共 ${m.total} 条）`
    : m.defined
      ? `来自 ${data.app_label} · ${m.label}（${m.matched ?? 0}/${m.total}）`
      : `来自 ${data.app_label} · 口径未定义`;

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
