import { useMemo, useState } from 'react';
import type { ComponentInstance, PagePayload, Schema } from './types';
import {
  capability,
  dataPaths,
  effectiveWidthBounds,
  locate,
  previewValue,
  schemaAt,
  type Breakpoint,
  type Catalog,
  type EditorDocument,
} from './editor';
import { resolveBinding, validateData } from './validation';
import type { ColumnItem } from './regions';

function Stepper({
  label,
  ariaLabel,
  value,
  min,
  max,
  disabled,
  onChange,
}: {
  label: string;
  ariaLabel: string;
  value: number;
  min: number;
  max: number;
  disabled?: boolean;
  onChange: (value: number) => void;
}) {
  const safeMax = Number.isFinite(max) ? max : undefined;
  return (
    <label className="editor-field">
      {label}
      <div className="editor-stepper">
        <button
          type="button"
          className="btn"
          aria-label={`减小${label}`}
          disabled={disabled || value <= min}
          onClick={() => onChange(Math.max(min, value - 1))}
        >
          −
        </button>
        <input
          aria-label={ariaLabel}
          type="number"
          min={min}
          max={safeMax}
          disabled={disabled}
          value={value}
          onChange={(e) => {
            const n = Number(e.target.value);
            if (Number.isFinite(n)) onChange(n);
          }}
        />
        <button
          type="button"
          className="btn"
          aria-label={`增大${label}`}
          disabled={disabled || (safeMax !== undefined && value >= safeMax)}
          onClick={() => onChange(safeMax !== undefined ? Math.min(safeMax, value + 1) : value + 1)}
        >
          ＋
        </button>
      </div>
    </label>
  );
}

export default function Inspector({
  instance,
  doc,
  page,
  bp,
  catalog,
  onProps,
  onBinding,
  onMove,
  onHeight,
  onSize,
  onOrder,
  onHidden,
  onDelete,
  onLimit,
  onColumnWidth,
  onColumnAlign,
  onFullWidth,
}: {
  instance: ComponentInstance;
  doc: EditorDocument;
  page: PagePayload;
  bp: Breakpoint;
  catalog: Catalog[];
  onProps: (props: Record<string, unknown>) => void;
  onBinding: (bindings: Record<string, string>) => void;
  onMove: (ri: number, ci: number) => void;
  onHeight: (height: number | 'auto') => void;
  onSize: (key: 'w' | 'h' | 'x' | 'y', value: number) => void;
  onLimit: (height: number | null) => void;
  onOrder: (delta: number) => void;
  onHidden: () => void;
  onDelete: () => void;
  onColumnWidth: (w: number | undefined) => void;
  onColumnAlign: (align: 'start' | 'center' | 'end' | undefined) => void;
  onFullWidth: () => void;
}) {
  const cap = capability(instance, catalog);
  const binding = doc.bindings[instance.id] || {};
  const pos = locate(doc.layout[bp], instance.id);
  const [fieldError, setFieldError] = useState('');
  const paths = useMemo(
    () => dataPaths(page.data, page.definition!.schema),
    [page.data, page.definition?.schema],
  );

  const setProp = (key: string, value: unknown) => {
    const props = { ...instance.props };
    if (value === undefined) delete props[key];
    else props[key] = value;
    onProps(props);
  };

  const region = pos ? doc.layout[bp][pos.ri] : undefined;
  const colWidth = region?.mode === 'columns' && pos && pos.ci >= 0 ? region.columns[pos.ci]?.width : undefined;
  const widthBounds = effectiveWidthBounds(cap, bp, colWidth);
  const colItem = pos && pos.ci >= 0 ? (pos.item as ColumnItem) : undefined;
  const effectiveColW = colItem?.w ?? colWidth ?? 12;

  return (
    <section className="editor-inspector" aria-label="组件配置">
      <h2 className="font-semibold">组件配置</h2>
      <p className="mt-1 text-sm">
        {cap.name || instance.type} <span className="text-xs text-dim">{instance.id}</span>
      </p>
      <p className="mt-1 text-xs text-dim">{cap.description}</p>

      <h3 className="editor-section-title">展示参数</h3>
      {Object.entries(cap.configFields || { heading: { label: '卡片标题' } }).map(([key, field]) => (
        <label className="editor-field" key={key}>
          {field.label}
          {field.options ? (
            <select
              value={String(instance.props?.[key] || field.options[0])}
              onChange={(e) => setProp(key, e.target.value)}
            >
              {field.options.map((v) => (
                <option key={v}>{v}</option>
              ))}
            </select>
          ) : field.type === 'boolean' ? (
            <input
              className="editor-checkbox"
              type="checkbox"
              checked={instance.props?.[key] === true}
              onChange={(e) => setProp(key, e.target.checked)}
            />
          ) : field.type === 'json' ? (
            <textarea
              key={`${instance.id}-${key}`}
              defaultValue={
                instance.props?.[key] === undefined ? '' : JSON.stringify(instance.props[key], null, 2)
              }
              rows={4}
              onBlur={(e) => {
                try {
                  setProp(key, e.target.value.trim() ? JSON.parse(e.target.value) : undefined);
                  setFieldError('');
                } catch {
                  setFieldError(`${field.label} 需要合法 JSON`);
                }
              }}
            />
          ) : (
            <input
              type={field.type === 'number' ? 'number' : 'text'}
              value={String(instance.props?.[key] ?? '')}
              onChange={(e) =>
                setProp(
                  key,
                  field.type === 'number'
                    ? e.target.value === ''
                      ? undefined
                      : Number(e.target.value)
                    : e.target.value,
                )
              }
            />
          )}
        </label>
      ))}
      {fieldError && (
        <p role="alert" className="text-xs text-bad">
          {fieldError}
        </p>
      )}

      <h3 className="editor-section-title">数据绑定</h3>
      <p className="mb-2 text-xs text-dim">
        选择真实字段或输入 JSON Pointer；空字符串为整份页面数据。未出现在数据树中的字段需先由业务/Agent 扩展数据供给。
      </p>
      {cap.inputAlternatives && (
        <p className="mb-2 text-xs text-dim">
          任选一组：{cap.inputAlternatives.map((group) => group.join(' + ')).join('，或 ')}
        </p>
      )}
      {Object.entries(cap.inputs || { data: cap.dataSchema || {} }).map(([name, schema]) => {
        const pointer = binding[name];
        const present = pointer !== undefined;
        let status = '未绑定';
        let bad = false;
        if (present) {
          try {
            const value = resolveBinding(page.data, pointer);
            validateData(schema, value);
            status = previewValue(value);
          } catch (e) {
            bad = true;
            status = (e as Error).message;
            if (status.startsWith('绑定路径不存在')) {
              if (schemaAt(page.definition!.schema, pointer)) {
                status = '当前数据暂缺：路径已在 Schema 中声明';
              } else {
                status = `${status}（当前数据通道未提供该路径）`;
              }
            }
          }
        }
        return (
          <div key={name} className="mb-4">
            <label className="editor-field">
              {name} · {String(schema.type || '任意类型')}
              <input
                aria-label={`绑定路径 ${name}`}
                placeholder="/summary/projects"
                value={pointer ?? ''}
                onChange={(e) => onBinding({ ...binding, [name]: e.target.value })}
              />
            </label>
            <select
              className="editor-select w-full"
              aria-label={`选择数据 ${name}`}
              value={present && paths.some((p) => p.path === pointer) ? pointer : '__unbound__'}
              onChange={(e) => {
                if (e.target.value === '__unbound__') {
                  const next = { ...binding };
                  delete next[name];
                  onBinding(next);
                } else {
                  onBinding({ ...binding, [name]: e.target.value });
                }
              }}
            >
              <option value="__unbound__">未绑定 / 清除</option>
              {paths.map((p) => (
                <option key={p.path} value={p.path}>
                  {p.path || '（根对象）'} ·{' '}
                  {Array.isArray(p.value)
                    ? '数组'
                    : p.value === null
                      ? 'null'
                      : typeof p.value === 'object'
                        ? '对象'
                        : previewValue(p.value)}
                </option>
              ))}
            </select>
            <p className={`mt-1 break-all text-xs ${bad ? 'text-bad' : 'text-dim'}`}>{status}</p>
          </div>
        );
      })}
      <details className="text-xs">
        <summary className="cursor-pointer">浏览页面数据与 Schema</summary>
        <div className="mt-2 max-h-56 overflow-auto">
          {paths.map((p) => (
            <div key={p.path} className="border-b border-line py-2">
              <code className="break-all">{p.path || '（根对象）'}</code>
              <p className="text-faint">{String(p.schema.type || '类型由当前值确定')}</p>
              <p className="break-all text-dim">{previewValue(p.value)}</p>
            </div>
          ))}
        </div>
      </details>

      <h3 className="editor-section-title">布局与尺寸（{bp === 'desktop' ? '宽屏' : '窄屏'}）</h3>
      <p className="mb-2 text-xs text-dim">
        当前断点允许宽度 {widthBounds.min}–{widthBounds.max}，固定高度 {cap.minSize![1]}–{cap.maxSize![1] ?? '不限'}。
      </p>
      {pos && (
        <>
          <label className="editor-field">
            所在区域 / 列
            <select
              aria-label="移动到区域"
              value={`${pos.ri}:${Math.max(0, pos.ci)}`}
              onChange={(e) => {
                const [ri, ci] = e.target.value.split(':').map(Number);
                onMove(ri, ci);
              }}
            >
              {doc.layout[bp].flatMap((r, ri) =>
                r.mode === 'grid'
                  ? [<option key={r.id} value={`${ri}:0`}>{r.id} · 固定网格</option>]
                  : r.columns.map((col, ci) => (
                      <option key={`${r.id}:${ci}`} value={`${ri}:${ci}`}>
                        {r.id} · 第 {ci + 1} 列（宽 {col.width}）
                      </option>
                    )),
              )}
            </select>
          </label>

          <label className="editor-field">
            高度行为
            <select
              aria-label="高度行为"
              value={pos.item.h === 'auto' ? 'auto' : 'fixed'}
              disabled={(cap.heightModes || ['fixed']).length <= 1}
              onChange={(e) => onHeight(e.target.value === 'auto' ? 'auto' : cap.defaultSize![1])}
            >
              {(cap.heightModes || ['fixed']).map((mode) => (
                <option key={mode} value={mode}>
                  {mode === 'auto' ? '随内容增长（自然高度）' : '固定高度（可纵向拉伸）'}
                </option>
              ))}
            </select>
          </label>

          {pos.item.h === 'auto' && (
            <div className="mb-2">
              <label className="editor-field">
                最大展示高度（行，留空不限）
                <div className="editor-stepper">
                  <input
                    aria-label="最大展示高度"
                    type="number"
                    min={cap.minSize![1]}
                    max={cap.autoMaxHeight ?? undefined}
                    placeholder="不限高"
                    value={'maxH' in pos.item && pos.item.maxH != null ? String(pos.item.maxH) : ''}
                    onChange={(e) => onLimit(e.target.value === '' ? null : Number(e.target.value))}
                  />
                  <button
                    type="button"
                    className="btn text-xs"
                    disabled={!('maxH' in pos.item) || pos.item.maxH == null}
                    onClick={() => onLimit(null)}
                  >
                    不限高
                  </button>
                </div>
              </label>
            </div>
          )}

          {pos.ci < 0 ? (
            <div className="grid grid-cols-1 gap-2">
              <Stepper
                label="宽度"
                ariaLabel="组件宽度"
                value={(pos.item as { w: number }).w}
                min={widthBounds.min}
                max={widthBounds.max}
                disabled={widthBounds.min >= widthBounds.max}
                onChange={(v) => onSize('w', v)}
              />
              {widthBounds.min < widthBounds.max && (
                <div className="flex flex-wrap gap-1">
                  {([
                    ['1/3', 4],
                    ['1/2', 6],
                    ['2/3', 8],
                    ['独占整行', 12],
                  ] as const)
                    .filter(([, w]) => w >= widthBounds.min && w <= widthBounds.max)
                    .map(([label, w]) => (
                      <button
                        key={w}
                        type="button"
                        className={`btn px-2 py-1 text-xs ${(pos.item as { w: number }).w === w ? 'text-accent' : ''}`}
                        onClick={() => (w === 12 ? onFullWidth() : onSize('w', w))}
                      >
                        {label} ({w})
                      </button>
                    ))}
                </div>
              )}
              {pos.item.h !== 'auto' && (
                <Stepper
                  label="高度"
                  ariaLabel="组件高度"
                  value={pos.item.h}
                  min={cap.minSize![1]}
                  max={cap.maxSize![1] ?? Infinity}
                  onChange={(v) => onHeight(v)}
                />
              )}
              {bp === 'desktop' && (
                <div className="grid grid-cols-2 gap-2">
                  <Stepper
                    label="横向位置"
                    ariaLabel="x"
                    value={(pos.item as { x: number }).x}
                    min={0}
                    max={Math.max(0, 12 - (pos.item as { w: number }).w)}
                    onChange={(v) => onSize('x', v)}
                  />
                  <Stepper
                    label="纵向位置"
                    ariaLabel="y"
                    value={(pos.item as { y: number }).y}
                    min={0}
                    max={Infinity}
                    onChange={(v) => onSize('y', v)}
                  />
                </div>
              )}
            </div>
          ) : (
            <div className="grid grid-cols-1 gap-2">
              {((region?.mode === 'columns' && region.columns.length > 1) ||
                effectiveColW < (colWidth || 12)) &&
                effectiveWidthBounds(cap, bp).max >= 12 && (
                  <div className="flex flex-wrap gap-1">
                    <button type="button" className="btn px-2 py-1 text-xs" onClick={onFullWidth}>
                      独占整行 (12)
                    </button>
                  </div>
                )}
              {widthBounds.min < widthBounds.max && (
                <>
                  <Stepper
                    label={`列内占宽（列宽 ${colWidth}）`}
                    ariaLabel="组件宽度"
                    value={effectiveColW}
                    min={widthBounds.min}
                    max={widthBounds.max}
                    onChange={(v) => onColumnWidth(v === colWidth ? undefined : v)}
                  />
                  {effectiveColW < (colWidth || 12) && (
                    <div className="flex flex-wrap items-center gap-1">
                      <span className="text-xs text-dim">对齐：</span>
                      {(['start', 'center', 'end'] as const).map((a) => (
                        <button
                          key={a}
                          type="button"
                          className={`btn px-2 py-1 text-xs ${(colItem?.align || 'start') === a ? 'text-accent' : ''}`}
                          onClick={() => onColumnAlign(a === 'start' ? undefined : a)}
                        >
                          {a === 'start' ? '靠左' : a === 'center' ? '居中' : '靠右'}
                        </button>
                      ))}
                      <button
                        type="button"
                        className="btn px-2 py-1 text-xs"
                        onClick={() => onColumnWidth(undefined)}
                      >
                        填满列
                      </button>
                    </div>
                  )}
                </>
              )}
              {pos.item.h !== 'auto' && (
                <Stepper
                  label="固定高度"
                  ariaLabel="组件高度"
                  value={pos.item.h}
                  min={cap.minSize![1]}
                  max={cap.maxSize![1] ?? Infinity}
                  onChange={(v) => onHeight(v)}
                />
              )}
            </div>
          )}

          <div className="mt-3 flex flex-wrap gap-2">
            <button type="button" className="btn" onClick={() => onOrder(-1)}>
              ↑ 上移
            </button>
            <button type="button" className="btn" onClick={() => onOrder(1)}>
              ↓ 下移
            </button>
            <button type="button" className="btn" onClick={onHidden}>
              {'hidden' in pos.item && pos.item.hidden ? '恢复显示' : '在此断点隐藏'}
            </button>
          </div>
        </>
      )}

      <button type="button" className="btn mt-6 w-full justify-center text-bad" onClick={onDelete}>
        删除展示实例
      </button>
      <p className="mt-1 text-xs text-faint">保留原业务数据，仅从面板布局与绑定中移除实例。</p>
    </section>
  );
}
