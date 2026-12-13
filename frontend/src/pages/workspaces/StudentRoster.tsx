import { useState, type FormEvent } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { ChevronRight, Search } from 'lucide-react';
import { Link, useLocation } from 'react-router-dom';
import api from '../../services/api';
import { buttonClass, fieldClass, type StudentRecordFields, type StudentRosterPage, type Workspace } from '../../services/workspace';
import { ActionError } from './WorkspaceLayout';
import RosterTemplateDownload from './RosterTemplateDownload';
import StudentRecordForm from './StudentRecordForm';

type RosterState = { search: string; offset: number; department?: string; graduationYear?: string };
export type StudentRosterLocation = { roster?: RosterState };
const pageSize = 25;
const columnLayout = 'lg:grid-cols-[minmax(0,1.8fr)_minmax(0,1fr)_minmax(0,1fr)_5rem_4.5rem_5.5rem]';

export default function StudentRoster({ org, userId }: { org: Workspace; userId: string }) {
  const location = useLocation();
  const previous = (location.state as StudentRosterLocation | null)?.roster;
  const [search, setSearch] = useState(previous?.search ?? '');
  const [input, setInput] = useState(search);
  const [offset, setOffset] = useState(previous?.offset ?? 0);
  const [department, setDepartment] = useState(previous?.department ?? '');
  const [graduationYear, setGraduationYear] = useState(previous?.graduationYear ?? '');
  const [adding, setAdding] = useState(false);
  const client = useQueryClient();
  const key = ['organization-students', userId, org.id];
  const create = useMutation({
    mutationFn: (record: StudentRecordFields) => api.post(`/organizations/${org.id}/students`, record),
    onSuccess: async () => {
      setAdding(false);
      setSearch('');
      setInput('');
      setOffset(0);
      await Promise.all([
        client.invalidateQueries({ queryKey: key }),
        client.invalidateQueries({ queryKey: ['organization-onboarding', userId, org.id] }),
        client.invalidateQueries({ queryKey: ['organization-dashboard', userId, org.id] }),
      ]);
    },
  });
  const students = useQuery({
    queryKey: [...key, search, department, graduationYear, offset],
    queryFn: async ({ signal }) => (await api.get<StudentRosterPage>(`/organizations/${org.id}/students`, {
      signal, params: { q: search, department: department || undefined, graduation_year: graduationYear || undefined, offset, limit: pageSize },
    })).data,
    placeholderData: (previousPage) => previousPage,
  });

  function submit(event: FormEvent) {
    event.preventDefault();
    setOffset(0);
    setSearch(input.trim());
  }

  return <section className="section-rule space-y-5" aria-labelledby="student-roster-title">
    <header className="flex flex-wrap items-start justify-between gap-4">
      <div>
        <h2 id="student-roster-title" className="text-xl font-semibold">Student roster</h2>
        <p className="mt-1 text-sm text-text-secondary">Select a student to open their academic record.</p>
        <div className="mt-2 flex flex-wrap items-center gap-3">
          <Link className="text-link text-sm" to={`/organization/${org.slug}/imports`}>Import students</Link>
          <RosterTemplateDownload />
        </div>
      </div>
      {org.can_manage_members && !adding && <button type="button" className={buttonClass} onClick={() => {
        create.reset();
        setAdding(true);
      }}>Add student</button>}
    </header>
    <div className="card flex flex-wrap items-end gap-4 p-4 sm:p-5">
      <form onSubmit={submit} className="flex w-full flex-wrap items-end gap-2 lg:w-auto lg:flex-1">
        <label className="min-w-[11rem] flex-1 text-sm font-medium">Search by name, USN, or email
          <input className={`${fieldClass} mt-1`} type="search" value={input} maxLength={120}
            onChange={(event) => setInput(event.target.value)} />
        </label>
        <button className="secondary-action"><Search size={16} aria-hidden="true" /> Search</button>
        {search && <button type="button" className="text-link py-2 text-sm" onClick={() => {
          setInput('');
          setSearch('');
          setOffset(0);
        }}>Clear</button>}
      </form>
      <label className="min-w-36 flex-1 text-sm lg:max-w-48">Department
        <select className={fieldClass} value={department} onChange={(event) => { setDepartment(event.target.value); setOffset(0); }}>
          <option value="">All departments</option>
          {students.data?.departments.map((value) => <option key={value}>{value}</option>)}
        </select>
      </label>
      <label className="min-w-36 flex-1 text-sm lg:max-w-44">Graduation year
        <select className={fieldClass} value={graduationYear} onChange={(event) => { setGraduationYear(event.target.value); setOffset(0); }}>
          <option value="">All years</option>
          {students.data?.graduation_years.map((value) => <option key={value}>{value}</option>)}
        </select>
      </label>
    </div>
    {adding && <StudentRecordForm busy={create.isPending} error={create.error} onSave={create.mutate} onCancel={() => setAdding(false)} />}
    {students.isPending && <p role="status" className="text-sm">Loading students…</p>}
    <ActionError error={students.error} />
    {students.data?.items.length === 0 && <p className="text-sm text-text-secondary">
      {search || department || graduationYear ? 'No students match these filters.' : 'No students enrolled yet.'}
    </p>}
    {!!students.data?.items.length && <>
      <p role="status" className="text-sm text-text-secondary">
        {students.isPlaceholderData ? 'Updating student results…' : `Showing students ${offset + 1}–${offset + students.data.items.length}`}
      </p>
      <div aria-hidden="true" className={`hidden gap-3 border-y border-border px-3 py-3 text-sm font-semibold text-text-secondary lg:grid ${columnLayout}`}>
        <span>Student</span><span>USN</span><span>Branch</span><span>Semester</span><span>Year</span><span>Status</span>
      </div>
      <ul className="divide-y divide-border">
        {students.data.items.map((student) => <li key={student.id}>
          <Link to={`/organization/${org.slug}/students/${student.id}`} state={{ roster: { search, offset, department, graduationYear } }}
            className={`workspace-row grid grid-cols-2 items-start gap-x-3 gap-y-2 rounded-md px-3 py-4 text-sm no-underline ${columnLayout}`}>
            <span className="col-span-2 min-w-0 lg:col-span-1">
              <span className="flex items-center gap-1 font-semibold">
                <span className="min-w-0 break-words">{student.display_name || student.email}</span>
                <ChevronRight size={14} aria-hidden="true" className="shrink-0 text-text-secondary" />
              </span>
              {student.display_name && <span className="block text-sm text-text-secondary [overflow-wrap:anywhere]">{student.email}</span>}
              <span className="block text-xs text-text-secondary">{student.has_resume ? 'Resume on file' : 'Resume missing'}</span>
            </span>
            {([
              ['USN', student.student_number],
              ['Branch', student.department],
              ['Semester', student.semester],
              ['Year', student.year_of_study],
              ['Status', !student.active ? 'Inactive' : student.user_id ? 'Active' : 'Awaiting account'],
            ] as const).map(([label, value]) => <span key={label} className="min-w-0 break-words">
              <span className="block text-xs text-text-secondary lg:sr-only">{label}</span>{value ?? '—'}
            </span>)}
          </Link>
        </li>)}
      </ul>
    </>}
    {(offset > 0 || students.data?.next_offset != null) && <div className="flex flex-wrap gap-4 text-sm">
      <button type="button" className="text-link disabled:opacity-50" disabled={offset === 0 || students.isFetching}
        onClick={() => setOffset(Math.max(0, offset - pageSize))}>Previous</button>
      <button type="button" className="text-link disabled:opacity-50" disabled={students.data?.next_offset == null || students.isFetching}
        onClick={() => setOffset(students.data?.next_offset ?? offset)}>Next</button>
    </div>}
  </section>;
}
