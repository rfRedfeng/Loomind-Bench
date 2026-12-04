import Layout from "../components/Layout";
import Card from "../components/Card";
import Chip from "../components/Chip";
import { Async, Empty } from "../components/States";
import { useConnections } from "../hooks/useData";

const DOT: Record<string, string> = {
  ok: "bg-ok", stale: "bg-warn", failed: "bg-bad", offline: "bg-faint",
};

export default function Connections() {
  const conns = useConnections();

  return (
    <Layout title="数据连接" subtitle="每分钟刷新">
      <Async state={conns} isEmpty={(d) => d.plugins.length === 0} empty={<Empty>还没有注册任何采集器。</Empty>}>
        {(d) => (
          <div className="grid gap-4">
            {d.plugins.map((c) => (
              <Card key={c.plugin_id}>
                <div className="flex items-center gap-2">
                  <span className={`h-2 w-2 rounded-full ${DOT[c.status] || "bg-faint"}`} />
                  <span className="font-medium">{c.name || c.plugin_id}</span>
                  <Chip tone={c.status === "ok" ? "ok" : c.status === "failed" ? "bad" : "warn"}>
                    {c.status}
                  </Chip>
                  {c.failure_streak ? <Chip tone="bad">连续失败 {c.failure_streak}</Chip> : null}
                </div>
                {c.reason && <p className="mt-2 text-sm text-dim">{c.reason}</p>}
                <div className="mt-2 flex flex-wrap gap-3 text-xs text-faint">
                  {c.data_at && <span>数据时间 {c.data_at}</span>}
                  {c.heartbeat_at && <span>心跳 {c.heartbeat_at}</span>}
                  {c.sources?.length ? <span>绑定 {c.sources.join(", ")}</span> : null}
                </div>
              </Card>
            ))}
          </div>
        )}
      </Async>
    </Layout>
  );
}
