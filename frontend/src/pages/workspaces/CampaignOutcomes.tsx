import { useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import ReportEvidence from '../../components/ReportEvidence';
import api from '../../services/api';
import type { InterviewReport } from '../../types/interview';
import { ActionError, Metrics } from './WorkspaceLayout';

type Attempt = {
  attempt_id: string; student_id: string; resume_version_id: string; attempt_number: number;
  interview_status: string; report_status: string | null; organization_released_at: string | null; shareable: boolean;
  student_name?: string | null; score: number | null; round_number: number | null;
};
type ScoreGroup = { label: string | number | null; count: number; average_score: number };
type Outcomes = {
  invited: number; attempts: number; completed: number; released: number; scored: number; average_score: number | null;
  competencies: Record<string, { verified: number; gaps: number }>;
  breakdown: { departments: ScoreGroup[]; rounds: ScoreGroup[];
    students: { student_id: string; student_name: string | null; average_score: number; count: number }[];
    comparison: {
    student_id: string; student_name: string | null; first_score: number; latest_score: number; change: number; rounds_scored: number;
  }[] };
  can_release: boolean; items: Attempt[]; next_offset: number | null;
};

export default function CampaignOutcomes({ endpoint, userId, studentLabel, focusedAttempt, clearFocus }: {
  endpoint: string; userId: string; studentLabel: (id: string) => string;
  focusedAttempt?: string; clearFocus: () => void;
}) {
  const client = useQueryClient();
  const [offset, setOffset] = useState(0);
  const [selected, setSelected] = useState<string>();
  const key = ['campaign-outcomes', userId, endpoint];
  const outcomes = useQuery({
    queryKey: [...key, offset, focusedAttempt],
    queryFn: async ({ signal }) => (await api.get<Outcomes>(endpoint, { signal, params: { offset: focusedAttempt ? 0 : offset, attempt_id: focusedAttempt } })).data,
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
    <h3 className="text-xl font-semibold">Program results</h3>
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
      {data.breakdown && <div className="grid gap-4 lg:grid-cols-2">
        {([['Department performance', data.breakdown.departments], ['Round performance', data.breakdown.rounds]] as const)
          .map(([label, groups]) => <section className="rounded-lg border border-border p-4" key={label}>
            <h4 className="font-semibold">{label}</h4>
            {groups.filter((item) => label !== 'Round performance' || item.label !== null).map((item) => <p className="mt-2 text-sm" key={item.label ?? 'unknown'}>
              {label === 'Round performance' ? `Round ${item.label}` : item.label ?? 'Department unassigned'} · {item.average_score}/100 across {item.count} {item.count === 1 ? 'report' : 'reports'}
            </p>)}
            {!groups.some((item) => label !== 'Round performance' || item.label !== null) && <p className="mt-2 text-sm text-text-secondary">No shared scores yet.</p>}
          </section>)}
        {Boolean(data.breakdown.comparison.length) && <section className="overflow-x-auto rounded-lg border border-border p-4 lg:col-span-2">
          <h4 className="font-semibold">Student improvement across rounds</h4>
          <div className="table-region mt-2" role="region" aria-label="Student improvement across rounds" tabIndex={0}><table className="data-table min-w-[28rem] text-sm">
            <thead><tr><th scope="col">Student</th><th scope="col">First</th><th scope="col">Latest</th><th scope="col">Change</th><th scope="col">Rounds scored</th></tr></thead>
            <tbody>{data.breakdown.comparison.map((row) => <tr className="border-t border-border" key={row.student_id}>
              <th scope="row" className="py-2 font-medium">{row.student_name || studentLabel(row.student_id)}</th>
              <td>{row.first_score}</td><td>{row.latest_score}</td><td>{row.change > 0 ? '+' : ''}{row.change} pts</td><td>{row.rounds_scored}</td>
            </tr>)}</tbody>
          </table></div>
        </section>}
        {Boolean(data.breakdown.students?.length) && <details className="rounded-lg border border-border p-4 lg:col-span-2">
          <summary className="cursor-pointer font-semibold">Compare student scores</summary>
          <div className="table-region mt-2" role="region" aria-label="Compare student scores" tabIndex={0}><table className="data-table text-sm">
            <thead><tr><th scope="col">Student</th><th scope="col">Average / 100</th><th scope="col">Shared scores</th></tr></thead>
            <tbody>{data.breakdown.students.map((row) => <tr className="border-t border-border" key={row.student_id}>
              <th scope="row" className="py-2 font-medium">{row.student_name || studentLabel(row.student_id)}</th>
              <td>{row.average_score}</td><td>{row.count}</td>
            </tr>)}</tbody>
          </table></div>
        </details>}
      </div>}
      {focusedAttempt && <button className="text-link" onClick={() => { setOffset(0); clearFocus(); }}>Show all attempts</button>}
      {data.items.length === 0 && <p className="text-sm text-text-secondary">No attempts on this page.</p>}
      <ul className="divide-y divide-border">
        {data.items.map((item) => <li className="space-y-1 py-3" key={item.attempt_id}>
          <p className="break-words">{item.student_name || studentLabel(item.student_id)}{item.round_number && ` · Round ${item.round_number}`}
            {' · '}Attempt {item.attempt_number} · {(item.report_status ?? item.interview_status).toLowerCase().replaceAll('_', ' ')}
            {item.score !== null && ` · ${item.score}/100`}</p>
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
