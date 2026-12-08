import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { act, cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { PublishedMarket } from './PublishedMarket';
import { StockMarket } from './StockMarket';
import { jsonResponse } from './api.test-support';
import { createPublishedTestService, publishedFixture } from './published.test-support';
import { etfCoverageFixture, stockCoverageFixture } from './market-coverage.test-support';
import { stockDailyFixture, stockDailyResponse } from './stock-daily.test-support';
import { STOCK_TEST_INSTRUMENT } from './stock-profile.test-support';

vi.mock('./PriceChart', () => ({
  default: ({ viewIdentity }: { viewIdentity: string }) => (
    <div role="img" aria-label="同锚图" data-identity={viewIdentity} />
  ),
}));
vi.mock('./use-stock-daily-refresh', () => ({
  useStockDailyRefresh: () => ({
    query: { isFetching: false, isError: false, refetch: vi.fn() },
    response: undefined,
    expired: false,
  }),
}));
vi.mock('./use-stock-profile-refresh', () => ({
  useStockProfileRefresh: () => ({
    query: { isFetching: false, isError: false, refetch: vi.fn() },
    response: undefined,
    expired: false,
  }),
}));
const clients: QueryClient[] = [];
afterEach(() => {
  cleanup();
  clients.splice(0).forEach((c) => c.clear());
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});
function client() {
  const c = new QueryClient({ defaultOptions: { queries: { retry: false, gcTime: Infinity } } });
  clients.push(c);
  return c;
}
function setup() {
  const f = publishedFixture();
  const fallback = createPublishedTestService([f]);
  const state = { body: f.barResponse, status: 200 };
  const calls: URL[] = [];
  vi.stubGlobal(
    'fetch',
    vi.fn(async (input: RequestInfo | URL) => {
      const url = new URL(String(input), 'http://localhost');
      calls.push(url);
      return url.pathname.endsWith('/bars')
        ? jsonResponse(state.body, state.status)
        : fallback.fetch(input);
    }),
  );
  const c = client();
  c.setQueryData(['service', 'market-summaries', 'v1'], { sentinel: true });
  const tree = () => (
    <QueryClientProvider client={c}>
      <PublishedMarket
        overview={f.overview}
        onRefresh={vi.fn()}
        refreshing={false}
        onStrategy={vi.fn()}
        profileDisabled
        researchDisabled
      />
    </QueryClientProvider>
  );
  const view = render(tree());
  return { f, state, calls, c, view, tree };
}
const coverage = () => screen.getByRole('group', { name: '行情覆盖状态' });
describe('parent bundle coverage ownership', () => {
  it('rejects a changed full context on a fresh cache hit even when its opaque ID is unchanged', async () => {
    const source = setup();
    await screen.findByRole('img', { name: '同锚图' });
    source.f.overview = {
      ...source.f.overview,
      view_context: { ...source.f.context, snapshot_id: 'different-snapshot' },
    };
    source.view.rerender(source.tree());
    expect(screen.queryByRole('img', { name: '同锚图' })).not.toBeInTheDocument();
    expect(coverage().querySelector('dl')).toBeNull();
    await screen.findByRole('heading', { name: '日线走势读取失败' });
    expect(source.calls.filter((u) => u.pathname.endsWith('/bars'))).toHaveLength(1);
  });
  it('rechecks the same ETF context/range without overview IO or resetting the mounted chart identity', async () => {
    const source = setup();
    const image = await screen.findByRole('img', { name: '同锚图' });
    const identity = image.getAttribute('data-identity');
    fireEvent.click(within(coverage()).getByText('覆盖依据'));
    source.state.body = {
      ...source.f.barResponse,
      coverage: etfCoverageFixture(
        source.f.barResponse,
        source.f.overview.provenance,
        new Date().toISOString(),
      ),
      session_projection: null,
    };
    fireEvent.click(within(coverage()).getByRole('button', { name: '重新核对覆盖状态' }));
    await waitFor(() =>
      expect(source.calls.filter((u) => u.pathname.endsWith('/bars'))).toHaveLength(2),
    );
    await waitFor(() =>
      expect(within(coverage()).getByRole('status')).toHaveTextContent('日历覆盖外日期未知'),
    );
    expect(screen.getByRole('img', { name: '同锚图' })).toBe(image);
    expect(image).toHaveAttribute('data-identity', identity);
    expect(source.calls.filter((u) => u.pathname.endsWith('/overview'))).toHaveLength(0);
    expect(
      source.calls
        .filter((u) => u.pathname.endsWith('/bars'))
        .every(
          (u) =>
            u.searchParams.get('view_context') === source.f.context.id &&
            u.searchParams.get('interval') === '3m',
        ),
    ).toBe(true);
    const cached = source.c.getQueryCache().findAll({
      queryKey: ['service', 'v1', source.f.instrument.id, 'fixture', source.f.context.id, 'bars'],
    })[0];
    expect(cached.options.structuralSharing).toBe(false);
  });
  it.each([403, 'invalid', 'invalid-projection'] as const)(
    'withdraws old coverage anchors and only its own bars on %s, and later 503 cannot revive them',
    async (failure) => {
      const source = setup();
      await screen.findByRole('img', { name: '同锚图' });
      fireEvent.click(within(coverage()).getByText('覆盖依据'));
      if (failure === 'invalid')
        source.state.body = {
          ...source.f.barResponse,
          coverage: { ...source.f.barResponse.coverage, contract: 'wrong' } as never,
        };
      else if (failure === 'invalid-projection')
        source.state.body = { ...source.f.barResponse, session_projection: undefined as never };
      else source.state.status = failure;
      fireEvent.click(within(coverage()).getByRole('button', { name: '重新核对覆盖状态' }));
      await screen.findByRole('heading', { name: '日线走势读取失败' });
      expect(screen.queryByRole('img', { name: '同锚图' })).not.toBeInTheDocument();
      expect(coverage().querySelector('dl')).toBeNull();
      expect(source.c.getQueryData(['service', 'market-summaries', 'v1'])).toEqual({
        sentinel: true,
      });
      source.state.status = 503;
      fireEvent.click(within(coverage()).getByRole('button', { name: '重新核对覆盖状态' }));
      await waitFor(() =>
        expect(source.calls.filter((u) => u.pathname.endsWith('/bars'))).toHaveLength(3),
      );
      expect(coverage().querySelector('dl')).toBeNull();
    },
  );
  it('re-reads latest stock as one atomic fact/receipt/coverage bundle, not an independent coverage query', async () => {
    const instrument = structuredClone(STOCK_TEST_INSTRUMENT);
    instrument.capabilities.daily_bars = {
      status: 'available',
      reason_code: 'STOCK_DAILY_DISPLAY_VERIFIED',
      reason: '合成合同',
    };
    const state = { body: stockDailyFixture() };
    const calls: string[] = [];
    vi.stubGlobal(
      'fetch',
      vi.fn(async (input: RequestInfo | URL) => {
        const path = String(input);
        calls.push(path);
        if (path.endsWith('/stock-daily')) return stockDailyResponse(state.body);
        throw new Error('UNEXPECTED_STOCK_COVERAGE_REQUEST');
      }),
    );
    const c = client();
    render(
      <QueryClientProvider client={c}>
        <StockMarket instrument={instrument} disabled />
      </QueryClientProvider>,
    );
    await screen.findByRole('img', { name: '同锚图' });
    fireEvent.click(within(coverage()).getByText('覆盖依据'));
    const next = stockDailyFixture();
    next.receipt.id = 'd'.repeat(64);
    next.receipt.ordinal = 2;
    Object.assign(next.receipt, {
      started_at: '2026-10-20T11:00:00Z',
      completed_at: '2026-10-20T11:00:05Z',
      recorded_at: '2026-10-20T11:00:06Z',
    });
    next.coverage = stockCoverageFixture(next, new Date().toISOString());
    state.body = next;
    fireEvent.click(within(coverage()).getByRole('button', { name: '重新读取日线及覆盖状态' }));
    await waitFor(() => expect(within(coverage()).getByText(next.receipt.id)).toBeVisible());
    expect(calls).toHaveLength(2);
    expect(calls.every((path) => path.endsWith('/stock-daily'))).toBe(true);
    expect(
      within(screen.getByRole('region', { name: '当前股票' })).getByText('1,330'),
    ).toBeVisible();
    await act(async () => {});
  });
});

// Keep this suite's original closed transport boundary. The independent share
// reader is covered with its real decoder/lifecycle in StockShareEvidence.test.tsx.
vi.mock('./use-stock-share-evidence', () => ({
  useStockShareEvidence: () => ({
    query: { isFetching: false, isError: false, refetch: vi.fn() },
    response: undefined,
  }),
  useStockShareEvidenceWithdrawal: () => undefined,
}));
