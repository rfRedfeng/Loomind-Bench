import { Link } from 'react-router-dom';
import { useApi } from '../../hooks/useApi';
import { r6Api } from '../../r6/api';

const LABELS: Array<{ key: 'open' | 'claimed' | 'working' | 'unknown' | 'submitted' | 'accepted'; label: string }> = [
  { key: 'open', label: '待领取' },
  { key: 'claimed', label: '已领取' },
  { key: 'working', label: '工作中' },
  { key: 'unknown', label: '状态未知' },
  { key: 'submitted', label: '已提交' },
  { key: 'accepted', label: '已验收' },
];

/** Reusable collaboration summary card for official pages & custom panels. */
export default function CollabStatusCard({ projectSlug = '' }: { projectSlug?: string }) {
  const { data } = useApi(() => r6Api.collaboration(projectSlug), [projectSlug]);
  const counts = data?.state_counts || {};
  return (
    <section className="r6-card" aria-label="协作六态摘要">
      <div className="r6-card-head">
        <div className="text-sm font-semibold">协作任务状态</div>
        <Link to={projectSlug ? `/collaboration?project=${encodeURIComponent(projectSlug)}` : '/collaboration'} className="r6-link-btn">
          进入协作 →
        </Link>
      </div>
      <div className="grid grid-cols-3 sm:grid-cols-6 gap-2 text-center">
        {LABELS.map((item) => (
          <div key={item.key} className="rounded-lg border border-[rgb(var(--c-line))] py-2 px-1">
            <div className="text-xs text-faint">{item.label}</div>
            <div className="text-base font-semibold mt-0.5">{counts[item.key] ?? 0}</div>
          </div>
        ))}
      </div>
    </section>
  );
}
