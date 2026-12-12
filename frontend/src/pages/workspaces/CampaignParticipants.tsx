import { useEffect, useRef, useState } from 'react';
import { buttonClass, fieldClass } from '../../services/workspace';

export type Student = {
  id: string;
  name: string | null;
  number: string | null;
  email: string;
  branch: string | null;
  semester: number | null;
  year: number | null;
};

export type Invitation = {
  id: string;
  student_id: string;
  student: Student;
  enrolled: boolean;
  awaiting_verification?: boolean;
  delivery: string | null;
  revoked_at: string | null;
  expires_at: string;
  attempts: { attempt: number; status: string; match: { score_percent: number | null } }[];
};

type Operation = 'reminder' | 'resend' | 'revoke';

function groupByCohort<T>(items: T[], studentFor: (item: T) => Student) {
  const groups = new Map<string, { branch: string; year: number | null; semester: number | null; items: T[] }>();
  for (const item of items) {
    const student = studentFor(item);
    const branch = student.branch?.trim() || 'Branch not set';
    const key = JSON.stringify([branch, student.year, student.semester]);
    if (!groups.has(key)) groups.set(key, { branch, year: student.year, semester: student.semester, items: [] });
    groups.get(key)!.items.push(item);
  }
  return [...groups.entries()].sort(([, first], [, second]) =>
    first.branch.localeCompare(second.branch) ||
    (first.year ?? Infinity) - (second.year ?? Infinity) ||
    (first.semester ?? Infinity) - (second.semester ?? Infinity),
  );
}

function CohortName({ branch, year, semester }: { branch: string; semester: number | null; year: number | null }) {
  return <span>{branch} · {year == null ? 'Year not set' : `Year ${year}`} · {semester == null ? 'Semester not set' : `Semester ${semester}`}</span>;
}

function StudentIdentity({ student }: { student: Student }) {
  return <span className="min-w-0">
    <span className="block break-words font-medium">{student.name || student.number || student.email}</span>
    <span className="block break-words text-xs text-text-secondary">
      {[student.name && student.number, (student.name || student.number) && student.email].filter(Boolean).join(' · ')}
    </span>
  </span>;
}

function CohortCheckbox({ count, total, onChange }: { count: number; total: number; onChange: () => void }) {
  const checkbox = useRef<HTMLInputElement>(null);
  useEffect(() => {
    if (checkbox.current) checkbox.current.indeterminate = count > 0 && count < total;
  }, [count, total]);
  return <input ref={checkbox} type="checkbox" checked={count === total} onChange={onChange} className="mt-1 size-4 shrink-0" />;
}

export function InviteStudentsForm({ students, invitations, busy, onSubmit }: {
  students: Student[]; invitations: Invitation[]; busy: boolean; onSubmit: (studentIds: string[], days: number) => void;
}) {
  const [branch, setBranch] = useState('');
  const [year, setYear] = useState('');
  const [semester, setSemester] = useState('');
  const [search, setSearch] = useState('');
  const [selected, setSelected] = useState<Set<string>>(() => new Set());
  const invited = new Set(invitations.map((invitation) => invitation.student_id));
  const eligible = students.filter((student) => !invited.has(student.id));
  const branches = [...new Set(eligible.map((student) => student.branch?.trim()).filter(Boolean))].sort();
  const years = [...new Set(eligible.map((student) => student.year).filter((value) => value !== null))].sort((a, b) => a - b);
  const semesters = [...new Set(eligible.map((student) => student.semester).filter((value) => value !== null))].sort((a, b) => a - b);
  const term = search.trim().toLowerCase();
  const matches = eligible.filter((student) =>
    (!branch || student.branch?.trim() === branch) &&
    (!year || String(student.year) === year) &&
    (!semester || String(student.semester) === semester) &&
    (!term || [student.name, student.number, student.email].some((value) => value?.toLowerCase().includes(term))),
  );
  const selectedIds = eligible.filter((student) => selected.has(student.id)).map((student) => student.id);
  const allMatching = matches.length > 0 && matches.every((student) => selected.has(student.id));
  const toggleStudents = (rows: Student[], checked: boolean) => {
    setSelected((current) => {
      const next = new Set(current);
      for (const student of rows) {
        if (checked) next.add(student.id);
        else next.delete(student.id);
      }
      return next;
    });
  };

  if (!eligible.length) return <p className="rounded-lg border border-border p-4 text-sm text-text-secondary">
    {students.length ? 'All active students already have invitations for this campaign.' : 'There are no active students in this organization.'}
  </p>;

  return <form className="space-y-4" onSubmit={(event) => {
    event.preventDefault();
    if (selectedIds.length) onSubmit(selectedIds, Number(new FormData(event.currentTarget).get('days')));
  }}>
    <fieldset disabled={busy} className="space-y-4">
      <div className="grid gap-3 sm:grid-cols-3">
        <label className="sm:col-span-3">Search by name, USN, or email
          <input className={fieldClass} type="search" value={search} onChange={(event) => setSearch(event.target.value)} />
        </label>
        <label>Branch<select className={fieldClass} value={branch} onChange={(event) => setBranch(event.target.value)}>
          <option value="">All branches</option>
          {branches.map((value) => <option key={value}>{value}</option>)}
        </select></label>
        <label>Year<select className={fieldClass} value={year} onChange={(event) => setYear(event.target.value)}>
          <option value="">All years</option>
          {years.map((value) => <option key={value} value={value}>Year {value}</option>)}
        </select></label>
        <label>Semester<select className={fieldClass} value={semester} onChange={(event) => setSemester(event.target.value)}>
          <option value="">All semesters</option>
          {semesters.map((value) => <option key={value} value={value}>Semester {value}</option>)}
        </select></label>
      </div>
      <div className="flex flex-wrap items-center justify-between gap-3 text-sm">
        <p role="status">{matches.length} matching · <strong>{selectedIds.length} selected</strong></p>
        <div className="flex flex-wrap gap-4">
          {matches.length > 0 && <button type="button" className="text-link" onClick={() => toggleStudents(matches, !allMatching)}>
            {allMatching ? 'Deselect matching' : 'Select all matching'}
          </button>}
          {selectedIds.length > 0 && <button type="button" className="text-link" onClick={() => setSelected(new Set())}>Clear selection</button>}
        </div>
      </div>
      <div className="max-h-80 space-y-3 overflow-y-auto rounded-lg border border-border p-3">
        {!matches.length && <p className="p-2 text-sm text-text-secondary">No students match these filters.</p>}
        {groupByCohort(matches, (student) => student).map(([key, group]) => {
          const count = group.items.filter((student) => selected.has(student.id)).length;
          return <fieldset key={key} className="overflow-hidden rounded-lg border border-border">
            <label className="flex cursor-pointer items-start gap-3 bg-surface p-3 text-sm font-semibold">
              <CohortCheckbox count={count} total={group.items.length} onChange={() => toggleStudents(group.items, count !== group.items.length)} />
              <span><span className="sr-only">Select cohort </span><CohortName {...group} /> <span className="font-normal">({group.items.length})</span></span>
            </label>
            <ul className="divide-y divide-border">
              {group.items.map((student) => <li key={student.id}>
                <label className="flex cursor-pointer items-start gap-3 px-3 py-2 text-sm hover:bg-surface">
                  <input type="checkbox" checked={selected.has(student.id)} className="mt-1 size-4 shrink-0"
                    onChange={(event) => toggleStudents([student], event.target.checked)} />
                  <StudentIdentity student={student} />
                </label>
              </li>)}
            </ul>
          </fieldset>;
        })}
      </div>
      <label className="block max-w-xs">Invitation validity in days
        <input className={fieldClass} name="days" type="number" min={1} max={60} defaultValue={7} required />
      </label>
    </fieldset>
    <button className={buttonClass} disabled={busy || !selectedIds.length}>
      {busy ? 'Queuing invitations…' : 'Queue invitations'}
    </button>
  </form>;
}

export function InvitationRoster({ invitations, active, busy, onAction }: {
  invitations: Invitation[]; active: boolean; busy: boolean; onAction: (id: string, operation: Operation) => void;
}) {
  if (!invitations.length) return <p className="card p-5">No invitations yet.</p>;

  return <div className="space-y-3">
    {groupByCohort(invitations, (invitation) => invitation.student).map(([key, group]) => <section key={key} className="card overflow-hidden">
      <h3 className="flex flex-wrap items-center justify-between gap-2 border-b border-border px-4 py-3 text-sm font-semibold">
        <CohortName {...group} /><span className="text-xs font-normal text-text-secondary">{group.items.length} invited</span>
      </h3>
      <ul className="divide-y divide-border">
        {group.items.map((item) => <li key={item.id} className="flex flex-wrap items-start justify-between gap-3 px-4 py-3">
          <div className="min-w-0 space-y-1">
            <StudentIdentity student={item.student} />
            <p className="text-sm text-text-secondary">
              <span className="capitalize">{item.revoked_at ? 'revoked' : item.delivery || 'pending'}</span>
              {' · '}Expires {new Date(item.expires_at).toLocaleDateString()}
              {!item.enrolled && ' · Enrollment inactive'}
              {item.awaiting_verification && !item.revoked_at && ' · Awaiting email verification'}
            </p>
            <p className="text-sm text-text-secondary">{item.attempts.map((attempt) =>
              `#${attempt.attempt} ${attempt.status}${attempt.match.score_percent == null ? '' : ` · resume match ${attempt.match.score_percent}%`}`,
            ).join(' / ') || 'No attempts'}</p>
          </div>
          <div className="flex flex-wrap gap-3 text-sm">
            {(['reminder', 'resend', 'revoke'] as const).map((operation) => <button key={operation} type="button"
              className="text-link capitalize disabled:opacity-50"
              disabled={busy || (operation === 'revoke' ? !!item.revoked_at
                : !active || !item.enrolled || (operation === 'reminder' && !!item.revoked_at))}
              onClick={() => onAction(item.id, operation)}>{operation}</button>)}
          </div>
        </li>)}
      </ul>
    </section>)}
  </div>;
}
