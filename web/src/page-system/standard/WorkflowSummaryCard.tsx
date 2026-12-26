import { Link } from 'react-router-dom';
import { useApi } from '../../hooks/useApi';
import { r6Api } from '../../r6/api';

/** Reusable workflow conflict & handoff summary card for project pages & custom panels. */
export default function WorkflowSummaryCard({ projectSlug }: { projectSlug: string }) {
  const { data } = useApi(() => r6Api.projectPanel(projectSlug), [projectSlug]);
  const tasks = data?.tasks || [];
  const conflicts = data?.conflicts || [];
  const handoffs = data?.handoffs || [];
  return (
    <section className="r6-card" aria-label="工作流摘要">
      <div className="r6-card-head">
        <div className="text-sm font-semibold">工作流与冲突摘要</div>
        <Link to={`/collaboration?project=${encodeURIComponent(projectSlug)}`} className="r6-link-btn">查看依赖图 →</Link>
      </div>
      <div className="flex flex-wrap gap-3 text-xs text-dim">
        <span>任务 {tasks.length}</span>
        <span style={conflicts.length > 0 ? { color: 'rgb(var(--c-bad))' } : undefined}>冲突 {conflicts.length}</span>
        <span>交接 {handoffs.length}</span>
      </div>
    </section>
  );
}
