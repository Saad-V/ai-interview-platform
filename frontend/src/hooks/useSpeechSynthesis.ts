import { useState, useCallback } from "react";

interface SpeechOptions {
  onStart?: () => void;
  onEnd?: () => void;
  onError?: () => void;
  language?: string;
}

export function useSpeechSynthesis() {
  const [isSpeaking, setIsSpeaking] = useState(false);

  const speak = useCallback((text: string, options?: SpeechOptions) => {
    if (!("speechSynthesis" in window)) {
      options?.onError?.();
      options?.onEnd?.();
      return;
    }

    window.speechSynthesis.cancel();

    const utterance = new SpeechSynthesisUtterance(text);
    if (options?.language) utterance.lang = options.language;

    utterance.rate = 1;
    utterance.pitch = 1;
    utterance.volume = 1;

    utterance.onstart = () => {
      setIsSpeaking(true);
      options?.onStart?.();
    };

    utterance.onend = () => {
      setIsSpeaking(false);
      options?.onEnd?.();
    };

    utterance.onerror = () => {
      setIsSpeaking(false);
      options?.onError?.();
      options?.onEnd?.();
    };

    window.speechSynthesis.speak(utterance);
  }, []);

  const stop = useCallback(() => {
    window.speechSynthesis?.cancel();
    setIsSpeaking(false);
  }, []);

  return {
    speak,
    stop,
    isSpeaking,
  };
}
