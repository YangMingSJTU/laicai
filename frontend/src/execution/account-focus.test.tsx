import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { act, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { SimulationWorkspace } from './SimulationWorkspace';
import { accountFixture, accountService } from './accounts.test-support';
import { accountTargetUrl, type AccountTarget } from './account-links';
import { marketExperimentKey } from '../market/market-experiment-cache';

vi.mock('./AccountComparison', () => ({ AccountComparison: () => null }));
vi.mock('./AccountValuation', () => ({ AccountValuation: () => null }));
vi.mock('./BenchmarkAccount', () => ({ BenchmarkAccount: () => null }));
vi.mock('./CorporateActions', () => ({ CorporateActions: () => null }));
vi.mock('./DecisionActivity', () => ({ DecisionActivity: () => null }));
vi.mock('./ResumeControl', () => ({ ResumeControl: () => null }));
vi.mock('./SimulationReadiness', () => ({ SimulationReadiness: () => null }));

const accountId = '11111111-1111-4111-8111-111111111111';
const releaseId = '22222222-2222-4222-8222-222222222222';
const target: AccountTarget = {
  accountId,
  releaseId,
  instrumentId: 'TEST:ACCOUNT',
  scope: 'fixture',
  includeArchived: false,
};
const json = (body: unknown, status = 200) =>
  new Response(JSON.stringify(body), {
    status,
    headers: { 'Content-Type': 'application/json' },
  });
function account() {
  const data = accountFixture(accountId);
  data.release_id = data.strategy_release.id = releaseId;
  return data;
}
function mount(
  fetcher: typeof fetch,
  search = accountTargetUrl(target, 'http://localhost/'),
  client = new QueryClient({
    defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
  }),
) {
  window.history.replaceState({}, '', search);
  vi.stubGlobal('fetch', vi.fn(fetcher));
  const back = vi.fn();
  const view = render(
    <QueryClientProvider client={client}>
      <SimulationWorkspace onBack={back} />
    </QueryClientProvider>,
  );
  return { ...view, client, back };
}
afterEach(() => {
  vi.unstubAllGlobals();
  window.history.replaceState({}, '', '/');
});

describe('verified market account focus', () => {
  it('loads the explicit account outside the first list page, never the first USD account', async () => {
    const others = Array.from({ length: 51 }, (_, index) => accountFixture(`other-${index}`));
    others[0].name = '不应自动选中的美元账户';
    const service = accountService([...others, account()]);
    mount(service.fetch);
    expect(await screen.findByRole('heading', { name: '趋势观察 · 隔离验收' })).toBeVisible();
    expect(screen.getByText('89,990.00')).toBeVisible();
    expect(screen.queryByRole('heading', { name: others[0].name })).not.toBeInTheDocument();
    expect(
      service.calls
        .filter((call) => /\/accounts\/[^/?]+\?/.test(call.url))
        .every((call) => new URL(call.url).pathname.endsWith(accountId)),
    ).toBe(true);
    expect(service.calls.every((call) => call.method === 'GET')).toBe(true);
  });

  it('allows an exact archived account when the independent directory is unavailable', async () => {
    const data = account();
    data.archived = true;
    const service = accountService([data]);
    service.state.failList = true;
    mount(
      service.fetch,
      accountTargetUrl({ ...target, includeArchived: true }, 'http://localhost/'),
    );
    expect(await screen.findByText('89,990.00')).toBeVisible();
    expect(screen.getByText(/期望运行.*已归档/)).toBeVisible();
    expect(screen.getByText(/市场历史报告不会替换/)).toBeVisible();
  });

  it.each(['release', 'instrument', 'account', 'mode'])(
    'rejects a valid-shaped but wrong %s response instead of exposing money or actions',
    async (field) => {
      const data = account();
      if (field === 'release')
        data.release_id = data.strategy_release.id = '33333333-3333-4333-8333-333333333333';
      if (field === 'instrument') data.instrument_id = 'TEST:WRONG';
      if (field === 'account') data.id = '33333333-3333-4333-8333-333333333333';
      if (field === 'mode') data.data_mode = 'real';
      const service = accountService([account()]);
      mount((input, init) =>
        String(input).includes(`/accounts/${accountId}?`)
          ? Promise.resolve(json(data))
          : service.fetch(input, init),
      );
      expect(await screen.findByText('账户读取失败')).toBeVisible();
      expect(screen.queryByText('89,990.00')).not.toBeInTheDocument();
      expect(screen.queryByRole('button', { name: '暂停新交易' })).not.toBeInTheDocument();
      expect(screen.queryByRole('heading', { name: data.name })).not.toBeInTheDocument();
    },
  );

  it('rejects malformed focus locally without an account/list read', async () => {
    const fetcher = vi.fn(() => Promise.reject(new Error('must not fetch')));
    const bad = `${accountTargetUrl(target, 'http://localhost/')} &account_release=${releaseId}`;
    mount(fetcher, bad.replace(' ', ''));
    expect(screen.getByText('账户上下文链接无效')).toBeVisible();
    expect(fetcher).not.toHaveBeenCalled();
  });

  it('requires a fresh focus read rather than exposing an accepted old cache while pending', async () => {
    const data = account();
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    const key = [
      'service',
      'simulation-account',
      target.scope,
      target.accountId,
      'market-focus',
      target.instrumentId,
      target.releaseId,
    ];
    client.setQueryData(key, { account: data, readEpoch: 1 });
    let finish!: (response: Response) => void;
    const service = accountService([data]);
    mount(
      (input, init) =>
        String(input).includes(`/accounts/${accountId}?`)
          ? new Promise((resolve) => {
              finish = resolve;
            })
          : service.fetch(input, init),
      undefined,
      client,
    );
    expect(screen.queryByText('89,990.00')).not.toBeInTheDocument();
    await waitFor(() => expect(finish).toBeTypeOf('function'));
    await act(async () => finish(json({}, 403)));
    expect(await screen.findByText('账户读取失败')).toBeVisible();
    expect(screen.queryByText('89,990.00')).not.toBeInTheDocument();
  });

  it('withdraws normal detail and hidden market caches after a failed identity/access check', async () => {
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    const market = [...marketExperimentKey('fixture', target.instrumentId), 'summary', accountId];
    const unrelated = [...marketExperimentKey('fixture', 'TEST:OTHER'), 'summary', 'other'];
    client.setQueryData(market, { secretOldValue: 1 });
    client.setQueryData(unrelated, { keep: true });
    client.setQueryData(['service', 'simulation-account', 'fixture', accountId], {
      account: account(),
      readEpoch: 1,
    });
    const service = accountService([account()]);
    mount(
      (input, init) =>
        String(input).includes(`/accounts/${accountId}?`)
          ? Promise.resolve(json({}, 403))
          : service.fetch(input, init),
      undefined,
      client,
    );
    await screen.findByText('账户读取失败');
    expect(client.getQueryData(market)).toBeUndefined();
    expect(
      client.getQueryData(['service', 'simulation-account', 'fixture', accountId]),
    ).toBeUndefined();
    expect(client.getQueryData(unrelated)).toEqual({ keep: true });
  });

  it('explicitly changing accounts removes expected focus, not the new account choice', async () => {
    const second = accountFixture('second-explicit-account');
    second.name = '用户显式切换的账户';
    const service = accountService([account(), second]);
    mount(service.fetch);
    await screen.findByText('89,990.00');
    fireEvent.change(screen.getByRole('combobox', { name: '查看账户' }), {
      target: { value: second.id },
    });
    expect(await screen.findByRole('heading', { name: second.name })).toBeVisible();
    expect(new URLSearchParams(window.location.search).get('account')).toBe(second.id);
    expect(new URLSearchParams(window.location.search).has('account_release')).toBe(false);
    expect(screen.queryByRole('region', { name: '市场所选账户' })).not.toBeInTheDocument();
  });

  it('offers an explicit return without changing market report references', async () => {
    const service = accountService([account()]);
    const search = accountTargetUrl(
      target,
      `http://localhost/?market_experiment_report=${'f'.repeat(64)}`,
    );
    const { back } = mount(service.fetch, search);
    await screen.findByText('89,990.00');
    fireEvent.click(screen.getByRole('button', { name: '返回市场' }));
    expect(back).toHaveBeenCalledOnce();
    expect(new URLSearchParams(window.location.search).get('market_experiment_report')).toBe(
      'f'.repeat(64),
    );
  });
});
