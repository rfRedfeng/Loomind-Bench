import type { PanelEditor } from './usePanelEditor';
import { flattenBoxes } from './regions';

const DESKTOP_PRESETS: [string, number[]][] = [
  ['1列 12', [12]],
  ['2列 6/6', [6, 6]],
  ['2列 5/7', [5, 7]],
  ['2列 7/5', [7, 5]],
  ['2列 4/8', [4, 8]],
  ['3列 4/4/4', [4, 4, 4]],
];

const MOBILE_PRESETS: [string, number[]][] = [
  ['1列 12', [12]],
  ['2列 6/6', [6, 6]],
];

export default function RegionTools({
  editor,
}: {
  editor: PanelEditor;
}) {
  const { doc, bp, addRegion, commit, reorderRegion, updateColumns, deleteRegion, toggleRegionMode } = editor;
  const presets = bp === 'mobile' ? MOBILE_PRESETS : DESKTOP_PRESETS;

  return (
    <div>
      <div className="flex flex-wrap gap-2">
        <button type="button" className="btn" onClick={() => addRegion('grid')}>
          ＋ 网格区域
        </button>
        <button type="button" className="btn" onClick={() => addRegion('columns')}>
          ＋ 分列区域
        </button>
      </div>
      {doc.layout[bp].map((r, ri) => {
        const count = flattenBoxes([r]).length;
        return (
          <div className="my-3 rounded border border-line p-2.5 text-xs" key={r.id}>
            <div className="flex items-center gap-1">
              <span className="min-w-0 flex-1 break-all font-medium">
                {r.id} · {r.mode === 'grid' ? '网格' : '分列'}（{count}）
              </span>
              <button
                type="button"
                className="btn px-2"
                aria-label={`上移区域 ${r.id}`}
                disabled={!ri}
                onClick={() => reorderRegion(ri, -1)}
              >
                ↑
              </button>
              <button
                type="button"
                className="btn px-2"
                aria-label={`下移区域 ${r.id}`}
                disabled={ri === doc.layout[bp].length - 1}
                onClick={() => reorderRegion(ri, 1)}
              >
                ↓
              </button>
              <button
                type="button"
                className="btn px-2"
                aria-label={`切换区域 ${r.id} 布局模式`}
                onClick={() => toggleRegionMode(ri)}
              >
                {r.mode === 'grid' ? '转为流式分列' : '转为自由网格'}
              </button>
              <button
                type="button"
                className="btn px-2 text-bad"
                aria-label={`删除区域 ${r.id}`}
                onClick={() => deleteRegion(ri, 'delete')}
              >
                删除
              </button>
            </div>

            {r.mode === 'columns' && (
              <>
                <label className="mt-2 flex items-center gap-2">
                  <input
                    type="checkbox"
                    checked={r.placement === 'header'}
                    onChange={(e) =>
                      commit((next) => {
                        const target = next.layout[bp][ri];
                        if (target.mode === 'columns') {
                          target.placement = e.target.checked ? 'header' : undefined;
                        }
                      })
                    }
                  />
                  放到标题行
                </label>

                <div className="mt-2 flex flex-wrap gap-1">
                  {presets.map(([label, widths]) => {
                    const active = r.columns.map((c) => c.width).join(',') === widths.join(',');
                    return (
                      <button
                        key={label}
                        type="button"
                        className={`btn px-2 py-1 text-xs ${active ? 'text-accent' : ''}`}
                        onClick={() => updateColumns(ri, widths)}
                      >
                        {label}
                      </button>
                    );
                  })}
                </div>

                <label className="editor-field mt-2">
                  列宽比例（合计 12，逗号分隔）
                  <input
                    key={`${bp}:${r.id}:${r.columns.map((c) => c.width).join(',')}`}
                    aria-label={`列宽 ${r.id}`}
                    defaultValue={r.columns.map((c) => c.width).join(',')}
                    onBlur={(e) => {
                      const widths = e.target.value
                        .split(',')
                        .map((s) => Number(s.trim()))
                        .filter((n) => !Number.isNaN(n));
                      updateColumns(ri, widths);
                    }}
                  />
                </label>
              </>
            )}
          </div>
        );
      })}
      <p className="text-xs text-dim">
        网格支持自由缩放与二维排布；分列支持列宽分割线拖动、同列/跨列移动与自然增长。
      </p>
    </div>
  );
}
