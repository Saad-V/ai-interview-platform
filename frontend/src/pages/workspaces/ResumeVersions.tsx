import { useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { ChevronDown } from 'lucide-react';
import api from '../../services/api';
import { downloadDocument, fieldClass } from '../../services/workspace';
import { ActionError } from './WorkspaceLayout';

export type ResumeVersion = { id: string; filename: string; preferred: boolean; parsing_status: string; source: string; usable: boolean };

export default function ResumeVersions({ organizationId, userId }: { organizationId: string; userId: string }) {
  const client = useQueryClient();
  const [showUpload, setShowUpload] = useState(false);
  const endpoint = `/student/organizations/${organizationId}/resume-versions`;
  const queryKey = ['resume-versions', userId, organizationId];
  const versions = useQuery({
    queryKey,
    queryFn: async ({ signal }) => (await api.get<ResumeVersion[]>(endpoint, { signal })).data,
    refetchInterval: (query) => query.state.data?.some(({ parsing_status }) => ['pending', 'processing'].includes(parsing_status)) ? 3000 : false,
  });
  const upload = useMutation({
    mutationFn: (data: FormData) => api.post(endpoint, data),
    onSuccess: () => {
      setShowUpload(true);
      return client.invalidateQueries({ queryKey });
    },
  });
  const prefer = useMutation({
    mutationFn: (id: string) => api.put(`${endpoint}/${id}/preferred`),
    onSuccess: () => client.invalidateQueries({ queryKey }),
  });
  const download = useMutation({
    mutationFn: ({ id, filename }: ResumeVersion) => downloadDocument(`${endpoint}/${id}/download`, filename),
  });
  const hasVersions = Boolean(versions.data?.length);
  return <section className="student-panel" aria-labelledby="student-resumes-title">
    <h2 id="student-resumes-title" className="student-panel-title">Resume versions</h2>
    <ActionError error={versions.error ?? prefer.error ?? download.error} />
    {versions.isPending && <p role="status" className="text-text-secondary">Loading resume versions…</p>}
    {versions.data?.length === 0 && <p className="text-text-secondary">Upload a resume to use in your interviews.</p>}
    {hasVersions && <>
      <ul className="student-document-list student-saved-resumes">
        {versions.data?.map((version) => <li key={version.id}>
          <div>
            <p className="font-semibold">{version.filename}</p>
            <p className="text-sm text-text-secondary">
              {version.preferred && <><strong className="font-semibold text-text-primary">Preferred</strong> · </>}
              {version.source !== 'manual' && <span className="capitalize">{version.source.replaceAll('_', ' ')} · </span>}
              <span className="capitalize">{version.parsing_status.replaceAll('_', ' ')}</span>
            </p>
          </div>
          <div className="student-form-actions">
            {!version.preferred && <button className="student-action student-text-link" type="button" disabled={prefer.isPending}
              aria-label={`Make preferred: ${version.filename}`} onClick={() => prefer.mutate(version.id)}>
              {prefer.isPending && prefer.variables === version.id ? 'Updating…' : 'Make preferred'}
            </button>}
            <button className="student-action student-text-link" type="button" disabled={download.isPending}
              aria-label={`Download ${version.filename}`} onClick={() => download.mutate(version)}>
              {download.isPending && download.variables?.id === version.id ? 'Downloading…' : 'Download'}
            </button>
          </div>
        </li>)}
      </ul>
      <button className="student-action student-text-link student-upload-toggle" type="button" aria-expanded={showUpload}
        aria-controls="student-resume-upload" onClick={() => setShowUpload(!showUpload)}>
        Upload another resume <ChevronDown size={16} aria-hidden="true" />
      </button>
    </>}
    <div id="student-resume-upload" hidden={hasVersions ? !showUpload : versions.isPending}>
      <form className="student-resume-form" onSubmit={(event) => {
        event.preventDefault();
        const form = event.currentTarget;
        upload.mutate(new FormData(form), { onSuccess: () => form.reset() });
      }}>
        <label>Resume file<input className={fieldClass} type="file" name="file" accept=".pdf,.docx,.doc,.txt" required /></label>
        <ActionError error={upload.error} />
        <div className="student-form-actions">
          <button className="student-action student-primary" disabled={upload.isPending}>{upload.isPending ? 'Uploading…' : 'Upload resume'}</button>
          {upload.isSuccess && <p role="status" className="text-sm text-text-secondary">Resume uploaded.</p>}
        </div>
      </form>
    </div>
  </section>;
}
