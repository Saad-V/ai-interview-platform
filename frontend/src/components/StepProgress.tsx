import { Check, Loader2 } from 'lucide-react';

interface Step {
  label: string;
  description?: string;
}

interface StepProgressProps {
  steps: Step[];
  currentStep: number;
}

export default function StepProgress({ steps, currentStep }: StepProgressProps) {
  return (
    <ol className="preparation-steps" aria-label="Interview preparation progress">
      {steps.map((step, index) => {
        const complete = index < currentStep;
        const active = index === currentStep;
        return (
          <li key={step.label} aria-current={active ? 'step' : undefined}>
            <span className="preparation-step-icon" aria-hidden="true">
              {complete ? <Check size={18} /> : active ? <Loader2 size={18} className="animate-spin" /> : index + 1}
            </span>
            <div>
              <p className="font-semibold">{step.label}</p>
              {step.description && <p className="text-sm text-text-secondary">{step.description}</p>}
              {complete && <span className="sr-only">Complete</span>}
            </div>
          </li>
        );
      })}
    </ol>
  );
}
