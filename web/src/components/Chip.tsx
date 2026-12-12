import { ReactNode } from "react";

type Tone = "default" | "accent" | "ok" | "warn" | "bad";

const TONE: Record<Tone, string> = {
  default: "",
  accent: "border-accent/40 text-accent",
  ok: "border-ok/40 text-ok",
  warn: "border-warn/40 text-warn",
  bad: "border-bad/40 text-bad",
};

export default function Chip({
  children,
  tone = "default",
}: {
  children: ReactNode;
  tone?: Tone;
}) {
  return <span className={`chip ${TONE[tone]}`}>{children}</span>;
}
