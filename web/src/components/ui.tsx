import { ReactNode } from "react";

export function Card({ children, className = "" }: { children: ReactNode; className?: string }) {
  return <div className={`rounded-card border border-line bg-panel ${className}`}>{children}</div>;
}

export function Empty({ children }: { children: ReactNode }) {
  return <Card><p className="p-6 text-center text-sm text-faint">{children}</p></Card>;
}

export function Loading({ what = "载入中" }: { what?: string }) {
  return <p className="p-6 text-center text-sm text-faint">{what}…</p>;
}

export function ErrorBox({ message }: { message: string }) {
  return (
    <Card className="border-bad/40 bg-bad/5">
      <p className="p-4 text-sm text-bad">{message}</p>
    </Card>
  );
}

export function Stat({ label, value, hint }: { label: string; value: ReactNode; hint?: string }) {
  return (
    <div className="rounded-card border border-line bg-panel p-4">
      <div className="text-xs uppercase tracking-wide text-faint">{label}</div>
      <div className="mt-1 text-2xl font-semibold tabular-nums">{value}</div>
      {hint && <div className="mt-1 text-xs text-faint">{hint}</div>}
    </div>
  );
}
