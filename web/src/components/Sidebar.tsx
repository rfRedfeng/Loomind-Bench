import { NavLink } from "react-router-dom";

export type NavItem = { id: string; label: string; to: string; badge?: number };

export default function Sidebar({ items, low }: { items: NavItem[]; low: NavItem[] }) {
  const link = (it: NavItem) => (
    <NavLink
      key={it.id}
      to={it.to}
      className={({ isActive }) =>
        [
          "group flex items-center justify-between rounded-md px-3 py-2 text-sm transition",
          isActive
            ? "bg-panel2 font-medium text-ink"
            : "text-dim hover:bg-panel2 hover:text-ink",
        ].join(" ")
      }
    >
      <span>{it.label}</span>
      {typeof it.badge === "number" && it.badge > 0 && (
        <span className="rounded-full bg-accent px-1.5 text-[11px] text-white">{it.badge}</span>
      )}
    </NavLink>
  );

  return (
    <aside className="hidden w-[196px] shrink-0 border-r border-line bg-panel px-3 py-4 md:block">
      <div className="mb-6 px-2">
        <div className="text-lg font-semibold tracking-tight">Loomind<span className="text-accent">.</span></div>
      </div>
      <nav className="flex flex-col gap-0.5">{items.map(link)}</nav>
      <div className="my-4 h-px bg-line" />
      <nav className="flex flex-col gap-0.5">{low.map(link)}</nav>
    </aside>
  );
}
