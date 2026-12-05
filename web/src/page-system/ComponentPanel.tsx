import type { ComponentInstance, GridBox } from './types';
import { standard } from './standard';
import { generic } from './generic';

/**
 * Edit-mode sidebar: the component catalogue, not the page's current contents.
 *
 * Two groups because they answer different questions: standard components are
 * blank slates you point at data, business components already know which shape
 * of data they expect (a project list, a calendar month).
 *
 * Adding one creates an instance with no `bind`. It renders empty until it is
 * pointed at data — an empty card is honest, a card showing the wrong number is
 * not.
 */

const LABELS: Record<string, string> = {
  Metric: '指标',
  Markdown: '文字',
  DataTable: '表格',
  BarChart: '图表',
  Progress: '进度',
  StatusList: '状态列表',
  Card: '卡片容器',
  ProjectFocus: '当前焦点',
  ProjectList: '项目列表',
  ProjectGroups: '分组项目',
  Decisions: '待拍板',
  Timeline: '时间线',
  IdeaBrowser: '想法浏览',
  List: '列表',
  Calendar: '月历',
  Detail: '详情',
  MasterDetail: '主从列表',
};

// Only the standard catalogue. Business components (project list, calendar
// month, …) belong to specific pages and are written into those pages'
// definitions — offering them here would let someone drop a calendar into the
// activity page, where the data it expects does not exist.
const GROUP = {
  title: '组件',
  hint: '加进来是空的，之后再指定显示哪份数据',
  items: [...standard, ...generic].map((c) => ({ id: c.id, label: LABELS[c.id] || c.id })),
};

export default function ComponentPanel({
  components,
  boxes,
  onAddType,
  onToggle,
  onRemove,
  disabled,
}: {
  components: ComponentInstance[];
  boxes: GridBox[];
  onAddType: (type: string) => void;
  onToggle: (id: string) => void;
  onRemove: (id: string) => void;
  disabled?: boolean;
}) {
  const byId = new Map(components.map((c) => [c.id, c]));
  const placed = boxes
    .map((b) => ({ box: b, comp: byId.get(b.id) }))
    .filter((x): x is { box: GridBox; comp: ComponentInstance } => !!x.comp);

  const name = (c: ComponentInstance) =>
    String(c.props?.title || c.props?.label || c.id);

  return (
    <div className="flex h-full flex-col gap-5 pb-2 text-sm">
      <section>
        <h2 className="mb-1 px-2 text-xs uppercase tracking-wide text-faint">{GROUP.title}</h2>
        <p className="mb-2 px-2 text-[11px] leading-tight text-faint">{GROUP.hint}</p>
        <ul className="flex flex-col gap-1">
          {GROUP.items.map((item) => (
              <li key={item.id}>
                <button
                  type="button"
                  className="btn w-full justify-between text-left"
                  disabled={disabled}
                  title={item.id}
                  onClick={() => onAddType(item.id)}
                >
                  <span className="min-w-0 truncate">{item.label}</span>
                  <span aria-hidden="true" className="ml-2 shrink-0 text-accent">＋</span>
                </button>
            </li>
          ))}
        </ul>
      </section>

      <section>
        <h2 className="mb-2 px-2 text-xs uppercase tracking-wide text-faint">
          画布上 ({placed.length})
        </h2>
        <ul className="flex flex-col gap-1">
          {placed.map(({ box, comp }) => (
            <li key={box.id} className="rounded-md border border-line bg-panel2/60 px-2 py-1.5">
              <div className="flex items-center gap-1">
                <span className="min-w-0 flex-1 truncate" title={name(comp)}>{name(comp)}</span>
                {box.hidden && <span className="shrink-0 text-[11px] text-faint">隐藏</span>}
              </div>
              <div className="mt-1 flex gap-1">
                <button type="button" className="btn flex-1 px-2 py-1 text-xs" disabled={disabled} onClick={() => onToggle(box.id)}>
                  {box.hidden ? '显示' : '隐藏'}
                </button>
                <button type="button" className="btn flex-1 px-2 py-1 text-xs" disabled={disabled} onClick={() => onRemove(box.id)}>
                  移除
                </button>
              </div>
            </li>
          ))}
        </ul>
        {placed.length === 0 && <p className="px-2 text-xs text-faint">画布是空的。</p>}
      </section>
    </div>
  );
}
