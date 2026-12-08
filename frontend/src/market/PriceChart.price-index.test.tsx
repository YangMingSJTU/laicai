import { cleanup, fireEvent, render, screen, within } from '@testing-library/react';
import { Activity, type ComponentProps, type ReactNode } from 'react';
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

type Props = ComponentProps<typeof PriceChart> & {
  renderFooter?: (scale: 'price' | 'index') => ReactNode;
};
type Option = {
  xAxis: { data: string[] };
  yAxis: { min: number; max: number; axisLabel: { formatter: (value: number) => string } };
  tooltip: {
    valueFormatter: (value: number | null) => string;
    confine?: boolean;
    extraCssText?: string;
  };
  series: {
    name: string;
    data: (number | null | { value: number; symbol?: string })[];
    tooltip?: { valueFormatter: (value: number | null, index: number) => string };
  }[];
};
let charts: {
  setOption: ReturnType<typeof vi.fn>;
  resize: ReturnType<typeof vi.fn>;
  dispose: ReturnType<typeof vi.fn>;
}[];
let observers: { callback: () => void; disconnect: ReturnType<typeof vi.fn> }[];
let fetcher: ReturnType<typeof vi.fn>;
const allBars: Bar[] = Array.from({ length: 40 }, (_, index) => ({
  date: new Date(Date.UTC(2026, 0, index + 1)).toISOString().slice(0, 10),
  close: (index + 1) * 2,
}));
const fixture = (overrides: Partial<Props> = {}): Props => ({
  bars: allBars.slice(-20),
  allBars,
  showMa: false,
  precision: 3,
  currency: 'CNY',
  dataLabel: 'TEST刻度',
  viewIdentity: 'fixture:TEST:PRICE-INDEX:3m',
  ...overrides,
});
const latest = () => charts.at(-1)!;
const option = () => latest().setOption.mock.calls.at(-1)![0] as Option;
const values = (series = 0) =>
  option().series[series].data.map((value) =>
    value !== null && typeof value === 'object' ? value.value : value,
  );
const scaleGroup = () => screen.getByRole('group', { name: '图表价格刻度' });
const index = () => fireEvent.click(within(scaleGroup()).getByRole('button', { name: '价格指数' }));
const price = () => fireEvent.click(within(scaleGroup()).getByRole('button', { name: '原始价格' }));
const zoom = () => fireEvent.click(screen.getByRole('button', { name: '放大日线图' }));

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
  fetcher = vi.fn(() => Promise.reject(new Error('UNEXPECTED_INDEX_FETCH')));
  vi.stubGlobal('fetch', fetcher);
});
afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});

describe('local price scale without changing source values', () => {
  it('keeps the original raw series and accessible label by default', () => {
    const props = fixture();
    render(<PriceChart {...props} />);
    expect(values()).toEqual(props.bars.map((bar) => bar.close));
    expect(screen.getByRole('img')).toHaveAccessibleName(
      'TEST刻度日线收盘价走势图，2026-01-21 至 2026-02-09，最后收盘价 80.000 CNY',
    );
  });

  it('confines an original-price ETF tooltip without requiring index or suspension metadata', () => {
    const props = fixture({ showMa: true });
    render(<PriceChart {...props} />);
    expect(option().tooltip.confine).toBe(true);
    expect(option().tooltip.extraCssText).toBe(
      'max-width:100%;box-sizing:border-box;white-space:normal;',
    );
    expect(option().tooltip.extraCssText).not.toMatch(/overflow|ellipsis|font-size/);
    expect(option().tooltip.valueFormatter(4.73)).toBe('4.730');
    expect(option().tooltip.valueFormatter(null)).toBe('样本不足');
    expect(option().series.map((series) => series.name)).toEqual(['收盘价', 'MA5', 'MA20']);
    expect(values()).toEqual(props.bars.map((bar) => bar.close));
  });

  it('offers the two explicit local scales and normalizes the admitted parent range from 100', () => {
    const props = fixture();
    const original = JSON.stringify(props);
    render(<PriceChart {...props} />);
    expect(within(scaleGroup()).getByRole('button', { name: '原始价格' })).toHaveAttribute(
      'aria-pressed',
      'true',
    );
    index();
    expect(option().series[0].name).toBe('价格指数');
    expect(values()).toEqual(props.bars.map((bar) => (100 * bar.close) / 42));
    expect(values()[0]).toBe(100);
    expect(JSON.stringify(props)).toBe(original);
    expect(fetcher).not.toHaveBeenCalled();
  });

  it('names the actual parent basis and never borrows the earlier MA prewarm price', () => {
    render(<PriceChart {...fixture()} />);
    index();
    const basis = screen.getByText(/起点=100/);
    expect(basis).toHaveTextContent('2026-01-21');
    expect(basis).toHaveTextContent('42 CNY');
    expect(screen.getByText(/不含分红、费用及持仓/)).toBeVisible();
    expect(screen.getByRole('img')).toHaveAccessibleName(/价格指数/);
    expect(screen.getByRole('img')).not.toHaveAccessibleName(/最后收盘价/);
  });

  it('keeps the exact current window when changing either scale', () => {
    render(<PriceChart {...fixture()} />);
    zoom();
    const dates = [...option().xAxis.data];
    index();
    expect(option().xAxis.data).toEqual(dates);
    expect(values()[0]).toBeCloseTo((100 * 58) / 42);
    price();
    expect(option().xAxis.data).toEqual(dates);
    expect(values()[0]).toBe(58);
  });

  it('renders its parent footer from the same selected scale without a synchronization effect', () => {
    render(
      <PriceChart
        {...fixture()}
        renderFooter={(scale) => <div data-testid="parent-footer">{scale}</div>}
      />,
    );
    expect(screen.getByTestId('parent-footer')).toHaveTextContent('price');
    index();
    expect(screen.getByTestId('parent-footer')).toHaveTextContent('index');
    price();
    expect(screen.getByTestId('parent-footer')).toHaveTextContent('price');
  });

  it('rejects a zero first basis without selecting a later fallback and keeps a way back to price', () => {
    const bars = [{ date: '2026-01-01', close: 0 }, ...allBars.slice(1, 3)];
    render(<PriceChart {...fixture({ bars, allBars: bars })} />);
    index();
    expect(screen.getByRole('alert')).toHaveTextContent('价格指数暂不可绘制');
    expect(screen.queryByRole('img')).not.toBeInTheDocument();
    price();
    expect(screen.getByRole('img')).toHaveAccessibleName(/日线收盘价走势图/);
    expect(values()[0]).toBe(0);
  });

  it('uses supplied full-range MA values with the same price basis and preserves nulls', () => {
    const averages = {
      ma5: Array.from({ length: 20 }, (_, i) => (i === 0 ? null : 21 + i)),
      ma20: Array.from({ length: 20 }, (_, i) => 84 + i),
    };
    const original = JSON.stringify(averages);
    render(<PriceChart {...fixture({ showMa: true, averages })} />);
    index();
    zoom();
    expect(option().series.map((series) => series.name)).toEqual([
      '价格指数',
      'MA5 指数',
      'MA20 指数',
    ]);
    expect(values(1)).toEqual(
      averages.ma5.slice(8).map((value) => (value === null ? null : (100 * value) / 42)),
    );
    expect(values(2)).toEqual(averages.ma20.slice(8).map((value) => (100 * value) / 42));
    expect(option().yAxis.max).toBeGreaterThan(Math.max(...(values(2) as number[])));
    expect(JSON.stringify(averages)).toBe(original);
    price();
    expect(values(1)).toEqual(averages.ma5.slice(8));
  });

  it('warms local MA over all original inputs before indexing and never restarts it on zoom', () => {
    render(<PriceChart {...fixture({ showMa: true })} />);
    index();
    expect(values(1)[0]).toBeCloseTo((100 * 38) / 42);
    expect(values(2)[0]).toBeCloseTo((100 * 23) / 42);
    const completeMa5 = values(1);
    const completeMa20 = values(2);
    zoom();
    expect(values(1)).toEqual(completeMa5.slice(8));
    expect(values(2)).toEqual(completeMa20.slice(8));
  });

  it('ignores unavailable hidden MA input instead of creating or authorizing an MA series', () => {
    render(
      <PriceChart {...fixture({ showMa: false, averages: { ma5: [NaN], ma20: [Infinity] } })} />,
    );
    index();
    expect(option().series).toHaveLength(1);
    expect(screen.queryByRole('alert')).not.toBeInTheDocument();
    expect(screen.getByRole('img')).not.toHaveAccessibleName(/MA5/);
  });

  it('keeps the index axis and tooltip dimensionless with two decimals and original null meaning', () => {
    render(<PriceChart {...fixture()} />);
    index();
    expect(option().yAxis.axisLabel.formatter(123.456)).toBe('123.46');
    expect(option().tooltip.valueFormatter(123.456)).toBe('123.46');
    expect(option().tooltip.valueFormatter(null)).toBe('样本不足');
    expect(option().tooltip.confine).toBe(true);
    expect(option().tooltip.extraCssText).toBe(
      'max-width:100%;box-sizing:border-box;white-space:normal;',
    );
    expect(screen.getByRole('img')).toHaveAccessibleName(/最后价格指数 190\.48，起点=100/);
    price();
    expect(option().tooltip.valueFormatter(123.456)).toBe('123.456');
    expect(option().tooltip.confine).toBe(true);
    expect(option().tooltip.extraCssText).toBe(
      'max-width:100%;box-sizing:border-box;white-space:normal;',
    );
  });

  it('keeps a suspended marker on its original indexed datum and explains the conversion honestly', () => {
    const props = fixture({ suspendedDates: ['2026-01-21'] });
    render(<PriceChart {...props} />);
    index();
    expect(option().series[0].data[0]).toMatchObject({ value: 100, symbol: 'diamond' });
    expect(option().series[0].tooltip?.valueFormatter(100, 0)).toBe(
      '100.00 · 来源标记停牌，非成交价格更新',
    );
    expect(option().series[0].tooltip?.valueFormatter(105, 1)).toBe('105.00');
    expect(option().series[0].tooltip?.valueFormatter(null, 0)).toBe('样本不足');
    const dates = screen.getByText('停牌日期');
    fireEvent.click(dates);
    expect(dates.closest('details')).toHaveTextContent('由原始收盘价换算');
    expect(dates.closest('details')).not.toHaveTextContent('图中保留来源原始收盘价');
  });

  it('retains the index scale through a real parent range change but resets window and basis', () => {
    const props = fixture();
    const view = render(<PriceChart {...props} />);
    index();
    zoom();
    const replacement = allBars.slice(-10);
    view.rerender(
      <PriceChart {...props} bars={replacement} viewIdentity="fixture:TEST:PRICE-INDEX:1m" />,
    );
    expect(within(scaleGroup()).getByRole('button', { name: '价格指数' })).toHaveAttribute(
      'aria-pressed',
      'true',
    );
    expect(option().xAxis.data).toEqual(replacement.map((bar) => bar.date));
    expect(values()[0]).toBe(100);
    expect(screen.getByText(/起点=100/)).toHaveTextContent('62 CNY');
    expect(screen.queryByRole('slider')).not.toBeInTheDocument();
  });

  it('recomputes the basis when adopted raw contents change under the same explicit identity', () => {
    const props = fixture();
    const view = render(<PriceChart {...props} />);
    index();
    zoom();
    const bars = props.bars.map((bar) => ({ ...bar, close: bar.close + 10 }));
    view.rerender(<PriceChart {...props} bars={bars} />);
    expect(values()[0]).toBe(100);
    expect(values()).toHaveLength(20);
    expect(screen.getByText(/起点=100/)).toHaveTextContent('52 CNY');
  });

  it('does not reset mode or local viewport for equivalent bars, MA visibility or supplied MA changes', () => {
    const props = fixture();
    const view = render(<PriceChart {...props} />);
    index();
    zoom();
    const dates = option().xAxis.data;
    view.rerender(<PriceChart {...props} bars={props.bars.map((bar) => ({ ...bar }))} showMa />);
    expect(option().xAxis.data).toEqual(dates);
    expect(option().series[0].name).toBe('价格指数');
    view.rerender(
      <PriceChart
        {...props}
        showMa
        averages={{ ma5: Array(20).fill(42), ma20: Array(20).fill(null) }}
      />,
    );
    expect(option().xAxis.data).toEqual(dates);
    expect(values(1)).toEqual(Array(12).fill(100));
    expect(values(2)).toEqual(Array(12).fill(null));
  });

  it('retains its mode, window and native controls while Activity cleans and restores effects', () => {
    const content = <PriceChart {...fixture()} />;
    const view = render(<Activity mode="visible">{content}</Activity>);
    index();
    zoom();
    const dates = option().xAxis.data;
    const plot = screen.getByRole('img');
    const tools = scaleGroup();
    const old = latest();
    view.rerender(<Activity mode="hidden">{content}</Activity>);
    expect(old.dispose).toHaveBeenCalledTimes(1);
    view.rerender(<Activity mode="visible">{content}</Activity>);
    expect(screen.getByRole('img')).toBe(plot);
    expect(scaleGroup()).toBe(tools);
    expect(option().xAxis.data).toEqual(dates);
    expect(option().series[0].name).toBe('价格指数');
    expect(fetcher).not.toHaveBeenCalled();
  });

  it('starts at original prices after a genuine unmount without saving mode or indices', () => {
    const read = vi.spyOn(Storage.prototype, 'getItem');
    const write = vi.spyOn(Storage.prototype, 'setItem');
    const first = render(<PriceChart {...fixture()} />);
    index();
    zoom();
    first.unmount();
    render(<PriceChart {...fixture()} />);
    expect(option().series[0].name).toBe('收盘价');
    expect(values()).toHaveLength(20);
    expect(read).not.toHaveBeenCalled();
    expect(write).not.toHaveBeenCalled();
  });

  it('keeps an original tiny positive basis nonzero in the visible explanation', () => {
    const bars = [
      { date: '2026-01-01', close: 1e-8 },
      { date: '2026-01-02', close: 2e-8 },
    ];
    render(<PriceChart {...fixture({ bars, allBars: bars })} />);
    index();
    expect(values()).toEqual([100, 200]);
    expect(screen.getByText(/起点=100/)).toHaveTextContent('1e-8 CNY');
    expect(screen.getByText(/起点=100/)).not.toHaveTextContent('原价 0.00');
  });

  it.each([NaN, Infinity, -1, Number.MIN_VALUE])(
    'does not reuse a previous index on an unusable changed basis %s',
    (basis) => {
      const props = fixture();
      const view = render(<PriceChart {...props} />);
      index();
      const bars = [
        { date: '2026-01-01', close: basis },
        { date: '2026-01-02', close: 2 },
      ];
      view.rerender(<PriceChart {...props} bars={bars} allBars={bars} />);
      expect(screen.queryByRole('img')).not.toBeInTheDocument();
      expect(screen.getByRole('alert')).toHaveTextContent('价格指数暂不可绘制');
      expect(screen.queryByText(/起点=100/)).not.toBeInTheDocument();
      expect(within(scaleGroup()).getByRole('button', { name: '原始价格' })).toBeEnabled();
    },
  );

  it('keeps the original chosen window when switching back after an index renderer failure', () => {
    render(
      <PriceChart
        {...fixture()}
        renderFooter={(scale) => <p data-testid="source-footer">{scale}</p>}
      />,
    );
    index();
    const renderer = latest();
    renderer.setOption.mockImplementationOnce(() => {
      throw new Error('PRIVATE_RENDER_TEXT');
    });
    zoom();
    expect(screen.getByRole('alert')).toHaveTextContent('走势图暂不可绘制');
    expect(screen.getByRole('alert')).not.toHaveTextContent('PRIVATE_RENDER_TEXT');
    expect(screen.getByTestId('source-footer')).toHaveTextContent('price');
    price();
    expect(screen.queryByRole('alert')).not.toBeInTheDocument();
    expect(option().series[0].name).toBe('收盘价');
    expect(values()).toHaveLength(12);
    expect(values()[0]).toBe(58);
  });

  it('keeps single-point index semantics without manufacturing another date', () => {
    const bars = [allBars[0]];
    render(<PriceChart {...fixture({ bars, allBars: bars })} />);
    index();
    expect(values()).toEqual([100]);
    expect(screen.getByRole('button', { name: '放大日线图' })).toBeDisabled();
    expect(screen.getByRole('button', { name: '缩小日线图' })).toBeDisabled();
  });

  it('never treats an empty parent range as a zero index or a fallback price', () => {
    render(<PriceChart {...fixture({ bars: [], allBars: [] })} />);
    expect(screen.queryByRole('img')).not.toBeInTheDocument();
    expect(screen.queryByRole('group')).not.toBeInTheDocument();
    expect(screen.getByText('当前区间没有可绘制日线。')).toBeVisible();
  });

  it('does not reinitialize the renderer when only the pure footer callback changes', () => {
    const props = fixture();
    const view = render(<PriceChart {...props} renderFooter={(scale) => <p>{scale}</p>} />);
    const current = latest();
    view.rerender(<PriceChart {...props} renderFooter={(scale) => <strong>{scale}</strong>} />);
    expect(latest()).toBe(current);
    expect(current.dispose).not.toHaveBeenCalled();
  });
});
