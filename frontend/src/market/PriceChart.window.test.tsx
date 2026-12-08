import { act, cleanup, fireEvent, render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { Activity, type ComponentProps } from 'react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { createLongHistoryFixture } from '../../e2e/long-history-fixture';
import PriceChart from './PriceChart';
import type { Bar } from './fixtures';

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

type Props = ComponentProps<typeof PriceChart>;
type Chart = {
  setOption: ReturnType<typeof vi.fn>;
  resize: ReturnType<typeof vi.fn>;
  dispose: ReturnType<typeof vi.fn>;
};
type Option = {
  xAxis: { data: string[] };
  yAxis: { min: number; max: number };
  series: { name: string; data: (number | null | { value: number })[] }[];
};
let charts: Chart[];
let observers: { callback: () => void; disconnect: ReturnType<typeof vi.fn> }[];
let width: number;
let height: number;
let fetcher: ReturnType<typeof vi.fn>;

function makeBars(count: number): Bar[] {
  return Array.from({ length: count }, (_, index) => ({
    date: new Date(Date.UTC(2026, 0, index + 1)).toISOString().slice(0, 10),
    close: index + 1,
  }));
}

function fixture(overrides: Partial<Props> = {}): Props {
  const allBars = makeBars(40);
  return {
    bars: allBars.slice(-20),
    allBars,
    showMa: true,
    precision: 3,
    dataLabel: 'TEST夹具',
    currency: 'CNY',
    averages: {
      ma5: Array.from({ length: 20 }, (_, index) => (index % 4 === 0 ? null : 100 + index)),
      ma20: Array.from({ length: 20 }, (_, index) => 500 + index),
    },
    viewIdentity: 'fixture:TEST:CHART-WINDOW:3m',
    ...overrides,
  };
}

function latest(): Chart {
  return charts[charts.length - 1];
}

function option(chart = latest()): Option {
  return chart.setOption.mock.calls.at(-1)![0] as Option;
}

function expectSlice(props: Props, start: number, end: number) {
  const selected = props.bars.slice(start, end + 1);
  const rendered = option();
  expect(rendered.xAxis.data).toEqual(selected.map((bar) => bar.date));
  expect(rendered.series[0].name).toBe('收盘价');
  expect(rendered.series[0].data).toEqual(
    selected.map((bar, index) =>
      index === selected.length - 1
        ? { value: bar.close, symbol: 'circle', symbolSize: 7 }
        : bar.close,
    ),
  );
  if (props.showMa && props.averages) {
    expect(rendered.series[1]).toMatchObject({
      name: 'MA5',
      data: props.averages.ma5.slice(start, end + 1),
    });
    expect(rendered.series[2]).toMatchObject({
      name: 'MA20',
      data: props.averages.ma20.slice(start, end + 1),
    });
  }
  const group = screen.getByRole('group', { name: '日线图局部视图' });
  expect(group.querySelectorAll('time')).toHaveLength(2);
  expect(group.querySelectorAll('time')[0]).toHaveAttribute('datetime', selected[0].date);
  expect(group.querySelectorAll('time')[1]).toHaveAttribute('datetime', selected.at(-1)!.date);
  expect(group).toHaveTextContent(`${selected.length} / ${props.bars.length} 条`);
}

function zoomIn() {
  fireEvent.click(screen.getByRole('button', { name: '放大日线图' }));
}

function zoomOut() {
  fireEvent.click(screen.getByRole('button', { name: '缩小日线图' }));
}

function pan(start: number) {
  fireEvent.change(screen.getByRole('slider', { name: '平移日线图日期区间' }), {
    target: { value: String(start) },
  });
}

function longFixture(supplied: boolean): Props {
  const closed = createLongHistoryFixture('2026-10-22T12:00:00Z');
  const bars = closed.fullBars.map((bar) => ({ date: bar.trading_date, close: Number(bar.close) }));
  return fixture({
    bars,
    allBars: bars,
    averages: supplied
      ? {
          ma5: closed.fullBars.map((bar) => (bar.ma5 === null ? null : Number(bar.ma5))),
          ma20: closed.fullBars.map((bar) => (bar.ma20 === null ? null : Number(bar.ma20))),
        }
      : undefined,
    viewIdentity: `fixture:${closed.instrument.id}:${closed.context.id}:all`,
    dataLabel: 'TEST五年合成长输入',
  });
}

function seriesValues(series: number) {
  return option().series[series].data.map((value) =>
    value !== null && typeof value === 'object' ? value.value : value,
  );
}

function deepLongWindow() {
  for (let index = 0; index < 6; index++) zoomIn();
  pan(100);
}

beforeEach(() => {
  width = 640;
  height = 302;
  charts = [];
  observers = [];
  mocked.init.mockReset().mockImplementation(() => {
    const chart = { setOption: vi.fn(), resize: vi.fn(), dispose: vi.fn() };
    charts.push(chart);
    return chart;
  });
  vi.spyOn(HTMLElement.prototype, 'clientWidth', 'get').mockImplementation(() => width);
  vi.spyOn(HTMLElement.prototype, 'clientHeight', 'get').mockImplementation(() => height);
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
  fetcher = vi.fn(() => Promise.reject(new Error('UNEXPECTED_CHART_FETCH')));
  vi.stubGlobal('fetch', fetcher);
});

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});

describe('PriceChart local inclusive window', () => {
  it('starts with full actual dates, prices and supplied MA rather than recomputing them', () => {
    const props = fixture();
    render(<PriceChart {...props} />);
    expectSlice(props, 0, 19);
    expect(screen.getByRole('img')).toHaveAccessibleName(
      `TEST夹具日线收盘价走势图，${props.bars[0].date} 至 ${props.bars[19].date}，最后收盘价 40.000 CNY，显示 MA5 和 MA20`,
    );
    expect(screen.queryByRole('slider')).not.toBeInTheDocument();
    expect(screen.getByRole('button', { name: '缩小日线图' })).toBeDisabled();
  });

  it('zooms every server-provided series to the same right-anchored twelve samples', () => {
    const props = fixture();
    render(<PriceChart {...props} />);
    zoomIn();
    expectSlice(props, 8, 19);
    expect(screen.getByRole('img')).toHaveAccessibleName(
      `TEST夹具日线收盘价走势图，${props.bars[8].date} 至 ${props.bars[19].date}，最后收盘价 40.000 CNY，显示 MA5 和 MA20`,
    );
  });

  it('zooms out using the ceiling count while retaining the current end', () => {
    const props = fixture();
    render(<PriceChart {...props} />);
    zoomIn();
    zoomIn();
    expectSlice(props, 12, 19);
    zoomOut();
    expectSlice(props, 6, 19);
  });

  it('pans dates, prices and supplied MA together without changing visible count', () => {
    const props = fixture();
    render(<PriceChart {...props} />);
    zoomIn();
    pan(2);
    expectSlice(props, 2, 13);
    expect(screen.getByRole('slider')).toHaveAttribute(
      'aria-valuetext',
      `${props.bars[2].date} 至 ${props.bars[13].date}`,
    );
  });

  it('exposes exact slider bounds and permits both earliest and latest valid starts', () => {
    const props = fixture();
    render(<PriceChart {...props} />);
    zoomIn();
    const slider = screen.getByRole('slider');
    expect(slider).toHaveAttribute('min', '0');
    expect(slider).toHaveAttribute('max', '8');
    expect(slider).toHaveAttribute('step', '1');
    expect(slider).toHaveValue('8');
    pan(0);
    expectSlice(props, 0, 11);
    pan(8);
    expectSlice(props, 8, 19);
  });

  it('fills toward later dates only when zooming out has exhausted earlier samples', () => {
    const props = fixture();
    render(<PriceChart {...props} />);
    zoomIn();
    zoomIn();
    pan(0);
    expectSlice(props, 0, 7);
    zoomOut();
    expectSlice(props, 0, 13);
  });

  it('resets to the full selected range and removes the unnecessary pan slider', () => {
    const props = fixture();
    render(<PriceChart {...props} />);
    zoomIn();
    pan(1);
    fireEvent.click(screen.getByRole('button', { name: '复位日线图到本区间' }));
    expectSlice(props, 0, 19);
    expect(screen.queryByRole('slider')).not.toBeInTheDocument();
    expect(screen.getByRole('button', { name: '缩小日线图' })).toBeDisabled();
  });

  it('does not initialize or dispose again for zoom, pan or reset steps', () => {
    render(<PriceChart {...fixture()} />);
    const chart = latest();
    for (let index = 0; index < 3; index++) {
      zoomIn();
      pan(0);
      zoomOut();
    }
    fireEvent.click(screen.getByRole('button', { name: '复位日线图到本区间' }));
    expect(mocked.init).toHaveBeenCalledTimes(1);
    expect(chart.setOption.mock.calls.length).toBeGreaterThan(5);
    expect(chart.dispose).not.toHaveBeenCalled();
    expect(observers).toHaveLength(1);
    expect(observers[0].disconnect).not.toHaveBeenCalled();
    expect(fetcher).not.toHaveBeenCalled();
  });

  it('stops at two samples and disables further zoom-in without another draw', () => {
    const props = fixture();
    render(<PriceChart {...props} />);
    for (let index = 0; index < 5; index++) zoomIn();
    expectSlice(props, 18, 19);
    const button = screen.getByRole('button', { name: '放大日线图' });
    expect(button).toBeDisabled();
    const calls = latest().setOption.mock.calls.length;
    fireEvent.click(button);
    expect(latest().setOption).toHaveBeenCalledTimes(calls);
    expect(screen.getByRole('slider')).toHaveAttribute('max', '18');
  });

  it('has no drawing or local controls for an empty series', () => {
    render(<PriceChart {...fixture({ bars: [], allBars: [], averages: undefined })} />);
    expect(screen.getByText('当前区间没有可绘制日线。')).toBeVisible();
    expect(screen.queryByRole('img')).not.toBeInTheDocument();
    expect(screen.queryByRole('group')).not.toBeInTheDocument();
    expect(mocked.init).not.toHaveBeenCalled();
    expect(fetcher).not.toHaveBeenCalled();
  });

  it.each([1, 2])('keeps a %s-sample range full with both zoom directions disabled', (count) => {
    const bars = makeBars(count);
    const props = fixture({ bars, allBars: bars, showMa: false, averages: undefined });
    render(<PriceChart {...props} />);
    expectSlice(props, 0, count - 1);
    expect(screen.getByRole('button', { name: '放大日线图' })).toBeDisabled();
    expect(screen.getByRole('button', { name: '缩小日线图' })).toBeDisabled();
    expect(screen.queryByRole('slider')).not.toBeInTheDocument();
  });

  it('calculates local MA on the full warm-up inputs before slicing the viewport', () => {
    const props = fixture({ averages: undefined });
    render(<PriceChart {...props} />);
    zoomIn();
    pan(0);
    expectSlice(props, 0, 11);
    expect(option().series[1].data).toEqual(Array.from({ length: 12 }, (_, index) => 19 + index));
    expect(option().series[2].data).toEqual(Array.from({ length: 12 }, (_, index) => 11.5 + index));
    expect(option().series[2].data).not.toContain(null);
  });

  it('keeps full-input local MA values inside the axis when only two high closes remain', () => {
    const bars = makeBars(20).map((bar, index) => ({
      ...bar,
      close: index < 18 ? 100 : index === 18 ? 200 : 201,
    }));
    const props = fixture({ bars, allBars: bars, averages: undefined });
    render(<PriceChart {...props} />);
    for (let index = 0; index < 5; index++) zoomIn();
    expectSlice(props, 18, 19);
    expect(option().series[1].data).toEqual([120, 140.2]);
    expect(option().series[2].data).toEqual([null, 110.05]);
    expect(option().yAxis.min).toBeLessThanOrEqual(110.05);
    expect(option().yAxis.max).toBeGreaterThanOrEqual(201);
  });

  it('includes the exact visible supplied MA extent without changing either MA series', () => {
    const props = fixture({
      averages: {
        ma5: Array.from({ length: 20 }, (_, index) => (100 + index) / 1000),
        ma20: Array.from({ length: 20 }, (_, index) => 500 + index),
      },
    });
    render(<PriceChart {...props} />);
    for (let index = 0; index < 5; index++) zoomIn();
    expectSlice(props, 18, 19);
    expect(option().series[1].data).toEqual([0.118, 0.119]);
    expect(option().series[2].data).toEqual([518, 519]);
    expect(option().yAxis.min).toBeLessThanOrEqual(0.118);
    expect(option().yAxis.max).toBeGreaterThanOrEqual(519);
  });

  it('does not reserve axis space for supplied MA values when MA display is off', () => {
    const props = fixture({
      showMa: false,
      averages: {
        ma5: Array.from({ length: 20 }, () => 0.1),
        ma20: Array.from({ length: 20 }, () => 1000),
      },
    });
    render(<PriceChart {...props} />);
    for (let index = 0; index < 5; index++) zoomIn();
    expectSlice(props, 18, 19);
    expect(option().series).toHaveLength(1);
    expect(option().yAxis.min).toBeLessThanOrEqual(39);
    expect(option().yAxis.max).toBeGreaterThanOrEqual(40);
    expect(option().yAxis.min).toBeGreaterThan(0.1);
    expect(option().yAxis.max).toBeLessThan(1000);
  });

  it('keeps close-only rendering free from MA series and MA labels', () => {
    const props = fixture({ showMa: false });
    render(<PriceChart {...props} />);
    zoomIn();
    expectSlice(props, 8, 19);
    expect(option().series).toHaveLength(1);
    expect(screen.getByRole('img').getAttribute('aria-label')).not.toContain('MA5');
  });

  it('never modifies frozen bars, complete warm-up bars or supplied averages', () => {
    const props = fixture();
    for (const bar of props.allBars) Object.freeze(bar);
    Object.freeze(props.bars);
    Object.freeze(props.allBars);
    Object.freeze(props.averages!.ma5);
    Object.freeze(props.averages!.ma20);
    Object.freeze(props.averages);
    const original = JSON.stringify(props);
    render(<PriceChart {...props} />);
    zoomIn();
    pan(0);
    zoomOut();
    fireEvent.click(screen.getByRole('button', { name: '复位日线图到本区间' }));
    expect(JSON.stringify(props)).toBe(original);
  });

  it('provides named native keyboard controls and a linked readable range description', async () => {
    const user = userEvent.setup();
    const props = fixture();
    render(<PriceChart {...props} />);
    await user.tab();
    const increase = screen.getByRole('button', { name: '放大日线图' });
    expect(increase).toHaveFocus();
    expect(increase).toHaveAttribute('type', 'button');
    const description = document.getElementById(increase.getAttribute('aria-describedby')!);
    expect(description).toHaveTextContent('图中日期段');
    await user.keyboard('{Enter}');
    expectSlice(props, 8, 19);
    await user.tab();
    expect(screen.getByRole('button', { name: '缩小日线图' })).toHaveFocus();
    await user.tab();
    expect(screen.getByRole('button', { name: '复位日线图到本区间' })).toHaveFocus();
    await user.tab();
    expect(screen.getByRole('slider', { name: '平移日线图日期区间' })).toHaveFocus();
    expect(screen.getByRole('slider')).toHaveAttribute('aria-describedby', description!.id);
    await user.tab({ shift: true });
    expect(screen.getByRole('button', { name: '复位日线图到本区间' })).toHaveFocus();
    await user.keyboard(' ');
    expectSlice(props, 0, 19);
    expect(screen.queryByRole('slider')).not.toBeInTheDocument();
  });

  it('preserves the viewport when equal content arrives in new array instances', () => {
    const props = fixture();
    const view = render(<PriceChart {...props} />);
    zoomIn();
    pan(2);
    const replacement = {
      ...props,
      bars: props.bars.map((bar) => ({ ...bar })),
      allBars: props.allBars.map((bar) => ({ ...bar })),
    };
    view.rerender(<PriceChart {...replacement} />);
    expectSlice(replacement, 2, 13);
    expect(screen.getByRole('slider')).toHaveValue('2');
  });

  it('preserves the viewport when MA visibility changes and redraws the current slice', () => {
    const props = fixture();
    const view = render(<PriceChart {...props} />);
    zoomIn();
    pan(1);
    view.rerender(<PriceChart {...props} showMa={false} />);
    expectSlice({ ...props, showMa: false }, 1, 12);
    expect(option().series).toHaveLength(1);
    view.rerender(<PriceChart {...props} />);
    expectSlice(props, 1, 12);
    expect(option().series).toHaveLength(3);
  });

  it('preserves the viewport but uses changed supplied MA values, including nulls', () => {
    const props = fixture();
    const view = render(<PriceChart {...props} />);
    zoomIn();
    pan(3);
    const replacement = {
      ...props,
      averages: {
        ma5: Array.from({ length: 20 }, (_, index) => (index === 4 ? null : 2000 + index)),
        ma20: Array.from({ length: 20 }, (_, index) => 3000 + index),
      },
    };
    view.rerender(<PriceChart {...replacement} />);
    expectSlice(replacement, 3, 14);
    expect(option().series[1].data[1]).toBeNull();
  });

  it('resets on an explicit view identity change even with identical bar contents', () => {
    const props = fixture();
    const view = render(<PriceChart {...props} />);
    zoomIn();
    pan(0);
    const old = latest();
    view.rerender(<PriceChart {...props} viewIdentity="fixture:TEST:OTHER:3m" />);
    expectSlice(props, 0, 19);
    expect(old.dispose).toHaveBeenCalledTimes(1);
    expect(screen.queryByRole('slider')).not.toBeInTheDocument();
  });

  it.each(['date', 'close'] as const)(
    'resets on changed %s content under the same explicit identity',
    (field) => {
      const props = fixture();
      const view = render(<PriceChart {...props} />);
      zoomIn();
      const bars = props.bars.map((bar, index) =>
        index === 0
          ? { ...bar, ...(field === 'date' ? { date: '2026-01-20' } : { close: 20.5 }) }
          : bar,
      );
      const replacement = { ...props, bars };
      view.rerender(<PriceChart {...replacement} />);
      expectSlice(replacement, 0, 19);
      expect(screen.queryByRole('slider')).not.toBeInTheDocument();
    },
  );

  it('starts full on a true unmount without reading or writing browser persistence', () => {
    const props = fixture();
    const read = vi.spyOn(Storage.prototype, 'getItem');
    const write = vi.spyOn(Storage.prototype, 'setItem');
    const first = render(<PriceChart {...props} />);
    zoomIn();
    first.unmount();
    render(<PriceChart {...props} />);
    expectSlice(props, 0, 19);
    expect(read).not.toHaveBeenCalled();
    expect(write).not.toHaveBeenCalled();
    expect(fetcher).not.toHaveBeenCalled();
  });

  it('retains React window and DOM through real Activity cleanup while redrawing on return', () => {
    const props = fixture();
    const content = <PriceChart {...props} />;
    const view = render(<Activity mode="visible">{content}</Activity>);
    zoomIn();
    pan(2);
    const plot = screen.getByRole('img');
    const control = screen.getByRole('slider');
    const old = latest();
    const callback = observers[0].callback;
    view.rerender(<Activity mode="hidden">{content}</Activity>);
    expect(old.dispose).toHaveBeenCalledTimes(1);
    expect(observers[0].disconnect).toHaveBeenCalledTimes(1);
    act(() => callback());
    expect(old.resize).not.toHaveBeenCalled();
    view.rerender(<Activity mode="visible">{content}</Activity>);
    expect(screen.getByRole('img')).toBe(plot);
    expect(screen.getByRole('slider')).toBe(control);
    expectSlice(props, 2, 13);
    expect(charts).toHaveLength(2);
    expect(fetcher).not.toHaveBeenCalled();
  });

  it('contains a zoom draw failure and retries the chosen window without a GET', () => {
    const props = fixture();
    render(
      <>
        <p>独立主报价 40.000 CNY</p>
        <PriceChart {...props} />
      </>,
    );
    const original = latest();
    original.setOption.mockImplementationOnce(() => {
      throw new Error('renderer unavailable');
    });
    zoomIn();
    expect(screen.getByText('独立主报价 40.000 CNY')).toBeVisible();
    expect(screen.getByRole('alert')).toHaveTextContent('走势图暂不可绘制');
    expect(screen.getByRole('alert')).toHaveTextContent('不会使用样例曲线替代');
    expect(screen.queryByRole('group')).not.toBeInTheDocument();
    expect(original.dispose).toHaveBeenCalledTimes(1);
    fireEvent.click(
      within(screen.getByRole('alert')).getByRole('button', { name: '重新绘制走势图' }),
    );
    expect(screen.queryByRole('alert')).not.toBeInTheDocument();
    expectSlice(props, 8, 19);
    expect(fetcher).not.toHaveBeenCalled();
  });

  it('fences old resize callbacks after replacement while the current chart remains usable', () => {
    const props = fixture();
    const view = render(<PriceChart {...props} />);
    zoomIn();
    const old = latest();
    const callback = observers[0].callback;
    const next = { ...props, viewIdentity: 'fixture:TEST:SECOND:3m' };
    view.rerender(<PriceChart {...next} />);
    zoomIn();
    pan(1);
    const current = latest();
    const calls = current.setOption.mock.calls.length;
    old.resize.mockImplementation(() => {
      throw new Error('stale callback must not run');
    });
    act(() => callback());
    expect(old.resize).not.toHaveBeenCalled();
    expect(current.setOption).toHaveBeenCalledTimes(calls);
    expect(current.dispose).not.toHaveBeenCalled();
    expect(screen.queryByRole('alert')).not.toBeInTheDocument();
    expectSlice(next, 1, 12);
  });

  it('draws the latest chosen window when a previously zero-width chart first becomes ready', () => {
    width = 0;
    const props = fixture();
    render(<PriceChart {...props} />);
    zoomIn();
    pan(0);
    expect(mocked.init).not.toHaveBeenCalled();
    width = 640;
    act(() => observers[0].callback());
    expectSlice(props, 0, 11);
    expect(mocked.init).toHaveBeenCalledTimes(1);
  });

  it('resizes the existing chart without resetting its currently selected dates', () => {
    const props = fixture();
    render(<PriceChart {...props} />);
    zoomIn();
    pan(2);
    const chart = latest();
    width = 390;
    height = 302;
    act(() => observers[0].callback());
    expect(chart.resize).toHaveBeenCalledTimes(1);
    expect(mocked.init).toHaveBeenCalledTimes(1);
    expectSlice(props, 2, 13);
  });
});

// Logic-only ECharts doubles. Actual pixels, trusted inputs and timings are
// independently checked by the opt-in long-history browser suite.
describe('five-calendar-year component series invariants', () => {
  it.each([false, true])('keeps full MA prewarm after deep zoom/pan (supplied=%s)', (supplied) => {
    const props = longFixture(supplied);
    const original = JSON.stringify(props);
    expect(props.bars).toHaveLength(1305);
    expect(props.bars[0].date).toBe('2021-10-22');
    expect(props.bars.at(-1)!.date).toBe('2026-10-22');
    expect(props.bars.some((bar) => bar.date === '2024-02-29')).toBe(true);
    render(<PriceChart {...props} />);
    const chart = latest();
    deepLongWindow();
    expectSlice(props, 100, 161);
    // Independently summed integer-cent vectors, not fixture.expected(). These
    // first five must not become null through local-window MA recomputation.
    expect(seriesValues(0).slice(0, 5)).toEqual([4.6, 4.82, 4.18, 4.4, 4.34]);
    expect(seriesValues(1).slice(0, 5)).toEqual([4.34, 4.376, 4.368, 4.36, 4.468]);
    expect(seriesValues(2).slice(0, 5)).toEqual([3.979, 4.054, 4.086, 4.089, 4.121]);
    const originalCents = props.allBars.map((bar) => Math.round(bar.close * 100));
    for (const [series, period] of [
      [1, 5],
      [2, 20],
    ] as const) {
      const means = Array.from({ length: 62 }, (_, offset) => {
        const end = 100 + offset;
        const cents = originalCents.slice(end - period + 1, end + 1).reduce((a, b) => a + b, 0);
        return cents / (100 * period);
      });
      seriesValues(series).forEach((value, index) => expect(value).toBeCloseTo(means[index], 10));
      expect(option().yAxis.min).toBeLessThanOrEqual(Math.min(...means));
      expect(option().yAxis.max).toBeGreaterThanOrEqual(Math.max(...means));
    }
    fireEvent.click(screen.getByRole('button', { name: '复位日线图到本区间' }));
    expectSlice(props, 0, 1304);
    expect(seriesValues(1).slice(0, 5)).toEqual([null, null, null, null, 2.096]);
    expect(seriesValues(2).slice(0, 20)).toEqual([...Array(19).fill(null), 2.339]);
    expect(mocked.init).toHaveBeenCalledTimes(1);
    expect(chart.dispose).not.toHaveBeenCalled();
    expect(fetcher).not.toHaveBeenCalled();
    expect(JSON.stringify(props)).toBe(original);
  });

  it('preserves the five-year parent basis and local dates across real scale lifecycles', () => {
    const props = longFixture(true);
    render(<PriceChart {...props} />);
    deepLongWindow();
    const rawChart = latest();
    const dates = [...option().xAxis.data];
    fireEvent.click(
      within(screen.getByRole('group', { name: '图表价格刻度' })).getByRole('button', {
        name: '价格指数',
      }),
    );
    expect(rawChart.dispose).toHaveBeenCalledTimes(1);
    expect(mocked.init).toHaveBeenCalledTimes(2);
    const indexChart = latest();
    expect(option().xAxis.data).toEqual(dates);
    const expected = [
      [230, 241, 209, 220, 217],
      [217, 218.8, 218.4, 218, 223.4],
      [198.95, 202.7, 204.3, 204.45, 206.05],
    ];
    expected.forEach((values, series) =>
      values.forEach((value, index) => expect(seriesValues(series)[index]).toBeCloseTo(value, 10)),
    );
    expect(screen.getByText(/起点=100/)).toHaveTextContent('2021-10-22');
    expect(screen.getByText(/起点=100/)).toHaveTextContent('原价 2 CNY');
    fireEvent.click(
      within(screen.getByRole('group', { name: '图表价格刻度' })).getByRole('button', {
        name: '原始价格',
      }),
    );
    expect(indexChart.dispose).toHaveBeenCalledTimes(1);
    expect(mocked.init).toHaveBeenCalledTimes(3);
    expect(option().xAxis.data).toEqual(dates);
    expect(seriesValues(0)[0]).toBe(4.6);
    expect(seriesValues(1)[0]).toBe(4.34);
    expect(seriesValues(2)[0]).toBe(3.979);
    expect(fetcher).not.toHaveBeenCalled();
  });
});
