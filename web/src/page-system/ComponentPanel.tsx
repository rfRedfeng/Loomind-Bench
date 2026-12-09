import { useState } from 'react';
import type { Catalog } from './editor';

export const DRAG_MIME = 'application/x-loomind-component';

export default function ComponentPanel({
  catalog,
  onAddType,
  disabled,
}: {
  catalog: Catalog[];
  onAddType: (type: string) => void;
  disabled?: boolean;
}) {
  const [query, setQuery] = useState('');
  const [sourceFilter, setSourceFilter] = useState<'all' | 'standard' | 'custom'>('all');

  const filtered = catalog.filter((c) => {
    if (sourceFilter === 'custom' && c.source !== 'custom') return false;
    if (sourceFilter === 'standard' && c.source === 'custom') return false;
    if (!query.trim()) return true;
    const q = query.trim().toLowerCase();
    return (
      c.id.toLowerCase().includes(q) ||
      (c.name || '').toLowerCase().includes(q) ||
      (c.description || '').toLowerCase().includes(q)
    );
  });

  return (
    <section className="editor-library" data-component-panel aria-label="组件库">
      <h2 className="font-semibold">组件库</h2>
      <p className="text-xs text-dim">点击添加或拖入画布，支持同类型重复添加并独立绑定数据。</p>
      <div className="mt-2 flex flex-col gap-2">
        <input
          type="search"
          className="input text-xs"
          aria-label="搜索组件"
          placeholder="搜索组件名称或用途"
          value={query}
          onChange={(e) => setQuery(e.target.value)}
        />
        <div className="editor-tabs" role="tablist" aria-label="组件来源筛选">
          {(['all', 'standard', 'custom'] as const).map((kind) => (
            <button
              key={kind}
              type="button"
              role="tab"
              aria-selected={sourceFilter === kind}
              className={`editor-tab ${sourceFilter === kind ? 'is-active' : ''}`}
              onClick={() => setSourceFilter(kind)}
            >
              {kind === 'all' ? '全部' : kind === 'standard' ? '标准' : '自定义'}
            </button>
          ))}
        </div>
      </div>
      <div className="mt-2 grid gap-2">
        {filtered.map((c) => {
          const modes = (c.heightModes || ['fixed', 'auto']).map((m) => (m === 'auto' ? '自然增长' : '固定')).join(' / ');
          return (
            <article
              key={c.id}
              className="rounded-card border border-line bg-panel p-3"
              draggable={!disabled}
              onDragStart={(e) => {
                e.dataTransfer.setData(DRAG_MIME, c.id);
                e.dataTransfer.effectAllowed = 'copy';
              }}
            >
              <div className="flex items-center justify-between gap-2">
                <strong className="text-sm">{c.name || c.id}</strong>
                <button
                  type="button"
                  className="btn px-2.5 py-1"
                  style={{ minHeight: 'var(--editor-target)' }}
                  aria-label={`添加 ${c.name || c.id}`}
                  disabled={disabled}
                  onClick={() => onAddType(c.id)}
                >
                  ＋
                </button>
              </div>
              <p className="mt-1 text-xs text-dim">{c.description || c.id}</p>
              <p className="mt-2 text-xs text-faint">
                {c.source === 'custom' ? '自定义 · ' : ''}
                {Object.entries(c.inputs || { data: c.dataSchema || {} })
                  .map(([name, s]) => `${name}: ${String(s.type || '任意')}`)
                  .join(' / ')}
              </p>
              <p className="mt-1 text-xs text-faint">
                默认 {c.defaultSize?.join(' × ') || '按内容'} · 最小 {c.minSize?.join(' × ') || '1 × 1'} · 最大{' '}
                {c.maxSize?.map((n) => n ?? '不限').join(' × ') || '12 × 不限'} · {modes}
              </p>
            </article>
          );
        })}
        {!filtered.length && <p className="py-4 text-center text-xs text-dim">没有匹配的组件。</p>}
      </div>
    </section>
  );
}
