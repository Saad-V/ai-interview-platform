import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import api from '../../services/api';
import { buttonClass, downloadDocument, fieldClass } from '../../services/workspace';
import { ActionError } from './WorkspaceLayout';

export type ResumeVersion = { id: string; filename: string; preferred: boolean; parsing_status: string; source: string; usable: boolean };

export default function ResumeVersions({ organizationId, userId }: { organizationId: string; userId: string }) {
  const client = useQueryClient();
  const endpoint = `/student/organizations/${organizationId}/resume-versions`;
  const queryKey = ['resume-versions', userId, organizationId];
  const versions = useQuery({
    queryKey,
    queryFn: async ({ signal }) => (await api.get<ResumeVersion[]>(endpoint, { signal })).data,
    refetchInterval: (query) => query.state.data?.some(({ parsing_status }) => ['pending', 'processing'].includes(parsing_status)) ? 3000 : false,
  });
  const upload = useMutation({
    mutationFn: (data: FormData) => api.post(endpoint, data),
    onSuccess: () => client.invalidateQueries({ queryKey }),
  });
  const prefer = useMutation({
    mutationFn: (id: string) => api.put(`${endpoint}/${id}/preferred`),
    onSuccess: () => client.invalidateQueries({ queryKey }),
  });
  const download = useMutation({
    mutationFn: ({ id, filename }: ResumeVersion) => downloadDocument(`${endpoint}/${id}/download`, filename),
  });
  return <section className="card space-y-4 p-6">
    <h3 className="text-xl font-semibold">Resume versions</h3>
    <ActionError error={versions.error ?? upload.error ?? prefer.error ?? download.error} />
    <form className="flex flex-wrap items-end gap-3" onSubmit={(event) => {
      event.preventDefault();
      const form = event.currentTarget;
      upload.mutate(new FormData(form), {onSuccess: () => form.reset()});
    }}>
      <label>Upload a version<input className={fieldClass} type="file" name="file" accept=".pdf,.docx,.doc,.txt" required /></label>
      <button className={buttonClass} disabled={upload.isPending}>Upload</button>
    </form>
    {versions.data?.length === 0 && <p>No resume versions yet.</p>}
    <ul className="divide-y divide-border">
      {versions.data?.map((version) => <li key={version.id} className="flex flex-wrap justify-between gap-3 py-3">
        <div className="break-all">{version.filename}<p className="text-sm text-text-secondary">
          {version.preferred ? 'Preferred · ' : ''}{version.source} · {version.parsing_status}
        </p></div>
        <div className="flex gap-3">
          {!version.preferred && <button className="text-link" disabled={prefer.isPending} onClick={() => prefer.mutate(version.id)}>Make preferred</button>}
          <button className="text-link" disabled={download.isPending} onClick={() => download.mutate(version)}>Download</button>
        </div>
      </li>)}
    </ul>
  </section>;
}
