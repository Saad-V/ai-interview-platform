import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { Link, useParams } from 'react-router-dom';
import api from '../../services/api';
import { ActionError, Metrics } from './WorkspaceLayout';
import ResumeVersions from './ResumeVersions';
import { buttonClass, downloadDocument, fieldClass, useWorkspaceContext, type Workspace } from '../../services/workspace';

type Profile = {
  display_name: string | null; student_number: string | null; department: string | null;
  skills: string | null; professional_url: string | null; education: string | null; experience: string | null;
};
type Dashboard = { profile: Profile; interviews: number; completed_interviews: number };
type Resume = { id: string; interview_session_id: string; original_filename: string };
type Invitation = { id: string; name: string; role: string; expires_at: string };
type Performance = { id: string; completed_at: string; difficulty: string; overall_score: number };

export default function StudentPage() {
  const { slug } = useParams();
  const access = useWorkspaceContext();
  const organizations = access.organizations.filter(({ role }) => role === 'student');
  const selected = slug ? organizations.find((org) => org.slug === slug) : organizations[0];
  return (
    <div className="space-y-8">
      <h1 className="editorial text-4xl">Student portal</h1>
      <nav aria-label="Student organizations" className="flex flex-wrap gap-4">
        {organizations.map((org) => <Link className="text-link" key={org.id} to={`/student/${org.slug}`}>{org.name}</Link>)}
      </nav>
      {selected ? <StudentWorkspace key={`${access.user_id}:${selected.id}`} org={selected} userId={access.user_id} /> :
        <p className="text-text-secondary">{slug ? 'Student workspace unavailable.' : 'An institution can enroll you using the account ID on your Workspaces page.'}</p>}
      <div className="flex flex-wrap gap-4">
        <Link className="text-link" to="/sessions">Interview history and reports</Link>
        <Link className="text-link" to="/setup">Start a personal interview</Link>
      </div>
    </div>
  );
}

function StudentWorkspace({ org, userId }: { org: Workspace; userId: string }) {
  const client = useQueryClient();
  const endpoint = `/student/organizations/${org.id}`;
  const queryKey = ['student-dashboard', userId, org.id];
  const dashboard = useQuery({
    queryKey,
    queryFn: async ({ signal }) => (await api.get<Dashboard>(`${endpoint}/dashboard`, { signal })).data,
  });
  const resumes = useQuery({
    queryKey: ['student-resumes', userId, org.id],
    queryFn: async ({ signal }) => (await api.get<Resume[]>(`${endpoint}/resumes`, { signal })).data,
  });
  const invitations = useQuery({
    queryKey: ['student-invitations', userId, org.id],
    queryFn: async ({ signal }) => (await api.get<Invitation[]>(`${endpoint}/invitations`, { signal })).data,
  });
  const performance = useQuery({
    queryKey: ['student-performance', userId, org.id],
    queryFn: async ({ signal }) => (await api.get<Performance[]>(`${endpoint}/performance`, { signal })).data,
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

  return (
    <>
      <div className="flex flex-wrap items-center justify-between gap-3">
        <h2 className="text-2xl font-semibold">{org.name}</h2>
        {org.practice_enabled && <Link className={buttonClass} to={`/setup?organization=${org.id}`}>Start organization practice</Link>}
      </div>
      {dashboard.isPending && <p role="status">Loading student dashboard…</p>}
      <ActionError error={dashboard.error} />
      {dashboard.data && <Metrics values={{ Interviews: dashboard.data.interviews, Completed: dashboard.data.completed_interviews }} />}
      <section className="card space-y-3 p-6">
        <h3 className="text-xl font-semibold">Recent performance</h3>
        <ActionError error={performance.error} />
        {performance.isPending && <p role="status">Loading performance…</p>}
        {performance.data?.length === 0 && <p className="text-text-secondary">Scores with full evidence coverage will appear here.</p>}
        <ul className="divide-y divide-border">
          {performance.data?.map((item) => <li className="flex flex-wrap items-center justify-between gap-3 py-2" key={item.id}>
            <Link className="text-link" to={`/sessions/${item.id}`}>{new Date(item.completed_at).toLocaleDateString()} · {item.difficulty.toLowerCase()}</Link>
            <span className="mono">{item.overall_score} / 100</span>
          </li>)}
        </ul>
      </section>
      <section className="card space-y-2 p-6">
        <h3 className="text-xl font-semibold">Active invitations</h3>
        <ActionError error={invitations.error} />
        {invitations.data?.length === 0 && <p className="text-text-secondary">No active invitations.</p>}
        {Boolean(invitations.data?.length) && <p className="text-sm">Open the link in your invitation email to start.</p>}
        <ul className="divide-y divide-border">
          {invitations.data?.map((item) => <li className="py-2" key={item.id}>
            {item.name} · {item.role} · Expires {new Date(item.expires_at).toLocaleDateString()}
          </li>)}
        </ul>
      </section>
      <ResumeVersions organizationId={org.id} userId={userId} />
      {profile && <form className="card grid gap-4 p-6 sm:grid-cols-2" onSubmit={(event) => {
        event.preventDefault();
        save.mutate(new FormData(event.currentTarget));
      }}>
        <h3 className="text-xl font-semibold sm:col-span-2">Student profile</h3>
        <dl className="grid gap-2 text-sm text-text-secondary sm:col-span-2 sm:grid-cols-2">
          <div><dt>Student number</dt><dd>{profile.student_number || 'Unassigned'}</dd></div>
          <div><dt>Department</dt><dd>{profile.department || 'Unassigned'}</dd></div>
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
      <section className="card space-y-3 p-6">
        <h3 className="text-xl font-semibold">Recent interview resumes</h3>
        <ActionError error={resumes.error ?? download.error} />
        {resumes.data?.length === 0 && <p className="text-text-secondary">No resumes uploaded for this organization.</p>}
        <ul className="divide-y divide-border">
          {resumes.data?.map((resume) => <li className="flex flex-wrap justify-between gap-2 py-3" key={resume.id}>
            <div>
              <p className="break-all">{resume.original_filename}</p>
              <p className="break-all text-xs text-text-secondary">Resume ID {resume.id}</p>
            </div>
            <button className="text-link text-sm" type="button" disabled={download.isPending} onClick={() => download.mutate(resume)}>Download</button>
          </li>)}
        </ul>
      </section>
    </>
  );
}
