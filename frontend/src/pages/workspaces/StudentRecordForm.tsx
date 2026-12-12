import { buttonClass, fieldClass, type RosterStudent, type StudentRecordFields } from '../../services/workspace';
import { ActionError } from './WorkspaceLayout';

export default function StudentRecordForm({ student, busy, error, onSave, onCancel }: {
  student?: RosterStudent; busy: boolean; error: unknown; onSave: (record: StudentRecordFields) => void; onCancel: () => void;
}) {
  return <form className="card p-5 sm:p-6" onSubmit={(event) => {
    event.preventDefault();
    const values = new FormData(event.currentTarget);
    const field = (name: string) => String(values.get(name) ?? '').trim();
    const number = (name: string) => field(name) ? Number(field(name)) : null;
    onSave({
      email: field('email'), display_name: field('display_name'), student_number: field('student_number') || null,
      department: field('department') || null, active: values.has('active'), semester: number('semester'),
      year_of_study: number('year_of_study'), graduation_year: number('graduation_year'),
    });
  }}>
    <fieldset disabled={busy} className="grid min-w-0 gap-4 sm:grid-cols-2">
      <legend className="mb-3 text-lg font-semibold">{student ? 'Edit student record' : 'Add student'}</legend>
      <label className="text-sm font-medium">Full name<input name="display_name" className={fieldClass} required maxLength={120} defaultValue={student?.display_name ?? ''} /></label>
      <label className="text-sm font-medium">Institutional email<input name="email" type="email" className={fieldClass} required readOnly={!!student?.user_id} defaultValue={student?.email ?? ''} /></label>
      <label className="text-sm font-medium">USN<input name="student_number" className={fieldClass} maxLength={80} defaultValue={student?.student_number ?? ''} /></label>
      <label className="text-sm font-medium">Branch<input name="department" className={fieldClass} maxLength={120} defaultValue={student?.department ?? ''} /></label>
      <label className="text-sm font-medium">Semester<input name="semester" type="number" min={1} max={20} className={fieldClass} defaultValue={student?.semester ?? ''} /></label>
      <label className="text-sm font-medium">Year of study<input name="year_of_study" type="number" min={1} max={10} className={fieldClass} defaultValue={student?.year_of_study ?? ''} /></label>
      <label className="text-sm font-medium">Graduation year<input name="graduation_year" type="number" min={1900} max={2200} className={fieldClass} defaultValue={student?.graduation_year ?? ''} /></label>
      <label className="flex items-center gap-2 text-sm"><input name="active" type="checkbox" defaultChecked={student?.active ?? true} /> Active enrollment</label>
      <div className="space-y-3 sm:col-span-2">
        <ActionError error={error} />
        <div className="flex items-center gap-4">
          <button className={buttonClass}>{busy ? 'Saving…' : 'Save record'}</button>
          <button type="button" className="text-link text-sm" onClick={onCancel}>Cancel</button>
        </div>
      </div>
    </fieldset>
  </form>;
}
