import Layout from "../components/Layout";
import Card from "../components/Card";
import { Async, Empty } from "../components/States";
import { useTimeline } from "../hooks/useData";
import type { TimelineItem } from "../api";

const KIND_TONE: Record<string, string> = {
  commit: "text-dim",
  ingest: "text-faint",
  progress: "text-accent",
  schedule: "text-ok",
  claim: "text-accent",
};

export default function Activity() {
  const timeline = useTimeline(14);

  return (
    <Layout title="动态" subtitle="近 14 天">
      <Async
        state={timeline}
        isEmpty={(d) => d.items.length === 0}
        empty={<Empty>还没有动态。</Empty>}
      >
        {(d) => {
          const groups = new Map<string, TimelineItem[]>();
          for (const it of d.items) {
            const k = it.date || "—";
            if (!groups.has(k)) groups.set(k, []);
            groups.get(k)!.push(it);
          }
          return (
            <div className="grid gap-4">
              {[...groups.entries()].map(([date, list]) => (
                <Card key={date} header={date} flush>
                  <ul>
                    {list.map((it, i) => (
                      <li
                        key={i}
                        className="flex items-start gap-3 border-b border-line px-4 py-2.5 text-sm last:border-0"
                      >
                        <span className="w-11 shrink-0 tabular-nums text-xs text-faint">{it.at || ""}</span>
                        <span className={`w-16 shrink-0 text-xs ${KIND_TONE[it.kind] || "text-faint"}`}>
                          {it.kind}
                        </span>
                        <div className="min-w-0">
                          {it.project_name && <span className="mr-1.5 font-medium">{it.project_name}</span>}
                          <span className="text-dim">{it.summary}</span>
                          {it.hash && <code className="ml-1.5 text-xs text-faint">{it.hash}</code>}
                        </div>
                      </li>
                    ))}
                  </ul>
                </Card>
              ))}
            </div>
          );
        }}
      </Async>
    </Layout>
  );
}
