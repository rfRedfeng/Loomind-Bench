import { Link, useParams } from "react-router-dom";
import Layout from "../components/Layout";
import Card from "../components/Card";
import Chip from "../components/Chip";
import ListRow from "../components/ListRow";
import PageHeader from "../components/PageHeader";
import { Async, Empty } from "../components/States";
import { useProjects, useProject } from "../hooks/useData";
import { daysChip } from "./Overview";
import type { Project } from "../api";

const STATUS_ORDER = ["进行", "收尾", "限期", "维持", "暂停"];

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
  const projects = useProjects();

  if (slug) {
    return <Layout title="项目详情"><ProjectDetail slug={slug} /></Layout>;
  }

  return (
    <Layout title="项目">
      <Async state={projects} isEmpty={(d) => d.projects.length === 0} empty={<Empty>还没有项目。</Empty>}>
        {(d) => {
          const mains = d.projects.filter((p) => p.is_main);
          const rest = d.projects.filter((p) => !p.is_main);
          const group = (list: Project[], label: string, key: string) =>
            list.length === 0 ? null : (
              <Card key={key} header={`${label}（${list.length}）`} flush>
                {list.map((p) => (
                  <ListRow
                    key={p.slug}
                    to={`/projects/${p.slug}`}
                    title={p.name}
                    subtitle={p.doing}
                    meta={<Chip>{p.status}</Chip>}
                    right={daysChip(p)}
                  />
                ))}
              </Card>
            );

          return (
            <div className="grid gap-4">
              {group(mains, "主攻", "main")}
              {STATUS_ORDER.map((s) => group(rest.filter((p) => p.status === s), s, s))}
            </div>
          );
        }}
      </Async>
    </Layout>
  );
}
