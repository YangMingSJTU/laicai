import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { CatalogWatchlist } from './CatalogWatchlist';
import { StockMarket } from './StockMarket';
import { categoryFixture, createTestService, jsonResponse } from './api.test-support';
import { MARKET_BROWSER_KEY } from './browser-preferences';
import { STOCK_PROFILE_ID, stockProfileKey } from './stock-profile-api';
import {
  stockEmptyOverview,
  stockProfileFixture,
  STOCK_TEST_INSTRUMENT,
  stockUnavailable,
} from './stock-profile.test-support';

// These immutable display-contract tests retain their original one-GET boundary.
// The independent operational hook is exercised without mocks in StockProfileRefresh.test.tsx.
vi.mock('./use-stock-profile-refresh', () => ({
  useStockProfileRefresh: () => ({
    query: { isFetching: false, isError: false, refetch: vi.fn() },
    response: undefined,
    expired: false,
  }),
}));
// Preserve this immutable profile contract's original one-GET boundary. The
// new independent cash reader has real parsing/lifetime tests in its own suite.
vi.mock('./StockCashEvidence', () => ({ StockCashEvidence: () => null }));

afterEach(() => {
  vi.unstubAllGlobals();
  localStorage.clear();
  window.history.replaceState(null, '', '/');
});
function mount(disabled = false) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  const view = (withdrawn: boolean) => (
    <QueryClientProvider client={client}>
      <StockMarket instrument={STOCK_TEST_INSTRUMENT} disabled={withdrawn} />
      <div aria-label="独立区域">ETF观察不变</div>
    </QueryClientProvider>
  );
  const result = render(view(disabled));
  return { client, ...result, update: (withdrawn: boolean) => result.rerender(view(withdrawn)) };
}
function service() {
  const state = { status: 200, body: stockProfileFixture() as unknown };
  const fetch = vi.fn<(input: RequestInfo | URL, init?: RequestInit) => Promise<Response>>(
    async () => jsonResponse(state.body, state.status),
  );
  vi.stubGlobal('fetch', fetch);
  return { state, fetch };
}
const stock = () => screen.getByRole('region', { name: '当前股票' });
describe('stock profile same-page reading', () => {
  it('keeps the core full and explicit without a pretend history chart or current dividend yield', async () => {
    const source = service();
    mount();
    expect(await screen.findByText('1,324.97')).toBeVisible();
    expect(within(stock()).getByText('2026-10-19 盘后收盘')).toBeVisible();
    expect(within(stock()).getByText('20.34')).toBeVisible();
    expect(within(stock()).getByText('6.59')).toBeVisible();
    expect(within(stock()).getByText('28.02423')).toBeVisible();
    expect(within(stock()).getByText('TTM 股息率')).toBeVisible();
    expect(within(stock()).getByText('待核验')).toBeVisible();
    expect(screen.getByRole('region', { name: '公司与股本' })).toHaveTextContent('125,008.16 万股');
    const financials = screen.getByRole('region', { name: '报告期财务' });
    expect(financials).toHaveTextContent('2026 Q2');
    expect(financials).toHaveTextContent('922.78');
    expect(financials).toHaveTextContent('460.33');
    expect(financials).toHaveTextContent('主营业务收入');
    expect(financials).toHaveTextContent('2026-06-30');
    expect(financials).toHaveTextContent('2026-08-15');
    expect(screen.getByRole('region', { name: '分红记录' })).toHaveTextContent('5 / 来源报告 9 条');
    expect(screen.queryByRole('img')).toBeNull();
    expect(screen.queryByRole('heading', { name: '仅行情' })).toBeNull();
    expect(screen.queryByText('归母净利润')).toBeNull();
    expect(screen.queryByRole('button', { name: /策略|模拟/ })).toBeNull();
    const navigation = screen.getByRole('navigation', { name: '股票本页内容' });
    const chart = screen.getByRole('region', { name: '股票日线走势' });
    const layout = stock().parentElement!;
    expect(layout).toHaveClass('stock-core-layout');
    expect(Array.from(layout.children)).toEqual([stock(), navigation, chart]);
    expect(source.fetch).toHaveBeenCalledTimes(1);
  });
  it('shows EPS TTM and average ROE with exact original values in the existing report-period section', async () => {
    const source = service();
    mount();
    await screen.findByText('1,324.97');
    const section = within(screen.getByRole('region', { name: '报告期财务' }));
    expect(section.getByText('65.1429')).toBeVisible();
    expect(section.getByText('17.95')).toBeVisible();
    expect(section.getByText('每股收益 EPS TTM')).toBeVisible();
    expect(section.getByText('平均净资产收益率 ROE')).toBeVisible();
    expect(section.getByText('平均口径 · 非加权、非年化')).toBeVisible();
    fireEvent.click(section.getByText('展开原值与财务口径'));
    expect(section.getByText('65.142936 元/股')).toBeVisible();
    expect(section.getByText('0.179543')).toBeVisible();
    expect(section.getByText(/不用于重算当日PE/)).toBeVisible();
    expect(source.fetch).toHaveBeenCalledTimes(1);
    expect(within(stock()).getByText('20.34')).toBeVisible();
  });
  it.each([
    ['-2.125', '-0.074617', '-2.125', '-7.46'],
    ['0', '0', '0', '0'],
    ['0.000000000001', '-0.000000000001', '0.000000000001', '-0.0000000001'],
  ])(
    'renders signed or small values without turning them into unknown: %s / %s',
    async (eps, roe, epsText, roeText) => {
      const source = service();
      const dto = stockProfileFixture();
      dto.profile.financials.eps_ttm.value = eps;
      dto.profile.financials.roe_average.value = roe;
      source.state.body = dto;
      mount();
      await screen.findByText('1,324.97');
      const section = within(screen.getByRole('region', { name: '报告期财务' }));
      expect(section.getAllByText(epsText).length).toBeGreaterThan(0);
      expect(section.getAllByText(roeText).length).toBeGreaterThan(0);
    },
  );
  it('shows source omissions as unknown while keeping the other financial values', async () => {
    const source = service();
    const dto = stockProfileFixture();
    dto.profile.financials.eps_ttm = { value: null, unknown_reason: 'not_reported' };
    dto.profile.financials.roe_average = { value: null, unknown_reason: 'not_reported' };
    source.state.body = dto;
    mount();
    await screen.findByText('1,324.97');
    const section = within(screen.getByRole('region', { name: '报告期财务' }));
    for (const label of ['每股收益 EPS TTM', '平均净资产收益率 ROE']) {
      const metric = within(section.getByText(label).closest('div')!);
      expect(metric.getByText('—')).toBeVisible();
      expect(metric.getByText('来源未提供')).toBeVisible();
    }
    expect(section.getAllByText('来源未提供')).toHaveLength(2);
    expect(section.getByText('922.78')).toBeVisible();
  });
  it('labels current projections as source reports, never implementation or payment confirmation', async () => {
    const source = service();
    source.state.body = stockProfileFixture();
    mount();
    await screen.findByText('1,324.97');
    const records = screen.getByRole('region', { name: '分红记录' });
    expect(records).toHaveTextContent('来源报告');
    expect(records).toHaveTextContent('实施与支付状态未核验');
    expect(document.body).not.toHaveTextContent('已实施');
    expect(within(stock()).getByText('28.02423')).toBeVisible();
    expect(within(stock()).getByText('2026-06-26 除息')).toBeVisible();
    expect(screen.getByRole('link', { name: '分红记录' })).toHaveAttribute(
      'href',
      '#stock-distributions',
    );
    fireEvent.click(screen.getByText('展开分红日期、税务与覆盖说明'));
    expect(records).toHaveTextContent('来源报告不等于实施或支付确认');
    expect(records).toHaveTextContent('TTM股息率保持未知');
    expect(document.body).not.toHaveTextContent('到账成功');
  });
  it('renders all five same-day current source rows without date-key deduplication', async () => {
    const source = service();
    const payload = stockProfileFixture();
    payload.profile.distributions.records[1] = { ...payload.profile.distributions.records[0] };
    source.state.body = payload;
    mount();
    await screen.findByText('1,324.97');
    const records = screen.getByRole('region', { name: '分红记录' });
    expect(records.querySelectorAll('article')).toHaveLength(5);
    expect(within(records).getAllByText('2026-06-26')).toHaveLength(2);
  });
  it('opens current evidence and original snapshot separately inline with controlled links', async () => {
    const source = service();
    mount();
    await screen.findByText('1,324.97');
    const sources = screen.getByRole('region', { name: '股票资料来源' });
    expect(sources).toHaveTextContent('原始资料快照收取');
    expect(sources).toHaveTextContent('最近来源收取');
    expect(sources).toHaveTextContent('15:00:00');
    expect(sources).toHaveTextContent('16:00:00');
    fireEvent.click(screen.getByText('展开最近收取依据与指纹'));
    const current = screen.getByText('展开最近收取依据与指纹').closest('details')!;
    expect(current).toHaveAttribute('open');
    expect(current).toHaveTextContent('15:59:00');
    expect(current).not.toHaveTextContent('14:59:00');
    expect(current.querySelectorAll('.stock-evidence-list > div')).toHaveLength(7);
    expect(within(current).getByText('c'.repeat(64))).toBeVisible();
    fireEvent.click(screen.getByText('展开原始快照与原始依据'));
    const original = screen.getByText('展开原始快照与原始依据').closest('details')!;
    expect(original).toHaveTextContent('14:59:00');
    expect(original).not.toHaveTextContent('15:59:00');
    expect(within(original).getByText('a'.repeat(64))).toBeVisible();
    expect(screen.queryByRole('dialog')).toBeNull();
    expect(
      screen.getAllByRole('link').filter((link) => !link.getAttribute('href')?.startsWith('#')),
    ).toHaveLength(1);
    expect(screen.getByRole('link', { name: '上海证券交易所' })).toHaveAttribute(
      'href',
      'https://www.sse.com.cn',
    );
    expect(source.fetch).toHaveBeenCalledTimes(1);
  });
  it('keeps stock-specific units and missing dividend dates explicit while expanding details', async () => {
    service();
    mount();
    await screen.findByText('1,324.97');
    fireEvent.click(screen.getByText('展开原值与财务口径'));
    expect(screen.getByText('92,278,072,083.21 元人民币')).toBeVisible();
    expect(screen.getByText('46,033,330,566.78 元人民币')).toBeVisible();
    expect(screen.getByText('3,972,894 股 / 0.3178%')).toBeVisible();
    expect(screen.queryByText(/31.78%/)).toBeNull();
    fireEvent.click(screen.getByText('展开分红日期、税务与覆盖说明'));
    expect(screen.getByText(/来源未提供公告日和派息日/)).toBeVisible();
    expect(screen.getByText(/不触发模拟账户现金入账/)).toBeVisible();
    expect(screen.getByLabelText('独立区域')).toHaveTextContent('ETF观察不变');
  });
  it('never turns a small positive accepted price, PE or per-share distribution into zero', async () => {
    const source = service(),
      payload = stockProfileFixture();
    payload.profile.quote.close.value = '0.000000000001';
    payload.profile.quote.pe_ttm.value = '0.000000000001';
    payload.profile.distributions.records[0].gross_cash_per_share = '0.000000000001';
    source.state.body = payload;
    mount();
    await waitFor(() => expect(within(stock()).getAllByText('0.000000000001')).toHaveLength(3));
    expect(within(stock()).queryByText('0.00', { exact: true })).toBeNull();
  });
  it('keeps every digit of the accepted price bound available for narrow-screen wrapping', async () => {
    const source = service(),
      payload = stockProfileFixture();
    payload.profile.quote.close.value = '100000000000000000000';
    source.state.body = payload;
    mount();
    const price = await within(stock()).findByText('100,000,000,000,000,000,000');
    expect(price.closest('.stock-primary-price')).not.toBeNull();
    expect(price).toBeVisible();
    expect(price).not.toHaveAttribute('title');
    expect(within(stock()).getByText('2026-10-19 盘后收盘')).toBeVisible();
  });
  it('accepts an empty profile without borrowing ETF fixtures or calling other endpoints', async () => {
    const source = service();
    source.state.body = stockUnavailable();
    mount();
    expect(await screen.findByRole('heading', { name: '股票资料尚未就绪' })).toBeVisible();
    expect(screen.queryByText('1,324.97')).toBeNull();
    const company = screen.getByRole('region', { name: '公司与股本' });
    expect(company).toHaveTextContent(STOCK_TEST_INSTRUMENT.name);
    expect(company).toHaveTextContent('独立精确股本尚未就绪');
    expect(screen.queryByRole('region', { name: '报告期财务' })).toBeNull();
    expect(screen.getByRole('link', { name: '公司与股本' })).toHaveAttribute(
      'href',
      '#stock-company',
    );
    expect(source.fetch).toHaveBeenCalledTimes(1);
  });
  it('keeps the explicit trade-day snapshot on 503 and retries only this GET', async () => {
    const source = service();
    const { client } = mount();
    await screen.findByText('1,324.97');
    source.state.status = 503;
    fireEvent.click(screen.getByRole('button', { name: '重新读取股票资料' }));
    expect(await screen.findByRole('heading', { name: '股票资料重新读取未完成' })).toBeVisible();
    expect(screen.getByText('1,324.97')).toBeVisible();
    expect(client.getQueryData(stockProfileKey(STOCK_PROFILE_ID))).toBeDefined();
    source.state.status = 200;
    fireEvent.click(screen.getByRole('button', { name: '重试股票资料' }));
    await waitFor(() =>
      expect(screen.queryByRole('heading', { name: '股票资料重新读取未完成' })).toBeNull(),
    );
    expect(source.fetch).toHaveBeenCalledTimes(3);
    expect(
      source.fetch.mock.calls.every(([input]) => String(input).endsWith('/stock-profile')),
    ).toBe(true);
  });
  it.each([403, 404, 'invalid'] as const)(
    'withdraws all displayed stock facts on %s without changing other content',
    async (status) => {
      const source = service();
      const { client } = mount();
      await screen.findByText('1,324.97');
      client.setQueryData(
        [...stockProfileKey(STOCK_PROFILE_ID), 'other-observer'],
        stockProfileFixture(),
      );
      source.state.status = status === 'invalid' ? 200 : status;
      if (status === 'invalid')
        source.state.body = { ...stockProfileFixture(), quality: { reason: 'raw=SECRET' } };
      fireEvent.click(screen.getByRole('button', { name: '重新读取股票资料' }));
      expect(await screen.findByRole('heading', { name: '股票资料读取失败' })).toBeVisible();
      expect(screen.queryByText('1,324.97')).toBeNull();
      if (status === 403) {
        expect(screen.queryByRole('region', { name: '分红记录' })).toBeNull();
      } else {
        const distributionRoot = screen.getByRole('region', { name: '分红记录' });
        expect(within(distributionRoot).getByRole('heading', { name: '分红记录' })).toBeVisible();
        expect(distributionRoot.querySelectorAll('.stock-distribution-list article')).toHaveLength(
          0,
        );
      }
      expect(client.getQueryData(stockProfileKey(STOCK_PROFILE_ID))).toBeUndefined();
      expect(
        client.getQueryData([...stockProfileKey(STOCK_PROFILE_ID), 'other-observer']),
      ).toBeUndefined();
      expect(document.body).not.toHaveTextContent('SECRET');
      expect(screen.getByLabelText('独立区域')).toHaveTextContent('ETF观察不变');
    },
  );
  it('capability withdrawal cancels an outstanding read and cannot resurrect old values', async () => {
    const source = service();
    const mounted = mount();
    await screen.findByText('1,324.97');
    let resolve!: (value: Response) => void;
    source.fetch.mockImplementationOnce(
      () =>
        new Promise<Response>((done) => {
          resolve = done;
        }),
    );
    fireEvent.click(screen.getByRole('button', { name: '重新读取股票资料' }));
    await waitFor(() => expect(source.fetch).toHaveBeenCalledTimes(2));
    mounted.update(true);
    expect(screen.getByRole('heading', { name: '股票资料展示已停用' })).toBeVisible();
    await act(async () => {
      resolve(jsonResponse(stockProfileFixture()));
    });
    expect(screen.queryByText('1,324.97')).toBeNull();
    expect(mounted.client.getQueryData(stockProfileKey(STOCK_PROFILE_ID))).toBeUndefined();
  });
  it('never sends a stock selection into ETF profile, refresh, bars, observations, experiment or strategy hooks', async () => {
    const fallback = createTestService();
    const calls: string[] = [];
    vi.stubGlobal('fetch', async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = new URL(String(input), 'http://localhost');
      calls.push(url.pathname);
      if (url.pathname === '/api/v1/market-categories')
        return jsonResponse(categoryFixture([STOCK_PROFILE_ID]));
      if (url.pathname === '/api/v1/instruments')
        return jsonResponse({
          items: [STOCK_TEST_INSTRUMENT],
          catalog_source: 'registered_catalog',
        });
      if (url.pathname.endsWith('/overview')) return jsonResponse(stockEmptyOverview());
      if (url.pathname.endsWith('/stock-profile')) return jsonResponse(stockProfileFixture());
      if (url.pathname === '/api/v1/watchlist') return jsonResponse({ items: [], total: 0 });
      return fallback.fetch(input, init);
    });
    const onStrategy = vi.fn();
    render(
      <QueryClientProvider
        client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}
      >
        <CatalogWatchlist onStrategy={onStrategy} />
      </QueryClientProvider>,
    );
    await screen.findByText('1,324.97');
    expect(screen.getByText(`${STOCK_PROFILE_ID} · 股票`)).toBeVisible();
    expect(screen.queryByRole('region', { name: '基金资料' })).toBeNull();
    expect(
      calls
        .filter((path) =>
          path.startsWith(`/api/v1/instruments/${encodeURIComponent(STOCK_PROFILE_ID)}/`),
        )
        .sort(),
    ).toEqual([
      `/api/v1/instruments/${encodeURIComponent(STOCK_PROFILE_ID)}/overview`,
      `/api/v1/instruments/${encodeURIComponent(STOCK_PROFILE_ID)}/stock-profile`,
    ]);
    expect(
      calls.some((path) =>
        /profile-refresh|\/bars|\/observations|market-experiment|market-strateg/.test(path),
      ),
    ).toBe(false);
    expect(onStrategy).not.toHaveBeenCalled();
  });
  it.each([
    ['stock', 'etf'],
    ['etf', 'stock'],
  ] as const)(
    'keeps the stock boundary when catalog=%s conflicts with empty overview=%s',
    async (catalogType, overviewType) => {
      const calls: string[] = [];
      const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
      if (overviewType === 'stock') {
        // A previously verified stock overview is already known before the conflicting directory loads.
        client.setQueryData(['service', 'v1', STOCK_PROFILE_ID, 'overview'], stockEmptyOverview());
      }
      let resolveProfile: ((response: Response) => void) | undefined;
      vi.stubGlobal('fetch', async (input: RequestInfo | URL) => {
        const url = new URL(String(input), 'http://localhost');
        calls.push(url.pathname);
        if (url.pathname === '/api/v1/market-categories')
          return jsonResponse(categoryFixture([STOCK_PROFILE_ID]));
        if (url.pathname === '/api/v1/instruments')
          return jsonResponse({
            items: [{ ...STOCK_TEST_INSTRUMENT, asset_type: catalogType }],
            catalog_source: 'registered_catalog',
          });
        if (url.pathname.endsWith('/overview')) {
          const overview = stockEmptyOverview();
          overview.instrument.asset_type = overviewType;
          return jsonResponse(overview);
        }
        if (url.pathname.endsWith('/stock-profile'))
          return new Promise<Response>((resolve) => {
            resolveProfile = resolve;
          });
        if (url.pathname === '/api/v1/watchlist') return jsonResponse({ items: [], total: 0 });
        return jsonResponse({ detail: { code: 'UNSUPPORTED_TEST_PATH' } }, 404);
      });
      render(
        <QueryClientProvider client={client}>
          <CatalogWatchlist onStrategy={vi.fn()} />
        </QueryClientProvider>,
      );
      await waitFor(() =>
        expect(client.getQueryData(['service', 'v1', STOCK_PROFILE_ID, 'overview'])).toMatchObject({
          instrument: { asset_type: overviewType },
        }),
      );
      // Wait until the conflicting overview has actually been accepted, not just until the initial catalog-only frame.
      expect(await screen.findByRole('region', { name: '当前股票' })).toBeVisible();
      await waitFor(() => expect(resolveProfile).toBeDefined());
      await act(async () => {
        resolveProfile!(jsonResponse(stockProfileFixture()));
      });
      expect(await screen.findByText('1,324.97')).toBeVisible();
      expect(screen.queryByRole('region', { name: '基金资料' })).toBeNull();
      expect(calls.filter((path) => /\/instruments\//.test(path)).sort()).toEqual(
        overviewType === 'stock'
          ? [`/api/v1/instruments/${encodeURIComponent(STOCK_PROFILE_ID)}/stock-profile`]
          : [
              `/api/v1/instruments/${encodeURIComponent(STOCK_PROFILE_ID)}/overview`,
              `/api/v1/instruments/${encodeURIComponent(STOCK_PROFILE_ID)}/stock-profile`,
            ],
      );
    },
  );
  it('switches from stock back to ETF without sharing profile data or rewriting saved memberships', async () => {
    const fallback = createTestService(),
      calls: string[] = [];
    localStorage.setItem(
      MARKET_BROWSER_KEY,
      JSON.stringify({
        version: 1,
        categoryId: 'a-shares',
        categories: {
          'a-shares': {
            instrumentId: STOCK_PROFILE_ID,
            query: '',
            scope: 'all',
            watchlistCategory: 'current',
          },
        },
      }),
    );
    vi.stubGlobal('fetch', async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = new URL(String(input), 'http://localhost');
      calls.push(`${init?.method ?? 'GET'} ${url.pathname}`);
      if (url.pathname === '/api/v1/market-categories')
        return jsonResponse(categoryFixture([STOCK_PROFILE_ID, 'XSHG:510300']));
      if (url.pathname === '/api/v1/instruments') {
        const base = await fallback.fetch(input, init);
        const payload = await base.json();
        return jsonResponse({ ...payload, items: [STOCK_TEST_INSTRUMENT, ...payload.items] });
      }
      if (url.pathname.includes('600519') && url.pathname.endsWith('/overview'))
        return jsonResponse(stockEmptyOverview());
      if (url.pathname.endsWith('/stock-profile')) return jsonResponse(stockProfileFixture());
      return fallback.fetch(input, init);
    });
    render(
      <QueryClientProvider
        client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}
      >
        <CatalogWatchlist onStrategy={vi.fn()} />
      </QueryClientProvider>,
    );
    await screen.findByText('1,324.97');
    fireEvent.click(screen.getByRole('button', { name: '展开品种与自选' }));
    fireEvent.click(await screen.findByRole('button', { name: /查看 测试.*510300/ }));
    await screen.findByRole('heading', { name: '真实行情还没有就绪' });
    expect(screen.queryByText('1,324.97')).toBeNull();
    expect(calls.some((call) => call.startsWith('PUT ') || call.startsWith('DELETE '))).toBe(false);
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
