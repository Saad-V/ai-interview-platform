import { Suspense, useEffect, useId, useRef, useState } from 'react';
import { Menu, X } from 'lucide-react';
import { Navigate, Outlet, useLocation } from 'react-router-dom';
import { errorMessage, useWorkspaceAccess, useWorkspaceContext, type Access } from '../../services/workspace';
import WorkspaceSidebar from './WorkspaceSidebar';

export function ActionError({ error }: { error: unknown }) {
  return error ? <p className="text-sm text-danger" role="alert">{errorMessage(error)}</p> : null;
}

export function Metrics({ values }: { values: Record<string, number> }) {
  return (
    <dl className="grid grid-cols-2 gap-4 md:grid-cols-4">
      {Object.entries(values).map(([label, value]) => (
        <div className="card p-5" key={label}>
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
  const dialogId = useId();
  const [menuOpen, setMenuOpen] = useState(false);
  const isHistory = pathname === '/sessions' || pathname.startsWith('/sessions/');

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
  }, [pathname]);

  return (
    <div className="min-h-dvh pt-[68px] lg:grid lg:grid-cols-[16rem_minmax(0,1fr)]">
      <a href="#workspace-content" className="sr-only focus:not-sr-only focus:fixed focus:left-4 focus:top-4 focus:z-[60] focus:rounded-md focus:bg-background focus:px-3 focus:py-2">Skip to content</a>
      <aside className="hidden border-r border-border bg-surface lg:sticky lg:top-[68px] lg:block lg:h-[calc(100dvh-68px)] lg:self-start lg:overflow-y-auto">
        <WorkspaceSidebar access={access.data} />
      </aside>
      <div className="sticky top-[68px] z-30 flex min-h-14 items-center gap-3 border-b border-border bg-background px-4 lg:hidden">
        <button type="button" className="inline-flex min-h-10 shrink-0 items-center gap-2 rounded-md border border-border px-3 text-sm font-medium hover:bg-surface"
          aria-controls={dialogId} aria-expanded={menuOpen} aria-haspopup="dialog" onClick={() => {
            dialog.current?.showModal();
            setMenuOpen(true);
          }}>
          <Menu size={18} aria-hidden="true" /> Menu
        </button>
        <p className="truncate text-sm font-medium text-text-secondary">{workspaceLocationLabel(pathname, access.data)}</p>
      </div>
      <dialog ref={dialog} id={dialogId} aria-label="Workspace menu"
        className="fixed inset-y-0 left-0 right-auto m-0 h-dvh max-h-none w-80 max-w-[90vw] overflow-y-auto overscroll-contain border-r border-border bg-background p-0 text-text-primary shadow-xl backdrop:bg-black/40"
        onClose={() => setMenuOpen(false)} onClick={(event) => {
          if (event.target === event.currentTarget) event.currentTarget.close();
        }}>
        <div className="min-h-full">
          <div className="sticky top-0 z-10 flex items-center justify-between border-b border-border bg-background px-4 py-2">
            <p className="font-semibold">Workspace menu</p>
            <button type="button" aria-label="Close menu" className="grid size-10 place-items-center rounded-md hover:bg-surface" onClick={() => dialog.current?.close()}>
              <X size={20} aria-hidden="true" />
            </button>
          </div>
          <WorkspaceSidebar access={access.data} onNavigate={() => dialog.current?.close()} />
        </div>
      </dialog>
      <main id="workspace-content" tabIndex={-1} className="mx-auto w-full min-w-0 max-w-6xl px-4 pb-16 pt-6 outline-none sm:px-7 lg:px-9 lg:pt-9">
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
