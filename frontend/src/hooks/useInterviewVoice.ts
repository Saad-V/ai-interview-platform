import { useCallback, useEffect, useRef, useState } from 'react';
import { useSpeechRecognition } from './useSpeechRecognition';
import { useSpeechSynthesis } from './useSpeechSynthesis';
import { openInterviewMicrophone, type InterviewMicrophone } from '../services/interviewMicrophone';
import { playManagedSpeech, startManagedTranscription, type VoiceLanguage } from '../services/interviewVoice';
import type { QuestionResponse, VoiceMetrics } from '../types/interview';

export type VoiceMode = 'browser' | 'sarvam';

export function useInterviewVoice(sessionId: string, onDraft: (answer: string, mode: VoiceMode) => void) {
  const [language, setLanguage] = useState<VoiceLanguage>('auto');
  const [microphoneId, setMicrophoneId] = useState('');
  const [speaking, setSpeaking] = useState(false);
  const [heardQuestion, setHeardQuestion] = useState(false);
  const [connecting, setConnecting] = useState(false);
  const [recording, setRecording] = useState(false);
  const [waitingForSpeech, setWaitingForSpeech] = useState(false);
  const [finishing, setFinishing] = useState(false);
  const [preview, setPreview] = useState('');
  const [message, setMessage] = useState('');
  const playback = useRef<AbortController | null>(null);
  const microphone = useRef<AbortController | null>(null);
  const finishRecording = useRef<(() => Promise<void>) | null>(null);
  const audioContext = useRef<AudioContext | null>(null);
  const browserPlayback = useRef(false);
  const metrics = useRef<VoiceMetrics>({});
  const { startListening, cancelListening, finishListening } = useSpeechRecognition();
  const { speak, stop } = useSpeechSynthesis();

  const unlockAudio = useCallback(() => {
    if (!window.AudioContext) return;
    try {
      audioContext.current ??= new AudioContext();
      void audioContext.current.resume().catch(() => {});
    } catch {
      browserPlayback.current = true;
    }
  }, []);

  const stopVoice = useCallback(() => {
    playback.current?.abort();
    playback.current = null;
    stop();
    setSpeaking(false);
  }, [stop]);

  const cancelMic = useCallback(() => {
    microphone.current?.abort();
    microphone.current = null;
    finishRecording.current = null;
    cancelListening();
    setConnecting(false);
    setRecording(false);
    setWaitingForSpeech(false);
    setPreview('');
  }, [cancelListening]);

  const finishMic = useCallback(async () => {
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
        control.abort();
      }
    } finally {
      if (microphone.current === control) {
        microphone.current = null;
        setWaitingForSpeech(false);
        setConnecting(false);
      }
      setPreview('');
      setFinishing(false);
    }
  }, [finishListening]);

  const startMic = useCallback(async (
    question: QuestionResponse,
    draft: string,
    { automatic = false, deviceId = microphoneId, speechLanguage = language } = {},
  ) => {
    if (!automatic) stopVoice();
    cancelMic();
    setMessage('');
    let start = performance.now();
    const control = new AbortController();
    microphone.current = control;
    if (!automatic) setConnecting(true);
    let capture: InterviewMicrophone | undefined;
    let committed: string[] = [];
    function deliver(final: string, partial: string, mode: VoiceMode) {
      if (control.signal.aborted) return;
      if (partial.trim()) metrics.current.first_partial_ms ??= Math.round(performance.now() - start);
      if (final.trim()) metrics.current.first_final_ms ??= Math.round(performance.now() - start);
      setPreview(partial);
      const text = [draft.trim(), final.trim()].filter(Boolean).join(' ');
      if (final.trim()) onDraft(text.slice(0, 8000), mode);
    }
    const ended = () => {
      if (microphone.current !== control) return;
      setRecording(false);
      setPreview('');
      capture?.close();
    };
    try {
      if (automatic || question.managed_speech) {
        try {
          capture = await openInterviewMicrophone(deviceId, control.signal);
        } catch (error) {
          if (automatic || deviceId || (error instanceof DOMException && error.name === 'NotAllowedError')) throw error;
          control.signal.throwIfAborted();
          setMessage('Managed transcription is unavailable. Trying browser voice.');
        }
      }
      if (automatic && capture) {
        setWaitingForSpeech(true);
        await capture.waitForSpeech();
        control.signal.throwIfAborted();
        setWaitingForSpeech(false);
        stopVoice();
        setHeardQuestion(true);
        setConnecting(true);
        start = performance.now();
      }
      if (question.managed_speech && capture) {
        try {
          const finish = await startManagedTranscription({
            sessionId, version: question.runtime_version, language: speechLanguage, signal: control.signal,
          }, capture, (text, final) => {
            if (final && text.trim()) committed = [...committed, text.trim()];
            deliver(committed.join(' '), final ? '' : text, 'sarvam');
          }, setMessage, ended);
          if (!control.signal.aborted) {
            finishRecording.current = finish;
            setRecording(true);
          }
          return;
        } catch (error) {
          if (error instanceof DOMException && error.name === 'NotAllowedError') throw error;
          if (control.signal.aborted) return;
          if (deviceId) {
            capture.close();
            setMessage('The selected microphone could not connect. Check the device or select System default.');
            return;
          }
          setMessage('Managed transcription is unavailable. Trying browser voice.');
        }
      }
      startListening(speechLanguage === 'auto' ? 'en-IN' : speechLanguage,
        (final, partial) => deliver(final, partial, 'browser'), setMessage, ended,
        capture?.track.readyState === 'live' ? capture.track : undefined);
      setRecording(true);
    } catch (error) {
      if (!control.signal.aborted) {
        ended();
        setWaitingForSpeech(false);
        setMessage(error instanceof DOMException && error.name === 'NotAllowedError'
          ? 'Allow microphone access in your browser, then try recording again.'
          : automatic ? 'Automatic microphone detection is unavailable. Check your input or select Start speaking.'
            : 'Voice transcription is unavailable. Check your microphone connection and try again.');
      }
    } finally {
      if (microphone.current === control) setConnecting(false);
    }
  }, [language, microphoneId, sessionId, onDraft, stopVoice, cancelMic, startListening]);

  const play = useCallback((question: QuestionResponse, draft: string, submittedAt?: number) => {
    stopVoice();
    const control = new AbortController();
    playback.current = control;
    void startMic(question, draft, { automatic: true });
    const start = performance.now();
    const text = [question.interviewer_message, question.question].filter(Boolean).join(' ');
    setMessage('');
    setSpeaking(true);
    setHeardQuestion(false);
    const heard = () => {
      if (control.signal.aborted) return;
      setHeardQuestion(true);
      metrics.current.first_audible_ms = Math.round(performance.now() - start);
      if (submittedAt !== undefined) metrics.current.turn_to_audio_ms = Math.round(performance.now() - submittedAt);
    };
    const ended = (success: boolean) => {
      if (control.signal.aborted) return;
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
        }, audioContext.current, heard).then(() => ended(true)).catch(() => {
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
    playback.current?.abort();
    microphone.current?.abort();
    stop();
    const context = audioContext.current;
    audioContext.current = null;
    if (context && context.state !== 'closed') void context.close().catch(() => {});
  }, [stop]);

  return {
    language, setLanguage, microphoneId, setMicrophoneId, speaking, heardQuestion, recording, waitingForSpeech, connecting, finishing, preview, message,
    unlockAudio, play, stopVoice, startMic, finishMic, cancelMic, metrics,
  };
}
