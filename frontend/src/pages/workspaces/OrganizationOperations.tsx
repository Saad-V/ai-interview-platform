import { useQuery } from '@tanstack/react-query';
import { Link } from 'react-router-dom';
import api from '../../services/api';
import { formatInTimezone, type Workspace } from '../../services/workspace';
import { ActionError, Metrics } from './WorkspaceLayout';

type Attention = {
  invitation_id: string; attempt_id?: string; record_id: string | null; student_name: string | null;
  campaign_id: string; program: string; round_number: number | null; expires_at: string; status?: string;
};
type Summary = {
  active_programs: number; upcoming_round_count: number; pending_invitations: number; completed: number;
  awaiting_evaluation: number; average_score: number | null; incomplete_count: number;
  competencies: Record<string, { gaps: number; verified: number }>;
  rounds: { id: string; campaign_id: string; number: number; program: string; timezone: string; opens_at: string; title: string | null }[];
  overdue: Attention[]; incomplete: Attention[];
};

export default function OrganizationOperations({ org, userId, totalStudents }: {
  org: Workspace; userId: string; totalStudents?: number;
}) {
  const base = `/organization/${org.slug}`;
  const summary = useQuery({
    queryKey: ['organization-operations', userId, org.id], enabled: org.role !== 'viewer',
    queryFn: async ({ signal }) => (await api.get<Summary>(`/organizations/${org.id}/operations-summary`, { signal })).data,
  });
  const data = summary.data;
  if (org.role === 'viewer') return totalStudents !== undefined ? <Metrics values={{ Students: totalStudents }} /> : null;
  const rosterAccess = org.can_manage_members || org.role === 'coordinator';
  return <div className="space-y-5">
    <ActionError error={summary.error} />
    {summary.isPending && <p role="status">Loading interview activity…</p>}
    {data && <>
      <Metrics values={{
        ...(totalStudents === undefined ? {} : { Students: totalStudents }),
        'Active programs': data.active_programs, 'Upcoming rounds': data.upcoming_round_count,
        'Pending invitations': data.pending_invitations, 'Completed interviews': data.completed,
        'Awaiting evaluation': data.awaiting_evaluation, 'Incomplete interviews': data.incomplete_count,
        ...(data.average_score === null ? {} : { 'Shared average / 100': data.average_score }),
      }} />
      <section className="section-rule space-y-4">
        <h2 className="text-xl font-semibold">Needs attention</h2>
        <div className="split-section">
          {([['Overdue invitations', data.overdue], ['Incomplete interviews', data.incomplete]] as const).map(([label, rows]) =>
            <div key={label}>
              <h3 className="font-semibold">{label}</h3>
              {!rows.length && <p className="mt-1 text-sm text-text-secondary">Nothing to review.</p>}
              <ul className="mt-2 divide-y divide-border">
                {rows.map((row) => <li className="space-y-1 py-2 text-sm" key={row.attempt_id ?? row.invitation_id}>
                  {rosterAccess && row.record_id
                    ? <Link className="text-link font-medium" to={`${base}/students/${row.record_id}`}>{row.student_name ?? 'Student record'}</Link>
                    : <strong>{row.student_name ?? 'Student'}</strong>}
                  <p><Link className="text-link" to={row.attempt_id ? `${base}/campaigns/${row.campaign_id}?tab=outcomes&attempt=${row.attempt_id}`
                    : row.round_number ? `${base}/campaigns/${row.campaign_id}/rounds` : `${base}/campaigns/${row.campaign_id}`}>{row.program}</Link>
                    {row.round_number && ` · Round ${row.round_number}`}</p>
                  <p className="text-text-secondary">{row.status ? row.status.toLowerCase().replaceAll('_', ' ')
                    : `Deadline ${new Date(row.expires_at).toLocaleString()}`}</p>
                </li>)}
              </ul>
            </div>)}
        </div>
      </section>
      <div className="split-section">
        <section className="section-rule space-y-2">
          <h2 className="text-lg font-semibold">Upcoming rounds</h2>
          {!data.rounds.length && <p className="text-sm text-text-secondary">No rounds scheduled.</p>}
          <ul className="divide-y divide-border">{data.rounds.map((round) => <li className="py-2 text-sm" key={round.id}>
            <Link className="text-link font-medium" to={`${base}/campaigns/${round.campaign_id}/rounds`}>
              {round.title || `${round.program} · Round ${round.number}`}</Link>
            <p className="text-text-secondary">{formatInTimezone(round.opens_at, round.timezone, { showTimeZone: true })}</p>
          </li>)}</ul>
        </section>
        <section className="section-rule space-y-2">
          <h2 className="text-lg font-semibold">Competency gaps</h2>
          <p className="text-sm text-text-secondary">Based on verified judgments in shared reports.</p>
          <ul className="space-y-2">{Object.entries(data.competencies).filter(([, item]) => item.verified).map(([name, item]) =>
            <li className="text-sm" key={name}>
              <span className="capitalize">{name.toLowerCase()}</span> · {item.gaps} of {item.verified} need practice
            </li>)}</ul>
          <Link className="text-link text-sm" to={`${base}/reports`}>Results and reports</Link>
        </section>
      </div>
    </>}
  </div>;
}
