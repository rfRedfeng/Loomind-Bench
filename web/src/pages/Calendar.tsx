import { useEffect, useState } from "react";
import Shell from "../components/Shell";
import { Card, Empty, ErrorBox, Loading } from "../components/ui";
import { api, CalendarMonth } from "../api";
import { NAV, NAV_LOW } from "../App";

export default function Calendar() {
  const [months, setMonths] = useState<CalendarMonth[] | null>(null);
  const [err, setErr] = useState("");

  useEffect(() => {
    api.calendar().then((r) => setMonths(r.months)).catch((e) => setErr(e.message));
  }, []);

  if (err) return <Shell nav={NAV} navLow={NAV_LOW} title="日程"><ErrorBox message={err} /></Shell>;
  if (!months) return <Shell nav={NAV} navLow={NAV_LOW} title="日程"><Loading /></Shell>;

  return (
    <Shell nav={NAV} navLow={NAV_LOW} title="日程">
      <div className="grid gap-4 lg:grid-cols-2">
        {months.map((m) => (
          <Card key={`${m.year}-${m.month}`} className="p-4">
            <div className="mb-3 text-sm font-medium">{m.label}</div>
            <div className="grid grid-cols-7 gap-1 text-center text-[11px] text-faint">
              {m.weeks.map((w) => <div key={w} className="py-1">{w}</div>)}
            </div>
            <div className="mt-1 grid grid-cols-7 gap-1">
              {m.cells.map((c, i) => (
                <div key={i} className={`min-h-[52px] rounded border p-1 text-left text-[11px] ${
                  c.out ? "border-transparent"
                  : c.today ? "border-accent bg-accent/5"
                  : c.past ? "border-line/50 text-faint"
                  : "border-line"}`}>
                  {!c.out && <div className="tabular-nums">{c.day}</div>}
                  {c.events?.slice(0, 2).map((e, j) => (
                    <div key={j} className={`mt-0.5 truncate rounded px-0.5 ${
                      e.kind === "deadline" ? "bg-bad/10 text-bad" : "bg-accent/10 text-accent"}`}>
                      {e.label}
                    </div>
                  ))}
                </div>
              ))}
            </div>
          </Card>
        ))}
        {months.length === 0 && <Empty>还没有日程。</Empty>}
      </div>
    </Shell>
  );
}
