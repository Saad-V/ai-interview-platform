import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { useState } from 'react';
import api from '../../services/api';
import { buttonClass, fieldClass, useWorkspaceContext } from '../../services/workspace';
import CampaignDialog from './CampaignDialog';
import { ActionError } from './WorkspaceLayout';

const endpoint = '/platform/billing/offers';
const terms = { 1: 'Monthly subscription', 6: 'Six-month subscription', 12: 'Annual subscription', 0: 'Credit recharge' } as const;
const termOptions = [1, 6, 12, 0] as const;
const money = new Intl.NumberFormat('en-IN', { style: 'currency', currency: 'INR' });

type Term = keyof typeof terms;
type Plan = {
  id: string; name: string; months: Term; credits: number; price_paise: number; validity_days: number; active: boolean;
};

export default function PlatformPlansPage() {
  const { platform_admin, user_id } = useWorkspaceContext();
  const [creating, setCreating] = useState(false);
  const [term, setTerm] = useState<Term>(1);
  const [notice, setNotice] = useState('');
  const queryClient = useQueryClient();
  const plansKey = ['platform-offers', user_id];
  const plans = useQuery({
    queryKey: plansKey, enabled: platform_admin,
    queryFn: async ({ signal }) => (await api.get<Plan[]>(endpoint, { signal })).data,
  });

  async function refreshPlans() {
    await Promise.all([
      queryClient.invalidateQueries({ queryKey: plansKey }),
      queryClient.invalidateQueries({ queryKey: ['organization-billing'] }),
    ]);
  }

  const create = useMutation({
    mutationFn: async (payload: Omit<Plan, 'id'>) => (await api.post<Plan>(endpoint, payload)).data,
    onSuccess: async (plan) => {
      setCreating(false);
      setNotice(`${plan.name} ${plan.active ? 'published' : 'saved as unpublished'}.`);
      await refreshPlans();
    },
  });
  const visibility = useMutation({
    mutationFn: async (plan: Plan) => (await api.patch<Plan>(`${endpoint}/${plan.id}`, null, {
      params: { active: !plan.active },
    })).data,
    onSuccess: async (plan) => {
      setNotice(`${plan.name} ${plan.active ? 'published' : 'unpublished'}.`);
      await refreshPlans();
    },
  });

  if (!platform_admin) return <h1 className="editorial text-4xl">Platform access required</h1>;

  return <div className="swiss-page workspace-tool">
    <header className="flex flex-wrap items-center justify-between gap-4">
      <h1 className="editorial text-4xl">Plans and pricing</h1>
      <button type="button" className={buttonClass} onClick={() => {
        setTerm(1);
        setNotice('');
        create.reset();
        setCreating(true);
      }}>New plan</button>
    </header>
    <ActionError error={plans.error ?? visibility.error} />
    {notice && <p role="status">{notice}</p>}
    {plans.isPending && <p role="status">Loading plans…</p>}
    {plans.data?.length === 0 && <p className="card p-5">No plans yet. Create a subscription or credit recharge to get started.</p>}
    {!!plans.data?.length && <section className="card table-region" aria-label="Billing plans" tabIndex={0}>
      <table className="data-table min-w-[32rem] text-sm">
        <thead className="border-b border-border">
          <tr>{['Plan', 'Interview credits', 'Price', 'Status', 'Actions'].map((label) =>
            <th className="px-4 py-3" key={label} scope="col">{label}</th>)}</tr>
        </thead>
        <tbody className="divide-y divide-border">
          {plans.data.map((plan) => <tr key={plan.id}>
            <th scope="row" className="px-4 py-3 font-semibold">
              {plan.name}
              <span className="block font-normal text-text-secondary">
                {terms[plan.months]}{plan.months === 0 && ` · ${plan.validity_days} days`}
              </span>
            </th>
            <td className="px-4 py-3">{plan.credits.toLocaleString('en-IN')}</td>
            <td className="px-4 py-3">{money.format(plan.price_paise / 100)}</td>
            <td className="px-4 py-3">{plan.active ? 'Published' : 'Unpublished'}</td>
            <td className="px-4 py-3">
              <button type="button" className="secondary-action" disabled={visibility.isPending}
                aria-label={`${plan.active ? 'Unpublish' : 'Publish'} ${plan.name}`} onClick={() => { setNotice(''); visibility.mutate(plan); }}>
                {plan.active ? 'Unpublish' : 'Publish'}
              </button>
            </td>
          </tr>)}
        </tbody>
      </table>
    </section>}
    {creating && <CampaignDialog title="Create a billing plan" busy={create.isPending} onClose={() => setCreating(false)}>
      <ActionError error={create.error} />
      <form className="grid gap-4 sm:grid-cols-2" onSubmit={(event) => {
        event.preventDefault();
        const data = new FormData(event.currentTarget);
        create.mutate({
          name: String(data.get('name')).trim(), months: term, credits: Number(data.get('credits')),
          price_paise: Math.round(Number(data.get('price')) * 100),
          validity_days: term === 0 ? Number(data.get('validity')) : 365,
          active: data.has('publish'),
        });
      }}>
        <label>Plan name<input name="name" className={fieldClass} pattern=".*\S.*" maxLength={120} required /></label>
        <label>Plan type<select className={fieldClass} value={term} onChange={(event) => setTerm(Number(event.target.value) as Term)}>
          {termOptions.map((option) => <option key={option} value={option}>{terms[option]}</option>)}
        </select></label>
        <label>Interview credits<input name="credits" className={fieldClass} type="number" min={1} max={1000000} required /></label>
        <label>Price in INR<input name="price" className={fieldClass} type="number" min={1} max={10000000} step="0.01" required /></label>
        {term === 0 && <label>Credits expire after this many days<input name="validity" className={fieldClass} type="number" min={1} max={3650} defaultValue={365} required /></label>}
        <label className="flex items-start gap-2 sm:col-span-2"><input name="publish" type="checkbox" className="mt-1" /> Make this plan available for organizations to buy immediately</label>
        <div className="sm:col-span-2">
          <button className={buttonClass} disabled={create.isPending}>{create.isPending ? 'Creating plan…' : 'Create plan'}</button>
        </div>
      </form>
    </CampaignDialog>}
  </div>;
}
