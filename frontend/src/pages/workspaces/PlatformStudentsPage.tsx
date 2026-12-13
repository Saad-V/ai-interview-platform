import { useState, type FormEvent } from 'react';
import { useQuery } from '@tanstack/react-query';
import { Search } from 'lucide-react';
import { Link } from 'react-router-dom';
import api from '../../services/api';
import { fieldClass, useWorkspaceContext, type RosterStudent } from '../../services/workspace';
import { ActionError } from './WorkspaceLayout';

type StudentEntry = RosterStudent & { organization_name: string; created_at: string };
const pageSize = 25;
const columns = 'gap-x-3 gap-y-3 xl:grid-cols-[minmax(0,1.45fr)_minmax(0,.85fr)_minmax(0,1fr)_minmax(0,.9fr)_minmax(0,.65fr)_minmax(0,.7fr)_minmax(0,1fr)_minmax(0,1fr)]';

export default function PlatformStudentsPage() {
  const access = useWorkspaceContext();
  const [input, setInput] = useState('');
  const [search, setSearch] = useState('');
  const [offset, setOffset] = useState(0);
  const students = useQuery({
    queryKey: ['platform-students', access.user_id, search, offset],
    enabled: access.platform_admin,
    queryFn: async ({ signal }) => (await api.get<StudentEntry[]>('/platform/students', {
      signal, params: { q: search, offset, limit: pageSize + 1 },
    })).data,
  });
  if (!access.platform_admin) return <h1 className="editorial text-4xl">Platform access required</h1>;
  const rows = students.data?.slice(0, pageSize) ?? [];
  const hasMore = (students.data?.length ?? 0) > pageSize;

  function submit(event: FormEvent) {
    event.preventDefault();
    setSearch(input.trim());
    setOffset(0);
  }

  return <div className="swiss-page workspace-tool">
    <header className="flex flex-wrap justify-between gap-4">
      <div>
        <h1 className="editorial">Students</h1>
        <p className="mt-2 text-sm text-text-secondary">Look up student enrollments across organizations.</p>
      </div>
      <Link className="text-link text-sm" to="/platform/accounts">View sign-in accounts</Link>
    </header>
    <form className="card flex flex-wrap items-end gap-3 p-5" onSubmit={submit}>
      <label className="w-full text-sm font-medium sm:max-w-md">Name, email, USN, or organization
        <input className={fieldClass} type="search" maxLength={320} value={input} onChange={(event) => setInput(event.target.value)} />
      </label>
      <button className="primary-action"><Search size={16} aria-hidden="true" /> Search</button>
      {search && <button className="text-link text-sm" type="button" onClick={() => { setInput(''); setSearch(''); setOffset(0); }}>Clear search</button>}
    </form>
    <ActionError error={students.error} />
    {students.isPending && <p role="status">Loading student records…</p>}
    {students.isSuccess && rows.length === 0 && <p role="status" className="text-text-secondary">No matching student records.</p>}
    {rows.length > 0 && <section className="card space-y-3 p-5 sm:p-6" aria-label="Student results">
      <p role="status" className="text-sm text-text-secondary">Showing records {offset + 1}–{offset + rows.length}</p>
      <div aria-hidden="true" className={`hidden border-b border-border pb-3 text-sm font-semibold text-text-secondary xl:grid ${columns}`}>
        <span>Student</span><span>Organization</span><span>Academic details</span><span>Status</span>
        <span>Graduation year</span><span>Record created</span><span>Record ID</span><span>Account ID</span>
      </div>
      <ul className="divide-y divide-border">
        {rows.map((student) => <li key={student.id} className="py-5 text-sm">
          <div className={`grid sm:grid-cols-2 ${columns}`}>
            <div>
              <h2 className="font-semibold">{student.display_name || student.email}</h2>
              {student.display_name && <p className="text-text-secondary">{student.email}</p>}
              {student.student_number && <p className="text-text-secondary">USN {student.student_number}</p>}
            </div>
            <p><span className="block font-medium text-text-secondary xl:sr-only">Organization</span>{student.organization_name}</p>
            <div>
              <p className="font-medium text-text-secondary xl:sr-only">Academic details</p>
              <p>{student.department || 'Branch unassigned'}</p>
              <p className="text-text-secondary">Semester {student.semester ?? '—'} · Year {student.year_of_study ?? '—'}</p>
            </div>
            <div>
              <p className="font-medium text-text-secondary xl:sr-only">Status</p>
              <p>{!student.active ? 'Inactive' : student.user_id ? 'Active' : 'Awaiting account'}</p>
              <p className="text-text-secondary">{student.has_resume ? 'Resume on file' : 'Resume missing'}</p>
            </div>
            <p><span className="block font-medium text-text-secondary xl:sr-only">Graduation year</span>{student.graduation_year ?? 'Unassigned'}</p>
            <p>
              <span className="block font-medium text-text-secondary xl:sr-only">Record created</span>
              <time dateTime={student.created_at}>{new Date(student.created_at).toLocaleDateString(undefined, { dateStyle: 'medium' })}</time>
            </p>
            <p className="min-w-0">
              <span className="block font-medium text-text-secondary xl:sr-only">Record ID</span>
              <span className="text-text-secondary [overflow-wrap:anywhere]">{student.id}</span>
            </p>
            <p className="min-w-0">
              <span className="block font-medium text-text-secondary xl:sr-only">Account ID</span>
              <span className="text-text-secondary [overflow-wrap:anywhere]">{student.user_id ?? 'No linked account'}</span>
            </p>
          </div>
        </li>)}
      </ul>
    </section>}
    {(offset > 0 || hasMore) && <div className="flex flex-wrap gap-3 text-sm">
      <button type="button" className="secondary-action" disabled={offset === 0} onClick={() => setOffset(offset - pageSize)}>Previous</button>
      <button type="button" className="secondary-action" disabled={!hasMore} onClick={() => setOffset(offset + pageSize)}>Next</button>
    </div>}
  </div>;
}
