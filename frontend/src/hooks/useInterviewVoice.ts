import { useCallback, useEffect, useRef, useState } from 'react';
import { isAxiosError } from 'axios';
import { useSpeechRecognition } from './useSpeechRecognition';
import { useSpeechSynthesis } from './useSpeechSynthesis';
import { openInterviewMicrophone, type InterviewMicrophone } from '../services/interviewMicrophone';
import { playManagedSpeech, startManagedTranscription, type VoiceLanguage } from '../services/interviewVoice';
import type { QuestionResponse, VoiceMetrics } from '../types/interview';

export type VoiceMode = 'browser' | 'sarvam';
const ANSWER_PAUSE_MS = 1900;

export function useInterviewVoice(sessionId: string, onDraft: (answer: string, mode: VoiceMode) => void) {
  const [language, setLanguage] = useState<VoiceLanguage>('auto');
  const [microphoneId, setMicrophoneId] = useState('');
  const [speaking, setSpeaking] = useState(false);
  const [heardQuestion, setHeardQuestion] = useState(false);
  const [connecting, setConnecting] = useState(false);
  const [recording, setRecording] = useState(false);
  const [waitingForSpeech, setWaitingForSpeech] = useState(false);
  const [finishing, setFinishing] = useState(false);
  const [message, setMessage] = useState('');
  const [completedTurn, setCompletedTurn] = useState<number | null>(null);
  const audible = useRef(false);
  const playback = useRef<AbortController | null>(null);
  const microphone = useRef<AbortController | null>(null);
  const finishRecording = useRef<(() => Promise<void>) | null>(null);
  const meter = useRef<HTMLSpanElement>(null);
  const reference = useRef<AnalyserNode | null>(null);
  const audioContext = useRef<AudioContext | null>(null);
  const browserPlayback = useRef(false);
  const metrics = useRef<VoiceMetrics>({});
  const { startListening, cancelListening, finishListening } = useSpeechRecognition();
  const { speak, stop } = useSpeechSynthesis();

  const unlockAudio = useCallback(() => {
    if (!window.AudioContext) return;
    try {
      audioContext.current ??= new AudioContext({ sampleRate: 16000 });
      void audioContext.current.resume().catch(() => {});
    } catch {
      browserPlayback.current = true;
    }
  }, []);

  const stopVoice = useCallback(() => {
    audible.current = false;
    reference.current = null;
    playback.current?.abort();
    playback.current = null;
    stop();
    if (audioContext.current?.state === 'suspended') void audioContext.current.resume().catch(() => {});
    if (window.speechSynthesis?.paused) window.speechSynthesis.resume();
    setSpeaking(false);
  }, [stop]);

  const cancelMic = useCallback(() => {
    setCompletedTurn(null);
    microphone.current?.abort();
    microphone.current = null;
    finishRecording.current = null;
    cancelListening();
    setConnecting(false);
    setRecording(false);
    setWaitingForSpeech(false);
  }, [cancelListening]);

  const finishMic = useCallback(async (completingTurn = false) => {
    const control = microphone.current;
    if (!control) return;
    setRecording(false);
    setFinishing(true);
    const finish = finishRecording.current;
    finishRecording.current = null;
    try {
      if (finish) await finish();
      else {
        await finishListening();
        if (!completingTurn) control.abort();
      }
    } finally {
      if (microphone.current === control) {
        microphone.current = null;
        setWaitingForSpeech(false);
        setConnecting(false);
      }
      setFinishing(false);
    }
  }, [finishListening]);

  const startMic = useCallback(async (
    question: QuestionResponse,
    draft: string,
    { deviceId = microphoneId, speechLanguage = language } = {},
  ) => {
    cancelMic();
    setMessage('');
    let start = performance.now();
    const control = new AbortController();
    microphone.current = control;
    let capture: InterviewMicrophone | undefined;
    const committed: string[] = [];
    let silenceTimer: number | undefined;
    let finishingTurn = false;
    let failed = false;
    let hasFinal = false;
    let lastPartial = '';
    let providerQuiet = false;
    let partialPending = false;
    let listening = false;
    const current = () => microphone.current === control && !control.signal.aborted;
    control.signal.addEventListener('abort', () => window.clearTimeout(silenceTimer), { once: true });

    function recognitionError(message: string) {
      if (!current()) return;
      failed = true;
      setMessage(message);
    }

    async function completeTurn() {
      if (!current() || finishingTurn) return;
      finishingTurn = true;
      window.clearTimeout(silenceTimer);
      await finishMic(true);
      capture?.close();
      if (control.signal.aborted || failed) return;
      if (hasFinal && !partialPending) {
        setCompletedTurn(question.runtime_version);
      } else if (!hasFinal) {
        void startMic(question, draft, { deviceId, speechLanguage });
        setMessage('I missed that. Please repeat your answer.');
      } else {
        setMessage('The last phrase was incomplete. Reconnect to continue your answer.');
      }
    }

    function resetPause() {
      if (!current() || !listening || finishingTurn) return;
      window.clearTimeout(silenceTimer);
      silenceTimer = window.setTimeout(() => void completeTurn(), ANSWER_PAUSE_MS);
    }
    function deliver(final: string, partial: string, mode: VoiceMode) {
      if (control.signal.aborted) return;
      hasFinal = Boolean(final.trim());
      partialPending = Boolean(partial.trim());
      if (partialPending && partial.trim() !== lastPartial) resetPause();
      lastPartial = partial.trim();
      if (partial.trim()) metrics.current.first_partial_ms ??= Math.round(performance.now() - start);
      if (final.trim()) metrics.current.first_final_ms ??= Math.round(performance.now() - start);
      const text = [draft.trim(), final.trim()].filter(Boolean).join(' ');
      if (final.trim()) onDraft(text.slice(0, 8000), mode);
    }
    const ended = () => {
      if (microphone.current !== control) return;
      setRecording(false);
      capture?.close();
      if (listening && !finishingTurn && !control.signal.aborted) {
        window.clearTimeout(silenceTimer);
        if (!failed) void completeTurn();
      }
    };
    try {
      capture = await openInterviewMicrophone(deviceId, control.signal, {
        playing: () => audible.current,
        reference: () => reference.current,
        onLevel: (level) => {
          meter.current?.style.setProperty('--level', Math.round(level * 100) + '%');
        },
        onSpeech: () => {
          if (!providerQuiet) resetPause();
        },
      });
      control.signal.throwIfAborted();
      setWaitingForSpeech(true);
      await capture.waitForSpeech();
      control.signal.throwIfAborted();
      setWaitingForSpeech(false);
      setMessage('');
      stopVoice();
      setHeardQuestion(true);
      setConnecting(true);
      start = performance.now();
      if (question.managed_speech) {
        try {
          const finish = await startManagedTranscription({
            sessionId, version: question.runtime_version, language: speechLanguage, signal: control.signal,
          }, capture, (text, final) => {
            if (final && text.trim()) committed.push(text.trim());
            deliver(committed.join(' '), final ? '' : text, 'sarvam');
          }, recognitionError, ended, (speaking) => {
            providerQuiet = !speaking;
            if (speaking) resetPause();
          });
          if (!control.signal.aborted) {
            finishRecording.current = finish;
            listening = true;
            resetPause();
            setRecording(true);
          }
          return;
        } catch (error) {
          if (error instanceof DOMException && error.name === 'NotAllowedError') throw error;
          if (control.signal.aborted) return;
          if (isAxiosError(error) && [403, 409].includes(error.response?.status ?? 0)) {
            capture.close();
            setMessage(error.response?.data?.detail || 'Reconnect to continue the interview.');
            return;
          }
          if (deviceId) {
            capture.close();
            setMessage('The selected microphone could not connect. Check the device or select System default.');
            return;
          }
          setMessage('Managed transcription is unavailable. Trying browser voice.');
        }
      }
      startListening(speechLanguage === 'auto' ? 'en-IN' : speechLanguage,
        (final, partial) => deliver(final, partial, 'browser'), recognitionError, ended,
        capture?.track.readyState === 'live' ? capture.track : undefined);
      listening = true;
      resetPause();
      setRecording(true);
    } catch (error) {
      if (!control.signal.aborted) {
        ended();
        setWaitingForSpeech(false);
        setMessage(error instanceof DOMException && error.name === 'NotAllowedError'
          ? 'Allow microphone access in your browser, then try recording again.'
          : 'Voice transcription is unavailable. Check your microphone and reconnect.');
      }
    } finally {
      if (microphone.current === control) setConnecting(false);
    }
  }, [language, microphoneId, sessionId, onDraft, stopVoice, cancelMic, startListening, finishMic]);

  const play = useCallback((question: QuestionResponse, draft: string, submittedAt?: number) => {
    stopVoice();
    const control = new AbortController();
    playback.current = control;
    void startMic(question, draft);
    const start = performance.now();
    const text = [question.interviewer_message, question.question].filter(Boolean).join(' ');
    setMessage('');
    setSpeaking(true);
    setHeardQuestion(false);
    const heard = () => {
      if (control.signal.aborted) return;
      audible.current = true;
      setHeardQuestion(true);
      metrics.current.first_audible_ms = Math.round(performance.now() - start);
      if (submittedAt !== undefined) metrics.current.turn_to_audio_ms = Math.round(performance.now() - submittedAt);
    };
    const ended = (success: boolean) => {
      if (control.signal.aborted) return;
      audible.current = false;
      setSpeaking(false);
      setHeardQuestion(success);
      if (!success) setMessage('Question audio could not play. Check your sound output and select Play question to retry.');
    };
    const native = () => {
      if (!control.signal.aborted) speak(text, {
        onStart: heard, onEnd: ended, language: language === 'hi-IN' ? 'hi-IN' : 'en-IN',
      });
    };
    if (question.managed_speech && !browserPlayback.current) {
      unlockAudio();
      if (audioContext.current) {
        void playManagedSpeech({
          sessionId, version: question.runtime_version, language, signal: control.signal,
        }, audioContext.current, (node) => {
          if (!control.signal.aborted) reference.current = node;
          heard();
        }).then(() => ended(true)).catch(() => {
          if (control.signal.aborted) return;
          browserPlayback.current = true;
          native();
        });
        return;
      }
    }
    native();
  }, [language, speak, sessionId, stopVoice, startMic, unlockAudio]);

  useEffect(() => () => {
    reference.current = null;
    playback.current?.abort();
    microphone.current?.abort();
    stop();
    const context = audioContext.current;
    audioContext.current = null;
    if (context && context.state !== 'closed') void context.close().catch(() => {});
  }, [stop]);

  return {
    meter, language, setLanguage, microphoneId, setMicrophoneId, speaking, heardQuestion, recording, waitingForSpeech, connecting, finishing, message,
    unlockAudio, play, stopVoice, startMic, finishMic, cancelMic, metrics, completedTurn,
  };
}
