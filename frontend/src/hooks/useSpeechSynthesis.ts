import { useCallback, useRef } from 'react';

interface SpeechOptions {
  language: string;
  onStart: () => void;
  onEnd: (success: boolean) => void;
}

export function useSpeechSynthesis() {
  const active = useRef<{ utterance: SpeechSynthesisUtterance; timeout: number } | null>(null);

  const stop = useCallback(() => {
    if (!active.current) return;
    const { utterance, timeout } = active.current;
    window.clearTimeout(timeout);
    utterance.onstart = utterance.onend = utterance.onerror = null;
    active.current = null;
    window.speechSynthesis.cancel();
  }, []);

  const speak = useCallback((text: string, options: SpeechOptions) => {
    const synth = window.speechSynthesis;
    if (!synth || !window.SpeechSynthesisUtterance) {
      options.onEnd(false);
      return;
    }

    stop();
    const utterance = new SpeechSynthesisUtterance(text);
    const language = options.language.toLowerCase();
    const voices = synth.getVoices();
    const voice = voices.find((entry) => entry.lang.toLowerCase() === language)
      ?? voices.find((entry) => entry.lang.toLowerCase().split('-')[0] === language.split('-')[0]);
    if (voice) {
      utterance.voice = voice;
      utterance.lang = voice.lang;
    } else {
      utterance.lang = options.language;
    }

    const finish = (success: boolean) => {
      if (active.current?.utterance !== utterance) return;
      window.clearTimeout(active.current.timeout);
      active.current = null;
      options.onEnd(success);
    };
    utterance.onstart = () => {
      if (active.current?.utterance !== utterance) return;
      window.clearTimeout(active.current.timeout);
      active.current.timeout = window.setTimeout(() => {
        finish(false);
        synth.cancel();
      }, 60_000);
      options.onStart();
    };
    utterance.onend = () => finish(true);
    utterance.onerror = () => finish(false);
    active.current = { utterance, timeout: window.setTimeout(() => {
      finish(false);
      synth.cancel();
    }, 5000) };
    synth.speak(utterance);
  }, [stop]);

  return { speak, stop };
}
