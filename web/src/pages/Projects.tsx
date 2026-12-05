import { useState } from "react";
import { Link, useParams } from "react-router-dom";
import Layout from "../components/Layout";
import Card from "../components/Card";
import Chip from "../components/Chip";
import ListRow from "../components/ListRow";
import PageHeader from "../components/PageHeader";
import { Async, Empty } from "../components/States";
import { useProjects, useProject } from "../hooks/useData";
const daysChip = (p: { days_left?: number }) =>
  typeof p.days_left === "number" ? <Chip tone={p.days_left <= 7 ? "bad" : "default"}>{p.days_left} 天</Chip> : null;
import PageHost from "../page-system/PageHost";
import { request } from "../api";
import type { Project } from "../api";

const STATUS_ORDER = ["进行", "收尾", "限期", "维持", "暂停"];

/**
 * 项目的操作区：领取、释放、提交进展。
 *
 * 老版本这三件事是页面上的按钮，换成 React 之后掉了。接口一直在
 * （/api/v1/claim、/release、/progress），只是没人调。
 */
function ProjectActions({ slug, onDone }: { slug: string; onDone: () => void }) {
  const [busy, setBusy] = useState(false);
  const [msg, setMsg] = useState("");
  const [err, setErr] = useState("");
  const [text, setText] = useState("");
  const [next, setNext] = useState("");

  const call = async (path: string, body: Record<string, unknown>, label: string) => {
    setBusy(true); setErr(""); setMsg("");
    try {
      const res = await request<{ ok?: boolean; message?: string; detail?: string }>(path, {
        method: "POST",
        body: JSON.stringify(body),
      });
      if (res && res.ok === false) throw new Error(res.message || res.detail || "操作失败");
      setMsg(label + "成功");
      onDone();
    } catch (e) {
      setErr((e as Error).message);
    } finally {
      setBusy(false);
    }
  };

  return (
    <Card header="操作" flush>
      <div className="flex flex-col gap-3 p-4">
        <div className="flex flex-wrap gap-2">
          <button
            type="button"
            className="btn"
            disabled={busy}
            onClick={() => void call("/api/v1/claim", { slug, by: "web" }, "领取")}
          >
            领取此项目
          </button>
          <button
            type="button"
            className="btn"
            disabled={busy}
            onClick={() => void call("/api/v1/release", { slug, by: "web", force: true }, "释放")}
          >
            释放锁定
          </button>
        </div>

        <div className="flex flex-col gap-2">
          <label className="text-xs text-faint" htmlFor={`progress-${slug}`}>提交进展</label>
          <textarea
            id={`progress-${slug}`}
            className="w-full rounded border border-line bg-panel px-2 py-1.5 text-sm"
            rows={2}
            placeholder="做了什么"
            value={text}
            onChange={(e) => setText(e.target.value)}
            disabled={busy}
          />
          <input
            className="w-full rounded border border-line bg-panel px-2 py-1.5 text-sm"
            placeholder="下一步（可选）"
            value={next}
            onChange={(e) => setNext(e.target.value)}
            disabled={busy}
          />
          <button
            type="button"
            className="btn-primary self-start"
            disabled={busy || !text.trim()}
            onClick={() => {
              void call(
                "/api/v1/progress",
                { slug, text: text.trim(), next: next.trim() || undefined, by: "web" },
                "提交",
              ).then(() => { setText(""); setNext(""); });
            }}
          >
            提交
          </button>
        </div>

        {msg && <p className="text-sm text-ok">{msg}</p>}
        {err && <p className="text-sm text-bad">{err}</p>}
      </div>
    </Card>
  );
}

function ProjectDetail({ slug }: { slug: string }) {
  const detail = useProject(slug);

  return (
    <Async state={detail}>
      {(d: Record<string, unknown>) => {
        const p = (d.project || {}) as Project;
        return (
          <div className="grid gap-4">
            <PageHeader
              title={p.name || slug}
              description={p.what}
              meta={
                <>
                  <Chip>{p.status}</Chip>
                  {p.deadline && <Chip>截止 {p.deadline}</Chip>}
                  {daysChip(p)}
                </>
              }
              actions={<Link to="/projects" className="btn text-xs">← 返回</Link>}
            />
            <ProjectActions slug={slug} onDone={detail.reload} />
            {p.doing && <Card header="当前进展"><p className="text-sm">{p.doing}</p></Card>}
            {p.next && <Card header="下一步"><p className="text-sm">{p.next}</p></Card>}

            {Array.isArray(d.decisions) && (d.decisions as unknown[]).length > 0 && (
              <Card header="待拍板" flush>
                {(d.decisions as { question: string }[]).map((x, i) => (
                  <div key={i} className="border-b border-line px-4 py-3 text-sm last:border-0">{x.question}</div>
                ))}
              </Card>
            )}

            {Array.isArray(d.actions) && (d.actions as unknown[]).length > 0 && (
              <Card header="行动项" flush>
                {(d.actions as { text?: string; title?: string }[]).map((x, i) => (
                  <div key={i} className="border-b border-line px-4 py-2 text-sm last:border-0">
                    {x.text || x.title}
                  </div>
                ))}
              </Card>
            )}

            {Array.isArray(d.timeline) && (d.timeline as unknown[]).length > 0 && (
              <Card header="最近动态" flush>
                {(d.timeline as { date: string; at?: string; summary: string }[]).slice(0, 12).map((x, i) => (
                  <div key={i} className="flex gap-3 border-b border-line px-4 py-2 text-sm last:border-0">
                    <span className="w-20 shrink-0 text-xs text-faint">{x.date}{x.at ? " " + x.at : ""}</span>
                    <span className="text-dim">{x.summary}</span>
                  </div>
                ))}
              </Card>
            )}
          </div>
        );
      }}
    </Async>
  );
}

export default function Projects() {
  const { slug } = useParams();
  if (slug) return <Layout title="项目详情"><ProjectDetail slug={slug} /></Layout>;
  return <PageHost id="projects" />;
}
