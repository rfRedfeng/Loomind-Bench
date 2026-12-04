import { useEffect, useState } from "react";
import Shell from "../components/Shell";
import { Card, Empty, ErrorBox, Loading } from "../components/ui";
import { api, Idea } from "../api";
import { NAV, NAV_LOW } from "../App";

export default function Ideas() {
  const [items, setItems] = useState<Idea[] | null>(null);
  const [err, setErr] = useState("");
  const [active, setActive] = useState<string | null>(null);

  useEffect(() => {
    api.ideas()
      .then((r) => { setItems(r.ideas); if (r.ideas[0]) setActive(r.ideas[0].slug); })
      .catch((e) => setErr(e.message));
  }, []);

  if (err) return <Shell nav={NAV} navLow={NAV_LOW} title="想法"><ErrorBox message={err} /></Shell>;
  if (!items) return <Shell nav={NAV} navLow={NAV_LOW} title="想法"><Loading /></Shell>;
  if (items.length === 0) return <Shell nav={NAV} navLow={NAV_LOW} title="想法"><Empty>还没有想法。</Empty></Shell>;

  const cur = items.find((i) => i.slug === active) || items[0];

  return (
    <Shell nav={NAV} navLow={NAV_LOW} title="想法" subtitle={`${items.length} 条`}>
      <div className="grid gap-4 md:grid-cols-[220px_1fr]">
        <Card className="h-fit overflow-hidden">
          {items.map((it) => (
            <button key={it.slug} onClick={() => setActive(it.slug)}
              className={`block w-full border-b border-line px-3 py-2 text-left text-sm last:border-0 hover:bg-panel2 ${
                it.slug === cur.slug ? "bg-panel2 font-medium" : "text-dim"}`}>
              <span className="line-clamp-2">{it.title}</span>
              {it.stage && <span className="mt-1 block text-[11px] text-faint">{it.stage}</span>}
            </button>
          ))}
        </Card>
        <Card className="p-5">
          <h2 className="text-lg font-semibold">{cur.title}</h2>
          <div className="mt-2 flex flex-wrap gap-1">
            {cur.type && <span className="chip">{cur.type}</span>}
            {cur.stage && <span className="chip">{cur.stage}</span>}
            {cur.updated_at && <span className="chip">{cur.updated_at.slice(0, 10)}</span>}
          </div>
          {cur.summary && <p className="mt-3 text-sm text-dim">{cur.summary}</p>}
          {cur.body && <div className="mt-4 whitespace-pre-wrap text-sm leading-relaxed">{cur.body}</div>}
        </Card>
      </div>
    </Shell>
  );
}
