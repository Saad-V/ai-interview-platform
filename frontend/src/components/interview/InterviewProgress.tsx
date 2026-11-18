import { motion } from "framer-motion";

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
      aria-label={`${mainQuestionsCompleted} of ${totalMainQuestions} main questions completed`}
      className="fixed left-0 right-0 top-[68px] z-40 h-px bg-border"
    >
      <motion.div
        className="h-full bg-primary"
        initial={{ width: "0%" }}
        animate={{ width: `${progress}%` }}
        transition={{ duration: 0.4 }}
      />
    </div>
  );
}
