import { useState, type FormEvent } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { Link, useNavigate, useParams, useSearchParams } from 'react-router-dom';
import api from '../../services/api';
import { buttonClass, fieldClass, useWorkspaceContext, type Workspace } from '../../services/workspace';
import { ActionError } from './WorkspaceLayout';
import CampaignOutcomes from './CampaignOutcomes';
import CampaignDialog from './CampaignDialog';
import ProgramWizard from './ProgramWizard';
import ProgramSelection, { type Planning } from './ProgramSelection';
import {
  InvitationRoster, InviteStudentsForm, type Invitation, type Student,
} from './CampaignParticipants';

type Campaign = {
  id: string; name: string; company: string; role: string; criteria: string; difficulty: string;
  duration_minutes: number; max_attempts: number; status: 'draft' | 'active' | 'archived'; participant_ids?: string[];
  upcoming_rounds?: number; completed_rounds?: number; schedule_paused?: boolean;
  description?: { filename: string; required_skills: string[]; preferred_skills: string[] };
};
type Dialog = 'create' | 'edit' | 'description' | 'invite' | 'participants';
type CampaignAction = {
  path: string; payload?: unknown; method?: 'post' | 'patch';
  invitations?: { studentIds: string[]; days: number };
};
type QueuedInvitations = { queued: number; already_exists: number };
const invitationBatchSize = 100;

const secondaryButton = 'secondary-action';

export default function CampaignsPage() {
  const { slug, campaignId } = useParams();
  const access = useWorkspaceContext();
  const organization = access.organizations.find((entry) => entry.slug === slug && entry.role !== 'student');
  if (!organization) return <h1 className="editorial text-4xl">Organization unavailable</h1>;
  return <Campaigns key={campaignId ?? organization.id} organization={organization} userId={access.user_id} campaignId={campaignId} />;
}

function Status({ status }: { status: Campaign['status'] }) {
  return <span className={`rounded-full px-2.5 py-1 text-xs font-medium capitalize ${status === 'active'
    ? 'bg-emerald-100 text-emerald-900' : 'border border-border text-text-secondary'}`}>{status}</span>;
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

function Campaigns({ organization, userId, campaignId }: { organization: Workspace; userId: string; campaignId?: string }) {
  const client = useQueryClient();
  const navigate = useNavigate();
  const [dialog, setDialog] = useState<Dialog>();
  const [planned, setPlanned] = useState<string[]>([]);
  const [search, setSearch] = useSearchParams();
  const [programFilter, setProgramFilter] = useState('all');
  const section = search.get('tab') === 'outcomes' ? 'outcomes' : 'participants';
  const [notice, setNotice] = useState('');
  const endpoint = `/organizations/${organization.id}`;
  const directory = `/organization/${organization.slug}/campaigns`;
  const campaignPath = `/campaigns/${campaignId}`;
  const campaignKey = ['campaigns', userId, organization.id];
  const invitesKey = ['campaign-invites', userId, organization.id, campaignId];
  const studentsKey = ['campaign-students', userId, organization.id];
  const canManage = organization.role !== 'viewer';
  const campaigns = useQuery({
    queryKey: campaignKey, enabled: !campaignId,
    queryFn: async ({ signal }) => (await api.get<Campaign[]>(`${endpoint}/campaigns`, { signal })).data,
  });
  const campaign = useQuery({
    queryKey: [...campaignKey, campaignId], enabled: Boolean(campaignId),
    queryFn: async ({ signal }) => (await api.get<Campaign>(endpoint + campaignPath, { signal })).data,
  });
  const invitations = useQuery({
    queryKey: invitesKey, enabled: Boolean(campaign.data) && canManage,
    queryFn: async ({ signal }) => (await api.get<Invitation[]>(`${endpoint}${campaignPath}/invitations`, { signal })).data,
  });
  const students = useQuery({
    queryKey: studentsKey, enabled: dialog === 'invite',
    queryFn: async ({ signal }) => (await api.get<Student[]>(`${endpoint}/campaign-students`, { signal })).data,
  });
  const planning = useQuery({
    queryKey: ['program-planning', userId, endpoint], enabled: dialog === 'participants',
    queryFn: async ({ signal }) => (await api.get<Planning>(endpoint + '/program-planning', { signal })).data,
  });
  const action = useMutation({
    mutationFn: async ({ path, payload, method, invitations: batch }: CampaignAction) => {
      if (!batch) return (await api.request({ method: method ?? 'post', url: endpoint + path, data: payload })).data;
      const totals = { queued: 0, already_exists: 0 };
      for (let start = 0; start < batch.studentIds.length; start += invitationBatchSize) {
        const { data } = await api.post<QueuedInvitations>(endpoint + path, {
          student_ids: batch.studentIds.slice(start, start + invitationBatchSize), days: batch.days,
        });
        totals.queued += data.queued;
        totals.already_exists += data.already_exists;
      }
      return totals;
    },
    onSettled: async (_, error, { path, invitations: batch }) => {
      if (path.includes('/invitations')) {
        await Promise.all([
          client.invalidateQueries({ queryKey: invitesKey }),
          client.invalidateQueries({ queryKey: ['campaign-outcomes', userId, `${endpoint}${campaignPath}/outcomes`] }),
          error && batch ? client.invalidateQueries({ queryKey: studentsKey }) : undefined,
        ]);
      } else if (!error) {
        await Promise.all([
          client.invalidateQueries({ queryKey: campaignKey }),
          client.invalidateQueries({ queryKey: ['organization-onboarding', userId, organization.id] }),
        ]);
      }
    },
  });
  const openDialog = (next: Dialog) => {
    action.reset();
    setNotice('');
    setDialog(next);
  };
  const closeDialog = () => {
    action.reset();
    setDialog(undefined);
  };
  const openCampaign = (result: Campaign) => navigate(`${directory}/${result.id}`);

  const submitCampaign = (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    const data = new FormData(event.currentTarget);
    if (dialog === 'edit') {
      action.mutate({ method: 'patch', path: campaignPath, payload: {
        ...Object.fromEntries(data),
        duration_minutes: Number(data.get('duration_minutes')), max_attempts: Number(data.get('max_attempts')),
      } }, { onSuccess: () => { closeDialog(); setNotice('Program saved.'); } });
    } else {
      action.mutate({ path: `${campaignPath}/description`, payload: data }, {
        onSuccess: () => { closeDialog(); setNotice('Job description replaced.'); },
      });
    }
  };
  const selected = campaign.data;
  const visiblePrograms = campaigns.data?.filter((entry) => programFilter === 'all'
    || (entry.status === 'active' && entry.schedule_paused ? 'paused' : entry.status) === programFilter);
  const names = new Map(invitations.data?.map(({ student }) => [student.id, student.name || student.number || student.email]));
  return <div className="swiss-page workspace-tool">
    <Link className="text-link text-sm" to={campaignId ? directory : `/organization/${organization.slug}`}>
      ← {campaignId ? 'All programs' : organization.name}
    </Link>
    {!dialog && <ActionError error={action.error} />}
    {notice && <p role="status" className="rounded-lg border border-border px-4 py-3">{notice}</p>}
    {!campaignId ? <>
      <header className="flex flex-wrap items-center justify-between gap-4">
      <h1 className="editorial text-4xl">Interview programs</h1>
        {canManage && <button type="button" className={buttonClass} onClick={() => openDialog('create')}>New program</button>}
      </header>
      <ActionError error={campaigns.error} />
      {campaigns.isPending && <p role="status">Loading programs…</p>}
      {campaigns.data?.length === 0 && <p className="card p-5">No programs yet.</p>}
      {!!campaigns.data?.length && <label className="block max-w-56 text-sm">Program status
        <select className={fieldClass} value={programFilter} onChange={(event) => setProgramFilter(event.target.value)}>
          {['All', 'Active', 'Draft', 'Paused', 'Archived'].map((status) => <option key={status} value={status.toLowerCase()}>{status}</option>)}
        </select>
      </label>}
      {visiblePrograms?.length === 0 && Boolean(campaigns.data?.length) && <p className="card p-5">No programs match this status.</p>}
      {!!visiblePrograms?.length && <ul className="card divide-y divide-border overflow-hidden">
        {visiblePrograms.map((item) => <li key={item.id}>
          <Link to={`${directory}/${item.id}`} className="workspace-row flex items-center justify-between gap-4 px-5 py-4 focus-visible:-outline-offset-2">
            <div className="min-w-0">
              <p className="break-words font-semibold">{item.name}</p>
              <p className="break-words text-sm text-text-secondary">{[item.role, item.company].filter(Boolean).join(' · ')}</p>
              <p className="text-sm text-text-secondary">{item.upcoming_rounds ?? 0} upcoming · {item.completed_rounds ?? 0} closed rounds</p>
            </div>
            <span className="flex shrink-0 items-center gap-3">
              {item.status === 'active' && item.schedule_paused ? <span className="text-sm">Paused</span> : <Status status={item.status} />}
              <span aria-hidden="true">→</span></span>
          </Link>
        </li>)}
      </ul>}
    </> : <>
      <ActionError error={campaign.error} />
      {campaign.isPending && <p role="status">Loading program…</p>}
      {selected && <>
        <header className="space-y-4">
          <div>
            <div className="flex flex-wrap items-center gap-3">
              <h1 className="editorial break-words text-4xl">{selected.name}</h1><Status status={selected.status} />
            </div>
            <p className="mt-1 break-words text-text-secondary">{[selected.role, selected.company].filter(Boolean).join(' · ')}</p>
            <p className="text-sm text-text-secondary">{selected.duration_minutes} min · {selected.difficulty.toLowerCase()} difficulty · Voice interview · {selected.max_attempts} attempt(s)</p>
            {selected.description && <div className="mt-2 text-sm text-text-secondary">
              <p className="break-words">Job description · {selected.description.filename}</p>
              {!!selected.description.required_skills.length && <p>Required skills · {selected.description.required_skills.join(', ')}</p>}
            </div>}
          </div>
          {canManage && <div className="flex flex-wrap gap-2">
            <button className={secondaryButton} disabled={action.isPending} onClick={() => openDialog('edit')}>Edit program</button>
            <button className={secondaryButton} disabled={action.isPending} onClick={() => openDialog('description')}>Replace job description</button>
            <button className={secondaryButton} disabled={action.isPending} onClick={() => action.mutate({
              path: `${campaignPath}/duplicate`,
            }, { onSuccess: openCampaign })}>Duplicate</button>
            <button className={secondaryButton} disabled={action.isPending} onClick={() => action.mutate({
              method: 'patch', path: campaignPath, payload: { status: selected.status === 'active' ? 'archived' : 'active' },
            })}>{selected.status === 'active' ? 'Archive' : 'Activate'}</button>
          </div>}
        </header>
        {canManage && <>
          <nav className="flex flex-wrap gap-x-5 border-b border-border" aria-label="Program sections">
            {(['participants', 'outcomes'] as const).map((item) => <button key={item} type="button"
              aria-pressed={section === item}
              className={`min-h-11 border-b-2 px-1 text-sm font-semibold capitalize ${section === item ? 'border-text-primary' : 'border-transparent text-text-secondary'}`}
              onClick={() => setSearch(item === 'outcomes' ? { tab: item } : {}, { replace: true })}>{item === 'participants' ? 'Participants' : 'Outcomes'}</button>)}
            <Link className="inline-flex min-h-11 items-center border-b-2 border-transparent px-1 text-sm font-semibold text-text-secondary"
              to={`${directory}/${selected.id}/rounds`}>Scheduled rounds</Link>
          </nav>
          {section === 'participants' ? <section className="space-y-4" aria-labelledby="participants-title">
            <div className="card flex flex-wrap items-center justify-between gap-3 p-4">
              <p><strong>{selected.participant_ids?.length ?? 0}</strong> planned participants</p>
              <button className={secondaryButton} type="button" onClick={() => {
                setPlanned(selected.participant_ids ?? []); openDialog('participants');
              }}>Edit planned participants</button>
            </div>
            <div className="flex flex-wrap items-center justify-between gap-3">
              <div>
                <h2 id="participants-title" className="text-xl font-semibold">Participants</h2>
                <p className="text-sm text-text-secondary">{invitations.data
                  ? `${invitations.data.length} invited directly` : 'Direct invitations'}</p>
              </div>
              {selected.status === 'active' && <button type="button" className={buttonClass}
                disabled={!invitations.data || action.isPending} onClick={() => openDialog('invite')}>Invite students now</button>}
            </div>
            {selected.status !== 'active' && <p className="text-sm text-text-secondary">Activate this program to invite students.</p>}
            <ActionError error={invitations.error} />
            {invitations.isPending && <p role="status">Loading participants…</p>}
            {invitations.data && <InvitationRoster invitations={invitations.data} active={selected.status === 'active'}
              busy={action.isPending} onAction={(id, operation) => {
                setNotice('');
                action.mutate({ path: `${campaignPath}/invitations/${id}`, payload: { operation } }, {
                  onSuccess: () => setNotice(operation === 'revoke' ? 'Invitation revoked.' : operation === 'reminder' ? 'Reminder queued.' : 'Invitation queued again.'),
                });
              }} />}
          </section> : <>
            <ActionError error={invitations.error} />
            <CampaignOutcomes key={search.get('attempt') ?? 'all'} endpoint={`${endpoint}${campaignPath}/outcomes`} userId={userId} focusedAttempt={search.get('attempt') ?? undefined}
              clearFocus={() => setSearch({ tab: 'outcomes' }, { replace: true })}
              studentLabel={(id) => names.get(id) ?? 'Student'} />
          </>}
        </>}
      </>}
    </>}
    {dialog && canManage && <CampaignDialog
      title={dialog === 'create' ? 'Create interview program' : dialog === 'edit' ? 'Edit program' : dialog === 'description'
        ? 'Replace job description' : dialog === 'participants' ? 'Plan participants' : 'Invite students'}
      busy={action.isPending} onClose={closeDialog}>
      <ActionError error={action.error ?? (dialog === 'invite' ? students.error : null)} />
      {dialog === 'create' ? <ProgramWizard endpoint={endpoint} userId={userId} busy={action.isPending}
        onSave={(payload) => action.mutate({ path: '/campaigns', payload }, { onSuccess: openCampaign })} />
        : dialog === 'participants' ? <>
          <ActionError error={planning.error} />
          {planning.isPending && <p role="status">Loading roster…</p>}
          {planning.data && <div className="space-y-4">
            <ProgramSelection students={planning.data.students} cohorts={planning.data.cohorts} selected={planned} onChange={setPlanned} />
            <button className={buttonClass} disabled={action.isPending} onClick={() => action.mutate({
              path: campaignPath, method: 'patch', payload: { participant_ids: planned },
            }, { onSuccess: () => { closeDialog(); setNotice('Planned participants saved.'); } })}>Save participants</button>
          </div>}
        </> : dialog === 'invite' ? <>
        <p className="mb-4 break-words text-sm text-text-secondary">{selected?.name}</p>
        {students.isPending && <p role="status">Loading eligible students…</p>}
        {students.data && <InviteStudentsForm students={students.data} invitations={invitations.data ?? []}
          busy={action.isPending} onSubmit={(studentIds, days) => {
            action.mutate({ path: `${campaignPath}/invitations`, invitations: { studentIds, days } }, {
              onSuccess: ({ queued, already_exists }: QueuedInvitations) => {
                closeDialog();
                setNotice(`${queued} invitation${queued === 1 ? '' : 's'} queued.${already_exists ? ` ${already_exists} already invited.` : ''}`);
              },
            });
          }} />}
      </> : <form className="grid gap-4 sm:grid-cols-2" onSubmit={submitCampaign}>
        {dialog !== 'description' && <CampaignFields campaign={dialog === 'edit' ? selected : undefined} />}
        {dialog !== 'edit' && <fieldset className="grid gap-4 rounded-lg border border-border p-4 sm:col-span-2 sm:grid-cols-2">
          <legend className="px-1 font-medium">Job description and skills</legend>
          <DescriptionFields />
        </fieldset>}
        <div className="sm:col-span-2"><button className={buttonClass} disabled={action.isPending}>
          {dialog === 'edit' ? 'Save program' : 'Save revision'}
        </button></div>
      </form>}
    </CampaignDialog>}
  </div>;
}
