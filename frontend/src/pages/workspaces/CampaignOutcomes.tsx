import { useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import ReportEvidence from '../../components/ReportEvidence';
import api from '../../services/api';
import type { InterviewReport } from '../../types/interview';
import { ActionError, Metrics } from './WorkspaceLayout';

type Attempt = {
  attempt_id: string; student_id: string; resume_version_id: string; attempt_number: number;
  interview_status: string; report_status: string | null; organization_released_at: string | null; shareable: boolean;
};
type Outcomes = {
  invited: number; attempts: number; completed: number; released: number; scored: number; average_score: number | null;
  competencies: Record<string, { verified: number; gaps: number }>;
  can_release: boolean; items: Attempt[]; next_offset: number | null;
};

export default function CampaignOutcomes({ endpoint, userId, studentLabel }: {
  endpoint: string; userId: string; studentLabel: (id: string) => string;
}) {
  const client = useQueryClient();
  const [offset, setOffset] = useState(0);
  const [selected, setSelected] = useState<string>();
  const key = ['campaign-outcomes', userId, endpoint];
  const outcomes = useQuery({
    queryKey: [...key, offset],
    queryFn: async ({ signal }) => (await api.get<Outcomes>(endpoint, { signal, params: { offset } })).data,
  });
  const detail = useQuery({
    queryKey: [...key, 'report', selected],
    enabled: Boolean(selected),
    staleTime: 0,
    gcTime: 0,
    queryFn: async ({ signal }) => (await api.get<Attempt & { report: InterviewReport }>(`${endpoint}/${selected}`, { signal })).data,
  });
  const release = useMutation({
    mutationFn: async ({ id, released }: { id: string; released: boolean }) => {
      await api.put(`${endpoint}/${id}/release`, { released });
    },
    onSuccess: async () => {
      setSelected(undefined);
      await client.invalidateQueries({ queryKey: key });
    },
  });
  const data = outcomes.data;
  const next = data?.next_offset;

  return <section className="card space-y-4 p-5">
    <h3 className="text-xl font-semibold">Campaign outcomes</h3>
    <ActionError error={outcomes.error ?? release.error ?? detail.error} />
    {outcomes.isPending && <p role="status">Loading outcomes…</p>}
    {data && <>
      <Metrics values={{ Invited: data.invited, Attempts: data.attempts, Completed: data.completed, Shared: data.released }} />
      {data.average_score !== null && <p>Average score {data.average_score}/100 across {data.scored} shared reports with full evidence.</p>}
      <ul className="text-sm text-text-secondary">
        {Object.entries(data.competencies).filter(([, value]) => value.verified > 0).map(([name, value]) => (
          <li key={name}><span className="capitalize">{name.toLowerCase()}</span> · {value.gaps} practice gaps across {value.verified} verified judgments</li>
        ))}
      </ul>
      {data.items.length === 0 && <p className="text-sm text-text-secondary">No attempts on this page.</p>}
      <ul className="divide-y divide-border">
        {data.items.map((item) => <li className="space-y-1 py-3" key={item.attempt_id}>
          <p className="break-words">{studentLabel(item.student_id)} · Attempt {item.attempt_number} · {(item.report_status ?? item.interview_status).toLowerCase().replaceAll('_', ' ')}</p>
          <div className="flex flex-wrap gap-3">
            {item.organization_released_at && <button className="text-link" onClick={() => setSelected(item.attempt_id)}>View shared report</button>}
            {data.can_release && item.shareable && <button className="text-link" disabled={release.isPending}
              onClick={() => release.mutate({ id: item.attempt_id, released: !item.organization_released_at })}
            >{item.organization_released_at ? 'Withdraw staff access' : 'Share with campaign staff'}</button>}
          </div>
        </li>)}
      </ul>
      <div className="flex gap-4">
        {offset > 0 && <button className="text-link" onClick={() => { setOffset(Math.max(0, offset - 30)); setSelected(undefined); }}>Previous attempts</button>}
        {next != null && <button className="text-link" onClick={() => { setOffset(next); setSelected(undefined); }}>More attempts</button>}
      </div>
    </>}
    {selected && detail.isPending && <p role="status">Loading report…</p>}
    {detail.data && !detail.error && <section className="space-y-2 border-t border-border pt-4">
      <h4 className="font-semibold">{studentLabel(detail.data.student_id)} · Attempt {detail.data.attempt_number}</h4>
      <p className="break-all text-xs">Resume version {detail.data.resume_version_id}</p>
      {detail.data.report.overall_score != null && <p>Overall score {detail.data.report.overall_score}/100</p>}
      <p className="text-sm">{detail.data.report.summary}</p>
      <ReportEvidence report={detail.data.report} heading="Transcript findings" />
    </section>}
  </section>;
}
