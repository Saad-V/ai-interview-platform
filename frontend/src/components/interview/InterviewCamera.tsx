import { useEffect, useRef, useState } from 'react';
import { Camera, CameraOff, Mic } from 'lucide-react';

type Props = {
  meter: React.RefObject<HTMLSpanElement | null>;
  microphoneId: string;
  onMicrophoneChange: (id: string) => void;
  deviceSelection: boolean;
  microphoneBusy: boolean;
};

export default function InterviewCamera({ meter, microphoneId, onMicrophoneChange, deviceSelection, microphoneBusy }: Props) {
  const video = useRef<HTMLVideoElement>(null);
  const stream = useRef<MediaStream | null>(null);
  const request = useRef(0);
  const [devices, setDevices] = useState<MediaDeviceInfo[]>([]);
  const [camera, setCamera] = useState<'off' | 'waiting' | 'on'>('off');
  const [error, setError] = useState('');

  useEffect(() => {
    const media = navigator.mediaDevices;
    if (!media?.enumerateDevices || !deviceSelection) return;
    let active = true;
    const refresh = async () => {
      try {
        const inputs = (await media.enumerateDevices()).filter((device) =>
          device.kind === 'audioinput' && device.deviceId && device.deviceId !== 'default');
        if (active) setDevices(inputs);
      } catch {
        if (active) setDevices([]);
      }
    };
    void refresh();
    media.addEventListener('devicechange', refresh);
    return () => {
      active = false;
      media.removeEventListener('devicechange', refresh);
    };
  }, [deviceSelection, microphoneBusy, camera]);

  useEffect(() => () => {
    request.current += 1;
    stream.current?.getTracks().forEach((track) => track.stop());
  }, []);

  async function toggleCamera() {
    setError('');
    const id = ++request.current;
    if (stream.current) {
      stream.current.getTracks().forEach((track) => track.stop());
      stream.current = null;
      if (video.current) video.current.srcObject = null;
      setCamera('off');
      return;
    }
    setCamera('waiting');
    try {
      const preview = await navigator.mediaDevices.getUserMedia({
        audio: false, video: { width: { ideal: 480 }, height: { ideal: 270 }, facingMode: 'user' },
      });
      if (id !== request.current) {
        preview.getTracks().forEach((track) => track.stop());
        return;
      }
      stream.current = preview;
      if (video.current) video.current.srcObject = preview;
      preview.getVideoTracks()[0]?.addEventListener('ended', () => {
        if (id !== request.current) return;
        stream.current = null;
        setCamera('off');
        setError('The camera disconnected.');
      }, { once: true });
      setCamera('on');
    } catch {
      if (id === request.current) {
        setCamera('off');
        setError('Camera unavailable. Check browser permissions or keep your camera off.');
      }
    }
  }

  return (
    <aside className="interview-camera" aria-label="Candidate camera preview">
      <label className="interview-mic">
        <Mic size={17} aria-hidden="true" />
        <span ref={meter} className="input-level" role="img" aria-label="Microphone level" />
        <select aria-label="Microphone input" value={deviceSelection ? microphoneId : ''}
          disabled={microphoneBusy || !deviceSelection} onChange={(event) => onMicrophoneChange(event.target.value)}>
          <option value="">System default</option>
          {microphoneId && !devices.some((device) => device.deviceId === microphoneId) &&
            <option value={microphoneId}>Unavailable device</option>}
          {devices.map((device, index) =>
            <option key={device.deviceId} value={device.deviceId}>{device.label || `Microphone ${index + 1}`}</option>)}
        </select>
      </label>
      <div className="interview-camera-frame" data-active={camera === 'on'}>
        <video ref={video} autoPlay muted playsInline aria-label="Your local camera preview" />
        {camera !== 'on' && <CameraOff className="interview-camera-placeholder" size={26} aria-hidden="true" />}
        <span className="interview-camera-label">{camera === 'on' ? 'You · local preview' : 'Camera off'}</span>
        <button className="interview-camera-toggle" type="button" onClick={() => void toggleCamera()}
          disabled={camera === 'waiting'} aria-label={camera === 'on' ? 'Turn camera off' : 'Turn camera on'}
          title={camera === 'on' ? 'Turn camera off' : 'Turn camera on'}>
          {camera === 'on' ? <CameraOff size={17} aria-hidden="true" /> : <Camera size={17} aria-hidden="true" />}
        </button>
      </div>
      {error && <p className="interview-device-error" role="status">{error}</p>}
    </aside>
  );
}
