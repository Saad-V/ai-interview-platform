import type { InterviewReport, ReportFinding } from '../types/interview';

function Evidence({ finding }: { finding: ReportFinding }) {
  return <div className="space-y-2 text-sm">
    <p className="font-medium">{finding.criterion} · {finding.awarded_score}/{finding.maximum_score}</p>
    {finding.observation && <p>{finding.observation}</p>}
    {finding.spans.map(({ start, end, quote }) => (
      <blockquote className="border-l-2 border-border pl-3 text-text-secondary" key={start}>
        {quote}<cite className="block text-xs">Answer {finding.turn_number}, characters {start + 1}–{end}</cite>
      </blockquote>
    ))}
    {finding.why_it_matters && <p><strong>Why it matters.</strong> {finding.why_it_matters}</p>}
    {finding.kind === 'practice' && finding.practice && <p><strong>Try next.</strong> {finding.practice}</p>}
  </div>;
}

export default function ReportEvidence({ report, heading = 'Feedback from your answers' }: { report: InterviewReport; heading?: string }) {
  if (!report.evidence_coverage) return null;
  const strengths = report.findings?.filter((finding) => finding.kind === 'strength') ?? [];
  const practice = report.findings?.filter((finding) => finding.kind === 'practice') ?? [];

  return <section className="space-y-5 border-b border-border py-7">
    <h2 className="text-xl font-semibold">{heading}</h2>
    {!strengths.length && !practice.length && (
      <p className="text-sm text-text-secondary">There is insufficient verified evidence to make specific findings.</p>
    )}
    {([{ title: 'Demonstrated strengths', items: strengths }, { title: 'Priority practice', items: practice }]).map(({ title, items }) => items.length > 0 && (
      <div className="space-y-3" key={title}>
        <h3 className="font-medium">{title}</h3>
        <ol className="divide-y divide-border">
          {items.map((finding) => <li className="space-y-2 py-3 break-words" key={finding.criterion_id}>
            <p className="text-sm">Question {finding.turn_number} · {finding.question}</p>
            <Evidence finding={finding} />
          </li>)}
        </ol>
      </div>
    ))}
    {Boolean(report.question_feedback?.length) && <section className="space-y-2">
      <h3 className="font-medium">Question-by-question feedback</h3>
      {report.question_feedback?.map((turn) => <details key={turn.turn_number} className="rounded-lg border border-border p-3">
        <summary className="cursor-pointer text-sm font-medium">Question {turn.turn_number} · {turn.question}</summary>
        {turn.judgments.length ? <ul className="mt-3 divide-y divide-border">
          {turn.judgments.map((finding) => <li className="py-2" key={finding.criterion_id}><Evidence finding={finding} /></li>)}
        </ul> : <p className="mt-2 text-sm text-text-secondary">No rubric judgments had verifiable excerpts for this answer.</p>}
      </details>)}
    </section>}
    {practice[0] && <p className="text-sm"><strong>Next attempt objective.</strong> {practice[0].practice}</p>}
  </section>;
}
