import { ReactNode } from "react";
import { Link } from "react-router-dom";

type Props = {
  title: ReactNode;
  subtitle?: ReactNode;
  right?: ReactNode;
  meta?: ReactNode;
  to?: string;
};

/** One clickable row inside a list card. Used by projects, activity, ideas index. */
export default function ListRow({ title, subtitle, right, meta, to }: Props) {
  const body = (
    <>
      <div className="min-w-0 flex-1">
        <div className="flex flex-wrap items-center gap-2">
          <span className="font-medium">{title}</span>
          {meta}
        </div>
        {subtitle && <div className="mt-0.5 line-clamp-1 text-xs text-dim">{subtitle}</div>}
      </div>
      {right && <div className="shrink-0 text-right text-xs text-faint">{right}</div>}
    </>
  );

  const cls =
    "flex items-start justify-between gap-3 border-b border-line px-4 py-3 last:border-0";

  if (to) {
    return (
      <Link to={to} className={`${cls} hover:bg-panel2`}>
        {body}
      </Link>
    );
  }
  return <div className={cls}>{body}</div>;
}
