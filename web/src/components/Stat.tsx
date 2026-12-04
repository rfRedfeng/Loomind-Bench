import { ReactNode } from "react";

type Props = {
  label: string;
  value: ReactNode;
  hint?: ReactNode;
  tone?: "default" | "good" | "warn" | "bad";
};

const TONE: Record<string, string> = {
  default: "text-ink",
  good: "text-ok",
  warn: "text-warn",
  bad: "text-bad",
};

export default function Stat({ label, value, hint, tone = "default" }: Props) {
  return (
    <div className="rounded-card border border-line bg-panel p-4">
      <div className="text-xs uppercase tracking-wide text-faint">{label}</div>
      <div className={`mt-1 text-2xl font-semibold tabular-nums ${TONE[tone]}`}>{value}</div>
      {hint && <div className="mt-1 text-xs text-faint">{hint}</div>}
    </div>
  );
}

export function StatGrid({ children, cols = 4 }: { children: ReactNode; cols?: number }) {
  const cls = cols === 2 ? "sm:grid-cols-2" : cols === 3 ? "sm:grid-cols-3" : "sm:grid-cols-4";
  return <div className={`grid grid-cols-2 gap-3 ${cls}`}>{children}</div>;
}
