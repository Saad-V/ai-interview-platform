import { useState } from 'react';
import { useMutation } from '@tanstack/react-query';
import api from '../../services/api';
import { buttonClass, fieldClass } from '../../services/workspace';
import { ActionError } from './WorkspaceLayout';

type Grant = { id: string; expires_at: string; resume_id: string };

export default function ResumeSupportPanel({ organizationId }: { organizationId: string }) {
  const [grant, setGrant] = useState<Grant | null>(null);
  const endpoint = `/organizations/${organizationId}`;
  const approve = useMutation({
    mutationFn: async (data: FormData) => {
      const resume = encodeURIComponent(String(data.get('resume')).trim());
      return (await api.post<Grant>(`${endpoint}/resumes/${resume}/support-grants`, {
        administrator_user_id: String(data.get('administrator')).trim(),
        purpose: data.get('purpose'),
        duration_minutes: Number(data.get('duration')),
      })).data;
    },
    onSuccess: setGrant,
  });
  const revoke = useMutation({
    mutationFn: async ({ resume, id }: { resume: string; id: string }) => {
      await api.delete(`${endpoint}/resumes/${encodeURIComponent(resume)}/support-grants/${encodeURIComponent(id)}`);
    },
    onSuccess: (_, revoked) => {
      if (grant?.id === revoked.id) setGrant(null);
    },
  });
  return <details className="card space-y-4 p-6">
        <summary className="cursor-pointer font-semibold">Resume support access</summary>
        <section className="grid gap-6 md:grid-cols-2">
          <form className="space-y-3" onSubmit={(event) => {
            event.preventDefault();
            approve.mutate(new FormData(event.currentTarget));
          }}>
            <h2 className="text-xl font-semibold">Approve resume support access</h2>
            <label className="block">Resume ID<input className={fieldClass} name="resume" required /></label>
            <label className="block">Platform administrator account ID<input className={fieldClass} name="administrator" required /></label>
            <label className="block">Purpose<input className={fieldClass} name="purpose" minLength={8} maxLength={240} required /></label>
            <label className="block">Access duration in minutes<input className={fieldClass} name="duration" type="number" min={5} max={240} defaultValue={60} required /></label>
            <button className={buttonClass} disabled={approve.isPending}>Approve access</button>
            <ActionError error={approve.error} />
            {grant && <p className="break-all text-sm" role="status">Grant ID {grant.id} · Expires {new Date(grant.expires_at).toLocaleString()}</p>}
          </form>
          <form className="space-y-3" key={grant?.id ?? 'revoke'} onSubmit={(event) => {
            event.preventDefault();
            const fields = new FormData(event.currentTarget);
            revoke.mutate({ resume: String(fields.get('resume')).trim(), id: String(fields.get('grant')).trim() });
          }}>
            <h2 className="text-xl font-semibold">Revoke support access</h2>
            <label className="block">Resume ID<input className={fieldClass} name="resume" defaultValue={grant?.resume_id} required /></label>
            <label className="block">Grant ID<input className={fieldClass} name="grant" defaultValue={grant?.id} required /></label>
            <button className={buttonClass} disabled={revoke.isPending}>Revoke access</button>
            <ActionError error={revoke.error} />
            {revoke.isSuccess && <p role="status">Access revoked.</p>}
          </form>
        </section>
      </details>;
}
