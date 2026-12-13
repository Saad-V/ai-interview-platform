import { ArrowLeft, Building2, ChevronLeft, ChevronRight, GraduationCap, Search, Shield, X, type LucideIcon } from 'lucide-react';
import { useRef } from 'react';
import { Link, matchPath, Navigate, useLocation, useSearchParams } from 'react-router-dom';
import { fieldClass, usesWorkspaceSidebar, useWorkspaceContext } from '../../services/workspace';
import './workspace-directory.css';

const pageSize = 20;

export default function WorkspaceDirectory() {
  const { organizations, platform_admin } = useWorkspaceContext();
  const { state } = useLocation();
  const from = typeof state?.from === 'string' ? state.from : '';
  const fromPath = from.split(/[?#]/, 1)[0];
  const source = usesWorkspaceSidebar(fromPath) && !matchPath('/workspaces/*', fromPath) ? from : '';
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
  const hasStudentWorkspace = organizations.some(({ role }) => role === 'student');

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

  return <div className="workspace-directory">
    <header className="workspace-directory-heading">
      <Link to={source || '/workspaces'} className="workspace-directory-back">
        <ArrowLeft size={17} aria-hidden="true" /> Back to workspace
      </Link>
      <h1 className="editorial">Switch workspace</h1>
    </header>

    <div className="workspace-directory-grid">
      <section className="workspace-directory-organizations" aria-labelledby="workspace-directory-title">
        <h2 id="workspace-directory-title">Your organizations</h2>
        {Boolean(organizations.length || query) && <div role="search" className="workspace-directory-search">
          <label htmlFor="workspace-search">Search by name or slug</label>
          <div className="workspace-directory-input">
            <Search size={18} aria-hidden="true" />
            <input id="workspace-search" ref={searchField} type="search" className={fieldClass} value={query}
              onChange={(event) => search(event.target.value)} />
            {query && <button type="button" className="icon-control" aria-label="Clear search" onClick={() => {
              search('');
              searchField.current?.focus();
            }}><X size={18} aria-hidden="true" /></button>}
          </div>
        </div>}

        {rows.length > 0 && <ul className="workspace-directory-list" aria-label="Organization workspaces">
          {rows.map((organization) => {
            const student = organization.role === 'student';
            const destination = `/${student ? 'student' : 'organization'}/${organization.slug}`;
            return <li key={organization.id}>
              <Destination to={destination} icon={student ? GraduationCap : Building2} label={organization.name}
                slug={organization.slug} roleName={organization.role}
                current={Boolean(source && matchPath({ path: destination, end: false }, fromPath))} />
            </li>;
          })}
        </ul>}

        <div className={rows.length && !words.length && pageCount === 1 ? 'sr-only' : 'workspace-directory-results'} role="status">
          {rows.length ? (pageCount > 1 ? `${first + 1}–${first + rows.length} of ${matches.length} organizations`
            : `${matches.length} ${matches.length === 1 ? 'organization' : 'organizations'} found`)
            : words.length ? 'No organizations match your search.' : 'You don’t belong to any organizations yet.'}
        </div>

        {pageCount > 1 && <nav aria-label="Organization results pages" className="workspace-directory-pagination">
          <button type="button" className="secondary-action" disabled={page === 1} onClick={() => goToPage(page - 1)}>
            <ChevronLeft size={16} aria-hidden="true" /> Previous
          </button>
          <span>Page {page} of {pageCount}</span>
          <button type="button" className="secondary-action" disabled={page === pageCount} onClick={() => goToPage(page + 1)}>
            Next <ChevronRight size={16} aria-hidden="true" />
          </button>
        </nav>}
      </section>

      {(platform_admin || !hasStudentWorkspace) && <nav className="workspace-directory-portals" aria-labelledby="workspace-portal-title">
        <h2 id="workspace-portal-title">Portals</h2>
        <ul className="workspace-directory-list">
          {platform_admin && <li><Destination to="/platform/overview" icon={Shield} label="Platform administration"
            current={Boolean(source && matchPath('/platform/*', fromPath))} /></li>}
          {!hasStudentWorkspace && <li><Destination to="/student" icon={GraduationCap} label="Student portal"
            current={Boolean(source && matchPath('/student/*', fromPath))} /></li>}
        </ul>
      </nav>}
    </div>
  </div>;
}

function Destination({ to, icon: Icon, label, slug, roleName, current }: {
  to: string; icon: LucideIcon; label: string; slug?: string; roleName?: string; current: boolean;
}) {
  return <Link to={to} className="workspace-destination" aria-current={current ? 'location' : undefined}>
    <Icon className="workspace-destination-icon" size={19} aria-hidden="true" />
    <span className="workspace-destination-name">
      <span>{label}</span>
      {slug && <span className="workspace-destination-slug">{slug}</span>}
    </span>
    {(roleName || current) && <span className="workspace-destination-meta">
      {roleName && <span className="capitalize">{roleName}</span>}
      {current && <span className="workspace-destination-current">Current</span>}
    </span>}
    <ChevronRight className="workspace-destination-arrow" size={18} aria-hidden="true" />
  </Link>;
}
