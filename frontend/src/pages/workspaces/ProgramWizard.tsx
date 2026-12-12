import { useState } from 'react';
import { useQuery } from '@tanstack/react-query';
import api from '../../services/api';
import { buttonClass, fieldClass } from '../../services/workspace';
import { ActionError } from './WorkspaceLayout';
import ProgramSelection, { type Planning } from './ProgramSelection';

type Review = { estimated_credits: number; students: { id: string; name: string; resume: string | null; parsing_status: string | null;
  match: { score_percent: number | null } | null }[] };
const steps = ['Job details', 'Interview configuration', 'Participants', 'Review'];

export default function ProgramWizard({ endpoint, userId, busy, onSave }: {
  endpoint: string; userId: string; busy: boolean; onSave: (data: FormData) => void;
}) {
  const [step, setStep] = useState(0);
  const [job, setJob] = useState({ name: '', company: '', role: '', file: undefined as File | undefined });
  const [settings, setSettings] = useState({
    duration_minutes: '30', difficulty: 'MEDIUM', max_attempts: '1', required_skills: '', preferred_skills: '', criteria: '',
  });
  const [participants, setParticipants] = useState<string[]>([]);
  const planning = useQuery({
    queryKey: ['program-planning', userId, endpoint],
    queryFn: async ({ signal }) => (await api.get<Planning>(endpoint + '/program-planning', { signal })).data,
  });
  const review = useQuery({
    queryKey: ['program-review', userId, endpoint, participants, settings], enabled: step === 3,
    queryFn: async ({ signal }) => (await api.post<Review>(endpoint + '/program-planning/review', {
      student_ids: participants, required_skills: settings.required_skills,
      preferred_skills: settings.preferred_skills, max_attempts: Number(settings.max_attempts),
    }, { signal })).data,
  });
  const resumeCount = review.data?.students.filter((student) => student.resume).length ?? 0;
  const matchCount = review.data?.students.filter((student) => student.match?.score_percent != null).length ?? 0;
  const disabled = busy || (step === 2 && !planning.data) || (step === 3 && !review.data);
  return <form className="space-y-5" onSubmit={(event) => {
    event.preventDefault();
    if (step < 3) { setStep(step + 1); return; }
    if (!job.file || disabled) return;
    const data = new FormData();
    for (const [field, value] of Object.entries({ ...job, ...settings, participant_ids: JSON.stringify(participants) })) {
      if (value !== undefined) data.set(field, value);
    }
    onSave(data);
  }}>
    <div><p className="text-sm text-text-secondary">Step {step + 1} of {steps.length}</p><h3 className="text-lg font-semibold">{steps[step]}</h3></div>
    <ActionError error={planning.error ?? review.error} />
    {step === 0 && <div className="grid gap-3 sm:grid-cols-2">
      <label>Program name<input className={fieldClass} required maxLength={160} value={job.name} onChange={(event) => setJob({ ...job, name: event.target.value })} /></label>
      <label>Company<input className={fieldClass} required maxLength={160} value={job.company} onChange={(event) => setJob({ ...job, company: event.target.value })} /></label>
      <label>Job role<input className={fieldClass} required maxLength={160} value={job.role} onChange={(event) => setJob({ ...job, role: event.target.value })} /></label>
      <label>Job description<input className={fieldClass} required={!job.file} type="file" accept=".pdf,.docx,.doc,.txt"
        onChange={(event) => { const file = event.target.files?.[0]; if (file) setJob({ ...job, file }); }} />
        {job.file && <span className="text-xs text-text-secondary">{job.file.name}</span>}
      </label>
    </div>}
    {step === 1 && <div className="grid gap-3 sm:grid-cols-2">
      <label>Duration in minutes<input type="number" className={fieldClass} min={10} max={120} required value={settings.duration_minutes}
        onChange={(event) => setSettings({ ...settings, duration_minutes: event.target.value })} /></label>
      <label>Difficulty<select className={fieldClass} value={settings.difficulty} onChange={(event) => setSettings({ ...settings, difficulty: event.target.value })}>
        <option value="EASY">Easy</option><option value="MEDIUM">Medium</option><option value="HARD">Hard</option>
      </select></label>
      <label>Attempts per student<input type="number" className={fieldClass} min={1} max={10} required value={settings.max_attempts}
        onChange={(event) => setSettings({ ...settings, max_attempts: event.target.value })} /></label>
      <p className="self-end py-2 text-sm"><strong>Format</strong> · {planning.data?.format ?? 'AI voice interview'}</p>
      <label>Required skills, comma-separated<input className={fieldClass} maxLength={2000} value={settings.required_skills}
        onChange={(event) => setSettings({ ...settings, required_skills: event.target.value })} /></label>
      <label>Preferred skills, comma-separated<input className={fieldClass} maxLength={2000} value={settings.preferred_skills}
        onChange={(event) => setSettings({ ...settings, preferred_skills: event.target.value })} /></label>
      <label className="sm:col-span-2">Competencies and assessment focus<textarea className={fieldClass} maxLength={4000} value={settings.criteria}
        onChange={(event) => setSettings({ ...settings, criteria: event.target.value })} /></label>
      {planning.data && <p className="text-sm text-text-secondary sm:col-span-2">Evaluation rubric · {Object.entries(planning.data.rubric)
        .map(([criterion, points]) => criterion.toLowerCase() + ' ' + points).join(' · ')} points per answer</p>}
    </div>}
    {step === 2 && (planning.data ? <ProgramSelection students={planning.data.students} cohorts={planning.data.cohorts}
      selected={participants} onChange={setParticipants} /> : <p role="status">Loading your roster…</p>)}
    {step === 3 && <section className="space-y-3 rounded-lg border border-border p-4">
      <h4 className="font-semibold">{job.name} · {job.role}</h4>
      <p className="text-sm">{job.company} · {settings.duration_minutes} min · {settings.difficulty.toLowerCase()} · {settings.max_attempts} attempt(s)</p>
      <p className="break-words text-sm">Job description · {job.file?.name}</p>
      {review.isPending && <p role="status">Checking resumes and credit estimates…</p>}
      {review.data && <>
        <p>{participants.length} selected · {resumeCount} with a resume · {matchCount} with a keyword match score</p>
        <p className="text-sm text-text-secondary">Up to {review.data.estimated_credits} interview credits if every selected student uses all attempts on a credit plan.</p>
        <ul className="max-h-52 divide-y divide-border overflow-y-auto text-sm">
          {review.data.students.map((student) => <li className="py-2" key={student.id}>
            {student.name} · {!student.resume ? 'Resume missing' : student.match?.score_percent != null
              ? student.match.score_percent + '% keyword match' : student.match ? 'No skills configured for scoring'
                : student.parsing_status === 'failed' ? 'Resume processing failed' : 'Resume processing'}
          </li>)}
        </ul>
      </>}
    </section>}
    <div className="flex items-center gap-4">
      {step > 0 && <button type="button" className="text-link" disabled={busy} onClick={() => setStep(step - 1)}>Back</button>}
      <button className={buttonClass} disabled={disabled}>{step === 3 ? 'Save draft program' : 'Continue'}</button>
    </div>
  </form>;
}
