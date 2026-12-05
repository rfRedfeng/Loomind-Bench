import type { ComponentInstance, GridBox } from './types';

/**
 * Edit-mode sidebar: what is on the canvas and what can be put on it.
 *
 * Only components declared in page.json appear here. A page's `components`
 * array is the catalogue for that page — an agent writes it, the user picks
 * from it. Adding a type that the page never declared would leave the card
 * with no data binding, so it is deliberately not offered.
 */
export default function ComponentPanel({
  components,
  boxes,
  onAdd,
  onToggle,
  onRemove,
  disabled,
}: {
  components: ComponentInstance[];
  boxes: GridBox[];
  onAdd: (id: string) => void;
  onToggle: (id: string) => void;
  onRemove: (id: string) => void;
  disabled?: boolean;
}) {
  const placedIds = new Set(boxes.map((b) => b.id));
  const available = components.filter((c) => !placedIds.has(c.id));
  const placed = boxes
    .map((b) => ({ box: b, comp: components.find((c) => c.id === b.id) }))
    .filter((x): x is { box: GridBox; comp: ComponentInstance } => !!x.comp);

  const name = (c: ComponentInstance) =>
    String(c.props?.title || c.props?.label || c.id);

  return (
    <div className="flex h-full flex-col gap-4 text-sm">
      <section>
        <h2 className="mb-2 px-2 text-xs uppercase tracking-wide text-faint">
          可添加 {available.length > 0 && `(${available.length})`}
        </h2>
        {available.length === 0 ? (
          <p className="px-2 text-xs text-faint">这个页面的组件都已在画布上。</p>
        ) : (
          <ul className="flex flex-col gap-1">
            {available.map((c) => (
              <li key={c.id}>
                <button
                  type="button"
                  className="btn w-full justify-between text-left"
                  disabled={disabled}
                  onClick={() => onAdd(c.id)}
                >
                  <span className="min-w-0 truncate">{name(c)}</span>
                  <span aria-hidden="true" className="ml-2 shrink-0 text-accent">
                    ＋
                  </span>
                </button>
              </li>
            ))}
          </ul>
        )}
      </section>

      <section>
        <h2 className="mb-2 px-2 text-xs uppercase tracking-wide text-faint">
          画布上 ({placed.length})
        </h2>
        <ul className="flex flex-col gap-1">
          {placed.map(({ box, comp }) => (
            <li
              key={box.id}
              className="rounded-md border border-line bg-panel2/60 px-2 py-1.5"
            >
              <div className="flex items-center gap-1">
                <span className="min-w-0 flex-1 truncate" title={name(comp)}>
                  {name(comp)}
                </span>
                {box.hidden && (
                  <span className="shrink-0 text-xs text-faint">隐藏</span>
                )}
              </div>
              <div className="mt-1 flex gap-1">
                <button
                  type="button"
                  className="btn flex-1 px-2 py-1 text-xs"
                  disabled={disabled}
                  onClick={() => onToggle(box.id)}
                >
                  {box.hidden ? '显示' : '隐藏'}
                </button>
                <button
                  type="button"
                  className="btn flex-1 px-2 py-1 text-xs"
                  disabled={disabled}
                  onClick={() => onRemove(box.id)}
                >
                  移除
                </button>
              </div>
            </li>
          ))}
        </ul>
        {placed.length === 0 && (
          <p className="px-2 text-xs text-faint">画布是空的，从上面选一个加进来。</p>
        )}
      </section>
    </div>
  );
}
