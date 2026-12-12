import {
  Building2, ClipboardList, CreditCard, FileText, FolderOpen, GraduationCap, History, LayoutGrid,
  Shield, Users, Wallet, type LucideIcon,
} from 'lucide-react';
import { NavLink, useLocation, useNavigate } from 'react-router-dom';
import { fieldClass, type Access, type Workspace } from '../../services/workspace';

type NavigationLink = { to: string; label: string; icon: LucideIcon; end?: boolean; related?: string[] };
const platformLinks: NavigationLink[] = [
  { to: '/platform/overview', label: 'Overview', icon: LayoutGrid },
  { to: '/platform', label: 'Organizations', icon: Building2, end: true },
  { to: '/platform/accounts', label: 'Accounts', icon: Users },
  { to: '/platform/billing', label: 'Billing', icon: Wallet },
  { to: '/platform/plans', label: 'Plans and pricing', icon: CreditCard },
  { to: '/platform/usage', label: 'Usage', icon: ClipboardList },
  { to: '/platform/operations', label: 'Operations', icon: Shield },
];

function organizationLinks(org: Workspace): NavigationLink[] {
  const base = `/organization/${org.slug}`;
  const roster = org.can_manage_members || org.role === 'coordinator';
  return [
    { to: base, label: 'Overview', icon: LayoutGrid, end: true },
    ...(roster ? [{ to: `${base}/students`, label: 'Students and cohorts', icon: GraduationCap,
      related: [`${base}/cohorts`, `${base}/imports`] }] : []),
    { to: `${base}/campaigns`, label: 'Interview programs', icon: ClipboardList },
    ...(org.role !== 'viewer' ? [{ to: `${base}/reports`, label: 'Results and reports', icon: FileText }] : []),
    ...(org.can_manage_members ? [
      { to: `${base}/billing`, label: 'Billing and usage', icon: Wallet },
      { to: `${base}/team`, label: 'Team and settings', icon: Users, related: [`${base}/settings`] },
    ] : []),
  ];
}

function studentLinks(org?: Workspace): NavigationLink[] {
  const base = org ? `/student/${org.slug}` : '/student';
  return [
    { to: base, label: 'Overview', icon: LayoutGrid, end: true },
    { to: `${base}/upcoming`, label: 'Upcoming interviews', icon: ClipboardList },
    { to: `${base}/reports`, label: 'Reports and feedback', icon: FileText },
    { to: org ? `${base}/history` : '/sessions', label: 'Interview history', icon: History, related: ['/sessions'] },
    { to: `${base}/profile`, label: 'Resume & profile', icon: FolderOpen },
  ];
}

export default function WorkspaceSidebar({ access, onNavigate }: { access?: Access; onNavigate?: () => void }) {
  const { pathname } = useLocation();
  const navigate = useNavigate();
  const [, area, slug] = pathname.split('/');
  const staff = access?.organizations.filter((org) => org.role !== 'student') ?? [];
  const students = access?.organizations.filter((org) => org.role === 'student') ?? [];
  const organization = staff.find((org) => org.slug === slug);
  const student = students.find((org) => org.slug === slug) ?? students[0];
  const studentBase = student ? `/student/${student.slug}` : '/student';
  const platform = area === 'platform' && access?.platform_admin;
  const current = platform ? '/platform/overview' : area === 'organization' && organization
    ? `/organization/${organization.slug}` : studentBase;
  const links = platform ? platformLinks : area === 'organization' && organization
    ? organizationLinks(organization) : studentLinks(student);
  const destinations = [
    ...(access?.platform_admin ? [{ to: '/platform/overview', label: 'Platform administration' }] : []),
    ...staff.map((org) => ({ to: `/organization/${org.slug}`, label: org.name })),
    ...students.map((org) => ({ to: `/student/${org.slug}`, label: `${org.name} · Student` })),
    ...(!students.length && (!staff.length && !access?.platform_admin || area === 'student' || area === 'sessions')
      ? [{ to: '/student', label: 'Student portal' }] : []),
  ];
  return <nav aria-label="Portal navigation" className="space-y-4 px-3 pb-6 pt-4">
    {destinations.length > 1 ? <label className="block text-sm font-medium">Switch organization or portal
      <select className={`${fieldClass} mt-1`} value={current} onChange={(event) => {
        navigate(event.target.value);
        onNavigate?.();
      }}>
        {destinations.map(({ to, label }) => <option key={to} value={to}>{label}</option>)}
      </select>
    </label> : <p className="px-3 text-sm font-semibold">{destinations[0]?.label}</p>}
    <ul className="space-y-1">
      {links.map(({ to, label, icon: Icon, end, related }) => <li key={to}>
        <NavLink to={to} end={end} onClick={onNavigate} className={({ isActive }) =>
          `flex min-h-10 items-center gap-3 rounded-md px-3 py-2 text-sm no-underline ${isActive || related?.some((path) => pathname === path || pathname.startsWith(path + '/'))
            ? 'bg-neutral-900 font-semibold !text-white' : 'text-text-secondary hover:bg-neutral-100'}`}>
          <Icon size={17} strokeWidth={1.8} aria-hidden="true" className="shrink-0" />{label}
        </NavLink>
      </li>)}
    </ul>
  </nav>;
}
