import { useInfiniteQuery } from '@tanstack/react-query';
import axios from 'axios';
import { ArrowDownRight, Plus } from 'lucide-react';
import { Link } from 'react-router-dom';
import { useAuth } from '../hooks/useAuth';
import { sessionHistoryService } from '../services/sessionHistoryService';
import { useWorkspaceAccess } from '../services/workspace';

function getErrorMessage(error: unknown) {
  if (axios.isAxiosError<{ detail?: string }>(error)) {
    return error.response?.data?.detail ?? 'Could not load interview history.';
  }
  return error instanceof Error ? error.message : 'Could not load interview history.';
}

function formatDate(value: string) {
  return new Intl.DateTimeFormat(undefined, {
    dateStyle: 'medium',
    timeStyle: 'short',
  }).format(new Date(value));
}

export default function SessionHistoryPage() {
  const { user } = useAuth();
  const { data: access } = useWorkspaceAccess();
  const canStart = access?.can_start_personal_interview;
  const historyQuery = useInfiniteQuery({
    queryKey: ['interview-history', user?.id],
    queryFn: ({ pageParam }) =>
      sessionHistoryService.listSessions({ cursor: pageParam ?? undefined }),
    initialPageParam: null as string | null,
    getNextPageParam: (lastPage) => lastPage.next_cursor,
  });

  const sessions = historyQuery.data?.pages.flatMap((page) => page.items) ?? [];

  return (
    <div className="swiss-page report-reading mx-auto max-w-4xl">
      <header className="flex flex-wrap items-end justify-between gap-6 border-b border-border pb-8">
        <div>
          <h1 className="editorial mt-3 text-5xl sm:text-6xl">Interview history</h1>
          <p className="mt-3 text-text-secondary">
            Review your interview activity and feedback.
          </p>
        </div>
        {canStart && <Link className="primary-action" to="/setup">
          <Plus size={17} />
          New interview
        </Link>}
      </header>

      {historyQuery.isLoading && (
        <p className="py-12 text-sm text-text-secondary" role="status">Loading your interviews…</p>
      )}

      {historyQuery.error && (
        <div className="mt-8 rounded-xl border border-border bg-surface p-5" role="alert">
          <p className="text-sm text-text-secondary">{getErrorMessage(historyQuery.error)}</p>
          <button
            className="text-link mt-3 text-sm"
            onClick={() => void historyQuery.refetch()}
            type="button"
          >
            Try again
          </button>
        </div>
      )}

      {!historyQuery.isLoading && !historyQuery.error && sessions.length === 0 && (
        <section className="mt-10 rounded-xl border border-border bg-surface px-6 py-10 text-center">
          <h2 className="editorial text-3xl">No interviews yet</h2>
          <p className="mx-auto mt-2 max-w-md text-sm text-text-secondary">
            {canStart ? 'Your interview progress and feedback will appear here.' : 'Open your organization’s invitation link to take an interview.'}
          </p>
          {canStart && <Link className="primary-action mt-6" to="/setup">Start an interview</Link>}
        </section>
      )}

      {sessions.length > 0 && (
        <section className="mt-8" aria-label="Interview sessions">
          <ul className="divide-y divide-border border-y border-border">
            {sessions.map((session) => (
              <li key={session.id}>
                <Link
                  className="workspace-row group flex flex-wrap items-center justify-between gap-5 rounded-md px-3 py-5 no-underline"
                  to={`/sessions/${session.id}`}
                >
                  <div className="min-w-0">
                    <p className="eyebrow text-text-muted">
                      {session.status.replaceAll('_', ' ')} · {session.difficulty}
                    </p>
                    <p className="mt-2 text-sm text-text-secondary">{formatDate(session.created_at)}</p>
                    <p className="mt-1 text-sm text-text-muted">
                      {session.turn_count} {session.turn_count === 1 ? 'answer' : 'answers'}
                      {' · '}{session.planned_duration_minutes} minutes
                    </p>
                    {session.report_preview && (
                      <p className="mt-3 line-clamp-2 max-w-2xl text-sm leading-6 text-text-secondary">
                        {session.report_preview.summary}
                      </p>
                    )}
                  </div>
                  <div className="flex shrink-0 items-center gap-4">
                    {session.report_preview && (
                      <span className="text-right">
                        <span className="mono block text-sm">
                          {session.report_preview.overall_score === null
                            ? 'Summary'
                            : `${Math.round(session.report_preview.overall_score)} / 100`}
                        </span>
                        <span className="mt-1 block text-xs text-text-muted">
                          {session.report_preview.overall_score === null
                            ? 'Qualitative report'
                            : session.report_preview.rubric_version ? 'Rubric score' : 'Legacy AI estimate'}
                        </span>
                      </span>
                    )}
                    <ArrowDownRight className="h-5 w-5 transition-transform group-hover:translate-x-1 group-hover:translate-y-1" />
                  </div>
                </Link>
              </li>
            ))}
          </ul>
          {historyQuery.hasNextPage && (
            <div className="mt-7 text-center">
              <button
                className="text-link text-sm"
                disabled={historyQuery.isFetchingNextPage}
                onClick={() => void historyQuery.fetchNextPage()}
                type="button"
              >
                {historyQuery.isFetchingNextPage ? 'Loading…' : 'Load more'}
              </button>
            </div>
          )}
        </section>
      )}
    </div>
  );
}
