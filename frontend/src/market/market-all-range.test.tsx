import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import {
  act,
  cleanup,
  fireEvent,
  render,
  renderHook,
  screen,
  waitFor,
  within,
} from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { PublishedMarket } from './PublishedMarket';
import { StockMarket } from './StockMarket';
import { getPublishedBars, type Instrument } from './api';
import { jsonResponse } from './api.test-support';
import {
  STOCK_DAILY_VIEW_KEY,
  useInstrumentPreferences,
  useStockDailyPreferences,
} from './browser-preferences';
import { createPublishedTestService, publishedFixture } from './published.test-support';
import { etfCoverageFixture } from './market-coverage.test-support';
import { STOCK_DAILY_ID } from './stock-daily-api';
import { stockDailyEmpty, stockDailyFixture, stockDailyResponse } from './stock-daily.test-support';
import { STOCK_TEST_INSTRUMENT, stockProfileFixture } from './stock-profile.test-support';

vi.mock('./PriceChart', () => ({
  default: (props: {
    bars: { date: string; close: number }[];
    averages?: { ma5: (number | null)[]; ma20: (number | null)[] };
    showMa: boolean;
    viewIdentity?: string;
  }) => (
    <div
      role="img"
      aria-label="已验快照测试图"
      data-bars={JSON.stringify(props.bars)}
      data-averages={JSON.stringify(props.averages ?? null)}
      data-show-ma={String(props.showMa)}
      data-identity={props.viewIdentity}
    />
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
const ETF_KEY = 'laicai.market-view.v1';
const chart = () => screen.getByRole('img', { name: '已验快照测试图' });
const chartBars = () =>
  JSON.parse(chart().getAttribute('data-bars')!) as { date: string; close: number }[];
const identity = () => JSON.parse(chart().getAttribute('data-identity')!) as string[];
function client() {
  const value = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  clients.push(value);
  return value;
}
afterEach(() => {
  cleanup();
  clients.splice(0).forEach((value) => value.clear());
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
  localStorage.clear();
});

function stock(body: unknown = stockDailyFixture()) {
  const state = { body, status: 200 };
  const instrument: Instrument = structuredClone(STOCK_TEST_INSTRUMENT);
  instrument.capabilities.daily_bars = {
    status: 'available',
    reason_code: 'STOCK_DAILY_DISPLAY_VERIFIED',
    reason: '合成展示合同',
  };
  const fetcher = vi.fn(async (input: RequestInfo | URL) => {
    const path = new URL(String(input), 'http://localhost').pathname;
    if (path.endsWith('/stock-daily')) return stockDailyResponse(state.body, state.status);
    if (path.endsWith('/stock-profile')) return jsonResponse(stockProfileFixture());
    throw new Error('UNEXPECTED_ALL_RANGE_REQUEST');
  });
  vi.stubGlobal('fetch', fetcher);
  const value = client();
  const view = render(
    <QueryClientProvider client={value}>
      <StockMarket instrument={instrument} />
    </QueryClientProvider>,
  );
  return { state, fetcher, view };
}

function published() {
  const value = publishedFixture('TEST:ALL_RANGE');
  const early = {
    ...value.barResponse.items[0],
    id: 'all-range-early',
    trading_date: '2024-01-02',
    completed_at: '2024-01-02T07:00:00Z',
    received_at: '2024-01-02T07:30:00Z',
    ma5: null,
    ma20: null,
  };
  const all = { ...value.barResponse, items: [early, ...value.barResponse.items] };
  value.overview.provenance!.calendar_covered_start = early.trading_date;
  all.coverage = etfCoverageFixture(all, value.overview.provenance);
  value.barResponse.coverage = all.coverage;
  const state = { status: 200, invalid: false };
  const base = createPublishedTestService([value]);
  const calls: URL[] = [];
  const fetcher = vi.fn(async (input: RequestInfo | URL) => {
    const url = new URL(String(input), 'http://localhost');
    calls.push(url);
    if (url.pathname.endsWith('/bars')) {
      if (state.status !== 200)
        return jsonResponse({ detail: { code: 'TEST_BAR_UNAVAILABLE' } }, state.status);
      const body = url.searchParams.get('interval') === 'all' ? all : value.barResponse;
      return jsonResponse(
        state.invalid ? { ...body, view_context: { ...body.view_context, id: 'foreign' } } : body,
      );
    }
    return base.fetch(input);
  });
  vi.stubGlobal('fetch', fetcher);
  const queryClient = client();
  const tree = (researchDisabled = false) => (
    <QueryClientProvider client={queryClient}>
      <PublishedMarket
        overview={value.overview}
        onRefresh={vi.fn()}
        refreshing={false}
        onStrategy={vi.fn()}
        researchDisabled={researchDisabled}
        profileDisabled
      />
    </QueryClientProvider>
  );
  const view = render(tree());
  return { value, all, state, calls, fetcher, view, tree };
}

describe('all is a closed per-instrument preference, not data or permission', () => {
  it('accepts a saved stock all range and persists it independently across real mounts', () => {
    localStorage.setItem(
      STOCK_DAILY_VIEW_KEY,
      JSON.stringify({ version: 1, items: { [STOCK_DAILY_ID]: { range: 'all', showRows: true } } }),
    );
    const first = renderHook(() => useStockDailyPreferences(STOCK_DAILY_ID));
    expect(first.result.current[0]).toEqual({ range: 'all', showRows: true });
    act(() => first.result.current[1]({ range: '3m', showRows: false }));
    act(() => first.result.current[1]({ range: 'all', showRows: false }));
    first.unmount();
    const other = renderHook(() => useStockDailyPreferences('XSHG:601318'));
    expect(other.result.current[0]).toEqual({ range: '3m', showRows: false });
    other.unmount();
    const again = renderHook(() => useStockDailyPreferences(STOCK_DAILY_ID));
    expect(again.result.current[0]).toEqual({ range: 'all', showRows: false });
    expect(JSON.parse(localStorage.getItem(STOCK_DAILY_VIEW_KEY)!).items).toEqual({
      [STOCK_DAILY_ID]: { range: 'all', showRows: false },
    });
    expect(localStorage.getItem(ETF_KEY)).toBeNull();
  });

  it('accepts ETF all without importing that preference into the stock namespace', () => {
    const id = 'TEST:ALL_ETF';
    localStorage.setItem(
      ETF_KEY,
      JSON.stringify({
        version: 1,
        items: { [id]: { range: 'all', showMa: false, showSource: true } },
      }),
    );
    const first = renderHook(() => useInstrumentPreferences(id));
    expect(first.result.current[0]).toEqual({ range: 'all', showMa: false, showSource: true });
    act(() => first.result.current[1]((previous) => ({ ...previous, range: '1y' })));
    act(() => first.result.current[1]((previous) => ({ ...previous, range: 'all' })));
    first.unmount();
    const other = renderHook(() => useInstrumentPreferences('TEST:OTHER_ETF'));
    expect(other.result.current[0].range).toBe('3m');
    other.unmount();
    const again = renderHook(() => useInstrumentPreferences(id));
    expect(again.result.current[0]).toEqual({ range: 'all', showMa: false, showSource: true });
    expect(localStorage.getItem(STOCK_DAILY_VIEW_KEY)).toBeNull();
  });

  it('rejects genuinely unknown saved ranges in both namespaces', () => {
    const id = 'TEST:UNKNOWN_ETF';
    localStorage.setItem(
      ETF_KEY,
      JSON.stringify({
        version: 1,
        items: { [id]: { range: 'forever', showMa: true, showSource: true } },
      }),
    );
    localStorage.setItem(
      STOCK_DAILY_VIEW_KEY,
      JSON.stringify({
        version: 1,
        items: { [STOCK_DAILY_ID]: { range: 'forever', showRows: true } },
      }),
    );
    const view = renderHook(() => ({
      etf: useInstrumentPreferences(id),
      stock: useStockDailyPreferences(STOCK_DAILY_ID),
    }));
    expect(view.result.current.etf[0]).toEqual({ range: '3m', showMa: true, showSource: false });
    expect(view.result.current.stock[0]).toEqual({ range: '3m', showRows: false });
  });
});

describe('ETF all request keeps the original wire admission', () => {
  it('sends exactly all and the fixed context, preserving signal and server MA', async () => {
    const f = publishedFixture('TEST:ALL_WIRE');
    const fetcher = vi.fn().mockResolvedValue(jsonResponse(f.barResponse));
    vi.stubGlobal('fetch', fetcher);
    const controller = new AbortController();
    const value = await getPublishedBars(
      f.instrument.id,
      'fixture',
      f.context.id,
      'all',
      controller.signal,
    );
    const url = new URL(String(fetcher.mock.calls[0][0]), 'http://localhost');
    expect([...url.searchParams]).toEqual([
      ['view_context', f.context.id],
      ['interval', 'all'],
    ]);
    expect(fetcher).toHaveBeenCalledWith(
      expect.any(String),
      expect.objectContaining({ signal: controller.signal, cache: 'no-store' }),
    );
    expect(value.items).toEqual(f.barResponse.items);
    expect(value.view_context).toEqual(f.context);
  });

  it('rejects unknown runtime ranges before any fetch rather than using a cast as admission', async () => {
    const f = publishedFixture();
    const fetcher = vi.fn().mockImplementation(async () => jsonResponse(f.barResponse));
    vi.stubGlobal('fetch', fetcher);
    for (const value of ['forever', 'ALL', 'all ', '', null, 1, { toString: () => 'all' }]) {
      await expect(
        getPublishedBars(f.instrument.id, 'fixture', f.context.id, value as '3m'),
      ).rejects.toMatchObject({ code: 'INVALID_RESPONSE' });
    }
    expect(fetcher).not.toHaveBeenCalled();
  });

  it('keeps an all request cancellation as the original abort rather than a wire error', async () => {
    const f = publishedFixture();
    const controller = new AbortController();
    controller.abort(new DOMException('Synthetic cancellation', 'AbortError'));
    const fetcher = vi.fn().mockRejectedValue(controller.signal.reason);
    vi.stubGlobal('fetch', fetcher);
    await expect(
      getPublishedBars(f.instrument.id, 'fixture', f.context.id, 'all', controller.signal),
    ).rejects.toBe(controller.signal.reason);
    expect(fetcher).toHaveBeenCalledWith(
      expect.any(String),
      expect.objectContaining({ signal: controller.signal }),
    );
  });

  it('accepts a single published sample without fabricating MA warm-up points', async () => {
    const f = publishedFixture();
    const item = { ...f.barResponse.items.at(-1)!, ma5: null, ma20: null };
    const single = { ...f.barResponse, items: [item] };
    single.coverage = etfCoverageFixture(single, f.overview.provenance);
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(jsonResponse(single)));
    const response = await getPublishedBars(f.instrument.id, 'fixture', f.context.id, 'all');
    expect(response.items).toEqual([item]);
    expect(response.next_cursor).toBeNull();
  });
});

describe('current stock fact all is local and bounded by its original contract', () => {
  it('starts at 3m, selects every saved 2026 row, and returns through 1y and 3m without GETs', async () => {
    const source = stock();
    await screen.findByRole('img', { name: '已验快照测试图' });
    const section = screen.getByRole('region', { name: '股票日线走势' });
    expect(within(section).getByRole('button', { name: '3 月' })).toHaveAttribute(
      'aria-pressed',
      'true',
    );
    expect(chartBars()).toHaveLength(2);
    const original = stockDailyFixture();
    const quote = screen.getByRole('region', { name: '当前股票' }).textContent;
    const count = source.fetcher.mock.calls.length;
    fireEvent.click(within(section).getByRole('button', { name: '全部已接入' }));
    expect(chartBars()).toEqual(
      original.snapshot.fact.rows.map((row) => ({ date: row.date, close: Number(row.close) })),
    );
    expect(identity().at(-1)).toBe('all');
    expect(section.querySelector('.chart-range-coverage')).toHaveTextContent('仅指当前已核验快照');
    expect(section.querySelector('.chart-range-coverage')).toHaveTextContent('2026-01-05');
    expect(section.querySelector('.chart-range-coverage')).toHaveTextContent('2026-10-20');
    expect(section.querySelector('.chart-range-coverage')).toHaveTextContent('3 条');
    expect(section.querySelector('.chart-range-coverage')!.querySelectorAll('time')).toHaveLength(
      2,
    );
    for (const [label, range, rows] of [
      ['1 年', '1y', 3],
      ['3 月', '3m', 2],
      ['全部已接入', 'all', 3],
    ] as const) {
      fireEvent.click(within(section).getByRole('button', { name: label }));
      expect(chartBars()).toHaveLength(rows);
      expect(identity().at(-1)).toBe(range);
    }
    expect(source.fetcher).toHaveBeenCalledTimes(count);
    expect(screen.getByRole('region', { name: '当前股票' }).textContent).toBe(quote);
    expect(within(section).getByRole('button', { name: '全部已接入' })).toHaveAttribute(
      'data-range',
      'all',
    );
  });

  it('honors saved all on a fresh mount without loading another data range', async () => {
    localStorage.setItem(
      STOCK_DAILY_VIEW_KEY,
      JSON.stringify({
        version: 1,
        items: { [STOCK_DAILY_ID]: { range: 'all', showRows: false } },
      }),
    );
    const source = stock();
    await screen.findByRole('img', { name: '已验快照测试图' });
    expect(chartBars()).toHaveLength(3);
    expect(
      source.fetcher.mock.calls.filter(([url]) => String(url).endsWith('/stock-daily')),
    ).toHaveLength(1);
    expect(identity().at(-1)).toBe('all');
  });

  it('does not turn a saved all preference into a plot when the stock is not collected', async () => {
    localStorage.setItem(
      STOCK_DAILY_VIEW_KEY,
      JSON.stringify({
        version: 1,
        items: { [STOCK_DAILY_ID]: { range: 'all', showRows: false } },
      }),
    );
    const source = stock(stockDailyEmpty());
    await screen.findByRole('heading', { name: '股票日线尚未收取' });
    expect(screen.queryByRole('img', { name: '已验快照测试图' })).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: '全部已接入' })).not.toBeInTheDocument();
    expect(document.querySelector('.chart-range-coverage')).toBeNull();
    expect(
      source.fetcher.mock.calls.filter(([url]) => String(url).endsWith('/stock-daily')),
    ).toHaveLength(1);
  });

  it.each([403, 503, 'invalid'] as const)(
    'does not revive an all-range plot after %s',
    async (failure) => {
      const source = stock();
      await screen.findByRole('img', { name: '已验快照测试图' });
      fireEvent.click(screen.getByRole('button', { name: '全部已接入' }));
      if (failure === 'invalid')
        source.state.body = { ...stockDailyFixture(), instrument_id: 'XSHG:OTHER' };
      else source.state.status = failure;
      fireEvent.click(screen.getByRole('button', { name: '重新读取股票日线' }));
      await screen.findByRole('heading', { name: '股票日线读取失败' });
      expect(screen.queryByRole('img', { name: '已验快照测试图' })).not.toBeInTheDocument();
      expect(document.querySelector('.chart-range-coverage')).toBeNull();
    },
  );
});

describe('published ETF all is one fixed-context server range, never a one-year alias', () => {
  it('requests all separately, preserves supplied MA and quote, and restores original ranges', async () => {
    const source = published();
    await screen.findByRole('img', { name: '已验快照测试图' });
    const section = screen.getByRole('region', { name: '日线走势' });
    expect(within(section).getByRole('button', { name: '3 月' })).toHaveAttribute(
      'aria-pressed',
      'true',
    );
    expect(chartBars()).toHaveLength(44);
    const quote = screen.getByRole('region', { name: '当前品种' }).textContent;
    fireEvent.click(within(section).getByRole('button', { name: '全部已接入' }));
    await waitFor(() => expect(chartBars()).toHaveLength(45));
    expect(chartBars()[0].date).toBe('2024-01-02');
    expect(JSON.parse(chart().getAttribute('data-averages')!)).toEqual({
      ma5: source.all.items.map((row) => (row.ma5 === null ? null : Number(row.ma5))),
      ma20: source.all.items.map((row) => (row.ma20 === null ? null : Number(row.ma20))),
    });
    expect(identity().at(-1)).toBe('all');
    expect(section.querySelector('.chart-range-coverage')).toHaveTextContent('仅指当前已核验快照');
    expect(section.querySelector('.chart-range-coverage')).toHaveTextContent('2024-01-02');
    expect(section.querySelector('.chart-range-coverage')).toHaveTextContent('45 条');
    expect(
      source.calls.filter(
        (url) => url.pathname.endsWith('/bars') && url.searchParams.get('interval') === 'all',
      ),
    ).toHaveLength(1);
    for (const [label, range] of [
      ['1 年', '1y'],
      ['3 月', '3m'],
    ] as const) {
      fireEvent.click(within(section).getByRole('button', { name: label }));
      await waitFor(() => expect(identity().at(-1)).toBe(range));
      expect(chartBars()).toHaveLength(44);
      expect(section.querySelector('.chart-range-coverage')).toBeNull();
    }
    expect(
      source.calls
        .filter((url) => url.pathname.endsWith('/bars'))
        .every((url) => url.searchParams.get('view_context') === source.value.context.id),
    ).toBe(true);
    expect(screen.getByRole('region', { name: '当前品种' }).textContent).toBe(quote);
    expect(within(section).getByRole('button', { name: '全部已接入' })).toHaveAttribute(
      'data-range',
      'all',
    );
  });

  it('does not turn all into research permission when MA display is withdrawn', async () => {
    const source = published();
    await screen.findByRole('img', { name: '已验快照测试图' });
    source.view.rerender(source.tree(true));
    fireEvent.click(screen.getByRole('button', { name: '全部已接入' }));
    await waitFor(() => expect(chartBars()).toHaveLength(45));
    expect(chart()).toHaveAttribute('data-show-ma', 'false');
    expect(
      screen.queryByRole('checkbox', { name: '显示价格参考均线 MA5 / MA20' }),
    ).not.toBeInTheDocument();
  });

  it.each([403, 503, 'invalid'] as const)(
    'does not substitute the prior 3m plot for rejected all %s',
    async (failure) => {
      const source = published();
      await screen.findByRole('img', { name: '已验快照测试图' });
      if (failure === 'invalid') source.state.invalid = true;
      else source.state.status = failure;
      fireEvent.click(screen.getByRole('button', { name: '全部已接入' }));
      await screen.findByRole('heading', { name: '日线走势读取失败' });
      expect(screen.queryByRole('img', { name: '已验快照测试图' })).not.toBeInTheDocument();
      expect(document.querySelector('.chart-range-coverage')).toBeNull();
      expect(
        source.calls.filter(
          (url) => url.pathname.endsWith('/bars') && url.searchParams.get('interval') === 'all',
        ),
      ).toHaveLength(1);
    },
  );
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
