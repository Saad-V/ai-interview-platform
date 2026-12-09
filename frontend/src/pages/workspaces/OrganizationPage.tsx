import { useState, type FormEvent } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { Link, useParams } from 'react-router-dom';
import api from '../../services/api';
import { ActionError, Metrics } from './WorkspaceLayout';
import { buttonClass, fieldClass, useWorkspaceContext, type Role, type Workspace } from '../../services/workspace';

type Stats = { total_students: number; active_students: number; interviews: number; completed_interviews: number };
type Member = { user_id: string; role: Role; active: boolean; student_number: string | null; department: string | null; display_name: string | null };
type Grant = { id: string; expires_at: string; resume_id: string };

const roles: { value: Role; label: string }[] = [
  { value: 'administrator', label: 'Administrator' }, { value: 'coordinator', label: 'Placement coordinator' },
  { value: 'interviewer', label: 'Interviewer' }, { value: 'viewer', label: 'Read-only viewer' }, { value: 'student', label: 'Student' },
];

export default function OrganizationPage() {
  const { slug } = useParams();
  const access = useWorkspaceContext();
  const org = access.organizations.find((item) => item.slug === slug && item.role !== 'student');
  if (!org) return <h1 className="editorial text-4xl">Organization workspace unavailable</h1>;
  return <OrganizationWorkspace key={`${access.user_id}:${org.id}`} org={org} userId={access.user_id} />;
}

function OrganizationWorkspace({ org, userId }: { org: Workspace; userId: string }) {
  const client = useQueryClient();
  const [editing, setEditing] = useState<Member | null>(null);
  const [grant, setGrant] = useState<Grant | null>(null);
  const endpoint = `/organizations/${org.id}`;
  const statsKey = ['organization-dashboard', userId, org.id];
  const membersKey = ['organization-members', userId, org.id];
  const canReadRoster = org.can_manage_members || org.role === 'coordinator';
  const stats = useQuery({
    queryKey: statsKey,
    queryFn: async ({ signal }) => (await api.get<Stats>(`${endpoint}/dashboard`, { signal })).data,
  });
  const members = useQuery({
    queryKey: membersKey, enabled: canReadRoster,
    queryFn: async ({ signal }) => (await api.get<Member[]>(`${endpoint}/members`, { signal })).data,
  });
  const save = useMutation({
    mutationFn: async ({ member, fields }: { member: Member | null; fields: Record<string, unknown> }) => {
      if (member) await api.patch(`${endpoint}/members/${member.user_id}`, fields);
      else await api.post(`${endpoint}/members`, fields);
    },
    onSuccess: async () => {
      setEditing(null);
      await client.invalidateQueries({ queryKey: membersKey });
      await client.invalidateQueries({ queryKey: statsKey });
    },
  });
  const approve = useMutation({
    mutationFn: async (data: FormData) => {
      const resume = encodeURIComponent(String(data.get('resume')).trim());
      return (await api.post<Grant>(`${endpoint}/resumes/${resume}/support-grants`, {
        administrator_user_id: String(data.get('administrator')).trim(),
        purpose: data.get('purpose'),
        duration_minutes: Number(data.get('duration')),
      })).data;
    },
    onSuccess: setGrant,
  });
  const revoke = useMutation({
    mutationFn: async ({ resume, id }: { resume: string; id: string }) => {
      await api.delete(`${endpoint}/resumes/${encodeURIComponent(resume)}/support-grants/${encodeURIComponent(id)}`);
    },
    onSuccess: (_, revoked) => {
      if (grant?.id === revoked.id) setGrant(null);
    },
  });

  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = event.currentTarget;
    const data = new FormData(form);
    const role = data.get('role') ?? editing?.role;
    const fields: Record<string, unknown> = {
      role, student_number: String(data.get('student_number') ?? '').trim() || null,
      department: String(data.get('department') ?? '').trim() || null,
    };
    if (editing) fields.active = data.has('active');
    else fields.user_id = String(data.get('account')).trim();
    save.mutate({ member: editing, fields }, { onSuccess: () => form.reset() });
  }

  return (
    <div className="space-y-8">
      <header>
        <h1 className="editorial text-4xl">{org.name}</h1>
        <p className="mt-2 text-sm capitalize text-text-secondary">{org.role}</p>
      </header>
      <nav className="flex flex-wrap gap-4" aria-label="Organization operations">
        <Link className="text-link" to={`/organization/${org.slug}/campaigns`}>Campaigns</Link>
        {canReadRoster && <Link className="text-link" to={`/organization/${org.slug}/imports`}>Resume ingestion</Link>}
        {org.can_manage_members && <Link className="text-link" to={`/organization/${org.slug}/billing`}>Billing and usage</Link>}
      </nav>
      {stats.isPending && <p role="status">Loading dashboard…</p>}
      <ActionError error={stats.error} />
      {stats.data && <Metrics values={{
        Students: stats.data.total_students, 'Active students': stats.data.active_students,
        Interviews: stats.data.interviews, Completed: stats.data.completed_interviews,
      }} />}
      {canReadRoster && <section className="card overflow-hidden">
        <h2 className="px-6 pt-6 text-xl font-semibold">{org.role === 'coordinator' ? 'Student roster' : 'Members'}</h2>
        <div className="px-6"><ActionError error={members.error} /></div>
        {members.data?.length === 0 && <p className="p-6 text-text-secondary">No members to display.</p>}
        <ul className="divide-y divide-border px-6">
          {members.data?.map((member) => (
            <li className="flex flex-wrap justify-between gap-2 py-4" key={member.user_id}>
              <div>
                <p className="break-all">{member.display_name || member.student_number || member.user_id}</p>
                <p className="text-sm text-text-secondary">
                  {member.role} · {member.active ? 'Active' : 'Inactive'}{member.department ? ` · ${member.department}` : ''}
                </p>
              </div>
              {org.can_manage_members && member.role !== 'owner' && (member.role !== 'administrator' || org.role === 'owner') &&
                <button type="button" className="text-link text-sm" onClick={() => setEditing(member)}>Edit member</button>}
            </li>
          ))}
        </ul>
      </section>}
      {org.can_manage_members && <form className="card grid gap-4 p-6 sm:grid-cols-2" key={editing?.user_id ?? 'new'} onSubmit={submit}>
        <h2 className="text-xl font-semibold sm:col-span-2">{editing ? 'Edit membership' : 'Add a member'}</h2>
        {!editing && <label>Account ID<input className={fieldClass} name="account" required /></label>}
        {editing?.role === 'student' ? <p>Student</p> : <label>Role
          <select name="role" className={fieldClass} defaultValue={editing?.role ?? 'student'}>
            {roles.filter(({ value }) =>
              (org.role === 'owner' || value !== 'administrator') && (!editing || value !== 'student')
            ).map(({ value, label }) => <option value={value} key={value}>{label}</option>)}
          </select>
        </label>}
        {(!editing || editing.role === 'student') && <>
          <label>Student number (students only)<input className={fieldClass} name="student_number" maxLength={80} defaultValue={editing?.student_number ?? ''} /></label>
          <label>Department (students only)<input className={fieldClass} name="department" maxLength={120} defaultValue={editing?.department ?? ''} /></label>
        </>}
        {editing && <label><input type="checkbox" name="active" defaultChecked={editing.active} /> Active</label>}
        <div className="flex items-center gap-4">
          <button className={buttonClass} disabled={save.isPending}>{save.isPending ? 'Saving…' : 'Save member'}</button>
          {editing && <button type="button" className="text-link text-sm" onClick={() => setEditing(null)}>Cancel</button>}
        </div>
        <ActionError error={save.error} />
      </form>}
      {org.role === 'owner' && <section className="card grid gap-6 p-6 md:grid-cols-2">
        <form className="space-y-3" onSubmit={(event) => {
          event.preventDefault();
          approve.mutate(new FormData(event.currentTarget));
        }}>
          <h2 className="text-xl font-semibold">Approve resume support access</h2>
          <label className="block">Resume ID<input className={fieldClass} name="resume" required /></label>
          <label className="block">Platform administrator account ID<input className={fieldClass} name="administrator" required /></label>
          <label className="block">Purpose<input className={fieldClass} name="purpose" minLength={8} maxLength={240} required /></label>
          <label className="block">Access duration in minutes<input className={fieldClass} name="duration" type="number" min={5} max={240} defaultValue={60} required /></label>
          <button className={buttonClass} disabled={approve.isPending}>Approve access</button>
          <ActionError error={approve.error} />
          {grant && <p className="break-all text-sm" role="status">Grant ID {grant.id} · Expires {new Date(grant.expires_at).toLocaleString()}</p>}
        </form>
        <form className="space-y-3" key={grant?.id ?? 'revoke'} onSubmit={(event) => {
          event.preventDefault();
          const fields = new FormData(event.currentTarget);
          revoke.mutate({ resume: String(fields.get('resume')).trim(), id: String(fields.get('grant')).trim() });
        }}>
          <h2 className="text-xl font-semibold">Revoke support access</h2>
          <label className="block">Resume ID<input className={fieldClass} name="resume" defaultValue={grant?.resume_id} required /></label>
          <label className="block">Grant ID<input className={fieldClass} name="grant" defaultValue={grant?.id} required /></label>
          <button className={buttonClass} disabled={revoke.isPending}>Revoke access</button>
          <ActionError error={revoke.error} />
          {revoke.isSuccess && <p role="status">Access revoked.</p>}
        </form>
      </section>}
    </div>
  );
}
