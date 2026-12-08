import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { act, cleanup, fireEvent, render, screen, within } from '@testing-library/react';
import { Activity, type ComponentProps } from 'react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import PriceChart from './PriceChart';
import { StockDailyChart } from './StockDailyChart';
import { STOCK_DAILY_ID } from './stock-daily-api';
import { stockDailyEmpty, stockDailyFixture, stockDailyResponse } from './stock-daily.test-support';
import { useStockDaily } from './use-stock-daily';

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

type Props = ComponentProps<typeof PriceChart> & { suspendedDates?: readonly string[] };
type Option = {
  xAxis: { data: string[] };
  yAxis: { min: number; max: number };
  tooltip: {
    valueFormatter: (value: unknown) => string;
    confine?: boolean;
    extraCssText?: string;
  };
  series: {
    name: string;
    symbol: string;
    showAllSymbol?: boolean;
    data: (number | null | { value: number; symbol: string })[];
    tooltip?: { valueFormatter: (value: unknown, index: number) => string };
  }[];
};
const clients: QueryClient[] = [];
let charts: {
  setOption: ReturnType<typeof vi.fn>;
  resize: ReturnType<typeof vi.fn>;
  dispose: ReturnType<typeof vi.fn>;
}[];
let observers: { callback: () => void; disconnect: ReturnType<typeof vi.fn> }[];
let fetcher: ReturnType<typeof vi.fn>;

function fixture(overrides: Partial<Props> = {}): Props {
  const bars = Array.from({ length: 20 }, (_, index) => ({
    date: `2026-01-${String(index + 1).padStart(2, '0')}`,
    close: 100 + index,
  }));
  return {
    bars,
    allBars: bars,
    showMa: false,
    precision: 2,
    viewIdentity: 'TEST:TRADE-STATUS:original',
    ...overrides,
  };
}
const latest = () => charts.at(-1)!;
const option = () => latest().setOption.mock.calls.at(-1)![0] as Option;
const status = () => screen.getByRole('group', { name: '图中来源停牌状态' });
const zoom = () => fireEvent.click(screen.getByRole('button', { name: '放大日线图' }));
const pan = (start: number) =>
  fireEvent.change(screen.getByRole('slider', { name: '平移日线图日期区间' }), {
    target: { value: String(start) },
  });
const count = (value: number) =>
  expect(within(status()).getByText(`本段来源标记停牌 ${value} 条`)).toBeVisible();

function Stock({ disabled = false }: { disabled?: boolean }) {
  const reading = useStockDaily(STOCK_DAILY_ID, disabled);
  return <StockDailyChart instrumentId={STOCK_DAILY_ID} reading={reading} disabled={disabled} />;
}
function stock(body: unknown = stockDailyFixture()) {
  const state = { body, status: 200 };
  fetcher.mockImplementation(async (input: RequestInfo | URL) => {
    expect(String(input)).toBe('/api/v1/instruments/XSHG%3A600519/stock-daily');
    return stockDailyResponse(state.body, state.status);
  });
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  clients.push(client);
  const tree = (disabled = false) => (
    <QueryClientProvider client={client}>
      <Stock disabled={disabled} />
    </QueryClientProvider>
  );
  return { state, client, view: render(tree()), tree };
}

beforeEach(() => {
  charts = [];
  observers = [];
  mocked.init.mockReset().mockImplementation(() => {
    const chart = { setOption: vi.fn(), resize: vi.fn(), dispose: vi.fn() };
    charts.push(chart);
    return chart;
  });
  vi.spyOn(HTMLElement.prototype, 'clientWidth', 'get').mockReturnValue(640);
  vi.spyOn(HTMLElement.prototype, 'clientHeight', 'get').mockReturnValue(302);
  vi.stubGlobal(
    'ResizeObserver',
    class {
      constructor(callback: () => void) {
        observers.push({ callback, disconnect: this.disconnect });
      }
      observe = vi.fn();
      disconnect = vi.fn();
    },
  );
  fetcher = vi.fn(() => Promise.reject(new Error('UNEXPECTED_TRADE_STATUS_FETCH')));
  vi.stubGlobal('fetch', fetcher);
});
afterEach(() => {
  cleanup();
  clients.splice(0).forEach((client) => client.clear());
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
  localStorage.clear();
  sessionStorage.clear();
});

describe('source-reported stock suspension metadata', () => {
  it('shows the existing middle suspended row even though the latest admitted row is trading', async () => {
    const original = stockDailyFixture();
    expect(original.snapshot.fact.rows[1].trade_status).toBe('suspended');
    expect(original.snapshot.fact.rows[2].trade_status).toBe('trading');
    stock();
    await screen.findByRole('img', { name: /^独立展示快照日线收盘价走势图/ });
    count(1);
    expect(option().xAxis.data).toEqual(['2026-09-18', '2026-10-20']);
    expect(option().series[0].data[0]).toMatchObject({ value: 1320, symbol: 'diamond' });
    expect(option().series[0].data[1]).toMatchObject({ value: 1330, symbol: 'circle' });
    expect(screen.getByText('2026-10-20 · 已完成盘后记录')).toBeVisible();
    expect(fetcher).toHaveBeenCalledTimes(1);
  });

  it('marks the original close datum and never manufactures an extra date or zero price', () => {
    const props = fixture({ suspendedDates: ['2026-01-04'] });
    render(<PriceChart {...props} />);
    count(1);
    expect(option().series[0].data[3]).toMatchObject({ value: 103, symbol: 'diamond' });
    expect(option().xAxis.data).toEqual(props.bars.map((bar) => bar.date));
    expect(option().series[0].data).toHaveLength(props.bars.length);
    expect(fetcher).not.toHaveBeenCalled();
  });

  it('does not infer a no-suspension claim when a caller has no status metadata', () => {
    render(<PriceChart {...fixture()} />);
    expect(screen.queryByRole('group', { name: '图中来源停牌状态' })).not.toBeInTheDocument();
    expect(screen.getByRole('img')).not.toHaveAttribute('aria-describedby');
  });

  it('distinguishes an explicit empty set from an unsupported status source', () => {
    render(<PriceChart {...fixture({ suspendedDates: [] })} />);
    count(0);
    expect(within(status()).queryByText('停牌日期')).not.toBeInTheDocument();
  });

  it.each([
    ['empty', []],
    ['reported', ['2026-01-04']],
  ] as const)(
    'bypasses category-axis symbol thinning only for %s provided source metadata',
    (_kind, suspendedDates) => {
      const props = fixture({ showMa: true });
      const view = render(<PriceChart {...props} />);
      expect(option().series.every((series) => series.showAllSymbol === undefined)).toBe(true);
      expect(option().tooltip.confine).toBe(true);
      expect(option().tooltip.extraCssText).toBe(
        'max-width:100%;box-sizing:border-box;white-space:normal;',
      );
      view.rerender(<PriceChart {...props} suspendedDates={suspendedDates} />);
      expect(option().tooltip.confine).toBe(true);
      expect(option().tooltip.extraCssText).toBe(
        'max-width:100%;box-sizing:border-box;white-space:normal;',
      );
      expect(option().tooltip.extraCssText).not.toMatch(/overflow|ellipsis/);
      const close = option().series[0];
      expect(close.showAllSymbol).toBe(true);
      expect(close.symbol).toBe('none');
      const ordinary = close.data.filter((_, index) => index !== 19 && index !== 3);
      expect(ordinary.every((item) => typeof item === 'number')).toBe(true);
      expect(close.data[3]).toEqual(
        suspendedDates.length ? expect.objectContaining({ value: 103, symbol: 'diamond' }) : 103,
      );
      expect(close.data[19]).toMatchObject({ value: 119, symbol: 'circle' });
      for (const series of option().series.slice(1)) {
        expect(series.symbol).toBe('none');
        expect(series.showAllSymbol).toBeUndefined();
      }
    },
  );

  it('only adds static status text to close tooltips while preserving global MA/null formatting', () => {
    render(<PriceChart {...fixture({ suspendedDates: ['2026-01-04'], showMa: true })} />);
    const rendered = option();
    expect(rendered.series[0].tooltip!.valueFormatter(103, 3)).toBe(
      '103.00 · 来源标记停牌，非成交价格更新',
    );
    expect(rendered.series[0].tooltip!.valueFormatter(104, 4)).toBe('104.00');
    expect(rendered.tooltip.valueFormatter(null)).toBe('样本不足');
    expect(rendered.tooltip.valueFormatter(103)).toBe('103.00');
    expect(rendered.series[1].tooltip).toBeUndefined();
    expect(rendered.series[2].tooltip).toBeUndefined();
  });

  it('counts and lists only the same inclusive dates used by markers after zoom, pan and reset', () => {
    render(<PriceChart {...fixture({ suspendedDates: ['2026-01-04', '2026-01-19'] })} />);
    count(2);
    zoom();
    count(1);
    fireEvent.click(within(status()).getByText('停牌日期'));
    expect(within(status()).getByText('2026-01-19')).toBeVisible();
    expect(within(status()).queryByText('2026-01-04')).not.toBeInTheDocument();
    pan(0);
    count(1);
    expect(within(status()).getByText('2026-01-04')).toBeVisible();
    expect(within(status()).queryByText('2026-01-19')).not.toBeInTheDocument();
    expect(option().series[0].data[3]).toMatchObject({ value: 103, symbol: 'diamond' });
    fireEvent.click(screen.getByRole('button', { name: '复位日线图到本区间' }));
    count(2);
    expect(fetcher).not.toHaveBeenCalled();
  });

  it('deduplicates explicit dates and ignores dates outside the original price input', () => {
    const props = fixture({
      suspendedDates: ['2026-01-04', '2026-01-04', '2026-02-01', '<b>not-a-date</b>'],
    });
    render(<PriceChart {...props} />);
    count(1);
    fireEvent.click(within(status()).getByText('停牌日期'));
    expect(within(status()).getAllByRole('listitem')).toHaveLength(1);
    expect(within(status()).getByText('2026-01-04')).toHaveAttribute('datetime', '2026-01-04');
    expect(within(status()).queryByText('2026-02-01')).not.toBeInTheDocument();
    expect(status().querySelector('b')).toBeNull();
    expect(option().series[0].data.filter((item) => typeof item === 'object')).toHaveLength(2);
  });

  it('does not let the latest-point circle hide a source-reported suspension', () => {
    render(<PriceChart {...fixture({ suspendedDates: ['2026-01-20'] })} />);
    expect(option().series[0].data.at(-1)).toMatchObject({ value: 119, symbol: 'diamond' });
    expect(option().series[0].tooltip!.valueFormatter(119, 19)).toContain('来源标记停牌');
    count(1);
  });

  it('preserves a single suspended source price and the disabled one-point zoom controls', () => {
    const bars = [{ date: '2026-01-05', close: 1320 }];
    render(<PriceChart {...fixture({ bars, allBars: bars, suspendedDates: ['2026-01-05'] })} />);
    count(1);
    expect(option().series[0].data).toEqual([
      expect.objectContaining({ value: 1320, symbol: 'diamond' }),
    ]);
    expect(screen.getByRole('button', { name: '放大日线图' })).toBeDisabled();
    expect(screen.getByRole('button', { name: '缩小日线图' })).toBeDisabled();
  });

  it('keeps every positive source price when the entire provided range is suspended', () => {
    const bars = fixture()
      .bars.slice(0, 4)
      .map((bar) => ({ ...bar, close: 1320 }));
    render(
      <PriceChart
        {...fixture({ bars, allBars: bars, suspendedDates: bars.map((bar) => bar.date) })}
      />,
    );
    count(4);
    expect(option().series[0].data).toHaveLength(4);
    expect(
      option().series[0].data.every((item) => typeof item === 'object' && item?.value === 1320),
    ).toBe(true);
    expect(option().yAxis.min).toBe(1320);
    expect(option().yAxis.max).toBe(1320);
  });

  it('has no suspension claim, list or drawing for an empty price input', () => {
    render(<PriceChart {...fixture({ bars: [], allBars: [], suspendedDates: ['2026-01-05'] })} />);
    expect(screen.queryByRole('group', { name: '图中来源停牌状态' })).not.toBeInTheDocument();
    expect(screen.getByText('当前区间没有可绘制日线。')).toBeVisible();
    expect(mocked.init).not.toHaveBeenCalled();
  });

  it('keeps all original prices, supplied MA, axis bounds and immutable inputs unchanged', () => {
    const props = fixture({
      showMa: true,
      averages: {
        ma5: Array.from({ length: 20 }, () => 10),
        ma20: Array.from({ length: 20 }, () => 500),
      },
    });
    const view = render(<PriceChart {...props} />);
    zoom();
    const baseline = option();
    const dates = Object.freeze(['2026-01-12']);
    for (const bar of props.bars) Object.freeze(bar);
    Object.freeze(props.bars);
    Object.freeze(props.averages!.ma5);
    Object.freeze(props.averages!.ma20);
    const original = JSON.stringify({ props, dates });
    view.rerender(<PriceChart {...props} suspendedDates={dates} />);
    expect(option().xAxis.data).toEqual(baseline.xAxis.data);
    expect(option().yAxis.min).toBe(baseline.yAxis.min);
    expect(option().yAxis.max).toBe(baseline.yAxis.max);
    expect(option().series.slice(1)).toEqual(baseline.series.slice(1));
    const prices = (option: Option) =>
      option.series[0].data.map((item) => (item && typeof item === 'object' ? item.value : item));
    expect(prices(option())).toEqual(prices(baseline));
    expect(JSON.stringify({ props, dates })).toBe(original);
  });

  it('preserves full-input MA warm-up when metadata accompanies a local viewport', () => {
    const allBars = fixture().bars;
    render(
      <PriceChart
        {...fixture({
          bars: allBars.slice(-10),
          allBars,
          showMa: true,
          suspendedDates: ['2026-01-15'],
        })}
      />,
    );
    zoom();
    pan(0);
    expect(option().xAxis.data).toEqual(allBars.slice(10, 16).map((bar) => bar.date));
    expect(option().series[1].data).toEqual([108, 109, 110, 111, 112, 113]);
    expect(option().series[2].data).toEqual([null, null, null, null, null, null]);
    count(1);
  });

  it('keeps the same React viewport when status metadata changes or is removed', () => {
    const props = fixture();
    const view = render(<PriceChart {...props} />);
    zoom();
    pan(2);
    const expectedDates = option().xAxis.data;
    view.rerender(<PriceChart {...props} suspendedDates={['2026-01-04']} />);
    count(1);
    expect(option().xAxis.data).toEqual(expectedDates);
    view.rerender(<PriceChart {...props} suspendedDates={[]} />);
    count(0);
    expect(option().xAxis.data).toEqual(expectedDates);
    view.rerender(<PriceChart {...props} />);
    expect(screen.queryByRole('group', { name: '图中来源停牌状态' })).not.toBeInTheDocument();
    expect(option().xAxis.data).toEqual(expectedDates);
    expect(screen.getByRole('slider')).toHaveValue('2');
  });

  it('keeps its viewport for equivalent new bars, status arrays and same-snapshot receipt renders', () => {
    const props = fixture({ suspendedDates: ['2026-01-04'] });
    const view = render(<PriceChart {...props} />);
    zoom();
    pan(2);
    view.rerender(
      <PriceChart
        {...props}
        bars={props.bars.map((bar) => ({ ...bar }))}
        allBars={props.allBars.map((bar) => ({ ...bar }))}
        suspendedDates={[...props.suspendedDates!]}
      />,
    );
    count(1);
    expect(screen.getByRole('slider')).toHaveValue('2');
    expect(option().xAxis.data).toEqual(props.bars.slice(2, 14).map((bar) => bar.date));
  });

  it('still resets on a real parent snapshot/range identity change', () => {
    const props = fixture({ suspendedDates: ['2026-01-04'] });
    const view = render(<PriceChart {...props} />);
    zoom();
    pan(0);
    view.rerender(<PriceChart {...props} viewIdentity="TEST:TRADE-STATUS:new-parent-range" />);
    expect(screen.queryByRole('slider')).not.toBeInTheDocument();
    expect(option().xAxis.data).toEqual(props.bars.map((bar) => bar.date));
    count(1);
  });

  it('retains viewport, original DOM and an expanded date list through real Activity cleanup', () => {
    const props = fixture({ suspendedDates: ['2026-01-04', '2026-01-19'] });
    const content = <PriceChart {...props} />;
    const view = render(<Activity mode="visible">{content}</Activity>);
    zoom();
    pan(0);
    fireEvent.click(within(status()).getByText('停牌日期'));
    const root = status();
    const details = root.querySelector('details')!;
    expect(details).toHaveAttribute('open');
    const dates = option().xAxis.data;
    view.rerender(<Activity mode="hidden">{content}</Activity>);
    expect(root).not.toBeVisible();
    view.rerender(<Activity mode="visible">{content}</Activity>);
    expect(status()).toBe(root);
    expect(details).toHaveAttribute('open');
    count(1);
    expect(option().xAxis.data).toEqual(dates);
    expect(fetcher).not.toHaveBeenCalled();
  });

  it('withdraws annotations on renderer failure and retries only the same local window', () => {
    const props = fixture({ suspendedDates: ['2026-01-19'] });
    render(<PriceChart {...props} />);
    latest().setOption.mockImplementationOnce(() => {
      throw new Error('PRIVATE_RENDERER');
    });
    const obsolete = observers[0];
    zoom();
    expect(screen.getByRole('alert')).toHaveTextContent('走势图暂不可绘制');
    expect(screen.queryByRole('group', { name: '图中来源停牌状态' })).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: '重新绘制走势图' }));
    count(1);
    expect(option().xAxis.data).toEqual(props.bars.slice(8).map((bar) => bar.date));
    const calls = latest().setOption.mock.calls.length;
    act(() => obsolete.callback());
    expect(latest().setOption).toHaveBeenCalledTimes(calls);
    expect(fetcher).not.toHaveBeenCalled();
  });

  it('exposes a closed native date list and associates the concise count with the chart', () => {
    render(<PriceChart {...fixture({ suspendedDates: ['2026-01-04'] })} />);
    const details = status().querySelector('details')!;
    expect(details).not.toHaveAttribute('open');
    const description = document.getElementById(
      screen.getByRole('img').getAttribute('aria-describedby')!,
    );
    expect(description).toHaveTextContent('本段来源标记停牌 1 条');
    const summary = within(status()).getByText('停牌日期');
    expect(summary.tagName).toBe('SUMMARY');
    summary.focus();
    expect(summary).toHaveFocus();
    fireEvent.click(summary);
    expect(details).toHaveAttribute('open');
    expect(within(details).getByText('2026-01-04')).toBeVisible();
    expect(within(details).getByText(/图中保留来源原始收盘价/)).toBeVisible();
  });

  it('passes stock states by date through parent ranges without another daily read', async () => {
    stock();
    await screen.findByRole('img', { name: /^独立展示快照日线收盘价走势图/ });
    count(1);
    fireEvent.click(screen.getByRole('button', { name: '全部已接入' }));
    count(1);
    expect(option().xAxis.data).toEqual(['2026-01-05', '2026-09-18', '2026-10-20']);
    expect(option().series[0].data[1]).toMatchObject({ value: 1320, symbol: 'diamond' });
    fireEvent.click(screen.getByRole('button', { name: '1 月' }));
    count(0);
    expect(option().xAxis.data).toEqual(['2026-10-20']);
    expect(fetcher).toHaveBeenCalledTimes(1);
  });

  it.each([403, 503, 'invalid'] as const)(
    'does not retain old source status after daily withdrawal %s',
    async (failure) => {
      const source = stock();
      await screen.findByRole('img', { name: /^独立展示快照日线收盘价走势图/ });
      count(1);
      if (failure === 'invalid') source.state.body = { contract: 'invalid' };
      else source.state.status = failure;
      await act(async () => {
        await source.client.refetchQueries();
      });
      expect(await screen.findByRole('alert')).toHaveTextContent('股票日线读取失败');
      expect(screen.queryByRole('group', { name: '图中来源停牌状态' })).not.toBeInTheDocument();
      expect(screen.queryByRole('img')).not.toBeInTheDocument();
      expect(fetcher).toHaveBeenCalledTimes(2);
    },
  );

  it('does not infer a suspension state from a not-collected stock', async () => {
    stock(stockDailyEmpty());
    await screen.findByText('股票日线尚未收取');
    expect(screen.queryByRole('group', { name: '图中来源停牌状态' })).not.toBeInTheDocument();
    expect(screen.queryByRole('img')).not.toBeInTheDocument();
  });
});
