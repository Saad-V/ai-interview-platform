import { useEffect, useState } from 'react';
import { useNavigate } from 'react-router-dom';
import { RotateCcw } from 'lucide-react';
import { useInterview, useInterviewDispatch } from '../hooks/useInterview';
import ReportEvidence from '../components/ReportEvidence';
import { interviewService } from '../services/interviewService';
import { useWorkspaceAccess } from '../services/workspace';

export default function ReportPage() {
  const navigate = useNavigate();
  const { report, sessionId } = useInterview();
  const dispatch = useInterviewDispatch();
  const { data: access } = useWorkspaceAccess();
  const canStart = access?.can_start_personal_interview;
  const [refreshError, setRefreshError] = useState<string | null>(null);
  const [refreshCycle, setRefreshCycle] = useState(0);
  const reportPending = ['PENDING', 'PROCESSING'].includes(report?.report_status ?? 'COMPLETED');

  useEffect(() => {
    if (!sessionId || !reportPending) return;
    const controller = new AbortController();
    let timer: ReturnType<typeof setTimeout>;
    let attempts = 0;

    const pollReport = async () => {
      attempts += 1;
      try {
        const result = await interviewService.getReport(sessionId, controller.signal);
        if (controller.signal.aborted) return;
        setRefreshError(null);
        if (result) {
          dispatch({ type: 'SET_REPORT', payload: result });
          if (!['PENDING', 'PROCESSING'].includes(result.report_status ?? 'COMPLETED')) return;
        }
      } catch {
        if (controller.signal.aborted) return;
        setRefreshError('Unable to refresh the report status.');
      }

      if (attempts >= 10) {
        setRefreshError('Automatic refresh paused. Check again here or return through interview history.');
        return;
      }
      timer = setTimeout(pollReport, Math.min(15000, 1000 * (2 ** attempts)));
    };

    timer = setTimeout(pollReport, refreshCycle === 0 ? 1500 : 0);
    return () => {
      controller.abort();
      clearTimeout(timer);
    };
  }, [sessionId, reportPending, refreshCycle, dispatch]);

  const handleNewInterview = () => {
    dispatch({ type: 'RESET' });
    navigate(canStart ? '/setup' : '/sessions');
  };

  if (!report) {
    return (
      <main className="flex min-h-screen items-center justify-center px-5 pt-20">
        <section className="text-center">
          <p className="text-text-secondary">No report is available yet.</p>
          <button className="primary-action mt-5" onClick={handleNewInterview} type="button">
            {canStart ? 'Start an interview' : 'Open interview history'}
          </button>
        </section>
      </main>
    );
  }

  const reportFailed = report.report_status === 'FAILED';
  const hasScores = report.overall_score !== null && report.overall_score !== undefined;
  const scores = [
    ['Technical', report.technical_score],
    ['Communication', report.communication_score],
  ] as const;

  return (
    <main className="mx-auto max-w-4xl px-5 pb-20 pt-28 sm:px-8">
      <header className="border-b border-border pb-8">
        <p className="eyebrow text-text-muted">Your interview report</p>
        <h1 className="editorial mt-5 text-5xl sm:text-6xl">A clear next step.</h1>
        <p className="mt-3 max-w-xl text-text-secondary">
          A considered look at what went well and where your next practice can make a difference.
        </p>
      </header>

      {reportPending && (
        <section className="border-b border-border py-5" aria-live="polite">
          <p className="text-sm text-text-secondary">Your interview is complete. We’re evaluating your answers and preparing strengths, improvement areas, and the final summary.</p>
          <p className="mt-2 text-xs text-text-muted">This page will update automatically.</p>
          <button className="text-link mt-2 text-sm" type="button" onClick={() => setRefreshCycle((cycle) => cycle + 1)}>Check report status</button>
          {refreshError && <p className="mt-2 text-xs text-text-muted">{refreshError}</p>}
        </section>
      )}
      {reportFailed && (
        <section className="border-b border-border py-5" role="alert">
          <p className="text-sm text-text-secondary">Report processing stopped. Any verified findings are shown below, and the transcript is available in session history.</p>
        </section>
      )}

      {hasScores ? (
        <section className="grid gap-8 border-b border-border py-9 sm:grid-cols-[1fr_1.2fr] sm:items-center">
          <div>
            <p className="eyebrow text-text-muted">Overall score</p>
            <p className="editorial mt-2 text-8xl leading-none">
              {Math.round(report.overall_score as number)}
              <span className="ml-2 text-3xl text-text-muted">/100</span>
            </p>
            <p className="mt-3 text-xs text-text-muted">
              {report.rubric_version && report.total_awarded_score !== null
                && report.total_awarded_score !== undefined
                && report.total_maximum_score !== null
                && report.total_maximum_score !== undefined
                ? `Calculated from ${report.total_awarded_score} / ${report.total_maximum_score} rubric points across ${report.question_count} answers.`
                : 'Legacy AI-generated score; not calculated from the current rubric.'}
            </p>
          </div>
          <div className="space-y-6">
            {scores.map(([label, score]) => score !== null && score !== undefined && (
              <div key={label}>
                <div className="mb-2 flex items-center justify-between gap-4 text-sm">
                  <span>{label}</span>
                  <span className="mono text-text-secondary">{Math.round(score)} / 100</span>
                </div>
                <div className="score-bar" aria-label={`${label} score ${score} out of 100`}>
                  <span style={{ width: `${Math.min(100, Math.max(0, score))}%` }} />
                </div>
              </div>
            ))}
          </div>
        </section>
      ) : (
        <section className="border-b border-border py-9">
          <p className="eyebrow text-text-muted">Qualitative assessment</p>
          <p className="mt-3 max-w-2xl text-sm leading-7 text-text-secondary">
            {reportPending
              ? 'Answer-level scoring is running in the background. Your overall, technical, and communication scores will appear when evaluation is complete.'
              : report.evaluation_status === 'PARTIAL'
                ? 'The available feedback covers the judgments supported by the transcript.'
                : 'This report combines answer-level rubric evaluations with an evidence-grounded qualitative assessment.'}
          </p>
        </section>
      )}

      <ReportEvidence report={report} />
      {!report.evidence_coverage && <section className="grid gap-10 border-b border-border py-9 sm:grid-cols-2">
        <div>
          <p className="eyebrow text-text-muted">Strengths</p>
          <ul className="mt-4 space-y-3">
            {report.strengths.map((strength, index) => (
              <li className="border-t border-border pt-3 text-sm leading-6" key={`${index}-${strength}`}>
                {strength}
              </li>
            ))}
          </ul>
          {reportPending && report.strengths.length === 0 && (
            <p className="mt-4 text-sm text-text-muted">Identifying demonstrated strengths…</p>
          )}
        </div>
        <div>
          <p className="eyebrow text-text-muted">Improvements</p>
          <ul className="mt-4 space-y-3">
            {report.areas_for_improvement.map((area, index) => (
              <li className="border-t border-border pt-3 text-sm leading-6" key={`${index}-${area}`}>
                {area}
              </li>
            ))}
          </ul>
          {reportPending && report.areas_for_improvement.length === 0 && (
            <p className="mt-4 text-sm text-text-muted">Identifying areas to improve…</p>
          )}
        </div>
      </section>}

      <section className="py-9">
        <p className="eyebrow text-text-muted">Summary</p>
        <p className="mt-3 max-w-3xl text-sm leading-7 text-text-secondary">{report.summary}</p>
        {report.report_status && !reportPending && (
          <p className="mt-3 text-xs text-text-muted">
            {report.evaluation_status === 'PARTIAL'
              ? `Partial evaluation: ${report.evaluated_answer_count ?? 0} answers evaluated; ${report.failed_answer_count ?? 0} could not be evaluated.`
              : report.evaluation_status === 'COMPLETE'
                ? `${report.evaluated_answer_count ?? report.question_count ?? 0} answers evaluated.`
                : 'Qualitative report based on the interview transcript.'}
          </p>
        )}
        {(report.unverified_evidence_count ?? 0) > 0 && !reportPending && !report.evidence_coverage && (
          <p className="mt-3 text-xs text-text-muted">
            {report.unverified_evidence_count} supporting quote reference(s) could not be verified against the transcript and were omitted. Scores are based on the answer evaluations, not on those quotes.
          </p>
        )}
      </section>

      <div className="border-t border-border pt-7">
        <button className="primary-action" onClick={handleNewInterview} type="button">
          <RotateCcw size={16} />
          {canStart ? 'Start a new interview' : 'Back to interview history'}
        </button>
      </div>
    </main>
  );
}
