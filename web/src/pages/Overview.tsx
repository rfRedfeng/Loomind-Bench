import { useEffect, useState } from "react";
import { Link } from "react-router-dom";
import Shell from "../components/Shell";
import { Card, Empty, ErrorBox, Loading, Stat } from "../components/ui";
import { api, Status, Project } from "../api";
import { NAV, NAV_LOW } from "../App";

export function fmtDate(d?: string) {
  if (!d) return "";
  const [y, m, day] = d.split("-");
  return `${y}-${m}-${day}`;
}

function ProjectRow({ p }: { p: Project }) {
  return (
    <Link
      to={`/projects/${p.slug}`}
      className="flex items-start justify-between gap-3 border-b border-line px-4 py-3 last:border-0 hover:bg-panel2"
    >
      <div className="min-w-0">
        <div className="flex items-center gap-2">
          <span className="truncate font-medium">{p.name}</span>
          {p.is_main && <span className="chip border-accent/40 text-accent">主攻</span>}
          <span className="chip">{p.status}</span>
        </div>
        {p.what && <p className="mt-0.5 line-clamp-1 text-xs text-dim">{p.what}</p>}
      </div>
      {typeof p.days_left === "number" && (
        <span className={`shrink-0 text-xs ${p.days_left <= 7 ? "text-bad" : "text-faint"}`}>
          {p.days_left} 天
        </span>
      )}
    </Link>
  );
}

export default function Overview() {
  const [data, setData] = useState<Status | null>(null);
  const [allProjects, setAllProjects] = useState<Project[]>([]);
  const [err, setErr] = useState("");

  useEffect(() => {
    // Two calls in parallel: status carries the focus + open questions,
    // /projects carries the full list (status deliberately returns only the
    // claimable subset).
    Promise.all([api.status(), api.projects()])
      .then(([s, p]) => { setData(s); setAllProjects(p.projects || []); })
      .catch((e) => setErr(e.message));
  }, []);

  if (err) {
    return (
      <Shell nav={NAV} navLow={NAV_LOW} title="总览">
        <ErrorBox message={err} />
      </Shell>
    );
  }
  if (!data) {
    return (
      <Shell nav={NAV} navLow={NAV_LOW} title="总览">
        <Loading />
      </Shell>
    );
  }

  const focus = data.focus;
  const others = allProjects.filter((p) => p.slug !== focus?.slug);

  return (
    <Shell
      nav={NAV}
      navLow={NAV_LOW}
      title="总览"
      subtitle={data.generated_at ? `更新于 ${data.generated_at}` : undefined}
    >
      <div className="grid gap-4">
        <div className="grid grid-cols-2 gap-3 sm:grid-cols-4">
          <Stat label="项目" value={allProjects.length} />
          <Stat label="可领取" value={data.available?.length ?? 0} />
          <Stat label="已认领" value={data.claimed?.length ?? 0} />
          <Stat label="待拍板" value={data.blocked?.length ?? 0} />
        </div>

        {focus ? (
          <Card className="overflow-hidden">
            <div className="border-b border-line bg-panel2/60 px-4 py-2 text-xs text-dim">
              当前焦点
            </div>
            <div className="p-4">
              <div className="flex flex-wrap items-center gap-2">
                <Link to={`/projects/${focus.slug}`} className="text-lg font-semibold hover:text-accent">
                  {focus.name}
                </Link>
                <span className="chip">{focus.status}</span>
                {focus.deadline && <span className="chip">截止 {fmtDate(focus.deadline)}</span>}
                {typeof focus.days_left === "number" && (
                  <span className={`chip ${focus.days_left <= 7 ? "text-bad" : ""}`}>
                    还剩 {focus.days_left} 天
                  </span>
                )}
              </div>
              {focus.doing && <p className="mt-3 text-sm text-dim">{focus.doing}</p>}
              {focus.next && (
                <p className="mt-2 text-sm">
                  <span className="text-faint">下一步：</span>
                  {focus.next}
                </p>
              )}
            </div>
          </Card>
        ) : (
          <Empty>还没有设置主攻项目。</Empty>
        )}

        {data.blocked && data.blocked.length > 0 && (
          <Card className="overflow-hidden">
            <div className="border-b border-line bg-panel2/60 px-4 py-2 text-xs text-dim">
              等你拍板（{data.blocked.length}）
            </div>
            <ul>
              {data.blocked.slice(0, 5).map((d, i) => (
                <li key={i} className="border-b border-line px-4 py-3 last:border-0">
                  <div className="text-sm">{d.question}</div>
                  {d.options && d.options.length > 0 && (
                    <div className="mt-1 flex flex-wrap gap-1">
                      {d.options.map((o) => <span key={o} className="chip">{o}</span>)}
                    </div>
                  )}
                </li>
              ))}
            </ul>
          </Card>
        )}

        {others.length > 0 && (
          <Card className="overflow-hidden">
            <div className="flex items-center justify-between border-b border-line bg-panel2/60 px-4 py-2">
              <span className="text-xs text-dim">其他项目</span>
              <Link to="/projects" className="text-xs text-accent hover:underline">全部 →</Link>
            </div>
            <div>{others.slice(0, 8).map((p) => <ProjectRow key={p.slug} p={p} />)}</div>
          </Card>
        )}
      </div>
    </Shell>
  );
}
