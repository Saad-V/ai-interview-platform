import type { InterviewReport } from '../types/interview';

export default function ReportEvidence({ report, heading = 'Feedback from your answers' }: { report: InterviewReport; heading?: string }) {
  if (!report.evidence_coverage) return null;
  const strengths = report.findings?.filter((finding) => finding.kind === 'strength') ?? [];
  const practice = report.findings?.filter((finding) => finding.kind === 'practice') ?? [];

  return <section className="space-y-5 border-b border-border py-7">
    <h2 className="text-xl font-semibold">{heading}</h2>
    {!strengths.length && !practice.length && (
      <p className="text-sm text-text-secondary">There is insufficient verified evidence to make specific findings.</p>
    )}
    {([{ title: 'Demonstrated strengths', items: strengths }, { title: 'Preparation roadmap', items: practice }]).map(({ title, items }) => items.length > 0 && (
      <div className="space-y-3" key={title}>
        <h3 className="font-medium">{title}</h3>
        <ol className="divide-y divide-border">
          {items.map((finding) => <li className="space-y-2 py-3 break-words" key={finding.criterion_id}>
            <p className="text-sm font-medium">{finding.criterion} · {finding.awarded_score}/{finding.maximum_score}</p>
            <p className="text-sm">Question {finding.turn_number} · {finding.question}</p>
            {finding.spans.map(({ start, quote }) => (
              <blockquote className="border-l-2 border-border pl-3 text-sm text-text-secondary" key={start}>{quote}</blockquote>
            ))}
            {finding.kind === 'practice' && <p className="text-sm">{finding.practice}</p>}
          </li>)}
        </ol>
      </div>
    ))}
    {practice[0] && <p className="text-sm"><strong>Next attempt objective.</strong> {practice[0].practice}</p>}
  </section>;
}
