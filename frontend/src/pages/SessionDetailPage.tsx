import ReportEvidence from '../components/ReportEvidence';
import { useQuery } from '@tanstack/react-query';
import axios from 'axios';
import { Link, useLocation, useParams } from 'react-router-dom';
import { useAuth } from '../hooks/useAuth';
import { sessionHistoryService } from '../services/sessionHistoryService';
import { InterviewStatus } from '../types/interview';
import { useWorkspaceAccess } from '../services/workspace';

function getErrorMessage(error: unknown) {
  if (axios.isAxiosError(error)) {
    const data: unknown = error.response?.data;
    if (data && typeof data === 'object' && 'detail' in data) {
      const { detail } = data;
      if (typeof detail === 'string') return detail;
      if (Array.isArray(detail)) {
        const messages = detail
          .map((item) => item && typeof item === 'object' && 'msg' in item ? item.msg : null)
          .filter((message): message is string => typeof message === 'string');
        if (messages.length > 0) return messages.join(' ');
      }
    }
    return error.response
      ? `Request failed (${error.response.status}).`
      : error.message || 'Could not reach the server.';
  }
  return error instanceof Error ? error.message : 'Could not load this interview.';
}

export default function SessionDetailPage() {
  const { sessionId } = useParams();
  const { state } = useLocation();
  const backTo = typeof state?.backTo === 'string' && /^\/student\/[^/]+\/(reports|history)$/.test(state.backTo)
    ? state.backTo : '/sessions';
  const { user } = useAuth();
  const { data: access } = useWorkspaceAccess();
  const canStart = access?.can_start_personal_interview;
  const sessionQuery = useQuery({
    queryKey: ['interview-history', user?.id, sessionId],
    queryFn: () => {
      if (!sessionId) throw new Error('Session ID is required.');
      return sessionHistoryService.getSession(sessionId);
    },
    enabled: Boolean(sessionId),
    refetchInterval: (query) => (
      query.state.dataUpdateCount < 10 && ['PENDING', 'PROCESSING'].includes(query.state.data?.report?.report_status ?? '')
        ? Math.min(15000, 1500 * (2 ** query.state.dataUpdateCount)) : false
    ),
  });
  const turnsQuery = useQuery({
    queryKey: ['interview-history', user?.id, sessionId, 'turns'],
    queryFn: () => {
      if (!sessionId) throw new Error('Session ID is required.');
      return sessionHistoryService.getTurns(sessionId);
    },
    enabled: Boolean(sessionId),
  });

  if (sessionQuery.isLoading) {
    return (
      <div className="swiss-page report-reading mx-auto max-w-4xl">
        <p className="text-sm text-text-secondary" role="status">Loading interview details…</p>
      </div>
    );
  }

  if (sessionQuery.error || !sessionQuery.data) {
    return (
      <div className="swiss-page report-reading mx-auto max-w-4xl">
        <p className="text-sm text-text-secondary" role="alert">
          {sessionQuery.error ? getErrorMessage(sessionQuery.error) : 'Interview details are unavailable.'}
        </p>
        <button
          className="text-link mt-4 inline-block text-sm"
          onClick={() => void sessionQuery.refetch()}
          type="button"
        >
          Try again
        </button>
        <Link className="text-link mt-4 inline-block text-sm" to={backTo}>
          Back to interview history
        </Link>
      </div>
    );
  }

  const session = sessionQuery.data;
  const turns = turnsQuery.data ?? [];

  return (
    <div className="swiss-page report-reading mx-auto max-w-4xl">
      <Link className="text-link text-sm" to={backTo}>{backTo.endsWith('/reports') ? '← Reports and feedback' : '← Interview history'}</Link>
      <header className="mt-7 border-b border-border pb-8">
        <p className="eyebrow text-text-muted">
          {session.status.replaceAll('_', ' ')} · {session.difficulty}
        </p>
        <h1 className="editorial mt-3 text-5xl sm:text-6xl">Session summary</h1>
        <p className="mt-3 text-sm text-text-secondary">
          {new Intl.DateTimeFormat(undefined, {
            dateStyle: 'full',
            timeStyle: 'short',
          }).format(new Date(session.created_at))}
          {' · '}{session.planned_duration_minutes} minutes
          {' · '}{session.turn_count} {session.turn_count === 1 ? 'answer' : 'answers'}
        </p>
      </header>
      {(session.status === InterviewStatus.READY || session.status === InterviewStatus.IN_PROGRESS || session.status === InterviewStatus.PARSING) && (
        canStart ? <Link className="primary-action mt-5" to={`${session.status === InterviewStatus.PARSING ? '/preparing' : '/interview'}/${session.id}`}>
          Continue interview
        </Link> : <p className="mt-5 text-sm text-text-secondary">Open your organization’s invitation link to continue.</p>
      )}

      {['PENDING', 'PROCESSING'].includes(session.report?.report_status ?? '') && (
        <button className="text-link mt-4" type="button" onClick={() => void sessionQuery.refetch()}>Check report status</button>
      )}

      {session.report ? (
        <>
          <section className="grid gap-8 border-b border-border py-8 sm:grid-cols-[0.7fr_1.3fr] sm:items-center">
            <div>
              <p className="eyebrow text-text-muted">
                {session.report.overall_score === null ? 'Qualitative assessment' : 'Overall score'}
              </p>
              <p className="report-score">
                {session.report.overall_score === null ? '—' : Math.round(session.report.overall_score)}
                {session.report.overall_score !== null && (
                  <span className="ml-2 text-2xl text-text-muted">/100</span>
                )}
              </p>
              <p className="mt-2 text-xs text-text-muted">
                {session.report.overall_score === null
                  ? 'Qualitative summary; numeric scoring was not performed.'
                  : session.report.rubric_version && session.report.total_awarded_score !== null
                    && session.report.total_maximum_score !== null
                    ? `Calculated: ${session.report.total_awarded_score} / ${session.report.total_maximum_score} rubric points`
                    : 'Legacy AI-generated score; not calculated from the current rubric.'}
              </p>
            </div>
            <div>
              <p className="eyebrow text-text-muted">Summary</p>
              <p className="mt-3 text-sm leading-7 text-text-secondary">{session.report.summary}</p>
              {session.report.recommendation && (
                <p className="mt-4 text-sm">
                  <span className="text-text-muted">Recommendation: </span>
                  {session.report.recommendation}
                </p>
              )}
            </div>
          </section>

          <ReportEvidence report={session.report} />
          {!session.report.evidence_coverage && <section className="grid gap-8 border-b border-border py-8 sm:grid-cols-2">
            <div>
              <p className="eyebrow text-text-muted">Strengths</p>
              <ul className="mt-3 space-y-2 text-sm leading-6">
                {session.report.strengths.map((strength, index) => (
                  <li className="border-t border-border pt-2" key={`${index}-${strength}`}>{strength}</li>
                ))}
              </ul>
            </div>
            <div>
              <p className="eyebrow text-text-muted">Areas to improve</p>
              <ul className="mt-3 space-y-2 text-sm leading-6">
                {session.report.areas_for_improvement.map((area, index) => (
                  <li className="border-t border-border pt-2" key={`${index}-${area}`}>{area}</li>
                ))}
              </ul>
            </div>
          </section>}
        </>
      ) : (
        <section className="border-b border-border py-7">
          <p className="text-sm text-text-secondary">
            A final report is not available for this session yet.
          </p>
        </section>
      )}

      <section className="py-8">
        <h2 className="report-section-title">Questions and feedback</h2>
        {turnsQuery.isLoading ? (
          <p className="mt-4 text-sm text-text-secondary" role="status">Loading answers…</p>
        ) : turnsQuery.error ? (
          <div className="mt-4" role="alert">
            <p className="text-sm text-text-secondary">{getErrorMessage(turnsQuery.error)}</p>
            <button
              className="text-link mt-3 text-sm"
              onClick={() => void turnsQuery.refetch()}
              type="button"
            >
              Retry loading answers
            </button>
          </div>
        ) : turns.length === 0 ? (
          <p className="mt-4 text-sm text-text-secondary">No submitted answers are available.</p>
        ) : (
          <ol className="mt-4 divide-y divide-border border-y border-border">
            {turns.map((turn) => (
              <li className="py-6" key={turn.id}>
                <p className="mono text-text-muted">
                  {turn.question_type === 'FOLLOW_UP' ? 'FOLLOW-UP' : `QUESTION ${String(turn.turn_number).padStart(2, '0')}`} · {turn.section_title}
                </p>
                <h3 className="report-question mt-3">{turn.question}</h3>
                <div className="mt-5">
                  <p className="eyebrow text-text-muted">Your answer</p>
                  <p className="mt-2 whitespace-pre-wrap text-sm leading-7 text-text-secondary">
                    {turn.candidate_answer}
                  </p>
                </div>

                {turn.evaluation && (
                  <details className="mt-5 border-t border-border pt-4">
                    <summary className="report-disclosure text-sm font-medium">
                      View evaluation
                      {turn.evaluation.awarded_score !== null && turn.evaluation.maximum_score !== null
                        ? ` · ${turn.evaluation.awarded_score} / ${turn.evaluation.maximum_score}`
                        : turn.evaluation.score !== null
                          ? ` · Score ${turn.evaluation.score}`
                          : ''}
                    </summary>
                    <div className="mt-4 space-y-5">
                      {turn.evaluation.criteria.length > 0 && (
                        <div>
                          <p className="eyebrow text-text-muted">Scored rubric evidence</p>
                          <ul className="mt-3 divide-y divide-border border-y border-border">
                            {turn.evaluation.criteria.map((criterion) => (
                              <li className="py-3" key={criterion.criterion_id}>
                                <div className="flex items-start justify-between gap-4 text-sm">
                                  <span className="font-medium">{criterion.criterion}</span>
                                  <span className="mono text-text-secondary">
                                    {criterion.awarded_score === null ? 'Unscored' : `${criterion.awarded_score} / ${criterion.maximum_score}`}
                                  </span>
                                </div>
                                <p className="mt-1 text-sm leading-6 text-text-secondary">
                                  {criterion.description}
                                </p>
                                <p className="mt-2 text-xs leading-5 text-text-muted">
                                  {criterion.evidence || 'No matching transcript excerpt.'}
                                </p>
                              </li>
                            ))}
                          </ul>
                        </div>
                      )}
                      <p className="text-sm leading-7 text-text-secondary">{turn.evaluation.feedback}</p>
                      {Boolean(turn.evaluation.strengths.length || turn.evaluation.weaknesses.length) && <div className="grid gap-5 sm:grid-cols-2">
                        <div>
                          <p className="eyebrow text-text-muted">Strengths</p>
                          <ul className="mt-2 space-y-1 text-sm text-text-secondary">
                            {turn.evaluation.strengths.map((item, index) => (
                              <li key={`${index}-${item}`}>{item}</li>
                            ))}
                          </ul>
                        </div>
                        <div>
                          <p className="eyebrow text-text-muted">Areas to improve</p>
                          <ul className="mt-2 space-y-1 text-sm text-text-secondary">
                            {turn.evaluation.weaknesses.map((item, index) => (
                              <li key={`${index}-${item}`}>{item}</li>
                            ))}
                          </ul>
                        </div>
                      </div>}
                      {turn.evaluation.missing_topics.length > 0 && (
                        <p className="text-sm text-text-secondary">
                          <span className="font-medium text-text-primary">Topics to cover: </span>
                          {turn.evaluation.missing_topics.join(', ')}
                        </p>
                      )}
                      {turn.evaluation.suggested_improvement && <p className="text-sm leading-6 text-text-secondary">
                        <span className="font-medium text-text-primary">Suggested improvement: </span>
                        {turn.evaluation.suggested_improvement}
                      </p>}
                      {(turn.evaluation.technical_percentage !== null
                        || turn.evaluation.communication_percentage !== null) && (
                        <p className="mono text-text-muted">
                          {turn.evaluation.technical_percentage !== null
                            ? `Technical ${Math.round(turn.evaluation.technical_percentage)}%`
                            : ''}
                          {turn.evaluation.technical_percentage !== null
                            && turn.evaluation.communication_percentage !== null
                            ? ' · '
                            : ''}
                          {turn.evaluation.communication_percentage !== null
                            ? `Communication ${Math.round(turn.evaluation.communication_percentage)}%`
                            : ''}
                        </p>
                      )}
                    </div>
                  </details>
                )}
              </li>
            ))}
          </ol>
        )}
      </section>
    </div>
  );
}
