import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { Link, useParams } from 'react-router-dom';
import { useState } from 'react';
import api from '../../services/api';
import { buttonClass, downloadDocument, useWorkspaceContext } from '../../services/workspace';
import { ActionError } from './WorkspaceLayout';

type Offer = {id: string; name: string; months: number; credits: number; price_paise: number};
type Invoice = {id: string; period: string; amount_paise: number; paid_paise: number; billable_interviews: number | null; credits_consumed: number | null};
type Checkout = {id: string; amount_paise: number; provider_order_id: string | null; public_key: string | null; status: string};
type Dashboard = {
  period: string; mode: string | null; credits_available: number; credits_consumed: number; limit_warning: boolean;
  accrued_paise: number; reserved_paise: number; spending_limit_paise: number; suspended: boolean;
  provider_units: Record<string, number>; billable_interviews: number; unsettled_interviews: number;
  campaign_attempts: number; completed_campaign_attempts: number;
  offers: Offer[]; invoices: Invoice[]; checkouts: Checkout[];
};
type CheckoutOptions = {
  key: string; order_id: string; amount: number; currency: string; name: string;
  handler: () => void; modal: { ondismiss: () => void };
};
type CheckoutWindow = Window & {Razorpay?: new (options: CheckoutOptions) => {open(): void}};

const money = (paise: number) => new Intl.NumberFormat('en-IN', {style: 'currency', currency: 'INR'}).format(paise / 100);
let checkoutScript: Promise<void> | undefined;

function loadCheckout() {
  checkoutScript ??= new Promise<void>((resolve, reject) => {
    const script = document.createElement('script');
    script.src = 'https://checkout.razorpay.com/v1/checkout.js';
    script.onload = () => resolve();
    script.onerror = () => {
      checkoutScript = undefined;
      script.remove();
      reject(new Error('Checkout could not be loaded.'));
    };
    document.head.appendChild(script);
  });
  return checkoutScript;
}

export default function BillingPage() {
  const { slug } = useParams();
  const { organizations, user_id } = useWorkspaceContext();
  const org = organizations.find((entry) => entry.slug === slug && ['owner', 'administrator'].includes(entry.role));
  const endpoint = `/organizations/${org?.id}/billing`;
  const queryKey = ['organization-billing', user_id, org?.id];
  const queryClient = useQueryClient();
  const [notice, setNotice] = useState('');
  const dashboard = useQuery({
    queryKey, enabled: !!org,
    queryFn: async ({ signal }) => (await api.get<Dashboard>(endpoint, { signal })).data,
  });
  const purchase = useMutation({
    mutationFn: async (value: {offer_id?: string; invoice_id?: string; checkout?: Checkout}) => {
      const checkout = value.checkout ?? (await api.post<Checkout>(`${endpoint}/checkouts`, {
        request_id: crypto.randomUUID(), offer_id: value.offer_id, invoice_id: value.invoice_id,
      })).data;
      if (!checkout.provider_order_id || !checkout.public_key) {
        setNotice('The payment order is awaiting verification. Refresh billing before retrying.');
        return;
      }
      await loadCheckout();
      const Gateway = (window as CheckoutWindow).Razorpay;
      if (!Gateway) throw new Error('Checkout could not be loaded.');
      new Gateway({
        key: checkout.public_key, order_id: checkout.provider_order_id, amount: checkout.amount_paise,
        currency: 'INR', name: 'AiiN', handler: () => {
          setNotice('Payment submitted. The balance updates after Razorpay confirms it.');
          void queryClient.invalidateQueries({queryKey});
        },
        modal: {ondismiss: () => { void queryClient.invalidateQueries({queryKey}); }},
      }).open();
    },
    onSettled: () => queryClient.invalidateQueries({queryKey}),
  });
  const exportFile = useMutation({
    mutationFn: (selection: { invoice: Invoice; format: 'csv' | 'pdf' } | { period: string }) => {
      if ('period' in selection) {
        return downloadDocument(`${endpoint}/usage.csv?period=${selection.period}`, `usage-${selection.period}.csv`);
      }
      const { invoice, format } = selection;
      return downloadDocument(`${endpoint}/invoices/${invoice.id}/${format}`, `aiin-${invoice.period}.${format}`);
    },
  });
  if (!org) return <h1 className="editorial text-4xl">Billing access required</h1>;
  const data = dashboard.data;
  return <div className="space-y-6">
    <Link className="text-link" to={`/organization/${org.slug}`}>← {org.name}</Link>
    <div className="flex flex-wrap items-center justify-between gap-3">
      <h1 className="editorial text-4xl">Billing and usage</h1>
      <button className="text-link" onClick={() => void dashboard.refetch()}>Refresh billing</button>
    </div>
    <ActionError error={dashboard.error ?? purchase.error ?? exportFile.error} />
    {notice && <p role="status">{notice}</p>}
    {data && <>
      <section className="card space-y-3 p-5">
        <h2 className="text-xl font-semibold">{data.period} usage</h2>
        <p>{data.suspended ? 'Billing suspended' : data.mode ? `Mode: ${data.mode === 'payg' ? 'Pay as you go' : 'Interview credits'}` : 'Billing setup pending'}</p>
        <dl className="grid grid-cols-2 gap-3 text-sm sm:grid-cols-4">
          <div><dt>Credits available</dt><dd>{data.credits_available}</dd></div>
          <div><dt>Credits consumed</dt><dd>{data.credits_consumed}</dd></div>
          <div><dt>Accrued usage</dt><dd>{money(data.accrued_paise)}</dd></div>
          <div><dt>Reserved spending</dt><dd>{money(data.reserved_paise)}</dd></div>
        </dl>
        {data.limit_warning && <p role="status">Accrued and reserved usage is approaching the monthly limit of {money(data.spending_limit_paise)}.</p>}
        <p className="text-sm">{data.billable_interviews} billable interviews · {data.unsettled_interviews} awaiting settlement</p>
        <p className="text-sm">{data.completed_campaign_attempts} of {data.campaign_attempts} campaign attempts completed</p>
        {Object.entries(data.provider_units).map(([unit, value]) => <p className="text-sm" key={unit}>{unit.replaceAll('_', ' ')} · {value.toLocaleString()}</p>)}
        <button className="text-link" onClick={() => exportFile.mutate({period: data.period})}>Download usage CSV</button>
      </section>
      <section className="card p-5">
        <h2 className="text-xl font-semibold">Credit packages</h2>
        <ul className="divide-y divide-border">
          {data.offers.map((offer) => <li key={offer.id} className="flex flex-wrap justify-between gap-3 py-3">
            <div>{offer.name}<p className="text-sm">{offer.credits} interviews · {offer.months ? `${offer.months} month term` : 'Recharge'} · {money(offer.price_paise)}</p></div>
            {org.role === 'owner' && <button className={buttonClass} disabled={purchase.isPending} onClick={() => purchase.mutate({offer_id: offer.id})}>Buy package</button>}
          </li>)}
          {data.offers.length === 0 && <li className="py-3">No packages available.</li>}
        </ul>
      </section>
      <section className="card p-5">
        <h2 className="text-xl font-semibold">Invoices</h2>
        <ul className="divide-y divide-border">
          {data.invoices.map((invoice) => <li key={invoice.id} className="flex flex-wrap justify-between gap-3 py-3">
            <div>
              <p>{invoice.period} · {money(invoice.amount_paise)} · {money(invoice.paid_paise)} paid</p>
              {invoice.billable_interviews !== null && <p className="text-sm">{invoice.billable_interviews} interviews · {invoice.credits_consumed} credits consumed</p>}
            </div>
            <div className="flex flex-wrap gap-3">
              <button className="text-link" onClick={() => exportFile.mutate({invoice, format: 'pdf'})}>PDF</button>
              <button className="text-link" onClick={() => exportFile.mutate({invoice, format: 'csv'})}>CSV</button>
              {org.role === 'owner' && invoice.amount_paise > invoice.paid_paise && <button className="text-link" disabled={purchase.isPending} onClick={() => purchase.mutate({invoice_id: invoice.id})}>Pay invoice</button>}
            </div>
          </li>)}
          {data.invoices.length === 0 && <li className="py-3">No closed billing periods yet.</li>}
        </ul>
      </section>
      <section className="card p-5">
        <h2 className="text-xl font-semibold">Payment history</h2>
        <ul className="divide-y divide-border">
          {data.checkouts.map((row) => <li key={row.id} className="flex flex-wrap justify-between gap-3 py-3">
            <p className="break-all">{money(row.amount_paise)} · {row.status.replaceAll('_', ' ')} · {row.id}</p>
            {org.role === 'owner' && ['pending', 'failed'].includes(row.status) && row.provider_order_id && <button className="text-link" disabled={purchase.isPending} onClick={() => purchase.mutate({checkout: row})}>Continue payment</button>}
          </li>)}
          {data.checkouts.length === 0 && <li className="py-3">No payments yet.</li>}
        </ul>
      </section>
    </>}
  </div>;
}
