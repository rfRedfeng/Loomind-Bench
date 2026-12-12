import { ReactNode } from "react";

export type Column<T> = {
  key: string;
  label: string;
  align?: "left" | "right";
  render?: (row: T) => ReactNode;
  mono?: boolean;
};

/**
 * Scrollable table. Columns are declarative so pages don't repeat <thead>/<tbody>.
 */
export default function DataTable<T extends Record<string, unknown>>({
  columns,
  rows,
  rowKey,
}: {
  columns: Column<T>[];
  rows: T[];
  rowKey?: (row: T, i: number) => string | number;
}) {
  return (
    <div className="table-scroll" role="region" aria-label="数据表格" tabIndex={0}>
      <table className="w-full whitespace-nowrap text-sm">
        <thead className="text-xs text-faint">
          <tr className="border-b border-line">
            {columns.map((c) => (
              <th
                key={c.key}
                scope="col"
                className={`px-4 py-2 font-normal ${c.align === "right" ? "text-right" : "text-left"}`}
              >
                {c.label}
              </th>
            ))}
          </tr>
        </thead>
        <tbody>
          {rows.map((r, i) => (
            <tr key={rowKey ? rowKey(r, i) : i} className="border-b border-line last:border-0">
              {columns.map((c) => (
                <td
                  key={c.key}
                  className={[
                    "px-4 py-2",
                    c.align === "right" ? "text-right tabular-nums" : "text-left",
                    c.mono ? "font-mono text-xs text-dim" : "",
                  ].join(" ")}
                >
                  {c.render ? c.render(r) : String(r[c.key] ?? "")}
                </td>
              ))}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}
