import { act, cleanup, fireEvent, render, screen, within } from '@testing-library/react';
import { Activity, type ComponentProps } from 'react';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import PriceChart from './PriceChart';
import type { MarketCoverage } from './market-coverage-api';

const mocked = vi.hoisted(() => ({
  init: vi.fn(),
  use: vi.fn(),
  expired: false,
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
vi.mock('./use-market-coverage', () => ({
  useMarketCoverage: () => ({ expired: mocked.expired }),
}));

const bars = Array.from({ length: 20 }, (_, index) => ({
  date: `2026-01-${String(index + 1).padStart(2, '0')}`,
  close: 10 + index,
}));
const dates = ['2026-01-23', '2026-01-27'];
const coverage = {
  status: 'later_completed_sessions',
  range: { last_date: bars.at(-1)!.date },
  later_completed_count: 2,
  latest_completed_date: dates.at(-1),
} as MarketCoverage;
type Props = ComponentProps<typeof PriceChart>;
const props = (): Props => ({
  bars,
  allBars: bars,
  showMa: true,
  precision: 2,
  dataLabel: 'TEST日期槽',
  calendarCoverage: {
    coverage,
    sessionProjection: {
      contract: 'market-session-projection/v1' as const,
      missing_completed_dates: dates,
    },
    checking: false,
    failed: false,
  },
});
type Option = {
  xAxis: { data: string[] };
  yAxis: { min: number; max: number };
  series: {
    data: (number | null | { value: number })[];
    markArea?: { data: [{ x: number; y: number }, { x: number; y: number }][] };
  }[];
  tooltip: { formatter?: (entries: unknown) => string };
};
let charts: {
  setOption: ReturnType<typeof vi.fn>;
  resize: ReturnType<typeof vi.fn>;
  dispatchAction: ReturnType<typeof vi.fn>;
  dispose: ReturnType<typeof vi.fn>;
}[];
let resizeCallbacks: (() => void)[];
const option = () => charts.at(-1)!.setOption.mock.calls.at(-1)![0] as Option;
const values = (series = 0) =>
  option().series[series].data.map((value) =>
    value !== null && typeof value === 'object' ? value.value : value,
  );
const choose = (name: string) => fireEvent.click(screen.getByRole('button', { name }));

beforeEach(() => {
  mocked.expired = false;
  charts = [];
  resizeCallbacks = [];
  mocked.init.mockReset().mockImplementation(() => {
    const chart = {
      setOption: vi.fn(),
      resize: vi.fn(),
      dispatchAction: vi.fn(),
      dispose: vi.fn(),
    };
    charts.push(chart);
    return chart;
  });
  vi.spyOn(HTMLElement.prototype, 'clientWidth', 'get').mockReturnValue(640);
  vi.spyOn(HTMLElement.prototype, 'clientHeight', 'get').mockReturnValue(302);
  vi.stubGlobal(
    'ResizeObserver',
    class {
      constructor(callback: () => void) {
        resizeCallbacks.push(callback);
      }
      observe() {}
      disconnect() {}
    },
  );
  vi.stubGlobal(
    'fetch',
    vi.fn(() => Promise.reject(new Error('UNEXPECTED_TAIL_FETCH'))),
  );
});
afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});

it('adds only exact disclosed dates and nulls after explicit selection', () => {
  render(<PriceChart {...props()} />);
  expect(option().xAxis.data).toEqual(bars.map((bar) => bar.date));
  choose('含未收录日期');
  expect(option().xAxis.data).toEqual([...bars.map((bar) => bar.date), ...dates]);
  expect(values()).toEqual([...bars.map((bar) => bar.close), null, null]);
  expect(values(1).slice(-2)).toEqual([null, null]);
  expect(values(2).slice(-2)).toEqual([null, null]);
  expect(screen.getByText(/未收录日期不是零价格/)).toBeVisible();
  expect(fetch).not.toHaveBeenCalled();
});

it('keeps the independent original price window when returning from a null-only tail', () => {
  render(<PriceChart {...props()} />);
  choose('放大日线图');
  const original = [...option().xAxis.data];
  choose('含未收录日期');
  for (let index = 0; index < 8; index++) {
    const zoom = screen.getByRole('button', { name: '放大日线图' });
    if (!zoom.hasAttribute('disabled')) fireEvent.click(zoom);
  }
  expect(option().xAxis.data).toEqual(dates);
  expect(values()).toEqual([null, null]);
  expect(Number.isFinite(option().yAxis.min)).toBe(true);
  expect(Number.isFinite(option().yAxis.max)).toBe(true);
  choose('仅已有价格');
  expect(option().xAxis.data).toEqual(original);
});

it('withdraws current missing-day drawing during recheck without changing the original window', () => {
  const input = props();
  const view = render(<PriceChart {...input} />);
  choose('放大日线图');
  const original = [...option().xAxis.data];
  choose('含未收录日期');
  view.rerender(
    <PriceChart {...input} calendarCoverage={{ ...input.calendarCoverage, checking: true }} />,
  );
  expect(option().xAxis.data).toEqual(original);
  expect(screen.queryByRole('button', { name: '含未收录日期' })).not.toBeInTheDocument();
});

it('gives a single missing day a nonzero real-pixel region without ordinal rounding', () => {
  const input = props();
  input.calendarCoverage!.coverage = {
    ...coverage,
    later_completed_count: 1,
    latest_completed_date: dates[0],
  };
  input.calendarCoverage!.sessionProjection = {
    contract: 'market-session-projection/v1',
    missing_completed_dates: dates.slice(0, 1),
  };
  render(<PriceChart {...input} />);
  choose('含未收录日期');
  const region = option().series[0].markArea!.data[0];
  expect(region[0].x).toBeGreaterThanOrEqual(54);
  expect(region[1].x).toBe(640 - 38);
  expect(region[1].x - region[0].x).toBeGreaterThan(0);
  expect(region[0].y).toBe(24);
  expect(region[1].y).toBe(302 - 36);
});

it('recomputes the missing region on the same mounted canvas after a container resize', () => {
  render(<PriceChart {...props()} />);
  choose('含未收录日期');
  choose('放大日线图');
  const before = option().xAxis.data;
  const chart = charts.at(-1)!;
  const initializations = mocked.init.mock.calls.length;
  vi.spyOn(HTMLElement.prototype, 'clientWidth', 'get').mockReturnValue(305);
  vi.spyOn(HTMLElement.prototype, 'clientHeight', 'get').mockReturnValue(255);
  act(() => resizeCallbacks.at(-1)!());
  const region = option().series[0].markArea!.data[0];
  expect(chart.resize).toHaveBeenCalledOnce();
  expect(chart.dispatchAction).toHaveBeenCalledWith({
    type: 'updateAxisPointer',
    currTrigger: 'leave',
  });
  expect(mocked.init).toHaveBeenCalledTimes(initializations);
  expect(option().xAxis.data).toEqual(before);
  expect(chart.setOption.mock.calls.at(-1)![1]).toEqual({ notMerge: true });
  expect(region[1]).toEqual({ x: 305 - 38, y: 255 - 36 });
  expect(region[0].x).toBeLessThan(region[1].x);
  expect(fetch).not.toHaveBeenCalled();
});

it.each(['checking', 'failed', 'expired', 'unknown', 'range', 'count', 'latest'])(
  'does not infer a current tail from %s metadata',
  (kind) => {
    const input = props();
    if (kind === 'checking') input.calendarCoverage!.checking = true;
    if (kind === 'failed') input.calendarCoverage!.failed = true;
    if (kind === 'expired') mocked.expired = true;
    if (kind === 'unknown')
      input.calendarCoverage!.coverage = { ...coverage, status: 'calendar_unknown' };
    if (kind === 'range')
      input.calendarCoverage!.coverage = {
        ...coverage,
        range: { ...coverage.range, last_date: '2026-01-19' },
      };
    if (kind === 'count')
      input.calendarCoverage!.coverage = { ...coverage, later_completed_count: 3 };
    if (kind === 'latest')
      input.calendarCoverage!.coverage = { ...coverage, latest_completed_date: '2026-01-28' };
    render(<PriceChart {...input} />);
    expect(screen.queryByRole('button', { name: '含未收录日期' })).not.toBeInTheDocument();
    expect(option().xAxis.data).toEqual(bars.map((bar) => bar.date));
  },
);

it('keeps the parent index basis and prewarmed MA through both axis modes', () => {
  const input = props();
  input.averages = {
    ma5: bars.map((_, i) => (i === 0 ? null : 20 + i)),
    ma20: bars.map((_, i) => (i === 0 ? null : 40 + i)),
  };
  render(<PriceChart {...input} />);
  fireEvent.click(
    within(screen.getByRole('group', { name: '图表价格刻度' })).getByRole('button', {
      name: '价格指数',
    }),
  );
  const before = values();
  const maBefore = values(1);
  choose('含未收录日期');
  expect(values()).toEqual([...before, null, null]);
  expect(values(1)).toEqual([...maBefore, null, null]);
  expect(screen.getByText(/起点=100/)).toHaveTextContent('2026-01-01');
  choose('放大日线图');
  expect(
    values()
      .filter((v) => v !== null)
      .at(0),
  ).not.toBe(100);
  choose('仅已有价格');
  expect(values()).toEqual(before);
  expect(screen.getByText(/起点=100/)).toHaveTextContent('原价 10');
});

it('makes null-date tooltips explicit while preserving observed and suspension values', () => {
  render(<PriceChart {...props()} suspendedDates={[bars[5].date]} />);
  choose('含未收录日期');
  const formatter = option().tooltip.formatter!;
  expect(formatter([{ dataIndex: 20 }])).toBe(
    '2026-01-23<br>本快照未收录<br>价格与均线均未知，不表示停牌',
  );
  expect(formatter([{ dataIndex: 5 }])).toContain('收盘价：15.00');
  expect(formatter([{ dataIndex: 5 }])).toContain('来源标记停牌');
  expect(formatter([{ dataIndex: 0 }])).toContain('样本不足');
  for (const value of [[], null, [{ dataIndex: -1 }], [{ dataIndex: '20' }], [{ dataIndex: 50 }]])
    expect(formatter(value)).toBe('');
});

it('preserves a local tail date window on a later admitted extension', () => {
  const input = props();
  const view = render(<PriceChart {...input} />);
  choose('含未收录日期');
  choose('放大日线图');
  const previous = [...option().xAxis.data];
  const extended = {
    ...input.calendarCoverage!,
    coverage: { ...coverage, later_completed_count: 3, latest_completed_date: '2026-01-30' },
    sessionProjection: {
      contract: 'market-session-projection/v1' as const,
      missing_completed_dates: [...dates, '2026-01-30'],
    },
  };
  view.rerender(<PriceChart {...input} calendarCoverage={extended} />);
  expect(option().xAxis.data).toEqual(previous);
  choose('复位日线图到本区间');
  expect(option().xAxis.data.at(-1)).toBe('2026-01-30');
  choose('仅已有价格');
  expect(option().xAxis.data).toEqual(bars.map((bar) => bar.date));
});

it('checks expiry on Activity restoration and does not persist the view after a true unmount', () => {
  const input = props();
  const view = render(
    <Activity mode="visible">
      <PriceChart {...input} />
    </Activity>,
  );
  choose('放大日线图');
  const previous = [...option().xAxis.data];
  choose('含未收录日期');
  view.rerender(
    <Activity mode="hidden">
      <PriceChart {...input} />
    </Activity>,
  );
  mocked.expired = true;
  view.rerender(
    <Activity mode="visible">
      <PriceChart {...input} />
    </Activity>,
  );
  expect(option().xAxis.data).toEqual(previous);
  expect(screen.queryByRole('button', { name: '含未收录日期' })).not.toBeInTheDocument();
  view.unmount();
  mocked.expired = false;
  render(<PriceChart {...input} />);
  expect(option().xAxis.data).toEqual(bars.map((bar) => bar.date));
  expect(screen.getByRole('button', { name: '仅已有价格' })).toHaveAttribute(
    'aria-pressed',
    'true',
  );
});
