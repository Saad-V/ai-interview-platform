import { useEffect, useState } from 'react';
import { useNavigate } from 'react-router-dom';
import { RotateCcw } from 'lucide-react';
import { useInterview, useInterviewDispatch } from '../hooks/useInterview';
import { interviewService } from '../services/interviewService';

export default function ReportPage() {
  const navigate = useNavigate();
  const { report, sessionId } = useInterview();
  const dispatch = useInterviewDispatch();
  const [refreshError, setRefreshError] = useState<string | null>(null);


  useEffect(() => {
    if (!sessionId || !report || !['PENDING', 'PROCESSING'].includes(report.report_status ?? 'COMPLETED')) {
      return undefined;
    }

    let active = true;
    let timer: ReturnType<typeof setTimeout> | undefined;

    const pollReport = async () => {
      try {
        const detail = await interviewService.getSessionDetail(sessionId);
        if (!active) return;
        if (detail.report) {
          dispatch({ type: 'SET_REPORT', payload: detail.report });
          if (['PENDING', 'PROCESSING'].includes(detail.report.report_status ?? 'COMPLETED')) {
            timer = setTimeout(pollReport, 2000);
          } else {
            setRefreshError(null);
          }
        } else {
          timer = setTimeout(pollReport, 2000);
        }
      } catch {
        if (active) {
          setRefreshError('Unable to refresh the report status. Retrying…');
          timer = setTimeout(pollReport, 4000);
        }
      }
    };

    timer = setTimeout(pollReport, 1200);
    return () => {
      active = false;
      if (timer) clearTimeout(timer);
    };
  }, [sessionId, report?.report_status, dispatch]);

  const handleNewInterview = () => {
    dispatch({ type: 'RESET' });
    navigate('/setup');
  };

  if (!report) {
    return (
      <main className="flex min-h-screen items-center justify-center px-5 pt-20">
        <section className="text-center">
          <p className="text-text-secondary">No report is available yet.</p>
          <button className="primary-action mt-5" onClick={handleNewInterview} type="button">
            Start an interview
          </button>
        </section>
      </main>
    );
  }

  const reportPending = ['PENDING', 'PROCESSING'].includes(report.report_status ?? 'COMPLETED');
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
          {refreshError && <p className="mt-2 text-xs text-text-muted">{refreshError}</p>}
        </section>
      )}
      {reportFailed && (
        <section className="border-b border-border py-5" role="alert">
          <p className="text-sm text-text-secondary">The report could not be generated. Your interview transcript is still saved and available in session history.</p>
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
                ? 'The qualitative report is available, but some answers could not be evaluated. Numeric scores are withheld to avoid presenting an incomplete result as a full score.'
                : 'This report combines answer-level rubric evaluations with an evidence-grounded qualitative assessment.'}
          </p>
        </section>
      )}

      <section className="grid gap-10 border-b border-border py-9 sm:grid-cols-2">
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
      </section>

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
        {(report.unverified_evidence_count ?? 0) > 0 && !reportPending && (
          <p className="mt-3 text-xs text-text-muted">
            {report.unverified_evidence_count} supporting quote reference(s) could not be verified against the transcript and were omitted. Scores are based on the answer evaluations, not on those quotes.
          </p>
        )}
      </section>

      <div className="border-t border-border pt-7">
        <button className="primary-action" onClick={handleNewInterview} type="button">
          <RotateCcw size={16} />
          Start a new interview
        </button>
      </div>
    </main>
  );
}
