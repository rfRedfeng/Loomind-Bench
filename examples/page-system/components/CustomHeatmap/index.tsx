import React from 'react';
import type { ComponentProps } from '../../../../web/src/page-system/types';
export default function CustomHeatmap({data}:ComponentProps) {
  const days=data as {date:string;count:number}[];
  if(!days.length) return <p>暂无训练活动。</p>;
  return <div className="grid grid-cols-7 gap-2">{days.map(day=><div key={day.date} title={`${day.date} · ${day.count} 次训练`} className={`flex aspect-square items-center justify-center rounded border border-line text-xs tabular-nums ${day.count>0?'bg-accent/20 text-accent':'bg-panel2 text-dim'}`}>{day.date.slice(-2)}</div>)}</div>;
}
