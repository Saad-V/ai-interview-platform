interface InterviewProgressProps {
  mainQuestionsCompleted: number;
  totalMainQuestions: number;
}

export default function InterviewProgress({
  mainQuestionsCompleted,
  totalMainQuestions,
}: InterviewProgressProps) {
  const progress = totalMainQuestions > 0
    ? Math.min(100, (mainQuestionsCompleted / totalMainQuestions) * 100)
    : 0;

  return (
    <div
      role="progressbar"
      aria-label={`${mainQuestionsCompleted} of ${totalMainQuestions} main questions completed`}
      aria-valuenow={progress}
      className="fixed left-0 right-0 top-[var(--nav-height)] z-40 h-0.5 bg-border"
    >
      <div className="interview-progress-fill h-full origin-left bg-primary" style={{ transform: `scaleX(${progress / 100})` }} />
    </div>
  );
}
