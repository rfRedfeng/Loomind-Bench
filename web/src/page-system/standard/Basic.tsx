import type { ComponentProps } from '../types';
import { useCallback, useEffect, useLayoutEffect, useRef, useState } from 'react';
import Stat from '../../components/Stat';
import Bars from '../../components/BarChart';
import { formatValue } from './format';
import { Empty } from '../../components/States';
import { mdToHtml } from '../../lib/markdown';
import { aggregateDataset, type DatasetAggregateResult } from '../actions';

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
      setError((err as Error)?.message || '统计暂不可用');
    }
  }, [source, op, field, label]);

  useEffect(() => {
    void load();
    const onLive = () => { void load(); };
    window.addEventListener('loomind:live-update', onLive);
    return () => window.removeEventListener('loomind:live-update', onLive);
  }, [load]);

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
