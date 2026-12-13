import { useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { Link, useParams } from 'react-router-dom';
import api from '../../services/api';
import { buttonClass, fieldClass, useWorkspaceContext, type Workspace } from '../../services/workspace';
import { ActionError } from './WorkspaceLayout';
import RosterTemplateDownload from './RosterTemplateDownload';

type Source = 'csv' | 'xlsx' | 'forms' | 'sheets';
type Row = Record<string, string>;
type Table = { source: Source; fields: { id: string; label: string }[]; rows: Row[]; tabs?: string[]; tab?: string; linked_sheet?: string };
type Preview = { position: number; fields: Row; resume: string; status: string; reason?: string };
type Job = { id: string; status: string; error?: string; source: Source; created_at: string };
type JobDetail = { status: string; processed: number; total: number | null; counts: Record<string, number>; rows: { position: string; email?: string; status: string; reason?: string }[] };
type GoogleFile = { id: string; name: string; source: 'forms' | 'sheets' };

const mappings = [
  ['display_name', 'Full name', ['fullname', 'studentname', 'name']],
  ['email', 'Institutional email', ['institutionalemail', 'emailaddress', 'email', 'respondentemail']],
  ['student_number', 'USN / student number', ['usn', 'studentid', 'studentnumber', 'rollnumber']],
  ['department', 'Department', ['department', 'branch', 'program']],
  ['graduation_year', 'Graduation year', ['graduationyear', 'graduationbatch', 'batch']],
  ['year_of_study', 'Year of study', ['yearofstudy', 'academicyear']],
  ['semester', 'Semester', ['semester', 'sem']],
  ['resume', 'Resume / Drive link', ['resume', 'cv', 'resumefile', 'resumelink', 'fileupload']],
] as const;
const sourceLabel = { csv: 'CSV', xlsx: 'Excel', forms: 'Google Forms', sheets: 'Google Sheets' };
const running = (status?: string) => status === 'queued' || status === 'processing';
const normalized = (label: string) => label.toLowerCase().replace(/[^a-z0-9]/g, '');

export default function ImportsPage() {
  const { slug } = useParams();
  const access = useWorkspaceContext();
  const org = access.organizations.find((entry) => entry.slug === slug && ['owner', 'administrator', 'coordinator'].includes(entry.role));
  if (!org) return <h1 className="editorial text-4xl">Import access required</h1>;
  return <ImportWizard key={org.id} org={org} userId={access.user_id} />;
}

function ImportWizard({ org, userId }: { org: Workspace; userId: string }) {
  const root = '/organizations/' + org.id;
  const client = useQueryClient();
  const key = ['google-imports', userId, org.id];
  const [method, setMethod] = useState<'upload' | 'google'>('upload');
  const [table, setTable] = useState<Table>();
  const [mapping, setMapping] = useState<Row>({});
  const [preview, setPreview] = useState<Preview[]>();
  const [selected, setSelected] = useState('');
  const [offset, setOffset] = useState(0);
  const [previewOffset, setPreviewOffset] = useState(0);
  const [googleSource, setGoogleSource] = useState<'forms' | 'sheets'>('sheets');
  const [reference, setReference] = useState('');
  const [page, setPage] = useState<string>();
  const jobs = useQuery({
    queryKey: key, queryFn: async ({ signal }) => (await api.get<{ connected: boolean; imports: Job[] }>(root + '/google/imports', { signal })).data,
    refetchInterval: (query) => query.state.data?.imports.some(({ status }) => running(status)) ? 2000 : false,
  });
  const result = useQuery({
    queryKey: [...key, selected, offset], enabled: Boolean(selected),
    queryFn: async ({ signal }) => (await api.get<JobDetail>(root + '/google/imports/' + selected, { signal, params: {offset} })).data,
    refetchInterval: (query) => running(query.state.data?.status) ? 2000 : false,
  });
  const files = useQuery({
    queryKey: [...key, 'sources', page], enabled: method === 'google' && !!jobs.data?.connected && !table,
    queryFn: async ({ signal }) => (await api.get<{ items: GoogleFile[]; next?: string }>(root + '/google/sources', { signal, params: { page } })).data,
  });
  function setSource(source: Table) {
    setTable(source);
    setMapping(Object.fromEntries(mappings.map(([name, , aliases]) => [name,
      source.fields.find(({ label }) => (aliases as readonly string[]).includes(normalized(label)))?.id ?? '',
    ])));
    setPreview(undefined);
    setPreviewOffset(0);
  }
  const upload = useMutation({
    mutationFn: async (data: FormData) => (await api.post<Table>(root + '/roster-imports/source', data)).data,
    onSuccess: setSource,
  });
  const google = useMutation({
    mutationFn: async (params: { source: 'forms' | 'sheets'; reference: string; tab?: string }) =>
      (await api.get<Table>(root + '/google/source', { params })).data,
    onSuccess: setSource,
  });
  const mappedRows = () => (table?.rows ?? []).map((row) => Object.fromEntries(
    mappings.flatMap(([name]) => mapping[name] ? [[name, row[mapping[name]] ?? '']] : []),
  ));
  const check = useMutation({
    mutationFn: async () => (await api.post<Preview[]>(root + '/roster-imports/preview', { source: table?.source, rows: mappedRows() })).data,
    onSuccess: (rows) => { setPreview(rows); setPreviewOffset(0); },
  });
  const confirm = useMutation({
    mutationFn: async () => (await api.post<{id: string}>(root + '/roster-imports', { source: table?.source, rows: mappedRows() })).data,
    onSuccess: async ({ id }) => {
      setTable(undefined); setPreview(undefined); setSelected(id); setOffset(0);
      await Promise.all([
        client.invalidateQueries({ queryKey: key }),
        client.invalidateQueries({ queryKey: ['organization-onboarding', userId, org.id] }),
      ]);
    },
  });
  const action = useMutation({
    mutationFn: async (path: string) => {
      if (path === '/google') return api.delete(root + path);
      const { data } = await api.post<{ authorization_url?: string }>(root + path);
      if (data?.authorization_url) window.location.assign(data.authorization_url);
    },
    onSuccess: () => client.invalidateQueries({ queryKey: key }),
  });
  const busy = upload.isPending || google.isPending || check.isPending || confirm.isPending;
  const waiting = preview?.filter((row) => row.status === 'review').length ?? 0;

  return <div className="swiss-page workspace-tool">
    <Link to={'/organization/' + org.slug + '/students'} className="text-link text-sm">← Students</Link>
    <header className="flex flex-wrap items-center justify-between gap-3">
      <h1 className="editorial text-4xl">Import student roster</h1>
      <RosterTemplateDownload />
    </header>
    <ActionError error={jobs.error ?? result.error ?? upload.error ?? google.error ?? check.error ?? confirm.error ?? action.error} />
    <section className="card space-y-4 p-5">
      <h2 className="text-xl font-semibold">{preview ? 'Review and confirm' : table ? 'Map student fields' : 'Choose a source'}</h2>
      {!table && <>
        <div className="flex flex-wrap items-center gap-3">
          {(['upload', 'google'] as const).map((value) => <button key={value} type="button" aria-pressed={method === value}
            className={method === value ? buttonClass : 'secondary-action'} onClick={() => setMethod(value)}>{value === 'upload' ? 'CSV or Excel' : 'Google Workspace'}</button>)}
        </div>
        {method === 'upload' ? <form className="space-y-3" onSubmit={(event) => {
          event.preventDefault(); upload.mutate(new FormData(event.currentTarget));
        }}>
          <label className="block max-w-lg">Roster file<input name="file" type="file" accept=".csv,.xlsx" className={fieldClass} required /></label>
          <p className="text-sm text-text-secondary">Replace the sample rows with your students. Keep the headings in the first row of the first worksheet. Import up to 1,000 students at a time.</p>
          <button className={buttonClass} disabled={busy}>Read file</button>
        </form> : <div className="space-y-3">
          <p>{jobs.data?.connected ? 'Google account connected' : 'An organization owner can connect Google.'}</p>
          {org.role === 'owner' && <div className="flex gap-4">
            <button className={buttonClass} disabled={action.isPending} onClick={() => action.mutate('/google/authorize')}>
              {jobs.data?.connected ? 'Reconnect Google' : 'Connect Google'}
            </button>
            {jobs.data?.connected && <button className="text-link" onClick={() => action.mutate('/google')}>Disconnect</button>}
          </div>}
          {jobs.data?.connected && <>
            <ActionError error={files.error} />
            {!!files.data?.items.length && <label className="block max-w-lg">Choose a Form or Sheet
              <select className={fieldClass} value={reference} onChange={(event) => {
                const file = files.data?.items.find((item) => item.id === event.target.value);
                if (file) { setReference(file.id); setGoogleSource(file.source); }
              }}>
                <option value="">Select from Drive</option>
                {files.data.items.map((file) => <option key={file.id} value={file.id}>{file.name} · {sourceLabel[file.source]}</option>)}
              </select>
            </label>}
            {!!files.data?.next && <button className="text-link text-sm" onClick={() => setPage(files.data?.next)}>More Drive files</button>}
            <form className="grid gap-3 sm:grid-cols-2" onSubmit={(event) => {
              event.preventDefault(); google.mutate({ source: googleSource, reference });
            }}>
              <label>Source type<select className={fieldClass} value={googleSource} onChange={(event) => setGoogleSource(event.target.value as typeof googleSource)}>
                <option value="sheets">Google Sheets</option><option value="forms">Google Forms</option>
              </select></label>
              <label>Form or Sheet link<input className={fieldClass} value={reference} onChange={(event) => setReference(event.target.value)} required /></label>
              <div><button className={buttonClass} disabled={busy}>Load fields</button></div>
            </form>
          </>}
        </div>}
      </>}
      {table && !preview && <>
        {table.tabs && <label className="block max-w-md">Worksheet<select className={fieldClass} value={table.tab} disabled={busy}
          onChange={(event) => google.mutate({ source: 'sheets', reference, tab: event.target.value })}>
          {table.tabs.map((tab) => <option key={tab}>{tab}</option>)}
        </select></label>}
        {table.linked_sheet && <button className="text-link" type="button" onClick={() => {
          if (!table.linked_sheet) return;
          setReference(table.linked_sheet); setGoogleSource('sheets');
          google.mutate({ source: 'sheets', reference: table.linked_sheet });
        }}>Use linked response Sheet</button>}
        <form className="grid gap-4 sm:grid-cols-2" onSubmit={(event) => { event.preventDefault(); check.mutate(); }}>
          {mappings.map(([name, label], index) => <label key={name}>{label}
            <select className={fieldClass} value={mapping[name] || ''} required={index < 2}
              onChange={(event) => setMapping({ ...mapping, [name]: event.target.value })}>
              <option value="">{index < 2 ? 'Choose a field' : 'Leave blank'}</option>
              {table.fields.map((field) => <option key={field.id} value={field.id}>{field.label}</option>)}
            </select></label>)}
          <div className="flex items-center gap-4 sm:col-span-2">
            <button className={buttonClass} disabled={busy || !table.rows.length}>Preview {table.rows.length} rows</button>
            <button type="button" className="text-link" onClick={() => setTable(undefined)}>Change source</button>
          </div>
        </form>
      </>}
      {preview && <>
        <p>{preview.length - waiting} ready to import · {waiting} need review · {preview.filter(({resume}) => resume === 'Resume missing').length} missing a resume</p>
        <ul className="max-h-80 divide-y divide-border overflow-y-auto">
          {preview.slice(previewOffset, previewOffset + 25).map((row) => <li className="py-2 text-sm" key={row.position}>
            <strong>{row.fields.display_name || 'Row ' + row.position}</strong> · {row.fields.email || 'Email missing'} · {row.fields.student_number || 'No USN'}
            <p className="text-text-secondary">{row.status === 'existing' ? 'Existing roster entry · ' : ''}{row.reason || row.resume}</p>
          </li>)}
        </ul>
        <div className="flex flex-wrap items-center gap-4">
          <button className="text-link" disabled={!previewOffset} onClick={() => setPreviewOffset(previewOffset - 25)}>Previous rows</button>
          <button className="text-link" disabled={previewOffset + 25 >= preview.length} onClick={() => setPreviewOffset(previewOffset + 25)}>Next rows</button>
          <button className="text-link" onClick={() => setPreview(undefined)}>Edit mapping</button>
          <button className={buttonClass} disabled={busy || waiting === preview.length} onClick={() => confirm.mutate()}>Confirm import</button>
        </div>
      </>}
    </section>
    <section className="card space-y-3 p-5">
      <h2 className="text-xl font-semibold">Import history</h2>
      {jobs.data?.imports.length === 0 && <p className="text-sm text-text-secondary">No imports yet.</p>}
      {jobs.data?.imports.map((job) => <div key={job.id} className="flex flex-wrap items-center gap-4">
        <button className="text-link" onClick={() => { setSelected(job.id); setOffset(0); }}>{sourceLabel[job.source]} · {new Date(job.created_at).toLocaleString()} · {job.status}</button>
        {!running(job.status) && <button className="text-link text-sm" disabled={action.isPending}
          onClick={() => action.mutate('/google/imports/' + job.id + '/retry')}>Retry</button>}
        {job.error && <p>{job.error}</p>}
      </div>)}
      {result.data && <div className="space-y-2 border-t border-border pt-3">
        <p role="status" className="text-sm">{result.data.processed}{result.data.total !== null ? ' / ' + result.data.total : ''} processed · {result.data.counts.imported ?? 0} imported · {(result.data.counts.review ?? 0) + (result.data.counts.failed ?? 0)} need review</p>
        <ul className="max-h-72 divide-y divide-border overflow-y-auto">
          {result.data.rows.map((row) => <li key={row.position} className="py-2 text-sm">{row.email || 'Row ' + row.position} · {row.status}{row.reason && ' · ' + row.reason}</li>)}
        </ul>
        <div className="flex gap-4">
          <button className="text-link" disabled={!offset} onClick={() => setOffset(offset - 100)}>Previous results</button>
          <button className="text-link" disabled={offset + 100 >= result.data.processed} onClick={() => setOffset(offset + 100)}>Next results</button>
        </div>
      </div>}
    </section>
  </div>;
}
