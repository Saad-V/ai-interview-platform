import api from './api';
import pcmWorkletUrl from '../worklets/interview-pcm.js?url&no-inline';

export type VoiceLanguage = 'auto' | 'en-IN' | 'hi-IN';
type VoiceOptions = {
  sessionId: string;
  version: number;
  language: VoiceLanguage;
  signal: AbortSignal;
};

export async function startManagedTranscription(
  options: VoiceOptions,
  onTranscript: (text: string, final: boolean) => void,
  onError: (message: string) => void,
  onEnded: () => void,
): Promise<() => Promise<void>> {
  const { sessionId, version, language, signal } = options;
  const { data } = await api.post<{ ticket: string }>(
    `/interview-sessions/${sessionId}/voice-ticket`, { runtime_version: version, language }, { signal },
  );
  const stream = await navigator.mediaDevices.getUserMedia({
    audio: { channelCount: 1, echoCancellation: true, noiseSuppression: true },
  });
  let context: AudioContext | undefined;
  let socket: WebSocket | undefined;
  let node: AudioWorkletNode | undefined;
  let completed = false;
  let ready = false;
  let ending = false;
  let completeEnded: (() => void) | undefined;
  let failReady: ((error: Error) => void) | undefined;
  let endTimeout: number | undefined;
  let connectTimeout: number | undefined;
  let source: MediaStreamAudioSourceNode | undefined;

  function stopMedia() {
    if (node) node.port.onmessage = null;
    node?.disconnect();
    source?.disconnect();
    stream.getTracks().forEach((track) => track.stop());
    if (context?.state !== 'closed') void context?.close().catch(() => {});
  }

  function close() {
    if (completed) return;
    completed = true;
    if (endTimeout) window.clearTimeout(endTimeout);
    if (connectTimeout) window.clearTimeout(connectTimeout);
    signal.removeEventListener('abort', close);
    stopMedia();
    if (socket && socket.readyState < WebSocket.CLOSING) socket.close();
    completeEnded?.();
    failReady?.(new Error('Transcription connection closed.'));
    if (ready) onEnded();
  }

  signal.addEventListener('abort', close, { once: true });
  try {
    if (signal.aborted) throw new Error('Transcription cancelled.');
    context = new AudioContext({ sampleRate: 16000 });
    await context.audioWorklet.addModule(pcmWorkletUrl);
    if (signal.aborted) throw new Error('Transcription cancelled.');
    const url = new URL(api.defaults.baseURL ?? '/api/v1', window.location.origin);
    url.protocol = url.protocol === 'https:' ? 'wss:' : 'ws:';
    url.pathname = `${url.pathname.replace(/\/$/, '')}/interview-sessions/${sessionId}/speech`;
    const connection = new WebSocket(url);
    socket = connection;
    await new Promise<void>((resolve, reject) => {
      failReady = reject;
      connectTimeout = window.setTimeout(close, 10000);
      connection.onopen = () => connection.send(JSON.stringify({ ticket: data.ticket, language }));
      connection.onmessage = (message) => {
        const event = JSON.parse(message.data) as { type: string; text?: string; message?: string };
        if (event.type === 'ready') {
          ready = true;
          if (connectTimeout) window.clearTimeout(connectTimeout);
          failReady = undefined;
          resolve();
        } else if (event.type === 'partial' || event.type === 'final') {
          onTranscript(event.text ?? '', event.type === 'final');
        } else if (event.type === 'error') {
          if (ready) onError(event.message ?? 'Transcription stopped.');
          close();
        } else if (event.type === 'ended') {
          close();
        }
      };
      connection.onclose = () => {
        if (!completed && ready && !ending) onError('The microphone connection ended. Reconnect to keep speaking.');
        close();
      };
      connection.onerror = () => {
        if (ready && !ending) onError('Unable to maintain the microphone connection.');
        close();
      };
    });
    if (signal.aborted) throw new Error('Transcription cancelled.');
    source = context.createMediaStreamSource(stream);
    node = new AudioWorkletNode(context, 'interview-pcm', { numberOfOutputs: 1 });
    const mute = context.createGain();
    mute.gain.value = 0;
    source.connect(node).connect(mute).connect(context.destination);
    node.port.onmessage = ({ data: frame }: MessageEvent<ArrayBuffer>) => {
      if (connection.readyState !== WebSocket.OPEN || ending) return;
      if (connection.bufferedAmount > 64_000) {
        onError('The network cannot keep up with the microphone. Start the microphone again to retry.');
        close();
        return;
      }
      connection.send(frame);
    };
    await context.resume();
    if (signal.aborted) throw new Error('Transcription cancelled.');
    return () => {
      ending = true;
      stopMedia();
      if (completed || connection.readyState !== WebSocket.OPEN) {
        close();
        return Promise.resolve();
      }
      return new Promise<void>((resolve) => {
        completeEnded = resolve;
        endTimeout = window.setTimeout(close, 4000);
        connection.send('end');
      });
    };
  } catch (error) {
    close();
    throw error;
  }
}

export async function playManagedSpeech(
  options: VoiceOptions,
  context: AudioContext,
  onAudible: () => void,
) {
  const { sessionId, version, language, signal } = options;
  if (context.state !== 'running') {
    let timeout: number | undefined;
    try {
      await Promise.race([
        context.resume(),
        new Promise<never>((_, reject) => {
          timeout = window.setTimeout(() => reject(new Error('Browser audio is paused.')), 1500);
        }),
      ]);
    } finally {
      window.clearTimeout(timeout);
    }
  }
  signal.throwIfAborted();
  const response = await api.post<ReadableStream<Uint8Array>>(
    `/interview-sessions/${sessionId}/speak`, { runtime_version: version, language },
    { adapter: 'fetch', responseType: 'stream', signal },
  );
  const reader = response.data.getReader();
  const sources = new Set<AudioBufferSourceNode>();
  let startTime = context.currentTime + 0.06;
  let previousByte: number | undefined;
  let heard = false;
  let audibleTimer: number | undefined;
  let playbackFinished: (() => void) | undefined;
  const aborted = new DOMException('Playback cancelled.', 'AbortError');

  const cancel = () => {
    void reader.cancel().catch(() => {});
    for (const source of sources) source.stop();
    if (audibleTimer !== undefined) window.clearTimeout(audibleTimer);
    playbackFinished?.();
  };
  signal.addEventListener('abort', cancel, { once: true });
  try {
    while (!signal.aborted) {
      const chunk = await reader.read();
      if (chunk.done) break;
      let bytes = chunk.value;
      if (previousByte !== undefined) {
        bytes = new Uint8Array(chunk.value.length + 1);
        bytes[0] = previousByte;
        bytes.set(chunk.value, 1);
      }
      previousByte = bytes.length % 2 ? bytes[bytes.length - 1] : undefined;
      const length = Math.floor(bytes.length / 2);
      if (!length) continue;
      const view = new DataView(bytes.buffer, bytes.byteOffset, length * 2);
      const buffer = context.createBuffer(1, length, 16000);
      const data = buffer.getChannelData(0);
      for (let index = 0; index < length; index++) data[index] = view.getInt16(index * 2, true) / 32768;
      const source = context.createBufferSource();
      sources.add(source);
      source.buffer = buffer;
      source.connect(context.destination);
      source.onended = () => {
        sources.delete(source);
        source.disconnect();
        if (!sources.size) playbackFinished?.();
      };
      startTime = Math.max(startTime, context.currentTime + 0.018);
      source.start(startTime);
      if (!heard) {
        heard = true;
        audibleTimer = window.setTimeout(onAudible, (startTime - context.currentTime) * 1000);
      }
      startTime += buffer.duration;
    }
    if (signal.aborted) throw aborted;
    if (!heard) throw new Error('Managed speech returned no audio.');
    if (sources.size) await new Promise<void>((resolve) => { playbackFinished = resolve; });
    if (signal.aborted) throw aborted;
  } catch (error) {
    cancel();
    throw error;
  } finally {
    signal.removeEventListener('abort', cancel);
    reader.releaseLock();
  }
}
