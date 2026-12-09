import { useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { Link, useParams } from 'react-router-dom';
import api from '../../services/api';
import { buttonClass, fieldClass, useWorkspaceContext, type Workspace } from '../../services/workspace';
import { ActionError } from './WorkspaceLayout';
import CampaignOutcomes from './CampaignOutcomes';

type Campaign = {
  id: string; name: string; company: string; role: string; criteria: string; difficulty: string;
  duration_minutes: number; max_attempts: number; status: 'draft' | 'active' | 'archived';
};
type Student = { id: string; name: string | null; number: string | null };
type Invitation = {
  id: string; student_id: string; delivery: string | null; revoked_at: string | null; expires_at: string;
  attempts: { attempt: number; status: string; match: { score_percent: number | null } }[];
};

export default function CampaignsPage() {
  const { slug } = useParams();
  const access = useWorkspaceContext();
  const organization = access.organizations.find((entry) => entry.slug === slug && entry.role !== 'student');
  if (!organization) return <h1 className="editorial text-4xl">Organization unavailable</h1>;
  return <Campaigns key={organization.id} organization={organization} userId={access.user_id} />;
}

function CampaignFields({ campaign }: { campaign?: Campaign }) {
  return <>
    <label>Campaign name<input className={fieldClass} required name="name" defaultValue={campaign?.name} maxLength={160} /></label>
    <label>Company<input className={fieldClass} name="company" defaultValue={campaign?.company} maxLength={160} /></label>
    <label>Job role<input className={fieldClass} required name="role" defaultValue={campaign?.role} maxLength={160} /></label>
    <label>Difficulty<select className={fieldClass} name="difficulty" defaultValue={campaign?.difficulty ?? 'MEDIUM'}>
      <option value="EASY">Easy</option><option value="MEDIUM">Medium</option><option value="HARD">Hard</option>
    </select></label>
    <label>Duration in minutes<input className={fieldClass} required name="duration_minutes" type="number" min={10} max={120} defaultValue={campaign?.duration_minutes ?? 30} /></label>
    <label>Attempts per student<input className={fieldClass} required name="max_attempts" type="number" min={1} max={10} defaultValue={campaign?.max_attempts ?? 1} /></label>
    <label className="sm:col-span-2">Assessment focus<textarea className={fieldClass} name="criteria" maxLength={4000} defaultValue={campaign?.criteria} /></label>
  </>;
}

function DescriptionFields() {
  return <>
    <label>Job description<input className={fieldClass} type="file" name="file" required accept=".pdf,.docx,.doc,.txt" /></label>
    <label>Required skills, comma-separated<input className={fieldClass} name="required_skills" maxLength={2000} /></label>
    <label>Preferred skills, comma-separated<input className={fieldClass} name="preferred_skills" maxLength={2000} /></label>
  </>;
}

function Campaigns({ organization, userId }: { organization: Workspace; userId: string }) {
  const client = useQueryClient();
  const [selectedId, setSelectedId] = useState<string>();
  const endpoint = `/organizations/${organization.id}`;
  const campaignKey = ['campaigns', userId, organization.id];
  const canManage = organization.role !== 'viewer';
  const campaigns = useQuery({
    queryKey: campaignKey,
    queryFn: async ({ signal }) => (await api.get<Campaign[]>(`${endpoint}/campaigns`, { signal })).data,
  });
  const students = useQuery({
    queryKey: ['campaign-students', userId, organization.id], enabled: canManage,
    queryFn: async ({ signal }) => (await api.get<Student[]>(`${endpoint}/campaign-students`, { signal })).data,
  });
  const selected = campaigns.data?.find(({ id }) => id === selectedId);
  const invitesKey = ['campaign-invites', userId, organization.id, selectedId];
  const invitations = useQuery({
    queryKey: invitesKey, enabled: Boolean(selectedId) && canManage,
    queryFn: async ({ signal }) => (await api.get<Invitation[]>(`${endpoint}/campaigns/${selectedId}/invitations`, { signal })).data,
  });
  const action = useMutation({
    mutationFn: async ({ path, payload, method }: { path: string; payload?: unknown; method?: 'post' | 'patch' }) => {
      await api.request({ method: method ?? 'post', url: endpoint + path, data: payload });
    },
    onSuccess: async () => {
      await client.invalidateQueries({ queryKey: campaignKey });
      await client.invalidateQueries({ queryKey: invitesKey });
    },
  });
  const studentLabel = (id: string) => {
    const student = students.data?.find((row) => row.id === id);
    return student?.name || student?.number || id;
  };

  return <div className="space-y-6">
    <Link className="text-link" to={`/organization/${organization.slug}`}>← {organization.name}</Link>
    <h1 className="editorial text-4xl">Campaigns</h1>
    <ActionError error={campaigns.error ?? students.error ?? invitations.error ?? action.error} />
    {campaigns.isPending && <p role="status">Loading campaigns…</p>}
    <ul className="card divide-y divide-border px-5">
      {campaigns.data?.map((item) => <li key={item.id} className="flex items-center justify-between gap-3 py-3">
        <button type="button" className="text-link" onClick={() => setSelectedId(item.id)}>{item.name}</button>
        <span className="text-sm capitalize">{item.status}</span>
      </li>)}
      {campaigns.data?.length === 0 && <li className="py-4">No campaigns yet.</li>}
    </ul>
    {selected && <section className="space-y-4" key={selected.id}>
      <div className="flex flex-wrap items-center gap-4">
        <h2 className="text-2xl font-semibold">{selected.name}</h2>
        {canManage && <>
          <button className="text-link" disabled={action.isPending} onClick={() => action.mutate({
            method: 'patch', path: `/campaigns/${selected.id}`, payload: {status: selected.status === 'active' ? 'archived' : 'active'},
          })}>{selected.status === 'active' ? 'Archive' : 'Activate'}</button>
          <button className="text-link" disabled={action.isPending} onClick={() => action.mutate({path: `/campaigns/${selected.id}/duplicate`})}>Duplicate</button>
        </>}
      </div>
      {canManage && <CampaignOutcomes endpoint={`${endpoint}/campaigns/${selected.id}/outcomes`} userId={userId} studentLabel={studentLabel} />}
      {canManage && <form className="card grid gap-4 p-5 sm:grid-cols-2" onSubmit={(event) => {
        event.preventDefault();
        const data = Object.fromEntries(new FormData(event.currentTarget));
        action.mutate({ method: 'patch', path: `/campaigns/${selected.id}`, payload: {
          ...data, duration_minutes: Number(data.duration_minutes), max_attempts: Number(data.max_attempts),
        } });
      }}>
        <CampaignFields campaign={selected} />
        <div><button className={buttonClass} disabled={action.isPending}>Save campaign</button></div>
      </form>}
      {canManage && <form className="card grid gap-4 p-5 sm:grid-cols-2" onSubmit={(event) => {
        event.preventDefault();
        const form = event.currentTarget;
        action.mutate({path: `/campaigns/${selected.id}/description`, payload: new FormData(form)}, {onSuccess: () => form.reset()});
      }}>
        <h3 className="text-lg font-semibold sm:col-span-2">Replace job description</h3>
        <DescriptionFields /><div><button className={buttonClass} disabled={action.isPending}>Save revision</button></div>
      </form>}
      {canManage && selected.status === 'active' && <form className="card space-y-3 p-5" onSubmit={(event) => {
        event.preventDefault();
        const data = new FormData(event.currentTarget);
        action.mutate({path: `/campaigns/${selected.id}/invitations`, payload: {
          student_ids: data.getAll('student'), days: Number(data.get('days')),
        }});
      }}>
        <h3 className="text-lg font-semibold">Invite students</h3>
        <label className="block">Participants<select className={fieldClass} name="student" multiple required size={5}>
          {students.data?.map((row) => <option key={row.id} value={row.id}>{studentLabel(row.id)}</option>)}
        </select></label>
        <label className="block max-w-xs">Invitation validity in days<input className={fieldClass} name="days" type="number" min={1} max={60} defaultValue={7} required /></label>
        <button className={buttonClass} disabled={action.isPending}>Queue invitations</button>
      </form>}
      {canManage && <ul className="card divide-y divide-border p-5">
        {invitations.data?.length === 0 && <li>No invitations yet.</li>}
        {invitations.data?.map((item) => <li key={item.id} className="space-y-2 py-3">
          <p className="break-all">{studentLabel(item.student_id)} · {item.revoked_at ? 'revoked' : item.delivery || 'pending'} · Expires {new Date(item.expires_at).toLocaleDateString()}</p>
          <p className="text-sm">{item.attempts.map((attempt) => `#${attempt.attempt} ${attempt.status}${attempt.match.score_percent == null ? '' : ` · resume match ${attempt.match.score_percent}%`}`).join(' / ') || 'No attempts'}</p>
          <div className="flex gap-4">
            {(['reminder', 'resend', 'revoke'] as const).map((operation) => <button
              className="text-link capitalize" type="button" key={operation} disabled={action.isPending || (operation === 'revoke' && !!item.revoked_at)}
              onClick={() => action.mutate({path: `/campaigns/${selected.id}/invitations/${item.id}`, payload: {operation}})}
            >{operation}</button>)}
          </div>
        </li>)}
      </ul>}
    </section>}
    {canManage && <form className="card grid gap-4 p-5 sm:grid-cols-2" onSubmit={(event) => {
      event.preventDefault();
      const form = event.currentTarget;
      action.mutate({path: '/campaigns', payload: new FormData(form)}, {onSuccess: () => form.reset()});
    }}>
      <h2 className="text-xl font-semibold sm:col-span-2">Create campaign</h2>
      <CampaignFields /><DescriptionFields />
      <div><button className={buttonClass} disabled={action.isPending}>Create draft</button></div>
    </form>}
  </div>;
}
