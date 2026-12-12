import { useEffect, useRef } from 'react';
import { useQuery } from '@tanstack/react-query';
import { Check, ChevronDown, X } from 'lucide-react';
import { Link } from 'react-router-dom';
import api from '../../services/api';
import type { Workspace } from '../../services/workspace';

type Progress = { roster: boolean; team: boolean; billing: boolean; program: boolean };

export default function OrganizationSetupChecklist({ org, userId, dismissed, onDismissedChange, onNavigate }: {
  org: Workspace; userId: string; dismissed: boolean; onDismissedChange: (dismissed: boolean) => void; onNavigate?: () => void;
}) {
  const progress = useQuery({
    queryKey: ['organization-onboarding', userId, org.id],
    queryFn: async ({ signal }) => (await api.get<Progress>(`/organizations/${org.id}/onboarding`, { signal })).data,
    enabled: !dismissed && org.role !== 'viewer',
    refetchOnWindowFocus: true,
  });
  const restoreButton = useRef<HTMLButtonElement>(null);
  const summary = useRef<HTMLElement>(null);
  const restoreFocus = useRef(false);

  useEffect(() => {
    if (!restoreFocus.current) return;
    const control = dismissed ? restoreButton.current : summary.current;
    if (!control) return;
    if (!dismissed && control.parentElement instanceof HTMLDetailsElement) control.parentElement.open = true;
    control.focus();
    restoreFocus.current = false;
  }, [dismissed, progress.data]);

  function changeVisibility(next: boolean) {
    restoreFocus.current = true;
    onDismissedChange(next);
  }

  const tasks = [
    { label: 'Organization registered', complete: true },
    { label: 'Add students to the roster', complete: progress.data?.roster, to: org.can_manage_members || org.role === 'coordinator' ? 'students' : undefined },
    { label: 'Invite organization staff', complete: progress.data?.team, to: org.can_manage_members ? 'team' : undefined },
    { label: 'Configure billing', complete: progress.data?.billing, to: org.can_manage_members ? 'billing' : undefined },
    { label: 'Create your first interview program', complete: progress.data?.program, to: org.role !== 'viewer' ? 'campaigns' : undefined },
  ];
  if (org.role === 'viewer') return null;
  if (dismissed) return <button ref={restoreButton} type="button" className="text-link min-h-11 px-3 text-left text-sm"
    onClick={() => changeVisibility(false)}>Show setup checklist</button>;
  if (!progress.data || !tasks.some((task) => !task.complete && task.to)) return null;

  return <details className="group rounded-lg border border-border bg-background px-3">
    <summary ref={summary} className="flex min-h-11 list-none items-center justify-between gap-2 rounded-md text-sm font-semibold">
      Organization setup checklist
      <ChevronDown size={16} className="shrink-0 group-open:rotate-180" aria-hidden="true" />
    </summary>
    <ul className="space-y-1 border-t border-border py-2">
      {tasks.map(({ label, complete, to }) => <li className="flex gap-2 py-1 text-sm" key={label}>
        {complete ? <Check size={15} className="mt-1 shrink-0" aria-hidden="true" /> : <span className="mt-2 ml-1 mr-1 size-2 shrink-0 rounded-full border border-current" aria-hidden="true" />}
        <div className="min-w-0">
          {to ? <Link className="text-link" to={`/organization/${org.slug}/${to}`} onClick={onNavigate}>{label}</Link> : <span>{label}</span>}
          <span className="sr-only">, {complete ? 'Complete' : 'To do'}</span>
        </div>
      </li>)}
    </ul>
    <button type="button" className="nav-action gap-2" onClick={() => changeVisibility(true)}>
      <X size={15} aria-hidden="true" /> Dismiss checklist
    </button>
  </details>;
}
