import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { Link, useParams, useSearchParams } from 'react-router-dom';
import { useEffect, useState } from 'react';
import { Download, RefreshCw } from 'lucide-react';
import api from '../../services/api';
import { buttonClass, downloadDocument, fieldClass, useWorkspaceContext } from '../../services/workspace';
import { ActionError } from './WorkspaceLayout';

type Offer = {id: string; name: string; months: number; credits: number; price_paise: number};
type Invoice = {id: string; period: string; amount_paise: number; paid_paise: number; billable_interviews: number | null; credits_consumed: number | null};
type Checkout = {id: string; amount_paise: number; provider_order_id: string | null; public_key: string | null; status: string; expires_at: string};
type Subscription = {
  id: string; checkout_id: string; status: string; starts_at: string | null; expires_at: string | null;
  renewal_id: string | null; cancel_at_term_end: boolean; can_renew: boolean; renewal_price_paise: number | null;
  plan: {name: string; months: number; credits: number; price_paise: number};
};
type Dashboard = {
  period: string; mode: string | null; credits_available: number; credits_consumed: number; limit_warning: boolean;
  credits_held_for_rounds: number; credits_held_for_attempts: number;
  payment_test_mode: boolean;
  accrued_paise: number; reserved_paise: number; scheduled_reserved_paise: number; spending_limit_paise: number; suspended: boolean;
  provider_units: Record<string, number>; billable_interviews: number; unsettled_interviews: number;
  campaign_attempts: number; completed_campaign_attempts: number;
  offers: Offer[]; invoices: Invoice[]; checkouts: Checkout[];
  subscriptions: Subscription[]; payg_payment_overdue: boolean; limit_reached: boolean;
  statement: { closed: boolean; invoice_id: string | null; amount_payable_paise: number | null;
    credits: Record<string, { purchased: number; refunded: number; available: number }> };
};
type CheckoutOptions = {
  key: string; order_id: string; amount: number; currency: string; name: string;
  prefill?: { contact: string; email: string };
  timeout: number;
  handler: () => void; modal: { ondismiss: () => void };
};
type CheckoutWindow = Window & {Razorpay?: new (options: CheckoutOptions) => {open(): void}};

const money = (paise: number) => new Intl.NumberFormat('en-IN', {style: 'currency', currency: 'INR'}).format(paise / 100);
const sandboxContact = { contact: '+919000090000', email: 'checkout-test@example.com' };
const openPaymentStatuses = ['creating', 'pending', 'failed'];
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
  const [search, setSearch] = useSearchParams();
  const period = search.get('period') ?? undefined;
  const [notice, setNotice] = useState('');
  const dashboard = useQuery({
    queryKey: [...queryKey, period], enabled: !!org,
    queryFn: async ({ signal }) => (await api.get<Dashboard>(endpoint, { signal, params: { period } })).data,
    refetchInterval: (query) => query.state.data?.checkouts.some((row) => openPaymentStatuses.includes(row.status)) ? 7000 : false,
  });
  const billingMode = dashboard.data?.mode;
  useEffect(() => {
    if (org?.id && billingMode) {
      void queryClient.invalidateQueries({ queryKey: ['organization-onboarding', user_id, org.id] });
    }
  }, [billingMode, org?.id, queryClient, user_id]);
  const purchase = useMutation({
    mutationFn: async (value: {offer_id?: string; invoice_id?: string; renewal_of_id?: string; checkout?: Checkout}) => {
      const checkout = value.checkout ?? (await api.post<Checkout>(`${endpoint}/checkouts`, {
        request_id: crypto.randomUUID(), offer_id: value.offer_id, invoice_id: value.invoice_id, renewal_of_id: value.renewal_of_id,
      })).data;
      if (['paid', 'partially_refunded', 'refunded', 'payment_review'].includes(checkout.status)) {
        setNotice('The payment provider has already processed this checkout.');
        return;
      }
      if (checkout.status === 'expired' || Date.parse(checkout.expires_at) <= Date.now()) {
        setNotice('This checkout expired. Start a new payment when ready.');
        return;
      }
      if (!checkout.provider_order_id || !checkout.public_key) {
        setNotice('The payment order is awaiting verification. Refresh billing before retrying.');
        return;
      }
      await loadCheckout();
      const timeout = Math.floor((Date.parse(checkout.expires_at) - Date.now()) / 1000);
      if (!Number.isFinite(timeout) || timeout <= 0) {
        setNotice('This checkout expired. Start a new payment when ready.');
        return;
      }
      const Gateway = (window as CheckoutWindow).Razorpay;
      if (!Gateway) throw new Error('Checkout could not be loaded.');
      new Gateway({
        key: checkout.public_key, order_id: checkout.provider_order_id, amount: checkout.amount_paise, timeout,
        ...(checkout.public_key.startsWith('rzp_test_') ? { prefill: sandboxContact } : {}),
        currency: 'INR', name: 'AiiN', handler: () => {
          setNotice('Payment submitted. The balance updates after Razorpay confirms it.');
          void api.post(`${endpoint}/checkouts/${checkout.id}/refresh`).catch(() => undefined)
            .finally(() => void queryClient.invalidateQueries({queryKey}));
          void queryClient.invalidateQueries({queryKey});
        },
        modal: {ondismiss: () => { void queryClient.invalidateQueries({queryKey}); }},
      }).open();
    },
    onSettled: () => queryClient.invalidateQueries({queryKey}),
  });
  const refreshPayment = useMutation({
    mutationFn: (id: string) => api.post<Checkout>(`${endpoint}/checkouts/${id}/refresh`),
    onSuccess: async ({ data }) => {
      setNotice(data.status === 'paid' ? 'Payment confirmed.' : `Payment status is ${data.status}.`);
      await queryClient.invalidateQueries({queryKey});
    },
  });
  const renewal = useMutation({
    mutationFn: (term: Subscription) => api.patch(`${endpoint}/subscriptions/${term.id}`, {
      cancel_at_term_end: !term.cancel_at_term_end,
    }),
    onSuccess: () => queryClient.invalidateQueries({queryKey}),
  });
  const exportFile = useMutation({
    mutationFn: (selection: { invoice: Invoice; format: 'csv' | 'pdf' } | { period: string; report: 'statement' | 'usage' }) => {
      if ('period' in selection) {
        return downloadDocument(`${endpoint}/${selection.report}.csv?period=${selection.period}`, `${selection.report}-${selection.period}.csv`);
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
      <button className="secondary-action" onClick={() => void dashboard.refetch()} disabled={dashboard.isFetching}>
        <RefreshCw size={16} aria-hidden="true" /> Refresh billing
      </button>
    </div>
    <ActionError error={dashboard.error ?? purchase.error ?? refreshPayment.error ?? renewal.error ?? exportFile.error} />
    {notice && <p role="status">{notice}</p>}
    {data && <>
      {data.payment_test_mode && org.role === 'owner' && <section className="card space-y-1 p-4" aria-label="Test payments">
        <h2 className="font-semibold">Razorpay test payments</h2>
        <p className="text-sm">Use Netbanking and choose <strong>Success</strong> on the mock bank page. If Checkout asks for a mobile number, use <strong>90000 90000</strong> with India (+91) selected.</p>
      </section>}
      <section className="card space-y-3 p-5">
        <div className="flex flex-wrap items-end justify-between gap-3">
          <h2 className="text-xl font-semibold">{data.period} usage statement</h2>
          <label className="text-sm">Billing month<input type="month" className={fieldClass} value={data.period}
            onChange={(event) => setSearch(event.target.value ? {period: event.target.value} : {})} /></label>
        </div>
        <p>{data.suspended ? 'Billing suspended' : data.mode ? `Mode: ${data.mode === 'payg' ? 'Pay as you go' : 'Interview credits'}` : 'Buy a plan or recharge to activate interview billing.'}</p>
        <dl className="billing-metrics grid grid-cols-2 gap-4 text-sm sm:grid-cols-4">
          <div className="metric-cell"><dt>Credits available now</dt><dd>{data.credits_available}</dd></div>
          <div className="metric-cell"><dt>Credits used</dt><dd>{data.credits_consumed}</dd></div>
          <div className="metric-cell"><dt>Accrued usage</dt><dd>{money(data.accrued_paise)}</dd></div>
          <div className="metric-cell"><dt>Reserved spending</dt><dd>{money(data.reserved_paise)}</dd>
            {data.scheduled_reserved_paise > 0 && <dd className="text-sm text-text-secondary">
              {money(data.scheduled_reserved_paise)} held for scheduled rounds
            </dd>}
          </div>
        </dl>
        {data.credits_held_for_rounds + data.credits_held_for_attempts > 0 && <section className="rounded-lg border border-border p-3 text-sm">
          <h3 className="font-semibold">Credits on hold</h3>
          <p>{data.credits_held_for_rounds} for round slots · {data.credits_held_for_attempts} for unfinished attempts</p>
          <p className="text-text-secondary">Credits are used when an interview is completed. Unused round slots are released when the round closes.</p>
        </section>}
        {data.payg_payment_overdue && <p role="status">Pay the overdue invoice to resume PAYG interviews.</p>}
        {data.limit_reached ? <p role="status">The monthly spending limit is fully committed.</p> :
          data.limit_warning && <p role="status">Accrued and reserved usage is approaching the monthly limit of {money(data.spending_limit_paise)}.</p>}
        {data.statement.amount_payable_paise !== null && <p className="font-medium">Amount payable {money(data.statement.amount_payable_paise)}</p>}
        {Object.entries(data.statement.credits).map(([kind, credit]) => <p key={kind} className="text-sm">
          <span className="capitalize">{kind}</span> credits · {credit.purchased} purchased · {credit.refunded} refunded · {credit.available} available {data.statement.closed ? 'at closing' : 'this month'}
        </p>)}
        <p className="text-sm">{data.billable_interviews} billable interviews · {data.unsettled_interviews} awaiting settlement</p>
        <p className="text-sm">{data.completed_campaign_attempts} of {data.campaign_attempts} campaign attempts completed</p>
        {Object.entries(data.provider_units).map(([unit, value]) => <p className="text-sm" key={unit}>{unit.replaceAll('_', ' ')} · {value.toLocaleString()}</p>)}
        <div className="flex flex-wrap gap-4">
          <button className="secondary-action" onClick={() => exportFile.mutate({period: data.period, report: 'statement'})}><Download size={16} aria-hidden="true" /> Download statement CSV</button>
          <button className="secondary-action" onClick={() => exportFile.mutate({period: data.period, report: 'usage'})}><Download size={16} aria-hidden="true" /> Download detailed usage CSV</button>
        </div>
      </section>
      <div className="split-section">
        <section className="section-rule space-y-3">
          <h2 className="text-xl font-semibold">Subscription terms</h2>
          <p className="text-sm text-text-secondary">Prepaid plans renew when an owner pays for the next term. Credits expire with each term.</p>
          {data.subscriptions.length === 0 && <p className="text-sm">No subscription terms yet.</p>}
          <ul className="divide-y divide-border">{data.subscriptions.map((term) => <li key={term.id} className="flex flex-wrap justify-between gap-3 py-3">
            <div>
              <p className="font-medium">{term.plan.name} <span className="font-normal capitalize">· {term.status.replaceAll('_', ' ')}</span></p>
              <p className="text-sm">{term.plan.credits} credits · {money(term.plan.price_paise)}</p>
              {term.starts_at && term.expires_at && <p className="text-sm">{new Date(term.starts_at).toLocaleDateString('en-IN')} to {new Date(term.expires_at).toLocaleDateString('en-IN')}</p>}
              {term.renewal_id && <p className="text-sm">Renewal checkout exists.</p>}
              {term.cancel_at_term_end && <p className="text-sm">Renewal stopped at term end.</p>}
            </div>
            {org.role === 'owner' && <div className="flex flex-wrap items-center gap-3">
              {term.can_renew && <button className={buttonClass} disabled={purchase.isPending} onClick={() => purchase.mutate({renewal_of_id: term.id})}>
                Renew for {money(term.renewal_price_paise ?? term.plan.price_paise)}
              </button>}
              {!term.renewal_id && ['active', 'expired'].includes(term.status) && <button className="text-link text-sm" disabled={renewal.isPending}
                onClick={() => renewal.mutate(term)}>{term.cancel_at_term_end ? 'Allow renewal' : 'Stop renewal'}</button>}
            </div>}
          </li>)}</ul>
        </section>
        <section className="section-rule">
          <h2 className="text-xl font-semibold">Available plans and recharges</h2>
          <ul className="divide-y divide-border">
            {data.offers.map((offer) => <li key={offer.id} className="flex flex-wrap justify-between gap-3 py-3">
              <div>{offer.name}<p className="text-sm">{offer.credits} interview credits · {offer.months === 1 ? 'Monthly subscription' : offer.months ? `${offer.months}-month subscription` : 'Credit recharge'} · {money(offer.price_paise)}</p></div>
              {org.role === 'owner' && <button className={buttonClass} disabled={purchase.isPending} onClick={() => purchase.mutate({offer_id: offer.id})}>{offer.months ? 'Buy plan' : 'Buy recharge'}</button>}
            </li>)}
            {data.offers.length === 0 && <li className="py-3">No packages available.</li>}
          </ul>
        </section>
      </div>
      <section className="section-rule">
        <h2 className="text-xl font-semibold">Monthly statements and invoices</h2>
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
        <p className="text-sm text-text-secondary">Unfinished checkouts expire after 15 minutes.</p>
        <ul className="divide-y divide-border">
          {data.checkouts.map((row) => <li key={row.id} className="flex flex-wrap justify-between gap-3 py-3">
            <p className="break-all">{money(row.amount_paise)} · {row.status.replaceAll('_', ' ')} · {row.id}</p>
            {org.role === 'owner' && (openPaymentStatuses.includes(row.status) || (row.status === 'expired' && row.provider_order_id)) && <div className="flex flex-wrap gap-3">
              {row.public_key && <button className="text-link" disabled={purchase.isPending} onClick={() => purchase.mutate({checkout: row})}>Continue payment</button>}
              <button className="text-link" disabled={refreshPayment.isPending} onClick={() => refreshPayment.mutate(row.id)}>Check payment</button>
            </div>}
          </li>)}
          {data.checkouts.length === 0 && <li className="py-3">No payments yet.</li>}
        </ul>
      </section>
    </>}
  </div>;
}
