import { useCallback, useEffect, useRef, useState } from 'react';
import Bars from '../../components/BarChart';
import { Empty } from '../../components/States';
import type { ComponentProps } from '../types';
import { aggregateDataset, type DatasetAggregateResult } from '../actions';
import { formatValue } from './format';

export default function ChartCard({ config }: ComponentProps) {
  const source = String(config.source || '');
  const groupBy = String(config.groupBy || '');
  const metricOp = config.metricOp === 'sum' || config.metricOp === 'avg' ? config.metricOp : 'count';
  const metricField = typeof config.metricField === 'string' && config.metricField ? config.metricField : undefined;
  const label = String(config.label || config.heading || '');

  const [result, setResult] = useState<DatasetAggregateResult['data'] | null>(null);
  const [error, setError] = useState('');
  const seqRef = useRef(0);

  const load = useCallback(async () => {
    if (!source || !groupBy) return;
    const seq = ++seqRef.current;
    try {
      const res = await aggregateDataset(source, {
        op: 'group_by',
        group_by: groupBy,
        metric_op: metricOp,
        metric_field: metricField,
        label,
      });
      if (seq !== seqRef.current) return;
      setResult(res.data);
      setError('');
    } catch (err) {
      if (seq !== seqRef.current) return;
      setResult(null);
      setError((err as Error)?.message || '图表统计暂不可用');
    }
  }, [source, groupBy, metricOp, metricField, label]);

  useEffect(() => {
    void load();
    const onLive = () => { void load(); };
    window.addEventListener('loomind:live-update', onLive);
    return () => window.removeEventListener('loomind:live-update', onLive);
  }, [load]);

  if (error) {
    return <p role="alert" className="text-xs text-bad">{error}</p>;
  }
  if (!result) {
    return <p className="text-sm text-dim">正在加载图表…</p>;
  }

  const buckets = (result.buckets || []).map((b) => ({ label: b.label, value: Number(b.value || 0) }));
  return (
    <div className="p1-chart-shell">
      <div className="text-xs text-dim">
        口径：{result.label}（{metricOp === 'count' ? '计数' : metricOp === 'sum' ? '求和' : '均值'} · 共 {result.total} 条）
      </div>
      {buckets.length ? (
        <Bars data={buckets} height={160} format={(n) => formatValue(n, config.format)} />
      ) : (
        <Empty>暂无分组数据。</Empty>
      )}
    </div>
  );
}
