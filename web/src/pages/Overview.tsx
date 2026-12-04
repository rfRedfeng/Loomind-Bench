import { Link } from "react-router-dom";
import Layout from "../components/Layout";
import Card from "../components/Card";
import Chip from "../components/Chip";
import ListRow from "../components/ListRow";
import Stat, { StatGrid } from "../components/Stat";
import PageHeader from "../components/PageHeader";
import { Async, Empty } from "../components/States";
import { useStatus, useProjects } from "../hooks/useData";
import type { Project } from "../api";

export function daysChip(p: Project) {
  if (typeof p.days_left !== "number") return null;
  return <Chip tone={p.days_left <= 7 ? "bad" : "default"}>{p.days_left} 天</Chip>;
}

export default function Overview() {
  const status = useStatus();
  const projects = useProjects();

  return (
    <Layout
      title="总览"
      subtitle={status.data?.generated_at ? `更新于 ${status.data.generated_at.slice(0, 16).replace("T", " ")}` : undefined}
    >
      <Async state={status}>
        {(s) => (
          <div className="grid gap-4">
            <StatGrid>
              <Stat label="项目" value={projects.data?.projects.length ?? 0} />
              <Stat label="可领取" value={s.available.length} />
              <Stat label="已认领" value={s.claimed.length} />
              <Stat label="待拍板" value={s.blocked.length} tone={s.blocked.length > 0 ? "warn" : "default"} />
            </StatGrid>

            {s.focus ? (
              <Card header="当前焦点">
                <div className="flex flex-wrap items-center gap-2">
                  <Link to={`/projects/${s.focus.slug}`} className="text-lg font-semibold hover:text-accent">
                    {s.focus.name}
                  </Link>
                  <Chip>{s.focus.status}</Chip>
                  {s.focus.deadline && <Chip>截止 {s.focus.deadline}</Chip>}
                  {daysChip(s.focus)}
                </div>
                {s.focus.doing && <p className="mt-3 text-sm text-dim">{s.focus.doing}</p>}
                {s.focus.next && (
                  <p className="mt-2 text-sm">
                    <span className="text-faint">下一步：</span>
                    {s.focus.next}
                  </p>
                )}
              </Card>
            ) : (
              <Empty>还没有设置主攻项目。</Empty>
            )}

            {s.blocked.length > 0 && (
              <Card header={`等你拍板（${s.blocked.length}）`} flush>
                <ul>
                  {s.blocked.slice(0, 5).map((d, i) => (
                    <li key={i} className="border-b border-line px-4 py-3 last:border-0">
                      <div className="text-sm">{d.question}</div>
                      {d.options && d.options.length > 0 && (
                        <div className="mt-1 flex flex-wrap gap-1">
                          {d.options.map((o) => <Chip key={o}>{o}</Chip>)}
                        </div>
                      )}
                    </li>
                  ))}
                </ul>
              </Card>
            )}

            <Async state={projects} isEmpty={(d) => d.projects.length === 0} empty={<Empty>还没有项目。</Empty>}>
              {(d) => {
                const others = d.projects.filter((p) => p.slug !== s.focus?.slug);
                if (others.length === 0) return <></>;
                return (
                  <Card
                    header="其他项目"
                    flush
                    headerRight={<Link to="/projects" className="text-xs text-accent hover:underline">全部 →</Link>}
                  >
                    {others.slice(0, 8).map((p) => (
                      <ListRow
                        key={p.slug}
                        to={`/projects/${p.slug}`}
                        title={p.name}
                        subtitle={p.what}
                        meta={<Chip>{p.status}</Chip>}
                        right={daysChip(p)}
                      />
                    ))}
                  </Card>
                );
              }}
            </Async>
          </div>
        )}
      </Async>
    </Layout>
  );
}
