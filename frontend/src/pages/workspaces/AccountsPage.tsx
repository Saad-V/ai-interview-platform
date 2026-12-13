import { useState, type FormEvent } from 'react';
import { useQuery } from '@tanstack/react-query';
import { Search } from 'lucide-react';
import { Link } from 'react-router-dom';
import api from '../../services/api';
import { fieldClass, useWorkspaceContext } from '../../services/workspace';
import type { AuthUser } from '../../types/auth';
import { ActionError } from './WorkspaceLayout';

const pageSize = 25;
const accountLabels = { organization: 'Organization', student: 'Student', legacy: 'Existing account' };
type AccountEntry = AuthUser & {
  display_name: string | null;
  created_at: string;
  workspaces: { id: string; name: string; role: string }[];
};
const columns = 'gap-x-4 gap-y-3 lg:grid-cols-[minmax(0,1.35fr)_minmax(0,.65fr)_minmax(0,1fr)_minmax(0,1.25fr)_minmax(0,.65fr)]';

export default function AccountsPage() {
  const access = useWorkspaceContext();
  const [input, setInput] = useState('');
  const [search, setSearch] = useState('');
  const [offset, setOffset] = useState(0);
  const [type, setType] = useState('');
  const accounts = useQuery({
    queryKey: ['platform-accounts', access.user_id, search, type, offset],
    enabled: access.platform_admin,
    queryFn: async ({signal}) => (await api.get<AccountEntry[]>('/platform/accounts', {
      signal, params: { q: search, account_type: type || undefined, offset, limit: pageSize + 1 },
    })).data,
  });
  if (!access.platform_admin) return <h1 className="editorial text-4xl">Platform access required</h1>;

  function submit(event: FormEvent) {
    event.preventDefault();
    setOffset(0);
    setSearch(input.trim());
  }

  const rows = accounts.data?.slice(0, pageSize);
  return <div className="swiss-page workspace-tool">
    <header className="flex flex-wrap justify-between gap-4">
      <div>
        <h1 className="editorial text-4xl sm:text-5xl">Accounts</h1>
        <p className="mt-2 text-sm text-text-secondary">Find sign-in accounts and see which workspaces they belong to.</p>
      </div>
      <Link className="text-link text-sm" to="/platform/students">View student records</Link>
    </header>
    <form onSubmit={submit} className="card flex flex-wrap items-end gap-3 p-5">
      <label className="w-full text-sm font-medium sm:max-w-md">Name, email, or account ID
        <input className={`${fieldClass} mt-1`} type="search" value={input}
          onChange={(event) => setInput(event.target.value)} maxLength={320} spellCheck={false} />
      </label>
      <label className="text-sm font-medium">Account type
        <select className={fieldClass} value={type} onChange={(event) => { setType(event.target.value); setOffset(0); }}>
          <option value="">All types</option>
          {Object.entries(accountLabels).map(([key, label]) => <option key={key} value={key}>{label}</option>)}
        </select>
      </label>
      <button className="primary-action"><Search size={16} aria-hidden="true" /> Search</button>
      {search && <button className="text-link py-2 text-sm" type="button" onClick={() => {
        setInput('');
        setSearch('');
        setOffset(0);
      }}>Clear search</button>}
    </form>
    <ActionError error={accounts.error} />
    {accounts.isPending && <p role="status" className="text-sm">Loading accounts…</p>}
    {rows?.length === 0 && <p className="text-sm text-text-secondary">No accounts found.</p>}
    {!!rows?.length && <section className="card space-y-3 p-5 sm:p-6" aria-label="Account results">
      <p role="status" className="text-sm text-text-secondary">Showing accounts {offset + 1}–{offset + rows.length}</p>
      <div aria-hidden="true" className={`hidden border-b border-border pb-3 text-sm font-semibold text-text-secondary lg:grid ${columns}`}>
        <span>Account</span><span>Account type</span><span>Workspaces</span>
        <span>Account ID</span><span>Created</span>
      </div>
      <ul className="divide-y divide-border">
        {rows.map((account) => <li key={account.id} className="py-4 text-sm">
          <div className={`grid sm:grid-cols-2 ${columns}`}>
            <div>
              <h2 className="font-semibold">{account.display_name || account.email}</h2>
              {account.display_name && <p className="text-text-secondary">{account.email}</p>}
            </div>
            <p><span className="block font-medium text-text-secondary lg:sr-only">Account type</span>{accountLabels[account.account_type]} </p>
            <div>
              <p className="font-medium text-text-secondary lg:sr-only">Workspaces</p>
              {account.workspaces?.length ? <ul>{account.workspaces.map((workspace) => <li key={workspace.id}>
                {workspace.name} <span className="capitalize text-text-secondary">· {workspace.role}</span>
              </li>)}</ul> : <p className="text-text-secondary">No active memberships</p>}
            </div>
            <p className="min-w-0">
              <span className="block font-medium text-text-secondary lg:sr-only">Account ID</span>
              <span className="text-text-secondary [overflow-wrap:anywhere]">{account.id}</span>
            </p>
            <p>
              <span className="block font-medium text-text-secondary lg:sr-only">Created</span>
              {account.created_at ? <time dateTime={account.created_at}>{new Date(account.created_at).toLocaleDateString(undefined, { dateStyle: 'medium' })}</time> : '—'}
            </p>
          </div>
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
