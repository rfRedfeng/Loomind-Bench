import { useEffect, useState } from 'react';
import type { ComponentInstance, ComponentRegistration, GridBox } from './types';
import { standard } from './standard';
import { loadComponent } from './components';
import { readComponents, type ComponentCatalogEntry } from './transport';

/**
 * 编辑模式的侧栏：组件目录，不是这个页面已有的内容。
 *
 * 两组，因为它们回答不同的问题：
 *   标准组件   装好就有的展示能力
 *   自定义组件 放在 instance/components/ 里，能力由自己的 component.json 声明
 *
 * 每一项都画一份预览——用组件自己的 render 喂空数据。空数据渲染出来的是它
 * 自己的空状态（「暂无记录」「0」），这比一个名字更能说明加进去会长什么样。
 *
 * 可以直接拖到画布上，也可以点 ＋ 加到最后。
 */

const LABELS: Record<string, string> = {
  Metric: '指标',
  Markdown: '文字',
  DataTable: '表格',
  BarChart: '图表',
  Progress: '进度',
  StatusList: '状态列表',
  Card: '卡片容器',
  List: '列表',
  Timeline: '时间线',
  Calendar: '月历',
  Detail: '详情',
  MasterDetail: '主从列表',
};

type CatalogItem = {
  id: string;
  name?: string;
  description?: string;
  source?: string;
};

const DRAG_MIME = 'application/x-loomind-component';

/** 空数据按 schema 的类型给，让组件走自己的空状态而不是抛错。 */
function emptyFor(schema: Record<string, unknown> | undefined): unknown {
  const t = schema?.type;
  const has = (v: string) =>
    Array.isArray(t) ? (t as string[]).includes(v) : t === v;
  if (has('array')) return [];
  if (has('number') || has('integer')) return 0;
  if (has('string')) return '';
  if (has('object')) return {};
  return null;
}

function Preview({ entry }: { entry: ComponentRegistration }) {
  const View = entry.render;
  const data = emptyFor(entry.dataSchema as Record<string, unknown>);
  return (
    <div
      aria-hidden="true"
      className="pointer-events-none max-h-24 overflow-hidden rounded border border-line bg-panel2/40 p-2 text-xs"
    >
      <div className="flex h-full min-h-8 items-center">
        <div className="w-full">
          <View
            inputs={data === undefined ? {} : { data }}
            data={data}
            config={{}}
            refresh={() => {}}
            reload={() => {}}
          />
        </div>
      </div>
    </div>
  );
}

/**
 * 自定义组件的预览要等它的 index.js 加载完才有渲染函数。加载期间画一块
 * 同尺寸的占位，避免列表在异步返回时跳一下。
 */
function CustomPreview({ id }: { id: string }) {
  const [entry, setEntry] = useState<ComponentRegistration | null>(null);
  const [failed, setFailed] = useState('');

  useEffect(() => {
    let active = true;
    loadComponent(id)
      .then((reg) => {
        if (active) setEntry(reg);
      })
      .catch((cause: unknown) => {
        if (active) setFailed((cause as Error).message || '加载失败');
      });
    return () => {
      active = false;
    };
  }, [id]);

  if (failed) {
    return (
      <div className="flex h-16 items-center justify-center rounded border border-dashed border-line px-2 text-center text-[10px] leading-tight text-bad">
        {failed.slice(0, 40)}
      </div>
    );
  }
  if (!entry) {
    return <div className="h-16 rounded border border-dashed border-line" />;
  }
  return <Preview entry={entry} />;
}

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
  const [catalog, setCatalog] = useState<CatalogItem[]>(
    standard.map((c) => ({ id: c.id, source: 'standard' })),
  );
  const [catalogError, setCatalogError] = useState('');

  // 组件清单来自后端。写死在前端意味着新加的自定义组件在界面上永远看不到。
  useEffect(() => {
    let active = true;
    readComponents()
      .then((data: { components?: ComponentCatalogEntry[] }) => {
        if (!active) return;
        const items = data.components || [];
        if (items.length) setCatalog(items);
        setCatalogError('');
      })
      .catch((cause: unknown) => {
        if (active) setCatalogError((cause as Error).message || '组件清单加载失败');
      });
    return () => {
      active = false;
    };
  }, []);

  const byId = new Map(components.map((c) => [c.id, c]));
  const placed = boxes
    .map((b) => ({ box: b, comp: byId.get(b.id) }))
    .filter((x): x is { box: GridBox; comp: ComponentInstance } => !!x.comp);

  const name = (c: ComponentInstance) =>
    String(c.props?.heading || c.props?.title || c.props?.label || c.id);

  const labelOf = (item: CatalogItem) => item.name || LABELS[item.id] || item.id;
  const registrationOf = (id: string) => standard.find((c) => c.id === id);

  const renderItem = (item: CatalogItem) => {
    const entry = registrationOf(item.id);
    const isCustom = item.source === 'custom';
    return (
      <li key={item.id}>
        <div
          draggable={!disabled}
          onDragStart={(e) => {
            e.dataTransfer.setData(DRAG_MIME, item.id);
            e.dataTransfer.effectAllowed = 'copy';
          }}
          className={`rounded-md border border-line bg-panel p-1.5 ${disabled ? '' : 'cursor-grab active:cursor-grabbing'}`}
          title={item.description || `拖到画布上，或点 ＋ 加到最后`}
        >
          {entry ? (
            <Preview entry={entry} />
          ) : isCustom ? (
            <CustomPreview id={item.id} />
          ) : (
            <div className="flex h-16 items-center justify-center rounded border border-dashed border-line text-[11px] text-faint">
              预览不可用
            </div>
          )}
          <div className="mt-1 flex items-center gap-1">
            <span className="min-w-0 flex-1 truncate px-0.5 text-xs">{labelOf(item)}</span>
            <button
              type="button"
              className="btn shrink-0 px-2 py-0.5 text-xs"
              disabled={disabled}
              onClick={() => onAddType(item.id)}
              aria-label={`添加 ${labelOf(item)}`}
            >
              ＋
            </button>
          </div>
          {item.description && (
            <p className="mt-0.5 px-0.5 text-[10px] leading-tight text-faint">{item.description}</p>
          )}
        </div>
      </li>
    );
  };

  const standardItems = catalog.filter((c) => c.source !== 'custom');
  const customItems = catalog.filter((c) => c.source === 'custom');

  return (
    <div
      data-component-panel
      className="flex h-full flex-col gap-5 overflow-y-auto pb-2 text-sm"
    >
      <section>
        <h2 className="mb-1 px-2 text-xs uppercase tracking-wide text-faint">组件</h2>
        <p className="mb-2 px-2 text-[11px] leading-tight text-faint">
          拖到画布上，或点 ＋ 加到最后
        </p>
        <ul className="flex flex-col gap-2">{standardItems.map(renderItem)}</ul>
      </section>

      <section>
        <h2 className="mb-1 px-2 text-xs uppercase tracking-wide text-faint">
          自定义组件（{customItems.length}）
        </h2>
        <p className="mb-2 px-2 text-[11px] leading-tight text-faint">
          放在 instance/components/ 里
        </p>
        {customItems.length === 0 ? (
          <p className="px-2 text-[11px] leading-relaxed text-faint">
            还没有自定义组件。建一个 <code>instance/components/&lt;名字&gt;/</code>，
            写 <code>component.json</code> 和 <code>index.tsx</code>，
            再跑 <code>loomind component build &lt;名字&gt;</code>。
          </p>
        ) : (
          <ul className="flex flex-col gap-2">{customItems.map(renderItem)}</ul>
        )}
        {catalogError && <p className="mt-1 px-2 text-[11px] text-bad">{catalogError}</p>}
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

export { DRAG_MIME };
