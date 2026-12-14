import type { CSSProperties } from 'react';
import { createPortal } from 'react-dom';
import { Empty } from '../components/States';
import ComponentBoundary from './ComponentBoundary';
import Widget from './Widget';
import WidgetHeading from './WidgetHeading';
import { normalizeRegions } from './regions';
import { resolveBinding, validateData } from './validation';
import { isStatic, writeData } from './transport';
import type { PagePayload } from './types';
import type { Breakpoint } from './editor';

/** Display saved layouts without editor drafts, drag handlers or component catalog requests. */
export default function ReadOnlyCanvas({ page, bp, headerSlot, refresh }: {
  page: PagePayload; bp: Breakpoint; headerSlot: HTMLDivElement | null; refresh: () => void;
}) {
  const components = page.definition!.components;
  const regions = normalizeRegions(page.layout[bp]?.length ? page.layout[bp] : page.layout.desktop);
  const placed = new Set(regions.flatMap(r => r.mode === 'grid' ? r.items.map(i => i.id) : r.columns.flatMap(c => c.items.map(i => i.id))));
  const renderWidget = (id: string, auto: boolean, maxH?: number | null) => {
    const instance = components.find(c => c.id === id);
    if (!instance) return <Empty>组件不可用</Empty>;
    const bindings = page.bindings?.[id] || (instance.bind !== undefined ? { data: instance.bind } : {});
    let data: unknown;
    try { data = resolveBinding(page.data, bindings.data || ''); } catch { data = undefined; }
    return <section className={`dashboard-widget ${instance.type === 'Metric' ? 'widget-metric' : ''}`}
      data-widget-id={id} data-widget-type={instance.type} data-frame={String(instance.props?.frame || 'card')} data-auto-height={auto ? '1' : undefined}>
      <WidgetHeading instance={instance} data={data} />
      <div className="widget-content" style={maxH ? { maxHeight: maxH * 64 - 16, overflowY: 'auto' } : undefined}>
        <ComponentBoundary
          resetKey={JSON.stringify([instance, bindings, page.revision, page.config_revision])}
          dataRef={page.data}
        >
          <Widget instance={instance} page={page} bindings={bindings} auto={auto} showSample={false} refresh={refresh}
            write={!isStatic && page.capabilities.writeData ? async next => {
              validateData(page.definition!.schema, next);
              await writeData(page.id, next, page.revision);
              refresh();
            } : undefined} />
        </ComponentBoundary>
      </div>
    </section>;
  };
  return <div className="dashboard-grid">
    {regions.map(region => {
      const node = <div className="layout-region" key={region.id}>
        {region.mode === 'columns' ? <div className="region-columns" style={{ gridTemplateColumns: region.columns.map(c => `minmax(0,${c.width}fr)`).join(' ') }}>
          {region.columns.map((column, index) => <div className="region-column" key={index}>
            {column.items.filter(item => !item.hidden).map(item => {
              const style: CSSProperties = {};
              if (item.h !== 'auto') style.height = item.h * 64 - 16;
              if (item.w && item.w < column.width) { style.width = `${item.w / column.width * 100}%`; style.alignSelf = item.align || 'start'; }
              return <div key={item.id} style={style} data-flow-item={item.id} data-flow-auto={item.h === 'auto' ? '1' : undefined}>
                {renderWidget(item.id, item.h === 'auto', item.maxH)}
              </div>;
            })}
          </div>)}
        </div> : <div style={{ display: 'grid', gridTemplateColumns: 'repeat(12,minmax(0,1fr))', gridAutoRows: 48, gap: 16 }}>
          {region.items.filter(item => !item.hidden).map(item => <div key={item.id} style={{ gridColumn: `${item.x + 1} / span ${item.w}`, gridRow: `${item.y + 1} / span ${item.h}`, minWidth: 0 }}>
            {renderWidget(item.id, false)}
          </div>)}
        </div>}
      </div>;
      return headerSlot && region.mode === 'columns' && region.placement === 'header' ? createPortal(node, headerSlot, region.id) : node;
    })}
    {components.filter(c => !placed.has(c.id)).map(c => <div key={c.id}>{renderWidget(c.id, true)}</div>)}
    {!components.length && <Empty>页面暂无内容。</Empty>}
  </div>;
}
