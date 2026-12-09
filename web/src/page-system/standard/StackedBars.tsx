import type { ComponentProps } from '../types';
import { Empty } from '../../components/States';
// ── StackedBars ──────────────────────────────────────────────────────────────
// 按 agent 分层的柱图：一根柱子由几段堆起来，底下配图例。
type BarSeg = { name?: string; color?: string; value?: number; height?: number; title?: string };
type BarCol = { label?: string; total?: string; segs?: BarSeg[] };
type StackedBarsData = { title?: string; hint?: string; cols?: BarCol[]; legend?: { name?: string; color?: string }[] };

const StackedBars = ({ data, config }: ComponentProps) => {
  const d = (data || {}) as StackedBarsData;
  const cols = d.cols || [];
  if (!cols.length) return <Empty>暂无趋势数据。</Empty>;

  return (
    <div className="stacked-chart flex h-full min-h-0 flex-col gap-3">
      {!config.heading && <div className="flex shrink-0 items-baseline justify-between gap-2">
        <span className="text-sm font-medium">{d.title || '趋势'}</span>
        <span className="text-xs text-faint">{d.hint || ''}</span>
      </div>}
      {/* items-end 会让每列高度收缩成内容高度，列里的 flex-1 就成了 0，
                柱子全塌到 min-height 2px。让列自己撑满即可。 */}
      <div className="flex min-h-0 flex-1 gap-1.5">
        {cols.map((col, i) => (
          <div key={i} className="stacked-column flex min-w-0 flex-1 flex-col items-center gap-1" title={col.total || ''}>
            <span className="stacked-total text-[10px] tabular-nums text-faint">{col.total || ''}</span>
            <div className="flex min-h-0 w-full flex-1 flex-col justify-end gap-px">
              {[...(col.segs || [])].reverse().map((seg, si) => (
                <div
                  key={si}
                  title={seg.title || ''}
                  className="w-full shrink-0 rounded-sm"
                  style={{
                    height: `${Math.min(100, Math.max(0, seg.height ?? 0))}%`,
                    background: seg.color || 'rgb(var(--c-accent))',
                  }}
                />
              ))}
            </div>
            <span className="stacked-label shrink-0 text-[10px] text-faint">{col.label || ''}</span>
          </div>
        ))}
      </div>
      {(d.legend || []).length > 0 && (
        <div className="flex shrink-0 flex-wrap items-center gap-x-3 gap-y-1 border-t border-line pt-2 text-xs text-dim">
          {(d.legend || []).map((item, i) => (
            <span key={i} className="inline-flex items-center gap-1.5">
              <span className="h-2 w-2 rounded-sm" style={{ background: item.color || 'rgb(var(--c-dim))' }} />
              {item.name}
            </span>
          ))}
        </div>
      )}
    </div>
  );
};
export default StackedBars;
