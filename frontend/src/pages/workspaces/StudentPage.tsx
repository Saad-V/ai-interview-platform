import { useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { Link, useParams } from 'react-router-dom';
import { ArrowRight, ChevronDown, Mail } from 'lucide-react';
import api from '../../services/api';
import { ActionError } from './WorkspaceLayout';
import type { InterviewReport } from '../../types/interview';
import ResumeVersions from './ResumeVersions';
import { downloadDocument, fieldClass, formatInTimezone, useWorkspaceContext, type Workspace } from '../../services/workspace';
import './student-workspace.css';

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

  return <div className="student-workspace">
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

  if (section === 'overview') return <div className="student-overview-grid">
    <section className="student-next-interview" aria-labelledby="student-next-interview">
      <h2 id="student-next-interview" className="student-overview-label">Next interview</h2>
      <ActionError error={invitations.error} />
      {nextInvitation ? <>
        <InvitationSummary item={nextInvitation} featured />
        <Link className="student-action student-primary" to={`${base}/upcoming`}>
          View upcoming interviews <ArrowRight size={18} aria-hidden="true" />
        </Link>
      </> : invitations.isPending ? <p role="status" className="text-text-secondary">Checking invitations…</p>
        : !invitations.isError && <p className="text-text-secondary">No upcoming interviews.</p>}
    </section>

    <section className="student-latest-feedback" aria-labelledby="student-latest-feedback">
      <h2 id="student-latest-feedback" className="student-overview-label">Latest feedback</h2>
      <ActionError error={history.error} />
      {latest ? <>
        <p className="student-overview-score">{latest.score === null ? 'Qualitative report' : <>
          {latest.score}<span className="text-base font-medium text-text-secondary"> / 100</span>
        </>}</p>
        <p className="text-text-secondary">{practice[0]?.observation ?? latestFindings[0]?.observation ?? latest.report.summary}</p>
        <Link className="student-action student-text-link" to={`/sessions/${latest.id}`} state={{ backTo: `${base}/reports` }}>
          Read latest report <ArrowRight size={16} aria-hidden="true" />
        </Link>
      </> : history.isPending ? <p role="status" className="text-text-secondary">Loading feedback…</p>
        : !history.isError && <p className="text-text-secondary">Feedback will appear after your interview is evaluated.</p>}
    </section>

    {Boolean(practice.length || nextInvitation?.preparation) && <details className="student-disclosure student-preparation">
      <summary><span>Interview preparation</span><ChevronDown size={18} aria-hidden="true" /></summary>
      <div className="student-preparation-content">
        {nextInvitation?.preparation && <div>
          <p className="font-semibold">Interview instructions</p>
          <p className="whitespace-pre-wrap text-text-secondary">{nextInvitation.preparation}</p>
        </div>}
        {practice.length > 0 && <div>
          <p className="font-semibold">Practice suggestions</p>
          <ol className="mt-1 list-decimal space-y-2 pl-5 text-text-secondary">{practice.slice(0, 3).map((item) =>
            <li key={item.criterion_id}>{item.practice}</li>)}</ol>
        </div>}
      </div>
    </details>}
  </div>;

  if (section === 'upcoming') return <div className="student-page-content">
    <ActionError error={invitations.error} />
    {invitations.isPending && <p className="text-text-secondary" role="status">Checking invitations…</p>}
    {invitations.data?.length === 0 && <div className="student-empty">
      <h2>No upcoming interviews</h2>
      <p>Your organization will email you when it sends a new invitation.</p>
    </div>}
    {Boolean(invitations.data?.length) && <>
      <p className="student-invite-note"><Mail size={18} aria-hidden="true" /> Start from the link in your invitation email.</p>
      <ul className="student-list" aria-label="Active invitations">
        {invitations.data?.map((item) => <li className="student-invitation-row" key={item.id}><InvitationSummary item={item} /></li>)}
      </ul>
    </>}
  </div>;

  if (section === 'reports' || section === 'history') {
    const reports = section === 'reports';
    const nextOffset = history.data?.next_offset;
    return <div className="student-page-content">
      <ActionError error={history.error} />
      {history.isPending && <p role="status" className="text-text-secondary">{reports ? 'Loading reports…' : 'Loading interviews…'}</p>}
      {history.data?.items.length === 0 && <div className="student-empty">
        <h2>{reports ? 'No reports yet' : 'No interviews yet'}</h2>
        <p>{reports ? 'Reports appear here after your interviews are evaluated.' : 'Your interview attempts will appear here.'}</p>
        <Link className="student-action student-text-link" to={`${base}/${reports ? 'history' : 'upcoming'}`}>
          {reports ? 'View interview history' : 'View upcoming interviews'} <ArrowRight size={16} aria-hidden="true" />
        </Link>
      </div>}
      {Boolean(history.data?.items.length) && <div>
        <div className="student-session-header" aria-hidden="true">
          <span>Interview</span>
          <div className="student-session-meta">
            <span>Interview date</span>
            <span>{reports ? 'Report status' : 'Status'}</span>
            {history.data?.items.some((item) => item.score !== null) && <span>Score</span>}
          </div>
        </div>
        <ul className="student-list" aria-label={reports ? 'Interview reports' : 'Interview activity'}>
          {history.data?.items.map((item) => <li key={item.id}>
            <Link className="student-session-row" to={`/sessions/${item.id}`} state={{ backTo: `${base}/${section}` }}>
              <div>
                <span className="student-row-title">{item.name ?? 'Interview'}</span>
                {item.round_number != null && <p className="text-sm text-text-secondary">Round {item.round_number}</p>}
              </div>
              <dl className="student-session-meta">
                <div><dt>Interview date</dt><dd><time dateTime={item.created_at}>{formatInTimezone(item.created_at, localTimezone)}</time></dd></div>
                <div><dt>{reports ? 'Report status' : 'Status'}</dt><dd className="capitalize">{(reports ? item.report_status ?? item.status : item.status).toLowerCase().replaceAll('_', ' ')}</dd></div>
                {item.score !== null && <div><dt>Score</dt><dd>{item.score} / 100</dd></div>}
              </dl>
              <ArrowRight className="student-row-arrow" size={18} aria-hidden="true" />
            </Link>
          </li>)}
        </ul>
      </div>}
      {(offset > 0 || nextOffset != null) && <div className="flex flex-wrap gap-4">
        {offset > 0 && <button className="student-action student-text-link" type="button" onClick={() => setOffset(Math.max(0, offset - 20))}>Previous interviews</button>}
        {nextOffset != null && <button className="student-action student-text-link" type="button" onClick={() => setOffset(nextOffset)}>More interviews</button>}
      </div>}
    </div>;
  }

  const academicDetails = [
    ['USN', profile?.student_number], ['Branch', profile?.department],
    ['Semester', profile?.semester], ['Year of study', profile?.year_of_study],
  ];
  return <div className="student-profile-grid">
    <div className="student-page-content">
      <ResumeVersions organizationId={org.id} userId={userId} />
      <ActionError error={resumes.error} />
      {resumes.isPending && <p role="status" className="text-text-secondary">Loading recent interview resumes…</p>}
      {Boolean(resumes.data?.length) && <details className="student-disclosure">
        <summary><span>Recent interview resumes</span><ChevronDown size={18} aria-hidden="true" /></summary>
        <ActionError error={download.error} />
        <ul className="student-document-list">
          {resumes.data?.map((resume) => <li key={resume.id}>
            <span>{resume.original_filename}</span>
            <button className="student-action student-text-link" type="button" disabled={download.isPending}
              aria-label={`Download ${resume.original_filename}`} onClick={() => download.mutate(resume)}>
              {download.isPending && download.variables?.id === resume.id ? 'Downloading…' : 'Download'}
            </button>
          </li>)}
        </ul>
      </details>}
    </div>

    <section className="student-panel" aria-labelledby="student-profile-title">
      <h2 id="student-profile-title" className="student-panel-title">Student profile</h2>
      {dashboard.isPending && <p role="status" className="text-text-secondary">Loading profile…</p>}
      <ActionError error={dashboard.error} />
      {profile && <>
        <div className="student-academic">
          <h3 className="font-semibold">Academic details</h3>
          {academicDetails.some(([, value]) => value != null && value !== '') ? <dl>
            {academicDetails.map(([label, value]) => <div key={label}><dt>{label}</dt><dd>{value || 'Unassigned'}</dd></div>)}
          </dl> : <p className="text-sm text-text-secondary">Your organization hasn’t assigned academic details yet.</p>}
        </div>
        <form className="student-profile-form" onSubmit={(event) => {
          event.preventDefault();
          save.mutate(new FormData(event.currentTarget));
        }}>
          <div className="student-profile-fields">
            <label>Display name<input className={fieldClass} name="display_name" maxLength={120} autoComplete="name" defaultValue={profile.display_name ?? ''} /></label>
            <label>Professional profile URL<input className={fieldClass} name="professional_url" type="url" maxLength={500} defaultValue={profile.professional_url ?? ''} /></label>
            <label>Skills<textarea className={fieldClass} name="skills" rows={3} maxLength={1000} defaultValue={profile.skills ?? ''} /></label>
            <label>Education<textarea className={fieldClass} name="education" rows={3} maxLength={1200} defaultValue={profile.education ?? ''} /></label>
            <label className="student-profile-wide">Projects and experience<textarea className={fieldClass} name="experience" rows={3} maxLength={2000} defaultValue={profile.experience ?? ''} /></label>
          </div>
          <ActionError error={save.error} />
          <div className="student-form-actions">
            <button className="student-action student-primary" disabled={save.isPending}>{save.isPending ? 'Saving…' : 'Save profile'}</button>
            {save.isSuccess && <p role="status" className="text-sm text-text-secondary">Profile saved.</p>}
          </div>
        </form>
      </>}
    </section>
  </div>;
}

const localTimezone = Intl.DateTimeFormat().resolvedOptions().timeZone;

function InvitationSummary({ item, featured = false }: { item: Invitation; featured?: boolean }) {
  const timezone = item.timezone ?? localTimezone;
  const context = [item.round_number && `Round ${item.round_number}`, item.role, item.company].filter(Boolean).join(' · ');
  const Heading = featured ? 'h3' : 'h2';

  return <>
    <div>
      <Heading className={featured ? 'student-interview-title' : 'student-row-title'}>{item.title || item.name}</Heading>
      {context && <p className="mt-1 text-text-secondary">{context}</p>}
    </div>
    <dl className="student-interview-dates">
      {item.opens_at && <div>
        <dt>Opens</dt>
        <dd><time dateTime={item.opens_at}>{formatInTimezone(item.opens_at, timezone)}</time></dd>
      </div>}
      <div>
        <dt>Complete by</dt>
        <dd><time dateTime={item.expires_at}>{formatInTimezone(item.expires_at, timezone)}</time></dd>
      </div>
    </dl>
  </>;
}
