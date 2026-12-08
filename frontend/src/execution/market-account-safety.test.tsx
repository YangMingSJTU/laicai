import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { act, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { SimulationWorkspace } from './SimulationWorkspace';
import { accountFixture, accountService } from './accounts.test-support';
import { accountTargetUrl, parseAccountTarget, type AccountTarget } from './account-links';
import { AccountApiError, changeAccount, parseAccount, type AccountDetail } from './accounts-api';
import { marketExperimentKey } from '../market/market-experiment-cache';

vi.mock('./SimulationReadiness', () => ({ SimulationReadiness: () => null }));
vi.mock('./ResumeControl', () => ({ ResumeControl: () => null }));
vi.mock('./AccountValuation', () => ({ AccountValuation: () => null }));
vi.mock('./CorporateActions', () => ({ CorporateActions: () => null }));
vi.mock('./BenchmarkAccount', () => ({ BenchmarkAccount: () => null }));
vi.mock('./AccountComparison', () => ({ AccountComparison: () => null }));
vi.mock('./DecisionActivity', () => ({ DecisionActivity: () => null }));

const firstId = '10000000-0000-4000-8000-000000000001';
const secondId = '10000000-0000-4000-8000-000000000002';
const releaseId = '20000000-0000-4000-8000-000000000001';

function account(id = firstId) {
  const value = accountFixture(id);
  value.release_id = releaseId;
  value.strategy_release.id = releaseId;
  return value;
}
function target(value: AccountDetail): AccountTarget {
  return {
    accountId: value.id,
    releaseId: value.release_id,
    instrumentId: value.instrument_id,
    scope: value.data_mode,
    includeArchived: false,
  };
}
function focusKey(value: AccountDetail) {
  return [
    'service',
    'simulation-account',
    value.data_mode,
    value.id,
    'market-focus',
    value.instrument_id,
    value.release_id,
  ];
}
function deferred() {
  let resolve!: () => void;
  const promise = new Promise<void>((complete) => {
    resolve = complete;
  });
  return { promise, resolve };
}
function mount(value: AccountDetail, fetch: typeof globalThis.fetch) {
  window.history.replaceState({}, '', accountTargetUrl(target(value), window.location.href));
  vi.stubGlobal('fetch', fetch);
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
  });
  render(
    <QueryClientProvider client={client}>
      <SimulationWorkspace onBack={() => {}} />
    </QueryClientProvider>,
  );
  return client;
}

afterEach(() => {
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});

describe('market account withdrawal races', () => {
  it('does not revive a withdrawn exact detail when an earlier accepted mutation arrives late', async () => {
    const value = account();
    const service = accountService([value]);
    const mutation = deferred();
    service.state.pending = mutation.promise;
    let denied = false;
    const fetch = vi.fn<typeof globalThis.fetch>(async (input, init) => {
      const url = new URL(String(input), window.location.href);
      if (
        denied &&
        (init?.method ?? 'GET') === 'GET' &&
        url.pathname === `/api/v1/simulations/accounts/${value.id}`
      )
        return new Response('{}', { status: 403 });
      return service.fetch(input, init);
    });
    const client = mount(value, fetch);
    await screen.findByText('89,990.00');
    const family = [...marketExperimentKey('fixture', value.instrument_id), 'summary', 'cached'];
    client.setQueryData(family, { trustedBeforeWithdrawal: true });

    fireEvent.click(screen.getByRole('button', { name: '暂停账户' }));
    fireEvent.click(screen.getByRole('button', { name: '确认操作' }));
    await waitFor(() => expect(client.isMutating()).toBe(1));
    denied = true;
    await act(async () => {
      await client.refetchQueries({ queryKey: focusKey(value), exact: true });
    });
    expect(await screen.findByText('账户读取失败')).toBeVisible();
    expect(client.getQueryData(family)).toBeUndefined();

    await act(async () => {
      mutation.resolve();
    });
    await waitFor(() => expect(client.isMutating()).toBe(0));
    expect(screen.getByText('账户读取失败')).toBeVisible();
    expect(screen.queryByText('89,990.00')).not.toBeInTheDocument();
    expect(client.getQueryData(focusKey(value))).toBeUndefined();
    expect(client.getQueryData(family)).toBeUndefined();
    expect(
      fetch.mock.calls.filter(([input, init]) => {
        const url = new URL(String(input), window.location.href);
        return (
          (init?.method ?? 'GET') === 'GET' &&
          url.pathname === `/api/v1/simulations/accounts/${value.id}`
        );
      }),
    ).toHaveLength(2);
  });

  it('does not withdraw the new selection after an aborted old read crosses the cancellation await', async () => {
    const first = account();
    const second = account(secondId);
    second.name = '新选账户';
    const service = accountService([first, second]);
    let denied = false;
    const fetch = vi.fn<typeof globalThis.fetch>(async (input, init) => {
      const url = new URL(String(input), window.location.href);
      if (
        denied &&
        (init?.method ?? 'GET') === 'GET' &&
        url.pathname === `/api/v1/simulations/accounts/${first.id}`
      )
        return new Response('{}', { status: 403 });
      return service.fetch(input, init);
    });
    const client = mount(first, fetch);
    await screen.findByText('89,990.00');
    const cancellation = deferred();
    const cancelQueries = client.cancelQueries.bind(client);
    let crossed = false;
    vi.spyOn(client, 'cancelQueries').mockImplementationOnce(async (...args) => {
      crossed = true;
      await cancellation.promise;
      await cancelQueries(...args);
    });
    denied = true;
    const oldRead = client.refetchQueries({ queryKey: focusKey(first), exact: true });
    await waitFor(() => expect(crossed).toBe(true));

    act(() => {
      window.history.pushState({}, '', accountTargetUrl(target(second), window.location.href));
      window.dispatchEvent(new PopStateEvent('popstate'));
    });
    await screen.findByRole('heading', { name: second.name });
    const family = [...marketExperimentKey('fixture', second.instrument_id), 'summary', second.id];
    const accepted = { trustedNewSelection: true };
    client.setQueryData(family, accepted);

    await act(async () => {
      cancellation.resolve();
      await oldRead;
    });
    expect(screen.getByRole('heading', { name: second.name })).toBeVisible();
    expect(client.getQueryData(family)).toEqual(accepted);
  });

  it('keeps an exact archived account destination valid when the independent list excludes archives', async () => {
    const value = account();
    value.desired_state = 'paused';
    const service = accountService([value]);
    const client = mount(value, service.fetch);
    await screen.findByText('89,990.00');
    fireEvent.click(screen.getByRole('button', { name: '归档账户' }));
    fireEvent.click(screen.getByRole('button', { name: '确认操作' }));
    await waitFor(() => expect(client.isMutating()).toBe(0));
    await waitFor(() => expect(service.state.items[0].archived).toBe(true));
    expect(screen.getByRole('heading', { name: value.name })).toBeVisible();
    expect(parseAccountTarget(window.location.search)).toMatchObject({
      kind: 'account',
      accountId: value.id,
      instrumentId: value.instrument_id,
      releaseId: value.release_id,
      scope: 'fixture',
    });
  });
});

describe('accepted account mutations preserve immutable bindings', () => {
  const changed = [
    ['binding hash', (value: AccountDetail) => (value.binding_hash = 'c'.repeat(64))],
    [
      'currency',
      (value: AccountDetail) => {
        value.currency = 'USD';
        value.rules.currency = 'USD';
      },
    ],
    ['initial cash', (value: AccountDetail) => (value.initial_cash = '200000')],
    ['creation clock', (value: AccountDetail) => (value.created_at = '2026-09-20T07:59:59Z')],
    [
      'release algorithm',
      (value: AccountDetail) => (value.strategy_release.algorithm_id = 'price-momentum'),
    ],
    ['release version', (value: AccountDetail) => (value.strategy_release.version = 2)],
    [
      'release config',
      (value: AccountDetail) => (value.strategy_release.config_hash = 'c'.repeat(64)),
    ],
    ['release code', (value: AccountDetail) => (value.strategy_release.code_hash = 'c'.repeat(64))],
    [
      'release clock',
      (value: AccountDetail) => (value.strategy_release.published_at = '2026-09-19T07:59:59Z'),
    ],
    ['execution rule', (value: AccountDetail) => (value.rules.buy_fee_rate = '0.002')],
  ] as const;

  it.each(changed)('rejects a valid-shaped 200 changing the %s', async (_, alter) => {
    const original = account();
    const response = structuredClone(original);
    response.revision = 4;
    response.desired_state = 'paused';
    alter(response);
    expect(() => parseAccount(response, 'fixture', original.id)).not.toThrow();
    vi.stubGlobal(
      'fetch',
      vi.fn<typeof globalThis.fetch>(
        async () =>
          new Response(JSON.stringify(response), {
            status: 200,
            headers: { 'Content-Type': 'application/json' },
          }),
      ),
    );
    await expect(
      changeAccount(original, 'fixture', { kind: 'state', state: 'paused' }, 'safety-test-key'),
    ).rejects.toBeInstanceOf(AccountApiError);
    expect(original).toEqual(account());
  });

  it('preserves microseconds when checking the creation binding, not only Date millisecond precision', async () => {
    const original = account();
    original.created_at = '2026-09-20T07:59:59.123456Z';
    const response = structuredClone(original);
    response.created_at = '2026-09-20T07:59:59.123457Z';
    expect(() => parseAccount(response, 'fixture', original.id)).not.toThrow();
    vi.stubGlobal(
      'fetch',
      vi.fn<typeof globalThis.fetch>(async () => new Response(JSON.stringify(response))),
    );
    await expect(
      changeAccount(original, 'fixture', { kind: 'state', state: 'paused' }, 'safety-test-key'),
    ).rejects.toBeInstanceOf(AccountApiError);
  });

  it('accepts equivalent UTC clock representations and reordered unchanged rule keys', async () => {
    const original = account();
    original.created_at = '2026-09-20T07:59:59.123456Z';
    const response = structuredClone(original);
    response.created_at = '2026-09-20T07:59:59.123456+00:00';
    response.strategy_release.published_at = '2026-09-19T08:00:00.000000+00:00';
    response.rules = Object.fromEntries(Object.entries(response.rules).reverse());
    response.revision = 4;
    response.desired_state = 'paused';
    response.state_hash = 'c'.repeat(64);
    vi.stubGlobal(
      'fetch',
      vi.fn<typeof globalThis.fetch>(async () => new Response(JSON.stringify(response))),
    );
    await expect(
      changeAccount(original, 'fixture', { kind: 'state', state: 'paused' }, 'safety-test-key'),
    ).resolves.toMatchObject({ revision: 4, desired_state: 'paused' });
  });

  it.each(['added', 'removed'])('rejects an %s optional frozen order limit', async (change) => {
    const original = account();
    const response = structuredClone(original);
    if (change === 'added') response.rules.max_order_quantity = '10000';
    else original.rules.max_order_quantity = '10000';
    expect(() => parseAccount(original, 'fixture', original.id)).not.toThrow();
    expect(() => parseAccount(response, 'fixture', original.id)).not.toThrow();
    vi.stubGlobal(
      'fetch',
      vi.fn<typeof globalThis.fetch>(async () => new Response(JSON.stringify(response))),
    );
    await expect(
      changeAccount(original, 'fixture', { kind: 'state', state: 'paused' }, 'safety-test-key'),
    ).rejects.toBeInstanceOf(AccountApiError);
  });
});
