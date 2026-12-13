import { useEffect, useId, useRef, useState, type ReactNode } from 'react';
import { Link, NavLink, useLocation } from 'react-router-dom';
import { ArrowUpRight, AudioLines, ChevronDown, History, LayoutGrid, LogOut, Menu, UserRound } from 'lucide-react';
import { useAuth } from '../hooks/useAuth';
import { usesWorkspaceSidebar } from '../services/workspace';
import ThemeToggle from './ThemeToggle';
import './navbar.css';

function NavDisclosure({ className, trigger, label, children }: {
  className?: string;
  trigger: ReactNode;
  label: string;
  children: ReactNode;
}) {
  const disclosure = useRef<HTMLDivElement>(null);
  const button = useRef<HTMLButtonElement>(null);
  const panelId = useId();
  const [open, setOpen] = useState(false);

  function closeAndFocus() {
    setOpen(false);
    button.current?.focus();
  }

  useEffect(() => {
    if (!open) return;
    function closeOutside(event: Event) {
      if (event.target instanceof Node && !disclosure.current?.contains(event.target)) {
        setOpen(false);
      }
    }
    document.addEventListener('pointerdown', closeOutside);
    document.addEventListener('focusin', closeOutside);
    return () => {
      document.removeEventListener('pointerdown', closeOutside);
      document.removeEventListener('focusin', closeOutside);
    };
  }, [open]);

  return (
    <div ref={disclosure} className={`nav-disclosure ${className ?? ''}`} onKeyDown={(event) => {
      if (event.key !== 'Escape' || !open) return;
      event.preventDefault();
      closeAndFocus();
    }}>
      <button ref={button} type="button" className="nav-disclosure-toggle" aria-label={label}
        aria-expanded={open} aria-controls={panelId} onClick={() => setOpen((previous) => !previous)}>{trigger}</button>
      <div id={panelId} hidden={!open} className="nav-disclosure-panel" onClick={(event) => {
        if (event.target instanceof Element && event.target.closest('a, button')) closeAndFocus();
      }}>
        {children}
      </div>
    </div>
  );
}

export default function Navbar({ hidden = false }: { hidden?: boolean }) {
  const { user, isLoading, logout } = useAuth();
  const { pathname, key } = useLocation();
  const workspace = usesWorkspaceSidebar(pathname);
  const home = pathname === '/';

  return (
    <nav hidden={hidden} aria-label="Global navigation" className={`global-nav${home ? ' home-nav' : ''}`}>
      {!workspace && <a href="#page-content" className="skip-link">Skip to content</a>}
      <div className={`global-nav-inner${workspace ? ' global-nav-workspace' : ''}`}>
        <NavLink end to="/" className="brand-link" aria-label="AiiN home">
          <AudioLines size={22} strokeWidth={2.25} aria-hidden="true" />
          AiiN
        </NavLink>
        {home && <div className="nav-home-links">
          <a className="nav-action" href="#how-it-works">How it works</a>
          <a className="nav-action" href="#faq">FAQ</a>
        </div>}
        <div className="nav-utilities">
          {!isLoading && !user && pathname !== '/login' &&
            <Link className="nav-action nav-sign-in" to="/login">Sign in</Link>}
          {!isLoading && user && !workspace &&
            <Link className="nav-action nav-portal-link" to="/workspaces">Open portal <ArrowUpRight size={16} aria-hidden="true" /></Link>}
          <ThemeToggle />
          {home && <NavDisclosure key={`sections-${key}`} className="nav-mobile-sections" label="Home navigation"
            trigger={<Menu size={20} aria-hidden="true" />}>
            <a className="nav-disclosure-action" href="#how-it-works">How it works</a>
            <a className="nav-disclosure-action" href="#faq">FAQ</a>
            {!isLoading && !user && <Link className="nav-disclosure-action nav-mobile-sign-in" to="/login">Sign in</Link>}
          </NavDisclosure>}
          {!isLoading && (user ? (
            <NavDisclosure key={`account-${key}`} label="Account"
              trigger={<><UserRound size={18} aria-hidden="true" /><span>Account</span><ChevronDown size={15} aria-hidden="true" /></>}>
              <p className="nav-account-email">{user.email}</p>
              {!workspace && <Link className="nav-disclosure-action nav-mobile-portal" to="/workspaces">
                <LayoutGrid size={17} aria-hidden="true" /> Open portal
              </Link>}
              {workspace && <NavLink end className="nav-disclosure-action" to="/workspaces/switch">
                <LayoutGrid size={17} aria-hidden="true" /> Switch workspace
              </NavLink>}
              <NavLink className="nav-disclosure-action" to="/sessions">
                <History size={17} aria-hidden="true" /> Interview history
              </NavLink>
              <div className="nav-account-footer">
                <button className="nav-disclosure-action" onClick={logout} type="button">
                  <LogOut size={17} aria-hidden="true" /> Sign out
                </button>
              </div>
            </NavDisclosure>
          ) : pathname !== '/register' && (
            <Link className="nav-action nav-organization" to="/register">For organizations</Link>
          ))}
        </div>
      </div>
    </nav>
  );
}
