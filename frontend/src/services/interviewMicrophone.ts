import pcmWorkletUrl from '../worklets/interview-pcm.js?url&no-inline';

const BUFFERED_FRAMES = 20; // 100 ms per frame, including the onset while transcription connects.

type Activity = {
  playing: () => boolean;
  reference: () => AnalyserNode | null;
  onLevel: (level: number) => void;
  onSpeech: () => void;
};

// Both contexts run at 16 kHz. Compare a decimated frame against recent
// output at different delays, independent of speaker volume and polarity.
function matchesPlayback(input: Int16Array, output: Float32Array) {
  const stride = 4;
  let power = 0;
  for (let i = 0; i < input.length; i += stride) power += input[i] ** 2;
  if (!power) return false;
  const end = output.length - input.length;
  for (let offset = end; offset >= end - 9600; offset -= 2) {
    let dot = 0;
    let referencePower = 0;
    for (let i = 0; i < input.length; i += stride) {
      const value = output[offset + i];
      dot += input[i] * value;
      referencePower += value * value;
    }
    if (dot * dot > .36 ** 2 * power * referencePower) return true;
  }
  return false;
}

export async function openInterviewMicrophone(deviceId: string, signal: AbortSignal, activity: Activity) {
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
  const output = new Float32Array(16384);
  let tailFrames = 0;
  const recentLevels: number[] = [];

  function close() {
    if (closed) return;
    closed = true;
    activity.onLevel(0);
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
      const samples = new Int16Array(frame);
      const playing = activity.playing();
      const reference = activity.reference();
      if (playing && reference) {
        reference.getFloatTimeDomainData(output);
        tailFrames = 4;
      } else if (tailFrames) tailFrames--;
      const threshold = Math.max(playing ? (reference ? .015 : .035) : .006, 2 * noiseFloor);
      let energy = 0;
      let activeSamples = 0;
      for (const sample of samples) {
        energy += sample * sample;
        if (Math.abs(sample) >= threshold * 32768) activeSamples += 1;
      }
      const rms = Math.sqrt(energy / samples.length) / 32768;
      const echo = tailFrames > 0 && rms >= .004 && matchesPlayback(samples, output);
      activity.onLevel(echo ? 0 : Math.min(1, Math.sqrt(Math.max(0, rms - .003) * 9)));
      if (echo) {
        activeFrames = 0;
        // Preserve the candidate's buffered onset while the socket connects.
        if (!speechDetected) frames.length = 0;
        return;
      }
      if (!consumer) {
        if (frames.length < BUFFERED_FRAMES || !speechDetected) frames.push(frame);
        if (frames.length > BUFFERED_FRAMES) frames.shift();
      }
      const voiced = rms >= threshold && activeSamples >= samples.length * .12;
      if (speechDetected) {
        // Steady fan noise should not keep extending the answer indefinitely.
        recentLevels.push(rms);
        if (recentLevels.length > 10) recentLevels.shift();
        const floor = recentLevels.length < 10 ? 0 : Math.min(...recentLevels);
        if (voiced && rms > floor * 1.35) activity.onSpeech();
        consumer?.(frame);
        return;
      }
      if (!onVoice) return;
      if (voiced) {
        activeFrames += 1;
      } else {
        activeFrames = 0;
        if (!playing) noiseFloor = .96 * noiseFloor + .04 * Math.min(.008, rms);
      }
      if (activeFrames >= (playing ? 4 : 2)) {
        speechDetected = true;
        // Retain a short lead-in as well as the frames that triggered detection.
        frames.splice(0, Math.max(0, frames.length - 6));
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
