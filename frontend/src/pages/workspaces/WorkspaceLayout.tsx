import { Link, Outlet } from 'react-router-dom';
import { errorMessage, useWorkspaceAccess, useWorkspaceContext } from '../../services/workspace';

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

export default function WorkspaceLayout() {
  const access = useWorkspaceAccess();
  return (
    <main className="mx-auto min-h-screen max-w-7xl px-5 pb-20 pt-28 sm:px-8">
      <nav aria-label="Workspaces" className="mb-8 flex flex-wrap items-center gap-x-5 gap-y-2 text-sm">
        <Link className="text-link" to="/workspaces">Workspaces</Link>
        <Link className="text-link" to="/student">Student portal</Link>
        {access.data?.platform_admin && <Link className="text-link" to="/platform">Platform admin</Link>}
        {access.data?.organizations.filter(({ role }) => role !== 'student').map((org) => (
          <Link className="text-link" key={org.id} to={`/organization/${org.slug}`}>{org.name}</Link>
        ))}
      </nav>
      {access.isPending && <p role="status">Loading workspaces…</p>}
      <ActionError error={access.error} />
      {access.data && <Outlet context={access.data} />}
    </main>
  );
}

export function WorkspaceIndex() {
  const access = useWorkspaceContext();
  return (
    <section className="space-y-6">
      <h1 className="editorial text-4xl">Your workspaces</h1>
      <p className="text-sm text-text-secondary break-all">Account ID <span className="mono">{access.user_id}</span></p>
      <ul className="grid gap-4 sm:grid-cols-2">
        {access.platform_admin && <li><Link className="card block p-5 text-link" to="/platform">Platform administration</Link></li>}
        <li><Link className="card block p-5 text-link" to="/student">Student portal</Link></li>
        {access.organizations.map((org) => (
          <li key={org.id}>
            <Link className="card block p-5" to={org.role === 'student' ? `/student/${org.slug}` : `/organization/${org.slug}`}>
              <span className="text-link">{org.name}</span>
              <span className="mt-1 block text-sm capitalize text-text-secondary">{org.role}</span>
            </Link>
          </li>
        ))}
      </ul>
    </section>
  );
}
