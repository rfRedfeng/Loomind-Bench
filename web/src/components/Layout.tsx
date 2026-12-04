import { ReactNode } from "react";
import { NavLink } from "react-router-dom";
import { NAV, NAV_LOW } from "../nav";
import { useCustomPages } from "../hooks/useData";

/** Desktop sidebar + mobile horizontal nav + content column. */
export default function Layout({
  title,
  subtitle,
  actions,
  children,
}: {
  title?: ReactNode;
  subtitle?: ReactNode;
  actions?: ReactNode;
  children: ReactNode;
}) {
  // Custom pages appear between the built-in pages and the low group,
  // matching where they sit in the Jinja sidebar.
  const custom = useCustomPages();
  const customItems = (custom.data?.pages || []).map((p) => ({
    id: p.id,
    label: p.label,
    to: p.route,
  }));
  const mainItems = [...NAV, ...customItems];
  const all = [...mainItems, ...NAV_LOW];

  const link = (it: (typeof NAV)[number], mobile = false) =>
    mobile ? (
      <NavLink
        key={it.id}
        to={it.to}
        className={({ isActive }) =>
          [
            "whitespace-nowrap rounded-full border px-3 py-1 text-xs",
            isActive ? "border-accent bg-accent/10 text-accent" : "border-line text-dim",
          ].join(" ")
        }
      >
        {it.label}
      </NavLink>
    ) : (
      <NavLink
        key={it.id}
        to={it.to}
        end={it.to === "/"}
        className={({ isActive }) =>
          [
            "flex items-center justify-between rounded-md px-3 py-2 text-sm transition",
            isActive ? "bg-panel2 font-medium text-ink" : "text-dim hover:bg-panel2 hover:text-ink",
          ].join(" ")
        }
      >
        {it.label}
      </NavLink>
    );

  return (
    <div className="flex min-h-screen">
      <aside className="hidden w-[196px] shrink-0 border-r border-line bg-panel/80 px-3 py-4 md:block">
        <div className="mb-6 px-2 text-lg font-semibold tracking-tight">
          Loomind<span className="text-accent">.</span>
        </div>
        <nav className="flex flex-col gap-0.5">{mainItems.map((i) => link(i))}</nav>
        <div className="my-4 h-px bg-line" />
        <nav className="flex flex-col gap-0.5">{NAV_LOW.map((i) => link(i))}</nav>
      </aside>

      <div className="flex min-w-0 flex-1 flex-col">
        <header className="sticky top-0 z-10 border-b border-line bg-bg/85 backdrop-blur">
          <div className="flex items-center justify-between gap-3 px-4 py-3 sm:px-6">
            <div className="min-w-0">
              {title && <h1 className="truncate text-base font-semibold">{title}</h1>}
              {subtitle && <p className="truncate text-xs text-faint">{subtitle}</p>}
            </div>
            {actions && <div className="flex shrink-0 items-center gap-2">{actions}</div>}
          </div>
          <nav className="flex gap-1 overflow-x-auto px-3 pb-2 md:hidden">
            {all.map((i) => link(i, true))}
          </nav>
        </header>
        <main className="min-w-0 flex-1 px-4 py-5 sm:px-6">{children}</main>
      </div>
    </div>
  );
}
