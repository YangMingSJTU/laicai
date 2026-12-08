import { act, cleanup, fireEvent, render, screen, within } from '@testing-library/react';
import { Activity, type ComponentProps } from 'react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import PriceComparisonChart from './PriceComparisonChart';

const mocked = vi.hoisted(() => ({ init: vi.fn(), use: vi.fn() }));
vi.mock('echarts/core', () => mocked);
vi.mock('echarts/charts', () => ({ LineChart: {} }));
vi.mock('echarts/components', () => ({ GridComponent: {}, TooltipComponent: {} }));
vi.mock('echarts/renderers', () => ({ CanvasRenderer: {} }));

type Props = ComponentProps<typeof PriceComparisonChart>;
type Chart = {
  setOption: ReturnType<typeof vi.fn>;
  resize: ReturnType<typeof vi.fn>;
  dispose: ReturnType<typeof vi.fn>;
};
type Option = {
  tooltip: {
    confine: boolean;
    extraCssText: string;
    axisPointer: { type: string };
    formatter: (params: unknown) => string;
  };
  xAxis: { data: string[]; axisLabel: { formatter: (date: string) => string } };
  yAxis: { min: number; max: number };
  series: {
    data: (number | null)[];
    smooth: boolean;
    connectNulls: boolean;
    showAllSymbol: boolean;
    lineStyle: { color: string; type: string };
  }[];
};
let charts: Chart[];
let observers: { callback: () => void; disconnect: ReturnType<typeof vi.fn> }[];
let width: number;
let fetcher: ReturnType<typeof vi.fn>;

function fixture(overrides: Partial<Props> = {}): Props {
  const dates = Array.from({ length: 20 }, (_, index) =>
    new Date(Date.UTC(2025, 11, 22 + index)).toISOString().slice(0, 10),
  );
  return {
    identity: 'real:LEFT:snapshot-a:RIGHT:receipt-b:3m',
    leftLabel: '沪深300 ETF',
    rightLabel: '贵州茅台',
    result: {
      status: 'ready',
      basis: { date: dates[0], left: 2, right: 1000 },
      dates,
      left: dates.map((_, index) => (index === 2 ? null : 100 + index)),
      right: dates.map((_, index) => (index === 4 ? null : 100 + index * 2)),
      commonCount: 18,
      missingLeft: 1,
      missingRight: 1,
    },
    ...overrides,
  };
}
function latest() {
  return charts.at(-1)!;
}
function option(): Option {
  return latest().setOption.mock.calls.at(-1)![0] as Option;
}
function zoom() {
  fireEvent.click(screen.getByRole('button', { name: '放大价格比较图' }));
}
function pan(start: number) {
  fireEvent.change(screen.getByRole('slider', { name: '平移价格比较图日期区间' }), {
    target: { value: String(start) },
  });
}
function expectWindow(props: Props, start: number, end: number) {
  expect(option().xAxis.data).toEqual(props.result.dates.slice(start, end + 1));
  expect(option().series[0].data).toEqual(props.result.left.slice(start, end + 1));
  expect(option().series[1].data).toEqual(props.result.right.slice(start, end + 1));
  const group = screen.getByRole('group', { name: '价格比较图局部视图' });
  expect(group).toHaveTextContent(
    `${end - start + 1} / ${props.result.dates.length} 个实际记录日期`,
  );
  expect(group.querySelectorAll('time')[0]).toHaveAttribute('datetime', props.result.dates[start]);
  expect(group.querySelectorAll('time')[1]).toHaveAttribute('datetime', props.result.dates[end]);
}

beforeEach(() => {
  charts = [];
  observers = [];
  width = 640;
  mocked.init.mockReset().mockImplementation(() => {
    const chart = { setOption: vi.fn(), resize: vi.fn(), dispose: vi.fn() };
    charts.push(chart);
    return chart;
  });
  vi.spyOn(HTMLElement.prototype, 'clientWidth', 'get').mockImplementation(() => width);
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
  fetcher = vi.fn(() => Promise.reject(new Error('UNEXPECTED_COMPARISON_FETCH')));
  vi.stubGlobal('fetch', fetcher);
});
afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});

describe('PriceComparisonChart local drawing', () => {
  it('draws only two un-smoothed solid index lines and preserves null gaps and input data', () => {
    const props = fixture();
    const before = JSON.stringify(props);
    render(<PriceComparisonChart {...props} />);
    expectWindow(props, 0, 19);
    expect(option().series).toHaveLength(2);
    for (const series of option().series) {
      expect(series).toMatchObject({ smooth: false, connectNulls: false, showAllSymbol: true });
      expect(series.lineStyle.type).toBe('solid');
    }
    expect(option().series.map((series) => series.lineStyle.color)).toEqual(['#346df1', '#138b86']);
    expect(screen.getByRole('img')).toHaveClass('pc-chart');
    expect(screen.getByRole('img')).not.toHaveClass('price-chart');
    expect(screen.getByText(/起点=100/)).toHaveTextContent('2025-12-22');
    expect(screen.getByText(/起点=100/)).toHaveTextContent('2');
    expect(screen.getByText(/起点=100/)).toHaveTextContent('1000');
    expect(JSON.stringify(props)).toBe(before);
    expect(fetcher).not.toHaveBeenCalled();
  });

  it('zooms and pans one instance without rebasing either parent series or fetching', () => {
    const props = fixture();
    render(<PriceComparisonChart {...props} />);
    const chart = latest();
    zoom();
    pan(2);
    expectWindow(props, 2, 13);
    expect(option().series[0].data[0]).toBeNull();
    expect(option().series[1].data[0]).toBe(104);
    expect(screen.getByText(/起点=100/)).toHaveTextContent('2025-12-22');
    fireEvent.click(screen.getByRole('button', { name: '缩小价格比较图' }));
    expectWindow(props, 0, 19);
    zoom();
    fireEvent.click(screen.getByRole('button', { name: '复位价格比较图到本区间' }));
    expectWindow(props, 0, 19);
    expect(mocked.init).toHaveBeenCalledTimes(1);
    expect(chart.dispose).not.toHaveBeenCalled();
    expect(fetcher).not.toHaveBeenCalled();
  });

  it('retains the window and renderer for equivalent array replacements', () => {
    const props = fixture();
    const view = render(<PriceComparisonChart {...props} />);
    zoom();
    pan(1);
    view.rerender(<PriceComparisonChart {...props} result={structuredClone(props.result)} />);
    expectWindow(props, 1, 12);
    expect(mocked.init).toHaveBeenCalledTimes(1);
  });

  it.each(['identity', 'date', 'price', 'basis'] as const)(
    'resets only its window on changed %s',
    (field) => {
      const props = fixture();
      const view = render(<PriceComparisonChart {...props} />);
      zoom();
      const old = latest();
      const next = structuredClone(props);
      if (field === 'identity') next.identity += ':new';
      if (field === 'date') next.result.dates[0] = '2025-12-21';
      if (field === 'price') next.result.left[1] = 100.5;
      if (field === 'basis') next.result.basis.left = 3;
      view.rerender(<PriceComparisonChart {...next} />);
      expectWindow(next, 0, 19);
      expect(old.dispose).toHaveBeenCalledTimes(1);
      expect(screen.queryByRole('slider')).not.toBeInTheDocument();
    },
  );

  it('uses full years only when the selected local window crosses a year', () => {
    const props = fixture();
    render(<PriceComparisonChart {...props} />);
    expect(option().xAxis.axisLabel.formatter('2025-12-22')).toBe('2025-12-22');
    zoom();
    zoom();
    expect(option().xAxis.data[0]).toBe('2026-01-03');
    expect(option().xAxis.axisLabel.formatter('2026-01-03')).toBe('01-03');
    fireEvent.click(screen.getByRole('button', { name: '复位价格比较图到本区间' }));
    expect(option().xAxis.axisLabel.formatter('2025-12-22')).toBe('2025-12-22');
    expect(option().yAxis.min).toBeGreaterThanOrEqual(0);
  });

  it('bounds a native crosshair tooltip, escapes both labels and reports null without zero', () => {
    const props = fixture({ leftLabel: '<img src=x onerror=alert(1)>', rightLabel: 'A&B "基金"' });
    render(<PriceComparisonChart {...props} />);
    const tooltip = option().tooltip;
    expect(tooltip.confine).toBe(true);
    expect(tooltip.axisPointer.type).toBe('cross');
    expect(tooltip.extraCssText).toContain('max-width:100%');
    expect(tooltip.extraCssText).toContain('overflow-wrap:anywhere');
    const html = tooltip.formatter([{ dataIndex: 2, axisValue: '<svg/onload=alert(1)>' }]);
    expect(html).toContain('2025-12-24');
    expect(html).toContain('&lt;img src=x onerror=alert(1)&gt;');
    expect(html).toContain('A&amp;B &quot;基金&quot;');
    expect(html).not.toContain('<img');
    expect(html).not.toContain('<svg');
    expect(html).toContain('当日无记录');
    expect(html).toContain('104.00');
    expect(tooltip.formatter([{ dataIndex: -1 }])).toBe('');
    expect(tooltip.formatter([])).toBe('');
    expect(screen.getAllByText(props.leftLabel)).not.toHaveLength(0);
    expect(document.querySelector('img')).not.toBeInTheDocument();
  });

  it('retains the React viewport through Activity while fencing disposed callbacks', () => {
    const props = fixture();
    const content = <PriceComparisonChart {...props} />;
    const view = render(<Activity mode="visible">{content}</Activity>);
    zoom();
    pan(2);
    const plot = screen.getByRole('img');
    const old = latest();
    const callback = observers[0].callback;
    view.rerender(<Activity mode="hidden">{content}</Activity>);
    expect(old.dispose).toHaveBeenCalledTimes(1);
    expect(observers[0].disconnect).toHaveBeenCalledTimes(1);
    act(() => callback());
    expect(old.resize).not.toHaveBeenCalled();
    view.rerender(<Activity mode="visible">{content}</Activity>);
    expect(screen.getByRole('img')).toBe(plot);
    expectWindow(props, 2, 13);
    expect(mocked.init).toHaveBeenCalledTimes(2);
    expect(fetcher).not.toHaveBeenCalled();
  });

  it('waits for actual dimensions and draws the latest selected window when ready', () => {
    width = 0;
    const props = fixture();
    render(<PriceComparisonChart {...props} />);
    zoom();
    pan(0);
    expect(mocked.init).not.toHaveBeenCalled();
    width = 390;
    act(() => observers[0].callback());
    expectWindow(props, 0, 11);
    expect(mocked.init).toHaveBeenCalledTimes(1);
  });

  it.each(['init', 'draw', 'resize'] as const)(
    'contains %s failure and offers a local retry only',
    (phase) => {
      const props = fixture();
      if (phase === 'init')
        mocked.init.mockImplementationOnce(() => {
          throw new Error('private detail');
        });
      render(<PriceComparisonChart {...props} />);
      if (phase === 'draw') {
        latest().setOption.mockImplementationOnce(() => {
          throw new Error('private detail');
        });
        zoom();
      }
      if (phase === 'resize') {
        latest().resize.mockImplementationOnce(() => {
          throw new Error('private detail');
        });
        act(() => observers[0].callback());
      }
      const alert = screen.getByRole('alert');
      expect(alert).toHaveTextContent('价格比较图暂不可绘制');
      expect(alert).not.toHaveTextContent('private detail');
      expect(screen.queryByRole('img')).not.toBeInTheDocument();
      fireEvent.click(within(alert).getByRole('button', { name: '重新绘制价格比较图' }));
      expect(screen.queryByRole('alert')).not.toBeInTheDocument();
      expectWindow(props, phase === 'draw' ? 8 : 0, 19);
      expect(fetcher).not.toHaveBeenCalled();
    },
  );
});
