import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { Link, useParams } from 'react-router-dom';
import { useState } from 'react';
import api from '../../services/api';
import { buttonClass, fieldClass, useWorkspaceContext } from '../../services/workspace';
import { ActionError } from './WorkspaceLayout';

type ImportList = {
  connected: boolean; imports: { id: string; status: string; error: string | null; source: string }[];
};
type ImportResult = { status: string; rows: { status: string; reason: string | null; resume_version_id: string | null }[] };

export default function ImportsPage() {
  const { slug } = useParams();
  const access = useWorkspaceContext();
  const org = access.organizations.find((entry) => entry.slug === slug && ['owner', 'administrator', 'coordinator'].includes(entry.role));
  const root = `/organizations/${org?.id}`;
  const client = useQueryClient();
  const queryKey = ['google-imports', access.user_id, org?.id];
  const [selected, setSelected] = useState<string>();
  const [source, setSource] = useState('forms');
  const list = useQuery({
    queryKey, enabled: Boolean(org),
    queryFn: async ({ signal }) => (await api.get<ImportList>(`${root}/google/imports`, { signal })).data,
    refetchInterval: (query) => query.state.data?.imports.some(({ status }) => ['processing', 'queued'].includes(status)) ? 3000 : false,
  });
  const details = useQuery({
    queryKey: [...queryKey, selected], enabled: Boolean(org && selected),
    queryFn: async ({ signal }) => (await api.get<ImportResult>(`${root}/google/imports/${selected}`, { signal })).data,
    refetchInterval: (query) => ['queued', 'processing'].includes(query.state.data?.status ?? '') ? 3000 : false,
  });
  const students = useQuery({
    queryKey: ['campaign-students', access.user_id, org?.id], enabled: Boolean(org),
    queryFn: async ({ signal }) => (await api.get<{id: string; name: string | null; number: string | null}[]>(`${root}/campaign-students`, { signal })).data,
  });
  const mutation = useMutation({
    mutationFn: async ({ path, payload, method }: { path: string; payload?: unknown; method?: 'post' | 'delete' }) => {
      const response = await api.request<{ authorization_url?: string }>({url: root + path, data: payload, method: method ?? 'post'});
      if (response.data?.authorization_url) window.location.assign(response.data.authorization_url);
    },
    onSuccess: () => client.invalidateQueries({ queryKey }),
  });
  if (!org) return <h1 className="editorial text-4xl">Import access required</h1>;
  return <div className="space-y-6">
    <Link className="text-link" to={`/organization/${org.slug}`}>← {org.name}</Link>
    <h1 className="editorial text-4xl">Resume ingestion</h1>
    <ActionError error={list.error ?? details.error ?? mutation.error ?? students.error} />
    <section className="card space-y-3 p-5">
      <h2 className="text-xl font-semibold">Google Workspace</h2>
      <p>{list.data?.connected ? 'Google account connected' : 'Google account required for automated imports'}</p>
      {org.role === 'owner' && <div className="flex flex-wrap gap-3">
        <button className={buttonClass} disabled={mutation.isPending} onClick={() => mutation.mutate({path: '/google/authorize'})}>{list.data?.connected ? 'Reconnect Google' : 'Connect Google'}</button>
        {list.data?.connected && <button className="text-link" disabled={mutation.isPending} onClick={() => mutation.mutate({path: '/google', method: 'delete'})}>Disconnect</button>}
      </div>}
    </section>
    {list.data?.connected && <form className="card grid gap-4 p-5 sm:grid-cols-2" onSubmit={(event) => {
      event.preventDefault();
      const data = Object.fromEntries(new FormData(event.currentTarget));
      mutation.mutate({path: '/google/imports', payload: data});
    }}>
      <h2 className="text-xl font-semibold sm:col-span-2">Queue an import</h2>
      <label>Source<select className={fieldClass} name="source_type" value={source} onChange={(event) => setSource(event.target.value)}>
        <option value="forms">Google Forms</option><option value="sheets">Linked Google Sheets</option>
      </select></label>
      <label>Form or sheet ID<input className={fieldClass} name="source_id" required /></label>
      {source === 'sheets' && <label>Sheet tab name<input className={fieldClass} name="sheet_tab" required /></label>}
      <label>{source === 'forms' ? 'File upload question ID' : 'Resume file column'}<input className={fieldClass} name="file_field" required /></label>
      <label>{source === 'forms' ? 'Email question ID (optional)' : 'Institutional email column'}<input className={fieldClass} name="email_field" placeholder={source === 'forms' ? 'Uses respondent email by default' : undefined} /></label>
      <label>{source === 'forms' ? 'Student number question ID' : 'Student number column'}<input className={fieldClass} name="student_field" /></label>
      <div><button className={buttonClass} disabled={mutation.isPending}>Queue import</button></div>
    </form>}
    {Boolean(list.data?.imports.length) && <section className="card p-5">
      <h2 className="text-xl font-semibold">Import jobs</h2>
      <ul className="divide-y divide-border">
        {list.data?.imports.map((job) => <li key={job.id} className="flex flex-wrap items-center justify-between gap-3 py-3">
          <button className="text-link" onClick={() => setSelected(job.id)}>{job.source} · {job.status} · {job.id.slice(0, 8)}</button>
          {job.status !== 'processing' && <button className="text-link" disabled={mutation.isPending} onClick={() => mutation.mutate({path: `/google/imports/${job.id}/retry`})}>Rescan</button>}
          {job.error && <p className="text-sm text-danger">{job.error}</p>}
        </li>)}
      </ul>
      {details.data && <ul className="mt-4 space-y-2 text-sm">{details.data.rows.map((row, index) => <li key={index}>{row.status}{row.reason && ` · ${row.reason}`}{row.resume_version_id && ` · ${row.resume_version_id}`}</li>)}</ul>}
    </section>}
    <form className="card grid gap-4 p-5 sm:grid-cols-2" onSubmit={(event) => {
      event.preventDefault();
      const form = event.currentTarget;
      const data = new FormData(form);
      const student = String(data.get('student'));
      data.delete('student');
      mutation.mutate({path: `/students/${student}/resume-versions`, payload: data}, {onSuccess: () => form.reset()});
    }}>
      <h2 className="text-xl font-semibold sm:col-span-2">Upload a student resume</h2>
      <label>Student<select className={fieldClass} name="student" required defaultValue="">
        <option value="">Select a student</option>
        {students.data?.map((student) => <option key={student.id} value={student.id}>{student.name || student.number || student.id}</option>)}
      </select></label>
      <label>Resume<input className={fieldClass} name="file" type="file" accept=".pdf,.docx,.doc,.txt" required /></label>
      <div><button className={buttonClass} disabled={mutation.isPending}>Upload resume</button></div>
      {mutation.isSuccess && !mutation.variables?.path.startsWith('/google') && <p role="status">Resume saved.</p>}
    </form>
  </div>;
}
