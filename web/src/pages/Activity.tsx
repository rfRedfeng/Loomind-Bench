import { useEffect, useState } from "react";
import Shell from "../components/Shell";
import { Card, Empty, ErrorBox, Loading } from "../components/ui";
import { api, TimelineItem } from "../api";
import { NAV, NAV_LOW } from "../App";

const KIND_STYLE: Record<string, string> = {
  commit:  "text-dim",
  ingest:  "text-faint",
  progress:"text-accent",
  schedule:"text-ok",
  claim:   "text-accent",
};

export default function Activity() {
  const [items, setItems] = useState<TimelineItem[] | null>(null);
  const [err, setErr] = useState("");

  useEffect(() => {
    api.timeline(14).then((r) => setItems(r.items)).catch((e) => setErr(e.message));
  }, []);

  if (err) return <Shell nav={NAV} navLow={NAV_LOW} title="动态"><ErrorBox message={err} /></Shell>;
  if (!items) return <Shell nav={NAV} navLow={NAV_LOW} title="动态"><Loading /></Shell>;
  if (items.length === 0) return <Shell nav={NAV} navLow={NAV_LOW} title="动态"><Empty>还没有动态。</Empty></Shell>;

  // Group by date, newest first.
  const groups = new Map<string, TimelineItem[]>();
  for (const it of items) {
    const d = it.date || "—";
    if (!groups.has(d)) groups.set(d, []);
    groups.get(d)!.push(it);
  }

  return (
    <Shell nav={NAV} navLow={NAV_LOW} title="动态" subtitle="近 14 天">
      <div className="grid gap-4">
        {[...groups.entries()].map(([date, list]) => (
          <Card key={date} className="overflow-hidden">
            <div className="border-b border-line bg-panel2/60 px-4 py-2 text-xs text-dim">{date}</div>
            <ul>
              {list.map((it, i) => (
                <li key={i} className="flex items-start gap-3 border-b border-line px-4 py-2.5 text-sm last:border-0">
                  <span className="w-11 shrink-0 tabular-nums text-xs text-faint">{it.at || ""}</span>
                  <span className={`w-16 shrink-0 text-xs ${KIND_STYLE[it.kind] || "text-faint"}`}>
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
    </Shell>
  );
}
