import { useEffect, useState, useRef } from 'react';
import { useNavigate } from 'react-router-dom';
import { motion } from 'framer-motion';
import { AlertCircle, ArrowRight } from 'lucide-react';
import StepProgress from '../components/StepProgress';
import { useInterview } from '../hooks/useInterview';
import { getInterviewError, interviewService } from '../services/interviewService';

const PREPARATION_STEPS = [
  { label: 'Parsing Resume', description: 'Extracting key information...' },
  { label: 'Understanding Job Description', description: 'Analyzing requirements...' },
  { label: 'Building Candidate Profile', description: 'Creating your AI profile...' },
  { label: 'Building Job Profile', description: 'Mapping role expectations...' },
  { label: 'Generating Interview Blueprint', description: 'Crafting personalized questions...' },
  { label: 'Finalizing', description: 'Almost ready...' },
];

const STEP_INTERVAL_MS = 20_000;

export default function PreparingPage() {
  const navigate = useNavigate();
  const { sessionId } = useInterview();
  const [isPreparing, setIsPreparing] = useState(false);
  const [currentStep, setCurrentStep] = useState(0);
  const [error, setError] = useState<string | null>(null);
  const requestPending = useRef(false);

  // Simulate step progression only after starting
  useEffect(() => {
    if (!isPreparing) return;
    const interval = setInterval(() => {
      setCurrentStep(prev => Math.min(prev + 1, PREPARATION_STEPS.length - 1));
    }, STEP_INTERVAL_MS);

    return () => clearInterval(interval);
  }, [isPreparing]);

  const handleStart = async () => {
    if (!sessionId || requestPending.current) return;

    requestPending.current = true;
    setIsPreparing(true);
    setCurrentStep(0);
    setError(null);

    try {
      await interviewService.startPreparation(sessionId);

      // Finish the progress animation
      setCurrentStep(PREPARATION_STEPS.length - 1);

      // Let the user see the completed state
      await new Promise((resolve) => setTimeout(resolve, 1000));

      navigate("/interview");
    } catch (err) {
      setError(getInterviewError(err, 'Preparation failed. Please try again.').message);
      setIsPreparing(false);
      requestPending.current = false;
    }
  };

  if (error) {
    return (
      <div className="min-h-screen pb-12 px-8 flex items-center justify-center" style={{ paddingTop: '140px' }}>
        <motion.div
          initial={{ opacity: 0, scale: 0.95 }}
          animate={{ opacity: 1, scale: 1 }}
          className="max-w-md w-full p-8 rounded-2xl card-bordered text-center"
        >
          <div className="w-14 h-14 rounded-full bg-danger/10 border border-danger/20 flex items-center justify-center mx-auto mb-6">
            <AlertCircle className="w-7 h-7 text-danger" />
          </div>
          <h2 className="text-xl font-bold mb-2">Preparation Failed</h2>
          <p className="text-text-secondary text-sm mb-6">{error}</p>
          <button
            onClick={handleStart}
            className="mr-3 px-6 py-3 btn-gradient rounded-xl transition-colors"
          >
            Retry Preparation
          </button>
          <button
            onClick={() => navigate('/setup')}
            className="px-6 py-3 rounded-xl transition-colors"
          >
            Go Back
          </button>
        </motion.div>
      </div>
    );
  }

  return (
    <div className="min-h-screen px-5 pb-12 pt-28 flex items-center justify-center">
      <div className="max-w-lg w-full">
        {/* Header */}
        <motion.div
          initial={{ opacity: 0, y: 20 }}
          animate={{ opacity: 1, y: 0 }}
          className="text-center mb-12"
        >
          <div className="mono mx-auto mb-6 flex h-12 w-12 items-center justify-center rounded-full border border-border">
            AiiN
          </div>
          <h1 className="editorial mb-3 text-4xl md:text-5xl">
            {isPreparing ? (
              <>Preparing your interview</>
            ) : (
              <>Ready to begin?</>
            )}
          </h1>
          <p className="text-text-secondary text-sm max-w-sm mx-auto">
            {isPreparing
              ? "Our AI is analyzing your documents and crafting a personalized interview. This may take a couple of minutes."
              : "Click the button below to start generating your personalized interview questions."
            }
          </p>
        </motion.div>

        {!isPreparing ? (
          <motion.div
            initial={{ opacity: 0 }}
            animate={{ opacity: 1 }}
            className="flex justify-center"
          >
            <button
              onClick={handleStart}
              className="primary-action"
            >
              Start Interview
              <ArrowRight className="w-5 h-5 group-hover:translate-x-1 transition-transform" />
            </button>
          </motion.div>
        ) : (
          <StepProgress steps={PREPARATION_STEPS} currentStep={currentStep} />
        )}
      </div>
    </div>
  );
}
