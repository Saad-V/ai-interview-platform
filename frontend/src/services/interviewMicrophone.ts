import pcmWorkletUrl from '../worklets/interview-pcm.js?url&no-inline';

const BUFFERED_FRAMES = 20; // 100 ms per frame, including the onset while transcription connects.

export async function openInterviewMicrophone(deviceId: string, signal: AbortSignal) {
  signal.throwIfAborted();
  const stream = await navigator.mediaDevices.getUserMedia({
    audio: {
      channelCount: 1, echoCancellation: true, noiseSuppression: true,
      ...(deviceId ? { deviceId: { exact: deviceId } } : {}),
    },
  });
  const track = stream.getAudioTracks()[0];
  let context: AudioContext | undefined;
  let node: AudioWorkletNode | undefined;
  let source: MediaStreamAudioSourceNode | undefined;
  let closed = false;
  let consumer: ((frame: ArrayBuffer) => void) | undefined;
  let onVoice: (() => void) | undefined;
  const frames: ArrayBuffer[] = [];
  let noiseFloor = .003;
  let activeFrames = 0;
  let speechDetected = false;

  function close() {
    if (closed) return;
    closed = true;
    signal.removeEventListener('abort', close);
    if (node) node.port.onmessage = null;
    source?.disconnect();
    node?.disconnect();
    stream.getTracks().forEach((item) => item.stop());
    if (context && context.state !== 'closed') void context.close().catch(() => {});
    frames.length = 0;
  }

  signal.addEventListener('abort', close, { once: true });
  try {
    signal.throwIfAborted();
    context = new AudioContext({ sampleRate: 16000 });
    await context.audioWorklet.addModule(pcmWorkletUrl);
    signal.throwIfAborted();
    source = context.createMediaStreamSource(stream);
    node = new AudioWorkletNode(context, 'interview-pcm');
    const mute = context.createGain();
    mute.gain.value = 0;
    source.connect(node).connect(mute).connect(context.destination);
    node.port.onmessage = ({ data: frame }: MessageEvent<ArrayBuffer>) => {
      if (consumer) {
        consumer(frame);
        return;
      }
      if (frames.length < BUFFERED_FRAMES || !speechDetected) frames.push(frame);
      if (frames.length > BUFFERED_FRAMES) frames.shift();
      if (!onVoice) return;

      const samples = new Int16Array(frame);
      const threshold = Math.max(.012, 3.5 * noiseFloor);
      let energy = 0;
      let activeSamples = 0;
      for (const sample of samples) {
        energy += sample * sample;
        if (Math.abs(sample) >= threshold * 32768) activeSamples += 1;
      }
      const rms = Math.sqrt(energy / samples.length) / 32768;
      if (rms >= threshold && activeSamples >= samples.length * .12) {
        activeFrames += 1;
      } else {
        activeFrames = 0;
        noiseFloor = .96 * noiseFloor + .04 * rms;
      }
      if (activeFrames >= 2) {
        speechDetected = true;
        // Retain a short lead-in as well as the frames that triggered detection.
        frames.splice(0, Math.max(0, frames.length - 4));
        onVoice();
      }
    };
    await context.resume();
    signal.throwIfAborted();
  } catch (error) {
    close();
    throw error;
  }

  return {
    track,
    close,
    waitForSpeech: () => new Promise<void>((resolve, reject) => {
      function abort() {
        onVoice = undefined;
        track.removeEventListener('ended', disconnected);
        reject(signal.reason);
      }
      function disconnected() {
        onVoice = undefined;
        signal.removeEventListener('abort', abort);
        reject(new Error('The microphone disconnected.'));
      }
      signal.throwIfAborted();
      if (track.readyState === 'ended') throw new Error('The microphone disconnected.');
      signal.addEventListener('abort', abort, { once: true });
      track.addEventListener('ended', disconnected, { once: true });
      onVoice = () => {
        onVoice = undefined;
        signal.removeEventListener('abort', abort);
        track.removeEventListener('ended', disconnected);
        resolve();
      };
    }),
    forwardFrames: (send: (frame: ArrayBuffer) => void) => {
      consumer = send;
      frames.splice(0).forEach(send);
    },
  };
}

export type InterviewMicrophone = Awaited<ReturnType<typeof openInterviewMicrophone>>;
