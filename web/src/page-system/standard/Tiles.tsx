import type {ComponentProps} from '../types';
import {Empty} from '../../components/States';

type Tile = {label?: string; value?: unknown; delta?: string; tone?: string; note?: string};
type Field = Omit<Tile, 'value'> & {key: string; unit?: string};

export default function Tiles({data, config}: ComponentProps) {
  const fields = Array.isArray(config.fields) ? config.fields as Field[] : [];
  const values = data as Record<string, unknown>;
  const tiles = Array.isArray(data) ? data as Tile[] : fields.map(({key, unit, ...field}) => ({
    ...field, value: values[key] == null ? '—' : String(values[key]) + (unit || ''),
  }));
  if (!tiles.length) return <Empty>暂无指标。</Empty>;

  return <div className="tiles-container">
    <div className={`metric-tiles ${config.variant === 'strip' ? 'tiles-strip' : 'tiles-cards'}`}>
      {tiles.map((tile, i) => <div key={i} className="metric-tile">
        <span className="text-xs text-dim">{tile.label}</span>
        <span className="flex flex-wrap items-baseline gap-x-1.5">
          <strong className="text-lg tabular-nums">{String(tile.value ?? '—')}</strong>
          {tile.delta && <span className={`text-xs ${tile.tone === 'up' ? 'text-ok' : tile.tone === 'down' ? 'text-bad' : 'text-dim'}`}>{tile.delta}</span>}
        </span>
        {tile.note && <span className="text-xs text-faint">{tile.note}</span>}
      </div>)}
    </div>
  </div>;
}
