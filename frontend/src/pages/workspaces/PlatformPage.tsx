import { useState, type FormEvent } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { Link } from 'react-router-dom';
import api from '../../services/api';
import { ActionError, Metrics } from './WorkspaceLayout';
import { buttonClass, downloadDocument, fieldClass, useWorkspaceContext, type Organization } from '../../services/workspace';

type PlatformStats = {
  organizations: number;
  active_organizations: number;
  total_students: number;
  active_students: number;
  interviews: number;
  completed_interviews: number;
};

export default function PlatformPage() {
  const { user_id, platform_admin } = useWorkspaceContext();
  const client = useQueryClient();
  const queryKey = ['platform-organizations', user_id];
  const statisticsKey = ['platform-dashboard', user_id];
  const [editing, setEditing] = useState<Organization | null>(null);
  const organizations = useQuery({
    queryKey, enabled: platform_admin,
    queryFn: async ({ signal }) => (await api.get<Organization[]>('/platform/organizations', { signal })).data,
  });
  const stats = useQuery({
    queryKey: statisticsKey, enabled: platform_admin,
    queryFn: async ({ signal }) => (await api.get<PlatformStats>('/platform/dashboard', { signal })).data,
  });
  const save = useMutation({
    mutationFn: async ({ id, fields }: { id?: string; fields: Record<string, unknown> }) => {
      if (id) await api.patch(`/platform/organizations/${id}`, fields);
      else await api.post('/platform/organizations', fields);
    },
    onSuccess: async () => {
      setEditing(null);
      await client.invalidateQueries({ queryKey });
      await client.invalidateQueries({ queryKey: statisticsKey });
      await client.invalidateQueries({ queryKey: ['workspace-access', user_id] });
    },
  });
  const support = useMutation({
    mutationFn: (grant: string) => downloadDocument(`/platform/resume-support/${encodeURIComponent(grant)}`, 'support-resume'),
  });

  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = event.currentTarget;
    const data = new FormData(form);
    const fields = { name: data.get('name'), kind: data.get('kind') };
    if (editing) save.mutate({ id: editing.id, fields: {
      ...fields, active: data.has('active'), practice_enabled: data.has('practice_enabled'),
    } });
    else save.mutate({ fields: { ...fields, slug: data.get('slug'), owner_user_id: data.get('owner') } }, {
      onSuccess: () => form.reset(),
    });
  }

  if (!platform_admin) return <h1 className="editorial text-4xl">Platform access required</h1>;
  return (
    <div className="space-y-8">
      <h1 className="editorial text-4xl">Platform administration</h1>
      <Link className="text-link" to="/platform/billing">Commercial settings</Link>
      <ActionError error={stats.error} />
      {stats.data && <Metrics values={{
        Organizations: stats.data.organizations, 'Active organizations': stats.data.active_organizations,
        'Enrolled students': stats.data.total_students, 'Completed interviews': stats.data.completed_interviews,
      }} />}
      <section className="card p-6">
        <h2 className="text-xl font-semibold">Organizations</h2>
        {organizations.isPending && <p role="status">Loading organizations…</p>}
        <ActionError error={organizations.error} />
        {organizations.data?.length === 0 && <p className="mt-3 text-text-secondary">No organizations yet.</p>}
        <ul className="mt-3 divide-y divide-border">
          {organizations.data?.map((org) => (
            <li className="flex flex-wrap items-center justify-between gap-2 py-3" key={org.id}>
              <div>
                <p>{org.name}</p>
                <p className="text-sm text-text-secondary">{org.slug} · {org.active ? 'Active' : 'Suspended'}</p>
              </div>
              <button className="text-link text-sm" type="button" onClick={() => setEditing(org)}>Edit {org.name}</button>
            </li>
          ))}
        </ul>
      </section>
      <form className="card grid gap-4 p-6 sm:grid-cols-2" key={editing?.id ?? 'new'} onSubmit={submit}>
        <h2 className="text-xl font-semibold sm:col-span-2">{editing ? `Edit ${editing.name}` : 'Register an organization'}</h2>
        <label>Name<input className={fieldClass} name="name" defaultValue={editing?.name} maxLength={160} required /></label>
        <label>Organization type
          <select className={fieldClass} name="kind" defaultValue={editing?.kind ?? 'academic'}>
            <option value="academic">Academic institution</option><option value="company">Company</option>
            <option value="training">Training institution</option>
          </select>
        </label>
        {editing ? <>
          <label><input type="checkbox" name="active" defaultChecked={editing.active} /> Active</label>
          <label><input type="checkbox" name="practice_enabled" defaultChecked={editing.practice_enabled} /> Enable student practice</label>
        </> : <>
          <label>Workspace slug<input className={fieldClass} name="slug" pattern="[a-z0-9]+(-[a-z0-9]+)*" minLength={2} maxLength={80} required /></label>
          <label>Owner account ID<input className={fieldClass} name="owner" required /></label>
        </>}
        <div className="flex items-center gap-4">
          <button className={buttonClass} disabled={save.isPending}>{save.isPending ? 'Saving…' : 'Save organization'}</button>
          {editing && <button className="text-link text-sm" type="button" onClick={() => setEditing(null)}>Cancel</button>}
        </div>
        <ActionError error={save.error} />
      </form>
      <form className="card max-w-xl space-y-3 p-6" onSubmit={(event) => {
        event.preventDefault();
        support.mutate(String(new FormData(event.currentTarget).get('grant')).trim());
      }}>
        <h2 className="text-xl font-semibold">Approved resume support</h2>
        <label>Support grant ID<input className={fieldClass} name="grant" required /></label>
        <button className={buttonClass} disabled={support.isPending}>Download approved resume</button>
        <ActionError error={support.error} />
      </form>
    </div>
  );
}
