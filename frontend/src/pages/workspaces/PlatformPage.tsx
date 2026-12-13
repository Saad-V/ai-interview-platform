import { useRef, useState, type FormEvent } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { Link } from 'react-router-dom';
import api from '../../services/api';
import { ActionError, Metrics } from './WorkspaceLayout';
import { buttonClass, downloadDocument, errorMessage, fieldClass, useWorkspaceContext, validationIssues, type Organization } from '../../services/workspace';

type PlatformStats = {
  organizations: number;
  active_organizations: number;
  total_students: number;
  active_students: number;
  interviews: number;
  completed_interviews: number;
};

const fieldsInOrder = ['name', 'kind'] as const;
type OrganizationField = typeof fieldsInOrder[number];
type FieldErrors = Partial<Record<OrganizationField, string>>;
type DirectoryEntry = Organization & { created_at: string; owner_emails: string[]; active_student_count: number };
const kindLabels: Record<Organization['kind'], string> = {
  academic: 'Academic institution',
  company: 'Company',
  training: 'Training organization',
};
const directoryColumns = 'gap-x-3 gap-y-3 xl:grid-cols-[minmax(0,1.4fr)_minmax(0,1.3fr)_minmax(0,.75fr)_minmax(0,1fr)_minmax(0,.7fr)_minmax(0,1fr)_minmax(0,1.15fr)_minmax(0,.75fr)]';

export default function PlatformPage() {
  const { user_id, platform_admin, organizations: myWorkspaces } = useWorkspaceContext();
  const client = useQueryClient();
  const queryKey = ['platform-organizations', user_id];
  const statisticsKey = ['platform-dashboard', user_id];
  const [view, setView] = useState<'current' | 'deleted'>('current');
  const [search, setSearch] = useState('');
  const [confirmDelete, setConfirmDelete] = useState<Organization | null>(null);
  const [editing, setEditing] = useState<Organization | null>(null);
  const [fieldErrors, setFieldErrors] = useState<FieldErrors>({});
  const [formError, setFormError] = useState('');
  const [notice, setNotice] = useState('');
  const formRef = useRef<HTMLFormElement>(null);
  const organizations = useQuery({
    queryKey, enabled: platform_admin,
    queryFn: async ({ signal }) => (await api.get<DirectoryEntry[]>('/platform/organizations', { signal, params: { include_deleted: true } })).data,
  });
  const stats = useQuery({
    queryKey: statisticsKey, enabled: platform_admin,
    queryFn: async ({ signal }) => (await api.get<PlatformStats>('/platform/dashboard', { signal })).data,
  });
  async function refreshDirectory() {
    await Promise.all([
      client.invalidateQueries({ queryKey }),
      client.invalidateQueries({ queryKey: statisticsKey }),
      client.invalidateQueries({ queryKey: ['workspace-access', user_id] }),
    ]);
  }

  const save = useMutation({
    mutationFn: ({ id, fields }: { id: string; fields: Record<string, unknown> }) =>
      api.patch<Organization>(`/platform/organizations/${id}`, fields),
    onSuccess: refreshDirectory,
  });
  const lifecycle = useMutation({
    mutationFn: async ({ organization, action }: { organization: Organization; action: 'delete' | 'restore' | 'activate' }) => {
      const endpoint = `/platform/organizations/${organization.id}`;
      if (action === 'delete') await api.delete(endpoint);
      if (action === 'restore') await api.post(`${endpoint}/restore`);
      if (action === 'activate') await api.patch(endpoint, { active: true });
    },
    onSuccess: async (_, { organization, action }) => {
      setConfirmDelete(null);
      if (editing?.id === organization.id) {
        setEditing(null);
      }
      if (action === 'restore') setView('current');
      const result = action === 'delete' ? 'moved to Deleted' : action === 'restore' ? 'restored as suspended' : 'activated';
      setNotice(`${organization.name} ${result}.`);
      await refreshDirectory();
    },
  });
  const support = useMutation({
    mutationFn: (grant: string) => downloadDocument(`/platform/resume-support/${encodeURIComponent(grant)}`, 'support-resume'),
  });

  function showErrors(errors: FieldErrors, message = '') {
    setFieldErrors(errors);
    setFormError(message);
    const first = fieldsInOrder.find((field) => errors[field]);
    if (first) {
      requestAnimationFrame(() => {
        const input = formRef.current?.elements.namedItem(first);
        if (input instanceof HTMLElement) input.focus();
      });
    }
  }

  function clearField(field: OrganizationField) {
    if (fieldErrors[field]) setFieldErrors((previous) => ({ ...previous, [field]: undefined }));
    if (notice) setNotice('');
  }

  function fieldProps(name: OrganizationField, hint?: string) {
    return {
      id: `organization-${name}`, name,
      className: `${fieldClass} mt-1`,
      'aria-invalid': fieldErrors[name] ? true : undefined,
      'aria-describedby': fieldErrors[name] ? `organization-${name}-error` : hint,
      onChange: () => clearField(name),
    };
  }

  function feedback(field: OrganizationField, hint?: string) {
    const error = fieldErrors[field];
    if (!error && !hint) return null;
    return <p id={`organization-${field}-${error ? 'error' : 'hint'}`}
      className={`mt-1 text-sm ${error ? 'font-medium text-danger' : 'text-text-secondary'}`}>{error ?? hint}</p>;
  }

  function openForm(organization: Organization) {
    showErrors({});
    setNotice('');
    setConfirmDelete(null);
    setEditing(organization);
    requestAnimationFrame(() => {
      formRef.current?.scrollIntoView({ block: 'start' });
      document.getElementById('organization-name')?.focus({ preventScroll: true });
    });
  }

  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!editing) return;
    const data = new FormData(event.currentTarget);
    const name = String(data.get('name') ?? '').trim();
    setNotice('');
    if (!name || name.length > 160) {
      showErrors({ name: 'Enter an organization name of 1–160 characters.' });
      return;
    }
    showErrors({});
    save.mutate({
      id: editing.id,
      fields: { name, kind: data.get('kind'), active: data.has('active') },
    }, {
      onSuccess: () => {
        setEditing(null);
        setNotice(`${name} updated.`);
      },
      onError: (error) => {
        const fieldMessages: FieldErrors = {};
        const otherMessages = [];
        for (const issue of validationIssues(error)) {
          const field = fieldsInOrder.find((name) => name === issue.field);
          if (field) fieldMessages[field] = issue.message;
          else otherMessages.push(issue.message);
        }
        showErrors(fieldMessages, Object.keys(fieldMessages).length ? otherMessages.join(' ') : errorMessage(error));
      },
    });
  }

  if (!platform_admin) return <h1 className="editorial text-4xl">Platform access required</h1>;

  const directory = organizations.data ?? [];
  const searchTerm = search.trim().toLowerCase();
  const visible = directory.filter((organization) => Boolean(organization.deleted_at) === (view === 'deleted')
    && [organization.name, organization.slug, organization.id, organization.website, ...(organization.owner_emails ?? [])]
      .some((value) => value?.toLowerCase().includes(searchTerm)));
  const workspaceIds = new Set(myWorkspaces.filter((workspace) => workspace.role !== 'student').map(({ id }) => id));
  const changing = save.isPending || lifecycle.isPending;
  return (
    <div className="swiss-page workspace-tool">
      <header className="flex flex-wrap items-end justify-between gap-4">
        <div>
          <h1 className="editorial text-4xl sm:text-5xl">Platform organizations</h1>
          <p className="mt-2 text-sm text-text-secondary">Find organizations, their owners, and workspace details.</p>
        </div>
        <Link className="text-link text-sm" to="/platform/accounts">View account directory</Link>
      </header>
      {notice && <p className="rounded-lg border border-border bg-surface p-4 text-sm font-semibold" role="status">{notice}</p>}
      {editing && <form ref={formRef} className="card scroll-mt-28 p-6" onSubmit={submit} noValidate>
        <fieldset className="grid gap-x-6 gap-y-5 sm:grid-cols-2" disabled={save.isPending} key={editing.id}>
          <legend className="mb-4 text-xl font-semibold">Edit {editing.name}</legend>
          <div>
            <label className="text-sm font-medium" htmlFor="organization-name">Organization name</label>
            <input {...fieldProps('name')} defaultValue={editing.name} maxLength={160} required />
            {feedback('name')}
          </div>
          <div>
            <label className="text-sm font-medium" htmlFor="organization-kind">Organization type</label>
            <select {...fieldProps('kind')} defaultValue={editing.kind}>
              <option value="academic">Academic institution</option><option value="company">Company</option>
              <option value="training">Training institution</option>
            </select>
            {feedback('kind')}
          </div>
          <label className="flex items-center gap-2 text-sm"><input type="checkbox" name="active" defaultChecked={editing.active} /> Active</label>
          {formError && <p className="action-error sm:col-span-2" role="alert">{formError}</p>}
          <div className="flex flex-wrap items-center gap-4 sm:col-span-2">
            <button className={buttonClass}>{save.isPending ? 'Saving…' : 'Save changes'}</button>
            <button className="text-link text-sm" type="button" onClick={() => { setEditing(null); showErrors({}); }}>Cancel</button>
          </div>
        </fieldset>
      </form>}
      <section className="card space-y-4 p-5 sm:p-6" aria-labelledby="organization-directory">
        <div className="flex flex-wrap items-end justify-between gap-3">
          <h2 id="organization-directory" className="text-xl font-semibold">Organizations</h2>
          <div className="flex flex-wrap gap-2" aria-label="Filter organizations">
            {(['current', 'deleted'] as const).map((value) => <button key={value} type="button" disabled={changing}
              aria-pressed={view === value}
              className={`secondary-action ${view === value ? 'bg-primary-muted font-semibold text-text-primary' : 'bg-background'}`}
              onClick={() => { setView(value); setConfirmDelete(null); lifecycle.reset(); }}>
              {value === 'current' ? 'Current' : 'Deleted'}
            </button>)}
          </div>
        </div>
        <label className="block max-w-md text-sm font-medium">Search organizations
          <input className={`${fieldClass} mt-1`} type="search" placeholder="Name, owner email, website, slug, or ID"
            value={search} onChange={(event) => setSearch(event.target.value)} />
        </label>
        {view === 'deleted' && <p className="text-sm text-text-secondary">Deleted workspaces are hidden from members. Restore one here to make it available for reactivation.</p>}
        {organizations.isPending && <p role="status">Loading organizations…</p>}
        <ActionError error={organizations.error ?? lifecycle.error} />
        {organizations.isSuccess && visible.length === 0 && <p className="text-sm text-text-secondary">
          {search.trim() ? 'No organizations match your search.' : view === 'deleted' ? 'No deleted organizations.' : 'No current organizations. Organizations appear here after self-service signup.'}
        </p>}
        {visible.length > 0 && <p role="status" className="text-sm text-text-secondary">
          {visible.length.toLocaleString()} {visible.length === 1 ? 'organization' : 'organizations'}
        </p>}
        {visible.length > 0 && <div aria-hidden="true" className={`${directoryColumns} hidden border-b border-border pb-3 text-sm font-semibold text-text-secondary xl:grid`}>
          <span>Organization</span><span>Owner email</span><span>Status</span><span>Website</span>
          <span>Created</span><span>Workspace ID</span><span>Institution details</span><span>Manage</span>
        </div>}
        <ul className="divide-y divide-border">
          {visible.map((org) => <li className="py-5" key={org.id}>
            <div className={`grid sm:grid-cols-2 ${directoryColumns}`}>
              <div className="min-w-0">
                <h3 className="font-semibold">{org.name}</h3>
                <p className="text-sm text-text-secondary">{kindLabels[org.kind]}</p>
                <p className="text-sm text-text-secondary">{org.slug}</p>
              </div>
              <div className="min-w-0 text-sm">
                <p className="font-medium text-text-secondary xl:sr-only">Owner email</p>
                {org.owner_emails?.length ? <ul>
                  {org.owner_emails.map((email) => <li key={email}>{email}</li>)}
                </ul> : <p className="text-text-secondary">No active owner</p>}
              </div>
              <div className="text-sm">
                <p className="font-medium">{org.deleted_at ? 'Deleted' : org.active ? 'Active' : 'Suspended'}</p>
                <p className="text-text-secondary">{org.active_student_count?.toLocaleString() ?? '—'} active students</p>
              </div>
              <p className="min-w-0 text-sm">
                <span className="block font-medium text-text-secondary xl:sr-only">Website</span>
                <span className="text-text-secondary">{org.website || 'Not provided'}</span>
              </p>
              <p className="text-sm">
                <span className="block font-medium text-text-secondary xl:sr-only">Created</span>
                {org.created_at ? <time dateTime={org.created_at}>{new Date(org.created_at).toLocaleDateString(undefined, { dateStyle: 'medium' })}</time> : 'Unavailable'}
              </p>
              <p className="min-w-0 text-sm">
                <span className="block font-medium text-text-secondary xl:sr-only">Workspace ID</span>
                <span className="text-text-secondary [overflow-wrap:anywhere]">{org.id}</span>
              </p>
              <p className="min-w-0 text-sm">
                <span className="block font-medium text-text-secondary xl:sr-only">Institution details</span>
                <span className="whitespace-pre-wrap text-text-secondary">{org.institution_details || 'Not provided'}</span>
              </p>
              <div className="flex flex-wrap items-start content-start gap-x-3 gap-y-2 text-sm">
                {org.deleted_at
                  ? <button className="text-link" type="button" disabled={changing} onClick={() => lifecycle.mutate({ organization: org, action: 'restore' })}>Restore</button>
                  : <>
                    {org.active && workspaceIds.has(org.id) && <Link className="text-link" to={`/organization/${org.slug}`}>Open workspace</Link>}
                    {!org.active && <button className="text-link" type="button" disabled={changing} onClick={() => lifecycle.mutate({ organization: org, action: 'activate' })}>Activate</button>}
                    <button className="text-link" type="button" disabled={changing} aria-label={`Edit ${org.name}`} onClick={() => openForm(org)}>Edit</button>
                    <button className="text-link text-danger" type="button" disabled={changing} aria-label={`Delete ${org.name}`}
                      onClick={() => { lifecycle.reset(); setConfirmDelete(org); }}>Delete</button>
                  </>}
              </div>
            </div>
            {confirmDelete?.id === org.id && <div className="mt-3 space-y-3 rounded-lg border border-danger-line bg-danger-surface p-4 text-sm" role="group" aria-label={`Delete ${org.name}`}>
              <p>Move <strong>{org.name}</strong> to Deleted? Members will lose workspace access. Interviews, billing, and membership history will be kept.</p>
              <div className="flex flex-wrap items-center gap-4">
                <button className="min-h-11 rounded-md bg-danger px-3 py-2 font-medium text-on-danger disabled:opacity-50" type="button"
                  disabled={changing} onClick={() => lifecycle.mutate({ organization: org, action: 'delete' })}>Delete organization</button>
                <button className="text-link" type="button" disabled={lifecycle.isPending} onClick={() => setConfirmDelete(null)}>Cancel deletion</button>
              </div>
            </div>}
          </li>)}
        </ul>
      </section>
      <details className="card space-y-4 p-5 sm:p-6">
        <summary className="cursor-pointer font-semibold">Platform statistics and support</summary>
        <ActionError error={stats.error} />
        {stats.data && <Metrics values={{
          'Current organizations': stats.data.organizations, 'Active organizations': stats.data.active_organizations,
          'Historical student enrollments': stats.data.total_students, 'Completed interviews': stats.data.completed_interviews,
        }} />}
        <form className="max-w-xl space-y-3 border-t border-border pt-4" onSubmit={(event) => {
          event.preventDefault();
          support.mutate(String(new FormData(event.currentTarget).get('grant')).trim());
        }}>
          <h2 className="text-xl font-semibold">Approved resume support</h2>
          <label>Support grant ID<input className={fieldClass} name="grant" required /></label>
          <button className={buttonClass} disabled={support.isPending}>Download approved resume</button>
          <ActionError error={support.error} />
        </form>
      </details>
    </div>
  );
}
