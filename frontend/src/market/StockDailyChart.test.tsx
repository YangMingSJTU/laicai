import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { act, cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { StockMarket } from './StockMarket';
import { stockDailyEmpty, stockDailyFixture, stockDailyResponse } from './stock-daily.test-support';
import { STOCK_DAILY_ID, stockDailyKey } from './stock-daily-api';
import { stockCoverageFixture } from './market-coverage.test-support';
import { stockProfileKey } from './stock-profile-api';
import {
  STOCK_TEST_INSTRUMENT,
  stockProfileFixture,
  stockUnavailable,
} from './stock-profile.test-support';
import { jsonResponse } from './api.test-support';
import type { Instrument } from './api';
const stockStyles = readFileSync(resolve(process.cwd(), 'src/market/stock-profile.css'), 'utf8');
const plotFault = vi.hoisted(() => ({ render: false }));
// Preserve the original daily/profile request oracle; cash has real integration tests.
vi.mock('./StockCashEvidence', () => ({ StockCashEvidence: () => null }));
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
vi.mock('./PriceChart', () => ({
  default: (props: {
    bars: { date: string; close: number }[];
    showMa: boolean;
    precision: number;
    dataLabel: string;
    currency: string;
    viewIdentity?: string;
  }) => {
    if (plotFault.render) throw new Error('PRIVATE_RENDER_DIAGNOSTIC');
    return (
      <div
        role="img"
        aria-label="股票收盘价折线"
        data-testid="stock-price-chart"
        data-bars={JSON.stringify(props.bars)}
        data-ma={String(props.showMa)}
        data-label={props.dataLabel}
        data-currency={props.currency}
        data-view-identity={props.viewIdentity}
      />
    );
  },
}));
const clients: QueryClient[] = [];
afterEach(() => {
  cleanup();
  clients.splice(0).forEach((client) => client.clear());
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
  plotFault.render = false;
  localStorage.clear();
});
function instrument(enabled = true): Instrument {
  const value = structuredClone(STOCK_TEST_INSTRUMENT);
  value.capabilities.daily_bars = enabled
    ? { status: 'available', reason_code: 'STOCK_DAILY_DISPLAY_VERIFIED', reason: '独立日线展示' }
    : { status: 'disabled', reason_code: 'STOCK_DAILY_ACCESS_WITHDRAWN', reason: '操作方已撤回' };
  return value;
}
function service() {
  const state = {
    daily: stockDailyFixture() as unknown,
    dailyStatus: 200,
    profile: stockProfileFixture() as unknown,
    profileStatus: 200,
  };
  const fetcher = vi.fn(async (input: RequestInfo | URL) => {
    const url = new URL(String(input), 'http://localhost');
    if (url.pathname.endsWith('/stock-daily'))
      return stockDailyResponse(state.daily, state.dailyStatus);
    if (url.pathname.endsWith('/stock-profile'))
      return jsonResponse(state.profile, state.profileStatus);
    throw new Error('Unexpected test request');
  });
  vi.stubGlobal('fetch', fetcher);
  return { state, fetcher };
}
function mount(enabled = true, profileDisabled = false) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  clients.push(client);
  const tree = (dailyEnabled: boolean, profileOff: boolean) => (
    <QueryClientProvider client={client}>
      <StockMarket instrument={instrument(dailyEnabled)} disabled={profileOff} />
    </QueryClientProvider>
  );
  const view = render(tree(enabled, profileDisabled));
  return {
    ...view,
    client,
    update: (dailyEnabled: boolean, profileOff = false) =>
      view.rerender(tree(dailyEnabled, profileOff)),
  };
}
const core = () => screen.getByRole('region', { name: '当前股票' });
const chart = () => screen.getByRole('region', { name: '股票日线走势' });
const dailyCalls = (fetcher: ReturnType<typeof service>['fetcher']) =>
  fetcher.mock.calls.filter(([input]) => String(input).includes('/stock-daily'));

describe('independent daily facts on the same stock page', () => {
  it('binds stock chart view identity to its fact and range, not a newer receipt', async () => {
    service();
    const view = mount();
    const identity = () => screen.getByTestId('stock-price-chart');
    const expected = (snapshot = 'a'.repeat(64), range = '3m') =>
      JSON.stringify(['stock-daily', 'real', STOCK_DAILY_ID, snapshot, range]);
    expect(await screen.findByTestId('stock-price-chart')).toHaveAttribute(
      'data-view-identity',
      expected(),
    );
    const receiptOnly = stockDailyFixture();
    receiptOnly.receipt.id = 'c'.repeat(64);
    receiptOnly.receipt.ordinal = 2;
    act(() => view.client.setQueryData(stockDailyKey(STOCK_DAILY_ID), receiptOnly));
    fireEvent.click(within(chart()).getByText('展开日线来源、时点与完整指纹'));
    expect(await within(chart()).findByText(receiptOnly.receipt.id, { exact: true })).toBeVisible();
    expect(identity()).toHaveAttribute('data-view-identity', expected());
    fireEvent.click(within(chart()).getByRole('button', { name: '1 月' }));
    expect(identity()).toHaveAttribute('data-view-identity', expected(undefined, '1m'));
    const next = stockDailyFixture();
    next.snapshot.id = 'd'.repeat(64);
    next.receipt.snapshot_id = next.snapshot.id;
    act(() => view.client.setQueryData(stockDailyKey(STOCK_DAILY_ID), next));
    await waitFor(() =>
      expect(identity()).toHaveAttribute('data-view-identity', expected(next.snapshot.id, '1m')),
    );
  });
  it('keeps one quote, navigation and chart in reading order with full daily metrics after the plot', async () => {
    const { fetcher } = service();
    mount();
    const picture = await screen.findByTestId('stock-price-chart');
    const quote = core();
    const navigation = screen.getByRole('navigation', { name: '股票本页内容' });
    const daily = chart();
    const layout = quote.parentElement!;
    expect(layout).toHaveClass('stock-core-layout');
    expect(Array.from(layout.children)).toEqual([quote, navigation, daily]);
    expect(screen.getAllByTestId('stock-price-chart')).toHaveLength(1);
    const metrics = daily.querySelector('.stock-daily-metrics')!;
    expect(picture.compareDocumentPosition(metrics) & Node.DOCUMENT_POSITION_FOLLOWING).not.toBe(0);
    expect(metrics.closest('details')).toBeNull();
    expect(Array.from(metrics.querySelectorAll('dt'), (item) => item.textContent)).toEqual([
      '开盘',
      '最高 / 最低',
      '成交量',
      '成交额',
    ]);
    expect(within(metrics as HTMLElement).getByText('5,200,000,000.12')).toBeVisible();
    expect(within(metrics as HTMLElement).getByText('元人民币')).toBeVisible();
    expect(within(quote).getByText('2026-10-20 独立日线收盘')).toBeVisible();
    expect(within(quote).getAllByText('资料日期 2026-10-19')).toHaveLength(2);
    expect(within(quote).getByText('28.02423')).toBeVisible();
    expect(within(quote).getByText('待核验')).toBeVisible();
    expect(fetcher).toHaveBeenCalledTimes(2);
  });
  it('scopes the wide core grid without shrinking prices, chart height or range touch targets', () => {
    expect(stockStyles).toMatch(
      /@media\s*\(min-width:\s*1280px\)\s*\{\s*\.stock-core-layout\s*\{\s*grid-template-columns:\s*340px minmax\(0,\s*1fr\);\s*grid-template-areas:\s*'quote nav'\s*'quote chart';/,
    );
    expect(stockStyles).toMatch(
      /\.stock-core-layout \.stock-quote-bottom\s*\{\s*grid-template-columns:\s*minmax\(0,\s*1fr\);/,
    );
    expect(stockStyles).toMatch(
      /\.stock-core-layout \.stock-core-metrics\s*\{\s*grid-template-columns:\s*repeat\(2,\s*minmax\(0,\s*1fr\)\);/,
    );
    expect(stockStyles).toMatch(
      /\.stock-daily-chart \.price-chart\s*\{\s*height:\s*302px;\s*min-height:\s*302px;/,
    );
    expect(stockStyles).toMatch(
      /\.stock-daily-tools \.segmented button\s*\{\s*min-height:\s*44px;/,
    );
    expect(stockStyles).toMatch(/\.stock-primary-price > strong\s*\{[^}]*font-size:\s*42px;/);
    expect(stockStyles).toMatch(/\.stock-core-metrics dd\s*\{[^}]*font-size:\s*23px;/);
    expect(stockStyles).toMatch(
      /\.stock-core-metrics \.stock-unavailable-value\s*\{\s*font-size:\s*19px;/,
    );
  });
  it('gives the full unabridged amount its own narrow-screen row while retaining its currency', async () => {
    service();
    mount();
    const amount = await within(chart()).findByText('5,200,000,000.12', { exact: true });
    const metric = amount.closest('dl')!.lastElementChild!;
    expect(within(metric as HTMLElement).getByText('成交额', { exact: true })).toBeVisible();
    expect(metric).toContainElement(amount);
    expect(within(metric as HTMLElement).getByText('元人民币', { exact: true })).toBeVisible();
    expect(metric.querySelector('dd')).toHaveTextContent('5,200,000,000.12元人民币');
    expect(stockStyles).toMatch(
      /@media\s*\(max-width:\s*480px\)\s*\{\s*(?:[^{}]+\{[^{}]*\}\s*)*?\.stock-daily-metrics\s*>\s*div:last-child\s*\{\s*grid-column:\s*1\s*\/\s*-1;/,
    );
  });
  it('refreshes the primary price from the header when profile is disabled, reading only daily facts', async () => {
    const source = service();
    mount(true, true);
    await within(core()).findByText('1,330');
    const next = stockDailyFixture();
    next.snapshot.id = '4'.repeat(64);
    next.receipt.id = '5'.repeat(64);
    next.receipt.snapshot_id = next.snapshot.id;
    Object.assign(next.snapshot.fact.rows[2], { high: '1341', close: '1340' });
    next.coverage = stockCoverageFixture(next);
    source.state.daily = next;
    const button = within(core()).getByRole('button', { name: '重新读取股票日线' });
    expect(button).toBeEnabled();
    fireEvent.click(button);
    expect(await within(core()).findByText('1,340')).toBeVisible();
    expect(
      JSON.parse((await screen.findByTestId('stock-price-chart')).getAttribute('data-bars')!).at(
        -1,
      ),
    ).toEqual({ date: '2026-10-20', close: 1340 });
    fireEvent.click(within(chart()).getByText('展开日线来源、时点与完整指纹'));
    expect(
      within(
        within(chart()).getByText('展开日线来源、时点与完整指纹').closest('details')!,
      ).getByText(next.snapshot.id, { exact: true }),
    ).toBeVisible();
    expect(source.fetcher).toHaveBeenCalledTimes(2);
    expect(
      source.fetcher.mock.calls.every(([input]) => String(input).endsWith('/stock-daily')),
    ).toBe(true);
  });
  it('refreshes daily and profile GETs together from the header without collecting or changing their cutoffs', async () => {
    const source = service();
    mount();
    await within(core()).findByText('1,330');
    const next = stockDailyFixture();
    Object.assign(next.snapshot.fact.rows[2], { high: '1341', close: '1340' });
    source.state.daily = next;
    const profile = stockProfileFixture();
    profile.profile.quote.pe_ttm.value = '21.11';
    source.state.profile = profile;
    fireEvent.click(within(core()).getByRole('button', { name: '重新读取股票日线与资料' }));
    expect(await within(core()).findByText('1,340')).toBeVisible();
    expect(await within(core()).findByText('21.11')).toBeVisible();
    expect(within(core()).getAllByText('资料日期 2026-10-19')).toHaveLength(2);
    expect(source.fetcher).toHaveBeenCalledTimes(4);
    expect(dailyCalls(source.fetcher)).toHaveLength(2);
    expect(
      source.fetcher.mock.calls.filter(([input]) => String(input).endsWith('/stock-profile')),
    ).toHaveLength(2);
    expect(
      JSON.parse((await screen.findByTestId('stock-price-chart')).getAttribute('data-bars')!).at(-1)
        .close,
    ).toBe(1340);
  });
  it('contains a loaded plot rendering failure without losing price, metrics or provenance', async () => {
    vi.spyOn(console, 'error').mockImplementation(() => {});
    plotFault.render = true;
    const source = service();
    mount();
    expect(await screen.findByRole('heading', { name: '走势图组件未能加载' })).toBeVisible();
    expect(within(core()).getByText('1,330')).toBeVisible();
    expect(within(chart()).getByText('3,972,894')).toBeVisible();
    expect(screen.getByRole('region', { name: '公司与股本' })).toBeVisible();
    expect(
      screen.getByText('组件未能加载，其他内容仍可查看，请先保存编辑后刷新页面。'),
    ).toBeVisible();
    expect(screen.getByRole('button', { name: '刷新页面重新载入' })).toBeVisible();
    expect(screen.queryByRole('button', { name: '重试图表' })).not.toBeInTheDocument();
    fireEvent.click(within(chart()).getByText('展开日线来源、时点与完整指纹'));
    expect(
      within(
        within(chart()).getByText('展开日线来源、时点与完整指纹').closest('details')!,
      ).getByText('a'.repeat(64), { exact: true }),
    ).toBeVisible();
    expect(document.body).not.toHaveTextContent('PRIVATE_RENDER_DIAGNOSTIC');
    expect(source.fetcher).toHaveBeenCalledTimes(2);
  });
  it('binds header and chart to one stock fact while PE/PB keep their original profile date', async () => {
    const { fetcher } = service();
    mount();
    expect(await within(core()).findByText('1,330')).toBeVisible();
    expect(within(core()).getByText('2026-10-20 独立日线收盘')).toBeVisible();
    expect(within(core()).getAllByText('资料日期 2026-10-19')).toHaveLength(2);
    expect(within(core()).getByText('20.34')).toBeVisible();
    expect(within(core()).getByText('+10')).toBeVisible();
    expect(within(core()).getByText('+0.76%')).toBeVisible();
    expect(within(core()).getByText('较来源昨收 · 非收益')).toBeVisible();
    expect(within(chart()).getByText('3,972,894')).toBeVisible();
    expect(within(chart()).getByText('5,200,000,000.12')).toBeVisible();
    const picture = await screen.findByTestId('stock-price-chart');
    expect(picture).toHaveAttribute('data-ma', 'false');
    expect(picture).toHaveAttribute('data-label', '独立展示快照');
    expect(picture).toHaveAttribute('data-currency', '元 / 股');
    expect(JSON.parse(picture.getAttribute('data-bars')!)).toEqual([
      { date: '2026-09-18', close: 1320 },
      { date: '2026-10-20', close: 1330 },
    ]);
    expect(fetcher).toHaveBeenCalledTimes(2);
    expect(screen.queryByRole('button', { name: /策略|预测|模拟/ })).not.toBeInTheDocument();
  });
  it('switches 1/3/6 months and one year locally without any new request or snapshot', async () => {
    const { fetcher } = service();
    mount();
    await screen.findByTestId('stock-price-chart');
    for (const [label, count] of [
      ['1 月', 1],
      ['6 月', 2],
      ['1 年', 3],
      ['3 月', 2],
    ] as const) {
      fireEvent.click(within(chart()).getByRole('button', { name: label }));
      expect(
        JSON.parse(screen.getByTestId('stock-price-chart').getAttribute('data-bars')!),
      ).toHaveLength(count);
      expect(within(chart()).getByRole('button', { name: label })).toHaveAttribute(
        'aria-pressed',
        'true',
      );
    }
    expect(dailyCalls(fetcher)).toHaveLength(1);
    fireEvent.click(within(chart()).getByText('展开日线来源、时点与完整指纹'));
    const evidence = within(chart()).getByText('展开日线来源、时点与完整指纹').closest('details')!;
    expect(within(evidence).getByText('a'.repeat(64), { exact: true })).toBeVisible();
    expect(within(evidence).getByText('b'.repeat(64), { exact: true })).toBeVisible();
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
  });
  it('retains source preclose, all raw decimals and separate receipt times inline', async () => {
    const source = service();
    const value = stockDailyFixture();
    Object.assign(value.receipt, {
      ordinal: 2,
      started_at: '2026-10-20T11:00:00Z',
      completed_at: '2026-10-20T11:00:05Z',
      recorded_at: '2026-10-20T11:00:06Z',
    });
    value.coverage = stockCoverageFixture(value);
    source.state.daily = value;
    mount();
    await screen.findByTestId('stock-price-chart');
    fireEvent.click(within(chart()).getByText('展开日线来源、时点与完整指纹'));
    const evidence = within(chart()).getByText('展开日线来源、时点与完整指纹').closest('details')!;
    expect(within(evidence).getByText(value.snapshot.recorded_at, { exact: true })).toBeVisible();
    expect(within(evidence).getByText(value.receipt.recorded_at, { exact: true })).toBeVisible();
    expect(
      within(evidence).getByText(value.receipt.evidence_digest, { exact: true }),
    ).toBeVisible();
    fireEvent.click(within(chart()).getByText('展开原始日线与昨收口径'));
    await waitFor(() => expect(chart().querySelectorAll('.stock-daily-rows > li')).toHaveLength(3));
    expect(within(chart()).getByText('1322 / 1331 / 1318 / 1330 元 / 股')).toBeVisible();
    expect(within(chart()).getByText('3972894 股 / 5200000000.12 元人民币')).toBeVisible();
    expect(within(chart()).getByText('3'.repeat(64), { exact: true })).toBeVisible();
  });
  it.each(['empty', '403', 'disabled'] as const)(
    'keeps an authorized daily chart when profile is %s',
    async (mode) => {
      const source = service();
      if (mode === 'empty') source.state.profile = stockUnavailable();
      if (mode === '403') source.state.profileStatus = 403;
      mount(true, mode === 'disabled');
      expect(await within(core()).findByText('1,330')).toBeVisible();
      expect(await screen.findByTestId('stock-price-chart')).toBeVisible();
      expect(
        await within(core()).findAllByText(
          mode === 'empty' ? '尚未收取独立资料' : '独立资料尚未就绪',
        ),
      ).toHaveLength(2);
      expect(
        within(core()).getAllByText(
          mode === 'empty' ? '尚未收取独立分红资料' : '独立分红资料尚未就绪',
        ),
      ).toHaveLength(2);
      expect(core()).not.toHaveTextContent('来源未提供');
      expect(core()).not.toHaveTextContent('所列记录为空');
      if (mode === 'empty') {
        expect(screen.getByRole('region', { name: '公司与股本' })).toHaveTextContent(
          '独立精确股本尚未就绪',
        );
        expect(screen.getByRole('link', { name: '公司与股本' })).toHaveAttribute(
          'href',
          '#stock-company',
        );
        expect(screen.queryByRole('region', { name: '报告期财务' })).not.toBeInTheDocument();
      } else {
        expect(screen.queryByRole('region', { name: '公司与股本' })).not.toBeInTheDocument();
      }
      expect(dailyCalls(source.fetcher)).toHaveLength(1);
    },
  );
  it('distinguishes actual missing profile fields and an observed empty list from uncollected data', async () => {
    const source = service();
    const profile = stockProfileFixture();
    profile.profile.quote.pe_ttm = { value: null, unknown_reason: 'not_reported' };
    profile.profile.quote.pb_mrq = { value: null, unknown_reason: 'not_reported' };
    profile.profile.distributions.records = [];
    profile.profile.distributions.total_reported = 0;
    source.state.profile = profile;
    mount();
    await within(core()).findByText('1,330');
    expect(await within(core()).findAllByText('来源未提供')).toHaveLength(2);
    expect(within(core()).getByText('所列记录为空，不代表历史无分红')).toBeVisible();
    expect(core()).not.toHaveTextContent('尚未收取独立资料');
    expect(core()).not.toHaveTextContent('尚未收取独立分红资料');
  });
  it('withdraws failed profile facts without touching the independently read daily fact', async () => {
    const source = service();
    const mounted = mount();
    await within(core()).findByText('1,330');
    source.state.profileStatus = 403;
    await act(async () => {
      await mounted.client.refetchQueries({ queryKey: stockProfileKey(STOCK_DAILY_ID) });
    });
    await screen.findByRole('heading', { name: '股票资料读取失败' });
    expect(within(core()).getByText('1,330')).toBeVisible();
    expect(await screen.findByTestId('stock-price-chart')).toBeVisible();
    expect(dailyCalls(source.fetcher)).toHaveLength(1);
    expect(screen.queryByRole('region', { name: '公司与股本' })).not.toBeInTheDocument();
  });
  it('keeps a dated profile quote and company data when daily facts are not collected', async () => {
    const source = service();
    source.state.daily = stockDailyEmpty();
    mount();
    expect(await within(core()).findByText('1,324.97')).toBeVisible();
    expect(within(core()).getByText(/原资料报价，不作为历史曲线/)).toBeVisible();
    await screen.findByRole('heading', { name: '股票日线尚未收取' });
    expect(screen.queryByTestId('stock-price-chart')).not.toBeInTheDocument();
    expect(screen.getByRole('region', { name: '公司与股本' })).toBeVisible();
  });
  it.each([403, 404, 503, 'invalid', 'network'] as const)(
    'withdraws old daily values on %s, preserving explicitly dated profile values',
    async (failure) => {
      const source = service();
      const mounted = mount();
      await screen.findByTestId('stock-price-chart');
      mounted.client.setQueryData(
        [...stockDailyKey(STOCK_DAILY_ID), 'other-observer'],
        stockDailyFixture(),
      );
      if (failure === 'invalid')
        source.state.daily = { ...stockDailyFixture(), instrument_id: 'XSHG:510300' };
      else if (failure === 'network')
        source.fetcher.mockRejectedValueOnce(new Error('PRIVATE URL'));
      else source.state.dailyStatus = failure;
      fireEvent.click(screen.getByRole('button', { name: '重新读取股票日线' }));
      await screen.findByRole('heading', { name: '股票日线读取失败' });
      expect(within(core()).queryByText('1,330')).not.toBeInTheDocument();
      expect(within(core()).getByText('1,324.97')).toBeVisible();
      expect(within(core()).getByText(/原资料报价/)).toBeVisible();
      expect(screen.getByRole('region', { name: '公司与股本' })).toBeVisible();
      expect(screen.queryByTestId('stock-price-chart')).not.toBeInTheDocument();
      expect(mounted.client.getQueryData(stockDailyKey(STOCK_DAILY_ID))).toBeUndefined();
      expect(
        mounted.client.getQueryData([...stockDailyKey(STOCK_DAILY_ID), 'other-observer']),
      ).toBeUndefined();
      expect(document.body).not.toHaveTextContent('PRIVATE');
    },
  );
  it('cancels capability-withdrawn pending daily reads and rejects their late response', async () => {
    const source = service();
    const mounted = mount();
    await screen.findByTestId('stock-price-chart');
    let resolve!: (value: Response) => void;
    let signal: AbortSignal | undefined;
    source.fetcher.mockImplementationOnce((_input, init?: RequestInit) => {
      signal = init?.signal as AbortSignal;
      return new Promise<Response>((done) => {
        resolve = done;
      });
    });
    fireEvent.click(screen.getByRole('button', { name: '重新读取股票日线' }));
    await waitFor(() => expect(dailyCalls(source.fetcher)).toHaveLength(2));
    mounted.update(false);
    expect(await screen.findByRole('heading', { name: '股票日线展示尚未开放' })).toBeVisible();
    expect(signal?.aborted).toBe(true);
    await act(async () => resolve(stockDailyResponse()));
    expect(screen.queryByTestId('stock-price-chart')).not.toBeInTheDocument();
    expect(within(core()).getByText('1,324.97')).toBeVisible();
    expect(mounted.client.getQueryData(stockDailyKey(STOCK_DAILY_ID))).toBeUndefined();
  });
  it('does no daily GET while capability is off and never calls research/ETF endpoints', async () => {
    const source = service();
    mount(false);
    await within(core()).findByText('1,324.97');
    expect(dailyCalls(source.fetcher)).toHaveLength(0);
    expect(
      source.fetcher.mock.calls.every(([input]) => String(input).endsWith('/stock-profile')),
    ).toBe(true);
  });
  it('labels a retained zero-volume suspension without inventing zero prices', async () => {
    const source = service();
    const value = stockDailyFixture();
    Object.assign(value.snapshot.fact.rows[2], {
      open: '1320',
      high: '1320',
      low: '1320',
      close: '1320',
      preclose: '1320',
      volume: '0',
      amount: '0',
      trade_status: 'suspended',
    });
    source.state.daily = value;
    mount();
    await within(core()).findByText('1,320');
    expect(within(core()).getByText('0.00%')).toBeVisible();
    expect(within(core()).getByText(/来源标记停牌/)).toBeVisible();
    expect(within(chart()).getByText('2026-10-20 · 来源标记停牌，非成交价格更新')).toBeVisible();
    expect(await screen.findByTestId('stock-price-chart')).toBeVisible();
  });
  it('preserves all accepted digits of a very large/high-precision primary price', async () => {
    const source = service();
    const value = stockDailyFixture();
    Object.assign(value.snapshot.fact.rows[2], {
      open: '999999999999999999.9999999998',
      high: '999999999999999999.9999999999',
      low: '999999999999999999.9999999997',
      close: '999999999999999999.9999999999',
      preclose: '999999999999999999.9999999998',
    });
    source.state.daily = value;
    mount();
    expect(await within(core()).findByText('999,999,999,999,999,999.9999999999')).toBeVisible();
    expect(within(core()).getByText('+0.0000000001')).toBeVisible();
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
