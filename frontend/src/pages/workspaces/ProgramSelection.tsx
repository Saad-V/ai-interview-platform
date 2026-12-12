import { useState } from 'react';
import { fieldClass } from '../../services/workspace';

export type RosterOption = { id: string; name: string; email: string; student_number: string | null; department: string | null; graduation_year: number | null; semester: number | null };
export type Cohort = { id: string; name: string; member_ids: string[]; definition: {
  department: string; graduation_year: number | null; semester: number | null; student_ids: string[];
} };
export type Planning = { students: RosterOption[]; cohorts: Cohort[]; format: string; rubric: Record<string, number>; rubric_version: string };

export default function ProgramSelection({ students, cohorts = [], selected, onChange }: {
  students: RosterOption[]; cohorts?: Cohort[]; selected: string[]; onChange: (selected: string[]) => void;
}) {
  const [term, setTerm] = useState('');
  const [department, setDepartment] = useState('');
  const [year, setYear] = useState('');
  const [semester, setSemester] = useState('');
  const [cohort, setCohort] = useState('');
  const ids = new Set(selected);
  const included = new Set(cohorts.find((item) => item.id === cohort)?.member_ids);
  const departments = [...new Set(students.flatMap((student) => student.department ? [student.department] : []))].sort();
  const years = [...new Set(students.flatMap((student) => student.graduation_year ? [student.graduation_year] : []))].sort();
  const semesters = [...new Set(students.flatMap((student) => student.semester ? [student.semester] : []))].sort((a, b) => a - b);
  const matches = students.filter((student) => (!cohort || included.has(student.id))
    && (!department || student.department === department)
    && (!year || String(student.graduation_year) === year)
    && (!semester || String(student.semester) === semester)
    && [student.name, student.email, student.student_number].some((value) => value?.toLowerCase().includes(term.trim().toLowerCase())));
  function toggle(values: string[], checked: boolean) {
    for (const id of values) {
      if (checked) ids.add(id); else ids.delete(id);
    }
    onChange([...ids]);
  }
  return <div className="space-y-3">
    <div className="grid gap-3 sm:grid-cols-2">
      {cohorts.length > 0 && <label>Cohort<select className={fieldClass} value={cohort} onChange={(event) => setCohort(event.target.value)}>
        <option value="">All students</option>{cohorts.map((item) => <option key={item.id} value={item.id}>{item.name} ({item.member_ids.length})</option>)}
      </select></label>}
      <label>Search by name, email, or USN<input type="search" className={fieldClass} value={term} onChange={(event) => setTerm(event.target.value)} /></label>
      <label>Department<select className={fieldClass} value={department} onChange={(event) => setDepartment(event.target.value)}>
        <option value="">All departments</option>{departments.map((value) => <option key={value}>{value}</option>)}
      </select></label>
      <label>Graduation year<select className={fieldClass} value={year} onChange={(event) => setYear(event.target.value)}>
        <option value="">All years</option>{years.map((value) => <option key={value}>{value}</option>)}
      </select></label>
      <label>Semester<select className={fieldClass} value={semester} onChange={(event) => setSemester(event.target.value)}>
        <option value="">All semesters</option>{semesters.map((value) => <option key={value}>{value}</option>)}
      </select></label>
    </div>
    <div className="flex flex-wrap items-center justify-between gap-3 text-sm">
      <p role="status">{matches.length} matching · <strong>{selected.length} selected</strong></p>
      <div className="flex gap-4">
        <button type="button" className="text-link" disabled={!matches.length} onClick={() => toggle(matches.map((student) => student.id), true)}>Select all matching</button>
        <button type="button" className="text-link" disabled={!selected.length} onClick={() => onChange([])}>Clear selection</button>
      </div>
    </div>
    <ul className="max-h-60 divide-y divide-border overflow-y-auto rounded-lg border border-border">
      {!matches.length && <li className="p-3 text-sm text-text-secondary">No students match the filters.</li>}
      {matches.map((student) => <li key={student.id}><label className="flex items-start gap-3 p-3">
        <input type="checkbox" checked={ids.has(student.id)} onChange={(event) => toggle([student.id], event.target.checked)} />
        <span className="min-w-0 break-words">{student.name}<br /><span className="text-sm text-text-secondary">{student.student_number || student.email}</span></span>
      </label></li>)}
    </ul>
  </div>;
}
