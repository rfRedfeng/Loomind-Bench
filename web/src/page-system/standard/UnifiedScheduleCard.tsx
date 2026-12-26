import { Link } from 'react-router-dom';
import { useApi } from '../../hooks/useApi';
import { r6Api } from '../../r6/api';

/** Reusable upcoming unified schedule card for official pages & custom panels. */
export default function UnifiedScheduleCard({ limit = 5 }: { limit?: number }) {
  const { data } = useApi(() => r6Api.schedule('Asia/Shanghai'), []);
  const today = data?.today || '';
  const items = (data?.items || []).filter((it) => it.date >= today && it.status !== 'cancelled').slice(0, limit);
  return (
    <section className="r6-card" aria-label="近期统一日程">
      <div className="r6-card-head">
        <div className="text-sm font-semibold">近期日程与交付</div>
        <Link to="/calendar" className="r6-link-btn">打开日程 →</Link>
      </div>
      {items.length === 0 ? (
        <div className="r6-muted">近期暂无安排。</div>
      ) : (
        <ul className="flex flex-col gap-2">
          {items.map((it) => (
            <li key={it.id} className="flex items-center justify-between gap-2 text-xs">
              <span className="truncate">{it.title}</span>
              <time dateTime={it.date} className="text-faint shrink-0">{it.date.slice(5)}{it.time ? ` ${it.time}` : ''}</time>
            </li>
          ))}
        </ul>
      )}
    </section>
  );
}
