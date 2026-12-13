import { useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { Link, useLocation, useParams } from 'react-router-dom';
import api from '../../services/api';
import { buttonClass, downloadDocument, useWorkspaceContext, type OrganizationStudentDetails, type StudentRecordFields, type Workspace } from '../../services/workspace';
import { ActionError } from './WorkspaceLayout';
import type { StudentRosterLocation } from './StudentRoster';
import StudentRecordForm from './StudentRecordForm';

type Admission = { invitation_id: string; program: string; campaign_id: string; round_number: number | null;
  expires_at: string; revoked_at: string | null };
type Participation = {
  invitations: Admission[];
  attempts: (Admission & { attempt_id: string; status: string; score: number | null })[];
};

export default function StudentRecordPage() {
  const { slug, studentId } = useParams();
  const access = useWorkspaceContext();
  const organization = access.organizations.find((org) => org.slug === slug
    && (org.can_manage_members || org.role === 'coordinator'));
  if (!organization || !studentId) return <h1 className="editorial text-4xl">Student record unavailable</h1>;
  return <StudentRecord key={`${access.user_id}:${organization.id}:${studentId}`}
    organization={organization} studentId={studentId} userId={access.user_id} />;
}

function StudentRecord({ organization, studentId, userId }: { organization: Workspace; studentId: string; userId: string }) {
  const client = useQueryClient();
  const location = useLocation();
  const [editing, setEditing] = useState(false);
  const [notice, setNotice] = useState('');
  const endpoint = `/organizations/${organization.id}`;
  const key = ['organization-student', userId, organization.id, studentId];
  const details = useQuery({
    queryKey: key,
    queryFn: async ({ signal }) => (await api.get<OrganizationStudentDetails>(`${endpoint}/students/${studentId}`, { signal })).data,
    refetchInterval: (query) => query.state.data?.resumes.some((row) => ['pending', 'processing'].includes(row.parsing_status)) ? 3000 : false,
  });
  const upload = useMutation({
    mutationFn: (fields: FormData) => api.post(`${endpoint}/students/${studentId}/resume-versions`, fields),
    onSuccess: () => client.invalidateQueries({ queryKey: key }),
  });
  const participation = useQuery({
    queryKey: [...key, 'participation'],
    queryFn: async ({ signal }) => (await api.get<Participation>(`${endpoint}/students/${studentId}/participation`, { signal })).data,
  });
  const download = useMutation({
    mutationFn: (resume: { id: string; filename: string }) => downloadDocument(
      `${endpoint}/students/${studentId}/resume-versions/${resume.id}/download`, resume.filename,
    ),
  });
  const save = useMutation({
    mutationFn: (fields: StudentRecordFields) => api.put(`${endpoint}/students/${studentId}`, fields),
    onSuccess: async () => {
      await Promise.all([
        client.invalidateQueries({ queryKey: key }),
        client.invalidateQueries({ queryKey: ['organization-students', userId, organization.id] }),
        client.invalidateQueries({ queryKey: ['organization-dashboard', userId, organization.id] }),
      ]);
      setEditing(false);
      setNotice('Student record saved.');
    },
  });
  const student = details.data;
  const profileDetails = student ? ([
    ['Education', student.education],
    ['Skills', student.skills],
    ['Projects and experience', student.experience],
    ['Professional profile', student.professional_url],
  ] as const).filter(([, value]) => value) : [];

  return <div className="swiss-page workspace-tool">
    <Link to={`/organization/${organization.slug}/students`} state={location.state as StudentRosterLocation | null}
      className="text-link text-sm">← Back to student roster</Link>
    {details.isPending && <p role="status" className="text-sm">Loading student record…</p>}
    <ActionError error={details.error} />
    {notice && <p role="status" className="text-sm font-medium">{notice}</p>}
    {student && <>
      <header className="flex flex-wrap items-end justify-between gap-4">
        <div className="min-w-0">
          <h1 className="editorial break-words text-4xl sm:text-5xl">{student.display_name || 'Student record'}</h1>
          <p className="mt-1 break-all text-sm text-text-secondary">{student.email}</p>
        </div>
        {organization.can_manage_members && !editing && <button type="button" className={buttonClass} onClick={() => {
          save.reset();
          setNotice('');
          setEditing(true);
        }}>Edit student record</button>}
      </header>
      {editing ? <StudentRecordForm student={student} busy={save.isPending} error={save.error} onSave={save.mutate} onCancel={() => setEditing(false)} /> : <section className="card space-y-4 p-5 sm:p-6">
        <h2 className="text-lg font-semibold">Academic and enrollment details</h2>
        <dl className="grid gap-4 text-sm sm:grid-cols-2 lg:grid-cols-3">
          {([
            ['USN', student.student_number],
            ['Branch', student.department],
            ['Semester', student.semester],
            ['Year of study', student.year_of_study],
            ['Enrollment', student.active ? 'Active' : 'Inactive'],
            ['Joined', new Date(student.enrolled_at).toLocaleDateString()],
            ['Account', student.user_id ? 'Linked' : 'Awaiting verification'],
            ['Graduation year', student.graduation_year],
          ] as const).map(([label, value]) => <div key={label} className="min-w-0">
            <dt className="text-text-secondary">{label}</dt>
            <dd className="break-words font-medium">{value ?? 'Not recorded'}</dd>
          </div>)}
        </dl>
      </section>}
      {!!profileDetails.length && <section className="section-rule space-y-4">
        <h2 className="text-lg font-semibold">Student profile</h2>
        <dl className="space-y-4 text-sm">
          {profileDetails.map(([label, value]) => <div key={label}>
            <dt className="font-medium">{label}</dt>
            <dd className="whitespace-pre-wrap break-words text-text-secondary">{value}</dd>
          </div>)}
        </dl>
      </section>}
      <section className="section-rule space-y-3">
        <h2 className="text-lg font-semibold">Resumes</h2>
        {student.resumes.length === 0 ? <p className="text-sm text-text-secondary">Resume missing</p>
          : <ul className="divide-y divide-border">{student.resumes.map((resume) => <li key={resume.id} className="flex flex-wrap items-center justify-between gap-2 break-words py-2">
            <span>{resume.filename}{resume.preferred && ' · Preferred'} · <span className="capitalize">{resume.parsing_status}</span></span>
            <button type="button" className="text-link text-sm" disabled={download.isPending} onClick={() => download.mutate(resume)}>Download resume</button>
          </li>)}</ul>}
        {student.active && <form className="flex flex-wrap items-end gap-3 pt-3" onSubmit={(event) => {
          event.preventDefault();
          const form = event.currentTarget;
          upload.mutate(new FormData(form), { onSuccess: () => form.reset() });
        }}>
          <label>Resume file<input name="file" type="file" accept=".pdf,.docx,.doc,.txt" required /></label>
          <button className={buttonClass} disabled={upload.isPending}>Upload resume</button>
        </form>}
        <ActionError error={upload.error ?? download.error} />
      </section>
      <section className="section-rule space-y-3">
        <h2 className="text-lg font-semibold">Participation history</h2>
        <ActionError error={participation.error} />
        {participation.isPending && <p role="status">Loading participation…</p>}
        {participation.data?.invitations.length === 0 && <p className="text-sm text-text-secondary">No interview invitations yet.</p>}
        {participation.data?.invitations.map((invite) => {
          const attempts = participation.data!.attempts.filter((item) => item.invitation_id === invite.invitation_id);
          const status = invite.revoked_at ? 'Revoked' : new Date(invite.expires_at).getTime() <= Date.now() ? 'Overdue' : 'Awaiting interview';
          return <div className="border-t border-border pt-3 text-sm" key={invite.invitation_id}>
            <p className="font-medium">{invite.program}{invite.round_number && ` · Round ${invite.round_number}`}</p>
            {!attempts.length && <p>{status}</p>}
            {attempts.map((attempt) => <p key={attempt.attempt_id}>
              <Link className="text-link" to={`/organization/${organization.slug}/campaigns/${attempt.campaign_id}?tab=outcomes&attempt=${attempt.attempt_id}`}>
                {attempt.status.toLowerCase().replaceAll('_', ' ')}
              </Link>{attempt.score !== null && ` · ${attempt.score}/100`}
            </p>)}
          </div>;
        })}
      </section>
    </>}
  </div>;
}
