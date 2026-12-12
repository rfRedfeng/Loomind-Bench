import { ReactNode } from "react";

type Props = {
  children: ReactNode;
  className?: string;
  /** Optional header strip: label on the left, extra content on the right. */
  header?: ReactNode;
  headerRight?: ReactNode;
  flush?: boolean;
};

export default function Card({ children, className = "", header, headerRight, flush }: Props) {
  return (
    <div className={`rounded-card border border-line bg-panel ${className}`}>
      {header !== undefined && (
        <div className="flex items-center justify-between border-b border-line bg-panel2/60 px-4 py-2">
          <span className="text-xs text-dim">{header}</span>
          {headerRight}
        </div>
      )}
      <div className={flush ? "" : "p-4"}>{children}</div>
    </div>
  );
}
