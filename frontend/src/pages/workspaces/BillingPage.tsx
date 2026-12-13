import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { Link, useParams, useSearchParams } from 'react-router-dom';
import { useEffect, useState } from 'react';
import { Download, RefreshCw } from 'lucide-react';
import api from '../../services/api';
import { buttonClass, downloadDocument, fieldClass, useWorkspaceContext } from '../../services/workspace';
import { ActionError } from './WorkspaceLayout';

type Offer = {id: string; name: string; months: number; credits: number; price_paise: number};
type Invoice = {id: string; period: string; amount_paise: number; paid_paise: number; billable_interviews: number | null; credits_consumed: number | null};
type Checkout = {id: string; amount_paise: number; provider_order_id: string | null; public_key: string | null; status: string; expires_at: string; created_at?: string};
type Subscription = {
  id: string; checkout_id: string; status: string; starts_at: string | null; expires_at: string | null;
  renewal_id: string | null; cancel_at_term_end: boolean; can_renew: boolean; renewal_price_paise: number | null;
  plan: {name: string; months: number; credits: number; price_paise: number};
};
type Dashboard = {
  period: string; mode: string | null; credits_available: number; credits_consumed: number; limit_warning: boolean;
  credits_held_for_rounds: number; credits_held_for_attempts: number;
  payment_test_mode: boolean;
  accrued_paise: number; reserved_paise: number; spending_limit_paise: number; suspended: boolean;
  billable_interviews: number;
  offers: Offer[]; invoices: Invoice[]; checkouts: Checkout[];
  subscriptions: Subscription[]; payg_payment_overdue: boolean; limit_reached: boolean;
  statement: {amount_payable_paise: number | null};
};
type CheckoutOptions = {
  key: string; order_id: string; amount: number; currency: string; name: string;
  prefill?: { contact: string; email: string };
  timeout: number;
  handler: () => void; modal: { ondismiss: () => void };
};
type CheckoutWindow = Window & {Razorpay?: new (options: CheckoutOptions) => {open(): void}};

const money = (paise: number) => new Intl.NumberFormat('en-IN', {style: 'currency', currency: 'INR'}).format(paise / 100);
const billingDate = new Intl.DateTimeFormat('en-IN', {day: 'numeric', month: 'short', year: 'numeric', timeZone: 'Asia/Kolkata'});
const dateLabel = (value: string) => billingDate.format(new Date(value));
const monthLabel = (value: string) => new Date(`${value}-01T00:00:00Z`).toLocaleDateString('en-IN', {
  month: 'long', year: 'numeric', timeZone: 'UTC',
});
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
    mutationFn: (selection: { invoice: Invoice; format: 'csv' | 'pdf' } | { period: string }) => {
      if ('period' in selection) {
        return downloadDocument(`${endpoint}/statement.csv?period=${selection.period}`, `statement-${selection.period}.csv`);
      }
      const { invoice, format } = selection;
      return downloadDocument(`${endpoint}/invoices/${invoice.id}/${format}`, `aiin-${invoice.period}.${format}`);
    },
  });
  if (!org) return <h1 className="editorial text-4xl">Billing access required</h1>;
  const data = dashboard.data;
  const payAsYouGo = data?.mode === 'payg';
  const heldCredits = data ? data.credits_held_for_rounds + data.credits_held_for_attempts : 0;
  const subscriptions = data?.subscriptions.filter((term) => term.starts_at || term.can_renew) ?? [];
  return <div className="swiss-page workspace-tool">
    <Link className="text-link" to={`/organization/${org.slug}`}>← {org.name}</Link>
    <header className="flex flex-wrap items-center justify-between gap-3">
      <h1 className="editorial text-4xl">Billing and usage</h1>
      <button className="secondary-action" onClick={() => void dashboard.refetch()} disabled={dashboard.isFetching}>
        <RefreshCw size={16} aria-hidden="true" /> Refresh billing
      </button>
    </header>
    <ActionError error={dashboard.error ?? purchase.error ?? refreshPayment.error ?? renewal.error ?? exportFile.error} />
    {notice && <p role="status">{notice}</p>}
    {dashboard.isPending && <p role="status">Loading billing…</p>}
    {data && <>
      <section className="card space-y-5 p-5 sm:p-6" aria-labelledby="billing-summary">
        <div className="flex flex-wrap items-end justify-between gap-4">
          <div>
            <h2 id="billing-summary" className="text-xl font-semibold">Usage summary</h2>
            {data.mode && <p className="text-sm text-text-secondary">{payAsYouGo ? 'Pay as you go' : 'Interview credits'}</p>}
          </div>
          <label className="text-sm">Billing month<input type="month" className={fieldClass} value={data.period}
            onChange={(event) => setSearch(event.target.value ? {period: event.target.value} : {})} /></label>
        </div>
        <dl className="billing-metrics grid grid-cols-2 gap-4 text-sm lg:grid-cols-4">
          {(!payAsYouGo || data.credits_available > 0) && <div className="metric-cell">
            <dt>Credits available now</dt><dd>{data.credits_available.toLocaleString()}</dd>
          </div>}
          {(!payAsYouGo || data.credits_consumed > 0) && <div className="metric-cell">
            <dt>Credits used in {monthLabel(data.period)}</dt><dd>{data.credits_consumed.toLocaleString()}</dd>
          </div>}
          <div className="metric-cell"><dt>Billable interviews</dt><dd>{data.billable_interviews.toLocaleString()}</dd></div>
          {payAsYouGo && <>
            <div className="metric-cell"><dt>Usage charges</dt><dd>{money(data.accrued_paise)}</dd></div>
            {data.reserved_paise > 0 && <div className="metric-cell"><dt>Spending reserved</dt><dd>{money(data.reserved_paise)}</dd></div>}
          </>}
          {data.statement.amount_payable_paise !== null && <div className="metric-cell">
            <dt>Invoice balance</dt><dd>{money(data.statement.amount_payable_paise)}</dd>
          </div>}
        </dl>
        {heldCredits > 0 && <p className="text-sm text-text-secondary">
          {heldCredits} {heldCredits === 1 ? 'credit reserved' : 'credits reserved'} for scheduled rounds or unfinished interviews.
        </p>}
        {data.suspended && <p className="action-error" role="status">Billing is suspended.</p>}
        {!data.mode && <p className="text-sm">Buy a plan or recharge to activate interview billing.</p>}
        {data.payg_payment_overdue && <p className="action-error" role="status">Pay the overdue invoice to resume pay-as-you-go interviews.</p>}
        {data.limit_reached ? <p role="status">The monthly spending limit is fully committed.</p> :
          data.limit_warning && <p role="status">Usage and reservations are approaching the {money(data.spending_limit_paise)} monthly spending limit.</p>}
        <button className="secondary-action" disabled={exportFile.isPending} onClick={() => exportFile.mutate({period: data.period})}>
          <Download size={16} aria-hidden="true" /> Download statement CSV
        </button>
      </section>
      <div className="split-section">
        <section className="section-rule space-y-3">
          <h2 className="text-xl font-semibold">Your subscriptions</h2>
          <p className="text-sm text-text-secondary">Prepaid plans renew when an owner pays for the next term. Credits expire with each term.</p>
          {subscriptions.length === 0 && <p className="text-sm">No subscriptions yet.</p>}
          <ul className="divide-y divide-border">{subscriptions.map((term) => <li key={term.id} className="flex flex-wrap justify-between gap-3 py-3">
            <div>
              <p className="font-medium">{term.plan.name} <span className="font-normal capitalize">· {term.status.replaceAll('_', ' ')}</span></p>
              <p className="text-sm">{term.plan.credits} credits · {money(term.plan.price_paise)}</p>
              {term.starts_at && term.expires_at && <p className="text-sm">{dateLabel(term.starts_at)} to {dateLabel(term.expires_at)}</p>}
              {term.renewal_id && <p className="text-sm">Next term arranged. See payment history for checkout status.</p>}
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
          {data.payment_test_mode && org.role === 'owner' && <details className="mt-3 text-sm text-text-secondary">
            <summary className="min-h-11 py-2 font-medium">Test payment instructions</summary>
            <p>Choose Netbanking and select <strong>Success</strong> on the mock bank page. If asked for a phone number, use <strong>90000 90000</strong> with India (+91) selected.</p>
          </details>}
        </section>
      </div>
      <section className="section-rule">
        <h2 className="text-xl font-semibold">Monthly statements and invoices</h2>
        <ul className="divide-y divide-border">
          {data.invoices.map((invoice) => <li key={invoice.id} className="flex flex-wrap justify-between gap-3 py-3">
            <div>
              <p>{monthLabel(invoice.period)} · {money(invoice.amount_paise)} total · {money(invoice.paid_paise)} paid</p>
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
      <details className="section-rule">
        <summary className="py-2 text-xl font-semibold">Payment history</summary>
        <p className="text-sm text-text-secondary">Unfinished checkouts expire after 15 minutes.</p>
        <ul className="divide-y divide-border">
          {data.checkouts.map((row) => <li key={row.id} className="flex flex-wrap justify-between gap-3 py-3">
            <div><p className="font-medium">{money(row.amount_paise)} <span className="font-normal capitalize">· {row.status.replaceAll('_', ' ')}</span></p>
              {row.created_at && <p className="text-sm text-text-secondary">{dateLabel(row.created_at)}</p>}</div>
            {org.role === 'owner' && (openPaymentStatuses.includes(row.status) || (row.status === 'expired' && row.provider_order_id)) && <div className="flex flex-wrap gap-3">
              {row.public_key && <button className="text-link" disabled={purchase.isPending} onClick={() => purchase.mutate({checkout: row})}>Continue payment</button>}
              <button className="text-link" disabled={refreshPayment.isPending} onClick={() => refreshPayment.mutate(row.id)}>Check payment</button>
            </div>}
          </li>)}
          {data.checkouts.length === 0 && <li className="py-3">No payments yet.</li>}
        </ul>
      </details>
    </>}
  </div>;
}
