import { useEffect, useState } from 'react';
import { useMutation, useQuery } from '@tanstack/react-query';
import { Link, useLocation, useNavigate } from 'react-router-dom';
import { useAuth } from '../hooks/useAuth';
import api from '../services/api';
import { buttonClass, fieldClass } from '../services/workspace';
import { ActionError } from './workspaces/WorkspaceLayout';

type Preview = { email: string; organization: string; role: string; existing_account: boolean; interview_verification: boolean };
const storageKey = 'aiin_onboarding_invitation';

export default function AcceptInvitationPage() {
  const { hash } = useLocation();
  const navigate = useNavigate();
  const { user, isLoading, acceptInvitation, logout } = useAuth();
  const [storedToken] = useState(() => sessionStorage.getItem(storageKey) ?? '');
  const token = hash.slice(1) || storedToken;

  useEffect(() => {
    if (hash) {
      sessionStorage.setItem(storageKey, token);
      window.history.replaceState(window.history.state, '', '/accept-invitation');
    }
  }, [hash, token]);

  const preview = useQuery({
    queryKey: ['onboarding-invitation', token], enabled: Boolean(token), retry: false,
    queryFn: async ({ signal }) => (await api.post<Preview>('/auth/invitations/preview', { token }, { signal })).data,
  });
  const acceptance = useMutation({
    mutationFn: (password?: string) => acceptInvitation(token, password),
    onSuccess: ({ destination, interview_invitation, interview_token }) => {
      sessionStorage.removeItem(storageKey);
      navigate(interview_invitation ? destination + '#' + (interview_token ?? token) : destination, { replace: true });
    },
  });
  const details = preview.data;
  return <main className="reading-page swiss-page task-page mx-auto max-w-xl">
    <section className="auth-panel space-y-5">
      <h1 className="editorial text-4xl">{details?.role === 'owner' ? 'Verify your organization email' : details?.role === 'student' ? 'Verify your interview invitation' : 'Join your organization team'}</h1>
      {!token && <p>Open the link from your email to continue.</p>}
      {token && (preview.isPending || isLoading) && <p role="status">Checking your link…</p>}
      <ActionError error={preview.error ?? acceptance.error} />
      {details && !isLoading && <>
        <p><strong>{details.organization}</strong><br /><span className="break-words text-text-secondary">{details.email}</span></p>
        {user && user.email.toLowerCase() !== details.email.toLowerCase()
          ? <div className="space-y-2"><p>Sign in with the email address that received this link.</p>
            <button className="text-link" type="button" onClick={logout}>Sign out</button></div>
          : details.existing_account && !user && !details.interview_verification
            ? <Link className={buttonClass} to="/login" state={{ from: { pathname: '/accept-invitation' } }}>Sign in to accept</Link>
            : <form className="space-y-4" onSubmit={(event) => {
              event.preventDefault();
              const password = new FormData(event.currentTarget).get('password');
              acceptance.mutate(typeof password === 'string' && password ? password : undefined);
            }}>
              {!user && !details.existing_account && <label className="block text-sm font-medium">{details.interview_verification
                ? 'Set a password for portal sign-in (optional)' : 'Choose a password'}
                <input className={fieldClass} name="password" type="password" autoComplete="new-password" minLength={8} maxLength={128} required={!details.interview_verification} />
              </label>}
              <button className={buttonClass} disabled={acceptance.isPending}>
                {acceptance.isPending ? 'Continuing…' : details.role === 'owner' ? 'Verify and create organization' : details.interview_verification ? 'Verify and continue' : 'Accept invitation'}
              </button>
            </form>}
      </>}
    </section>
  </main>;
}
