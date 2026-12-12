import { useState, type FormEvent } from 'react';
import { useQuery } from '@tanstack/react-query';
import { Search } from 'lucide-react';
import api from '../../services/api';
import { fieldClass, useWorkspaceContext } from '../../services/workspace';
import type { AuthUser } from '../../types/auth';
import { ActionError } from './WorkspaceLayout';

const pageSize = 25;
const accountLabels = { organization: 'Organization', student: 'Student', legacy: 'Existing account' };

export default function AccountsPage() {
  const access = useWorkspaceContext();
  const [input, setInput] = useState('');
  const [search, setSearch] = useState('');
  const [offset, setOffset] = useState(0);
  const accounts = useQuery({
    queryKey: ['platform-accounts', access.user_id, search, offset],
    enabled: access.platform_admin,
    queryFn: async ({signal}) => (await api.get<AuthUser[]>('/platform/accounts', {
      signal, params: { q: search, offset, limit: pageSize + 1 },
    })).data,
  });
  if (!access.platform_admin) return <h1 className="editorial text-4xl">Platform access required</h1>;

  function submit(event: FormEvent) {
    event.preventDefault();
    setOffset(0);
    setSearch(input.trim());
  }

  const rows = accounts.data?.slice(0, pageSize);
  return <div className="space-y-5">
    <header>
      <h1 className="editorial text-4xl sm:text-5xl">Accounts</h1>
      <p className="mt-2 text-sm text-text-secondary">Find student and organization accounts by email address or account ID.</p>
    </header>
    <form onSubmit={submit} className="card flex flex-wrap items-end gap-3 p-5">
      <label className="w-full text-sm font-medium sm:max-w-md">Email or account ID
        <input className={`${fieldClass} mt-1`} type="search" value={input}
          onChange={(event) => setInput(event.target.value)} maxLength={320} spellCheck={false} />
      </label>
      <button className="secondary-action"><Search size={16} aria-hidden="true" /> Search</button>
      {search && <button className="text-link py-2 text-sm" type="button" onClick={() => {
        setInput('');
        setSearch('');
        setOffset(0);
      }}>Clear search</button>}
    </form>
    <ActionError error={accounts.error} />
    {accounts.isPending && <p role="status" className="text-sm">Loading accounts…</p>}
    {rows?.length === 0 && <p className="text-sm text-text-secondary">No accounts found.</p>}
    {!!rows?.length && <section className="divide-y divide-border border-y border-border px-3 sm:px-5" aria-label="Account results">
      <div aria-hidden="true" className="hidden gap-4 py-3 text-xs font-semibold text-text-secondary md:grid md:grid-cols-[minmax(0,1fr)_9rem_minmax(0,1fr)]">
        <span>Email</span><span>Account type</span><span>Account ID</span>
      </div>
      <ul className="divide-y divide-border">
        {rows.map((account) => <li key={account.id} className="grid gap-1 py-4 text-sm md:grid-cols-[minmax(0,1fr)_9rem_minmax(0,1fr)] md:gap-4">
          <p className="min-w-0 font-medium [overflow-wrap:anywhere]">{account.email}</p>
          <p className="text-text-secondary">{accountLabels[account.account_type]}</p>
          <p className="mono break-all text-xs text-text-secondary"><span className="md:sr-only">Account ID </span>{account.id}</p>
        </li>)}
      </ul>
    </section>}
    {(offset > 0 || (accounts.data?.length ?? 0) > pageSize) && <div className="flex flex-wrap gap-4 text-sm">
      <button type="button" className="text-link disabled:opacity-50" disabled={!offset} onClick={() => setOffset(offset - pageSize)}>Previous</button>
      <button type="button" className="text-link disabled:opacity-50" disabled={(accounts.data?.length ?? 0) <= pageSize}
        onClick={() => setOffset(offset + pageSize)}>Next</button>
    </div>}
  </div>;
}
