import { useEffect, useRef, useState, type FormEvent } from 'react';
import { Link, useLocation, useNavigate } from 'react-router-dom';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { ArrowRight, Check, ChevronDown } from 'lucide-react';
import { useAuth } from '../hooks/useAuth';
import { useInterviewDispatch } from '../hooks/useInterview';
import { InterviewStatus } from '../types/interview';
import api from '../services/api';
import { downloadDocument, fieldClass, formatInTimezone } from '../services/workspace';
import { ActionError } from './workspaces/WorkspaceLayout';
import type { ResumeVersion } from './workspaces/ResumeVersions';
import './invitation.css';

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
  const [showUpload, setShowUpload] = useState(false);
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
  const upload = useMutation({
    mutationFn: async (data: FormData) => (await api.post<ResumeVersion>(endpoint, data)).data,
    onSuccess: (version) => {
      setSelection(version.id);
      setShowUpload(true);
      requestId.current = null;
      return client.invalidateQueries({ queryKey: versionsKey });
    },
  });
  const preview = useMutation({
    mutationFn: ({ id, filename }: ResumeVersion) => downloadDocument(`${endpoint}/${id}/download`, filename),
  });

  function uploadResume(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = event.currentTarget;
    upload.mutate(new FormData(form), { onSuccess: () => form.reset() });
  }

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

  const invitation = details.data;
  if (!invitation) return <main className="reading-page invitation-page space-y-5">
    <h1 className="invitation-title">Interview invitation</h1>
    {!token && <p>Open the link from your invitation email to continue.</p>}
    {isLoading && <p role="status">Loading account…</p>}
    {token && !isLoading && !user && <Link className="invitation-primary" to="/login" state={{ from: { pathname: '/invite' } }}>
      Sign in to open invitation <ArrowRight size={18} aria-hidden="true" />
    </Link>}
    {token && user && details.isPending && <p role="status">Checking invitation…</p>}
    <ActionError error={details.error} />
  </main>;

  const { campaign, unfinished, attempts_remaining: attemptsRemaining } = invitation;
  const timezone = round?.timezone ?? Intl.DateTimeFormat().resolvedOptions().timeZone;
  const blocked = Boolean(early || expired) || !version?.usable || !accepted || microphone !== 'ready' || checkingMic || start.isPending;
  return <main className="reading-page invitation-page invitation-grid">
    <div className="invitation-overview">
      <header>
        <p className="invitation-kicker">Interview invitation</p>
        <h1 className="invitation-title">{campaign.name}</h1>
        <p className="invitation-role">{campaign.role}{campaign.company && ` · ${campaign.company}`}</p>
        {round && <p className="text-sm font-medium">Round {round.number}{round.title && ` · ${round.title}`}</p>}
      </header>
      <dl className="invitation-metrics">
        <div><dt>Duration</dt><dd>{campaign.duration_minutes} min</dd></div>
        <div><dt>Difficulty</dt><dd className="capitalize">{campaign.difficulty.toLowerCase()}</dd></div>
        <div><dt>Attempts left</dt><dd>{attemptsRemaining}</dd></div>
      </dl>
      <dl className="invitation-dates">
        {round && <div><dt>Opens</dt><dd><time dateTime={round.opens_at}>{formatInTimezone(round.opens_at, timezone)}</time></dd></div>}
        <div><dt>Expires</dt><dd><time dateTime={invitation.expires_at}>{formatInTimezone(invitation.expires_at, timezone)}</time></dd></div>
      </dl>
      {round?.preparation && <section className="invitation-preparation">
        <h2 className="font-semibold">Preparation</h2>
        <p className="whitespace-pre-wrap text-text-secondary">{round.preparation}</p>
      </section>}
    </div>

    {unfinished ? <section className="invitation-setup space-y-4" aria-labelledby="invitation-continue">
      <h2 id="invitation-continue">Interview in progress</h2>
      <button className="invitation-primary" type="button" onClick={() => enterAttempt(unfinished)}>
        Continue interview <ArrowRight size={18} aria-hidden="true" />
      </button>
    </section> : attemptsRemaining === 0 ? <section className="invitation-setup space-y-2" aria-labelledby="invitation-used">
      <h2 id="invitation-used">No attempts left</h2>
      <p className="text-text-secondary">All attempts for this invitation have been used.</p>
    </section> : <section className="invitation-setup" aria-labelledby="invitation-setup">
      <h2 id="invitation-setup">Before you start</h2>

      <div className="invitation-step">
        <h3>{version ? <label htmlFor="invitation-resume">Resume</label> : 'Resume'}</h3>
        {version && <>
          <select id="invitation-resume" className={fieldClass} title={version.filename} value={version.id} onChange={(event) => {
            setSelection(event.target.value);
            requestId.current = null;
          }}>
            {versions.data?.map((item) => <option key={item.id} value={item.id}>
              {item.filename}{item.preferred ? ' · preferred' : ''}
              {!item.usable && (item.parsing_status === 'failed' ? ' · unreadable' : ' · processing')}
            </option>)}
          </select>
          <div className="invitation-resume-actions">
            <button className="invitation-text-action" type="button" aria-expanded={showUpload} aria-controls="invitation-upload"
              onClick={() => setShowUpload(!showUpload)}>
              <ChevronDown size={16} aria-hidden="true" /> Upload another resume
            </button>
            <button className="invitation-text-action" type="button" disabled={preview.isPending} onClick={() => preview.mutate(version)}>
              {preview.isPending ? 'Downloading…' : 'Download resume'}
            </button>
          </div>
        </>}
        {!version && versions.isPending && <p className="invitation-note" role="status">Loading resumes…</p>}
        <div id="invitation-upload" hidden={version ? !showUpload : versions.isPending}>
          <form className="invitation-controls" onSubmit={uploadResume}>
            <label className="min-w-0 text-sm font-medium">
              Resume file
              <input className={fieldClass} type="file" name="file" accept=".pdf,.docx,.doc,.txt" required />
            </label>
            <button className="secondary-action invitation-secondary" disabled={upload.isPending}>
              {upload.isPending ? 'Uploading…' : 'Upload'}
            </button>
          </form>
        </div>
        {version && !version.usable && <p className="invitation-note" role="status">
          {version.parsing_status === 'failed' ? 'Choose or upload a readable resume.' : 'Your selected resume is processing.'}
        </p>}
        <ActionError error={versions.error ?? upload.error ?? preview.error} />
      </div>

      <div className="invitation-step invitation-microphone">
        <div>
          <h3>Microphone</h3>
          <p className="invitation-note invitation-mic-status" role="status">
            {checkingMic ? 'Checking microphone access…' : microphone === 'ready'
              ? <><Check size={16} aria-hidden="true" /> Microphone ready</>
              : microphone === 'unavailable' ? 'Allow microphone access in your browser, then test again.'
                : 'Required for this voice interview.'}
          </p>
        </div>
        <button className="secondary-action invitation-secondary" type="button" disabled={checkingMic} onClick={testMicrophone}>
          {microphone === 'ready' ? 'Retest microphone' : 'Test microphone'}
        </button>
      </div>

      <div className="invitation-step">
        <h3>Consent</h3>
        <div className="invitation-consent">
          <label>
            <input type="checkbox" checked={accepted} aria-describedby="invitation-consent-note" onChange={(event) => setAccepted(event.target.checked)} />
            <span>I agree to live microphone processing and to submit the selected resume and answer transcript for this institution’s assessment.</span>
          </label>
          <p id="invitation-consent-note" className="invitation-note">AiiN keeps the transcript for evaluation. Authorized campaign staff may see excerpts in a shared report.</p>
        </div>
      </div>

      <ActionError error={start.error} />
      <div className="invitation-footer">
        <p className="invitation-note" role="status">{expired ? 'The interview window has closed.' : early
          ? 'You can start when the interview window opens.' : 'The interview takes place in fullscreen.'}</p>
        <button className="invitation-primary" type="button" disabled={blocked} onClick={() => version && start.mutate(version.id)}>
          {start.isPending ? 'Starting…' : 'Start interview'} <ArrowRight size={18} aria-hidden="true" />
        </button>
      </div>
    </section>}
  </main>;
}
