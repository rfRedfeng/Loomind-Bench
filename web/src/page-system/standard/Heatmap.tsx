import {useLayoutEffect, useRef, useState} from 'react';
import type {ComponentProps} from '../types';
import {Empty} from '../../components/States';

type HeatCell = {date?: string; level?: number; title?: string};
type HeatData = {title?: string; hint?: string; cells?: HeatCell[]};
const levels = ['bg-panel2', 'bg-accent/20', 'bg-accent/40', 'bg-accent/65', 'bg-accent/90'];
const gap = 4;

export default function Heatmap({data, config}: ComponentProps) {
  const [selectedDate, setSelectedDate] = useState<string>();
  const plot = useRef<HTMLDivElement>(null);
  const [size, setSize] = useState({width: 0, height: 0});
  const {cells = [], title, hint} = (data || {}) as HeatData;
  const hasCells = cells.length > 0;
  useLayoutEffect(() => {
    const container = plot.current;
    if (!container) return;
    const measure = () => setSize({width: container.clientWidth, height: container.clientHeight});
    const observer = new ResizeObserver(measure);
    observer.observe(container);
    measure();
    return () => observer.disconnect();
  }, [hasCells]);
  if (!hasCells) return <Empty>暂无用量记录。</Empty>;

  const first = cells[0].date;
  const offset = first ? (new Date(first + 'T00:00:00').getDay() + 6) % 7 : 0;
  const weeks = Math.ceil((offset + cells.length) / 7);
  const side = Math.max(14, Math.floor(Math.min(
    (size.width - 4 - gap * (weeks - 1)) / weeks,
    (size.height - 4 - gap * 6) / 7,
  )));
  const selected = cells.find(cell => cell.date === selectedDate) || cells[cells.length - 1];

  return <div className="heatmap">
    {!config.heading && <div className="flex justify-between gap-2 text-sm"><strong>{title || '每日用量'}</strong><span className="text-xs text-dim">{hint}</span></div>}
    <div className="heatmap-plot" ref={plot} aria-label="每日用量热力图">
      <div className="heatmap-cells" style={{gridAutoColumns: side, gridTemplateRows: `repeat(7, ${side}px)`, gap}}>
        {Array.from({length: offset}, (_, i) => <span key={`pad-${i}`}/>)}
        {cells.map((cell, i) => <button type="button" key={cell.date || i} title={cell.title}
          aria-pressed={cell === selected} aria-label={cell.title || cell.date || '无数据'}
          onClick={() => setSelectedDate(cell.date)}
          className={`rounded-sm ${levels[Math.min(4, Math.max(0, cell.level || 0))]}`}/>)}
      </div>
    </div>
    <div className="heatmap-footer">
      <p role="status" className="text-xs text-dim">{selected.title || selected.date || '无记录'}</p>
      <div aria-label="用量从少到多" className="flex items-center gap-1 text-xs text-dim">
        少 {levels.map(level => <span key={level} className={`h-2.5 w-2.5 rounded-sm ${level}`}/>)} 多
      </div>
    </div>
  </div>;
}
