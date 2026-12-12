import { useState, type FormEvent } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { Link, useParams } from 'react-router-dom';
import api from '../../services/api';
import { buttonClass, fieldClass, formatInTimezone, useWorkspaceContext } from '../../services/workspace';
import { ActionError } from './WorkspaceLayout';
import CampaignDialog from './CampaignDialog';
import ProgramSelection, { type Planning } from './ProgramSelection';

type Cadence = 'once' | 'weekly' | 'fortnightly' | 'monthly' | 'custom';
type Campaign = {
  id: string; name: string; status: string; participant_ids: string[]; criteria: string;
  difficulty: string; duration_minutes: number; max_attempts: number;
};
type Settings = {
  title?: string; preparation?: string; criteria?: string; difficulty?: string; duration_minutes: number; max_attempts: number;
};
type Round = {
  id: string; schedule_id: string; number: number; status: string; timezone: string; release_at: string;
  opens_at: string; closes_at: string; reminder_at: string | null; reminded_at: string | null; fixed: boolean;
  settings: Settings; participant_ids: string[]; generated: number;
  delivery: Record<string, number>; delivery_failure: 'total' | 'partial' | null;
  invitations: { id: string; student_record_id: string; status: string }[];
};
type RoundList = { schedules: { id: string; paused: boolean; rule: { cadence: Cadence } }[]; rounds: Round[] };
type CapacityPreview = { capacity: number; available: boolean; reason: string | null; rounds: Round[] };
type DeliveryOperation = 'resend' | 'remind' | 'cancel' | 'revoke';
type RoundPayload = {
  request_id: string; timezone: string; cadence: Cadence; first_at?: string; starts_at?: string;
  round_count: number; custom_dates: string[]; fixed: boolean; window_minutes: number;
  release_lead_minutes: number; reminder_lead_minutes: number; participant_ids: string[]; overrides: Settings;
};

const cadenceNames: Record<Cadence, string> = {
  once: 'One-time', weekly: 'Weekly', fortnightly: 'Fortnightly', monthly: 'Monthly', custom: 'Custom dates',
};
const retryable = ['failed', 'bounced', 'uncertain'];
const secondary = 'rounded-lg border border-border px-3 py-2 text-sm font-medium hover:bg-surface disabled:opacity-50';

function localInput(instant: string, timeZone: string) {
  const formatted = new Intl.DateTimeFormat('en-GB', {
    timeZone, year: 'numeric', month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit', hourCycle: 'h23',
  }).formatToParts(new Date(instant));
  const parts = Object.fromEntries(formatted.map(({ type, value }) => [type, value]));
  return `${parts.year}-${parts.month}-${parts.day}T${parts.hour}:${parts.minute}`;
}

function minutesBetween(start: string, end: string) {
  return Math.round((new Date(end).getTime() - new Date(start).getTime()) / 60_000);
}

function RoundForm({ endpoint, campaign, round, planning, onClose, onSaved }: {
  endpoint: string; campaign: Campaign; round?: Round; planning: Planning; onClose: () => void; onSaved: () => void;
}) {
  const [cadence, setCadence] = useState<Cadence>('once');
  const [dates, setDates] = useState(['']);
  const [fixed, setFixed] = useState(round?.fixed ?? false);
  const [selected, setSelected] = useState(round?.participant_ids ?? campaign.participant_ids);
  const [requestId] = useState(() => crypto.randomUUID());
  const snapshot = round?.settings ?? campaign;
  const timezone = round?.timezone ?? 'Asia/Kolkata';
  const preview = useMutation({
    mutationFn: async (payload: RoundPayload) =>
      (await api.post<CapacityPreview>(endpoint + '/schedules/preview', payload)).data,
  });
  const save = useMutation({
    mutationFn: (payload: RoundPayload) => round ? api.put(`${endpoint}/rounds/${round.id}`, payload)
      : api.post(endpoint + '/schedules', payload),
    onSuccess: onSaved,
  });
  const clearPreview = () => {
    preview.reset();
    save.reset();
  };
  const busy = preview.isPending || save.isPending;

  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = new FormData(event.currentTarget);
    const string = (key: string) => String(form.get(key) ?? '');
    const payload: RoundPayload = {
      request_id: requestId, cadence, timezone: string('timezone').trim(), fixed,
      first_at: string('start') || undefined, starts_at: string('start') || undefined,
      round_count: Number(form.get('count') ?? 1), custom_dates: cadence === 'custom' ? dates : [],
      window_minutes: Number(form.get('window') ?? 1440), release_lead_minutes: Number(form.get('lead')),
      reminder_lead_minutes: Number(form.get('reminder')), participant_ids: [...selected].sort(),
      overrides: {
        title: string('title').trim(), preparation: string('preparation').trim(),
        criteria: string('criteria'), difficulty: string('difficulty'),
        duration_minutes: Number(form.get('duration')), max_attempts: Number(form.get('attempts')),
      },
    };
    if (round || preview.data?.available) save.mutate(payload);
    else preview.mutate(payload);
  }

  return <CampaignDialog title={round ? `Edit round ${round.number}` : 'Schedule interview rounds'} busy={save.isPending} onClose={onClose}>
    <ActionError error={save.error ?? preview.error} />
    <form className="space-y-5" onSubmit={submit} onChange={clearPreview}>
      <fieldset className="space-y-4" disabled={busy}>
        <div className="grid gap-3 sm:grid-cols-2">
          {!round && <label>Repeat<select className={fieldClass} value={cadence} onChange={(event) => setCadence(event.target.value as Cadence)}>
            {Object.entries(cadenceNames).map(([id, name]) => <option key={id} value={id}>{name}</option>)}
          </select></label>}
          <label>Timezone<input className={fieldClass} name="timezone" required maxLength={80} defaultValue={timezone} /></label>
          {(round || cadence !== 'custom') && <label>{round || cadence === 'once' ? 'Availability opens' : 'First round opens'}
            <input className={fieldClass} name="start" type="datetime-local" required
              defaultValue={round ? localInput(round.opens_at, timezone) : undefined} />
          </label>}
          {!round && !['once', 'custom'].includes(cadence) && <label>Number of rounds
            <input className={fieldClass} name="count" type="number" min={1} max={52} defaultValue={4} required />
          </label>}
          {!fixed && <label>Availability window (minutes)<input className={fieldClass} name="window" type="number" min={10} max={43200} required
            defaultValue={round ? minutesBetween(round.opens_at, round.closes_at) : 1440} /></label>}
          <label>Release invitations before opening (minutes)<input className={fieldClass} name="lead" type="number" min={0} max={43200} required
            defaultValue={round ? minutesBetween(round.release_at, round.opens_at) : 0} /></label>
          <label>Reminder lead (minutes)<input className={fieldClass} name="reminder" type="number" min={0} max={43200} required
            defaultValue={round?.reminder_at ? minutesBetween(round.reminder_at, round.fixed ? round.opens_at : round.closes_at) : 0} />
            <span className="text-xs text-text-secondary">Before the deadline or fixed appointment. Use 0 to disable.</span>
          </label>
        </div>
        {!round && cadence === 'custom' && <div className="space-y-2">
          {dates.map((date, index) => <div className="flex items-end gap-3" key={index}>
            <label className="grow">Opening {index + 1}<input className={fieldClass} type="datetime-local" required value={date}
              onChange={(event) => setDates(dates.map((value, position) => position === index ? event.target.value : value))} /></label>
            {dates.length > 1 && <button type="button" className={secondary} onClick={() => {
              setDates(dates.filter((_, position) => position !== index)); clearPreview();
            }}>Remove</button>}
          </div>)}
          <button type="button" className={secondary} disabled={dates.length >= 52} onClick={() => { setDates([...dates, '']); clearPreview(); }}>Add date</button>
        </div>}
        <label className="flex items-center gap-2"><input type="checkbox" checked={fixed} onChange={(event) => setFixed(event.target.checked)} />
          Fixed appointment with a calendar attachment</label>
        <details className="rounded-lg border border-border p-4">
          <summary className="cursor-pointer font-semibold">Interview settings</summary>
          <div className="mt-3 grid gap-3 sm:grid-cols-2">
            <label>Round title<input className={fieldClass} name="title" maxLength={160} defaultValue={round?.settings.title} /></label>
            <label>Difficulty<select className={fieldClass} name="difficulty" defaultValue={snapshot.difficulty}>
              <option value="EASY">Easy</option><option value="MEDIUM">Medium</option><option value="HARD">Hard</option>
            </select></label>
            <label>Interview duration (minutes)<input className={fieldClass} name="duration" type="number" min={10} max={120} required defaultValue={snapshot.duration_minutes} /></label>
            <label>Attempts per student<input className={fieldClass} name="attempts" type="number" min={1} max={10} required defaultValue={snapshot.max_attempts} /></label>
            <label className="sm:col-span-2">Competencies and assessment focus<textarea className={fieldClass} name="criteria" maxLength={4000} defaultValue={snapshot.criteria} /></label>
            <label className="sm:col-span-2">Preparation instructions for students<textarea className={fieldClass} name="preparation" maxLength={2000} defaultValue={round?.settings.preparation} /></label>
          </div>
        </details>
        <div className="space-y-2">
          <h3 className="font-semibold">Recipients</h3>
          <ProgramSelection students={planning.students} cohorts={planning.cohorts} selected={selected} onChange={(ids) => {
            setSelected(ids); clearPreview();
          }} />
        </div>
      </fieldset>
      {preview.data && <div role="status" className="rounded-lg border border-border p-4">
        <p className="font-semibold">
          {preview.data.rounds.length} {preview.data.rounds.length === 1 ? 'round' : 'rounds'} · {preview.data.capacity} interview {preview.data.capacity === 1 ? 'slot' : 'slots'}
        </p>
        <p>{preview.data.available ? 'Capacity is available for all selected rounds.' : preview.data.reason}</p>
        <ul className="mt-2 max-h-32 space-y-1 overflow-auto text-sm">
          {preview.data.rounds.map((item) => <li key={item.id}>
            Round {item.number} opens {formatInTimezone(item.opens_at, item.timezone)}
          </li>)}
        </ul>
      </div>}
      <button className={buttonClass} disabled={!selected.length || busy}>
        {save.isPending ? 'Saving…' : preview.isPending ? 'Checking capacity…' : round ? 'Save changes'
          : preview.data?.available ? 'Confirm schedule' : 'Preview schedule and capacity'}
      </button>
    </form>
  </CampaignDialog>;
}

function RoundCard({ round, paused, busy, students, onEdit, onAction }: {
  round: Round; paused: boolean; busy: boolean; students: Map<string, string>;
  onEdit: () => void; onAction: (operation: DeliveryOperation, invitationId?: string) => void;
}) {
  const editable = ['scheduled', 'blocked'].includes(round.status);
  const active = round.status === 'dispatched';
  return <article className="card space-y-4 p-4 sm:p-5">
    <div className="flex flex-wrap items-start justify-between gap-2">
      <div><h3 className="font-semibold">Round {round.number}{round.settings.title && ` · ${round.settings.title}`}</h3>
        <p className="text-sm text-text-secondary">{round.fixed ? 'Fixed appointment' : 'Availability window'} · {round.settings.duration_minutes} min · {round.participant_ids.length} selected</p>
      </div>
      <span className="rounded-full border border-border px-3 py-1 text-xs font-medium capitalize">{editable && paused
        ? 'Paused' : round.status === 'blocked' ? 'Awaiting eligibility' : round.status === 'dispatched' ? 'Invitations generated' : round.status}</span>
    </div>
    <dl className="grid gap-3 text-sm sm:grid-cols-3">
      {([['Invitation release', round.release_at], ['Opens', round.opens_at], ['Closes', round.closes_at]] as const).map(([label, value]) =>
        <div key={label}><dt className="font-medium">{label}</dt><dd>{formatInTimezone(value, round.timezone)}</dd></div>)}
    </dl>
    {round.generated > 0 && <div className="space-y-1 text-sm">
      <p>{round.generated} of {round.participant_ids.length} invitations generated
        {Object.entries(round.delivery).map(([status, count]) => ` · ${count} ${status}`).join('')}</p>
      {round.delivery_failure && <p className="font-medium">{round.delivery_failure === 'total' ? 'All invitations encountered delivery problems.' : 'Some invitations encountered delivery problems.'}</p>}
      <details>
        <summary className="cursor-pointer font-medium">Recipient delivery status</summary>
        <ul className="mt-2 max-h-48 divide-y divide-border overflow-auto">
          {round.invitations.map((invitation) => <li key={invitation.id} className="flex flex-wrap items-center justify-between gap-2 py-2">
            <span>{students.get(invitation.student_record_id) ?? 'Roster student'} · {invitation.status}</span>
            {active && invitation.status !== 'revoked' && <div className="flex gap-4">
              {retryable.includes(invitation.status) && <button className="text-link" disabled={busy}
                onClick={() => onAction('resend', invitation.id)}>Resend</button>}
              <button className="text-link" disabled={busy} onClick={() => onAction('revoke', invitation.id)}>Revoke</button>
            </div>}
          </li>)}
        </ul>
      </details>
    </div>}
    {(editable || active) && <div className="flex flex-wrap gap-2">
      {editable && <button className={secondary} disabled={busy} onClick={onEdit}>Edit round</button>}
      {active && !round.reminded_at && <button className={secondary} disabled={busy} onClick={() => onAction('remind')}>Send reminder</button>}
      {active && retryable.some((state) => round.delivery[state]) && <button className={secondary} disabled={busy} onClick={() => onAction('resend')}>Resend failed</button>}
      <button className={secondary} disabled={busy} onClick={() => onAction('cancel')}>Cancel round</button>
    </div>}
  </article>;
}

export default function RoundsPage() {
  const { slug, campaignId } = useParams();
  const { organizations, user_id: userId } = useWorkspaceContext();
  const organization = organizations.find((item) => item.slug === slug && !['student', 'viewer'].includes(item.role));
  const organizationPath = `/organizations/${organization?.id}`;
  const endpoint = `${organizationPath}/campaigns/${campaignId}`;
  const back = `/organization/${slug}/campaigns/${campaignId}`;
  const client = useQueryClient();
  const [form, setForm] = useState<'new' | Round>();
  const [notice, setNotice] = useState('');
  const [confirmation, setConfirmation] = useState<{ round: Round; operation: 'cancel' | 'revoke'; invitationId?: string }>();
  const roundsKey = ['program-rounds', userId, endpoint];
  const enabled = Boolean(organization && campaignId);
  const campaign = useQuery({
    queryKey: ['campaigns', userId, organization?.id, campaignId], enabled,
    queryFn: async ({ signal }) => (await api.get<Campaign>(endpoint, { signal })).data,
  });
  const rounds = useQuery({
    queryKey: roundsKey, enabled,
    queryFn: async ({ signal }) => (await api.get<RoundList>(endpoint + '/rounds', { signal })).data,
    refetchInterval: 15_000,
  });
  const planning = useQuery({
    queryKey: ['program-planning', userId, organizationPath], enabled,
    queryFn: async ({ signal }) => (await api.get<Planning>(organizationPath + '/program-planning', { signal })).data,
  });
  const action = useMutation({
    mutationFn: async ({ path, payload, pause }: { path: string; payload: unknown; pause?: boolean }) =>
      (await api.request<{ queued?: number }>({ url: endpoint + path, method: pause ? 'patch' : 'post', data: payload })).data,
    onSuccess: ({ queued }, { payload }) => {
      if (payload && typeof payload === 'object' && 'operation' in payload && ['cancel', 'revoke'].includes(String(payload.operation))) {
        setConfirmation(undefined);
        setNotice(payload.operation === 'cancel' ? 'Round cancelled. Unused capacity was released.' : 'Invitation revoked.');
      } else setNotice(queued === undefined ? 'Schedule updated.' : `${queued} emails queued.`);
      return client.invalidateQueries({ queryKey: roundsKey });
    },
  });
  if (!enabled) return <p>Scheduled rounds are available to program staff.</p>;
  const students = new Map(planning.data?.students.map((student) => [student.id, student.name]));
  function delivery(round: Round, operation: DeliveryOperation, invitationId?: string) {
    action.mutate({ path: `/rounds/${round.id}/delivery`, payload: { operation, invitation_id: invitationId } });
  }
  return <div className="space-y-5">
    <Link className="text-link" to={back}>← {campaign.data?.name ?? 'Program'}</Link>
    <header className="flex flex-wrap items-start justify-between gap-3">
      <h1 className="editorial text-4xl">Scheduled rounds</h1>
      {campaign.data?.status === 'active' && <button className={buttonClass} disabled={!planning.data}
        onClick={() => { setNotice(''); setForm('new'); }}>Schedule rounds</button>}
    </header>
    {campaign.data && campaign.data.status !== 'active' && <p>Activate the program to schedule rounds.</p>}
    <ActionError error={campaign.error ?? rounds.error ?? planning.error ?? (!confirmation ? action.error : null)} />
    {notice && <p role="status" className="rounded-lg border border-border p-3">{notice}</p>}
    {rounds.isPending && <p role="status">Loading scheduled rounds…</p>}
    {rounds.data?.schedules.length === 0 && <p className="card p-5">No scheduled rounds yet.</p>}
    {rounds.data?.schedules.map((schedule) => {
      const group = rounds.data!.rounds.filter((round) => round.schedule_id === schedule.id);
      return <section className="space-y-3" key={schedule.id} aria-label={`${cadenceNames[schedule.rule.cadence]} schedule, round ${group[0]?.number}`}>
        <div className="flex flex-wrap items-center justify-between gap-2">
          <h2 className="font-semibold">{cadenceNames[schedule.rule.cadence]} schedule · {group.length} {group.length === 1 ? 'round' : 'rounds'}</h2>
          {group.some((item) => ['scheduled', 'blocked'].includes(item.status)) && <button className={secondary}
            disabled={action.isPending} onClick={() => action.mutate({ path: `/schedules/${schedule.id}`, payload: { paused: !schedule.paused }, pause: true })}>
            {schedule.paused ? 'Resume schedule' : 'Pause schedule'}
          </button>}
        </div>
        {group.map((round) => <RoundCard key={round.id} round={round} paused={schedule.paused} students={students}
          busy={action.isPending} onEdit={() => setForm(round)} onAction={(operation, invitationId) => {
            setNotice('');
            if (operation === 'cancel' || operation === 'revoke') {
              action.reset(); setConfirmation({ round, operation, invitationId });
            }
            else delivery(round, operation, invitationId);
          }} />)}
      </section>;
    })}
    {form && campaign.data && planning.data && <RoundForm endpoint={endpoint} campaign={campaign.data}
      round={form === 'new' ? undefined : form} planning={planning.data} onClose={() => setForm(undefined)} onSaved={() => {
        setNotice(form === 'new' ? 'Schedule saved. Invitations will be sent automatically.' : 'Round updated.');
        setForm(undefined);
        void client.invalidateQueries({ queryKey: roundsKey });
      }} />}
    {confirmation && <CampaignDialog title={confirmation.operation === 'cancel'
      ? `Cancel round ${confirmation.round.number}?` : 'Revoke this invitation?'} busy={action.isPending} onClose={() => setConfirmation(undefined)}>
      <div className="space-y-4">
        <p>{confirmation.operation === 'cancel' ? 'All invitation links for this round will stop working.'
          : 'The selected student’s invitation link will stop working.'} Unused capacity will be released.</p>
        <ActionError error={action.error} />
        <button className={buttonClass} disabled={action.isPending}
          onClick={() => delivery(confirmation.round, confirmation.operation, confirmation.invitationId)}>
          {action.isPending ? 'Saving…' : confirmation.operation === 'cancel' ? 'Cancel round' : 'Revoke invitation'}
        </button>
      </div>
    </CampaignDialog>}
  </div>;
}
