import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { cleanup, fireEvent, render, screen, within } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { App } from '../App';
import { PublishedMarket } from './PublishedMarket';
import { StockDailyChart } from './StockDailyChart';
import { createTestService } from './api.test-support';
import { createPublishedTestService, publishedFixture } from './published.test-support';
import { STOCK_DAILY_ID } from './stock-daily-api';
import { stockDailyFixture, stockDailyResponse } from './stock-daily.test-support';
import { useStockDaily } from './use-stock-daily';
import * as indexMath from './price-index';
import { etfCoverageFixture } from './market-coverage.test-support';
import { sessionProjectionFixture } from './market-session-projection.test-support';

const mocked = vi.hoisted(() => ({
  init: vi.fn(),
  use: vi.fn(),
  graphic: { LinearGradient: vi.fn(function () {}) },
}));
vi.mock('echarts/core', () => mocked);
vi.mock('echarts/charts', () => ({ LineChart: {} }));
vi.mock('echarts/components', () => ({
  GridComponent: {},
  MarkAreaComponent: {},
  TooltipComponent: {},
}));
vi.mock('echarts/renderers', () => ({ CanvasRenderer: {} }));
const clients: QueryClient[] = [];
const index = () =>
  fireEvent.click(
    within(screen.getByRole('group', { name: '图表价格刻度' })).getByRole('button', {
      name: '价格指数',
    }),
  );
const price = () =>
  fireEvent.click(
    within(screen.getByRole('group', { name: '图表价格刻度' })).getByRole('button', {
      name: '原始价格',
    }),
  );
function mount(content: React.ReactNode) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  clients.push(client);
  return render(<QueryClientProvider client={client}>{content}</QueryClientProvider>);
}
function Stock() {
  const reading = useStockDaily(STOCK_DAILY_ID, false);
  return <StockDailyChart instrumentId={STOCK_DAILY_ID} reading={reading} disabled={false} />;
}
beforeEach(() => {
  localStorage.clear();
  sessionStorage.clear();
  window.history.replaceState(null, '', '/');
  mocked.init.mockReset().mockImplementation(() => ({
    setOption: vi.fn(),
    resize: vi.fn(),
    dispose: vi.fn(),
  }));
  vi.spyOn(HTMLElement.prototype, 'clientWidth', 'get').mockReturnValue(640);
  vi.spyOn(HTMLElement.prototype, 'clientHeight', 'get').mockReturnValue(302);
  vi.stubGlobal(
    'ResizeObserver',
    class {
      observe = vi.fn();
      disconnect = vi.fn();
    },
  );
  vi.stubGlobal(
    'IntersectionObserver',
    class {
      observe = vi.fn();
      disconnect = vi.fn();
      unobserve = vi.fn();
    },
  );
});
afterEach(() => {
  cleanup();
  clients.splice(0).forEach((client) => client.clear());
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
  localStorage.clear();
  sessionStorage.clear();
});

describe('three original price callers and their scale-synchronous footers', () => {
  it('passes the stock same-response current calendar tail without changing its quote or requesting data', async () => {
    vi.spyOn(Date, 'now').mockReturnValue(Date.parse('2026-10-21T12:00:00Z'));
    const value = stockDailyFixture();
    Object.assign(value.coverage, {
      status: 'later_completed_sessions',
      checked_at: '2026-10-21T12:00:00Z',
      expires_at: '2026-10-21T12:01:00Z',
      later_completed_count: 1,
      latest_completed_date: '2026-10-21',
    });
    value.coverage.completion.next_session_completed_at = '2026-10-22T09:30:00Z';
    value.session_projection = sessionProjectionFixture(value.coverage, ['2026-10-21']);
    const fetcher = vi.fn(() => Promise.resolve(stockDailyResponse(value)));
    vi.stubGlobal('fetch', fetcher);
    const view = mount(<Stock />);
    await screen.findByRole('img', { name: /^独立展示快照日线收盘价走势图/ });
    const metrics = view.container.querySelector('.stock-daily-metrics')!.textContent;
    fireEvent.click(await screen.findByRole('button', { name: '含未收录日期' }));
    expect(screen.getByRole('img')).toHaveAccessibleName(/2026-10-21.*1 个未收录日期/);
    expect(view.container.querySelector('.stock-daily-metrics')!.textContent).toBe(metrics);
    expect(view.container.querySelector('.chart-footer')).toHaveTextContent('2 条原始样本');
    expect(fetcher).toHaveBeenCalledTimes(1);
  });

  it('passes the ETF same-response current calendar tail and keeps the exact parent quote', async () => {
    vi.spyOn(Date, 'now').mockReturnValue(Date.parse('2026-08-02T12:00:00Z'));
    const value = publishedFixture('TEST:TAIL-CALLER');
    value.overview.provenance!.calendar_covered_end = '2026-08-03';
    value.barResponse.coverage = etfCoverageFixture(
      value.barResponse,
      value.overview.provenance,
      '2026-08-02T12:00:00Z',
    );
    Object.assign(value.barResponse.coverage, {
      status: 'later_completed_sessions',
      later_completed_count: 1,
      latest_completed_date: '2026-08-02',
    });
    value.barResponse.coverage.completion.next_session_completed_at = '2026-08-03T07:30:00Z';
    value.barResponse.session_projection = sessionProjectionFixture(value.barResponse.coverage, [
      '2026-08-02',
    ]);
    const fetcher = vi.fn(createPublishedTestService([value]).fetch);
    vi.stubGlobal('fetch', fetcher);
    const view = mount(
      <PublishedMarket
        overview={value.overview}
        onRefresh={vi.fn()}
        refreshing={false}
        onStrategy={vi.fn()}
      />,
    );
    await screen.findByRole('img', { name: /^测试夹具日线收盘价走势图/ });
    const quote = view.container.querySelector('.quote-panel')!.textContent;
    const requests = fetcher.mock.calls.length;
    fireEvent.click(await screen.findByRole('button', { name: '含未收录日期' }));
    expect(screen.getByRole('img')).toHaveAccessibleName(/2026-08-02.*1 个未收录日期/);
    expect(view.container.querySelector('.quote-panel')!.textContent).toBe(quote);
    expect(fetcher).toHaveBeenCalledTimes(requests);
  });

  it('keeps the stock source date, exact primary OHLC and original unit while its plot legend changes', async () => {
    const fetcher = vi.fn(() => Promise.resolve(stockDailyResponse(stockDailyFixture())));
    vi.stubGlobal('fetch', fetcher);
    const view = mount(<Stock />);
    await screen.findByRole('img', { name: /^独立展示快照日线收盘价走势图/ });
    const footer = () => view.container.querySelector('.chart-footer')!;
    const metrics = view.container.querySelector('.stock-daily-metrics')!.textContent;
    expect(footer()).toHaveTextContent('收盘价 · 2 条原始样本');
    index();
    expect(footer()).toHaveTextContent('价格指数 · 2 条原始样本');
    expect(footer()).toHaveTextContent('截至 2026-10-20');
    expect(view.container.querySelector('.stock-daily-metrics')!.textContent).toBe(metrics);
    expect(screen.getByText('原始数据口径：不复权 · 元 / 股 · 非实时')).toBeVisible();
    expect(screen.queryByRole('checkbox', { name: /MA5/ })).not.toBeInTheDocument();
    price();
    expect(footer()).toHaveTextContent('收盘价 · 2 条原始样本');
    expect(fetcher).toHaveBeenCalledTimes(1);
  });

  it('keeps the published ETF quote and research-gated MA legend on the same selected scale', async () => {
    const fixture = publishedFixture('TEST:INDEX-FOOTER');
    const service = createPublishedTestService([fixture]);
    const fetcher = vi.fn(service.fetch);
    vi.stubGlobal('fetch', fetcher);
    const view = mount(
      <PublishedMarket
        overview={fixture.overview}
        onRefresh={vi.fn()}
        refreshing={false}
        onStrategy={vi.fn()}
      />,
    );
    await screen.findByRole('img', { name: /^测试夹具日线收盘价走势图/ });
    const calls = fetcher.mock.calls.length;
    const quote = view.container.querySelector('.quote-panel')!.textContent;
    const footer = () => view.container.querySelector('.chart-footer')!;
    index();
    expect(footer()).toHaveTextContent('价格指数');
    expect(footer()).toHaveTextContent('MA5 指数');
    expect(footer()).toHaveTextContent('MA20 指数');
    expect(footer()).toHaveTextContent(`截至 ${fixture.overview.quote.trading_date}`);
    expect(view.container.querySelector('.quote-panel')!.textContent).toBe(quote);
    expect(fetcher).toHaveBeenCalledTimes(calls);
    price();
    expect(footer()).toHaveTextContent('收盘价');
    expect(footer()).not.toHaveTextContent('指数');
  });

  it('keeps demo labeling and its original quote when changing only the local plot scale', async () => {
    window.history.replaceState(null, '', '/?page=market');
    sessionStorage.setItem('laicai.mode', '"demo"');
    const fetcher = vi.fn(createTestService().fetch);
    vi.stubGlobal('fetch', fetcher);
    const view = mount(<App />);
    await screen.findByRole('img', { name: /^演示日线收盘价走势图/ });
    const calls = fetcher.mock.calls.length;
    index();
    expect(view.container.querySelector('.chart-footer')).toHaveTextContent('价格指数');
    expect(view.container.querySelector('.chart-footer')).toHaveTextContent(
      '演示曲线 · 非真实行情',
    );
    expect(screen.getByText('42.60')).toBeVisible();
    expect(fetcher).toHaveBeenCalledTimes(calls);
    price();
    expect(view.container.querySelector('.chart-footer')).toHaveTextContent('收盘价');
  });

  it('retains the stock original-source footer when an unexpected plot render fails locally', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn(() => Promise.resolve(stockDailyResponse(stockDailyFixture()))),
    );
    const view = mount(<Stock />);
    await screen.findByRole('img', { name: /^独立展示快照日线收盘价走势图/ });
    vi.spyOn(console, 'error').mockImplementation(() => undefined);
    vi.spyOn(indexMath, 'buildPriceIndex').mockImplementation(() => {
      throw new Error('PRIVATE_RENDER_FAILURE');
    });
    index();
    expect(await screen.findByRole('heading', { name: '走势图组件未能加载' })).toBeVisible();
    expect(view.container.querySelector('.chart-footer')).toHaveTextContent(
      '收盘价 · 2 条原始样本',
    );
    expect(view.container.querySelector('.chart-footer')).toHaveTextContent('截至 2026-10-20');
    expect(screen.getByRole('alert')).not.toHaveTextContent('PRIVATE_RENDER_FAILURE');
  });
});
