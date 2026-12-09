import { useCallback, useEffect, useRef, useState } from 'react';
import { Link, useNavigate, useParams } from 'react-router-dom';
import { useAuth } from '../hooks/useAuth';
import { useInterview, useInterviewDispatch } from '../hooks/useInterview';
import { useInterviewVoice, type VoiceMode } from '../hooks/useInterviewVoice';
import { interviewService } from '../services/interviewService';
import { errorMessage } from '../services/workspace';
import type { VoiceLanguage } from '../services/interviewVoice';
import { InterviewStatus, type QuestionResponse } from '../types/interview';
import InterviewProgress from '../components/interview/InterviewProgress';
import ReplayButton from '../components/interview/ReplayButton';
import SubmitButton from '../components/interview/SubmitButton';

type Draft = {
  version: number;
  text: string;
  mode: VoiceMode;
  requestId?: string;
};

export default function InterviewPage() {
  const { sessionId: routeId } = useParams();
  const { sessionId: currentId } = useInterview();
  const { user } = useAuth();
  const sessionId = routeId ?? currentId;
  if (!sessionId || !user) return <main className="mx-auto max-w-3xl px-5 pt-28">
    <h1 className="editorial text-4xl">Open an interview</h1>
    <Link className="text-link" to="/sessions">Go to interview history</Link>
  </main>;
  return <InterviewRoom key={`${user.id}:${sessionId}`} sessionId={sessionId} userId={user.id} />;
}

function readDraft(key: string, version: number): Draft {
  try {
    const saved = JSON.parse(sessionStorage.getItem(key) ?? 'null') as Draft | null;
    if (saved && saved.version === version && typeof saved.text === 'string') return saved;
  } catch {
    // An invalid or unavailable session-storage record has no effect on the interview.
  }
  return { version, text: '', mode: 'typed' };
}

function storeDraft(key: string, value: Draft | null) {
  try {
    if (value !== null) sessionStorage.setItem(key, JSON.stringify(value));
    else sessionStorage.removeItem(key);
  } catch {
    // Keep the current text in memory when browser storage is unavailable.
  }
}

function InterviewRoom({ sessionId, userId }: { sessionId: string; userId: string }) {
  const navigate = useNavigate();
  const dispatch = useInterviewDispatch();
  const key = `aiin.interview-draft.${userId}.${sessionId}`;
  const [question, setQuestion] = useState<QuestionResponse | null>(null);
  const [answer, setAnswer] = useState('');
  const [loading, setLoading] = useState(true);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [seconds, setSeconds] = useState<number | null>(null);
  const pending = useRef(false);
  const deadlineHandled = useRef(false);
  const draft = useRef<Draft>({ version: -1, text: '', mode: 'typed' });

  const updateAnswer = useCallback((text: string, mode: VoiceMode) => {
    const clipped = text.slice(0, 8000);
    if (draft.current.text !== clipped || draft.current.mode !== mode) {
      draft.current = { version: draft.current.version, text: clipped, mode };
      storeDraft(key, draft.current);
    }
    setAnswer(clipped);
  }, [key]);

  const voice = useInterviewVoice(sessionId, updateAnswer);
  const { cancelMic, finishMic, stopVoice } = voice;
  const applyQuestion = useCallback((next: QuestionResponse) => {
    draft.current = readDraft(key, next.runtime_version);
    storeDraft(key, draft.current.text ? draft.current : null);
    setAnswer(draft.current.text);
    setQuestion(next);
  }, [key]);

  const reconnect = useCallback(async () => {
    if (pending.current) return;
    pending.current = true;
    stopVoice();
    cancelMic();
    setLoading(true);
    setError('');
    try {
      applyQuestion(await interviewService.beginInterview(sessionId));
      deadlineHandled.current = false;
    } catch (failure) {
      try {
        const detail = await interviewService.getSessionDetail(sessionId);
        if (detail.status === InterviewStatus.COMPLETED || detail.status === InterviewStatus.FAILED) {
          storeDraft(key, null);
          navigate(`/sessions/${sessionId}`, { replace: true });
          return;
        }
        if (detail.status === InterviewStatus.CREATED || detail.status === InterviewStatus.PARSING) {
          navigate(`/preparing/${sessionId}`, { replace: true });
          return;
        }
      } catch {
        // Surface the initial reconnect failure.
      }
      setError(errorMessage(failure));
    } finally {
      pending.current = false;
      setLoading(false);
    }
  }, [applyQuestion, cancelMic, key, navigate, sessionId, stopVoice]);

  useEffect(() => {
    void reconnect();
    const onOnline = () => void reconnect();
    window.addEventListener('online', onOnline);
    return () => window.removeEventListener('online', onOnline);
  }, [reconnect]);

  const finish = useCallback(async () => {
    if (pending.current) return;
    pending.current = true;
    setBusy(true);
    setError('');
    stopVoice();
    try {
      await finishMic();
      await interviewService.finish(sessionId);
      storeDraft(key, null);
      navigate(`/sessions/${sessionId}`, { replace: true });
    } catch (failure) {
      setError(errorMessage(failure));
    } finally {
      pending.current = false;
      setBusy(false);
    }
  }, [finishMic, key, navigate, sessionId, stopVoice]);

  const deadline = question?.deadline_at;
  useEffect(() => {
    if (!deadline) return;
    const tick = () => {
      const value = Math.max(0, Math.ceil((Date.parse(deadline) - Date.now()) / 1000));
      setSeconds(value);
      if (!value && !pending.current && !deadlineHandled.current) {
        deadlineHandled.current = true;
        void finish();
      }
    };
    tick();
    const timer = window.setInterval(tick, 1000);
    return () => window.clearInterval(timer);
  }, [deadline, finish]);

  async function submit() {
    if (!question || pending.current || !draft.current.text.trim()) return;
    pending.current = true;
    setBusy(true);
    setError('');
    voice.stopVoice();
    try {
      await voice.finishMic();
      const current = draft.current;
      current.requestId ??= crypto.randomUUID();
      storeDraft(key, current);
      const submittedAt = performance.now();
      const response = await interviewService.submitAnswer(sessionId, {
        answer: current.text.trim(),
        question_id: question.question_id,
        runtime_version: question.runtime_version,
        input_mode: current.mode,
        submission_id: current.requestId,
        voice_metrics: voice.metrics.current,
      });
      storeDraft(key, null);
      voice.metrics.current = {};
      if (response.interview_completed) {
        if (response.report) {
          dispatch({ type: 'SET_SESSION', payload: { sessionId, status: InterviewStatus.COMPLETED } });
          dispatch({ type: 'SET_REPORT', payload: response.report });
          navigate('/report', { replace: true });
        } else {
          navigate(`/sessions/${sessionId}`, { replace: true });
        }
      } else if (response.current_question) {
        applyQuestion(response.current_question);
        if (voice.autoPlay) voice.play(response.current_question, submittedAt);
      }
    } catch (failure) {
      setError(errorMessage(failure));
    } finally {
      pending.current = false;
      setBusy(false);
    }
  }

  if (loading || !question) return (
    <main className="mx-auto min-h-screen max-w-3xl px-5 pb-16 pt-28 sm:px-8">
      <h1 className="editorial text-4xl">{loading ? 'Connecting to interview…' : 'Interview unavailable'}</h1>
      {error && <p className="mt-4" role="alert">{error}</p>}
      {!loading && <button className="primary-action mt-5" onClick={() => void reconnect()}>Reconnect</button>}
    </main>
  );

  const clock = seconds === null ? null : `${Math.floor(seconds / 60)}:${String(seconds % 60).padStart(2, '0')}`;
  return (
    <main className="mx-auto min-h-screen max-w-3xl px-5 pb-16 pt-28 sm:px-8">
      <InterviewProgress mainQuestionsCompleted={question.main_questions_completed} totalMainQuestions={question.total_main_questions} />
      <section className="mt-8">
        <div className="flex flex-wrap items-center justify-between gap-4 border-b border-border pb-5">
          <p className="eyebrow text-text-muted">
            {question.question_type === 'FOLLOW_UP' ? `Follow-up · ${question.section_title}` : question.section_title}
          </p>
          <div className="flex items-center gap-4">
            <p className="mono text-text-muted">
              {question.question_type === 'FOLLOW_UP'
                ? `TURN ${String(question.turn_number).padStart(2, '0')}`
                : `QUESTION ${question.main_question_number} / ${question.total_main_questions}`}
            </p>
            {clock !== null && <p className="mono tabular-nums" aria-label={`${seconds} seconds remaining`}>{clock}</p>}
          </div>
        </div>

        {question.interviewer_message && <p className="mt-5 text-sm text-text-secondary">{question.interviewer_message}</p>}
        <h1 className="editorial mt-4 text-4xl leading-tight sm:text-5xl">{question.question}</h1>
        <div className="mt-6 flex flex-wrap items-end gap-4">
          <label className="text-sm">Answer mode<select className="form-control mt-1" value={voice.mode} onChange={(event) => voice.selectMode(event.target.value as VoiceMode)} disabled={busy}>
            <option value="browser">Browser voice</option>
            {question.managed_speech && <option value="sarvam">Sarvam voice</option>}
            <option value="typed">Typed</option>
          </select></label>
          {voice.mode !== 'typed' && <label className="text-sm">Speech language<select className="form-control mt-1" value={voice.language} disabled={busy || voice.recording || voice.speaking} onChange={(event) => voice.setLanguage(event.target.value as VoiceLanguage)}>
            <option value="auto">{voice.mode === 'sarvam' ? 'Auto-detect' : 'English (default)'}</option>
            <option value="en-IN">English (India)</option>
            <option value="hi-IN">Hindi</option>
          </select></label>}
        </div>
        {voice.mode === 'sarvam' && <p className="mt-2 text-sm text-text-secondary">Sarvam processes microphone audio for live transcription.</p>}
        <div className="mt-4 flex flex-wrap items-center gap-4">
          {voice.mode !== 'typed' && <>
            <ReplayButton onReplay={() => { voice.setAutoPlay(true); voice.play(question); }} disabled={busy || voice.recording} />
            {voice.recording ? <button className="text-link" disabled={busy} onClick={() => void voice.finishMic()}>Finish speaking</button>
              : <button className="text-link" disabled={busy} onClick={() => void voice.startMic(question, draft.current.text)}>
                {voice.speaking ? 'Interrupt and speak' : 'Start microphone'}
              </button>}
            {voice.autoPlay && <button className="text-link" onClick={() => { voice.setAutoPlay(false); voice.stopVoice(); }}>Mute interviewer</button>}
          </>}
        </div>
        {voice.recording && <p className="mt-2 text-sm text-text-secondary" role="status">Microphone active. Review your transcript before submitting.</p>}
        {voice.message && <p className="mt-2 text-sm text-text-secondary" role="status">{voice.message}</p>}
        <label className="form-label mt-6" htmlFor="candidate-answer">Your answer</label>
        <textarea id="candidate-answer" className="form-control min-h-48 resize-y leading-7" placeholder="Type your answer or use the microphone." maxLength={8000}
          value={answer} disabled={busy} onChange={(event) => {
            voice.cancelMic();
            updateAnswer(event.target.value, 'typed');
          }}
        />
        {error && <p className="mt-4 rounded-lg border border-border bg-surface px-4 py-3 text-sm" role="alert">{error}</p>}
        <div className="mt-6 flex flex-wrap items-center justify-between gap-4">
          <div className="flex flex-wrap gap-4">
            <button className="text-link text-sm" disabled={busy} onClick={() => void reconnect()}>Reconnect</button>
            <button className="text-link text-sm" disabled={busy} onClick={() => void finish()}>Finish interview</button>
          </div>
          <SubmitButton disabled={busy || !answer.trim()} isSubmitting={busy} onSubmit={() => void submit()} />
        </div>
      </section>
    </main>
  );
}
