import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { Link, useSearchParams } from 'react-router-dom';
import { useState } from 'react';
import api from '../../services/api';
import { accountIdPattern, buttonClass, fieldClass, useWorkspaceContext, type Organization } from '../../services/workspace';
import { ActionError } from './WorkspaceLayout';

type Usage = {id: string; operation?: string; created_at?: string; model: string; outcome: string; quantities: Record<string, number>; cost_nanorupees: number | null};
type Summary = {
  period: string; provider_cost_nanorupees: number; unpriced_requests: number; captured_paise: number; refunded_paise: number;
  net_collected_paise: number; cash_less_provider_cost_nanorupees: number; invoiced_paise: number;
  invoice_paid_paise: number; reserved_attempts: number; attempts_needing_review: number;
  payg_accrued_paise: number; subscription_allocated_paise: number; recharge_allocated_paise: number;
  attempts_without_receipts: number;
  estimated_sales_paise: number; overhead_paise: number | null; estimated_margin_nanorupees: number | null;
  provider_cost_by_operation_nanorupees: Record<string, number>;
  provider_cost_by_model: Record<string, { cost_nanorupees: number; unpriced_requests: number }>;
  payg_markup_and_fees_nanorupees: number | null;
  cost_per_settled_interview_nanorupees: number | null;
};
type Portfolio = {
  period: string; organizations_created: number; monthly_active_organizations: number;
  students_added: number; student_records: number; interviews: number; completed: number; next_offset: number | null;
  items: (Summary & { organization_id: string; name: string })[];
};
type Policy = { mode: string; monthly_limit_paise: number; hold_paise: number; markup_bps: number;
  fee_paise: number; credit_order: string; suspended: boolean; overdue_grace_days: number | null };
const money = new Intl.NumberFormat('en-IN', { style: 'currency', currency: 'INR' });
const providerCost = new Intl.NumberFormat('en-IN', { style: 'currency', currency: 'INR', minimumFractionDigits: 2, maximumFractionDigits: 6 });
const inr = (paise: number) => money.format(paise / 100);
const cost = (nanorupees: number) => providerCost.format(nanorupees / 1_000_000_000);
const rateBasis: Record<string, { label: string; units: number }> = {
  stt_seconds: { label: 'audio minute', units: 60 },
  tts_characters: { label: '1,000 characters', units: 1000 },
  document_pages: { label: 'page', units: 1 },
};

const billingMonthFormat = new Intl.DateTimeFormat('en-GB', {
  timeZone: 'Asia/Kolkata', year: 'numeric', month: '2-digit',
});

function currentBillingMonth() {
  const parts = billingMonthFormat.formatToParts(new Date());
  const year = parts.find(({ type }) => type === 'year')?.value;
  const month = parts.find(({ type }) => type === 'month')?.value;
  return `${year}-${month}`;
}

const receiptDate = new Intl.DateTimeFormat(undefined, { dateStyle: 'medium', timeStyle: 'short' });

function BillingMetrics({ values }: { values: readonly (readonly [string, string])[] }) {
  return <dl className="billing-metrics grid grid-cols-2 gap-4 sm:grid-cols-3 xl:grid-cols-4">
    {values.map(([label, value]) => <div className="metric-cell" key={label}>
      <dt className="text-sm text-text-secondary">{label}</dt><dd>{value}</dd>
    </div>)}
  </dl>;
}

export default function PlatformBillingPage({ usageOnly = false }: { usageOnly?: boolean }) {
  const { platform_admin, user_id } = useWorkspaceContext();
  const [search, setSearch] = useSearchParams();
  const [unpricedOnly, setUnpricedOnly] = useState(false);
  const [provider, setProvider] = useState('sarvam');
  const [rateUnit, setRateUnit] = useState('input_tokens');
  const basis = rateBasis[rateUnit] ?? { label: '1 million tokens', units: 1_000_000 };
  const organization = search.get('organization') ?? '';
  const organizationId = accountIdPattern.test(organization) ? organization : '';
  const currentPeriod = currentBillingMonth();
  const selectedPeriod = search.get('period') ?? '';
  const period = /^\d{4}-(0[1-9]|1[0-2])$/.test(selectedPeriod) && !selectedPeriod.startsWith('0000') ? selectedPeriod : currentPeriod;
  const requestedOffset = Number(search.get('offset'));
  const offset = Number.isSafeInteger(requestedOffset) && requestedOffset > 0 ? requestedOffset : 0;
  const client = useQueryClient();
  const usageKey = ['platform-provider-usage', user_id, organizationId];
  const portfolioKey = ['platform-billing-portfolio', user_id];
  const portfolio = useQuery({
    queryKey: [...portfolioKey, period, offset], enabled: platform_admin && !usageOnly && !organizationId,
    queryFn: async ({ signal }) => (await api.get<Portfolio>('/platform/billing/portfolio', {
      signal, params: { period, offset },
    })).data,
  });
  const orgs = useQuery({
    queryKey: ['platform-organizations', user_id], enabled: platform_admin,
    queryFn: async ({ signal }) => (await api.get<Organization[]>('/platform/organizations', {
      signal, params: { include_deleted: true },
    })).data,
  });
  const usage = useQuery({
    queryKey: [...usageKey, 'receipts', period, unpricedOnly], enabled: Boolean(platform_admin && usageOnly && organizationId),
    queryFn: async ({ signal }) => (await api.get<Usage[]>(`/platform/billing/organizations/${organizationId}/usage`, {
      signal, params: { period, unpriced_only: unpricedOnly || undefined },
    })).data,
  });
  const policy = useQuery({
    queryKey: [...usageKey, 'policy'], enabled: Boolean(platform_admin && organizationId && !usageOnly),
    queryFn: async ({ signal }) => (await api.get<Policy | null>(`/platform/billing/organizations/${organizationId}/policy`, { signal })).data,
  });
  const summary = useQuery({
    queryKey: [...usageKey, 'summary', period], enabled: Boolean(platform_admin && organizationId),
    queryFn: async ({ signal }) => (await api.get<Summary>(`/platform/billing/organizations/${organizationId}/summary`, {
      signal, params: { period },
    })).data,
  });
  const action = useMutation({
    mutationFn: ({ path, method, data }: { path: string; label: string; method?: 'post' | 'patch' | 'put'; data?: unknown }) => api.request({
      url: '/platform/billing' + path, method: method ?? 'post', data,
    }),
    onSuccess: async () => {
      await client.invalidateQueries({queryKey: ['platform-provider-usage', user_id]});
      await client.invalidateQueries({queryKey: portfolioKey});
    },
  });

  if (!platform_admin) return <h1 className="editorial text-4xl">Platform access required</h1>;

  const selectedOrg = orgs.data?.find((org) => org.id === organizationId);
  const alternate = new URLSearchParams(search);
  alternate.delete('offset');
  const alternatePath = usageOnly ? '/platform/billing' : '/platform/usage';
  const summaryData = summary.data;
  const portfolioData = portfolio.data;
  const receipts = usage.data ?? [];

  function updateFilters(updates: Record<string, string>) {
    setSearch((previous) => {
      const next = new URLSearchParams(previous);
      for (const [key, value] of Object.entries(updates)) {
        if (value) next.set(key, value);
        else next.delete(key);
      }
      return next;
    }, { replace: true });
  }

  return <div className="swiss-page workspace-tool">
    <header className="flex flex-wrap items-end justify-between gap-4">
      <div>
        <h1 className="editorial">{usageOnly ? 'Provider usage' : 'Billing'}</h1>
        <p className="mt-2 text-sm text-text-secondary">{usageOnly
          ? 'Review provider costs, receipts, and rates.'
          : 'Review monthly revenue, invoices, and organization billing policies.'}</p>
      </div>
      <div className="flex flex-wrap gap-2">
        <Link className="secondary-action" to={`${alternatePath}?${alternate.toString()}`}>{usageOnly ? 'Open billing' : 'Open provider usage'}</Link>
        {!usageOnly && <Link className="secondary-action" to="/platform/plans">Plans and pricing</Link>}
      </div>
    </header>
    <section className="card grid gap-4 p-5 sm:grid-cols-[minmax(0,1fr)_minmax(0,2fr)]" aria-label="Report filters">
      <label className="text-sm font-medium">{usageOnly ? 'Usage month' : 'Billing month'}
        <input className={fieldClass} type="month" value={period} onChange={(event) => updateFilters({ period: event.target.value, offset: '' })} />
      </label>
      <label className="text-sm font-medium">Organization
        <select className={fieldClass} value={organizationId} onChange={(event) => updateFilters({ organization: event.target.value })} disabled={orgs.isPending}>
          <option value="">{usageOnly ? 'Choose an organization' : 'Portfolio overview'}</option>
          {orgs.data?.map((org) => <option key={org.id} value={org.id}>{org.name}{org.deleted_at ? ' (deleted)' : ''}</option>)}
        </select>
      </label>
      {orgs.error && <div className="sm:col-span-2"><ActionError error={orgs.error} /></div>}
    </section>
    {action.error && <ActionError error={action.error} />}
    {action.isSuccess && <p role="status" className="text-sm">{action.variables?.label}</p>}

    {!usageOnly && !organizationId && <section className="space-y-5" aria-labelledby="billing-portfolio">
      <h2 id="billing-portfolio" className="text-xl font-semibold">Monthly portfolio</h2>
      <ActionError error={portfolio.error} />
      {portfolio.isPending && <p role="status">Loading portfolio…</p>}
      {portfolioData && <>
        <BillingMetrics values={[
          ['Organizations added', portfolioData.organizations_created.toLocaleString()],
          ['Organizations with interviews', portfolioData.monthly_active_organizations.toLocaleString()],
          ['Students added', portfolioData.students_added.toLocaleString()],
          ['Student records', portfolioData.student_records.toLocaleString()],
          ['Interviews', portfolioData.interviews.toLocaleString()],
          ['Completed', portfolioData.completed.toLocaleString()],
        ]} />
        {portfolioData.items.length ? <div className="table-region rounded border border-border" role="region" aria-label="Organization financials" tabIndex={0}>
          <table className="data-table min-w-[34rem] text-sm">
            <thead><tr>
              {['Organization', 'Estimated sales', 'Provider cost', 'Overhead', 'Estimated margin'].map((label) => <th scope="col" key={label}>{label}</th>)}
            </tr></thead>
            <tbody>{portfolioData.items.map((item) => <tr key={item.organization_id}>
              <th scope="row"><button type="button" className="text-link min-h-11 text-left" onClick={() => updateFilters({ organization: item.organization_id })}>{item.name}</button></th>
              <td>{inr(item.estimated_sales_paise)}</td>
              <td>{cost(item.provider_cost_nanorupees)}</td>
              <td>{item.overhead_paise === null ? 'Unrecorded' : inr(item.overhead_paise)}</td>
              <td>{item.estimated_margin_nanorupees === null ? 'Pending' : cost(item.estimated_margin_nanorupees)}</td>
            </tr>)}</tbody>
          </table>
        </div> : <p className="text-text-secondary">No organizations for this month.</p>}
        {(offset > 0 || portfolioData.next_offset !== null) && <div className="flex flex-wrap gap-3">
          <button type="button" className="secondary-action" disabled={offset === 0} onClick={() => updateFilters({ offset: String(Math.max(0, offset - 20)) })}>Previous organizations</button>
          <button type="button" className="secondary-action" disabled={portfolioData.next_offset === null} onClick={() => updateFilters({ offset: String(portfolioData.next_offset) })}>Next organizations</button>
        </div>}
      </>}
    </section>}

    {usageOnly && !organizationId && <p className="text-text-secondary">Choose an organization to see its monthly costs and receipts.</p>}

    {organizationId && <section className="space-y-5" aria-labelledby="organization-billing-summary">
      <div>
        <h2 id="organization-billing-summary" className="text-xl font-semibold">{usageOnly ? 'Monthly provider costs' : 'Monthly reconciliation'}</h2>
        {selectedOrg && <p className="text-sm text-text-secondary">{selectedOrg.name}</p>}
      </div>
      <ActionError error={summary.error} />
      {summary.isPending && <p role="status">Loading monthly summary…</p>}
      {summaryData && (usageOnly ? <>
        <BillingMetrics values={[
          ['Recorded provider cost', cost(summaryData.provider_cost_nanorupees)],
          ['Requests awaiting pricing', summaryData.unpriced_requests.toLocaleString()],
          ['Settled interviews without receipts', summaryData.attempts_without_receipts.toLocaleString()],
        ]} />
        {Object.keys(summaryData.provider_cost_by_model ?? {}).length > 0 && <section className="section-rule" aria-labelledby="cost-by-model">
          <h3 id="cost-by-model" className="mb-3 font-semibold">Cost by model</h3>
          <div className="table-region" tabIndex={0} role="region" aria-labelledby="cost-by-model">
            <table className="data-table text-sm">
              <thead><tr><th scope="col">Model</th><th scope="col">Recorded cost</th><th scope="col">Awaiting pricing</th></tr></thead>
              <tbody>{Object.entries(summaryData.provider_cost_by_model).sort(([a], [b]) => a.localeCompare(b)).map(([model, totals]) => (
                <tr key={model}>
                  <th className="font-normal" scope="row">{model}</th><td>{cost(totals.cost_nanorupees)}</td>
                  <td>{totals.unpriced_requests.toLocaleString()}</td>
                </tr>
              ))}</tbody>
            </table>
          </div>
        </section>}
        {Object.entries(summaryData.provider_cost_by_operation_nanorupees).length > 0 && <div className="section-rule">
          <h3 className="font-semibold">Cost by operation</h3>
          <dl className="grid gap-3 pt-3 sm:grid-cols-2 lg:grid-cols-3">
            {Object.entries(summaryData.provider_cost_by_operation_nanorupees).map(([operation, amount]) => (
              <div className="flex flex-wrap justify-between gap-2 border-b border-border pb-2 text-sm" key={operation}>
                <dt className="capitalize">{operation.replaceAll('_', ' ')}</dt><dd className="tabular-nums">{cost(amount)}</dd>
              </div>
            ))}
          </dl>
        </div>}
      </> : <>
        <BillingMetrics values={[
          ['Net collected', inr(summaryData.net_collected_paise)],
          ['Invoiced', inr(summaryData.invoiced_paise)],
          ['Paid toward invoices', inr(summaryData.invoice_paid_paise)],
          ['Estimated margin', summaryData.estimated_margin_nanorupees === null ? 'Pending' : cost(summaryData.estimated_margin_nanorupees)],
        ]} />
        <details className="section-rule">
          <summary className="min-h-11 py-2 font-semibold">Reconciliation breakdown</summary>
          <BillingMetrics values={[
            ['Payments captured', inr(summaryData.captured_paise)], ['Refunded', inr(summaryData.refunded_paise)],
            ['Net collections less provider cost', cost(summaryData.cash_less_provider_cost_nanorupees)],
            ['Estimated sales', inr(summaryData.estimated_sales_paise)], ['Pay-as-you-go charges', inr(summaryData.payg_accrued_paise)],
            ['Subscription credits', inr(summaryData.subscription_allocated_paise)], ['Recharges', inr(summaryData.recharge_allocated_paise)],
            ['Reserved attempts', summaryData.reserved_attempts.toLocaleString()], ['Attempts needing review', summaryData.attempts_needing_review.toLocaleString()],
            ...(summaryData.payg_markup_and_fees_nanorupees !== null ? [['PAYG markup and fees', cost(summaryData.payg_markup_and_fees_nanorupees)] as const] : []),
            ...(summaryData.cost_per_settled_interview_nanorupees !== null ? [['Cost per settled interview incl. overhead', cost(summaryData.cost_per_settled_interview_nanorupees)] as const] : []),
          ]} />
        </details>
        <form className="flex flex-wrap items-end gap-3 border-t border-border pt-4" key={`${organizationId}:${summaryData.period}`} onSubmit={(event) => {
            event.preventDefault();
            const amount = Number(new FormData(event.currentTarget).get('overhead'));
            action.mutate({
              path: `/organizations/${organizationId}/summary/${summaryData.period}/overhead`,
              method: 'put', label: 'Monthly overhead saved.', data: { overhead_paise: Math.round(amount * 100) },
            });
          }}>
            <label>Allocated overhead in INR<input className={fieldClass} name="overhead" type="number" required min={0}
              step="0.01" defaultValue={summaryData.overhead_paise === null ? '' : summaryData.overhead_paise / 100} /></label>
            <button className={buttonClass} disabled={action.isPending}>Save monthly overhead</button>
          </form>
        {period < currentPeriod && <button className="secondary-action" disabled={action.isPending} type="button"
          onClick={() => action.mutate({ path: `/organizations/${organizationId}/invoices/${period}`, label: 'Billing month closed.' })}>Close selected month</button>}
      </>)}
    </section>}

    {usageOnly && organizationId && <section className="card space-y-4 p-5" aria-labelledby="provider-receipts">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <h2 id="provider-receipts" className="text-xl font-semibold">Provider receipts</h2>
        <label className="inline-flex min-h-11 items-center gap-2 text-sm">
          <input type="checkbox" checked={unpricedOnly} onChange={(event) => setUnpricedOnly(event.target.checked)} /> Awaiting pricing only
        </label>
      </div>
      <ActionError error={usage.error} />
      {usage.isPending && <p role="status">Loading provider receipts…</p>}
      {usage.isSuccess && receipts.length === 0 && <p className="text-sm text-text-secondary">{unpricedOnly ? 'No receipts awaiting pricing this month.' : 'No receipts for this month.'}</p>}
      {receipts.length === 200 && <p className="text-sm text-text-secondary">Showing the latest 200 receipts in this month.</p>}
      <ul className="divide-y divide-border">
        {receipts.map((row) => <li key={row.id} className="space-y-3 py-4">
          <div className="grid gap-3 sm:grid-cols-[minmax(0,1.5fr)_minmax(0,1fr)_auto]">
            <div>
              <p className="font-semibold">{row.model}</p>
              <p className="text-sm capitalize text-text-secondary">{row.operation?.replaceAll('_', ' ')}{row.operation ? ' · ' : ''}{row.outcome.replaceAll('_', ' ')}</p>
            </div>
            {row.created_at && <time className="text-sm text-text-secondary" dateTime={row.created_at}>{receiptDate.format(new Date(row.created_at))}</time>}
            <p className="text-sm font-medium tabular-nums">{row.cost_nanorupees === null ? 'Awaiting pricing' : cost(row.cost_nanorupees)}</p>
          </div>
          {Object.keys(row.quantities).length > 0 && <dl className="flex flex-wrap gap-x-4 gap-y-1 text-sm text-text-secondary">
            {Object.entries(row.quantities).map(([unit, count]) => <div className="flex gap-2" key={unit}><dt>{unit.replaceAll('_', ' ')}</dt><dd>{count.toLocaleString()}</dd></div>)}
          </dl>}
          {row.cost_nanorupees === null && <form className="flex flex-wrap items-end gap-3" onSubmit={(event) => {
            event.preventDefault();
            const data = new FormData(event.currentTarget);
            action.mutate({ path: `/organizations/${organizationId}/usage/${row.id}/reconcile`, label: 'Provider cost recorded.',
              data: { cost_nanorupees: Math.round(Number(data.get('cost')) * 1_000_000_000) } });
          }}>
            <label className="text-sm font-medium">Confirmed cost in INR<input className={fieldClass} type="number" name="cost" min={0} step="0.000000001" required /></label>
            <button className="secondary-action" disabled={action.isPending}>Record cost</button>
          </form>}
        </li>)}
      </ul>
    </section>}

    {usageOnly ? <details className="card p-5">
      <summary className="min-h-11 py-2 font-semibold">Provider rate settings</summary>
      <p className="text-sm text-text-secondary">
        Enter your INR rate for Inworld or override a published Sarvam rate.
        <a className="text-link ml-1" href="https://docs.sarvam.ai/api/getting-started/pricing">Sarvam pricing</a>
        <a className="text-link ml-1" href="https://inworld.ai/pricing">Inworld pricing</a>
      </p>
      <form className="mt-3 grid gap-4 sm:grid-cols-2" onSubmit={(event) => {
        event.preventDefault();
        const data = new FormData(event.currentTarget);
        const effective = String(data.get('effective'));
        action.mutate({path: '/provider-rates', label: 'Provider rate saved.', data: {
          provider, model: data.get('model'), unit: rateUnit,
          price_microrupees: Math.round(Number(data.get('price')) * 1_000_000_000_000 / basis.units),
          effective_at: new Date(effective).toISOString(),
        }});
      }}>
        <label>Provider<select className={fieldClass} value={provider} onChange={(event) => {
          setProvider(event.target.value);
          setRateUnit(event.target.value === 'inworld' ? 'tts_characters' : 'input_tokens');
        }}>
          <option value="sarvam">Sarvam</option><option value="inworld">Inworld</option>
        </select></label>
        <label>Model ID<input key={provider} className={fieldClass} name="model" required
          defaultValue={provider === 'inworld' ? 'inworld-tts-2-flash' : ''} /></label>
        <label>Usage unit<select className={fieldClass} value={rateUnit} disabled={provider === 'inworld'} onChange={(event) => setRateUnit(event.target.value)}>
          <option value="input_tokens">Input tokens</option><option value="output_tokens">Output tokens</option>
          <option value="cached_input_tokens">Cached input tokens</option><option value="stt_seconds">Speech recognition seconds</option>
          <option value="tts_characters">Speech synthesis characters</option>
          <option value="embedding_tokens">Embedding tokens</option><option value="document_pages">Document pages</option>
        </select></label>
        <label>INR per {basis.label}<input key={rateUnit} className={fieldClass} type="number" min={0} step="0.000001" name="price" required /></label>
        <label>Effective local time<input className={fieldClass} type="datetime-local" name="effective" required /></label>
        <div><button className={buttonClass} disabled={action.isPending}>Save provider rate</button></div>
      </form>
    </details> : <>
      {organizationId && <details className="card p-5" key={organizationId}>
        <summary className="min-h-11 py-2 font-semibold">Organization billing policy</summary>
        <ActionError error={policy.error} />
        {policy.isPending && <p role="status">Loading organization policy…</p>}
        {policy.isSuccess && <form className="mt-3 grid gap-4 sm:grid-cols-2" onSubmit={(event) => {
          event.preventDefault();
          const data = new FormData(event.currentTarget);
          action.mutate({path: `/organizations/${organizationId}/policy`, label: 'Billing policy saved.', method: 'put', data: {
            mode: data.get('mode'), monthly_limit_paise: Math.round(Number(data.get('limit')) * 100),
            hold_paise: Math.round(Number(data.get('hold')) * 100), markup_bps: Math.round(Number(data.get('markup')) * 100),
            fee_paise: Math.round(Number(data.get('fee')) * 100), credit_order: data.get('credit_order'),
            suspended: data.has('suspended'),
            overdue_grace_days: data.get('overdue') === '' ? null : Number(data.get('overdue')),
          }});
        }}>
          <fieldset className="contents" key={`${organizationId}:${JSON.stringify(policy.data)}`}>
            <label>Billing mode<select className={fieldClass} name="mode" defaultValue={policy.data?.mode ?? 'credits'}><option value="credits">Interview credits</option><option value="payg">Pay as you go</option></select></label>
            <label>Monthly PAYG limit in INR<input className={fieldClass} name="limit" type="number" min={0} step="0.01" defaultValue={(policy.data?.monthly_limit_paise ?? 0) / 100} /></label>
            <label>Reservation per PAYG interview in INR<input className={fieldClass} name="hold" type="number" min={0} step="0.01" defaultValue={(policy.data?.hold_paise ?? 0) / 100} /></label>
            <label>Provider cost markup %<input className={fieldClass} name="markup" type="number" min={0} step="0.01" defaultValue={(policy.data?.markup_bps ?? 0) / 100} /></label>
            <label>Fixed PAYG fee in INR<input className={fieldClass} name="fee" type="number" min={0} step="0.01" defaultValue={(policy.data?.fee_paise ?? 0) / 100} /></label>
            <label>Days after invoice before pausing PAYG<input className={fieldClass} name="overdue" type="number" min={0} max={90} placeholder="Disabled" defaultValue={policy.data?.overdue_grace_days ?? ''} /></label>
            <label>Credit consumption order<select className={fieldClass} name="credit_order" defaultValue={policy.data?.credit_order ?? 'subscription_first'}><option value="subscription_first">Subscription first</option><option value="earliest_expiry">Earliest expiry first</option></select></label>
            <label className="flex gap-2"><input name="suspended" type="checkbox" defaultChecked={policy.data?.suspended} /> Suspend billing</label>
            <div><button className={buttonClass} disabled={action.isPending}>Save policy</button></div>
          </fieldset>
        </form>}
      </details>}
      <details className="card p-5">
        <summary className="min-h-11 py-2 font-semibold">Sync payment status from Razorpay</summary>
        <p className="text-sm text-text-secondary">Use an AiiN checkout ID to pull the latest payment and refund records from Razorpay.</p>
        <form className="mt-3 max-w-md space-y-3" onSubmit={(event) => {
          event.preventDefault();
          const id = encodeURIComponent(String(new FormData(event.currentTarget).get('checkout')).trim());
          action.mutate({path: `/checkouts/${id}/reconcile`, label: 'Payment reconciliation completed.'});
        }}>
          <label>Checkout ID<input className={fieldClass} name="checkout" required maxLength={36} /></label>
          <button className={buttonClass} disabled={action.isPending}>Sync payment and refunds</button>
        </form>
      </details>
    </>}
  </div>;
}
