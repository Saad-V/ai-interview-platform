import { useCallback, useEffect, useRef, useState } from 'react';
import { useSpeechRecognition } from './useSpeechRecognition';
import { useSpeechSynthesis } from './useSpeechSynthesis';
import { playManagedSpeech, startManagedTranscription, type VoiceLanguage } from '../services/interviewVoice';
import type { QuestionResponse, VoiceMetrics } from '../types/interview';

export type VoiceMode = 'browser' | 'sarvam';

export function useInterviewVoice(sessionId: string, onDraft: (answer: string, mode: VoiceMode) => void) {
  const [language, setLanguage] = useState<VoiceLanguage>('auto');
  const [speaking, setSpeaking] = useState(false);
  const [heardQuestion, setHeardQuestion] = useState(false);
  const [connecting, setConnecting] = useState(false);
  const [recording, setRecording] = useState(false);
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
      else if (await finishListening() === false) control.abort();
    } finally {
      if (microphone.current === control) microphone.current = null;
      setPreview('');
      setFinishing(false);
    }
  }, [finishListening]);

  const play = useCallback((question: QuestionResponse, submittedAt?: number) => {
    stopVoice();
    cancelMic();
    const control = new AbortController();
    playback.current = control;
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
  }, [language, speak, sessionId, stopVoice, cancelMic, unlockAudio]);

  const startMic = useCallback(async (question: QuestionResponse, draft: string) => {
    stopVoice();
    cancelMic();
    setMessage('');
    const start = performance.now();
    const control = new AbortController();
    microphone.current = control;
    setConnecting(true);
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
    };
    try {
      if (question.managed_speech) {
        try {
          const finish = await startManagedTranscription({
            sessionId, version: question.runtime_version, language, signal: control.signal,
          }, (text, final) => {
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
          setMessage('Managed transcription is unavailable. Trying browser voice.');
        }
      }
      startListening(language === 'auto' ? 'en-IN' : language,
        (final, partial) => deliver(final, partial, 'browser'), setMessage, ended);
      setRecording(true);
    } catch (error) {
      if (!control.signal.aborted) {
        ended();
        setMessage(error instanceof DOMException && error.name === 'NotAllowedError'
          ? 'Allow microphone access in your browser, then try recording again.'
          : 'Voice transcription is unavailable. Check your microphone connection and try again in a browser that supports voice recognition.');
      }
    } finally {
      if (microphone.current === control) setConnecting(false);
    }
  }, [language, sessionId, onDraft, stopVoice, cancelMic, startListening]);

  useEffect(() => () => {
    playback.current?.abort();
    microphone.current?.abort();
    stop();
    const context = audioContext.current;
    audioContext.current = null;
    if (context && context.state !== 'closed') void context.close().catch(() => {});
  }, [stop]);

  return {
    language, setLanguage, speaking, heardQuestion, recording, connecting, finishing, preview, message,
    unlockAudio, play, stopVoice, startMic, finishMic, cancelMic, metrics,
  };
}
