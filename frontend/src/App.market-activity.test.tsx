import { QueryClient, QueryClientProvider, focusManager } from '@tanstack/react-query';
import { act, cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { App } from './App';
import { jsonResponse, TEST_INSTRUMENT, TEST_OVERVIEW } from './market/api.test-support';
import { createStrategyTestService, draftFixture } from './strategies/strategy.test-support';
import { overviewFixture } from './strategies/overview.test-support';

vi.mock('./market/PriceChart', () => ({
  default: () => <div role="img" aria-label="测试日线图" />,
}));
const clients: QueryClient[] = [];
beforeEach(() => {
  localStorage.clear();
  sessionStorage.clear();
  sessionStorage.setItem('laicai.mode', '"real"');
});
afterEach(() => {
  cleanup();
  clients.splice(0).forEach((client) => client.clear());
  focusManager.setFocused(undefined);
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
  vi.useRealTimers();
});
function marketOnly(input: RequestInfo | URL) {
  const url = new URL(String(input), 'http://localhost');
  return (
    [
      '/api/v1/market-categories',
      '/api/v1/watchlist',
      '/api/v1/research/collection-status',
    ].includes(url.pathname) ||
    /^\/api\/v1\/instruments\/[^/]+\//.test(url.pathname) ||
    /^\/api\/v1\/market-strategies(?:\/|$)/.test(url.pathname)
  );
}
function setup(
  search: string,
  override?: (input: RequestInfo | URL, init?: RequestInit) => Promise<Response> | undefined,
) {
  window.history.replaceState(null, '', search);
  const draft = draftFixture('90000000-0000-4000-8000-000000000001');
  const release = overviewFixture(1, { scope: 'fixture' }).items[0].release;
  const source = createStrategyTestService([draft]);
  const fetcher = vi.fn((input: RequestInfo | URL, init?: RequestInit) => {
    const replacement = override?.(input, init);
    if (replacement) return replacement;
    const url = new URL(String(input), 'http://localhost');
    if (url.pathname === `/api/v1/strategies/releases/${release.id}`)
      return Promise.resolve(jsonResponse(release));
    return source.fetch(input, init);
  });
  vi.stubGlobal('fetch', fetcher);
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false, gcTime: Infinity } },
  });
  clients.push(client);
  const view = render(
    <QueryClientProvider client={client}>
      <App />
    </QueryClientProvider>,
  );
  return { ...view, client, fetcher, release, dispatch: source.fetch };
}
const navigate = (name: '市场' | '策略') =>
  fireEvent.click(
    within(screen.getByRole('navigation', { name: '主导航' })).getByRole('button', {
      name,
    }),
  );
describe('market effects follow the active App page', () => {
  it('cold strategy workspace reads its shared editor catalog but no market-specific endpoint', async () => {
    const source = setup('/?page=strategies');
    await screen.findByLabelText('策略名称');
    await act(async () => {});
    expect(
      source.fetcher.mock.calls.some(
        ([input]) => new URL(String(input), 'http://localhost').pathname === '/api/v1/instruments',
      ),
    ).toBe(true);
    expect(source.fetcher.mock.calls.filter(([input]) => marketOnly(input))).toEqual([]);
  });
  it('cold simulation does not activate the hidden market', async () => {
    const source = setup('/?page=simulation');
    await screen.findByRole('heading', { name: '账户与订单' });
    await act(async () => {});
    expect(source.fetcher.mock.calls.filter(([input]) => marketOnly(input))).toEqual([]);
  });
  it('cold exact release focus reads only its explicit release, not hidden market data', async () => {
    const release = overviewFixture(1, { scope: 'fixture' }).items[0].release;
    const source = setup(
      `/?page=strategies&release=${release.id}&release_scope=fixture&release_instrument=${encodeURIComponent(release.config.instrument_ids[0])}`,
    );
    await screen.findByRole('region', { name: '精确发布概览' });
    await act(async () => {});
    expect(
      source.fetcher.mock.calls.some(([input]) =>
        String(input).endsWith(`/releases/${release.id}`),
      ),
    ).toBe(true);
    expect(source.fetcher.mock.calls.filter(([input]) => marketOnly(input))).toEqual([]);
  });
  it('cancels a pending market read and rejects its late result without cancelling the shared editor catalog', async () => {
    let signal: AbortSignal | null | undefined;
    let finish!: (response: Response) => void;
    let held = false;
    const source = setup('/?page=market', (input, init) => {
      if (String(input).endsWith('/overview') && !held) {
        held = true;
        signal = init?.signal;
        return new Promise<Response>((resolve) => {
          finish = resolve;
        });
      }
    });
    await waitFor(() => expect(signal).toBeDefined());
    navigate('策略');
    await screen.findByLabelText('策略名称');
    expect(signal?.aborted).toBe(true);
    const key = ['service', 'v1', TEST_INSTRUMENT.id, 'overview'];
    expect(
      source.client.getQueryCache().find({ queryKey: key, exact: true })!.getObserversCount(),
    ).toBe(0);
    expect(
      source.client
        .getQueryCache()
        .find({ queryKey: ['service', 'v1', 'catalog', ''], exact: true })!
        .getObserversCount(),
    ).toBeGreaterThan(0);
    const late = structuredClone(TEST_OVERVIEW);
    late.instrument.name = '迟到的旧行情身份';
    await act(async () => finish(jsonResponse(late)));
    expect(source.client.getQueryData(key)).toBeUndefined();
    expect(screen.queryByRole('heading', { name: '迟到的旧行情身份' })).toBeNull();
    navigate('市场');
    await screen.findByRole('heading', { name: TEST_INSTRUMENT.name });
    expect(source.client.getQueryData(key)).not.toEqual(late);
  });
  it('stops whole-market polling and focus reads after its visible collection check has succeeded', async () => {
    vi.spyOn(document, 'visibilityState', 'get').mockReturnValue('visible');
    const source = setup('/?page=market');
    await screen.findByRole('heading', { name: TEST_INSTRUMENT.name });
    const collectionKey = ['service', 'v1', 'collection-status'];
    await waitFor(() => expect(source.client.getQueryState(collectionKey)?.status).toBe('success'));
    expect(
      source.fetcher.mock.calls.filter(
        ([input]) => String(input) === '/api/v1/research/collection-status',
      ).length,
    ).toBeGreaterThan(0);
    expect(
      source.client
        .getQueryCache()
        .find({ queryKey: collectionKey, exact: true })!
        .getObserversCount(),
    ).toBeGreaterThan(0);
    navigate('策略');
    await screen.findByLabelText('策略名称');
    await act(async () => {});
    const marketQueries = source.client
      .getQueryCache()
      .getAll()
      .filter(
        (query) =>
          query.queryKey.includes(TEST_INSTRUMENT.id) ||
          (query.queryKey[0] === 'service' &&
            query.queryKey[1] === 'v1' &&
            ['market-categories', 'watchlist', 'collection-status'].includes(
              String(query.queryKey[2]),
            )),
      );
    expect(marketQueries.length).toBeGreaterThan(2);
    expect(marketQueries.every((query) => query.getObserversCount() === 0)).toBe(true);
    const baseline = source.fetcher.mock.calls.filter(([input]) => marketOnly(input)).length;
    vi.useFakeTimers({
      toFake: ['Date', 'performance', 'setTimeout', 'clearTimeout', 'setInterval', 'clearInterval'],
    });
    await act(async () => {
      await vi.advanceTimersByTimeAsync(60_001);
      focusManager.setFocused(false);
      focusManager.setFocused(true);
      window.dispatchEvent(new Event('focus'));
      document.dispatchEvent(new Event('visibilitychange'));
      await vi.advanceTimersByTimeAsync(1);
    });
    expect(document.visibilityState).toBe('visible');
    expect(source.fetcher.mock.calls.filter(([input]) => marketOnly(input))).toHaveLength(baseline);
    expect(marketQueries.every((query) => query.getObserversCount() === 0)).toBe(true);
    expect(
      source.client
        .getQueryCache()
        .find({ queryKey: ['service', 'v1', 'catalog', ''], exact: true })!
        .getObserversCount(),
    ).toBeGreaterThan(0);
  });
  it('returns the same market search DOM with its expanded directory and unsent selection preferences', async () => {
    setup('/?page=market');
    await screen.findByRole('heading', { name: TEST_INSTRUMENT.name });
    fireEvent.click(screen.getByRole('button', { name: '展开品种与自选' }));
    const input = screen.getByLabelText('搜索代码或名称');
    fireEvent.change(input, { target: { value: '510300' } });
    navigate('策略');
    await screen.findByLabelText('策略名称');
    expect(input.isConnected).toBe(true);
    expect(input).not.toBeVisible();
    navigate('市场');
    await waitFor(() => expect(input).toBeVisible());
    expect(screen.getByLabelText('搜索代码或名称')).toBe(input);
    expect(input).toHaveValue('510300');
    expect(screen.getByRole('button', { name: '收起品种与自选' })).toBeVisible();
  });
  it('does not read the hidden market while settings switch real to demo and back', async () => {
    const source = setup('/?page=market');
    await screen.findByRole('heading', { name: TEST_INSTRUMENT.name });
    await waitFor(() =>
      expect(source.client.getQueryState(['service', 'v1', 'collection-status'])?.status).toBe(
        'success',
      ),
    );
    expect(source.fetcher.mock.calls.filter(([input]) => marketOnly(input)).length).toBeGreaterThan(
      0,
    );
    navigate('策略');
    await screen.findByLabelText('策略名称');
    await act(async () => {});
    const hiddenCalls = source.fetcher.mock.calls.filter(([input]) => marketOnly(input));
    const reads = (path: string) =>
      source.fetcher.mock.calls.filter(
        ([input]) => new URL(String(input), 'http://localhost').pathname === path,
      ).length;
    const sharedBefore = reads('/api/v1/instruments');
    const draftsBefore = reads('/api/v1/strategies/drafts');
    expect(sharedBefore).toBeGreaterThan(0);
    expect(draftsBefore).toBeGreaterThan(0);

    fireEvent.click(screen.getByRole('button', { name: '预览设置' }));
    fireEvent.change(screen.getByLabelText('数据模式'), { target: { value: 'demo' } });
    await screen.findByRole('heading', { name: '让每一次判断，都有依据。' });
    await act(async () => {});
    expect(screen.getByLabelText('数据模式')).toHaveValue('demo');
    expect(source.fetcher.mock.calls.filter(([input]) => marketOnly(input))).toEqual(hiddenCalls);

    fireEvent.change(screen.getByLabelText('数据模式'), { target: { value: 'real' } });
    await screen.findByLabelText('策略名称');
    await waitFor(() => {
      expect(reads('/api/v1/instruments')).toBeGreaterThan(sharedBefore);
      expect(reads('/api/v1/strategies/drafts')).toBeGreaterThan(draftsBefore);
    });
    await act(async () => {});
    expect(screen.getByLabelText('数据模式')).toHaveValue('real');
    expect(
      source.client
        .getQueryCache()
        .find({ queryKey: ['service', 'v1', 'catalog', ''], exact: true })!
        .getObserversCount(),
    ).toBeGreaterThan(0);
    expect(source.fetcher.mock.calls.filter(([input]) => marketOnly(input))).toEqual(hiddenCalls);

    navigate('市场');
    await screen.findByRole('heading', { name: TEST_INSTRUMENT.name });
    await waitFor(() =>
      expect(
        source.fetcher.mock.calls.filter(([input]) => marketOnly(input)).length,
      ).toBeGreaterThan(hiddenCalls.length),
    );
    expect(screen.queryByText('42.60')).toBeNull();
    expect(screen.queryByText('每 10 股派 5.63 元')).toBeNull();
  });
  it('keeps one submitted watchlist write and its global lock through a strategy round trip', async () => {
    let finish!: (response: Response) => void;
    const source = setup('/?page=market', (_input, init) =>
      init?.method === 'PUT'
        ? new Promise<Response>((resolve) => {
            finish = resolve;
          })
        : undefined,
    );
    fireEvent.click(await screen.findByRole('button', { name: /^加入自选/ }));
    await waitFor(() =>
      expect(source.fetcher.mock.calls.filter(([, init]) => init?.method === 'PUT')).toHaveLength(
        1,
      ),
    );
    navigate('策略');
    await screen.findByLabelText('策略名称');
    navigate('市场');
    const button = await screen.findByRole('button', { name: /^加入自选/ });
    expect(button).toBeDisabled();
    fireEvent.click(button);
    expect(source.fetcher.mock.calls.filter(([, init]) => init?.method === 'PUT')).toHaveLength(1);
    await act(async () =>
      finish(await source.dispatch(`/api/v1/watchlist/${TEST_INSTRUMENT.id}`, { method: 'PUT' })),
    );
    await waitFor(() => expect(screen.getByRole('button', { name: /^移出自选/ })).toBeEnabled());
    expect(source.fetcher.mock.calls.filter(([, init]) => init?.method === 'PUT')).toHaveLength(1);
  });
});
