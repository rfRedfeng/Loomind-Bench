import { useEffect, useState } from "react";
import { Link, useParams } from "react-router-dom";
import Shell from "../components/Shell";
import { Card, Empty, ErrorBox, Loading } from "../components/ui";
import { api, Project } from "../api";
import { NAV, NAV_LOW } from "../App";

const STATUS_ORDER = ["进行", "收尾", "限期", "维持", "暂停"];

export default function Projects() {
  const { slug } = useParams();
  const [items, setItems] = useState<Project[] | null>(null);
  const [detail, setDetail] = useState<Record<string, unknown> | null>(null);
  const [err, setErr] = useState("");

  useEffect(() => {
    api.projects().then((r) => setItems(r.projects)).catch((e) => setErr(e.message));
  }, []);

  useEffect(() => {
    if (!slug) { setDetail(null); return; }
    api.project(slug).then(setDetail).catch((e) => setErr(e.message));
  }, [slug]);

  const title = slug ? "项目详情" : "项目";

  if (err) return <Shell nav={NAV} navLow={NAV_LOW} title={title}><ErrorBox message={err} /></Shell>;
  if (!items) return <Shell nav={NAV} navLow={NAV_LOW} title={title}><Loading /></Shell>;

  if (slug) {
    const p = items.find((x) => x.slug === slug);
    return (
      <Shell nav={NAV} navLow={NAV_LOW} title={p?.name || slug} subtitle={p?.what}>
        <div className="grid gap-4">
          <Link to="/projects" className="text-xs text-accent hover:underline">← 返回项目列表</Link>
          {!detail ? <Loading /> : (
            <pre className="card overflow-auto p-4 text-xs text-dim">
              {JSON.stringify(detail, null, 2)}
            </pre>
          )}
        </div>
      </Shell>
    );
  }

  const mains = items.filter((p) => p.is_main);
  const rest = items.filter((p) => !p.is_main);

  const group = (list: Project[], label: string) => {
    if (list.length === 0) return null;
    return (
      <Card key={label} className="overflow-hidden">
        <div className="border-b border-line bg-panel2/60 px-4 py-2 text-xs text-dim">
          {label}（{list.length}）
        </div>
        {list.map((p) => (
          <Link key={p.slug} to={`/projects/${p.slug}`}
            className="flex items-start justify-between gap-3 border-b border-line px-4 py-3 last:border-0 hover:bg-panel2">
            <div className="min-w-0">
              <div className="truncate font-medium">{p.name}</div>
              {p.doing && <p className="mt-0.5 line-clamp-1 text-xs text-dim">{p.doing}</p>}
            </div>
            <div className="flex shrink-0 items-center gap-2">
              <span className="chip">{p.status}</span>
              {typeof p.days_left === "number" && (
                <span className={`text-xs ${p.days_left <= 7 ? "text-bad" : "text-faint"}`}>
                  {p.days_left} 天
                </span>
              )}
            </div>
          </Link>
        ))}
      </Card>
    );
  };

  return (
    <Shell nav={NAV} navLow={NAV_LOW} title="项目" subtitle={`${items.length} 个`}>
      <div className="grid gap-4">
        {mains.length > 0 && group(mains, "主攻")}
        {STATUS_ORDER.map((s) => group(rest.filter((p) => p.status === s), s))}
        {items.length === 0 && <Empty>还没有项目。</Empty>}
      </div>
    </Shell>
  );
}
