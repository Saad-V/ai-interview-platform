import { useEffect, useRef, useState, type FormEvent } from 'react';
import { Link, Navigate, useLocation } from 'react-router-dom';
import { useAuth } from '../hooks/useAuth';
import { authService } from '../services/authService';
import { buttonClass, errorMessage, fieldClass } from '../services/workspace';
import type { OrganizationSignup } from '../types/auth';

export default function AuthPage({ mode }: { mode: 'login' | 'register' }) {
  const { user, isLoading, authError, login } = useAuth();
  const location = useLocation();
  const from = (location.state as { from?: { pathname: string; search?: string; hash?: string } } | null)?.from;
  const destination = from?.pathname.startsWith('/') && !from.pathname.startsWith('//')
    ? from.pathname + (from.search ?? '') + (from.hash ?? '') : '/workspaces';
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [pendingEmail, setPendingEmail] = useState('');
  const [emailConfigured, setEmailConfigured] = useState(true);
  const [showPassword, setShowPassword] = useState(false);
  const registering = mode === 'register';
  const feedback = useRef<HTMLParagraphElement>(null);

  useEffect(() => {
    if (error || authError) feedback.current?.focus();
  }, [error, authError]);

  if (isLoading) return <main className="reading-page swiss-page task-page mx-auto max-w-xl"><p role="status">Loading account…</p></main>;
  if (user && !busy) return <Navigate to={destination} replace />;

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const fields = new FormData(event.currentTarget);
    const value = (name: string) => String(fields.get(name) ?? '').trim();
    const email = value('email');
    setBusy(true);
    setError('');
    try {
      if (registering) {
        const result = await authService.registerOrganization({
          email, organization_name: value('organization_name'),
          organization_kind: value('organization_kind') as OrganizationSignup['organization_kind'],
          website: value('website') || undefined, institution_details: value('institution_details') || undefined,
        });
        setEmailConfigured(result.email_configured);
        setPendingEmail(email);
      } else {
        await login({ email, password: String(fields.get('password') ?? '') });
      }
    } catch (failure) {
      setError(errorMessage(failure));
    } finally {
      setBusy(false);
    }
  }

  return <main className="reading-page swiss-page task-page mx-auto max-w-xl">
    <section className="auth-panel space-y-5">
      <h1 className="editorial text-4xl">{pendingEmail && registering ? (emailConfigured ? 'Check your email' : 'Verification pending')
        : registering ? 'Register your organization' : 'Sign in'}</h1>
      {pendingEmail && registering ? <>
        <p>{emailConfigured ? <>Open the verification link sent to <strong>{pendingEmail}</strong> to set your password and open your organization.</>
          : 'Email delivery is unavailable. Contact the platform administrator to finish registration.'}</p>
        <button type="button" className="text-link" onClick={() => setPendingEmail('')}>Back to registration</button>
      </> : <>
        {registering && <p className="text-sm text-text-secondary">Use your work email. Students and invited staff can open the link sent to them.</p>}
        {(error || authError) && <p ref={feedback} tabIndex={-1} role="alert" className="action-error">{error || authError}</p>}
        <form className="space-y-4" onSubmit={submit} key={mode}>
          <label className="block text-sm font-medium">Email address<input className={fieldClass} name="email" required autoComplete="email" type="email" /></label>
          {registering ? <>
            <div className="auth-organization-fields">
            <label className="block text-sm font-medium">Organization name<input className={fieldClass} name="organization_name" required maxLength={160} autoComplete="organization" /></label>
            <label className="block text-sm font-medium">Organization type<select className={fieldClass} name="organization_kind">
              <option value="academic">Academic institution</option><option value="company">Company</option><option value="training">Training organization</option>
            </select></label>
            </div>
            <details className="task-details">
              <summary>Additional organization details (optional)</summary>
              <div className="space-y-4 pb-4">
                <label className="block text-sm font-medium">Website<input className={fieldClass} name="website" type="url" maxLength={500} placeholder="https://example.edu" onInvalid={(event) => {
                  const section = event.currentTarget.closest('details');
                  if (section) section.open = true;
                }} /></label>
                <label className="block text-sm font-medium">Institution details<textarea className={fieldClass} name="institution_details" maxLength={2000} /></label>
              </div>
            </details>
          </> : <div>
            <label className="block text-sm font-medium" htmlFor="login-password">Password</label>
            <div className="password-control">
              <input id="login-password" className={fieldClass} name="password" required minLength={8} maxLength={128} autoComplete="current-password" type={showPassword ? 'text' : 'password'} />
              <button type="button" className="secondary-action" aria-controls="login-password" onClick={() => setShowPassword((shown) => !shown)}>
                {showPassword ? 'Hide' : 'Show'} password
              </button>
            </div>
          </div>}
          <button type="submit" className={buttonClass} disabled={busy}>{busy ? 'Please wait…' : registering ? 'Send verification link' : 'Sign in'}</button>
        </form>
        {registering ? <Link className="text-link text-sm" to="/login">Already have an account? Sign in</Link>
          : <Link className="text-link text-sm" to="/register">Register an organization</Link>}
      </>}
    </section>
  </main>;
}
