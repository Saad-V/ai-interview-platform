import { useEffect, useState } from 'react';
import { useMutation, useQuery } from '@tanstack/react-query';
import { useLocation } from 'react-router-dom';
import api from '../services/api';
import { buttonClass, formatInTimezone } from '../services/workspace';
import { ActionError } from './workspaces/WorkspaceLayout';

type RoundPreview = {
  organization: string; number: number; name: string; company: string; role: string; title?: string;
  opens_at: string; closes_at: string; timezone: string; duration_minutes: number; preparation?: string;
};

const storageKey = 'aiin_round_invitation';

export default function RoundInvitationPage() {
  const { hash } = useLocation();
  const [storedToken] = useState(() => sessionStorage.getItem(storageKey) ?? '');
  const token = hash.slice(1) || storedToken;
  useEffect(() => {
    if (hash) {
      sessionStorage.setItem(storageKey, token);
      window.history.replaceState(window.history.state, '', '/round-invite');
    }
  }, [hash, token]);

  const details = useQuery({
    queryKey: ['round-invite', token], enabled: Boolean(token), retry: false, gcTime: 0,
    queryFn: async ({ signal }) => (await api.post<RoundPreview>('/student/rounds/preview', { token }, { signal })).data,
  });
  const verification = useMutation({
    mutationFn: () => api.post('/student/rounds/verify', { token }),
  });
  const round = details.data;
  return <main className="mx-auto max-w-2xl px-5 pb-16 pt-28">
    <section className="card space-y-5 p-6 sm:p-8">
      <h1 className="editorial text-4xl">Your interview invitation</h1>
      {!token && <p>Open the interview link from your invitation email.</p>}
      {token && details.isPending && <p role="status">Checking your link…</p>}
      <ActionError error={details.error ?? verification.error} />
      {round && <>
        <div className="space-y-1">
          <p className="text-sm text-text-secondary">{round.organization} · Round {round.number}</p>
          <h2 className="text-xl font-semibold">{round.title || round.name}</h2>
          <p>{round.role}{round.company && ` · ${round.company}`}</p>
        </div>
        <dl className="grid gap-3 text-sm sm:grid-cols-2">
          <div><dt className="font-semibold">Opens</dt><dd>{formatInTimezone(round.opens_at, round.timezone)}</dd></div>
          <div><dt className="font-semibold">Closes</dt><dd>{formatInTimezone(round.closes_at, round.timezone)}</dd></div>
          <div><dt className="font-semibold">Interview duration</dt><dd>{round.duration_minutes} minutes</dd></div>
        </dl>
        {round.preparation && <div><h3 className="font-semibold">Preparation</h3><p>{round.preparation}</p></div>}
        {verification.isSuccess
          ? <div role="status" className="rounded-lg border border-border p-4">
            <p className="font-semibold">Check your inbox</p>
            <p>Open the verification link sent to your invited email address. It is valid for up to 15 minutes.</p>
          </div>
          : <p>Verify your email to select a resume and test your microphone.</p>}
        <button className={buttonClass} disabled={verification.isPending} onClick={() => verification.mutate()}>
          {verification.isPending ? 'Requesting link…' : verification.isSuccess ? 'Request another link' : 'Email me a verification link'}
        </button>
      </>}
    </section>
  </main>;
}
