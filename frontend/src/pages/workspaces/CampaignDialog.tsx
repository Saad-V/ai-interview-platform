import { useEffect, useRef, type ReactNode } from 'react';
import { X } from 'lucide-react';

export default function CampaignDialog({ title, busy, onClose, children }: {
  title: string; busy: boolean; onClose: () => void; children: ReactNode;
}) {
  const dialog = useRef<HTMLDialogElement>(null);
  useEffect(() => {
    const element = dialog.current;
    element?.showModal();
    return () => element?.close();
  }, []);
  return <dialog ref={dialog} aria-labelledby="campaign-dialog-title"
    onCancel={(event) => { event.preventDefault(); if (!busy) onClose(); }}
    className="dialog-panel m-auto max-h-[calc(100dvh-2rem)] w-[calc(100%-2rem)] max-w-3xl overflow-y-auto overscroll-contain rounded-xl border border-border bg-background p-5 text-text-primary backdrop:bg-black/50 sm:p-7">
    <header className="mb-5 flex items-center justify-between gap-4 border-b border-border pb-3">
      <h2 id="campaign-dialog-title" className="text-xl font-semibold">{title}</h2>
      <button type="button" className="nav-action gap-2" disabled={busy} onClick={onClose}><X size={16} aria-hidden="true" /> Close</button>
    </header>
    {children}
  </dialog>;
}
