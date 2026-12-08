import { notifyManager, QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { act, cleanup, render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { AccountComparison } from './AccountComparison';
import { BenchmarkAccount } from './BenchmarkAccount';
import { SimulationWorkspace } from './SimulationWorkspace';
import { useAccountBenchmarkRead } from './account-benchmark-read';
import type { AccountDetail, AccountScope } from './accounts-api';
import { accountFixture } from './accounts.test-support';
import { benchmarkReport } from './benchmark-test-support';
import { comparisonHistory, comparisonService } from './comparison.test-support';

vi.mock('./ComparisonChart', () => ({
  default: () => <div role="img" aria-label="固定报告测试图" />,
}));
vi.mock('./SimulationReadiness', () => ({ SimulationReadiness: () => <div>真实数据门槛</div> }));

const clients: QueryClient[] = [];
afterEach(() => {
  cleanup();
  clients.splice(0).forEach((client) => client.clear());
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
  window.history.replaceState({}, '', '/');
});

function deferred() {
  let resolve!: () => void;
  const promise = new Promise<void>((done) => (resolve = done));
  return { promise, resolve };
}

type Props = {
  account: AccountDetail;
  scope?: AccountScope;
  version?: number;
  enabled?: boolean;
  epoch?: number;
  displayedAccount?: AccountDetail;
};
function Shared({
  account,
  scope = 'fixture',
  version = 0,
  enabled = true,
  epoch = 0,
  displayedAccount = account,
}: Props) {
  const benchmarkRead = useAccountBenchmarkRead(
    account,
    scope,
    version,
    enabled && scope === 'fixture',
    epoch,
  );
  return (
    <>
      <BenchmarkAccount
        account={displayedAccount}
        scope={scope}
        readVersion={version}
        benchmarkRead={benchmarkRead}
      />
      <AccountComparison
        account={displayedAccount}
        scope={scope}
        readVersion={version}
        benchmarkRead={benchmarkRead}
      />
    </>
  );
}

type Service = ReturnType<typeof comparisonService>;
function setup(
  service = comparisonService(),
  options: { workspace?: boolean; fetcher?: typeof fetch } = {},
) {
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false, gcTime: Infinity }, mutations: { retry: false } },
  });
  clients.push(client);
  vi.stubGlobal('fetch', options.fetcher ?? service.fetch);
  window.history.replaceState({}, '', '/?page=simulation&simulation_scope=fixture');
  const content = (props: Partial<Props> = {}) => (
    <QueryClientProvider client={client}>
      {options.workspace ? (
        <SimulationWorkspace onBack={() => {}} />
      ) : (
        <Shared account={service.state.items[0]} {...props} />
      )}
    </QueryClientProvider>
  );
  const view = render(content());
  return {
    ...view,
    service,
    client,
    content,
    user: userEvent.setup(),
    change: (props: Partial<Props>) => view.rerender(content(props)),
  };
}
const benchmark = () => within(screen.getByRole('region', { name: '独立基准账户' }));
const comparison = () => within(screen.getByRole('region', { name: '收益与基准' }));
const reads = (service: Service) =>
  service.calls.filter((call) => new URL(call.url).pathname.endsWith('/benchmark'));
async function ready() {
  const baseline = within(await screen.findByRole('region', { name: '独立基准账户' }));
  const results = within(await screen.findByRole('region', { name: '收益与基准' }));
  expect(await baseline.findByText('80,160.00')).toBeVisible();
  expect(await results.findByText('当前固定报告', { exact: true })).toBeVisible();
}

describe('one fresh benchmark read for two account projections', () => {
  it('the normal workspace reads one pair and either button starts exactly one common fresh generation', async () => {
    const { service, user } = setup(undefined, { workspace: true });
    await ready();
    expect(reads(service)).toHaveLength(1);
    expect(screen.getByText('89,990.00')).toBeVisible();
    await user.click(benchmark().getByRole('button', { name: '刷新独立基准' }));
    await ready();
    expect(reads(service)).toHaveLength(2);
    await user.click(comparison().getByRole('button', { name: '刷新收益报告' }));
    await ready();
    expect(reads(service)).toHaveLength(3);
    expect(service.calls.every((call) => call.method === 'GET')).toBe(true);
    expect(screen.getByRole('region', { name: '订单与执行' })).toBeVisible();
  });

  it('withdraws both projections while the common read is pending without blocking account cash', async () => {
    const { service, user } = setup(undefined, { workspace: true });
    await ready();
    const pending = deferred();
    service.benchmark.pending = pending.promise;
    await user.click(benchmark().getByRole('button', { name: '刷新独立基准' }));
    expect(benchmark().queryByText('80,160.00')).not.toBeInTheDocument();
    expect(comparison().queryByText('当前固定报告', { exact: true })).not.toBeInTheDocument();
    expect(screen.getByText('89,990.00')).toBeVisible();
    expect(benchmark().getByRole('button', { name: '刷新独立基准' })).toBeDisabled();
    expect(comparison().getByRole('button', { name: '刷新收益报告' })).toBeDisabled();
    await act(async () => pending.resolve());
    await ready();
    expect(reads(service)).toHaveLength(2);
  });

  it.each([403, 404, 503, 'invalid'] as const)(
    'withdraws only the shared family on %s and retries once from either card',
    async (status) => {
      const service = comparisonService();
      let failure = false;
      const fetcher: typeof fetch = async (input, init) => {
        const response = await service.fetch(input, init);
        return failure && String(input).includes('/benchmark?')
          ? new Response('{}', {
              status: status === 'invalid' ? 200 : status,
              headers: { 'Content-Type': 'application/json' },
            })
          : response;
      };
      const { user } = setup(service, { workspace: true, fetcher });
      await ready();
      failure = true;
      await user.click(comparison().getByRole('button', { name: '刷新收益报告' }));
      expect(await benchmark().findByText('独立基准读取失败')).toBeVisible();
      expect(benchmark().queryByText('80,160.00')).not.toBeInTheDocument();
      expect(comparison().queryByText('当前固定报告', { exact: true })).not.toBeInTheDocument();
      expect(screen.getByText('89,990.00')).toBeVisible();
      expect(reads(service)).toHaveLength(2);
      failure = false;
      await user.click(benchmark().getByRole('button', { name: '重新读取独立基准' }));
      await ready();
      expect(reads(service)).toHaveLength(3);
    },
  );

  it.each(['account', 'scope', 'version', 'state-hash', 'suspended'] as const)(
    'cancels and rejects the old read on %s changes',
    async (transition) => {
      const first = accountFixture(),
        second = accountFixture('second-account');
      const service = comparisonService([first, second]);
      const pending = deferred();
      service.benchmark.pending = pending.promise;
      let signal: AbortSignal | null | undefined;
      const fetcher: typeof fetch = async (input, init) => {
        if (String(input).includes('/benchmark?') && signal === undefined) signal = init?.signal;
        return service.fetch(input, init);
      };
      const { change } = setup(service, { fetcher });
      await waitFor(() => expect(reads(service)).toHaveLength(1));
      service.benchmark.pending = null;
      const next = transition === 'account' ? second : { ...first, state_hash: 'e'.repeat(64) };
      service.benchmark.reports.set(next.id, {
        ...benchmarkReport(next),
        status: 'not_configured',
        pair: null,
      });
      if (transition === 'account' || transition === 'state-hash') change({ account: next });
      if (transition === 'version') {
        service.benchmark.reports.set(first.id, {
          ...benchmarkReport(first),
          status: 'not_configured',
          pair: null,
        });
        change({ version: 1 });
      }
      if (transition === 'scope') change({ scope: 'real' });
      if (transition === 'suspended') change({ enabled: false });
      await waitFor(() => expect(signal?.aborted).toBe(true));
      await act(async () => pending.resolve());
      expect(benchmark().queryByText('80,160.00')).not.toBeInTheDocument();
      expect(comparison().queryByText('当前固定报告', { exact: true })).not.toBeInTheDocument();
      if (transition === 'scope') {
        expect(comparison().getByText(/独立基准未通过身份、计划或账本校验/)).toBeVisible();
        expect(reads(service)).toHaveLength(1);
      } else if (transition === 'suspended') {
        expect(reads(service)).toHaveLength(1);
      } else {
        expect(await benchmark().findByText('此账户未预先建立独立基准')).toBeVisible();
        expect(reads(service)).toHaveLength(2);
      }
    },
  );

  it('a true new mount rereads rather than trusting the prior owner cache', async () => {
    const { service, content, unmount } = setup();
    await ready();
    unmount();
    service.benchmark.reports.set(service.state.items[0].id, {
      ...benchmarkReport(service.state.items[0]),
      status: 'not_configured',
      pair: null,
    });
    render(content());
    expect(await benchmark().findByText('此账户未预先建立独立基准')).toBeVisible();
    expect(reads(service)).toHaveLength(2);
    expect(benchmark().queryByText('80,160.00')).not.toBeInTheDocument();
  });

  it('an explicit account read epoch starts fresh even when its original millisecond version is identical', async () => {
    const { service, change } = setup();
    await ready();
    change({ epoch: 1, version: 0 });
    await ready();
    expect(reads(service)).toHaveLength(2);
  });

  it('the actual account refresh rereads once even if dataUpdatedAt remains the same millisecond', async () => {
    vi.spyOn(Date, 'now').mockReturnValue(1_792_975_000_000);
    const { service, user, client } = setup(undefined, { workspace: true });
    await ready();
    const accountQuery = () =>
      client
        .getQueryCache()
        .findAll()
        .find((query) => query.queryKey[1] === 'simulation-account');
    const before = accountQuery()?.state.dataUpdatedAt;
    expect(before).toBeDefined();
    await user.click(screen.getByRole('button', { name: '刷新账户' }));
    await ready();
    expect(accountQuery()?.state.dataUpdatedAt).toBe(before);
    expect(reads(service)).toHaveLength(2);
  });

  it('a same-millisecond account refresh renews the current history selection without invalidating immutable report details', async () => {
    vi.spyOn(Date, 'now').mockReturnValue(1_792_975_000_000);
    const { service, user } = setup(undefined, { workspace: true });
    await ready();
    const account = service.state.items[0];
    const report = [...service.comparison.reports.values()][0];
    const historyReads = () =>
      service.calls.filter((call) => new URL(call.url).pathname.endsWith('/comparison-reports'));
    const detailReads = () =>
      service.calls.filter((call) => new URL(call.url).pathname.endsWith('/' + report.report_id));
    expect(historyReads()).toHaveLength(1);
    expect(detailReads()).toHaveLength(1);
    service.comparison.histories.set(
      account.id,
      comparisonHistory(account, [report], { status: 'blocked' }),
    );
    await user.click(screen.getByRole('button', { name: '刷新账户' }));
    expect(await screen.findByText('当前报告被阻断')).toBeVisible();
    expect(comparison().queryByText('当前固定报告', { exact: true })).not.toBeInTheDocument();
    expect(reads(service)).toHaveLength(2);
    expect(historyReads()).toHaveLength(2);
    expect(detailReads()).toHaveLength(1);
    await user.click(comparison().getByText('历史固定报告', { exact: true }));
    await user.click(
      comparison().getByRole('button', { name: new RegExp(report.report_id.slice(0, 12)) }),
    );
    expect(await comparison().findByText('历史固定报告 · 非当前结果')).toBeVisible();
    expect(detailReads()).toHaveLength(1);
  });

  it('publishes the new account and read receipt atomically with delayed notifications and a later millisecond', async () => {
    let now = 1_792_975_000_000;
    vi.spyOn(Date, 'now').mockImplementation(() => now);
    const service = comparisonService();
    const pending = deferred();
    let delay = false;
    const fetcher: typeof fetch = async (input, init) => {
      const response = await service.fetch(input, init);
      const url = new URL(String(input), 'http://localhost');
      if (delay && url.pathname.endsWith(`/accounts/${service.state.items[0].id}`))
        await pending.promise;
      return response;
    };
    const { user, client } = setup(service, { workspace: true, fetcher });
    await ready();
    const accountQuery = () =>
      client
        .getQueryCache()
        .findAll()
        .find((query) => query.queryKey[1] === 'simulation-account');
    const before = accountQuery()?.state.dataUpdatedAt;
    const callbacks: (() => void)[] = [];
    notifyManager.setScheduler((callback) => callbacks.push(callback));
    try {
      Object.assign(service.state.items[0], { revision: 4, state_hash: 'e'.repeat(64) });
      service.benchmark.reports.set(service.state.items[0].id, {
        ...benchmarkReport(service.state.items[0]),
        status: 'not_configured',
        pair: null,
      });
      now += 10;
      delay = true;
      await user.click(screen.getByRole('button', { name: '刷新账户' }));
      expect(reads(service)).toHaveLength(1);
      await act(async () => pending.resolve());
      expect(reads(service)).toHaveLength(1);
      for (let i = 0; callbacks.length && i < 20; i += 1) {
        const batch = callbacks.splice(0);
        await act(async () => batch.forEach((callback) => callback()));
      }
    } finally {
      notifyManager.setScheduler((callback) => setTimeout(callback, 0));
    }
    expect(await screen.findByText('此账户未预先建立独立基准')).toBeVisible();
    expect(reads(service)).toHaveLength(2);
    expect(accountQuery()?.state.dataUpdatedAt).not.toBe(before);
    expect(accountQuery()?.state.data).toMatchObject({
      account: { revision: 4, state_hash: 'e'.repeat(64) },
      readEpoch: 2,
    });
  });

  it('an unknown submitted write suspends the read, preserves its command key and never revives the old pair', async () => {
    const service = comparisonService();
    const oldPair = deferred(),
      write = deferred();
    let oldSignal: AbortSignal | null | undefined;
    let holdPair = false;
    const fetcher: typeof fetch = async (input, init) => {
      if (holdPair && String(input).includes('/benchmark?') && oldSignal === undefined)
        oldSignal = init?.signal;
      const response = await service.fetch(input, init);
      if (init?.method === 'POST' && String(input).includes('/state?'))
        throw new Error('unknown transport outcome');
      return response;
    };
    const { user } = setup(service, { workspace: true, fetcher });
    await ready();
    service.benchmark.pending = oldPair.promise;
    holdPair = true;
    await user.click(benchmark().getByRole('button', { name: '刷新独立基准' }));
    await waitFor(() => expect(reads(service)).toHaveLength(2));
    service.state.pending = write.promise;
    await user.click(screen.getByRole('button', { name: '暂停账户' }));
    await user.click(screen.getByRole('button', { name: '确认操作' }));
    await waitFor(() => expect(oldSignal?.aborted).toBe(true));
    expect(reads(service)).toHaveLength(2);
    const submitted = service.calls.filter((call) => call.method === 'POST');
    expect(submitted).toHaveLength(1);
    expect((submitted[0].body as Record<string, unknown>).idempotency_key).toEqual(
      expect.any(String),
    );
    service.benchmark.pending = null;
    const next = { ...service.state.items[0], revision: service.state.items[0].revision! + 1 };
    service.benchmark.reports.set(next.id, benchmarkReport(next));
    await act(async () => write.resolve());
    expect(await screen.findByText('独立基准读取失败')).toBeVisible();
    await act(async () => oldPair.resolve());
    expect(benchmark().queryByText('80,160.00')).not.toBeInTheDocument();
    expect(comparison().queryByText('当前固定报告', { exact: true })).not.toBeInTheDocument();
    expect(service.calls.filter((call) => call.method === 'POST')).toEqual(submitted);
    expect(reads(service)).toHaveLength(3);
  });

  it('a noncooperative late JSON body cannot populate a replacement owner identity', async () => {
    const first = accountFixture(),
      second = accountFixture('replacement-account');
    const service = comparisonService([first, second]);
    const pending = deferred();
    let signal: AbortSignal | null | undefined;
    const fetcher: typeof fetch = async (input, init) => {
      const response = await service.fetch(input, init);
      if (String(input).includes(`${first.id}/benchmark?`)) {
        signal = init?.signal;
        const value = await response.json();
        vi.spyOn(response, 'json').mockImplementation(async () => {
          await pending.promise;
          return value;
        });
      }
      return response;
    };
    const { change } = setup(service, { fetcher });
    await waitFor(() => expect(reads(service)).toHaveLength(1));
    service.benchmark.reports.set(second.id, {
      ...benchmarkReport(second),
      status: 'not_configured',
      pair: null,
    });
    change({ account: second });
    expect(await benchmark().findByText('此账户未预先建立独立基准')).toBeVisible();
    expect(signal?.aborted).toBe(true);
    await act(async () => pending.resolve());
    expect(benchmark().queryByText('80,160.00')).not.toBeInTheDocument();
    expect(reads(service)).toHaveLength(2);
  });

  it('a mismatched shared owner is rejected without fallback reads or foreign figures', async () => {
    const service = comparisonService();
    setup(service).change({ displayedAccount: accountFixture('foreign-account') });
    expect(await benchmark().findByText('独立基准读取失败')).toBeVisible();
    expect(benchmark().queryByText('80,160.00')).not.toBeInTheDocument();
    expect(comparison().queryByText('当前固定报告', { exact: true })).not.toBeInTheDocument();
    expect(reads(service).every((call) => !call.url.includes('foreign-account'))).toBe(true);
    expect(reads(service)).toHaveLength(1);
  });
});
