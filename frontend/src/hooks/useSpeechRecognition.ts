import { useCallback, useEffect, useRef } from "react";

interface BrowserResult extends ArrayLike<{ transcript: string }> {
  isFinal: boolean;
}
interface BrowserRecognition {
  continuous: boolean;
  interimResults: boolean;
  lang: string;
  onresult: ((event: { results: ArrayLike<BrowserResult> }) => void) | null;
  onerror: ((event: { error: string }) => void) | null;
  onend: (() => void) | null;
  start(): void;
  stop(): void;
  abort(): void;
}

type VoiceWindow = Window & {
  SpeechRecognition?: new () => BrowserRecognition;
  webkitSpeechRecognition?: new () => BrowserRecognition;
};

export function useSpeechRecognition() {
  const active = useRef<BrowserRecognition | null>(null);

  const stopListening = useCallback((abort = false) => {
    const recognition = active.current;
    if (recognition) {
      active.current = null;
      recognition.onresult = null;
      recognition.onerror = null;
      recognition.onend = null;
      if (abort) recognition.abort();
      else recognition.stop();
    }
  }, []);

  const startListening = useCallback((
    language: string,
    onTranscript: (final: string, interim: string) => void,
    onError: (message: string) => void,
    onEnd: () => void,
  ) => {
    const voiceWindow = window as VoiceWindow;
    const Recognition = voiceWindow.SpeechRecognition ?? voiceWindow.webkitSpeechRecognition;
    if (!Recognition) throw new Error("Browser speech recognition is unavailable. You can type your answer.");
    stopListening(true);
    const recognition = new Recognition();
    recognition.lang = language;
    recognition.continuous = true;
    recognition.interimResults = true;
    recognition.onresult = ({ results }) => {
      const final: string[] = [];
      const partial: string[] = [];
      for (const result of Array.from(results)) {
        (result.isFinal ? final : partial).push(result[0].transcript);
      }
      onTranscript(final.join(" "), partial.join(" "));
    };
    recognition.onerror = ({ error }) => {
      if (error === "aborted") return;
      onError(error === "not-allowed"
        ? "Microphone permission was denied. You can type your answer."
        : "Browser transcription stopped. You can reconnect or type your answer.");
    };
    recognition.onend = () => {
      if (active.current === recognition) {
        active.current = null;
        onEnd();
      }
    };
    active.current = recognition;
    try {
      recognition.start();
    } catch (error) {
      stopListening(true);
      throw error;
    }
  }, [stopListening]);

  useEffect(() => () => stopListening(true), [stopListening]);
  return { startListening, stopListening };
}
