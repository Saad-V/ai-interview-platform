import { useEffect, useRef, useState, type FormEvent } from 'react';
import { X } from 'lucide-react';
import { interviewService } from '../../services/interviewService';
import { errorMessage } from '../../services/workspace';

type Props = { sessionId: string; onClose: () => void };

export default function InterviewRoomForm({ sessionId, onClose }: Props) {
  const dialog = useRef<HTMLDialogElement>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [reference, setReference] = useState('');

  useEffect(() => {
    const element = dialog.current;
    element?.showModal();
    return () => element?.close();
  }, []);

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (busy) return;
    const data = new FormData(event.currentTarget);
    const file = data.get('screenshot');
    const hasFile = file instanceof File && Boolean(file.name);
    if (!hasFile) data.delete('screenshot');
    if (hasFile && file.size > 5 * 1024 * 1024) {
      setError('Choose a screenshot up to 5 MB.');
      return;
    }
    setError('');
    setBusy(true);
    try {
      const result = await interviewService.submitSupportIssue(sessionId, data);
      setReference(result.reference);
    } catch (failure) {
      setError(errorMessage(failure));
    } finally {
      setBusy(false);
    }
  }

  return (
    <dialog className="interview-dialog" ref={dialog} aria-labelledby="interview-form-title"
      onCancel={(event) => { event.preventDefault(); if (!busy) onClose(); }}>
      <div className="interview-dialog-heading">
        <h2 id="interview-form-title">Interview support</h2>
        <button type="button" className="interview-button" aria-label="Close" disabled={busy} onClick={onClose}>
          <X size={18} aria-hidden="true" />
        </button>
      </div>
      {reference ? <>
        <p role="status">Issue submitted.</p>
        <p className="interview-reference">Reference {reference}</p>
        <button className="interview-button interview-primary" onClick={onClose}>Done</button>
      </> : <form onSubmit={(event) => void submit(event)}>
        <label htmlFor="interview-issue">What happened?</label>
        <textarea id="interview-issue" name="issue" required maxLength={2000} rows={4} />
        <label htmlFor="interview-attachment">Screenshot (optional)</label>
        <input id="interview-attachment" name="screenshot" type="file"
          accept=".png,.jpg,.jpeg,.webp"
          aria-describedby="interview-attachment-hint" />
        <small id="interview-attachment-hint">PNG, JPEG or WebP up to 5 MB.</small>
        {error && <p role="alert" className="interview-device-error">{error}</p>}
        <button className="interview-button interview-primary" disabled={busy}>
          {busy ? 'Submitting…' : 'Submit issue'}
        </button>
      </form>}
    </dialog>
  );
}
