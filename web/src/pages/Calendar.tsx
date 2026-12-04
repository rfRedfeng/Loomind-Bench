import Layout from "../components/Layout";
import Card from "../components/Card";
import { Async } from "../components/States";
import { useCalendar } from "../hooks/useData";

export default function Calendar() {
  const calendar = useCalendar();

  return (
    <Layout title="日程">
      <Async state={calendar}>
        {(d) => (
          <div className="grid gap-4 lg:grid-cols-2">
            {d.months.map((m) => (
              <Card key={`${m.year}-${m.month}`} header={m.label}>
                <div className="grid grid-cols-7 gap-1 text-center text-[11px] text-faint">
                  {m.weeks.map((w) => <div key={w} className="py-1">{w}</div>)}
                </div>
                <div className="mt-1 grid grid-cols-7 gap-1">
                  {m.cells.map((c, i) => (
                    <div
                      key={i}
                      className={`min-h-[52px] rounded border p-1 text-left text-[11px] ${
                        c.out ? "border-transparent"
                        : c.today ? "border-accent bg-accent/5"
                        : c.past ? "border-line/50 text-faint"
                        : "border-line"
                      }`}
                    >
                      {!c.out && <div className="tabular-nums">{c.day}</div>}
                      {c.events?.slice(0, 2).map((e, j) => (
                        <div
                          key={j}
                          className={`mt-0.5 truncate rounded px-0.5 ${
                            e.kind === "deadline" ? "bg-bad/10 text-bad" : "bg-accent/10 text-accent"
                          }`}
                        >
                          {e.label}
                        </div>
                      ))}
                    </div>
                  ))}
                </div>
              </Card>
            ))}
          </div>
        )}
      </Async>
    </Layout>
  );
}
