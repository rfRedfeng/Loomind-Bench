import { Link } from 'react-router-dom';
import Chip from '../components/Chip';
import type { ComponentInstance } from './types';

export function widgetTitle(instance: ComponentInstance, data: unknown): string {
  const props = instance.props || {};
  if (instance.type === 'Calendar' && props.monthHeading && data && typeof data === 'object' && 'label' in data) {
    return String(data.label || props.heading || '');
  }
  return String(props.heading || props.label || '');
}

export default function WidgetHeading({
  instance,
  data,
}: {
  instance: ComponentInstance;
  data: unknown;
}) {
  const props = instance.props || {};
  const title = widgetTitle(instance, data);
  if (!title || instance.type === 'Metric') return null;
  const more = props.more as { label?: string; to?: string } | undefined;
  const validLink = Boolean(more?.label && typeof more.to === 'string' && /^\/(?![/\\])/.test(more.to));
  return (
    <div className="widget-heading">
      <div className="widget-heading-title">
        <h2>{title}</h2>
        {props.count === true && Array.isArray(data) && <Chip>{data.length}</Chip>}
      </div>
      <div className="widget-heading-actions">
        {typeof props.hint === 'string' && <span>{props.hint}</span>}
        {validLink && <Link to={more!.to!}>{more!.label} →</Link>}
      </div>
    </div>
  );
}
