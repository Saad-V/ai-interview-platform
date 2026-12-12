import { Link, useLocation } from 'react-router-dom';
import { useAuth } from '../hooks/useAuth';
import { usesWorkspaceSidebar } from '../services/workspace';
import ThemeToggle from './ThemeToggle';

export default function Navbar({ hidden = false }: { hidden?: boolean }) {
  const { user, isLoading, logout } = useAuth();
  const { pathname } = useLocation();
  const workspace = usesWorkspaceSidebar(pathname);

  return (
    <nav hidden={hidden} aria-label="Global navigation" className="global-nav">
      {!workspace && <a href="#page-content" className="skip-link">Skip to content</a>}
      <div className={`global-nav-inner${workspace ? ' global-nav-workspace' : ''}`}>
        <Link to="/" className="brand-link" aria-label="AiiN home">
          AiiN
        </Link>
        <div className="flex min-w-0 items-center gap-2 sm:gap-4">
          <ThemeToggle />
          {!isLoading && (user ? (
            <>
              {!workspace && <>
                <Link className="nav-action" to="/workspaces">Open portal</Link>
                <Link className="nav-action" to="/sessions">History</Link>
              </>}
              <span className="hidden max-w-52 truncate text-sm text-text-secondary sm:inline" title={user.email}>
                {user.email}
              </span>
              <button className="nav-action" onClick={logout} type="button">Sign out</button>
            </>
          ) : (
            <>
              <Link className="nav-action" to="/login">Sign in</Link>
              <Link className="primary-action nav-primary" to="/register">Get started</Link>
            </>
          ))}
        </div>
      </div>
    </nav>
  );
}
