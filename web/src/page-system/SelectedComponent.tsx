import type { PanelEditor } from './usePanelEditor';
import { compactGridRegion, locate } from './editor';
import Inspector from './Inspector';

export default function SelectedComponent({ editor }: { editor: PanelEditor }) {
  const {
    c,
    doc,
    page,
    bp,
    catalog,
    commit,
    requestMove,
    setHeight,
    orderItem,
    toggleHidden,
    setColumnItemWidth,
    setColumnItemAlign,
    makeFullWidth,
    deleteComponent,
    selected,
  } = editor;

  return c ? (
    <Inspector
      key={c.id}
      instance={c}
      doc={doc}
      page={page}
      bp={bp}
      catalog={catalog}
      onProps={(props) =>
        commit((next) => {
          next.components.find((item) => item.id === c.id)!.props = props;
        })
      }
      onBinding={(bindings) =>
        commit((next) => {
          next.bindings[c.id] = bindings;
        })
      }
      onMove={(ri, ci) => requestMove(c.id, ri, ci)}
      onHeight={(h) => {
        if (typeof h === 'number') {
          return commit((next) => {
            const pos = locate(next.layout[bp], c.id);
            if (!pos) return;
            pos.item.h = h;
            const r = next.layout[bp][pos.ri];
            if (r?.mode === 'grid') compactGridRegion(r, c.id);
          });
        }
        return setHeight(h, c.id);
      }}
      onSize={(key, value) =>
        commit((next) => {
          const pos = locate(next.layout[bp], selected);
          if (pos?.ci === -1) {
            (pos.item as unknown as Record<string, unknown>)[key] = value;
            const r = next.layout[bp][pos.ri];
            if (r?.mode === 'grid') compactGridRegion(r, selected);
          }
        })
      }
      onLimit={(height) =>
        commit((next) => {
          const pos = locate(next.layout[bp], selected);
          if (pos && pos.ci >= 0) {
            (pos.item as { maxH?: number | null }).maxH = height;
          }
        })
      }
      onOrder={(delta) => orderItem(c.id, delta)}
      onHidden={() => toggleHidden(c.id)}
      onColumnWidth={(w) => setColumnItemWidth(c.id, w)}
      onColumnAlign={(align) => setColumnItemAlign(c.id, align)}
      onFullWidth={() => makeFullWidth(c.id)}
      onDelete={() => deleteComponent(c.id)}
    />
  ) : (
    <p className="my-5 text-sm text-dim">点击画布中的卡片或组件清单，设置展示参数、数据绑定与尺寸。</p>
  );
}
