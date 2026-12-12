import { useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { Link, useParams } from 'react-router-dom';
import api from '../../services/api';
import { ActionError } from './WorkspaceLayout';
import OrganizationOperations from './OrganizationOperations';
import StudentRoster from './StudentRoster';
import ResumeSupportPanel from './ResumeSupportPanel';
import { buttonClass, fieldClass, useWorkspaceContext, type Role, type Workspace } from '../../services/workspace';

type Section = 'overview' | 'students' | 'team' | 'settings' | 'reports';
type Stats = { total_students: number; active_students: number; interviews: number; completed_interviews: number };
type Member = { user_id: string; role: Role; active: boolean; email: string; display_name: string | null };
type TeamInvitation = { id: string; email: string; role: Role; state: string; delivery: string; expires_at: string };
type Team = { members: Member[]; invitations: TeamInvitation[]; email_configured: boolean };
type Progress = { roster: boolean; team: boolean; billing: boolean; program: boolean };

const roleLabels: Record<Role, string> = {
  owner: 'Owner', administrator: 'Administrator', coordinator: 'Placement coordinator',
  interviewer: 'Interviewer', viewer: 'Read-only viewer', student: 'Student',
};

export default function OrganizationPage({ section = 'overview' }: { section?: Section }) {
  const { slug } = useParams();
  const access = useWorkspaceContext();
  const org = access.organizations.find((item) => item.slug === slug && item.role !== 'student');
  const canReadRoster = org?.can_manage_members || org?.role === 'coordinator';
  if (!org || (section === 'students' && !canReadRoster) || (section === 'team' && !org.can_manage_members)
    || (section === 'settings' && org.role !== 'owner') || (section === 'reports' && org.role === 'viewer')) {
    return <h1 className="editorial text-4xl">Organization page unavailable</h1>;
  }
  const base = `/organization/${org.slug}`;
  return <div className="space-y-5" key={`${access.user_id}:${org.id}:${section}`}>
    {section !== 'overview' && <Link to={base} className="text-link text-sm">← {org.name}</Link>}
    <h1 className="editorial text-4xl sm:text-5xl">{section === 'overview' ? org.name
      : { students: 'Students and cohorts', team: 'Team and settings', settings: 'Organization settings', reports: 'Results and reports' }[section]}</h1>
    {section === 'students' && <nav className="flex flex-wrap gap-4 text-sm" aria-label="Student tools">
      <Link className="text-link" to={`${base}/cohorts`}>Cohorts</Link>
      <Link className="text-link" to={`${base}/imports`}>Import students</Link>
    </nav>}
    {section === 'team' && org.role === 'owner' && <Link className="text-link text-sm" to={`${base}/settings`}>Organization settings</Link>}
    {section === 'settings' && <Link className="text-link text-sm" to={`${base}/team`}>Team members</Link>}
    {section === 'overview' && <Overview org={org} userId={access.user_id} />}
    {section === 'students' && <StudentRoster org={org} userId={access.user_id} />}
    {section === 'team' && <TeamPanel org={org} userId={access.user_id} />}
    {section === 'settings' && <Settings org={org} userId={access.user_id} />}
    {section === 'reports' && <Reports org={org} userId={access.user_id} />}
  </div>;
}

function Overview({ org, userId }: { org: Workspace; userId: string }) {
  const base = `/organization/${org.slug}`;
  const endpoint = `/organizations/${org.id}`;
  const progress = useQuery({
    queryKey: ['organization-onboarding', userId, org.id],
    queryFn: async ({ signal }) => (await api.get<Progress>(`${endpoint}/onboarding`, { signal })).data,
  });
  const dashboard = useQuery({
    queryKey: ['organization-dashboard', userId, org.id],
    queryFn: async ({ signal }) => (await api.get<Stats>(`${endpoint}/dashboard`, { signal })).data,
  });
  const tasks = [
    { label: 'Organization registered', complete: true },
    { label: 'Add students to the roster', complete: progress.data?.roster, to: org.can_manage_members || org.role === 'coordinator' ? 'students' : undefined },
    { label: 'Invite organization staff', complete: progress.data?.team, to: org.can_manage_members ? 'team' : undefined },
    { label: 'Configure billing', complete: progress.data?.billing, to: org.can_manage_members ? 'billing' : undefined },
    { label: 'Create your first interview program', complete: progress.data?.program, to: org.role !== 'viewer' ? 'campaigns' : undefined },
  ];
  return <>
    <ActionError error={dashboard.error} />
    <OrganizationOperations org={org} userId={userId} totalStudents={dashboard.data?.total_students} />
    {progress.data && tasks.some((task) => !task.complete && task.to) && <details className="card space-y-4 p-5 sm:p-6">
      <summary className="cursor-pointer text-lg font-semibold">Organization setup checklist</summary>
      <ActionError error={progress.error} />
      {progress.isPending && <p role="status" className="text-sm">Loading setup progress…</p>}
      {progress.data && <ul className="divide-y divide-border">
        {tasks.map(({ label, complete, to }) => <li key={label} className="flex flex-wrap items-center justify-between gap-2 py-3">
          {to ? <Link className="text-link font-medium" to={`${base}/${to}`}>{label}</Link> : <span>{label}</span>}
          <span className="text-sm text-text-secondary">{complete ? 'Complete' : 'To do'}</span>
        </li>)}
      </ul>}
    </details>}
  </>;
}

function TeamPanel({ org, userId }: { org: Workspace; userId: string }) {
  const [editing, setEditing] = useState<Member>();
  const client = useQueryClient();
  const endpoint = `/organizations/${org.id}`;
  const key = ['organization-team', userId, org.id];
  const team = useQuery({ queryKey: key, queryFn: async ({ signal }) => (await api.get<Team>(`${endpoint}/team`, { signal })).data });
  const action = useMutation({
    mutationFn: ({ path, data, edit }: { path: string; data?: unknown; edit?: boolean }) =>
      api.request({ url: endpoint + path, data, method: edit ? 'patch' : 'post' }),
    onSuccess: async () => {
      setEditing(undefined);
      await Promise.all([client.invalidateQueries({ queryKey: key }),
        client.invalidateQueries({ queryKey: ['organization-onboarding', userId, org.id] })]);
    },
  });
  const choices = (['coordinator', 'interviewer', 'viewer', 'administrator'] as const)
    .filter((role) => role !== 'administrator' || org.role === 'owner');
  return <>
    <form key={editing?.user_id ?? 'invite'} className="card grid gap-4 p-5 sm:grid-cols-2" onSubmit={(event) => {
      event.preventDefault();
      const form = event.currentTarget;
      const values = new FormData(form);
      action.mutate(editing ? {
        path: `/members/${editing.user_id}`, data: { role: values.get('role'), active: values.has('active') }, edit: true,
      } : { path: '/team/invitations', data: { email: values.get('email'), role: values.get('role') } },
      { onSuccess: () => form.reset() });
    }}>
      <h2 className="text-xl font-semibold sm:col-span-2">{editing ? `Edit ${editing.email}` : 'Invite a staff member'}</h2>
      {!editing && <label>Email address<input className={fieldClass} type="email" name="email" required /></label>}
      <label>Role<select className={fieldClass} name="role" defaultValue={editing?.role ?? 'coordinator'}>
        {choices.map((role) => <option key={role} value={role}>{roleLabels[role]}</option>)}
      </select></label>
      {editing && <label className="flex items-center gap-2"><input name="active" type="checkbox" defaultChecked={editing.active} /> Active membership</label>}
      <div className="flex flex-wrap items-center gap-4 sm:col-span-2">
        <button className={buttonClass} disabled={action.isPending}>{editing ? 'Save role' : 'Send invitation'}</button>
        {editing && <button type="button" className="text-link" onClick={() => setEditing(undefined)}>Cancel</button>}
      </div>
      {team.data && !team.data.email_configured && <p className="text-sm text-text-secondary sm:col-span-2">Invitations are queued until email delivery is configured.</p>}
    </form>
    <ActionError error={team.error ?? action.error} />
    {team.isPending && <p role="status">Loading team…</p>}
    <section className="card p-5">
      <h2 className="text-xl font-semibold">Team members</h2>
      <ul className="divide-y divide-border">
        {team.data?.members.map((member) => <li key={member.user_id} className="flex flex-wrap items-center justify-between gap-3 py-3">
          <div className="min-w-0"><p className="break-words font-medium">{member.display_name || member.email}</p>
            <p className="break-words text-sm text-text-secondary">{roleLabels[member.role]} · {member.active ? 'Active' : 'Inactive'}</p></div>
          {member.role !== 'owner' && (org.role === 'owner' || member.role !== 'administrator')
            && <button className="text-link text-sm" type="button" disabled={action.isPending} onClick={() => setEditing(member)}>Edit role</button>}
        </li>)}
      </ul>
    </section>
    <section className="card p-5">
      <h2 className="text-xl font-semibold">Staff invitations</h2>
      {team.data?.invitations.length === 0 && <p className="mt-2 text-sm text-text-secondary">No staff invitations yet.</p>}
      <ul className="divide-y divide-border">
        {team.data?.invitations.map((invite) => <li key={invite.id} className="flex flex-wrap items-center justify-between gap-3 py-3">
          <div className="min-w-0"><p className="break-words font-medium">{invite.email}</p>
            <p className="text-sm text-text-secondary">{roleLabels[invite.role]} · <span className="capitalize">{invite.state}</span>
              {invite.state === 'pending' && ` · Email ${invite.delivery}`}</p></div>
          {['pending', 'expired'].includes(invite.state) && (org.role === 'owner' || invite.role !== 'administrator')
            && <div className="flex gap-3 text-sm">{(['resend', 'revoke'] as const).map((operation) => <button key={operation}
              type="button" className="text-link capitalize" disabled={action.isPending || (operation === 'resend' && invite.delivery === 'sending')}
              onClick={() => action.mutate({ path: `/team/invitations/${invite.id}/${operation}` })}>{operation}</button>)}</div>}
        </li>)}
      </ul>
    </section>
  </>;
}

function Settings({ org, userId }: { org: Workspace; userId: string }) {
  const client = useQueryClient();
  const update = useMutation({
    mutationFn: (fields: object) => api.put(`/organizations/${org.id}/settings`, fields),
    onSuccess: () => client.invalidateQueries({ queryKey: ['workspace-access', userId] }),
  });
  return <>
    <form className="card max-w-2xl space-y-4 p-5" onSubmit={(event) => {
      event.preventDefault();
      const data = new FormData(event.currentTarget);
      update.mutate({ name: data.get('name'), website: data.get('website') || null, institution_details: data.get('details') });
    }}>
      <label className="block">Organization name<input name="name" className={fieldClass} required maxLength={160} defaultValue={org.name} /></label>
      <label className="block">Website<input name="website" className={fieldClass} type="url" maxLength={500} defaultValue={org.website ?? ''} /></label>
      <label className="block">Institution details<textarea name="details" className={fieldClass} maxLength={2000} defaultValue={org.institution_details ?? ''} /></label>
      <ActionError error={update.error} />
      {update.isSuccess && <p role="status">Settings saved.</p>}
      <button className={buttonClass} disabled={update.isPending}>Save settings</button>
    </form>
    <ResumeSupportPanel organizationId={org.id} />
  </>;
}

function Reports({ org, userId }: { org: Workspace; userId: string }) {
  const programs = useQuery({
    queryKey: ['campaigns', userId, org.id],
    queryFn: async ({ signal }) => (await api.get<{ id: string; name: string }[]>(`/organizations/${org.id}/campaigns`, { signal })).data,
  });
  return <section className="card p-5">
    <h2 className="text-lg font-semibold">Reports by program</h2>
    <ActionError error={programs.error} />
    {programs.isPending && <p role="status">Loading programs…</p>}
    {programs.data?.length === 0 && <p className="mt-2 text-sm text-text-secondary">Reports will appear here after students complete an interview program.</p>}
    <ul className="divide-y divide-border">
      {programs.data?.map((program) => <li key={program.id} className="py-3">
        <Link className="text-link" to={`/organization/${org.slug}/campaigns/${program.id}?tab=outcomes`}>{program.name}</Link>
      </li>)}
    </ul>
  </section>;
}
