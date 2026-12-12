import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { Link } from 'react-router-dom';
import { useState } from 'react';
import api from '../../services/api';
import { buttonClass, fieldClass, useWorkspaceContext, type Organization } from '../../services/workspace';
import { ActionError } from './WorkspaceLayout';

type Usage = {id: string; session_id: string | null; model: string; outcome: string; quantities: Record<string, number>; cost_nanorupees: number | null};
type Summary = {
  period: string; provider_cost_nanorupees: number; unpriced_requests: number; captured_paise: number; refunded_paise: number;
  net_collected_paise: number; cash_less_provider_cost_nanorupees: number; invoiced_paise: number;
  invoice_paid_paise: number; reserved_attempts: number; attempts_needing_review: number;
  settled_attempts: number; payg_accrued_paise: number; subscription_allocated_paise: number; recharge_allocated_paise: number;
  attempts_without_receipts: number;
  estimated_sales_paise: number; overhead_paise: number | null; estimated_margin_nanorupees: number | null;
  provider_cost_by_operation_nanorupees: Record<string, number>;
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
const inr = (paise: number) => `₹${(paise / 100).toFixed(2)}`;
const cost = (nanorupees: number) => `₹${(nanorupees / 1_000_000_000).toFixed(4)}`;

export default function PlatformBillingPage({ usageOnly = false }: { usageOnly?: boolean }) {
  const { platform_admin, user_id } = useWorkspaceContext();
  const [organizationId, setOrganizationId] = useState('');
  const [period, setPeriod] = useState('');
  const [offset, setOffset] = useState(0);
  const client = useQueryClient();
  const usageKey = ['platform-provider-usage', user_id, organizationId];
  const portfolioKey = ['platform-billing-portfolio', user_id];
  const portfolio = useQuery({
    queryKey: [...portfolioKey, period, offset], enabled: platform_admin && !usageOnly,
    queryFn: async ({ signal }) => (await api.get<Portfolio>('/platform/billing/portfolio', {
      signal, params: { period: period || undefined, offset },
    })).data,
  });
  const orgs = useQuery({
    queryKey: ['platform-organizations', user_id], enabled: platform_admin,
    queryFn: async ({ signal }) => (await api.get<Organization[]>('/platform/organizations', {
      signal, params: { include_deleted: true },
    })).data,
  });
  const usage = useQuery({
    queryKey: usageKey, enabled: Boolean(platform_admin && organizationId),
    queryFn: async ({ signal }) => (await api.get<Usage[]>(`/platform/billing/organizations/${organizationId}/usage`, { signal })).data,
  });
  const policy = useQuery({
    queryKey: [...usageKey, 'policy'], enabled: Boolean(platform_admin && organizationId && !usageOnly),
    queryFn: async ({ signal }) => (await api.get<Policy | null>(`/platform/billing/organizations/${organizationId}/policy`, { signal })).data,
  });
  const summary = useQuery({
    queryKey: [...usageKey, 'summary', period], enabled: Boolean(platform_admin && organizationId),
    queryFn: async ({ signal }) => (await api.get<Summary>(`/platform/billing/organizations/${organizationId}/summary`, {
      signal, params: { period: period || undefined },
    })).data,
  });
  const action = useMutation({
    mutationFn: ({ path, method, data }: { path: string; method?: 'post' | 'patch' | 'put'; data?: unknown }) => api.request({
      url: '/platform/billing' + path, method: method ?? 'post', data,
    }),
    onSuccess: async () => {
      await client.invalidateQueries({queryKey: usageKey});
      await client.invalidateQueries({queryKey: portfolioKey});
    },
  });
  if (!platform_admin) return <h1 className="editorial text-4xl">Platform access required</h1>;
  return <div className="space-y-6">
    <Link className="text-link" to="/platform">← Organizations</Link>
    <header className="flex flex-wrap items-center justify-between gap-3">
      <h1 className="editorial text-4xl">{usageOnly ? 'Provider usage' : 'Billing'}</h1>
      {!usageOnly && <Link className={buttonClass} to="/platform/plans">Manage plans and pricing</Link>}
    </header>
    <ActionError error={orgs.error ?? usage.error ?? policy.error ?? summary.error ?? portfolio.error ?? action.error} />
    <label className="block max-w-xs">Billing month<input className={fieldClass} type="month" value={period} onChange={(event) => {
      setPeriod(event.target.value);
      setOffset(0);
    }} /></label>
    {!usageOnly && <section className="card space-y-4 p-5">
      <h2 className="text-xl font-semibold">Monthly business overview{portfolio.data && ` · ${portfolio.data.period}`}</h2>
      {portfolio.isPending && <p role="status">Loading business overview…</p>}
      {portfolio.data && <>
        <dl className="grid grid-cols-2 gap-4 sm:grid-cols-3 xl:grid-cols-6">
          {Object.entries({
            'Organizations added': portfolio.data.organizations_created,
            'Organizations with interviews': portfolio.data.monthly_active_organizations,
            'Students added': portfolio.data.students_added,
            'Student records': portfolio.data.student_records,
            'Interviews': portfolio.data.interviews,
            'Completed': portfolio.data.completed,
          }).map(([label, value]) => <div key={label}><dt className="text-sm">{label}</dt><dd className="text-2xl font-semibold">{value}</dd></div>)}
        </dl>
        {portfolio.data.items.length ? <div className="table-region" role="region" aria-label="Monthly business overview" tabIndex={0}><table className="data-table min-w-[34rem] text-sm">
          <thead><tr className="border-b border-border">
            {['Organization', 'Estimated sales', 'Provider cost', 'Overhead', 'Estimated margin'].map((label) => <th className="p-2" key={label} scope="col">{label}</th>)}
          </tr></thead>
          <tbody>{portfolio.data.items.map((item) => <tr className="border-b border-border" key={item.organization_id}>
            <th className="p-2 font-medium" scope="row"><button className="text-link text-left" onClick={() => setOrganizationId(item.organization_id)}>{item.name}</button></th>
            <td className="p-2">{inr(item.estimated_sales_paise)}</td>
            <td className="p-2">{cost(item.provider_cost_nanorupees)}</td>
            <td className="p-2">{item.overhead_paise === null ? 'Unrecorded' : inr(item.overhead_paise)}</td>
            <td className="p-2">{item.estimated_margin_nanorupees === null ? 'Pending' : cost(item.estimated_margin_nanorupees)}</td>
          </tr>)}</tbody>
        </table></div> : <p>No organizations for this month.</p>}
        {(offset > 0 || portfolio.data.next_offset !== null) && <div className="flex gap-4">
          <button className="text-link" type="button" disabled={offset === 0} onClick={() => setOffset(Math.max(0, offset - 20))}>Previous organizations</button>
          <button className="text-link" type="button" disabled={portfolio.data.next_offset === null} onClick={() => setOffset(portfolio.data?.next_offset ?? offset)}>Next organizations</button>
        </div>}
      </>}
    </section>}

    {action.isSuccess && <p role="status">Saved.</p>}
    {!usageOnly && <>
    <form className="card grid gap-3 p-5 sm:grid-cols-2" onSubmit={(event) => {
      event.preventDefault();
      const data = new FormData(event.currentTarget);
      action.mutate({path: `/organizations/${organizationId}/policy`, method: 'put', data: {
        mode: data.get('mode'), monthly_limit_paise: Math.round(Number(data.get('limit')) * 100),
        hold_paise: Math.round(Number(data.get('hold')) * 100), markup_bps: Math.round(Number(data.get('markup')) * 100),
        fee_paise: Math.round(Number(data.get('fee')) * 100), credit_order: data.get('credit_order'),
        suspended: data.has('suspended'),
        overdue_grace_days: data.get('overdue') === '' ? null : Number(data.get('overdue')),
      }});
    }}>
      <h2 className="text-xl font-semibold sm:col-span-2">Organization billing policy</h2>
      <label>Organization<select className={fieldClass} required value={organizationId} onChange={(event) => setOrganizationId(event.target.value)}>
        <option value="">Select organization</option>{orgs.data?.map((org) => <option key={org.id} value={org.id}>
          {org.name}{org.deleted_at ? ' (deleted)' : ''}
        </option>)}
      </select></label>
      {organizationId && policy.isPending && <p role="status">Loading organization policy…</p>}
      {organizationId && policy.isSuccess && <fieldset className="contents" key={`${organizationId}:${JSON.stringify(policy.data)}`}>
        <label>Billing mode<select className={fieldClass} name="mode" defaultValue={policy.data?.mode ?? 'credits'}><option value="credits">Interview credits</option><option value="payg">Pay as you go</option></select></label>
        <label>Monthly PAYG limit in INR<input className={fieldClass} name="limit" type="number" min={0} step="0.01" defaultValue={(policy.data?.monthly_limit_paise ?? 0) / 100} /></label>
        <label>Reservation per PAYG interview in INR<input className={fieldClass} name="hold" type="number" min={0} step="0.01" defaultValue={(policy.data?.hold_paise ?? 0) / 100} /></label>
        <label>Provider cost markup %<input className={fieldClass} name="markup" type="number" min={0} step="0.01" defaultValue={(policy.data?.markup_bps ?? 0) / 100} /></label>
        <label>Fixed PAYG fee in INR<input className={fieldClass} name="fee" type="number" min={0} step="0.01" defaultValue={(policy.data?.fee_paise ?? 0) / 100} /></label>
        <label>Days after invoice before pausing PAYG<input className={fieldClass} name="overdue" type="number" min={0} max={90} placeholder="Disabled" defaultValue={policy.data?.overdue_grace_days ?? ''} /></label>
        <label>Credit consumption order<select className={fieldClass} name="credit_order" defaultValue={policy.data?.credit_order ?? 'subscription_first'}><option value="subscription_first">Subscription first</option><option value="earliest_expiry">Earliest expiry first</option></select></label>
        <label className="flex gap-2"><input name="suspended" type="checkbox" defaultChecked={policy.data?.suspended} /> Suspend billing</label>
        <div><button className={buttonClass} disabled={action.isPending}>Save policy</button></div>
      </fieldset>}
    </form>
    <form className="card grid gap-3 p-5 sm:grid-cols-2" onSubmit={(event) => {
      event.preventDefault();
      const data = new FormData(event.currentTarget);
      const effective = String(data.get('effective'));
      action.mutate({path: '/provider-rates', data: {
        model: data.get('model'), unit: data.get('unit'), price_microrupees: Math.round(Number(data.get('price')) * 1_000_000),
        effective_at: new Date(effective).toISOString(),
      }});
    }}>
      <h2 className="text-xl font-semibold sm:col-span-2">Provider rate version</h2>
      <label>Sarvam model ID<input className={fieldClass} name="model" required /></label>
      <label>Meter<select className={fieldClass} name="unit">
        <option value="input_tokens">Input tokens</option><option value="output_tokens">Output tokens</option>
        <option value="cached_input_tokens">Cached input tokens</option><option value="stt_seconds">Speech recognition seconds</option>
        <option value="tts_characters">Speech synthesis characters</option>
        <option value="embedding_tokens">Embedding tokens</option><option value="document_pages">Document pages</option>
      </select></label>
      <label>INR per million units<input className={fieldClass} type="number" min={0} step="0.000001" name="price" required /></label>
      <label>Effective local time<input className={fieldClass} type="datetime-local" name="effective" required /></label>
      <div><button className={buttonClass} disabled={action.isPending}>Save provider rate</button></div>
    </form>
    </>}
    {usageOnly && <label className="block max-w-md">Organization
      <select className={fieldClass} value={organizationId} onChange={(event) => setOrganizationId(event.target.value)}>
        <option value="">Select organization</option>
        {orgs.data?.map((org) => <option key={org.id} value={org.id}>{org.name}</option>)}
      </select>
    </label>}
    {organizationId && <section className="card space-y-3 p-5">
      <h2 className="text-xl font-semibold">Monthly reconciliation</h2>
      {summary.data && <div className="space-y-1 text-sm">
        <p>{summary.data.period} · Captured {inr(summary.data.captured_paise)} · Refunded {inr(summary.data.refunded_paise)} · Net collected {inr(summary.data.net_collected_paise)}</p>
        <p>Observed provider cost {cost(summary.data.provider_cost_nanorupees)} · {summary.data.unpriced_requests} requests awaiting pricing</p>
        <p>Net collections less recorded provider cost {inr(summary.data.cash_less_provider_cost_nanorupees / 10_000_000)}</p>
        <p>Invoiced {inr(summary.data.invoiced_paise)} · Paid toward month’s invoice {inr(summary.data.invoice_paid_paise)}</p>
        <p>{summary.data.reserved_attempts} reserved attempts · {summary.data.attempts_needing_review} need billing review</p>
        {summary.data.attempts_without_receipts > 0 && <p>{summary.data.attempts_without_receipts} settled attempts lack usage receipts</p>}
        <p>Estimated sales {inr(summary.data.estimated_sales_paise)} · PAYG {inr(summary.data.payg_accrued_paise)} · Subscription credits {inr(summary.data.subscription_allocated_paise)} · Recharges {inr(summary.data.recharge_allocated_paise)}</p>
        {summary.data.payg_markup_and_fees_nanorupees !== null && <p>PAYG markup and fees {cost(summary.data.payg_markup_and_fees_nanorupees)}</p>}
        <p>Allocated overhead {summary.data.overhead_paise === null ? 'unrecorded' : inr(summary.data.overhead_paise)} · Estimated margin {summary.data.estimated_margin_nanorupees === null ? 'pending reconciliation' : cost(summary.data.estimated_margin_nanorupees)}</p>
        {summary.data.cost_per_settled_interview_nanorupees !== null && <p>Average cost per settled interview including overhead {cost(summary.data.cost_per_settled_interview_nanorupees)}</p>}
        <ul>
          {Object.entries(summary.data.provider_cost_by_operation_nanorupees).map(([operation, amount]) => (
            <li key={operation}>{operation.replaceAll('_', ' ')} · {cost(amount)}</li>
          ))}
        </ul>
      </div>}
      {summary.data && <form className="flex flex-wrap items-end gap-3" key={`${organizationId}:${summary.data.period}`} onSubmit={(event) => {
        event.preventDefault();
        const amount = Number(new FormData(event.currentTarget).get('overhead'));
        action.mutate({
          path: `/organizations/${organizationId}/summary/${summary.data.period}/overhead`,
          method: 'put', data: { overhead_paise: Math.round(amount * 100) },
        });
      }}>
        <label>Allocated overhead in INR<input className={fieldClass} name="overhead" type="number" required min={0}
          step="0.01" defaultValue={summary.data.overhead_paise === null ? '' : summary.data.overhead_paise / 100} /></label>
        <button className={buttonClass} disabled={action.isPending}>Save monthly overhead</button>
      </form>}
      {period && <button className={buttonClass} disabled={action.isPending} type="button"
        onClick={() => action.mutate({ path: `/organizations/${organizationId}/invoices/${period}` })}>Close selected month</button>}
      <h3 className="font-medium">Latest provider receipts</h3>
      {usage.data?.length === 0 && <p>No usage receipts yet.</p>}
      <ul className="divide-y divide-border">
        {usage.data?.map((row) => <li className="py-3" key={row.id}>
          <p>{row.model} · {row.outcome} · {row.cost_nanorupees == null ? 'Needs pricing review' : `₹${(row.cost_nanorupees / 1_000_000_000).toFixed(6)}`}</p>
          <p className="break-all text-sm">{Object.entries(row.quantities).map(([unit, count]) => `${unit}: ${count}`).join(' · ')}</p>
          {row.cost_nanorupees == null && <form className="mt-2 flex flex-wrap items-end gap-2" onSubmit={(event) => {
            event.preventDefault();
            const data = new FormData(event.currentTarget);
            action.mutate({path: `/organizations/${organizationId}/usage/${row.id}/reconcile`, data: {
              cost_nanorupees: Math.round(Number(data.get('cost')) * 1_000_000_000),
            }});
          }}>
            <label>Confirmed cost in INR<input className={fieldClass} type="number" name="cost" min={0} step="0.000000001" required /></label>
            <button type="submit" className={buttonClass} disabled={action.isPending}>Record cost</button>
          </form>}
        </li>)}
      </ul>
    </section>}
    {!usageOnly && <form className="card space-y-3 p-5" onSubmit={(event) => {
      event.preventDefault();
      const id = encodeURIComponent(String(new FormData(event.currentTarget).get('checkout')).trim());
      action.mutate({path: `/checkouts/${id}/reconcile`});
    }}>
      <h2 className="text-xl font-semibold">Payment reconciliation</h2>
      <label>Checkout ID<input className={fieldClass} name="checkout" required maxLength={36} /></label>
      <button className={buttonClass} disabled={action.isPending}>Reconcile payment and refunds</button>
    </form>}
  </div>;
}
