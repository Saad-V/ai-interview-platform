import { useQuery } from '@tanstack/react-query';
import api from '../../services/api';
import { useWorkspaceContext } from '../../services/workspace';
import { ActionError, Metrics } from './WorkspaceLayout';

type Latency = { metric: string; count: number; p50_ms: number; p95_ms: number };
type Status = Record<string, number | Latency[]>;

export default function PlatformStatusPage({ operations = false }: { operations?: boolean }) {
  const access = useWorkspaceContext();
  const section = operations ? 'operations' : 'dashboard';
  const status = useQuery({
    queryKey: ['platform', section, access.user_id], enabled: access.platform_admin,
    queryFn: async ({ signal }) => (await api.get<Status>(`/platform/${section}`, { signal })).data,
  });
  if (!access.platform_admin) return <h1 className="editorial text-4xl">Platform access required</h1>;
  return <div className="swiss-page workspace-tool">
    <header className="flex flex-wrap items-center justify-between gap-4">
      <h1 className="editorial text-4xl">{operations ? 'Operations' : 'Platform overview'}</h1>
      <button className="secondary-action" type="button" disabled={status.isFetching} onClick={() => void status.refetch()}>
        {status.isFetching ? 'Refreshing…' : 'Refresh'}
      </button>
    </header>
    <ActionError error={status.error} />
    {status.isPending && <p role="status">Loading platform metrics…</p>}
    {status.data && <Metrics values={Object.fromEntries(Object.entries(status.data).flatMap(([label, value]) => typeof value === 'number' ? [[
      label[0].toUpperCase() + label.slice(1).replaceAll('_', ' '), value,
    ]] : []))} />}
    {operations && Array.isArray(status.data?.voice_latency) && <section className="section-rule space-y-3">
      <h2 id="voice-latency" className="text-xl font-semibold">Voice latency in the last 24 hours</h2>
      {status.data.voice_latency.length ? <div className="table-region" role="region" aria-labelledby="voice-latency" tabIndex={0}><table className="data-table text-sm">
        <thead><tr><th scope="col">Stage</th><th scope="col">Samples</th><th scope="col">p50</th><th scope="col">p95</th></tr></thead>
        <tbody>{status.data.voice_latency.map((row) => <tr className="border-t border-border" key={row.metric}>
          <th className="py-2 font-medium" scope="row">{row.metric}</th>
          <td>{row.count}</td><td>{row.p50_ms} ms</td><td>{row.p95_ms} ms</td>
        </tr>)}</tbody>
      </table></div> : <p className="text-sm text-text-secondary">No latency samples recorded yet.</p>}
    </section>}
  </div>;
}
