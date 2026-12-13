import { useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { Link, useParams } from 'react-router-dom';
import api from '../../services/api';
import { buttonClass, fieldClass, useWorkspaceContext, type Workspace } from '../../services/workspace';
import { ActionError } from './WorkspaceLayout';
import ProgramSelection, { type Cohort, type Planning } from './ProgramSelection';

export default function CohortsPage() {
  const { slug } = useParams();
  const access = useWorkspaceContext();
  const org = access.organizations.find((entry) => entry.slug === slug && ['owner', 'administrator', 'coordinator'].includes(entry.role));
  if (!org) return <h1 className="editorial text-4xl">Cohort access required</h1>;
  return <Cohorts key={org.id} org={org} userId={access.user_id} />;
}

function Cohorts({ org, userId }: { org: Workspace; userId: string }) {
  const [draft, setDraft] = useState<Cohort | 'new'>();
  const endpoint = '/organizations/' + org.id;
  const key = ['program-planning', userId, endpoint];
  const client = useQueryClient();
  const planning = useQuery({ queryKey: key, queryFn: async ({ signal }) => (await api.get<Planning>(endpoint + '/program-planning', { signal })).data });
  const action = useMutation({
    mutationFn: ({ path, method, data }: { path: string; method: string; data?: unknown }) => api.request({ url: endpoint + path, method, data }),
    onSuccess: async () => { setDraft(undefined); await client.invalidateQueries({ queryKey: key }); },
  });
  const editing = draft === 'new' ? undefined : draft;
  return <div className="swiss-page workspace-tool">
    <Link to={'/organization/' + org.slug + '/students'} className="text-link text-sm">← Students</Link>
    <header className="flex flex-wrap items-center justify-between gap-3">
      <h1 className="editorial text-4xl">Student cohorts</h1>
      <button className={buttonClass} onClick={() => { action.reset(); setDraft('new'); }}>New cohort</button>
    </header>
    <ActionError error={planning.error ?? action.error} />
    {planning.isPending && <p role="status">Loading cohorts…</p>}
    {draft && planning.data && <CohortForm key={editing?.id ?? 'new'} cohort={editing} planning={planning.data} busy={action.isPending}
      cancel={() => setDraft(undefined)} save={(data) => action.mutate({
        path: '/cohorts' + (editing ? '/' + editing.id : ''), method: editing ? 'put' : 'post', data,
      })} />}
    <ul className="divide-y divide-border border-y border-border">
      {planning.data?.cohorts.length === 0 && <li>No cohorts yet.</li>}
      {planning.data?.cohorts.map((cohort) => <li key={cohort.id} className="flex flex-wrap items-center justify-between gap-3 py-3">
        <div><p className="font-semibold break-words">{cohort.name}</p>
          <p className="text-sm text-text-secondary">{cohort.member_ids.length} active students · {cohort.definition.student_ids.length ? 'Selected students' : 'Roster filters'}</p>
        </div>
        <div className="flex gap-4">
          <button className="text-link" onClick={() => { action.reset(); setDraft(cohort); }}>Edit</button>
          <button className="text-link" disabled={action.isPending} onClick={() => {
            if (window.confirm('Remove this cohort? Programs keep their saved participants.')) {
              action.mutate({ path: '/cohorts/' + cohort.id, method: 'delete' });
            }
          }}>Remove</button>
        </div>
      </li>)}
    </ul>
  </div>;
}

function CohortForm({ cohort, planning, busy, cancel, save }: {
  cohort?: Cohort; planning: Planning; busy: boolean; cancel: () => void; save: (data: unknown) => void;
}) {
  const [fixed, setFixed] = useState(!!cohort?.definition.student_ids.length);
  const [selected, setSelected] = useState(cohort?.member_ids ?? []);
  return <form className="card space-y-4 p-5" onSubmit={(event) => {
    event.preventDefault();
    const form = new FormData(event.currentTarget);
    const number = (key: string) => form.get(key) ? Number(form.get(key)) : null;
    save({ name: form.get('name'), student_ids: fixed ? selected : [], department: form.get('department') ?? '',
      graduation_year: number('graduation_year'), semester: number('semester') });
  }}>
    <label className="block">Cohort name<input name="name" className={fieldClass} required maxLength={160} defaultValue={cohort?.name} /></label>
    <label className="block">Membership<select className={fieldClass} value={fixed ? 'fixed' : 'filtered'} onChange={(event) => setFixed(event.target.value === 'fixed')}>
      <option value="filtered">Students matching roster filters</option><option value="fixed">Specific students</option>
    </select></label>
    {fixed ? <ProgramSelection students={planning.students} selected={selected} onChange={setSelected} />
      : <div className="grid gap-3 sm:grid-cols-3">
        <label>Department<input name="department" list="cohort-departments" className={fieldClass} maxLength={120} defaultValue={cohort?.definition.department} />
          <datalist id="cohort-departments">{[...new Set(planning.students.flatMap(({ department }) => department ? [department] : []))]
            .map((department) => <option key={department}>{department}</option>)}</datalist></label>
        <label>Graduation year<input name="graduation_year" type="number" min={1900} max={2200} className={fieldClass} defaultValue={cohort?.definition.graduation_year ?? ''} /></label>
        <label>Semester<input name="semester" type="number" min={1} max={20} className={fieldClass} defaultValue={cohort?.definition.semester ?? ''} /></label>
        <p className="text-sm text-text-secondary sm:col-span-3">Leave filters blank to include every active student. Filtered cohorts update as the roster changes.</p>
      </div>}
    <div className="flex gap-4">
      <button className={buttonClass} disabled={busy || (fixed && !selected.length)}>Save cohort</button>
      <button className="text-link" type="button" onClick={cancel}>Cancel</button>
    </div>
  </form>;
}
