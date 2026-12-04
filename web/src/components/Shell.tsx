import { ReactNode } from "react";
import { NavLink } from "react-router-dom";
import Sidebar, { NavItem } from "./Sidebar";

type Props = {
  nav: NavItem[];
  navLow: NavItem[];
  title: string;
  subtitle?: string;
  actions?: ReactNode;
  children: ReactNode;
};

export default function Shell({ nav, navLow, title, subtitle, actions, children }: Props) {
  const all = [...nav, ...navLow];
  return (
    <div className="flex min-h-screen">
      <Sidebar items={nav} low={navLow} />
      <div className="flex min-w-0 flex-1 flex-col">
        <header className="sticky top-0 z-10 border-b border-line bg-bg/85 backdrop-blur">
          <div className="flex items-center justify-between gap-3 px-4 py-3 sm:px-6">
            <div className="min-w-0">
              <h1 className="truncate text-base font-semibold">{title}</h1>
              {subtitle && <p className="truncate text-xs text-faint">{subtitle}</p>}
            </div>
            <div className="flex shrink-0 items-center gap-2">{actions}</div>
          </div>
          {/* Mobile nav: horizontal scroll, same items as the sidebar. */}
          <nav className="flex gap-1 overflow-x-auto px-3 pb-2 md:hidden">
            {all.map((it) => (
              <NavLink
                key={it.id}
                to={it.to}
                className={({ isActive }) =>
                  [
                    "whitespace-nowrap rounded-full border px-3 py-1 text-xs",
                    isActive
                      ? "border-accent bg-accent/10 text-accent"
                      : "border-line text-dim",
                  ].join(" ")
                }
              >
                {it.label}
              </NavLink>
            ))}
          </nav>
        </header>
        <main className="min-w-0 flex-1 px-4 py-5 sm:px-6">{children}</main>
      </div>
    </div>
  );
}
