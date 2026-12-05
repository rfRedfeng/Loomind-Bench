import { ReactNode } from "react";
import { NavLink } from "react-router-dom";
import { NAV } from "../nav";
import { usePageRegistry } from "../page-system/PageRegistry";

/** Desktop sidebar + mobile horizontal nav + content column. */
export default function Layout({
  title,
  subtitle,
  actions,
  sidebar,
  children,
}: {
  title?: ReactNode;
  subtitle?: ReactNode;
  actions?: ReactNode;
  /** Replaces the navigation column. Used by edit mode for the component panel. */
  sidebar?: ReactNode;
  children: ReactNode;
}) {
  const pages = usePageRegistry();
  const mainItems = pages.filter(p=>p.kind!=='system').map(p=>({id:p.id,label:p.label,to:p.route}));
  const lowItems = pages.filter(p=>p.kind==='system').map(p=>({id:p.id,label:p.label,to:p.route}));
  const all = [...mainItems, ...lowItems];

  const link = (it: (typeof NAV)[number], mobile = false) =>
    mobile ? (
      <NavLink
        key={it.id}
        to={it.to}
        end={it.to === "/"}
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
      <a href="#main-content" className="sr-only focus:not-sr-only">跳至主内容</a>
      <aside className="hidden w-[196px] shrink-0 border-r border-line bg-panel/80 md:flex md:flex-col">
        <div className="shrink-0 px-5 py-4 text-lg font-semibold tracking-tight">
          Loomind<span className="text-accent">.</span>
        </div>
        {sidebar ? (
          <div className="min-h-0 flex-1 overflow-y-auto px-3 pb-4">{sidebar}</div>
        ) : (
          <div className="px-3 pb-4">
            <nav className="flex flex-col gap-0.5">{mainItems.map((i) => link(i))}</nav>
            <div className="my-4 h-px bg-line" />
            <nav className="flex flex-col gap-0.5">{lowItems.map((i) => link(i))}</nav>
          </div>
        )}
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
        <main id="main-content" className="min-w-0 flex-1 px-4 py-5 sm:px-6">{children}</main>
      </div>
    </div>
  );
}
