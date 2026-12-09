import { useCallback, useEffect, useRef, useState } from 'react';
import { useSpeechRecognition } from './useSpeechRecognition';
import { useSpeechSynthesis } from './useSpeechSynthesis';
import { playManagedSpeech, startManagedTranscription, type VoiceLanguage } from '../services/interviewVoice';
import type { QuestionResponse, VoiceMetrics } from '../types/interview';

export type VoiceMode = 'typed' | 'browser' | 'sarvam';

export function useInterviewVoice(sessionId: string, onDraft: (answer: string, mode: VoiceMode) => void) {
  const [mode, setMode] = useState<VoiceMode>('browser');
  const [language, setLanguage] = useState<VoiceLanguage>('auto');
  const [speaking, setSpeaking] = useState(false);
  const [recording, setRecording] = useState(false);
  const [message, setMessage] = useState('');
  const [autoPlay, setAutoPlay] = useState(false);
  const playback = useRef<AbortController | null>(null);
  const microphone = useRef<AbortController | null>(null);
  const finishRecording = useRef<(() => Promise<void>) | null>(null);
  const audioContext = useRef<AudioContext | null>(null);
  const metrics = useRef<VoiceMetrics>({});
  const { startListening, stopListening } = useSpeechRecognition();
  const { speak, stop } = useSpeechSynthesis();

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
    stopListening(true);
    setRecording(false);
  }, [stopListening]);

  const finishMic = useCallback(async () => {
    setRecording(false);
    const finish = finishRecording.current;
    if (finish) {
      finishRecording.current = null;
      await finish();
    } else {
      microphone.current?.abort();
      stopListening();
    }
    microphone.current = null;
  }, [stopListening]);

  const play = useCallback((question: QuestionResponse, submittedAt?: number) => {
    if (mode === 'typed') return;
    stopVoice();
    cancelMic();
    const control = new AbortController();
    playback.current = control;
    const start = performance.now();
    const text = [question.interviewer_message, question.question].filter(Boolean).join(' ');
    setMessage('');
    setSpeaking(true);
    const heard = () => {
      if (control.signal.aborted) return;
      metrics.current.first_audible_ms = Math.round(performance.now() - start);
      if (submittedAt !== undefined) metrics.current.turn_to_audio_ms = Math.round(performance.now() - submittedAt);
    };
    const ended = () => { if (!control.signal.aborted) setSpeaking(false); };
    const native = () => speak(text, {
      onStart: heard, onEnd: ended, language: language === 'hi-IN' ? 'hi-IN' : 'en-IN',
      onError: () => {
        if (!control.signal.aborted) setMessage('This browser could not play the question. You can read it on screen.');
      },
    });
    if (mode === 'sarvam' && question.managed_speech) {
      try {
        audioContext.current ??= new AudioContext();
        void playManagedSpeech({
          sessionId, version: question.runtime_version, language, signal: control.signal,
        }, audioContext.current, heard).then(ended).catch(() => {
          if (control.signal.aborted) return;
          setMessage('Managed playback stopped. Using browser audio.');
          native();
        });
      } catch {
        native();
      }
    } else {
      native();
    }
  }, [mode, language, speak, sessionId, stopVoice, cancelMic]);

  const startMic = useCallback(async (question: QuestionResponse, draft: string) => {
    if (mode === 'typed') return;
    stopVoice();
    cancelMic();
    setMessage('');
    const start = performance.now();
    const control = new AbortController();
    microphone.current = control;
    setRecording(true);
    const captureMode = mode === 'sarvam' && question.managed_speech ? 'sarvam' : 'browser';
    let committed: string[] = [];
    function deliver(final: string, partial: string) {
      if (control.signal.aborted) return;
      if (partial.trim()) metrics.current.first_partial_ms ??= Math.round(performance.now() - start);
      if (final.trim()) metrics.current.first_final_ms ??= Math.round(performance.now() - start);
      const value = [draft.trim(), final.trim(), partial.trim()].filter(Boolean).join(' ');
      onDraft(value.slice(0, 8000), captureMode);
    }
    const ended = () => {
      if (microphone.current === control) setRecording(false);
    };
    try {
      if (captureMode === 'sarvam') {
        const finish = await startManagedTranscription({
          sessionId, version: question.runtime_version, language, signal: control.signal,
        }, (text, final) => {
          if (final && text.trim()) committed = [...committed, text.trim()];
          deliver(committed.join(' '), final ? '' : text);
        }, setMessage, ended);
        if (microphone.current === control && !control.signal.aborted) finishRecording.current = finish;
      } else {
        startListening(language === 'auto' ? 'en-IN' : language, deliver, setMessage, ended);
      }
    } catch (error) {
      if (!control.signal.aborted) {
        ended();
        setMessage(error instanceof DOMException && error.name === 'NotAllowedError'
          ? 'Microphone permission was denied. You can type your answer.'
          : 'Microphone unavailable. Try another voice mode or type your answer.');
      }
    }
  }, [mode, language, sessionId, onDraft, stopVoice, cancelMic, startListening]);

  const selectMode = (value: VoiceMode) => {
    stopVoice();
    cancelMic();
    setMode(value);
    if (value === 'typed') setAutoPlay(false);
  };

  useEffect(() => () => {
    playback.current?.abort();
    microphone.current?.abort();
    window.speechSynthesis?.cancel();
    if (audioContext.current?.state !== 'closed') void audioContext.current?.close().catch(() => {});
  }, []);

  return {
    mode, selectMode, language, setLanguage, speaking, recording, message, autoPlay, setAutoPlay,
    play, stopVoice, startMic, finishMic, cancelMic, metrics,
  };
}
