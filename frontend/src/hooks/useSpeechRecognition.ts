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
  start(track?: MediaStreamTrack): void;
  stop(): void;
  abort(): void;
}

type VoiceWindow = Window & {
  SpeechRecognition?: new () => BrowserRecognition;
  webkitSpeechRecognition?: new () => BrowserRecognition;
};

export function useSpeechRecognition() {
  const active = useRef<BrowserRecognition | null>(null);

  const cancelListening = useCallback(() => {
    const recognition = active.current;
    if (recognition) {
      active.current = null;
      recognition.onresult = null;
      recognition.onerror = null;
      recognition.onend = null;
      recognition.abort();
    }
  }, []);

  const finishListening = useCallback(async () => {
    const recognition = active.current;
    if (!recognition) return false;
    await new Promise<void>((resolve) => {
      const onEnd = recognition.onend;
      const complete = () => {
        window.clearTimeout(timeout);
        onEnd?.();
        resolve();
      };
      const timeout = window.setTimeout(() => {
        if (active.current === recognition) cancelListening();
        resolve();
      }, 2000);
      recognition.onend = complete;
      try {
        recognition.stop();
      } catch {
        complete();
      }
    });
    return true;
  }, [cancelListening]);

  const startListening = useCallback((
    language: string,
    onTranscript: (final: string, interim: string) => void,
    onError: (message: string) => void,
    onEnd: () => void,
    track?: MediaStreamTrack,
  ) => {
    const voiceWindow = window as VoiceWindow;
    const Recognition = voiceWindow.SpeechRecognition ?? voiceWindow.webkitSpeechRecognition;
    if (!Recognition) throw new Error("Browser speech recognition is unavailable.");
    cancelListening();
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
      const messages: Record<string, string> = {
        "not-allowed": "Allow microphone access in your browser, then try speaking again.",
        "service-not-allowed": "Your browser blocked speech recognition. Check its speech permissions.",
        "no-speech": "No speech detected. Check the microphone input and try speaking again.",
        "audio-capture": "Your microphone is unavailable. Check its connection and permissions.",
        "network": "The browser speech service is unreachable. Check your connection and retry.",
        "language-not-supported": "Select another speech language in Audio settings.",
      };
      onError(messages[error] ?? "Browser transcription stopped. Open Audio settings and select Reconnect.");
    };
    recognition.onend = () => {
      if (active.current === recognition) {
        active.current = null;
        onEnd();
      }
    };
    active.current = recognition;
    try {
      if (track) {
        try {
          recognition.start(track);
        } catch {
          recognition.start();
        }
      } else {
        recognition.start();
      }
    } catch (error) {
      cancelListening();
      throw error;
    }
  }, [cancelListening]);

  useEffect(() => cancelListening, [cancelListening]);
  return { startListening, cancelListening, finishListening };
}
