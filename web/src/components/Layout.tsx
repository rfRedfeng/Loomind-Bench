import { useEffect, useRef, useState, type ReactNode } from 'react';
import { Link, NavLink, useLocation } from 'react-router-dom';
import { usePageRegistry } from '../page-system/PageRegistry';
import { isStatic } from '../page-system/transport';
import { toggleAppearance } from '../appearance/runtime';
import { request } from '../api';
import { BrandMark, Icon, Avatar } from '../r5/ui';

const CORE_IDS = ['overview', 'collaboration', 'ideas', 'projects', 'calendar'];
const LABEL_OVERRIDES: Record<string, string> = { overview: '首页', projects: '项目', ideas: '想法' };

/** Shared shell: top navigation, workspace scene, theme control and page content. */
export default function Layout({ title, subtitle, actions, statistics, sidebar, children }: {
  title?: ReactNode; subtitle?: ReactNode; actions?: ReactNode; statistics?: ReactNode;
  sidebar?: ReactNode; children: ReactNode;
}) {
  const pages = usePageRegistry();
  const location = useLocation();
  const moreRef = useRef<HTMLDetailsElement>(null);
  const primary = pages.filter((p) => p.kind !== 'system');
  const system = pages.filter((p) => p.kind === 'system');
  const coreKnown = CORE_IDS.map((id) => primary.find((p) => p.id === id)).filter(Boolean) as typeof primary;
  const core = coreKnown.length ? coreKnown : primary.slice(0, 3);
  const coreIds = new Set(core.map((p) => p.id));
  const more = primary.filter((p) => !coreIds.has(p.id));
  const menuPages = [...more, ...system];
  const [user, setUser] = useState<{ label: string; id?: string } | null>(null);

  useEffect(() => {
    if (moreRef.current) moreRef.current.open = false;
  }, [location.pathname]);

  useEffect(() => {
    if (isStatic) return undefined;
    let alive = true;
    request<{ actor_label?: string; principal_id?: string; authenticated?: boolean }>('/api/v1/session').then((s) => {
      if (!alive) return;
      const rawLabel = s.actor_label || '';
      const label = rawLabel && rawLabel !== 'local-service' && rawLabel !== 'workspace-user'
        ? rawLabel : (s.authenticated ? '工作区用户' : '本地用户');
      setUser({ label, id: s.principal_id });
    }).catch(() => { /* the SPA can still render without session display */ });
    return () => { alive = false; };
  }, []);

  const isMenuActive = menuPages.some((p) => {
    if (p.route === '/') return location.pathname === '/';
    return location.pathname === p.route || location.pathname.startsWith(p.route + '/');
  });

  const link = (p: typeof pages[number]) => (
    <NavLink key={p.id} to={p.route} end={p.route === '/'}
      className={({ isActive }) => `workspace-nav-link ${isActive ? 'is-active' : ''}`}>
      <span>{LABEL_OVERRIDES[p.id] || p.label}</span>
    </NavLink>
  );

  return (
    <div className="workspace-shell">
      <a className="sr-only focus:not-sr-only" href="#main-content">跳至主内容</a>
      <header className="workspace-topbar">
        <div className="workspace-topbar-inner">
          <Link className="workspace-brand" to="/" aria-label="Loomind 首页">
            <BrandMark size={26} />
            <span>Loomind</span>
          </Link>
          <nav className="workspace-nav" aria-label="主导航">
            {core.map(link)}
          </nav>
          <div className="workspace-topbar-right">
            {user && (
              <span className="r5-user-chip" title={user.id || user.label}>
                <Avatar name={user.label} size="sm" /><span>{user.label}</span>
              </span>
            )}
            {menuPages.length > 0 && (
              <details className="r5-more" ref={moreRef}>
                <summary className={`workspace-nav-link r5-more-summary ${isMenuActive ? 'is-active' : ''}`}>
                  <span>更多</span><Icon name="chevron-down" size={13} />
                </summary>
                <div className="r5-more-menu">
                  {menuPages.map((p) => (
                    <NavLink key={p.id} to={p.route} end={p.route === '/'}
                      className={({ isActive }) => `r5-more-link ${isActive ? 'is-active' : ''}`}
                      onClick={() => { if (moreRef.current) moreRef.current.open = false; }}>
                      {p.label}
                    </NavLink>
                  ))}
                </div>
              </details>
            )}
            <button type="button" className="r5-theme-btn" aria-label="切换明暗主题" onClick={toggleAppearance}>
              <Icon name="palette" size={16} /><span>主题</span>
            </button>
            {isStatic && <span className="chip">本地快照</span>}
          </div>
        </div>
      </header>
      <main id="main-content" className="workspace-main">
        {(title || actions || subtitle) && (
          <header className="workspace-page-heading">
            <div className="workspace-page-title">
              <h1>{title}</h1>
              {subtitle && <p>{subtitle}</p>}
            </div>
            {actions && <div className="workspace-page-actions">{actions}</div>}
            {statistics && <div className="workspace-page-statistics">{statistics}</div>}
          </header>
        )}
        {sidebar && <aside>{sidebar}</aside>}
        {children}
      </main>
    </div>
  );
}
