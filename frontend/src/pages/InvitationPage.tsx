import { useEffect, useRef, useState } from 'react';
import { Link, useLocation, useNavigate } from 'react-router-dom';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { useAuth } from '../hooks/useAuth';
import { useInterviewDispatch } from '../hooks/useInterview';
import { InterviewStatus } from '../types/interview';
import api from '../services/api';
import { buttonClass, downloadDocument, fieldClass, formatInTimezone } from '../services/workspace';
import { ActionError } from './workspaces/WorkspaceLayout';
import type { ResumeVersion } from './workspaces/ResumeVersions';

const inviteStorage = 'aiin_campaign_invitation';
type Attempt = { session_id: string; status: InterviewStatus };
type Preflight = {
  organization_id: string; expires_at: string; attempts_remaining: number; unfinished: Attempt | null;
  campaign: { name: string; role: string; company: string; duration_minutes: number; difficulty: string };
  round?: { number: number; title?: string; opens_at: string; timezone: string; preparation?: string };
};

export default function InvitationPage() {
  const { user, isLoading } = useAuth();
  const { hash } = useLocation();
  const [token] = useState(() => hash.slice(1) || sessionStorage.getItem(inviteStorage) || '');
  const [selection, setSelection] = useState('');
  const [accepted, setAccepted] = useState(false);
  const [microphone, setMicrophone] = useState<'ready' | 'unavailable'>();
  const [checkingMic, setCheckingMic] = useState(false);
  const requestId = useRef<string | null>(null);
  const navigate = useNavigate();
  const dispatch = useInterviewDispatch();
  const client = useQueryClient();

  useEffect(() => {
    if (hash && token) {
      sessionStorage.setItem(inviteStorage, token);
      window.history.replaceState(window.history.state, '', '/invite');
    }
  }, [hash, token]);

  const details = useQuery({
    queryKey: ['invitation-preflight', user?.id, token], enabled: Boolean(user && token), retry: false,
    queryFn: async ({ signal }) => (await api.post<Preflight>('/student/invitations/open', { token }, { signal })).data,
  });
  const org = details.data?.organization_id;
  const round = details.data?.round;
  const [time, setTime] = useState(Date.now);
  useEffect(() => {
    if (!details.data) return;
    const tick = window.setInterval(() => setTime(Date.now()), 1000);
    return () => window.clearInterval(tick);
  }, [details.data]);
  const early = round && new Date(round.opens_at).getTime() > time;
  const expired = details.data && new Date(details.data.expires_at).getTime() <= time;
  const endpoint = `/student/organizations/${org}/resume-versions`;
  const versionsKey = ['resume-versions', user?.id, org];
  const versions = useQuery({
    queryKey: versionsKey, enabled: Boolean(org),
    queryFn: async ({ signal }) => (await api.get<ResumeVersion[]>(endpoint, { signal })).data,
    refetchInterval: (query) => query.state.data?.some((row) => !row.usable && ['pending', 'processing'].includes(row.parsing_status)) ? 3000 : false,
  });
  const version = versions.data?.find(({ id }) => id === selection) ?? versions.data?.find(({ usable }) => usable) ?? versions.data?.[0];
  const startRequirements = [
    !version?.usable && (versions.isPending ? 'Waiting for your resumes to load.'
      : !version ? 'Upload a resume for this interview.'
      : version.parsing_status === 'failed' ? 'Choose or upload a readable resume.' : 'Wait for the selected resume to finish processing.'),
    microphone !== 'ready' && 'Test your microphone and allow browser access.',
    !accepted && 'Confirm your consent below.',
  ].filter(Boolean);
  const upload = useMutation({
    mutationFn: async (data: FormData) => (await api.post<ResumeVersion>(endpoint, data)).data,
    onSuccess: (version) => {
      setSelection(version.id);
      requestId.current = null;
      return client.invalidateQueries({ queryKey: versionsKey });
    },
  });
  const preview = useMutation({
    mutationFn: ({ id, filename }: ResumeVersion) => downloadDocument(`${endpoint}/${id}/download`, filename),
  });

  function enterAttempt(attempt: Attempt) {
    sessionStorage.removeItem(inviteStorage);
    dispatch({ type: 'RESET' });
    dispatch({type: 'SET_SESSION', payload: { sessionId: attempt.session_id, status: attempt.status }});
    navigate(`${attempt.status === InterviewStatus.CREATED ? '/preparing' : '/interview'}/${attempt.session_id}`);
  }

  const start = useMutation({
    mutationFn: async (versionId: string) => {
      requestId.current ??= crypto.randomUUID();
      return (await api.post<{session_id: string}>('/student/invitations/start', {
        token, resume_version_id: versionId, request_id: requestId.current,
        consent: accepted, consent_version: 'voice-assessment-v1',
      })).data;
    },
    onSuccess: (attempt) => enterAttempt({...attempt, status: InterviewStatus.CREATED}),
  });

  async function testMicrophone() {
    setCheckingMic(true);
    try {
      const stream = await navigator.mediaDevices.getUserMedia({ audio: true });
      for (const track of stream.getTracks()) track.stop();
      setMicrophone('ready');
    } catch {
      setMicrophone('unavailable');
    } finally {
      setCheckingMic(false);
    }
  }

  return <main className="mx-auto max-w-3xl space-y-6 px-5 pb-16 pt-28">
    <h1 className="editorial text-4xl">Interview invitation</h1>
    {!token && <p>Open the link from your invitation email to continue.</p>}
    {isLoading && <p role="status">Loading account…</p>}
    {token && !isLoading && !user && <Link className={buttonClass} to="/login" state={{from: {pathname: '/invite'}}}>Sign in to open invitation</Link>}
    {token && user && details.isPending && <p role="status">Checking invitation…</p>}
    <ActionError error={details.error ?? versions.error ?? upload.error ?? preview.error ?? start.error} />
    {details.data && <div className="space-y-5">
      <section className="card space-y-2 p-5">
        <h2 className="text-xl font-semibold">{details.data.campaign.name}</h2>
        {round && <p className="font-medium">Round {round.number}{round.title && ` · ${round.title}`}</p>}
        <p>{details.data.campaign.role}{details.data.campaign.company && ` · ${details.data.campaign.company}`}</p>
        <p>{details.data.campaign.duration_minutes} minutes · {details.data.campaign.difficulty.toLowerCase()} · {details.data.attempts_remaining} attempts remaining</p>
        {round && <p className="text-sm text-text-secondary">Opens {formatInTimezone(round.opens_at, round.timezone)}</p>}
        <p className="text-sm text-text-secondary">Expires {round
          ? formatInTimezone(details.data.expires_at, round.timezone) : new Date(details.data.expires_at).toLocaleString()}</p>
        {round?.preparation && <p>{round.preparation}</p>}
      </section>
      {details.data.unfinished ? <button className={buttonClass} onClick={() => enterAttempt(details.data!.unfinished!)}>Continue interview</button>
        : details.data.attempts_remaining === 0 ? <p>All attempts for this invitation have been used.</p>
        : <section className="card space-y-4 p-5">
          <label className="block">Resume for this attempt
            <select className={fieldClass} value={version?.id ?? ''} onChange={(event) => {setSelection(event.target.value); requestId.current = null;}}>
              <option value="">Select a resume</option>
              {versions.data?.map((item) => <option key={item.id} value={item.id}>{item.filename}{item.preferred ? ' · preferred' : ''}
                {!item.usable && (item.parsing_status === 'failed' ? ' · unreadable' : ' · processing')}</option>)}
            </select>
          </label>
          {version && <button className="text-link" disabled={preview.isPending} onClick={() => preview.mutate(version)}>View selected resume</button>}
          <form className="flex flex-wrap items-end gap-3" onSubmit={(event) => {
            event.preventDefault();
            const form = event.currentTarget;
            upload.mutate(new FormData(form), {onSuccess: () => form.reset()});
          }}>
            <label>{versions.data?.length ? 'Upload another resume' : 'Upload your resume'}<input className={fieldClass} type="file" name="file" accept=".pdf,.docx,.doc,.txt" required /></label>
            <button className={buttonClass} disabled={upload.isPending}>Upload</button>
          </form>
          <div className="space-y-1">
            <p className="text-sm text-text-secondary">This is a voice interview. Test your microphone before starting.</p>
            <button className="text-link" type="button" disabled={checkingMic} onClick={testMicrophone}>
              {checkingMic ? 'Checking microphone…' : 'Test microphone'}
            </button>
            {microphone && <p className="text-sm" role="status">{microphone === 'ready'
              ? 'Microphone access confirmed.' : 'Allow microphone access in your browser, then test again.'}</p>}
          </div>
          <label className="flex items-start gap-2">
            <input type="checkbox" checked={accepted} onChange={(event) => setAccepted(event.target.checked)} />
            <span>I agree to live microphone processing and to submit the selected resume and answer transcript for this institution’s assessment. AiiN keeps the transcript for evaluation. Authorized campaign staff may see excerpts in a shared report.</span>
          </label>
          {startRequirements.length > 0 && !early && !expired && <div role="status" className="text-sm text-text-secondary">
            <p>Before you can start</p>
            <ul className="ml-5 list-disc">{startRequirements.map((requirement) => <li key={String(requirement)}>{requirement}</li>)}</ul>
          </div>}
          <button className={buttonClass} disabled={Boolean(early || expired) || !version?.usable || !accepted || microphone !== 'ready' || checkingMic || start.isPending}
            onClick={() => version && start.mutate(version.id)}>
            {start.isPending ? 'Starting…' : early ? 'Interview opens later' : expired ? 'Interview window closed' : 'Start interview'}
          </button>
        </section>}
    </div>}
  </main>;
}
