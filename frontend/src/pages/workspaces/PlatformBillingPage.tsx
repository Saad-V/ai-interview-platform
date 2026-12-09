import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { Link } from 'react-router-dom';
import { useState } from 'react';
import api from '../../services/api';
import { buttonClass, fieldClass, useWorkspaceContext, type Organization } from '../../services/workspace';
import { ActionError } from './WorkspaceLayout';

type Offer = {id: string; name: string; months: number; credits: number; price_paise: number; active: boolean};
type Usage = {id: string; session_id: string | null; model: string; outcome: string; quantities: Record<string, number>; cost_nanorupees: number | null};
type Summary = {period: string; provider_cost_nanorupees: number; unpriced_requests: number; captured_paise: number; refunded_paise: number};

export default function PlatformBillingPage() {
  const { platform_admin, user_id } = useWorkspaceContext();
  const [organizationId, setOrganizationId] = useState('');
  const client = useQueryClient();
  const offersKey = ['platform-offers', user_id];
  const usageKey = ['platform-provider-usage', user_id, organizationId];
  const orgs = useQuery({
    queryKey: ['platform-organizations', user_id], enabled: platform_admin,
    queryFn: async ({ signal }) => (await api.get<Organization[]>('/platform/organizations', { signal })).data,
  });
  const offers = useQuery({
    queryKey: offersKey, enabled: platform_admin,
    queryFn: async ({ signal }) => (await api.get<Offer[]>('/platform/billing/offers', { signal })).data,
  });
  const usage = useQuery({
    queryKey: usageKey, enabled: Boolean(platform_admin && organizationId),
    queryFn: async ({ signal }) => (await api.get<Usage[]>(`/platform/billing/organizations/${organizationId}/usage`, { signal })).data,
  });
  const summary = useQuery({
    queryKey: [...usageKey, 'summary'], enabled: Boolean(platform_admin && organizationId),
    queryFn: async ({ signal }) => (await api.get<Summary>(`/platform/billing/organizations/${organizationId}/summary`, { signal })).data,
  });
  const action = useMutation({
    mutationFn: ({ path, method, data }: { path: string; method?: 'post' | 'patch' | 'put'; data?: unknown }) => api.request({
      url: '/platform/billing' + path, method: method ?? 'post', data,
    }),
    onSuccess: async () => {
      await client.invalidateQueries({queryKey: offersKey});
      await client.invalidateQueries({queryKey: usageKey});
    },
  });
  if (!platform_admin) return <h1 className="editorial text-4xl">Platform access required</h1>;
  return <div className="space-y-6">
    <Link className="text-link" to="/platform">← Platform administration</Link>
    <h1 className="editorial text-4xl">Commercial settings</h1>
    <ActionError error={offers.error ?? orgs.error ?? usage.error ?? summary.error ?? action.error} />
    {action.isSuccess && <p role="status">Saved.</p>}
    <section className="card space-y-3 p-5">
      <h2 className="text-xl font-semibold">Billing offers</h2>
      <ul className="divide-y divide-border">
        {offers.data?.map((offer) => <li key={offer.id} className="flex flex-wrap justify-between gap-3 py-3">
          <span>{offer.name} · {offer.credits} credits · ₹{(offer.price_paise / 100).toFixed(2)}</span>
          <button className="text-link" disabled={action.isPending} onClick={() => action.mutate({path: `/offers/${offer.id}?active=${!offer.active}`, method: 'patch'})}>{offer.active ? 'Deactivate' : 'Activate'}</button>
        </li>)}
      </ul>
      <form className="grid gap-3 sm:grid-cols-2" onSubmit={(event) => {
        event.preventDefault();
        const form = event.currentTarget;
        const data = new FormData(form);
        action.mutate({path: '/offers', data: {
          name: data.get('name'), months: Number(data.get('months')), credits: Number(data.get('credits')),
          price_paise: Math.round(Number(data.get('price')) * 100), validity_days: Number(data.get('validity')),
        }}, {onSuccess: () => form.reset()});
      }}>
        <label>Offer name<input className={fieldClass} required name="name" maxLength={120} /></label>
        <label>Term<select className={fieldClass} name="months"><option value="0">Recharge</option><option value="1">One month</option><option value="6">Six months</option><option value="12">Twelve months</option></select></label>
        <label>Interview credits<input className={fieldClass} type="number" min={1} name="credits" required /></label>
        <label>Price in INR<input className={fieldClass} type="number" min={1} step="0.01" name="price" required /></label>
        <label>Recharge expiry in days<input className={fieldClass} type="number" min={1} name="validity" defaultValue={365} required /></label>
        <div><button className={buttonClass} disabled={action.isPending}>Create offer</button></div>
      </form>
    </section>
    <form className="card grid gap-3 p-5 sm:grid-cols-2" onSubmit={(event) => {
      event.preventDefault();
      const data = new FormData(event.currentTarget);
      action.mutate({path: `/organizations/${organizationId}/policy`, method: 'put', data: {
        mode: data.get('mode'), monthly_limit_paise: Math.round(Number(data.get('limit')) * 100),
        hold_paise: Math.round(Number(data.get('hold')) * 100), markup_bps: Math.round(Number(data.get('markup')) * 100),
        fee_paise: Math.round(Number(data.get('fee')) * 100), credit_order: data.get('credit_order'),
        suspended: data.has('suspended'),
      }});
    }}>
      <h2 className="text-xl font-semibold sm:col-span-2">Organization billing policy</h2>
      <label>Organization<select className={fieldClass} required value={organizationId} onChange={(event) => setOrganizationId(event.target.value)}>
        <option value="">Select organization</option>{orgs.data?.map((org) => <option key={org.id} value={org.id}>{org.name}</option>)}
      </select></label>
      <label>Billing mode<select className={fieldClass} name="mode"><option value="credits">Interview credits</option><option value="payg">Pay as you go</option></select></label>
      <label>Monthly PAYG limit in INR<input className={fieldClass} name="limit" type="number" min={0} step="0.01" defaultValue={0} /></label>
      <label>Reservation per PAYG interview in INR<input className={fieldClass} name="hold" type="number" min={0} step="0.01" defaultValue={0} /></label>
      <label>Provider cost markup %<input className={fieldClass} name="markup" type="number" min={0} step="0.01" defaultValue={0} /></label>
      <label>Fixed PAYG fee in INR<input className={fieldClass} name="fee" type="number" min={0} step="0.01" defaultValue={0} /></label>
      <label>Credit consumption order<select className={fieldClass} name="credit_order"><option value="subscription_first">Subscription first</option><option value="earliest_expiry">Earliest expiry first</option></select></label>
      <label className="flex gap-2"><input name="suspended" type="checkbox" /> Suspend billing</label>
      <div><button className={buttonClass} disabled={action.isPending || !organizationId}>Save policy</button></div>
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
      <label>Meter<select className={fieldClass} name="unit"><option value="input_tokens">Input tokens</option><option value="output_tokens">Output tokens</option><option value="cached_input_tokens">Cached input tokens</option></select></label>
      <label>INR per million units<input className={fieldClass} type="number" min={0} step="0.000001" name="price" required /></label>
      <label>Effective local time<input className={fieldClass} type="datetime-local" name="effective" required /></label>
      <div><button className={buttonClass} disabled={action.isPending}>Save provider rate</button></div>
    </form>
    {organizationId && <section className="card space-y-3 p-5">
      <h2 className="text-xl font-semibold">Provider receipts for selected organization</h2>
      {summary.data && <div className="space-y-1 text-sm">
        <p>{summary.data.period} · Captured ₹{(summary.data.captured_paise / 100).toFixed(2)} · Refunded ₹{(summary.data.refunded_paise / 100).toFixed(2)}</p>
        <p>Observed provider cost ₹{(summary.data.provider_cost_nanorupees / 1_000_000_000).toFixed(4)} · {summary.data.unpriced_requests} requests awaiting pricing</p>
      </div>}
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
      <form className="flex flex-wrap items-end gap-3" onSubmit={(event) => {
        event.preventDefault();
        action.mutate({path: `/organizations/${organizationId}/invoices/${new FormData(event.currentTarget).get('period')}`});
      }}>
        <label>Closed billing month<input className={fieldClass} name="period" type="month" required /></label>
        <button className={buttonClass} disabled={action.isPending}>Close invoice</button>
      </form>
    </section>}
    <form className="card space-y-3 p-5" onSubmit={(event) => {
      event.preventDefault();
      const id = encodeURIComponent(String(new FormData(event.currentTarget).get('checkout')).trim());
      action.mutate({path: `/checkouts/${id}/reconcile`});
    }}>
      <h2 className="text-xl font-semibold">Payment reconciliation</h2>
      <label>Checkout ID<input className={fieldClass} name="checkout" required /></label>
      <button className={buttonClass} disabled={action.isPending}>Check with Razorpay</button>
    </form>
  </div>;
}
