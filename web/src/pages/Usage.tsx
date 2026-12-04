import { useEffect, useState } from "react";
import Shell from "../components/Shell";
import { Card, Empty, ErrorBox, Loading, Stat } from "../components/ui";
import { api, UsagePayload } from "../api";
import { NAV, NAV_LOW } from "../App";

export function compact(n?: number) {
  if (!n) return "0";
  if (n >= 1e9) return (n / 1e9).toFixed(2) + "B";
  if (n >= 1e6) return (n / 1e6).toFixed(2) + "M";
  if (n >= 1e3) return (n / 1e3).toFixed(1) + "K";
  return String(n);
}

export default function Usage() {
  const [data, setData] = useState<UsagePayload | null>(null);
  const [err, setErr] = useState("");

  useEffect(() => {
    api.usage().then(setData).catch((e) => setErr(e.message));
  }, []);

  if (err) return <Shell nav={NAV} navLow={NAV_LOW} title="用量"><ErrorBox message={err} /></Shell>;
  if (!data) return <Shell nav={NAV} navLow={NAV_LOW} title="用量"><Loading /></Shell>;

  const t = data.totals || {};
  const sources = data.sources || [];
  const days = Object.entries(data.days || {}).sort(([a], [b]) => a.localeCompare(b));
  const recent = days.slice(-14);
  const maxDay = Math.max(1, ...recent.map(([, v]) => v));

  return (
    <Shell nav={NAV} navLow={NAV_LOW} title="用量" subtitle={data.generated}>
      <div className="grid gap-4">
        <div className="grid grid-cols-2 gap-3 sm:grid-cols-4">
          <Stat label="累计 tokens" value={compact(t.tokens)} />
          <Stat label="累计成本" value={"$" + ((t.cost || 0)).toFixed(2)} />
          <Stat label="输入" value={compact(t.input)} />
          <Stat label="输出" value={compact(t.output)} />
        </div>

        {recent.length > 0 && (
          <Card className="p-4">
            <div className="mb-3 text-xs text-dim">近 14 天</div>
            <div className="flex h-28 items-end gap-1">
              {recent.map(([d, v]) => (
                <div key={d} title={`${d}: ${compact(v)}`} className="flex-1">
                  <div className="rounded-t bg-accent/70" style={{ height: `${(v / maxDay) * 100}%` }} />
                </div>
              ))}
            </div>
            <div className="mt-1 flex justify-between text-[10px] text-faint">
              <span>{recent[0]?.[0]}</span>
              <span>{recent[recent.length - 1]?.[0]}</span>
            </div>
          </Card>
        )}

        <Card className="overflow-hidden">
          <div className="border-b border-line bg-panel2/60 px-4 py-2 text-xs text-dim">
            各来源（{sources.length}）
          </div>
          <div className="overflow-x-auto">
            <table className="w-full text-sm">
              <thead className="text-xs text-faint">
                <tr className="border-b border-line">
                  <th className="px-4 py-2 text-left font-normal">来源</th>
                  <th className="px-4 py-2 text-left font-normal">位置</th>
                  <th className="px-4 py-2 text-right font-normal">tokens</th>
                  <th className="px-4 py-2 text-right font-normal">成本</th>
                  <th className="px-4 py-2 text-right font-normal">最后</th>
                </tr>
              </thead>
              <tbody>
                {sources.map((s) => (
                  <tr key={s.key} className="border-b border-line last:border-0">
                    <td className="px-4 py-2">{s.name || s.key}</td>
                    <td className="px-4 py-2 text-dim">{s.host}</td>
                    <td className="px-4 py-2 text-right tabular-nums">{compact(s.tokens)}</td>
                    <td className="px-4 py-2 text-right tabular-nums">${(s.cost || 0).toFixed(2)}</td>
                    <td className="px-4 py-2 text-right text-xs text-faint">{s.last_day}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </Card>
        {sources.length === 0 && <Empty>还没有用量数据。</Empty>}
      </div>
    </Shell>
  );
}
