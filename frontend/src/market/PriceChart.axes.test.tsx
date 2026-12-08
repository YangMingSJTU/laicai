import { act, cleanup, fireEvent, render, screen } from '@testing-library/react';
import { Activity, type ComponentProps } from 'react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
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
  grid: { left: number; right: number; top: number; bottom: number };
  xAxis: {
    data: string[];
    axisLabel: { formatter: (date: string) => string; fontSize: number; hideOverlap: boolean };
  };
  yAxis: { min: number; max: number };
  series: { name: string; data: (number | null | { value: number })[] }[];
};
const bars: Bar[] = [
  { date: '2025-12-29', close: 2 },
  { date: '2025-12-30', close: 3 },
  { date: '2025-12-31', close: 4 },
  { date: '2026-01-01', close: 5 },
  { date: '2026-01-02', close: 6 },
  { date: '2026-01-05', close: 28 },
];
let charts: Chart[];
let observers: (() => void)[];
let fetcher: ReturnType<typeof vi.fn>;

function props(overrides: Partial<Props> = {}): Props {
  return {
    bars,
    allBars: bars,
    showMa: false,
    precision: 3,
    dataLabel: 'TEST坐标轴',
    currency: 'CNY',
    viewIdentity: 'fixture:TEST:AXES',
    ...overrides,
  };
}
function latest(): Option {
  return charts.at(-1)!.setOption.mock.calls.at(-1)![0] as Option;
}
function values(series = 0) {
  return latest().series[series].data.map((value) =>
    value !== null && typeof value === 'object' ? value.value : value,
  );
}
function labels(option = latest()) {
  return option.xAxis.data.map(option.xAxis.axisLabel.formatter);
}
function zoom() {
  fireEvent.click(screen.getByRole('button', { name: '放大日线图' }));
}
function pan(start: number) {
  fireEvent.change(screen.getByRole('slider', { name: '平移日线图日期区间' }), {
    target: { value: String(start) },
  });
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
        observers.push(callback);
      }
      observe = vi.fn();
      disconnect = vi.fn();
    },
  );
  fetcher = vi.fn(() => Promise.reject(new Error('UNEXPECTED_AXIS_FETCH')));
  vi.stubGlobal('fetch', fetcher);
});
afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});

describe('PriceChart dates belong to the current visible window', () => {
  it.each([
    ['a year boundary', bars],
    [
      'five calendar years',
      [
        { date: '2021-10-22', close: 2 },
        { date: '2024-02-29', close: 14 },
        { date: '2026-10-22', close: 28 },
      ],
    ],
  ])('includes the full ISO year on every tick across %s', (_name, input) => {
    render(<PriceChart {...props({ bars: input, allBars: input })} />);
    expect(labels()).toEqual(input.map((bar) => bar.date));
    expect(latest().xAxis.axisLabel).toMatchObject({ fontSize: 11, hideOverlap: true });
    expect(latest().grid).toEqual({ left: 54, right: 38, top: 24, bottom: 36 });
  });

  it.each([
    ['same-year months', bars.slice(0, 3)],
    ['a single date', bars.slice(0, 1)],
  ])('keeps compact month-day labels for %s', (_name, input) => {
    render(<PriceChart {...props({ bars: input, allBars: input })} />);
    expect(labels()).toEqual(input.map((bar) => bar.date.slice(5)));
  });

  it('changes full-year to same-year and back on the same local renderer without IO', () => {
    const input = props();
    const before = structuredClone(input.bars);
    render(<PriceChart {...input} />);
    const original = latest();
    expect(labels()).toEqual(bars.map((bar) => bar.date));
    zoom();
    zoom();
    expect(latest().xAxis.data).toEqual(bars.slice(3).map((bar) => bar.date));
    expect(labels()).toEqual(['01-01', '01-02', '01-05']);
    pan(0);
    expect(labels()).toEqual(['12-29', '12-30', '12-31']);
    pan(1);
    expect(labels()).toEqual(['2025-12-30', '2025-12-31', '2026-01-01']);
    fireEvent.click(screen.getByRole('button', { name: '复位日线图到本区间' }));
    expect(labels()).toEqual(bars.map((bar) => bar.date));
    expect(labels(original)).toEqual(bars.map((bar) => bar.date));
    expect(charts).toHaveLength(1);
    expect(charts[0].dispose).not.toHaveBeenCalled();
    expect(input.bars).toEqual(before);
    expect(fetcher).not.toHaveBeenCalled();
  });

  it('retains same-year formatting and exact window across resize and Activity', () => {
    const input = props();
    const view = render(
      <Activity mode="visible">
        <PriceChart {...input} />
      </Activity>,
    );
    zoom();
    zoom();
    act(() => observers[0]());
    expect(charts[0].resize).toHaveBeenCalledTimes(1);
    expect(labels()).toEqual(['01-01', '01-02', '01-05']);
    view.rerender(
      <Activity mode="hidden">
        <PriceChart {...input} />
      </Activity>,
    );
    view.rerender(
      <Activity mode="visible">
        <PriceChart {...input} />
      </Activity>,
    );
    expect(latest().xAxis.data).toEqual(bars.slice(3).map((bar) => bar.date));
    expect(labels()).toEqual(['01-01', '01-02', '01-05']);
    expect(fetcher).not.toHaveBeenCalled();
  });

  it('retains full dates and raw caption while index uses the original parent basis', () => {
    render(<PriceChart {...props()} />);
    fireEvent.click(screen.getByRole('button', { name: '价格指数' }));
    expect(labels()).toEqual(bars.map((bar) => bar.date));
    expect(values()).toEqual([100, 150, 200, 250, 300, 1400]);
    expect(latest().yAxis.min).toBe(0);
    expect(screen.getByText(/起点=100 · 基准/)).toHaveTextContent('2025-12-29 · 原价 2 CNY');
    expect(screen.getByRole('img')).toHaveAccessibleName(/最后价格指数 1400.00/);
    fireEvent.click(screen.getByRole('button', { name: '原始价格' }));
    expect(values()).toEqual(bars.map((bar) => bar.close));
    expect(latest().yAxis.min).toBe(0);
    expect(fetcher).not.toHaveBeenCalled();
  });
});

describe('PriceChart positive drawing bounds never manufacture negative prices', () => {
  it.each([
    ['positive long range', [2, 28], 0, 33.8],
    ['zero included', [0, 28], 0, 34.2],
    ['narrow positive range', [20, 21], 19.7, 21.3],
    ['constant price', [2, 2], 2, 2],
    ['constant zero', [0, 0], 0, 0],
    ['tiny positive input, existing decimal axis precision', [1e-9, 1e-6], 0, 0.1],
    ['large ordinary finite input', [1e12, 1.5e12], 8.9e11, 1.61e12],
    ['actual signed input is not clamped', [-2, 28], -8.6, 34.6],
  ])('%s keeps the series unchanged', (_name, prices, minimum, maximum) => {
    const input = prices.map((close, index) => ({ date: bars[index].date, close }));
    const before = structuredClone(input);
    render(<PriceChart {...props({ bars: input, allBars: input })} />);
    expect(latest().yAxis).toMatchObject({ min: minimum, max: maximum });
    expect(values()).toEqual(prices);
    expect(input).toEqual(before);
  });

  it('keeps enabled negative MA in the range and never clamps or edits its actual values', () => {
    const input = bars.slice(0, 2).map((bar, index) => ({ ...bar, close: [2, 28][index] }));
    const averages = { ma5: [-0.5, 2], ma20: [null, null] };
    const before = structuredClone(averages);
    render(<PriceChart {...props({ bars: input, allBars: input, showMa: true, averages })} />);
    expect(latest().yAxis.min).toBe(-6.8);
    expect(values(1)).toEqual([-0.5, 2]);
    expect(values(2)).toEqual([null, null]);
    fireEvent.click(screen.getByRole('button', { name: '价格指数' }));
    expect(values()).toEqual([100, 1400]);
    expect(values(1)).toEqual([-25, 100]);
    expect(values(2)).toEqual([null, null]);
    expect(latest().yAxis.min).toBe(-338.5);
    expect(averages).toEqual(before);
  });

  it('includes authorized zero MA but ignores hidden negative averages', () => {
    const input = bars.slice(0, 2).map((bar, index) => ({ ...bar, close: [2, 28][index] }));
    const averages = { ma5: [null, 0], ma20: [-100, -50] };
    const view = render(<PriceChart {...props({ bars: input, allBars: input, averages })} />);
    expect(latest().yAxis.min).toBe(0);
    expect(latest().series).toHaveLength(1);
    view.rerender(
      <PriceChart
        {...props({
          bars: input,
          allBars: input,
          showMa: true,
          averages: { ma5: averages.ma5, ma20: [null, null] },
        })}
      />,
    );
    expect(latest().yAxis.min).toBe(0);
    expect(values(1)).toEqual([null, 0]);
    expect(values(2)).toEqual([null, null]);
  });
});
