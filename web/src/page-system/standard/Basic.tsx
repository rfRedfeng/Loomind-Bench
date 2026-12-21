import { metricErrorText, presentMetric, type MetricSnapshot } from './metricDisplay';
import type { ComponentProps } from '../types';
import { useCallback, useEffect, useLayoutEffect, useRef, useState } from 'react';
import Stat from '../../components/Stat';
import Bars from '../../components/BarChart';
import { formatValue } from './format';
import { Empty } from '../../components/States';
import { mdToHtml } from '../../lib/markdown';
import {
  aggregateDataset,
  readProviderMetric,
  readUsageSnapshot,
  type DatasetAggregateResult,
  type UsageProjectionEntry,
} from '../actions';

function UsageProjectionMetric({ config }: ComponentProps) {
  const projKey = String(config.projection || '');
  const heading = String(config.heading || config.label || projKey);
  const capabilityId = typeof config.capabilityId === 'string' && config.capabilityId ? config.capabilityId : '';
  const providerResource = String(config.providerResource || config.source || 'usage');
  const localId = typeof config.localId === 'string' && config.localId ? config.localId : undefined;
  const params = config.params && typeof config.params === 'object' && !Array.isArray(config.params)
    ? (config.params as Record<string, unknown>)
    : undefined;
  const paramsKey = JSON.stringify(params || null);
  const [entry, setEntry] = useState<UsageProjectionEntry | null>(null);
  const [error, setError] = useState<string>('');
  const seqRef = useRef(0);

  useEffect(() => {
    setEntry(null);
    setError('');
  }, [projKey, capabilityId, providerResource, localId, paramsKey]);

  const load = useCallback(async () => {
    const seq = ++seqRef.current;
    try {
      if (capabilityId) {
        const res = await readProviderMetric(providerResource, { capabilityId, localId, params });
        if (seq !== seqRef.current) return;
        const snapshot = res.data as unknown as UsageProjectionEntry | null;
        if (!snapshot || !snapshot.status) {
          setEntry(null);
          setError('暂无用量数据');
        } else {
          setEntry(snapshot);
          setError('');
        }
      } else {
        const res = await readUsageSnapshot();
        if (seq !== seqRef.current) return;
        const proj = res.data?.projections?.[projKey] ?? null;
        if (!proj) {
          setEntry(null);
          setError('暂无用量数据');
        } else {
          setEntry(proj);
          setError('');
        }
      }
    } catch (err) {
      if (seq !== seqRef.current) return;
      setEntry(null);
      setError(metricErrorText(err, { sourceLabel: 'AI 用量', usageModule: true }));
    }
  }, [projKey, capabilityId, providerResource, localId, paramsKey]);

  useEffect(() => {
    void load();
    const onLive = () => { void load(); };
    window.addEventListener('loomind:live-update', onLive);
    return () => window.removeEventListener('loomind:live-update', onLive);
  }, [load]);

  if (config.apiVersion !== undefined && String(config.apiVersion) !== '1') {
    return <Stat label={heading} value="—" hint="来源协议版本不兼容，已保留原引用，请检查迁移" tone="warn" />;
  }
  if (error) {
    return <Stat label={heading} value="—" hint={`AI 用量 · ${error}`} tone="warn" />;
  }
  if (!entry) {
    return <Stat label={heading} value="…" hint="AI 用量 · 加载中" />;
  }
  const view = presentMetric(entry, {
    sourceLabel: 'AI 用量',
    usageModule: true,
    format: config.format,
  });
  return <Stat label={heading} value={view.valueText} hint={view.hint} tone={view.tone} />;
}

function ProviderMetric({ config }: ComponentProps) {
  const resource = String(config.providerResource || config.resourceId || '');
  const heading = String(config.heading || config.label || resource || '指标');
  const localId = typeof config.localId === 'string' && config.localId ? config.localId : undefined;
  const capabilityId = typeof config.capabilityId === 'string' && config.capabilityId ? config.capabilityId : undefined;
  const params = config.params && typeof config.params === 'object' && !Array.isArray(config.params)
    ? (config.params as Record<string, unknown>)
    : undefined;
  const paramsKey = JSON.stringify(params || null);
  const [snapshot, setSnapshot] = useState<MetricSnapshot | null>(null);
  const [error, setError] = useState('');
  const seqRef = useRef(0);

  useEffect(() => {
    setSnapshot(null);
    setError('');
  }, [resource, localId, capabilityId, paramsKey]);

  const load = useCallback(async () => {
    const seq = ++seqRef.current;
    if (!resource) {
      setSnapshot(null);
      setError('来源未配置');
      return;
    }
    try {
      const res = await readProviderMetric(resource, { localId, capabilityId, params });
      if (seq !== seqRef.current) return;
      if (!res.data) {
        setSnapshot(null);
        setError('暂无数据');
      } else {
        setSnapshot(res.data as MetricSnapshot);
        setError('');
      }
    } catch (err) {
      if (seq !== seqRef.current) return;
      setSnapshot(null);
      setError(metricErrorText(err, { sourceLabel: String(config.sourceLabel || heading), usageModule: Boolean(config.usageModule) }));
    }
  }, [resource, localId, capabilityId, paramsKey, heading]);

  useEffect(() => {
    void load();
    const onLive = () => { void load(); };
    window.addEventListener('loomind:live-update', onLive);
    return () => window.removeEventListener('loomind:live-update', onLive);
  }, [load]);

  if (config.apiVersion !== undefined && String(config.apiVersion) !== '1') {
    return <Stat label={heading} value="—" hint="来源协议版本不兼容，已保留原引用，请检查迁移" tone="warn" />;
  }
  if (error) {
    return <Stat label={heading} value="—" hint={`${String(config.sourceLabel || heading)} · ${error}`} tone="warn" />;
  }
  if (!snapshot) {
    return <Stat label={heading} value="…" hint={`${String(config.sourceLabel || heading)} · 加载中`} />;
  }
  const view = presentMetric(snapshot, {
    sourceLabel: String(config.sourceLabel || heading),
    usageModule: Boolean(config.usageModule),
    format: config.format,
  });
  return <Stat label={heading} value={view.valueText} hint={view.hint} tone={view.tone} />;
}

function DatasetMetric({ config }: ComponentProps) {
  const source = String(config.source || '');
  const op = (config.op === 'ratio' || config.op === 'sum' || config.op === 'avg') ? config.op : 'count';
  const field = typeof config.field === 'string' && config.field ? config.field : undefined;
  const label = String(config.label || config.heading || '');
  const [result, setResult] = useState<DatasetAggregateResult['data'] | null>(null);
  const [error, setError] = useState<string>('');
  const seqRef = useRef(0);

  const load = useCallback(async () => {
    const seq = ++seqRef.current;
    try {
      const res = await aggregateDataset(source, { op, field, label });
      if (seq !== seqRef.current) return;
      setResult(res.data);
      setError('');
    } catch (err) {
      if (seq !== seqRef.current) return;
      setResult(null);
      setError(metricErrorText(err, { sourceLabel: String(config.sourceLabel || label || '数据集') }));
    }
  }, [source, op, field, label, config.sourceLabel]);

  useEffect(() => {
    void load();
    const onLive = () => { void load(); };
    window.addEventListener('loomind:live-update', onLive);
    return () => window.removeEventListener('loomind:live-update', onLive);
  }, [load]);

  if (config.apiVersion !== undefined && String(config.apiVersion) !== '1') {
    return <Stat label={label} value="—" hint="来源协议版本不兼容，已保留原引用，请检查迁移" tone="warn" />;
  }
  if (error) {
    return <Stat label={label} value="—" hint={error} tone="warn" />;
  }
  if (!result) {
    return <Stat label={label} value="…" hint="加载统计中" />;
  }
  const value = !result.defined
    ? '—'
    : result.op === 'ratio'
      ? `${result.percent ?? 0}%`
      : (result.op === 'sum' || result.op === 'avg')
        ? `${formatValue(result.value ?? 0, config.format)}${String(config.unit || '')}`
        : `${formatValue(result.count ?? 0, config.format)}${String(config.unit || '')}`;
  const hint = result.op === 'count'
    ? `口径：${result.label || '记录总数'}（共 ${result.total} 条）`
    : result.op === 'ratio'
      ? (result.defined ? `口径：${result.label}（${result.matched ?? 0}/${result.total}）` : '口径未定义')
      : (result.defined ? `口径：${result.label}（样本 ${result.count ?? 0}/${result.total}）` : '暂无数值样本');
  return <Stat label={String(config.heading || result.label || label)} value={value} hint={hint} tone={config.tone as 'default' | 'warn'} />;
}

const Metric = (props: ComponentProps) => {
  const { data, config } = props;
  if (config.source === 'usage' && typeof config.projection === 'string' && config.projection) {
    return <UsageProjectionMetric {...props} />;
  }
  if (
    (typeof config.providerResource === 'string' && config.providerResource)
    || (typeof config.resourceId === 'string' && config.resourceId && config.source !== 'usage')
  ) {
    return <ProviderMetric {...props} />;
  }
  if (typeof config.source === 'string' && config.source.startsWith('dataset.')) {
    return <DatasetMetric {...props} />;
  }
  return <Stat label={String(config.heading || config.label || '')} value={formatValue(data, config.format) + String(config.unit || '')} hint={config.hint as string} tone={config.tone as 'default' | 'warn'} />;
};
const Markdown = ({data}:ComponentProps) => <div className="prose-loomind" dangerouslySetInnerHTML={{__html:mdToHtml(String(data))}} />;
const BarChart = ({data,config}:ComponentProps) => {
  const container=useRef<HTMLDivElement>(null);
  const [height,setHeight]=useState(0);
  useLayoutEffect(()=>{
    const root=container.current;
    if(!root)return;
    const measure=()=>setHeight(root.clientHeight);
    const observer=new ResizeObserver(measure);observer.observe(root);measure();
    return()=>observer.disconnect();
  },[]);
  return <div ref={container} className="h-full min-h-0">{(data as unknown[]).length?<Bars data={data as {label:string;value:number}[]} height={Math.max(24,Math.min(Number(config.height||Math.max(24,height-24)),height-24))} format={n=>formatValue(n,config.format)} />:<Empty>暂无趋势数据。</Empty>}</div>;
};
// 进度条。两种输入：一个 0–100 的数，或者 {label,right,pct,tone,note}。
// 老版用量页的「今天已用 / 近 7 天日均」就是后者——光给数字看不到对比。
const Progress = ({ data, inputs, config }: ComponentProps) => {
  const obj = data && typeof data === 'object' ? (data as Record<string, unknown>) : null;
  const rawPercent = inputs.completed !== undefined && inputs.total !== undefined
    ? (Number(inputs.total) > 0 ? Number(inputs.completed) / Number(inputs.total) * 100 : 0)
    : Number(obj?.pct ?? data ?? 0);
  const pct = Number.isFinite(rawPercent) ? Math.max(0, Math.min(100, rawPercent)) : 0;
  const pctLabel = Number.isInteger(pct) ? String(pct) : String(Math.round(pct));
  const tone = String(obj?.tone || '');
  const color =
    tone === 'bad' ? 'rgb(var(--c-bad))'
    : tone === 'warn' ? 'rgb(var(--c-warn))'
    : 'rgb(var(--c-ok))';
  const label = String(obj?.label ?? config.label ?? '进度');
  const right = obj?.right ? String(obj.right) : `${pctLabel}%`;
  const note = obj?.note ? String(obj.note) : '';

  return (
    <div className="progress-readout">
      <div className="flex flex-wrap items-baseline justify-between gap-x-2">
        {label !== config.heading && <span className="text-sm">{label}</span>}
        <span className="text-xs tabular-nums text-dim">{right}</span>
      </div>
      <div role="progressbar" aria-label={label} aria-valuenow={pct} className="h-2 w-full shrink-0 overflow-hidden rounded-full bg-panel2">
        <div className="h-full rounded-full transition-[width]" style={{ width: `${pct}%`, background: color }} />
      </div>
      {note && <span className="text-xs text-faint">{note}</span>}
    </div>
  );
};
const StatusList = ({data}:ComponentProps) => <ul className="divide-y divide-line">{(data as {label:string;status:string}[]).map((item,i)=><li key={i} className="flex justify-between gap-3 py-3"><span>{item.label}</span><span className="text-dim">{item.status}</span></li>)}</ul>;
const Card = ({data}:ComponentProps) => data == null
  ? <p className="text-sm text-dim">空白卡片。</p>
  : <div className="whitespace-pre-wrap">{typeof data === 'string' ? data : JSON.stringify(data,null,2)}</div>;


export {Metric,Markdown,BarChart,Progress,StatusList,Card};
