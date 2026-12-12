import { useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { Link, useParams } from 'react-router-dom';
import { useAuth } from '../hooks/useAuth';
import { interviewService } from '../services/interviewService';
import { buttonClass, fieldClass } from '../services/workspace';
import { ActionError } from './workspaces/WorkspaceLayout';

export default function InterviewCompletePage() {
  const { sessionId } = useParams();
  const { user } = useAuth();
  if (!sessionId || !user) return null;
  return <InterviewCompletion key={sessionId} sessionId={sessionId} userId={user.id} email={user.email} />;
}

function InterviewCompletion({ sessionId, userId, email }: { sessionId: string; userId: string; email: string }) {
  const [rating, setRating] = useState<number>();
  const [comments, setComments] = useState('');
  const [skipped, setSkipped] = useState(false);
  const client = useQueryClient();
  const key = ['interview-completion', userId, sessionId];
  const completion = useQuery({ queryKey: key, queryFn: () => interviewService.getCompletion(sessionId), retry: false });
  const feedback = useMutation({
    mutationFn: () => interviewService.sendFeedback(sessionId, { rating, comments: comments.trim() }),
    onSuccess: () => {
      client.setQueryData<typeof completion.data>(key, (data) => data && { ...data, feedback_submitted: true });
    },
  });
  const data = completion.data;

  return <main className="mx-auto max-w-xl space-y-5 px-5 pb-16 pt-28 sm:px-8">
    <h1 className="editorial text-4xl sm:text-5xl">Interview finished</h1>
    {completion.isPending && <p role="status">Loading your interview status…</p>}
    <ActionError error={completion.error} />
    {completion.isError && <Link className="text-link" to="/sessions">Open interview history</Link>}
    {data && <>
      <div className="space-y-2">
        {data.report === 'none' ? <p>This interview ended before any answers were submitted.</p>
          : data.report === 'failed' ? <p>Your report could not be prepared.</p>
            : data.email === 'sent' ? <p>We sent a link to your report to <strong className="break-words">{email}</strong>.</p>
              : data.email === 'pending' ? <p>We’ll email a link to your report at <strong className="break-words">{email}</strong> when it’s ready.</p>
                : <p>Email delivery is currently unavailable. Your report {data.report === 'ready' ? 'is available' : 'will appear when ready'} in <Link className="text-link" to="/sessions">interview history</Link>.</p>}
        <p className="text-sm text-text-secondary">You can close this tab now.</p>
      </div>
      {(feedback.isSuccess || data.feedback_submitted) && <p className="card p-5" role="status">Thank you for your feedback.</p>}
      {!skipped && !feedback.isSuccess && !data.feedback_submitted && <form className="card space-y-4 p-5 sm:p-6" onSubmit={(event) => {
        event.preventDefault();
        feedback.mutate();
      }}>
        <div>
          <h2 className="text-lg font-semibold">How was your interview experience?</h2>
          <p className="text-sm text-text-secondary">Feedback is optional. You can leave a rating, a comment, or both.</p>
        </div>
        <fieldset disabled={feedback.isPending}>
          <legend className="text-sm font-medium">Experience rating</legend>
          <div className="mt-2 flex flex-wrap gap-2">
            {[1, 2, 3, 4, 5].map((value) => <label key={value} className="cursor-pointer">
              <input type="radio" className="peer sr-only" name="rating" value={value}
                aria-label={`${value} out of 5`} checked={rating === value} onChange={() => setRating(value)} />
              <span className="grid size-10 place-items-center rounded-md border border-border bg-background peer-checked:border-primary peer-checked:bg-primary peer-checked:text-white peer-focus-visible:outline-2 peer-focus-visible:outline-offset-2"
                aria-hidden="true">{value}</span>
            </label>)}
          </div>
        </fieldset>
        <label className="block text-sm font-medium">Comments
          <textarea className={`${fieldClass} mt-1 min-h-24 resize-y`} value={comments} maxLength={1000}
            disabled={feedback.isPending} onChange={(event) => setComments(event.target.value)} />
        </label>
        <ActionError error={feedback.error} />
        <div className="flex flex-wrap items-center gap-4">
          <button className={buttonClass} disabled={feedback.isPending || (!rating && !comments.trim())}>
            {feedback.isPending ? 'Sending…' : 'Send feedback'}
          </button>
          <button className="text-link text-sm" type="button" disabled={feedback.isPending} onClick={() => setSkipped(true)}>Skip</button>
        </div>
      </form>}
    </>}
  </main>;
}
