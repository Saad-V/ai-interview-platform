import { useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { Link, useParams } from 'react-router-dom';
import api from '../../services/api';
import { ActionError } from './WorkspaceLayout';
import type { InterviewReport } from '../../types/interview';
import ResumeVersions from './ResumeVersions';
import { buttonClass, downloadDocument, fieldClass, formatInTimezone, useWorkspaceContext, type Workspace } from '../../services/workspace';

type Profile = {
  display_name: string | null; student_number: string | null; department: string | null;
  semester: number | null; year_of_study: number | null;
  skills: string | null; professional_url: string | null; education: string | null; experience: string | null;
};
type Dashboard = { profile: Profile; interviews: number; completed_interviews: number };
type Resume = { id: string; interview_session_id: string; original_filename: string };
type Invitation = { id: string; name: string; role: string; company: string; expires_at: string; opens_at: string | null;
  timezone: string | null; round_number: number | null; title: string | null; preparation: string | null };
type History = {
  latest: { id: string; score: number | null; report: InterviewReport } | null;
  items: { id: string; status: string; name: string | null; round_number: number | null; created_at: string; report_status: string | null; score: number | null }[];
  next_offset: number | null;
};
type Section = 'overview' | 'upcoming' | 'reports' | 'history' | 'profile';

export default function StudentPage({ section = 'overview' }: { section?: Section }) {
  const { slug } = useParams();
  const access = useWorkspaceContext();
  const organizations = access.organizations.filter(({ role }) => role === 'student');
  const selected = slug ? organizations.find((org) => org.slug === slug) : organizations[0];

  return <div className="space-y-6">
    <h1 className="editorial text-4xl">{{
      overview: 'Student overview', upcoming: 'Upcoming interviews', reports: 'Reports and feedback',
      history: 'Interview history', profile: 'Resume and profile',
    }[section]}</h1>
    {selected ? <StudentWorkspace key={`${selected.id}:${section}`} org={selected} userId={access.user_id} section={section} />
      : <p className="card p-5 text-text-secondary">
        {slug ? 'This student organization is unavailable.' : 'Open the interview invitation link sent by your organization to join its student portal.'}
      </p>}
  </div>;
}


function StudentWorkspace({ org, userId, section }: { org: Workspace; userId: string; section: Section }) {
  const client = useQueryClient();
  const [offset, setOffset] = useState(0);
  const base = `/student/${org.slug}`;
  const endpoint = `/student/organizations/${org.id}`;
  const queryKey = ['student-dashboard', userId, org.id];
  const dashboard = useQuery({
    queryKey, enabled: section === 'profile',
    queryFn: async ({ signal }) => (await api.get<Dashboard>(`${endpoint}/dashboard`, { signal })).data,
  });
  const resumes = useQuery({
    queryKey: ['student-resumes', userId, org.id], enabled: section === 'profile',
    queryFn: async ({ signal }) => (await api.get<Resume[]>(`${endpoint}/resumes`, { signal })).data,
  });
  const invitations = useQuery({
    queryKey: ['student-invitations', userId, org.id], enabled: section === 'overview' || section === 'upcoming',
    queryFn: async ({ signal }) => (await api.get<Invitation[]>(`${endpoint}/invitations`, { signal })).data,
  });
  const history = useQuery({
    queryKey: ['student-report-history', userId, org.id, section, offset], enabled: ['overview', 'reports', 'history'].includes(section),
    queryFn: async ({ signal }) => (await api.get<History>(`${endpoint}/report-history`, {
      signal, params: { offset, reports_only: section === 'reports' },
    })).data,
  });
  const save = useMutation({
    mutationFn: async (data: FormData) => {
      const details = Object.fromEntries([...data].map(([key, value]) => [key, String(value).trim() || null]));
      await api.patch(`${endpoint}/profile`, details);
    },
    onSuccess: () => client.invalidateQueries({ queryKey }),
  });
  const download = useMutation({
    mutationFn: (resume: Resume) => downloadDocument(
      `/interview-sessions/${resume.interview_session_id}/documents/resume`, resume.original_filename,
    ),
  });
  const profile = dashboard.data?.profile;
  const latest = history.data?.latest;
  const latestFindings = latest?.report.findings ?? [];
  const practice = latestFindings.filter((item) => item.kind === 'practice');
  const nextInvitation = invitations.data?.[0];

  return (
    <>
      <div className="flex flex-wrap items-center justify-between gap-3">
        <h2 className="text-2xl font-semibold">{org.name}</h2>
      </div>
      <ActionError error={dashboard.error ?? history.error ?? invitations.error} />
      {section === 'overview' && <div className="grid gap-4 md:grid-cols-2">
        <section className="card space-y-3 p-5">
          <h3 className="font-semibold">Next interview</h3>
          {nextInvitation ? <InvitationSummary item={nextInvitation} /> :
            <p className="text-sm text-text-secondary">{invitations.isPending ? 'Checking invitations…' : 'No upcoming interviews.'}</p>}
          <Link className="text-link text-sm" to={`${base}/upcoming`}>Upcoming interviews</Link>
        </section>
        <section className="card space-y-3 p-5">
          <h3 className="font-semibold">Latest feedback</h3>
          {latest ? <>
            <p className="text-2xl font-semibold">{latest.score === null ? 'Qualitative report' : `${latest.score} / 100`}</p>
            <p className="text-sm">{practice[0]?.observation ?? latestFindings[0]?.observation ?? latest.report.summary}</p>
            <Link className="text-link text-sm" to={`/sessions/${latest.id}`} state={{ backTo: `${base}/reports` }}>Read latest report</Link>
          </> : <p className="text-sm text-text-secondary">{history.isPending ? 'Loading feedback…' : 'Feedback appears after an interview is evaluated.'}</p>}
        </section>
        {Boolean(practice.length || nextInvitation?.preparation) && <section className="card space-y-2 p-5 md:col-span-2">
          <h3 className="font-semibold">Your preparation</h3>
          {nextInvitation?.preparation && <p className="whitespace-pre-wrap text-sm">{nextInvitation.preparation}</p>}
          <ol className="list-decimal space-y-2 pl-5 text-sm">{practice.slice(0, 3).map((item) =>
            <li key={item.criterion_id}>{item.practice}</li>)}</ol>
        </section>}
      </div>}
      {(section === 'reports' || section === 'history') && <section className="card space-y-3 p-5">
        <h3 className="text-xl font-semibold">{section === 'reports' ? 'Interview reports' : 'Your interview activity'}</h3>
        {history.isPending && <p role="status">Loading interviews…</p>}
        {history.data?.items.length === 0 && <p className="text-text-secondary">No interviews to show.</p>}
        <ul className="divide-y divide-border">{history.data?.items.map((item) =>
          <li className="flex flex-wrap items-center justify-between gap-3 py-3 text-sm" key={item.id}>
            <div><Link className="text-link font-medium" to={`/sessions/${item.id}`} state={{ backTo: `${base}/${section}` }}>
              {item.name ?? 'Interview'}{item.round_number && ` · Round ${item.round_number}`}</Link>
              <p className="text-text-secondary">{new Date(item.created_at).toLocaleDateString()} · {(section === 'reports'
                ? item.report_status ?? item.status : item.status).toLowerCase().replaceAll('_', ' ')}</p></div>
            {item.score !== null && <span className="mono">{item.score} / 100</span>}
          </li>)}</ul>
        <div className="flex gap-4">
          {offset > 0 && <button className="text-link" onClick={() => setOffset(Math.max(0, offset - 20))}>Previous interviews</button>}
          {history.data?.next_offset != null && <button className="text-link" onClick={() => setOffset(history.data!.next_offset!)}>More interviews</button>}
        </div>
      </section>}
      {section === 'upcoming' && <section className="card space-y-2 p-6">
        <h3 className="text-xl font-semibold">Active invitations</h3>
        <ActionError error={invitations.error} />
        {invitations.data?.length === 0 && <p className="text-text-secondary">No active invitations.</p>}
        {Boolean(invitations.data?.length) && <p className="text-sm">Open the link in your invitation email to start.</p>}
        <ul className="divide-y divide-border">
          {invitations.data?.map((item) => <li className="py-2" key={item.id}><InvitationSummary item={item} /></li>)}
        </ul>
      </section>}
      {section === 'profile' && <ResumeVersions organizationId={org.id} userId={userId} />}
      {section === 'profile' && profile && <form className="card grid gap-4 p-6 sm:grid-cols-2" onSubmit={(event) => {
        event.preventDefault();
        save.mutate(new FormData(event.currentTarget));
      }}>
        <h3 className="text-xl font-semibold sm:col-span-2">Student profile</h3>
        <dl className="grid grid-cols-2 gap-3 rounded-lg border border-border p-4 text-sm text-text-secondary sm:col-span-2 lg:grid-cols-4">
          <div><dt>USN</dt><dd>{profile.student_number || 'Unassigned'}</dd></div>
          <div><dt>Branch</dt><dd>{profile.department || 'Unassigned'}</dd></div>
          <div><dt>Semester</dt><dd>{profile.semester ?? 'Unassigned'}</dd></div>
          <div><dt>Year of study</dt><dd>{profile.year_of_study ?? 'Unassigned'}</dd></div>
        </dl>
        <label>Display name<input className={fieldClass} name="display_name" maxLength={120} defaultValue={profile.display_name ?? ''} /></label>
        <label>Professional profile URL<input className={fieldClass} name="professional_url" type="url" maxLength={500} defaultValue={profile.professional_url ?? ''} /></label>
        <label>Skills<textarea className={fieldClass} name="skills" maxLength={1000} defaultValue={profile.skills ?? ''} /></label>
        <label>Education<textarea className={fieldClass} name="education" maxLength={1200} defaultValue={profile.education ?? ''} /></label>
        <label className="sm:col-span-2">Projects and experience<textarea className={fieldClass} name="experience" maxLength={2000} defaultValue={profile.experience ?? ''} /></label>
        <div><button className={buttonClass} disabled={save.isPending}>{save.isPending ? 'Saving…' : 'Save profile'}</button></div>
        {save.isSuccess && <p role="status">Profile saved.</p>}
        <ActionError error={save.error} />
      </form>}
      {section === 'profile' && <section className="card space-y-3 p-6">
        <h3 className="text-xl font-semibold">Recent interview resumes</h3>
        <ActionError error={resumes.error ?? download.error} />
        {resumes.data?.length === 0 && <p className="text-text-secondary">No resumes uploaded for this organization.</p>}
        <ul className="divide-y divide-border">
          {resumes.data?.map((resume) => <li className="flex flex-wrap justify-between gap-2 py-3" key={resume.id}>
            <div>
              <p className="break-all">{resume.original_filename}</p>
            </div>
            <button className="text-link text-sm" type="button" disabled={download.isPending} onClick={() => download.mutate(resume)}>Download</button>
          </li>)}
        </ul>
      </section>}
    </>
  );
}

function InvitationSummary({ item }: { item: Invitation }) {
  const deadline = item.timezone ? formatInTimezone(item.expires_at, item.timezone) : new Date(item.expires_at).toLocaleString();
  return <div className="space-y-1 text-sm">
    <p className="font-semibold">{item.title || item.name}{item.round_number && ` · Round ${item.round_number}`}</p>
    <p>{[item.company, item.role].filter(Boolean).join(' · ')}</p>
    {item.opens_at && item.timezone && <p>Opens {formatInTimezone(item.opens_at, item.timezone)}</p>}
    <p className="text-text-secondary">Complete by {deadline}</p>
  </div>;
}
