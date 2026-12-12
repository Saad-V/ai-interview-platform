import { useCallback, useEffect, useRef, useState } from 'react';
import { Link, useNavigate, useParams } from 'react-router-dom';
import { AudioLines, CircleHelp, Clock3, Maximize, Mic, MicOff, PhoneOff, RotateCw, Send, Settings2, Volume2 } from 'lucide-react';
import { useAuth } from '../hooks/useAuth';
import { useInterview } from '../hooks/useInterview';
import { useInterviewVoice, type VoiceMode } from '../hooks/useInterviewVoice';
import { interviewService } from '../services/interviewService';
import { errorMessage } from '../services/workspace';
import type { VoiceLanguage } from '../services/interviewVoice';
import { InterviewStatus, type QuestionResponse } from '../types/interview';
import InterviewCamera from '../components/interview/InterviewCamera';
import InterviewRoomForm from '../components/interview/InterviewRoomForm';
import './interview-room.css';

type Draft = {
  version: number;
  text: string;
  mode?: VoiceMode;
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
    if (saved && saved.version === version && typeof saved.text === 'string'
      && (saved.mode === 'browser' || saved.mode === 'sarvam')) return saved;
  } catch {
    // An invalid or unavailable session-storage record has no effect on the interview.
  }
  return { version, text: '' };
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
  const key = `aiin.interview-draft.${userId}.${sessionId}`;
  const completionPath = `/interview/${sessionId}/complete`;
  const [question, setQuestion] = useState<QuestionResponse | null>(null);
  const [answer, setAnswer] = useState('');
  const [loading, setLoading] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [seconds, setSeconds] = useState<number | null>(null);
  const [deadline, setDeadline] = useState<string | null>(null);
  const [online, setOnline] = useState(() => navigator.onLine);
  const [supportOpen, setSupportOpen] = useState(false);
  const [fullscreen, setFullscreen] = useState(false);
  const [enteringFullscreen, setEnteringFullscreen] = useState(false);
  const [fullscreenError, setFullscreenError] = useState('');
  const room = useRef<HTMLElement>(null);
  const pending = useRef(false);
  const deadlineHandled = useRef(false);
  const draft = useRef<Draft>({ version: -1, text: '' });
  const started = useRef(false);
  const mounted = useRef(false);

  const updateAnswer = useCallback((text: string, mode: VoiceMode) => {
    const clipped = text.slice(0, 8000);
    if (draft.current.text !== clipped || draft.current.mode !== mode) {
      draft.current = { version: draft.current.version, text: clipped, mode };
      storeDraft(key, draft.current);
    }
    setAnswer(clipped);
  }, [key]);

  const voice = useInterviewVoice(sessionId, updateAnswer);
  const { cancelMic, finishMic, play, stopVoice, unlockAudio } = voice;
  const isFullscreen = useCallback(() => room.current !== null && document.fullscreenElement === room.current, []);
  const applyQuestion = useCallback((next: QuestionResponse) => {
    draft.current = readDraft(key, next.runtime_version);
    storeDraft(key, draft.current.text ? draft.current : null);
    setAnswer(draft.current.text);
    setDeadline(next.deadline_at);
    setQuestion(next);
  }, [key]);

  const reconnect = useCallback(async () => {
    if (pending.current || !isFullscreen()) return;
    pending.current = true;
    started.current = true;
    stopVoice();
    cancelMic();
    setQuestion(null);
    setLoading(true);
    setError('');
    try {
      const next = await interviewService.beginInterview(sessionId);
      if (!mounted.current) return;
      applyQuestion(next);
      deadlineHandled.current = false;
      if (isFullscreen()) play(next, draft.current.text);
    } catch (failure) {
      if (!mounted.current) return;
      try {
        const detail = await interviewService.getSessionDetail(sessionId);
        if (detail.status === InterviewStatus.COMPLETED || detail.status === InterviewStatus.FAILED) {
          storeDraft(key, null);
          navigate(detail.completed_at ? completionPath : `/sessions/${sessionId}`, { replace: true });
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
  }, [applyQuestion, cancelMic, completionPath, isFullscreen, key, navigate, play, sessionId, stopVoice]);

  useEffect(() => {
    mounted.current = true;
    const onOnline = () => {
      setOnline(true);
      if (started.current) void reconnect();
    };
    const onOffline = () => setOnline(false);
    const onFullscreenChange = () => {
      const active = isFullscreen();
      setFullscreen(active);
      if (!active) {
        stopVoice();
        cancelMic();
        setSupportOpen(false);
      }
    };
    document.addEventListener('fullscreenchange', onFullscreenChange);
    window.addEventListener('online', onOnline);
    window.addEventListener('offline', onOffline);
    return () => {
      mounted.current = false;
      document.removeEventListener('fullscreenchange', onFullscreenChange);
      window.removeEventListener('online', onOnline);
      window.removeEventListener('offline', onOffline);
    };
  }, [cancelMic, isFullscreen, reconnect, stopVoice]);

  async function connectWithAudio() {
    if (enteringFullscreen) return;
    setFullscreenError('');
    unlockAudio();
    if (!isFullscreen()) {
      if (!room.current?.requestFullscreen || !document.fullscreenEnabled) {
        setFullscreenError('Fullscreen is unavailable. Open this interview in a browser that supports fullscreen.');
        return;
      }
      try {
        setEnteringFullscreen(true);
        await room.current.requestFullscreen();
      } catch {
        setFullscreenError('Fullscreen could not open. Allow fullscreen in your browser and try again.');
        return;
      } finally {
        setEnteringFullscreen(false);
      }
    }
    if (!mounted.current || !isFullscreen()) return;
    setFullscreen(true);
    void reconnect();
  }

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
      navigate(completionPath, { replace: true });
    } catch (failure) {
      setError(errorMessage(failure));
    } finally {
      pending.current = false;
      setBusy(false);
    }
  }, [completionPath, finishMic, key, navigate, sessionId, stopVoice]);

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
    if (!question || !isFullscreen() || pending.current || !draft.current.text.trim() || !draft.current.mode) return;
    pending.current = true;
    setBusy(true);
    setError('');
    voice.stopVoice();
    try {
      await voice.finishMic();
      const current = draft.current;
      if (!current.mode) return;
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
      if (!mounted.current) return;
      storeDraft(key, null);
      voice.metrics.current = {};
      if (response.interview_completed) {
        navigate(completionPath, { replace: true });
      } else if (response.current_question) {
        applyQuestion(response.current_question);
        if (isFullscreen()) play(response.current_question, draft.current.text, submittedAt);
      }
    } catch (failure) {
      setError(errorMessage(failure));
    } finally {
      pending.current = false;
      setBusy(false);
    }
  }

  const clock = seconds === null ? '–:––' : `${Math.floor(seconds / 60)}:${String(seconds % 60).padStart(2, '0')}`;
  const micBusy = busy || voice.connecting || voice.recording || voice.finishing;
  const sections = question?.sections ?? [];
  const completedSections = sections.filter(([, complete, total]) => complete === total).length;
  const phase = !question ? (loading ? 'Connecting…' : 'Voice interview')
    : busy ? 'Processing…'
      : voice.speaking ? (voice.heardQuestion
        ? voice.waitingForSpeech ? 'Interviewer speaking · Speak to interrupt' : 'Interviewer speaking'
        : 'Preparing audio…')
        : voice.connecting ? 'Connecting microphone…'
          : voice.finishing ? 'Finishing transcript…'
            : voice.recording ? 'Listening to you'
              : !voice.heardQuestion ? 'Play the question to continue'
                : answer.trim() ? 'Answer ready to send' : voice.waitingForSpeech ? 'Speak to answer' : 'Ready for your answer';

  return (
    <main ref={room} className="interview-room" aria-label="AiiN interview room">
      <header className="interview-header">
        <div className="interview-brand">
          <span>AiiN<span aria-hidden="true">.</span></span>
          <small data-online={online && Boolean(question)}>{!online ? 'Offline' : question ? 'Connected' : loading ? 'Connecting' : 'Interview room'}</small>
        </div>
        <div className="interview-progress" aria-label="Interview progress">
          {sections.length > 0 ? <>
            <p>{completedSections}/{sections.length} sections completed</p>
            <ol>
              {sections.map(([category, complete, total]) => (
                <li key={category} aria-label={`${category.toLowerCase()}, ${complete} of ${total} questions completed`}
                  aria-current={category === question?.section_category ? 'step' : undefined}
                  data-complete={complete === total}>
                  <span style={{ width: `${100 * complete / total}%` }} />
                </li>
              ))}
            </ol>
          </> : question && <p>Question {question.main_question_number} of {question.total_main_questions}</p>}
        </div>
        <div className="interview-clock" role="timer" aria-label={seconds === null ? 'Interview timer' : `${seconds} seconds remaining`}
          data-low={seconds !== null && seconds < 60}>
          <Clock3 size={17} aria-hidden="true" />{clock}
        </div>
      </header>

      <div className="interview-stage">
        {(!online || fullscreenError || error || (fullscreen && voice.message)) && <div className="interview-notice" role="alert">
          {!online ? 'Connection lost. Reconnect to continue.' : fullscreenError || error || voice.message}
        </div>}
        <div className="interview-presence" data-speaking={voice.speaking && voice.heardQuestion} data-listening={voice.recording}>
          <div className="interview-orb" aria-hidden="true"><AudioLines size={46} strokeWidth={1.55} /></div>
          <h1>{!fullscreen ? 'Fullscreen required' : question ? 'AiiN interviewer' : phase}</h1>
          {fullscreen && question && <p role="status">{phase}</p>}
          {!fullscreen ? <>
            <p>{started.current ? 'Return to fullscreen to continue. The interview timer keeps running.' : 'Enter fullscreen to start your voice interview.'}</p>
            <button className="interview-button interview-primary" disabled={enteringFullscreen} onClick={() => void connectWithAudio()}>
              <Maximize size={18} aria-hidden="true" /> {started.current ? 'Return to fullscreen' : 'Start in fullscreen'}
            </button>
          </> : !question && !loading && <>
            <button className="interview-button interview-primary" onClick={() => void connectWithAudio()}>
              <RotateCw size={18} aria-hidden="true" /> Reconnect
            </button>
          </>}
        </div>
      </div>

      <div className="interview-bottom">
        {fullscreen && <InterviewCamera microphoneId={voice.microphoneId} onMicrophoneChange={(deviceId) => {
          voice.setMicrophoneId(deviceId);
          if (question && voice.waitingForSpeech) void voice.startMic(question, draft.current.text, { automatic: true, deviceId });
        }}
          microphoneBusy={micBusy || voice.speaking} deviceSelection={Boolean(question?.managed_speech && navigator.mediaDevices)} />}
        {fullscreen && question && <section className="interview-captions" aria-labelledby="interviewer-caption-title">
          <div className="interview-caption-heading">
            <h2 id="interviewer-caption-title">Interviewer captions</h2>
            <span>{question.section_title}</span>
          </div>
          <div className="interview-caption-text" tabIndex={0}>
            {question.interviewer_message && <p>{question.interviewer_message}</p>}
            <p>{question.question}</p>
          </div>
          <div className="interview-transcript">
            {answer || voice.preview ? <details open={voice.recording || undefined}>
              <summary>Your transcript</summary>
              <p tabIndex={0}>{answer}{voice.preview && <span> {voice.preview}</span>}</p>
              {answer && !micBusy && <button className="interview-button" type="button"
                onClick={() => { if (draft.current.mode) updateAnswer('', draft.current.mode); }}>Clear transcript</button>}
            </details> : null}
          </div>
        </section>}
      </div>

      <footer className="interview-footer">
        {fullscreen && question && <details className="interview-settings">
          <summary className="interview-button"><Settings2 size={17} aria-hidden="true" /> Audio settings</summary>
          <div>
            <label htmlFor="interview-language">Speech language</label>
            <select id="interview-language" value={voice.language} disabled={micBusy || voice.speaking}
              onChange={(event) => {
                const speechLanguage = event.target.value as VoiceLanguage;
                voice.setLanguage(speechLanguage);
                if (voice.waitingForSpeech) void voice.startMic(question, draft.current.text, { automatic: true, speechLanguage });
              }}>
              <option value="auto">{question.managed_speech ? 'Auto-detect' : 'English (default)'}</option>
              <option value="en-IN">English (India)</option>
              <option value="hi-IN">{question.managed_speech ? 'Hindi / English (mixed)' : 'Hindi'}</option>
            </select>
            {question.managed_speech && <small>Sarvam processes audio while the microphone is active.</small>}
            <button className="interview-button" disabled={busy || voice.finishing} onClick={() => void connectWithAudio()}>
              <RotateCw size={16} aria-hidden="true" /> Reconnect
            </button>
          </div>
        </details>}
        {fullscreen && question && <div className="interview-controls" aria-label="Interview controls">
          <button className="interview-button" disabled={micBusy || voice.speaking} onClick={() => play(question, draft.current.text)}>
            <Volume2 size={18} aria-hidden="true" /> {voice.heardQuestion ? 'Replay' : 'Play question'}
          </button>
          {voice.recording ? <button className="interview-button interview-primary" disabled={busy}
            onClick={() => void finishMic()}><MicOff size={18} aria-hidden="true" /> Finish speaking</button>
            : answer.trim() && !micBusy && !voice.speaking ? <>
              <button className="interview-button" disabled={!voice.heardQuestion}
                onClick={() => void voice.startMic(question, draft.current.text)}><Mic size={18} aria-hidden="true" /> Keep speaking</button>
              <button className="interview-button interview-primary" onClick={() => void submit()}>
                <Send size={17} aria-hidden="true" /> Send answer
              </button>
            </> : !voice.speaking && !voice.waitingForSpeech && <button className="interview-button interview-primary" disabled={micBusy || !voice.heardQuestion}
              onClick={() => void voice.startMic(question, draft.current.text)}>
              <Mic size={18} aria-hidden="true" /> Start speaking
            </button>}
          <button className="interview-button interview-end" disabled={busy}
            onClick={() => { if (window.confirm('Finish this interview and submit it for review?')) void finish(); }}>
            <PhoneOff size={17} aria-hidden="true" /> End interview
          </button>
        </div>}
        <button className="interview-button interview-help" onClick={() => setSupportOpen(true)}>
          <CircleHelp size={17} aria-hidden="true" /> Help
        </button>
      </footer>
      {supportOpen && <InterviewRoomForm sessionId={sessionId} onClose={() => setSupportOpen(false)} />}
    </main>
  );
}
