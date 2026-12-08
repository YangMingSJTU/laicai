import { Activity } from 'react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { act, cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { useFundCashRefresh } from './use-fund-cash-refresh';
import {
  FundCashRefreshApiError,
  fundCashRefreshKey,
  type FundCashRefreshReading,
} from './fund-cash-refresh-api';
import { FUND_CASH_YIELD_ID, FundCashYieldApiError, fundCashYieldKey } from './fund-cash-yield-api';
import { fundCashRecoveryFixture, fundCashRefreshFixture } from './fund-cash-refresh.test-support';
import { fundProfileKey } from './fund-profile-api';

const mocks = vi.hoisted(() => ({ get: vi.fn() }));
vi.mock('./fund-cash-refresh-api', async (original) => ({
  ...(await original<typeof import('./fund-cash-refresh-api')>()),
  getFundCashRefresh: mocks.get,
}));
const clients: QueryClient[] = [];
beforeEach(() => {
  mocks.get.mockReset().mockImplementation(async () => ({
    response: fundCashRefreshFixture(),
    expiresAtMonotonic: performance.now() + 60_000,
  }));
});
afterEach(() => {
  cleanup();
  clients.splice(0).forEach((client) => client.clear());
  vi.restoreAllMocks();
  vi.useRealTimers();
});
type Props = { id?: string; disabled?: boolean; capture?: (shown: boolean) => void; name?: string };
function Probe({ id = FUND_CASH_YIELD_ID, disabled, capture, name = 'one' }: Props) {
  const state = useFundCashRefresh(id, disabled);
  capture?.(state.response !== undefined);
  return (
    <section aria-label={name}>
      <output aria-label={`${name}-status`}>{state.response?.state ?? 'unknown'}</output>
      <span aria-label={`${name}-recovery`}>{state.response?.recovery?.state ?? 'unknown'}</span>
      <span>{state.expired ? 'expired' : 'fresh'}</span>
      <span>{state.withdrawn ? 'withdrawn' : 'permitted'}</span>
      <button onClick={() => void state.query.refetch()}>Read {name}</button>
    </section>
  );
}
function mount(props: Props = {}) {
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false, gcTime: Infinity } },
  });
  clients.push(client);
  const tree = (next: Props = {}, hidden = false, second = false) => (
    <QueryClientProvider client={client}>
      <Activity mode={hidden ? 'hidden' : 'visible'}>
        <Probe {...props} {...next} />
      </Activity>
      {second && <Probe name="two" />}
    </QueryClientProvider>
  );
  const view = render(tree());
  return { ...view, tree, client };
}
const rateKey = [
  ...fundCashYieldKey('real', FUND_CASH_YIELD_ID),
  'original-context',
  'rate-reader',
];
function seed(client: QueryClient) {
  for (const key of [
    rateKey,
    fundProfileKey(FUND_CASH_YIELD_ID),
    ['service', 'fund-distributions', FUND_CASH_YIELD_ID],
  ])
    client.setQueryData(key, { immutable: true });
}
function independentFactsRemain(client: QueryClient) {
  expect(client.getQueryData(fundProfileKey(FUND_CASH_YIELD_ID))).toEqual({ immutable: true });
  expect(client.getQueryData(['service', 'fund-distributions', FUND_CASH_YIELD_ID])).toEqual({
    immutable: true,
  });
}
const status = (name = 'one') => screen.getByLabelText(`${name}-status`);

describe('private operational fund cash refresh reader', () => {
  it('retains a configured-off recovery plan without withdrawing independent facts', async () => {
    const response = fundCashRecoveryFixture();
    response.collection_enabled = false;
    response.state = 'disabled';
    mocks.get.mockResolvedValue({ response, expiresAtMonotonic: performance.now() + 60000 });
    const view = mount();
    seed(view.client);
    await waitFor(() =>
      expect(screen.getByLabelText('one-recovery')).toHaveTextContent('scheduled'),
    );
    expect(status()).toHaveTextContent('disabled');
    expect(view.client.getQueryData(rateKey)).toBeDefined();
    independentFactsRemain(view.client);
  });
  it('rejects a forged cached recovery relation without reviving earlier operational values', async () => {
    mocks.get.mockResolvedValue({
      response: fundCashRecoveryFixture(),
      expiresAtMonotonic: performance.now() + 60000,
    });
    const view = mount();
    seed(view.client);
    await waitFor(() =>
      expect(screen.getByLabelText('one-recovery')).toHaveTextContent('scheduled'),
    );
    const key = view.client
      .getQueryCache()
      .findAll({ queryKey: fundCashRefreshKey(FUND_CASH_YIELD_ID) })[0].queryKey;
    const invalid = fundCashRecoveryFixture();
    invalid.recovery!.state = 'consumed';
    act(() =>
      view.client.setQueryData(key, {
        response: invalid,
        expiresAtMonotonic: performance.now() + 60000,
      }),
    );
    await waitFor(() => expect(status()).toHaveTextContent('unknown'));
    expect(screen.getByLabelText('one-recovery')).toHaveTextContent('unknown');
    expect(view.client.getQueryData(rateKey)).toBeDefined();
    independentFactsRemain(view.client);
  });
  it('cannot extend a recovery-transition deadline through Activity or a reversed wall clock', async () => {
    let monotonic = 1000;
    vi.spyOn(performance, 'now').mockImplementation(() => monotonic);
    const response = fundCashRecoveryFixture();
    response.checked_at = '2026-10-23T16:04:59Z';
    response.expires_at = '2026-10-23T16:05:00Z';
    mocks.get.mockResolvedValue({ response, expiresAtMonotonic: 2000 });
    const capture = vi.fn(),
      view = mount({ capture });
    seed(view.client);
    await waitFor(() =>
      expect(screen.getByLabelText('one-recovery')).toHaveTextContent('scheduled'),
    );
    view.rerender(view.tree({}, true));
    monotonic = 2001;
    vi.spyOn(Date, 'now').mockReturnValue(Date.now() - 120_000);
    mocks.get.mockImplementation(() => new Promise(() => {}));
    capture.mockClear();
    view.rerender(view.tree());
    expect(capture.mock.calls.every(([shown]) => shown === false)).toBe(true);
    expect(screen.getByLabelText('one-recovery')).toHaveTextContent('unknown');
    expect(view.client.getQueryData(rateKey)).toBeDefined();
    independentFactsRemain(view.client);
  });
  it('owns one read and neither starts collection nor reads price/profile/distributions', async () => {
    const view = mount();
    await waitFor(() => expect(status()).toHaveTextContent('scheduled'));
    expect(mocks.get).toHaveBeenCalledTimes(1);
    expect(mocks.get).toHaveBeenCalledWith(FUND_CASH_YIELD_ID, expect.any(AbortSignal));
    expect(
      view.client
        .getQueryCache()
        .getAll()
        .map((query) => query.queryKey.slice(0, 3)),
    ).toEqual([fundCashRefreshKey(FUND_CASH_YIELD_ID)]);
  });
  it.each([{ id: 'TEST:CASH' }, { disabled: true }])(
    'does not read unsupported or withdrawn %j',
    (props) => {
      mount(props);
      expect(mocks.get).not.toHaveBeenCalled();
      expect(status()).toHaveTextContent('unknown');
    },
  );
  it('keeps initial absence unknown, not a fabricated zero/healthy status', () => {
    mocks.get.mockImplementation(() => new Promise(() => {}));
    mount();
    expect(status()).toHaveTextContent('unknown');
    expect(status()).not.toHaveTextContent('0');
  });
  it('configuration-off is operational state, not permission or source withdrawal', async () => {
    mocks.get.mockResolvedValue({
      response: fundCashRefreshFixture('disabled'),
      expiresAtMonotonic: performance.now() + 60_000,
    });
    const view = mount();
    seed(view.client);
    await waitFor(() => expect(status()).toHaveTextContent('disabled'));
    expect(screen.getByText('permitted')).toBeVisible();
    expect(view.client.getQueryData(rateKey)).toBeDefined();
    independentFactsRemain(view.client);
  });
  it.each([503, 404, 'invalid'] as const)(
    'clears only operational status on %s, not independent facts',
    async (failure) => {
      const view = mount();
      seed(view.client);
      await waitFor(() => expect(status()).toHaveTextContent('scheduled'));
      mocks.get.mockRejectedValue(
        new FundCashRefreshApiError(
          failure === 'invalid' ? 'INVALID_RESPONSE' : 'UNAVAILABLE',
          failure === 'invalid' ? 502 : failure,
        ),
      );
      fireEvent.click(screen.getByRole('button', { name: 'Read one' }));
      await waitFor(() => expect(status()).toHaveTextContent('unknown'));
      expect(
        view.client
          .getQueriesData({ queryKey: fundCashRefreshKey(FUND_CASH_YIELD_ID) })
          .every(([, data]) => data === undefined),
      ).toBe(true);
      expect(view.client.getQueryData(rateKey)).toBeDefined();
      independentFactsRemain(view.client);
      expect(mocks.get).toHaveBeenCalledTimes(2);
    },
  );
  it('revalidates a forged cached response without borrowing a previous successful state', async () => {
    const view = mount();
    seed(view.client);
    await waitFor(() => expect(status()).toHaveTextContent('scheduled'));
    const key = view.client
      .getQueryCache()
      .findAll({ queryKey: fundCashRefreshKey(FUND_CASH_YIELD_ID) })[0].queryKey;
    act(() =>
      view.client.setQueryData(key, {
        response: { ...fundCashRefreshFixture(), next_attempt_at: null },
        expiresAtMonotonic: performance.now() + 60000,
      }),
    );
    await waitFor(() => expect(status()).toHaveTextContent('unknown'));
    expect(view.client.getQueryData(rateKey)).toBeDefined();
    independentFactsRemain(view.client);
  });
  it('keeps arbitrary transport exceptions out of the cached public error', async () => {
    const view = mount();
    seed(view.client);
    await waitFor(() => expect(status()).toHaveTextContent('scheduled'));
    mocks.get.mockRejectedValue(new Error('PRIVATE'));
    fireEvent.click(screen.getByRole('button', { name: 'Read one' }));
    await waitFor(() => expect(status()).toHaveTextContent('unknown'));
    const cached = view.client
      .getQueryCache()
      .findAll({ queryKey: fundCashRefreshKey(FUND_CASH_YIELD_ID) })[0];
    expect(cached.state.error).toEqual(new FundCashRefreshApiError('UNAVAILABLE', 503));
    expect(view.client.getQueryData(rateKey)).toBeDefined();
    independentFactsRemain(view.client);
  });
  it('real 403 clears cash rate/core evidence, but not fixture rates or other families', async () => {
    const view = mount();
    seed(view.client);
    const fixtureKey = [...fundCashYieldKey('fixture', FUND_CASH_YIELD_ID), 'fixture'];
    view.client.setQueryData(fixtureKey, { fixture: true });
    await waitFor(() => expect(status()).toHaveTextContent('scheduled'));
    mocks.get.mockRejectedValue(new FundCashRefreshApiError('UNAVAILABLE', 403));
    fireEvent.click(screen.getByRole('button', { name: 'Read one' }));
    await waitFor(() => expect(screen.getByText('withdrawn')).toBeVisible());
    expect(view.client.getQueryData(rateKey)).toBeUndefined();
    expect(view.client.getQueryState(rateKey)?.error).toEqual(
      new FundCashYieldApiError('UNAVAILABLE', 403),
    );
    expect(view.client.getQueryData(fixtureKey)).toEqual({ fixture: true });
    independentFactsRemain(view.client);
  });
  it('cancels a rate read on actual 403 and cannot admit its late successful facts', async () => {
    const view = mount();
    await waitFor(() => expect(status()).toHaveTextContent('scheduled'));
    let resolve: (value: unknown) => void = () => {};
    let signal: AbortSignal | undefined;
    const pending = view.client
      .fetchQuery({
        queryKey: rateKey,
        queryFn: ({ signal: active }) => {
          signal = active;
          return new Promise((done) => {
            resolve = done;
          });
        },
      })
      .catch(() => undefined);
    mocks.get.mockRejectedValue(new FundCashRefreshApiError('UNAVAILABLE', 403));
    fireEvent.click(screen.getByRole('button', { name: 'Read one' }));
    await waitFor(() => expect(screen.getByText('withdrawn')).toBeVisible());
    expect(signal?.aborted).toBe(true);
    await act(async () => {
      resolve({ oldRate: true });
      await pending;
    });
    expect(view.client.getQueryData(rateKey)).toBeUndefined();
  });
  it('hides prior success immediately during an ordinary recheck', async () => {
    const view = mount();
    await waitFor(() => expect(status()).toHaveTextContent('scheduled'));
    mocks.get.mockImplementation(() => new Promise(() => {}));
    fireEvent.click(screen.getByRole('button', { name: 'Read one' }));
    await waitFor(() => expect(status()).toHaveTextContent('unknown'));
    expect(view.client.getQueryCache().getAll()[0].state.data).toBeDefined();
  });
  it('does not let a cancelled prior mount 403 withdraw a replacement reader or its rate', async () => {
    let reject: (error: unknown) => void = () => {};
    let oldSignal: AbortSignal | undefined;
    mocks.get.mockImplementationOnce((_id, signal) => {
      oldSignal = signal;
      return new Promise((_done, fail) => {
        reject = fail;
      });
    });
    const view = mount();
    await waitFor(() => expect(mocks.get).toHaveBeenCalledTimes(1));
    view.unmount();
    const next = render(
      <QueryClientProvider client={view.client}>
        <Probe />
      </QueryClientProvider>,
    );
    seed(view.client);
    await waitFor(() => expect(status()).toHaveTextContent('scheduled'));
    expect(oldSignal?.aborted).toBe(true);
    await act(async () => reject(new FundCashRefreshApiError('UNAVAILABLE', 403)));
    expect(status()).toHaveTextContent('scheduled');
    expect(view.client.getQueryData(rateKey)).toBeDefined();
    next.unmount();
  });
  it('starts a fresh current read on true remount instead of reusing an older reader', async () => {
    const view = mount();
    await waitFor(() => expect(status()).toHaveTextContent('scheduled'));
    view.unmount();
    mocks.get.mockImplementation(() => new Promise(() => {}));
    render(
      <QueryClientProvider client={view.client}>
        <Probe />
      </QueryClientProvider>,
    );
    expect(status()).toHaveTextContent('unknown');
    await waitFor(() => expect(mocks.get).toHaveBeenCalledTimes(2));
    expect(
      view.client.getQueryCache().findAll({ queryKey: fundCashRefreshKey(FUND_CASH_YIELD_ID) }),
    ).toHaveLength(2);
  });
  it('Activity retains the same unexpired reader without affecting another visible observer', async () => {
    const view = mount();
    await waitFor(() => expect(status()).toHaveTextContent('scheduled'));
    view.rerender(view.tree({}, false, true));
    await waitFor(() => expect(status('two')).toHaveTextContent('scheduled'));
    expect(mocks.get).toHaveBeenCalledTimes(2);
    const before = view.client
      .getQueryCache()
      .getAll()
      .map((query) => query.queryKey);
    view.rerender(view.tree({}, true, true));
    expect(status('two')).toHaveTextContent('scheduled');
    view.rerender(view.tree({}, false, true));
    expect(status()).toHaveTextContent('scheduled');
    expect(
      view.client
        .getQueryCache()
        .getAll()
        .map((query) => query.queryKey),
    ).toEqual(before);
    expect(mocks.get).toHaveBeenCalledTimes(2);
  });
  it('does not let one ordinary failed status read erase another visible private reader', async () => {
    const view = mount();
    await waitFor(() => expect(status()).toHaveTextContent('scheduled'));
    view.rerender(view.tree({}, false, true));
    await waitFor(() => expect(status('two')).toHaveTextContent('scheduled'));
    mocks.get.mockRejectedValue(new FundCashRefreshApiError('UNAVAILABLE', 503));
    fireEvent.click(screen.getByRole('button', { name: 'Read one' }));
    await waitFor(() => expect(status()).toHaveTextContent('unknown'));
    expect(status('two')).toHaveTextContent('scheduled');
    expect(mocks.get).toHaveBeenCalledTimes(3);
  });
  it('cancels only its unfinished Activity read, ignoring a late cancelled success', async () => {
    let finish: (value: FundCashRefreshReading) => void = () => {};
    let signal: AbortSignal | undefined;
    mocks.get.mockImplementationOnce((_id, active) => {
      signal = active;
      return new Promise((done) => {
        finish = done;
      });
    });
    const view = mount();
    await waitFor(() => expect(mocks.get).toHaveBeenCalledTimes(1));
    view.rerender(view.tree({}, true));
    expect(signal?.aborted).toBe(true);
    await act(async () =>
      finish({
        response: fundCashRefreshFixture('disabled'),
        expiresAtMonotonic: performance.now() + 60_000,
      }),
    );
    view.rerender(view.tree());
    await waitFor(() => expect(status()).toHaveTextContent('scheduled'));
    expect(mocks.get).toHaveBeenCalledTimes(2);
  });
  it('checks the retained monotonic expiry before the first Activity reveal despite reversed wall clock', async () => {
    let now = 1000;
    vi.spyOn(performance, 'now').mockImplementation(() => now);
    const capture = vi.fn(),
      view = mount({ capture });
    await waitFor(() => expect(status()).toHaveTextContent('scheduled'));
    view.rerender(view.tree({}, true));
    now = 61001;
    const wall = Date.now();
    vi.spyOn(Date, 'now').mockReturnValue(wall - 120_000);
    mocks.get.mockImplementation(() => new Promise(() => {}));
    capture.mockClear();
    view.rerender(view.tree());
    expect(capture.mock.calls.every(([shown]) => shown === false)).toBe(true);
    expect(status()).toHaveTextContent('unknown');
  });
  it('pauses polling and cancels only itself on document hiding, then resumes an owned read', async () => {
    vi.useFakeTimers();
    const visibility = vi.spyOn(document, 'visibilityState', 'get').mockReturnValue('visible');
    const view = mount();
    await act(async () => {
      await vi.advanceTimersByTimeAsync(1);
    });
    expect(status()).toHaveTextContent('scheduled');
    visibility.mockReturnValue('hidden');
    act(() => document.dispatchEvent(new Event('visibilitychange')));
    expect(status()).toHaveTextContent('unknown');
    await act(async () => {
      await vi.advanceTimersByTimeAsync(120000);
    });
    expect(mocks.get).toHaveBeenCalledTimes(1);
    visibility.mockReturnValue('visible');
    act(() => document.dispatchEvent(new Event('visibilitychange')));
    await act(async () => {
      await vi.advanceTimersByTimeAsync(1);
    });
    expect(mocks.get).toHaveBeenCalledTimes(2);
    expect(
      view.client.getQueryCache().findAll({ queryKey: fundCashRefreshKey(FUND_CASH_YIELD_ID) }),
    ).toHaveLength(1);
  });
  it('polls only the operational read on its unchanged 60-second interval', async () => {
    vi.useFakeTimers();
    const view = mount();
    seed(view.client);
    await act(async () => {
      await vi.advanceTimersByTimeAsync(1);
    });
    expect(mocks.get).toHaveBeenCalledTimes(1);
    await act(async () => {
      await vi.advanceTimersByTimeAsync(59999);
    });
    expect(mocks.get).toHaveBeenCalledTimes(2);
    expect(view.client.getQueryData(rateKey)).toBeDefined();
    independentFactsRemain(view.client);
  });
});
