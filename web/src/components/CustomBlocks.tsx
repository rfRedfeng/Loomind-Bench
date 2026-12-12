import { ReactNode } from "react";
import { mdToHtml } from "../lib/markdown";

/**
 * Five block types, rendered in a fixed order. Whichever keys exist in the
 * page data get rendered; missing ones are skipped silently.
 *
 *   note   → lede paragraph
 *   kpis   → metric tiles
 *   table  → scrollable table
 *   items  → card list
 *   body   → long-form Markdown
 *
 * The order never varies, so pages added by different people still read the
 * same way: summary on top, detail below.
 */

export type PageData = {
  note?: string;
  kpis?: { label: string; value: string | number; hint?: string }[];
  table?: {
    columns?: { key: string; label: string; align?: "left" | "right" }[];
    rows?: Record<string, unknown>[];
  };
  items?: { title?: string; date?: string; body?: string; tags?: string[] }[];
  body?: string;
};

function Section({ title, children }: { title?: string; children: ReactNode }) {
  return (
    <section className="grid gap-2">
      {title && <h2 className="text-xs uppercase tracking-wide text-faint">{title}</h2>}
      {children}
    </section>
  );
}

export default function CustomBlocks({ data }: { data: PageData }) {
  const has =
    !!data.note ||
    (data.kpis && data.kpis.length > 0) ||
    (data.table && (data.table.rows || []).length > 0) ||
    (data.items && data.items.length > 0) ||
    !!data.body;

  if (!has) {
    return (
      <div className="rounded-card border border-line bg-panel">
        <p className="p-8 text-center text-sm text-faint">这个页面还没有数据。</p>
      </div>
    );
  }

  return (
    <div className="grid gap-5">
      {data.note && <p className="-mt-1 text-sm text-dim">{data.note}</p>}

      {data.kpis && data.kpis.length > 0 && (
        <div className="grid grid-cols-2 gap-3 sm:grid-cols-4">
          {data.kpis.map((k, i) => (
            <div key={i} className="rounded-card border border-line bg-panel p-4">
              <div className="text-xs uppercase tracking-wide text-faint">{k.label}</div>
              <div className="mt-1 text-2xl font-semibold tabular-nums">{k.value}</div>
              {k.hint && <div className="mt-1 text-xs text-faint">{k.hint}</div>}
            </div>
          ))}
        </div>
      )}

      {data.table && (data.table.rows || []).length > 0 && (
        <Section>
          <div className="rounded-card border border-line bg-panel">
            <div className="overflow-x-auto">
              <table className="w-full text-sm">
                <thead className="text-xs text-faint">
                  <tr className="border-b border-line">
                    {(data.table.columns || []).map((c) => (
                      <th
                        key={c.key}
                        className={`px-4 py-2 font-normal ${c.align === "right" ? "text-right" : "text-left"}`}
                      >
                        {c.label}
                      </th>
                    ))}
                  </tr>
                </thead>
                <tbody>
                  {(data.table.rows || []).map((r, i) => (
                    <tr key={i} className="border-b border-line last:border-0">
                      {(data.table!.columns || []).map((c) => (
                        <td
                          key={c.key}
                          className={c.align === "right" ? "px-4 py-2 text-right tabular-nums" : "px-4 py-2"}
                        >
                          {String(r[c.key] ?? "")}
                        </td>
                      ))}
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </div>
        </Section>
      )}

      {data.items && data.items.length > 0 && (
        <Section>
          <div className="grid gap-3">
            {data.items.map((it, i) => (
              <article key={i} className="rounded-card border border-line bg-panel p-4">
                <div className="flex items-start justify-between gap-3">
                  <span className="font-medium">{it.title || "—"}</span>
                  {it.date && <span className="shrink-0 text-xs text-faint">{it.date}</span>}
                </div>
                {it.body && (
                  <div
                    className="prose-loomind mt-2 text-sm text-dim"
                    dangerouslySetInnerHTML={{ __html: mdToHtml(it.body) }}
                  />
                )}
                {it.tags && it.tags.length > 0 && (
                  <div className="mt-2 flex flex-wrap gap-1">
                    {it.tags.map((t) => <span key={t} className="chip">{t}</span>)}
                  </div>
                )}
              </article>
            ))}
          </div>
        </Section>
      )}

      {data.body && (
        <Section>
          <article className="rounded-card border border-line bg-panel p-5">
            <div
              className="prose-loomind text-sm leading-relaxed"
              dangerouslySetInnerHTML={{ __html: mdToHtml(data.body) }}
            />
          </article>
        </Section>
      )}
    </div>
  );
}
