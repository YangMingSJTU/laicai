import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { act, cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { StrictMode } from 'react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { CatalogWatchlist } from './CatalogWatchlist';
import PriceChart from './PriceChart';
import type { Bar } from './fixtures';
import { createPublishedTestService, publishedFixture } from './published.test-support';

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

const bars: Bar[] = [
  { date: '2026-10-09', close: 2.4 },
  { date: '2026-10-12', close: 2.43 },
];
const props = { bars, allBars: bars, showMa: true, precision: 3, dataLabel: '测试夹具' };
let width: number;
let height: number;
let observers: {
  callback: () => void;
  disconnect: ReturnType<typeof vi.fn>;
  observe: ReturnType<typeof vi.fn>;
}[];
let charts: {
  setOption: ReturnType<typeof vi.fn>;
  resize: ReturnType<typeof vi.fn>;
  dispose: ReturnType<typeof vi.fn>;
}[];
const clients: QueryClient[] = [];

beforeEach(() => {
  width = 390;
  height = 300;
  observers = [];
  charts = [];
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
        observers.push({ callback, disconnect: this.disconnect, observe: this.observe });
      }
      observe = vi.fn();
      disconnect = vi.fn();
    },
  );
});

afterEach(() => {
  cleanup();
  clients.splice(0).forEach((client) => client.clear());
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});

describe('PriceChart lifecycle isolation', () => {
  it('retains actual prices, supplied averages and accessible range without changing inputs', () => {
    const averages = { ma5: [null, 2.415], ma20: [null, null] };
    const before = JSON.stringify({ bars, averages });
    render(<PriceChart {...props} averages={averages} currency="CNY" />);
    const chart = screen.getByRole('img');
    expect(chart).toHaveAccessibleName(
      '测试夹具日线收盘价走势图，2026-10-09 至 2026-10-12，最后收盘价 2.430 CNY，显示 MA5 和 MA20',
    );
    expect(mocked.init).toHaveBeenCalledWith(chart, undefined, { renderer: 'canvas' });
    const options = charts[0].setOption.mock.calls[0][0];
    expect(options.xAxis.data).toEqual(bars.map((bar) => bar.date));
    expect(options.series[0].data).toEqual([2.4, { value: 2.43, symbol: 'circle', symbolSize: 7 }]);
    expect(options.series[1].data).toEqual(averages.ma5);
    expect(options.series[2].data).toEqual(averages.ma20);
    expect(JSON.stringify({ bars, averages })).toBe(before);
  });

  it('waits for nonzero dimensions and never resizes a hidden chart to zero', () => {
    width = 0;
    render(<PriceChart {...props} />);
    expect(mocked.init).not.toHaveBeenCalled();
    width = 390;
    height = 0;
    observers[0].callback();
    expect(mocked.init).not.toHaveBeenCalled();
    height = 300;
    observers[0].callback();
    expect(charts).toHaveLength(1);
    width = 0;
    observers[0].callback();
    expect(charts[0].resize).not.toHaveBeenCalled();
    width = 390;
    observers[0].callback();
    expect(charts[0].resize).toHaveBeenCalledTimes(1);
  });

  it('disposes a replaced range and ignores old queued resize callbacks', () => {
    const view = render(<PriceChart {...props} />);
    const oldCallback = observers[0].callback;
    const next = [bars[1]];
    view.rerender(<PriceChart {...props} bars={next} allBars={next} />);
    oldCallback();
    expect(charts).toHaveLength(2);
    expect(charts[0].resize).not.toHaveBeenCalled();
    expect(charts[0].dispose).toHaveBeenCalledTimes(1);
    expect(observers[0].disconnect).toHaveBeenCalledTimes(1);
    expect(charts[1].setOption.mock.calls[0][0].xAxis.data).toEqual(['2026-10-12']);
    view.unmount();
    observers[1].callback();
    expect(charts[1].resize).not.toHaveBeenCalled();
    expect(charts[1].dispose).toHaveBeenCalledTimes(1);
  });

  it('cannot create a removed hidden chart from a delayed callback', () => {
    width = 0;
    const view = render(<PriceChart {...props} />);
    view.unmount();
    width = 390;
    observers[0].callback();
    expect(mocked.init).not.toHaveBeenCalled();
  });

  it('keeps only the current chart alive through StrictMode remounts', () => {
    const view = render(
      <StrictMode>
        <PriceChart {...props} />
      </StrictMode>,
    );
    expect(charts).toHaveLength(2);
    expect(charts[0].dispose).toHaveBeenCalledTimes(1);
    observers[0].callback();
    expect(charts[0].resize).not.toHaveBeenCalled();
    view.unmount();
    expect(charts[1].dispose).toHaveBeenCalledTimes(1);
  });

  it('releases a StrictMode remount if the first drawing attempt already failed', () => {
    mocked.init.mockImplementationOnce(() => {
      throw new Error('unavailable');
    });
    render(
      <StrictMode>
        <PriceChart {...props} />
      </StrictMode>,
    );
    expect(screen.getByRole('alert')).toBeVisible();
    for (const chart of charts) expect(chart.dispose).toHaveBeenCalledTimes(1);
    for (const observer of observers) {
      expect(observer.disconnect).toHaveBeenCalledTimes(1);
      observer.callback();
    }
    fireEvent.click(screen.getByRole('button', { name: '重新绘制走势图' }));
    expect(screen.getByRole('img')).toBeVisible();
    expect(screen.queryByRole('alert')).not.toBeInTheDocument();
  });

  for (const operation of ['init', 'setOption'] as const) {
    it.each([false, true])('isolates ' + operation + ' failure (deferred: %s)', (deferred) => {
      if (deferred) width = 0;
      if (operation === 'init')
        mocked.init.mockImplementationOnce(() => {
          throw 'unavailable';
        });
      else
        mocked.init.mockImplementationOnce(() => {
          const chart = {
            setOption: vi.fn(() => {
              throw new Error('unavailable');
            }),
            resize: vi.fn(),
            dispose: vi.fn(),
          };
          charts.push(chart);
          return chart;
        });
      expect(() => render(<PriceChart {...props} />)).not.toThrow();
      if (deferred) {
        width = 390;
        expect(() => act(() => observers[0].callback())).not.toThrow();
      }
      expect(screen.getByRole('alert')).toHaveTextContent('走势图暂不可绘制');
      expect(screen.queryByRole('img')).not.toBeInTheDocument();
      expect(observers[0].disconnect).toHaveBeenCalledTimes(1);
      observers[0].callback();
      expect(mocked.init).toHaveBeenCalledTimes(1);
      if (operation === 'setOption') {
        expect(charts[0].dispose).toHaveBeenCalledTimes(1);
        expect(charts[0].resize).not.toHaveBeenCalled();
      }
    });
  }

  it('isolates resize failure and permits a local retry without replacing data', () => {
    render(<PriceChart {...props} />);
    charts[0].resize.mockImplementation(() => {
      throw new Error('unavailable');
    });
    expect(() => act(() => observers[0].callback())).not.toThrow();
    expect(screen.getByRole('alert')).toHaveTextContent('不会使用样例曲线替代');
    expect(charts[0].dispose).toHaveBeenCalledTimes(1);
    const oldCallback = observers[0].callback;
    fireEvent.click(screen.getByRole('button', { name: '重新绘制走势图' }));
    expect(screen.getByRole('img')).toBeVisible();
    expect(screen.queryByRole('alert')).not.toBeInTheDocument();
    expect(charts).toHaveLength(2);
    expect(charts[1].setOption.mock.calls[0][0].xAxis.data).toEqual(bars.map((bar) => bar.date));
    oldCallback();
    expect(charts[0].resize).toHaveBeenCalledTimes(1);
  });

  it('can draw changed inputs after failure without retaining the old error', () => {
    mocked.init.mockImplementationOnce(() => {
      throw new Error('unavailable');
    });
    const view = render(<PriceChart {...props} />);
    expect(screen.getByRole('alert')).toBeVisible();
    view.rerender(<PriceChart {...props} showMa={false} />);
    expect(screen.queryByRole('alert')).not.toBeInTheDocument();
    expect(screen.getByRole('img')).toBeVisible();
    expect(charts[0].setOption.mock.calls[0][0].series).toHaveLength(1);
  });

  it.each(['disconnect', 'dispose'] as const)(
    'contains %s cleanup errors and still releases the other resource',
    (operation) => {
      const view = render(<PriceChart {...props} />);
      const cleanupOperation =
        operation === 'disconnect' ? observers[0].disconnect : charts[0].dispose;
      cleanupOperation.mockImplementation(() => {
        throw new Error('cleanup failed');
      });
      expect(() => view.unmount()).not.toThrow();
      expect(observers[0].disconnect).toHaveBeenCalledTimes(1);
      expect(charts[0].dispose).toHaveBeenCalledTimes(1);
      observers[0].callback();
      expect(charts[0].resize).not.toHaveBeenCalled();
    },
  );

  it('contains a failing observer registration and disconnects it', () => {
    vi.stubGlobal(
      'ResizeObserver',
      class {
        constructor(callback: () => void) {
          observers.push({ callback, disconnect: this.disconnect, observe: this.observe });
        }
        observe = vi.fn(() => {
          throw new Error('observe failed');
        });
        disconnect = vi.fn();
      },
    );
    expect(() => render(<PriceChart {...props} />)).not.toThrow();
    expect(screen.getByRole('alert')).toBeVisible();
    expect(observers[0].disconnect).toHaveBeenCalledTimes(1);
    observers[0].callback();
    expect(mocked.init).not.toHaveBeenCalled();
  });

  it('contains observer construction failure without creating a canvas', () => {
    vi.stubGlobal(
      'ResizeObserver',
      class {
        constructor() {
          throw new Error('observer unavailable');
        }
      },
    );
    expect(() => render(<PriceChart {...props} />)).not.toThrow();
    expect(screen.getByRole('alert')).toBeVisible();
    expect(mocked.init).not.toHaveBeenCalled();
  });

  it('keeps the local failure visible when both cleanup operations also fail', () => {
    const view = render(<PriceChart {...props} />);
    observers[0].disconnect.mockImplementation(() => {
      throw new Error('disconnect failed');
    });
    charts[0].dispose.mockImplementation(() => {
      throw new Error('dispose failed');
    });
    charts[0].resize.mockImplementation(() => {
      throw new Error('resize failed');
    });
    expect(() => act(() => observers[0].callback())).not.toThrow();
    expect(screen.getByRole('alert')).toBeVisible();
    expect(() => view.unmount()).not.toThrow();
    observers[0].callback();
    expect(charts[0].resize).toHaveBeenCalledTimes(1);
    expect(charts[0].dispose).toHaveBeenCalledTimes(1);
    expect(observers[0].disconnect).toHaveBeenCalledTimes(1);
  });

  it('keeps the published quote, strategy and expanded evidence usable after renderer failure', async () => {
    const service = createPublishedTestService();
    vi.stubGlobal('fetch', service.fetch);
    const client = new QueryClient({
      defaultOptions: { queries: { retry: false, gcTime: Infinity } },
    });
    clients.push(client);
    render(
      <QueryClientProvider client={client}>
        <CatalogWatchlist onStrategy={vi.fn()} />
      </QueryClientProvider>,
    );
    const renderer = await screen.findByRole('img');
    // The accessible chart shell appears before its lazy renderer is ready.
    // Inject a renderer fault only after the actual chart and observer exist.
    await waitFor(() => {
      expect(charts).toHaveLength(1);
      expect(charts[0].setOption).toHaveBeenCalledTimes(1);
      expect(
        observers.filter((observer) =>
          observer.observe.mock.calls.some(([target]) => target === renderer),
        ),
      ).toHaveLength(1);
    });
    const rendererObserver = observers.find((observer) =>
      observer.observe.mock.calls.some(([target]) => target === renderer),
    )!;
    const quote = within(screen.getByRole('region', { name: '当前品种' })).getByText('2.430', {
      selector: 'strong',
    });
    charts[0].resize.mockImplementation(() => {
      throw new Error('unavailable');
    });
    expect(() => act(() => rendererObserver.callback())).not.toThrow();
    expect(screen.getByRole('alert')).toHaveTextContent('走势图暂不可绘制');
    expect(quote).toBeVisible();
    expect(screen.getByRole('heading', { name: '偏多' })).toBeVisible();
    fireEvent.click(screen.getAllByRole('button', { name: '展开依据' })[0]);
    const evidence = screen.getByRole('button', { name: '收起依据' }).closest('li')!;
    expect(
      within(evidence).getByText(publishedFixture().observations[0].inputs.calendar_id),
    ).toBeVisible();
    expect(screen.getByRole('table')).toBeVisible();
    const calls = service.calls.length;
    fireEvent.click(screen.getByRole('button', { name: '重新绘制走势图' }));
    await waitFor(() => {
      expect(charts).toHaveLength(2);
      expect(charts[1].setOption).toHaveBeenCalledTimes(1);
    });
    expect(screen.getByRole('img')).toBeVisible();
    expect(service.calls).toHaveLength(calls);
    expect(quote).toBeVisible();
  });
});
