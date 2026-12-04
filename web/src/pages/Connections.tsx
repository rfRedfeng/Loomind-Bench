import { useEffect, useState } from "react";
import Shell from "../components/Shell";
import { Card, Empty, ErrorBox, Loading } from "../components/ui";
import { api, Connection } from "../api";
import { NAV, NAV_LOW } from "../App";

const DOT: Record<string, string> = {
  ok: "bg-ok", stale: "bg-warn", failed: "bg-bad", offline: "bg-faint",
};

export default function Connections() {
  const [items, setItems] = useState<Connection[] | null>(null);
  const [err, setErr] = useState("");

  useEffect(() => {
    const load = () => api.connections().then((r) => setItems(r.plugins)).catch((e) => setErr(e.message));
    load();
    const t = setInterval(load, 60000);
    return () => clearInterval(t);
  }, []);

  if (err) return <Shell nav={NAV} navLow={NAV_LOW} title="数据连接"><ErrorBox message={err} /></Shell>;
  if (!items) return <Shell nav={NAV} navLow={NAV_LOW} title="数据连接"><Loading /></Shell>;

  return (
    <Shell nav={NAV} navLow={NAV_LOW} title="数据连接" subtitle="每分钟刷新">
      <div className="grid gap-4">
        {items.map((c) => (
          <Card key={c.plugin_id} className="p-4">
            <div className="flex items-center gap-2">
              <span className={`h-2 w-2 rounded-full ${DOT[c.status] || "bg-faint"}`} />
              <span className="font-medium">{c.name || c.plugin_id}</span>
              <span className="chip">{c.status}</span>
              {c.failure_streak ? <span className="chip text-bad">连续失败 {c.failure_streak}</span> : null}
            </div>
            {c.reason && <p className="mt-2 text-sm text-dim">{c.reason}</p>}
            <div className="mt-2 flex flex-wrap gap-3 text-xs text-faint">
              {c.data_at && <span>数据时间 {c.data_at}</span>}
              {c.heartbeat_at && <span>心跳 {c.heartbeat_at}</span>}
              {c.sources?.length ? <span>绑定 {c.sources.join(", ")}</span> : null}
            </div>
          </Card>
        ))}
        {items.length === 0 && <Empty>还没有注册任何采集器。</Empty>}
      </div>
    </Shell>
  );
}
