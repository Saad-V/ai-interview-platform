import { Building2, ChevronRight, GraduationCap, Search, Shield } from 'lucide-react';
import { useRef } from 'react';
import { Link, matchPath, Navigate, useLocation, useSearchParams } from 'react-router-dom';
import { fieldClass, useWorkspaceContext } from '../../services/workspace';

const pageSize = 20;

export default function WorkspaceDirectory() {
  const { organizations, platform_admin } = useWorkspaceContext();
  const { state } = useLocation();
  const source = typeof state?.from === 'string' ? state.from : '';
  const [params, setParams] = useSearchParams();
  const searchField = useRef<HTMLInputElement>(null);
  const query = params.get('q') ?? '';
  const words = query.trim().toLowerCase().split(/\s+/).filter(Boolean);
  const matches = organizations.filter(({ name, slug }) => {
    const searchable = `${name} ${slug}`.toLowerCase();
    return words.every((word) => searchable.includes(word));
  }).sort((left, right) => left.name.localeCompare(right.name) || left.slug.localeCompare(right.slug));
  const pageCount = Math.max(1, Math.ceil(matches.length / pageSize));
  const page = Math.max(1, Math.min(pageCount, Number.parseInt(params.get('page') ?? '', 10) || 1));
  const first = (page - 1) * pageSize;
  const rows = matches.slice(first, first + pageSize);

  function search(value: string) {
    setParams(value ? { q: value } : {}, { replace: true, state });
  }

  function goToPage(next: number) {
    const updated = new URLSearchParams(params);
    if (next === 1) updated.delete('page');
    else updated.set('page', String(next));
    setParams(updated, { state });
  }

  const onlyWorkspace = organizations.length === 1 ? organizations[0] : undefined;
  if (!platform_admin && onlyWorkspace && onlyWorkspace.role !== 'student') {
    return <Navigate to={`/organization/${onlyWorkspace.slug}`} replace />;
  }

  return <div className="max-w-4xl space-y-7">
    <header>
      <h1 className="editorial">Switch workspace</h1>
      <p className="mt-2 text-sm text-text-secondary">Find an organization you belong to and open its workspace.</p>
    </header>

    {platform_admin && <Link to="/platform/overview" className="workspace-row flex min-h-14 items-center gap-3 rounded-lg border border-border px-4 py-3 font-semibold">
      <Shield size={20} className="shrink-0" aria-hidden="true" />
      <span className="min-w-0 flex-1">Platform administration</span>
      <ChevronRight size={18} aria-hidden="true" />
    </Link>}

    <section className="section-rule space-y-4" aria-labelledby="workspace-directory-title">
      <h2 id="workspace-directory-title" className="text-xl font-semibold">Your organizations</h2>
      <div role="search" className="flex flex-wrap items-end gap-2">
        <label className="relative min-w-[12rem] flex-1 text-sm font-medium sm:max-w-lg">
          Search by organization name or slug
          <Search size={17} className="pointer-events-none absolute bottom-[14px] left-3 text-text-secondary" aria-hidden="true" />
          <input ref={searchField} type="search" className={`${fieldClass} ps-10!`} value={query} onChange={(event) => search(event.target.value)} />
        </label>
        {query && <button type="button" className="secondary-action" onClick={() => {
          search('');
          searchField.current?.focus();
        }}>Clear search</button>}
      </div>
      {rows.length ? <>
        <p className="text-sm text-text-secondary" role="status">
          Showing {first + 1}–{first + rows.length} of {matches.length} {matches.length === 1 ? 'organization' : 'organizations'}
        </p>
        <ul className="divide-y divide-border border-y border-border">
          {rows.map((organization) => {
            const student = organization.role === 'student';
            const destination = `/${student ? 'student' : 'organization'}/${organization.slug}`;
            const current = Boolean(matchPath({ path: destination, end: false }, source));
            const Icon = student ? GraduationCap : Building2;
            return <li key={organization.id}>
              <Link to={destination} className="workspace-row flex items-center gap-3 rounded-md px-3 py-4" aria-current={current ? 'location' : undefined}>
                <Icon size={19} className="shrink-0 text-text-secondary" aria-hidden="true" />
                <span className="min-w-0 flex-1 [overflow-wrap:anywhere]">
                  <span className="block font-semibold">{organization.name}</span>
                  <span className="block text-sm text-text-secondary">{organization.slug}</span>
                  <span className="text-sm capitalize text-text-secondary">{organization.role}{current ? ' · Current workspace' : ''}</span>
                </span>
                <ChevronRight size={18} className="shrink-0" aria-hidden="true" />
              </Link>
            </li>;
          })}
        </ul>
        {pageCount > 1 && <nav aria-label="Organization results pages" className="flex flex-wrap items-center gap-3">
          <button type="button" className="secondary-action" disabled={page === 1} onClick={() => goToPage(page - 1)}>Previous</button>
          <span className="text-sm text-text-secondary">Page {page} of {pageCount}</span>
          <button type="button" className="secondary-action" disabled={page === pageCount} onClick={() => goToPage(page + 1)}>Next</button>
        </nav>}
      </> : <p className="text-sm text-text-secondary" role="status">
        {words.length ? 'No organizations match your search.' : 'You don’t belong to any organizations yet.'}
      </p>}
      {!organizations.some(({ role }) => role === 'student') && <Link to="/student" className="text-link text-sm">Student portal</Link>}
    </section>
  </div>;
}
