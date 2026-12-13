import {
  ArrowLeftRight, Building2, ClipboardList, CreditCard, FileText, FolderOpen, GraduationCap, History, LayoutGrid,
  Shield, Users, Wallet, type LucideIcon,
} from 'lucide-react';
import { Link, matchPath, useLocation } from 'react-router-dom';
import { type Access, type Workspace } from '../../services/workspace';
import OrganizationSetupChecklist from './OrganizationSetupChecklist';

type NavigationLink = { to: string; label: string; icon: LucideIcon; end?: boolean; related?: string[] };
const platformGroups: NavigationLink[][] = [
  [
    { to: '/platform/overview', label: 'Overview', icon: LayoutGrid },
    { to: '/platform', label: 'Organizations', icon: Building2, end: true },
    { to: '/platform/accounts', label: 'Accounts', icon: Users },
    { to: '/platform/students', label: 'Students', icon: GraduationCap },
  ],
  [
    { to: '/platform/billing', label: 'Billing', icon: Wallet },
    { to: '/platform/plans', label: 'Plans and pricing', icon: CreditCard },
    { to: '/platform/usage', label: 'Usage', icon: ClipboardList },
  ],
  [{ to: '/platform/operations', label: 'Operations', icon: Shield }],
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

export default function WorkspaceSidebar({ access, onNavigate, checklistDismissed, onChecklistDismissedChange }: {
  access?: Access; onNavigate?: () => void; checklistDismissed: boolean; onChecklistDismissedChange: (dismissed: boolean) => void;
}) {
  const { pathname, search, hash } = useLocation();
  if (!access) return null;

  const [, area, slug] = pathname.split('/');
  const staff = access.organizations.filter((org) => org.role !== 'student');
  const students = access.organizations.filter((org) => org.role === 'student');
  const organization = staff.find((org) => org.slug === slug);
  const student = students.find((org) => org.slug === slug) ?? students[0];
  const platform = area === 'platform' && access.platform_admin;
  const canSwitch = access.platform_admin || access.organizations.length > 1;
  const context = platform ? 'Platform administration'
    : area === 'organization' && organization ? organization.name : student?.name ?? 'Student portal';
  const groups = platform ? platformGroups : [area === 'organization' && organization ? organizationLinks(organization) : studentLinks(student)];
  return <nav aria-label="Portal navigation" className="workspace-sidebar">
    {canSwitch ? <Link className="workspace-context workspace-context-switch" to="/workspaces/switch"
      state={{ from: pathname + search + hash }} onClick={onNavigate}>
      <span className="workspace-context-name">{context}</span>
      <span className="workspace-context-action">Switch workspace</span>
      <ArrowLeftRight size={17} aria-hidden="true" />
    </Link> : <p className="workspace-context workspace-context-name">{context}</p>}
    {groups.map((links) => <ul className="workspace-sidebar-group" key={links[0].to}>
      {links.map(({ to, label, icon: Icon, end, related }) => {
        const active = matchPath({ path: to, end: end ?? false }, pathname)
          || related?.some((path) => matchPath({ path, end: false }, pathname));
        return <li key={to}>
          <Link to={to} onClick={onNavigate} aria-current={active ? pathname === to ? 'page' : 'location' : undefined}
            className="workspace-sidebar-link">
            <Icon size={18} strokeWidth={1.8} aria-hidden="true" className="shrink-0" />{label}
          </Link>
        </li>;
      })}
    </ul>)}
    {area === 'organization' && organization && <OrganizationSetupChecklist key={`${access.user_id}:${organization.id}`}
      org={organization} userId={access.user_id} dismissed={checklistDismissed} onDismissedChange={onChecklistDismissedChange} onNavigate={onNavigate} />}
  </nav>;
}
