import { Suspense, useEffect, useId, useRef, useState } from 'react';
import { Menu, X } from 'lucide-react';
import { matchPath, Navigate, Outlet, useLocation } from 'react-router-dom';
import { errorMessage, useWorkspaceAccess, useWorkspaceContext, type Access } from '../../services/workspace';
import WorkspaceSidebar from './WorkspaceSidebar';
import './workspace-navigation.css';

export function ActionError({ error }: { error: unknown }) {
  return error ? <p className="action-error" role="alert">{errorMessage(error)}</p> : null;
}

export function Metrics({ values }: { values: Record<string, number> }) {
  return (
    <dl className="grid grid-cols-2 gap-x-5 gap-y-4 md:grid-cols-4 lg:gap-x-7">
      {Object.entries(values).map(([label, value]) => (
        <div className="metric-cell" key={label}>
          <dt className="text-sm text-text-secondary">{label}</dt>
          <dd className="mt-2 text-3xl font-semibold tabular-nums">{value.toLocaleString()}</dd>
        </div>
      ))}
    </dl>
  );
}

function workspaceLocationLabel(pathname: string, access?: Access) {
  const [, area, slug] = pathname.split('/');
  if (area === 'organization' || area === 'student') {
    const workspace = access?.organizations.find((item) => item.slug === slug
      && (area === 'student' ? item.role === 'student' : item.role !== 'student'));
    if (workspace) return workspace.name;
  }
  if (area === 'student') return 'Student portal';
  if (area === 'platform') return 'Platform administration';
  if (area === 'sessions') return 'Interview history';
  return 'Workspaces';
}

export default function WorkspaceLayout() {
  const access = useWorkspaceAccess();
  const { pathname } = useLocation();
  const dialog = useRef<HTMLDialogElement>(null);
  const content = useRef<HTMLElement>(null);
  const menuTrigger = useRef<HTMLButtonElement>(null);
  const menuOpenedAt = useRef(pathname);
  const previousPath = useRef(pathname);
  const dialogId = useId();
  const [menuOpen, setMenuOpen] = useState(false);
  const [checklistPreferences, setChecklistPreferences] = useState<Record<string, boolean>>({});
  const organizationSlug = matchPath('/organization/:slug/*', pathname)?.params.slug;
  const organization = access.data?.organizations.find((item) => item.slug === organizationSlug && item.role !== 'student');
  const preferenceKey = access.data && organization ? `aiin:setup-dismissed:${access.data.user_id}:${organization.id}` : '';
  let checklistDismissed = checklistPreferences[preferenceKey];
  if (preferenceKey && checklistDismissed === undefined) {
    try { checklistDismissed = localStorage.getItem(preferenceKey) === 'true'; } catch { checklistDismissed = false; }
  }

  function setChecklistDismissed(dismissed: boolean) {
    if (!preferenceKey) return;
    setChecklistPreferences((preferences) => ({ ...preferences, [preferenceKey]: dismissed }));
    try {
      if (dismissed) localStorage.setItem(preferenceKey, 'true');
      else localStorage.removeItem(preferenceKey);
    } catch { /* The preference still applies while this page is open. */ }
  }

  const isHistory = pathname === '/sessions' || pathname.startsWith('/sessions/');
  const hasNavigation = !matchPath('/workspaces/*', pathname);
  const locationLabel = workspaceLocationLabel(pathname, access.data);

  useEffect(() => {
    const desktop = window.matchMedia('(min-width: 64rem)');
    const closeOnDesktop = () => {
      if (desktop.matches && dialog.current?.open) dialog.current.close();
    };
    desktop.addEventListener('change', closeOnDesktop);
    return () => desktop.removeEventListener('change', closeOnDesktop);
  }, []);

  useEffect(() => {
    if (dialog.current?.open) dialog.current.close();
    if (previousPath.current === pathname) return;
    previousPath.current = pathname;
    const frame = window.requestAnimationFrame(() => content.current?.focus({ preventScroll: true }));
    return () => window.cancelAnimationFrame(frame);
  }, [pathname]);

  return (
    <div className={`workspace-frame min-h-dvh${hasNavigation ? ' workspace-frame-with-navigation' : ''}`}>
      <a href="#workspace-content" className="skip-link">Skip to content</a>
      {hasNavigation && <aside className="workspace-sidebar-rail">
        <WorkspaceSidebar access={access.data} checklistDismissed={Boolean(checklistDismissed)} onChecklistDismissedChange={setChecklistDismissed} />
      </aside>}
      {hasNavigation && <div className="workspace-mobile-bar">
        <button ref={menuTrigger} type="button" className="workspace-menu-trigger"
          aria-controls={dialogId} aria-expanded={menuOpen} aria-haspopup="dialog" onClick={() => {
            menuOpenedAt.current = pathname;
            dialog.current?.showModal();
            setMenuOpen(true);
          }}>
          <Menu size={18} aria-hidden="true" /> Menu
        </button>
        <p className="min-w-0 truncate text-sm font-medium text-text-secondary" title={locationLabel}>
          {locationLabel}
        </p>
      </div>}
      <dialog ref={dialog} id={dialogId} aria-label="Workspace menu"
        className="workspace-drawer"
        onClose={() => {
          setMenuOpen(false);
          if (menuOpenedAt.current === pathname && menuTrigger.current?.offsetParent) {
            menuTrigger.current.focus({ preventScroll: true });
          }
        }} onClick={(event) => {
          if (event.target === event.currentTarget) event.currentTarget.close();
        }}>
        <div className="min-h-full">
          <div className="workspace-drawer-heading">
            <p className="font-semibold">Workspace menu</p>
            <button type="button" aria-label="Close menu" className="icon-control" onClick={() => dialog.current?.close()}>
              <X size={20} aria-hidden="true" />
            </button>
          </div>
          {hasNavigation && <WorkspaceSidebar access={access.data} onNavigate={() => dialog.current?.close()}
            checklistDismissed={Boolean(checklistDismissed)} onChecklistDismissedChange={setChecklistDismissed} />}
        </div>
      </dialog>
      <main ref={content} id="workspace-content" tabIndex={-1} className="workspace-main mx-auto w-full min-w-0 max-w-7xl">
        {!isHistory && access.isPending && <p className="text-sm" role="status">Loading workspaces…</p>}
        {access.error && <div className="mb-5 space-y-2">
          <ActionError error={access.error} />
          <button className="text-link text-sm" type="button" onClick={() => void access.refetch()}>Reload workspace access</button>
        </div>}
        <Suspense fallback={<p className="text-sm text-text-secondary" role="status">Loading workspace…</p>}>
          {(access.data || isHistory) && <Outlet context={access.data} />}
        </Suspense>
      </main>
    </div>
  );
}

export function WorkspaceIndex() {
  const access = useWorkspaceContext();
  if (access.platform_admin) return <Navigate to="/platform/overview" replace />;
  const organization = access.organizations.find((entry) => entry.role !== 'student');
  const student = access.organizations.find((entry) => entry.role === 'student');
  return <Navigate to={organization ? `/organization/${organization.slug}` : student ? `/student/${student.slug}` : '/student'} replace />;
}
