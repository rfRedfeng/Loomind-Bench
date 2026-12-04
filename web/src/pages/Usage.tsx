import Layout from "../components/Layout";
import Card from "../components/Card";
import Stat, { StatGrid } from "../components/Stat";
import BarChart from "../components/BarChart";
import DataTable, { Column } from "../components/DataTable";
import { Async } from "../components/States";
import { useUsage } from "../hooks/useData";
import type { UsageSource } from "../api";

export function compact(n?: number) {
  if (!n) return "0";
  if (n >= 1e9) return (n / 1e9).toFixed(2) + "B";
  if (n >= 1e6) return (n / 1e6).toFixed(2) + "M";
  if (n >= 1e3) return (n / 1e3).toFixed(1) + "K";
  return String(n);
}

const COLUMNS: Column<UsageSource>[] = [
  { key: "name", label: "来源", render: (r) => r.name || r.key },
  { key: "host", label: "位置" },
  { key: "tokens", label: "tokens", align: "right", render: (r) => compact(r.tokens) },
  { key: "cost", label: "成本", align: "right", render: (r) => "$" + (r.cost || 0).toFixed(2) },
  { key: "last_day", label: "最后", align: "right" },
];

export default function Usage() {
  const usage = useUsage();

  return (
    <Layout title="用量">
      <Async state={usage}>
        {(d) => {
          const t = d.totals || {};
          const days = Object.entries(d.days || {})
            .sort(([a], [b]) => a.localeCompare(b))
            .slice(-14)
            .map(([label, value]) => ({ label, value }));

          return (
            <div className="grid gap-4">
              <StatGrid>
                <Stat label="累计 tokens" value={compact(t.tokens)} />
                <Stat label="累计成本" value={"$" + (t.cost || 0).toFixed(2)} />
                <Stat label="输入" value={compact(t.input)} />
                <Stat label="输出" value={compact(t.output)} />
              </StatGrid>

              {days.length > 0 && (
                <Card header="近 14 天">
                  <BarChart data={days} format={compact} />
                </Card>
              )}

              <Card header={`各来源（${(d.sources || []).length}）`} flush>
                <DataTable columns={COLUMNS} rows={d.sources || []} rowKey={(r) => r.key} />
              </Card>
            </div>
          );
        }}
      </Async>
    </Layout>
  );
}
