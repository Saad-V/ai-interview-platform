import { useState } from 'react';
import { ArrowLeft, ArrowRight, ArrowUpRight, FileText, Mail, Mic, Plus } from 'lucide-react';
import { Link } from 'react-router-dom';
import portrait from '../assets/interview-practice.webp';
import { useAuth } from '../hooks/useAuth';
import './landing.css';

const questions = [
  'Tell me about a project you’re proud of. What was your role?',
  'How did you handle a disagreement with a teammate?',
  'Tell me about a time you had to learn a new skill quickly.',
];

const steps = [
  {
    icon: Mail,
    title: 'Open your invitation',
    description: 'Use the link from your organization to choose a resume and check your microphone.',
  },
  {
    icon: Mic,
    title: 'Answer out loud',
    description: 'Listen to each question and answer in your own words. AiiN asks follow-ups as you go.',
  },
  {
    icon: FileText,
    title: 'Review your feedback',
    description: 'We’ll email your report when it’s ready. See which answers worked and what to practice next.',
  },
];

const answers = [
  ['How do I join as a student?', 'Open the interview link your organization emailed you. Use the same email address if you’re asked to sign in.'],
  ['What do I need for the interview?', 'Use a browser that supports fullscreen and allow microphone access. You’ll answer by voice. The camera preview is optional and stays on your device.'],
  ['What does the feedback look like?', 'Your report points to details in your answers. For example, if you described how you improved a process, it might suggest adding how much time your team saved.'],
  ['Who can see my answers?', 'AiiN keeps your transcript for evaluation. Authorized staff at your organization may see excerpts in a shared report.'],
];

function QuestionPreview() {
  const [index, setIndex] = useState(0);
  function moveQuestion(direction: number) {
    setIndex((current) => (current + direction + questions.length) % questions.length);
  }

  return (
    <aside aria-label="Sample interview questions" className="home-preview">
      <img src={portrait} width={1536} height={1024} alt="" fetchPriority="high" />
      <div className="home-question">
        <div className="home-question-controls">
          <h2>Sample question</h2>
          <span aria-hidden="true">{index + 1} / {questions.length}</span>
          <button type="button" aria-label="Previous question" onClick={() => moveQuestion(-1)}>
            <ArrowLeft size={20} aria-hidden="true" />
          </button>
          <button type="button" aria-label="Next question" onClick={() => moveQuestion(1)}>
            <ArrowRight size={20} aria-hidden="true" />
          </button>
        </div>
        <div aria-live="polite" aria-atomic="true">
          <p key={index}>
            <span className="sr-only">Question {index + 1} of {questions.length}. </span>
            {questions[index]}
          </p>
        </div>
      </div>
    </aside>
  );
}

export default function LandingPage() {
  const { user } = useAuth();

  return (
    <main className="home">
      <section className="home-hero" aria-labelledby="home-title">
        <div>
          <h1 id="home-title">Practice your <span>interview</span> <strong>out loud.</strong></h1>
          <p className="home-intro">
            Answer AI interview questions tailored to your resume and the role. Get specific feedback on what to improve.
          </p>
          <div className="home-actions">
            <Link className="home-primary" to={user ? '/workspaces' : '/login'}>
              {user ? 'Open workspaces' : 'Sign in to practice'} <ArrowRight size={18} aria-hidden="true" />
            </Link>
            <Link className="home-link" to="/sample-report">
              View sample report <ArrowUpRight size={17} aria-hidden="true" />
            </Link>
          </div>
        </div>
        <QuestionPreview />
      </section>

      <section className="home-section" id="how-it-works" aria-labelledby="steps-title">
        <h2 id="steps-title">How it works</h2>
        <ol className="home-steps">
          {steps.map(({ icon: Icon, title, description }) => (
            <li key={title}>
              <Icon size={26} strokeWidth={1.75} aria-hidden="true" />
              <h3>{title}</h3>
              <p>{description}</p>
            </li>
          ))}
        </ol>
      </section>

      <section className="home-section home-faq" id="faq" aria-labelledby="faq-title">
        <h2 id="faq-title">Common questions</h2>
        <div>
          {answers.map(([question, answer]) => (
            <details key={question}>
              <summary>{question}<Plus size={20} aria-hidden="true" /></summary>
              <p>{answer}</p>
            </details>
          ))}
        </div>
      </section>

      <footer className="home-footer">
        <span>© {new Date().getFullYear()} AiiN</span>
        <Link className="home-link" to="/sample-report">Sample report</Link>
        <Link className="home-link" to={user ? '/workspaces' : '/register'}>
          {user ? 'Open workspaces' : 'Register an organization'} <ArrowUpRight size={16} aria-hidden="true" />
        </Link>
      </footer>
    </main>
  );
}
