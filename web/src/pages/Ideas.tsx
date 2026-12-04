import { useState } from "react";
import Layout from "../components/Layout";
import Card from "../components/Card";
import Chip from "../components/Chip";
import { Async, Empty } from "../components/States";
import { useIdeas } from "../hooks/useData";

export default function Ideas() {
  const ideas = useIdeas();
  const [active, setActive] = useState<string | null>(null);

  return (
    <Layout title="想法">
      <Async state={ideas} isEmpty={(d) => d.ideas.length === 0} empty={<Empty>还没有想法。</Empty>}>
        {(d) => {
          const cur = d.ideas.find((i) => i.slug === active) || d.ideas[0];
          return (
            <div className="grid gap-4 md:grid-cols-[220px_1fr]">
              <Card flush className="h-fit">
                {d.ideas.map((it) => (
                  <button
                    key={it.slug}
                    onClick={() => setActive(it.slug)}
                    className={`block w-full border-b border-line px-3 py-2 text-left text-sm last:border-0 hover:bg-panel2 ${
                      it.slug === cur.slug ? "bg-panel2 font-medium" : "text-dim"
                    }`}
                  >
                    <span className="line-clamp-2">{it.title}</span>
                    {it.stage && <span className="mt-1 block text-[11px] text-faint">{it.stage}</span>}
                  </button>
                ))}
              </Card>

              <Card>
                <h2 className="text-lg font-semibold">{cur.title}</h2>
                <div className="mt-2 flex flex-wrap gap-1">
                  {cur.type && <Chip>{cur.type}</Chip>}
                  {cur.stage && <Chip tone="accent">{cur.stage}</Chip>}
                  {cur.updated_at && <Chip>{cur.updated_at.slice(0, 10)}</Chip>}
                </div>
                {cur.summary && <p className="mt-3 text-sm text-dim">{cur.summary}</p>}
                {cur.body && (
                  <div className="mt-4 whitespace-pre-wrap text-sm leading-relaxed">{cur.body}</div>
                )}
              </Card>
            </div>
          );
        }}
      </Async>
    </Layout>
  );
}
