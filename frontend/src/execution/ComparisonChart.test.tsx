import { act, cleanup, render, screen } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import userEvent from '@testing-library/user-event';
import { Component, StrictMode, type ReactNode } from 'react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import ComparisonChart from './ComparisonChart';
import { AccountComparison } from './AccountComparison';
import { comparisonGapCount, comparisonTime } from './comparison-chart';
import { comparisonReport, comparisonService } from './comparison.test-support';

const mocked = vi.hoisted(() => ({ init: vi.fn(), use: vi.fn() }));
vi.mock('echarts/core', () => mocked);
vi.mock('echarts/charts', () => ({ LineChart: {} }));
vi.mock('echarts/components', () => ({ GridComponent: {}, TooltipComponent: {} }));
vi.mock('echarts/renderers', () => ({ CanvasRenderer: {} }));

let width = 390;
let height = 300;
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

describe('ComparisonChart observer registration failures', () => {
  it('routes constructor failure to the existing chart-only fallback without initializing a canvas', () => {
    let attempts = 0;
    vi.stubGlobal(
      'ResizeObserver',
      class {
        constructor() {
          attempts += 1;
          throw new Error('Observer unavailable');
        }
      },
    );
    expect(() => guardedChart()).not.toThrow();
    expect(screen.getByRole('alert')).toHaveTextContent('Chart unavailable');
    expect(attempts).toBe(1);
    expect(mocked.init).not.toHaveBeenCalled();
  });

  it.each([false, true])(
    'cleans up observe failure and fences its callback (draw before failure: %s)',
    (drawBeforeFailure) => {
      vi.stubGlobal(
        'ResizeObserver',
        class {
          callback: () => void;
          constructor(callback: () => void) {
            this.callback = callback;
            observers.push({ callback, observe: this.observe, disconnect: this.disconnect });
          }
          observe = vi.fn(() => {
            if (drawBeforeFailure) this.callback();
            throw new Error('Observe failed');
          });
          disconnect = vi.fn();
        },
      );
      expect(() => guardedChart()).not.toThrow();
      expect(screen.getByRole('alert')).toHaveTextContent('Chart unavailable');
      expect(observers[0].disconnect).toHaveBeenCalledTimes(1);
      expect(charts).toHaveLength(drawBeforeFailure ? 1 : 0);
      if (drawBeforeFailure) expect(charts[0].dispose).toHaveBeenCalledTimes(1);
      observers[0].callback();
      expect(mocked.init).toHaveBeenCalledTimes(drawBeforeFailure ? 1 : 0);
      if (drawBeforeFailure) expect(charts[0].resize).not.toHaveBeenCalled();
    },
  );
});

class ChartTestBoundary extends Component<{ children: ReactNode }, { failed: boolean }> {
  state = { failed: false };
  static getDerivedStateFromError() {
    return { failed: true };
  }
  render() {
    return this.state.failed ? <div role="alert">Chart unavailable</div> : this.props.children;
  }
}

function guardedChart() {
  vi.spyOn(console, 'error').mockImplementation(() => undefined);
  return render(
    <ChartTestBoundary>
      <ComparisonChart report={comparisonReport()} />
    </ChartTestBoundary>,
  );
}

function failCleanup(
  failure: 'disconnect' | 'dispose' | 'both',
  chart = charts.at(-1)!,
  observer = observers.at(-1)!,
) {
  if (failure !== 'dispose') {
    observer.disconnect.mockImplementation(() => {
      throw new Error('Observer cleanup failed');
    });
  }
  if (failure !== 'disconnect') {
    chart.dispose.mockImplementation(() => {
      throw new Error('Renderer cleanup failed');
    });
  }
}

beforeEach(() => {
  observers = [];
  charts = [];
  width = 390;
  height = 300;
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

describe('ComparisonChart lifecycle', () => {
  it('identifies actual fixed range, report ID, original normalization and gap count accessibly', () => {
    const report = comparisonReport(undefined, { kind: 'middle_gap' });
    render(<ComparisonChart report={report} />);
    const chart = screen.getByRole('img');
    expect(chart).toHaveClass('comparison-chart');
    expect(chart).toHaveAccessibleName(expect.stringContaining(report.report_id));
    expect(chart).toHaveAccessibleName(expect.stringContaining(comparisonTime(report.start_at)));
    expect(chart).toHaveAccessibleName(expect.stringContaining(comparisonTime(report.end_at)));
    expect(chart).toHaveAccessibleName(
      expect.stringContaining(`缺失或不可比 ${comparisonGapCount(report)} 个时点`),
    );
    expect(chart).toHaveAccessibleName(expect.stringContaining('按原始本金归一'));
    expect(chart).toHaveAccessibleName(expect.stringContaining('不代表成交'));
    expect(mocked.init).toHaveBeenCalledWith(chart, undefined, { renderer: 'canvas' });
  });

  it('waits for visible dimensions and never initializes/resizes a hidden zero-size chart', () => {
    width = 0;
    render(<ComparisonChart report={comparisonReport()} />);
    expect(mocked.init).not.toHaveBeenCalled();
    width = 390;
    height = 0;
    observers[0].callback();
    expect(mocked.init).not.toHaveBeenCalled();
    height = 300;
    observers[0].callback();
    expect(charts).toHaveLength(1);
    expect(charts[0].setOption).toHaveBeenCalledTimes(1);
    width = 0;
    observers[0].callback();
    expect(charts[0].resize).not.toHaveBeenCalled();
    width = 390;
    observers[0].callback();
    expect(charts[0].resize).toHaveBeenCalledTimes(1);
  });

  it('disposes a replaced report and fences old queued resize callbacks', () => {
    const first = comparisonReport();
    const second = comparisonReport(undefined, { kind: 'end_gap', reportId: '9'.repeat(64) });
    const view = render(<ComparisonChart report={first} />);
    const oldCallback = observers[0].callback;
    view.rerender(<ComparisonChart report={second} />);
    expect(charts).toHaveLength(2);
    expect(charts[0].dispose).toHaveBeenCalledTimes(1);
    expect(observers[0].disconnect).toHaveBeenCalledTimes(1);
    oldCallback();
    expect(charts).toHaveLength(2);
    expect(charts[0].resize).not.toHaveBeenCalled();
    expect(charts[1].setOption.mock.calls[0][0].xAxis.data).toEqual(
      second.points.map((point) => point.as_of),
    );
    const currentCallback = observers[1].callback;
    view.unmount();
    currentCallback();
    expect(charts[1].dispose).toHaveBeenCalledTimes(1);
    expect(charts[1].resize).not.toHaveBeenCalled();
    expect(observers[1].disconnect).toHaveBeenCalledTimes(1);
  });

  it('cannot initialize a removed hidden report from a delayed observer notification', () => {
    width = 0;
    const view = render(<ComparisonChart report={comparisonReport()} />);
    const callback = observers[0].callback;
    view.unmount();
    width = 390;
    callback();
    expect(mocked.init).not.toHaveBeenCalled();
  });

  it('keeps only the current chart alive under React strict-effect remounts', () => {
    const view = render(
      <StrictMode>
        <ComparisonChart report={comparisonReport()} />
      </StrictMode>,
    );
    expect(charts).toHaveLength(2);
    expect(charts[0].dispose).toHaveBeenCalledTimes(1);
    expect(charts[1].dispose).not.toHaveBeenCalled();
    view.unmount();
    expect(charts[1].dispose).toHaveBeenCalledTimes(1);
  });

  it.each(['disconnect', 'dispose', 'both'] as const)(
    'contains %s cleanup failures when replacing a report and fences old callbacks',
    (failure) => {
      vi.spyOn(console, 'error').mockImplementation(() => undefined);
      const first = comparisonReport();
      const second = comparisonReport(undefined, { reportId: 'b'.repeat(64) });
      const content = (report: typeof first) => (
        <ChartTestBoundary>
          <p>Fixed summary</p>
          <button>Export fixed data</button>
          <ComparisonChart report={report} />
        </ChartTestBoundary>
      );
      const view = render(content(first));
      const oldChart = charts[0];
      const oldObserver = observers[0];
      failCleanup(failure);
      view.rerender(content(second));
      expect(screen.queryByRole('alert')).not.toBeInTheDocument();
      expect(screen.getByText('Fixed summary')).toBeVisible();
      expect(screen.getByRole('button', { name: 'Export fixed data' })).toBeEnabled();
      expect(screen.getByRole('img')).toHaveAccessibleName(
        expect.stringContaining(second.report_id),
      );
      expect(oldObserver.disconnect).toHaveBeenCalledTimes(1);
      expect(oldChart.dispose).toHaveBeenCalledTimes(1);
      oldObserver.callback();
      expect(oldChart.resize).not.toHaveBeenCalled();
      expect(charts).toHaveLength(2);
      view.unmount();
      expect(oldObserver.disconnect).toHaveBeenCalledTimes(1);
      expect(oldChart.dispose).toHaveBeenCalledTimes(1);
    },
  );

  it.each(['disconnect', 'dispose', 'both'] as const)(
    'contains %s cleanup failures when the whole chart subtree unmounts',
    (failure) => {
      vi.spyOn(console, 'error').mockImplementation(() => undefined);
      const view = render(<ComparisonChart report={comparisonReport()} />);
      const chart = charts[0];
      const observer = observers[0];
      failCleanup(failure);
      expect(() => view.unmount()).not.toThrow();
      expect(observer.disconnect).toHaveBeenCalledTimes(1);
      expect(chart.dispose).toHaveBeenCalledTimes(1);
      observer.callback();
      expect(chart.resize).not.toHaveBeenCalled();
      expect(charts).toHaveLength(1);
    },
  );

  it.each(['disconnect', 'dispose', 'both'] as const)(
    'contains %s cleanup failures during StrictMode effect replay',
    (failure) => {
      vi.spyOn(console, 'error').mockImplementation(() => undefined);
      const initialize = mocked.init.getMockImplementation()!;
      mocked.init.mockImplementation(() => {
        const chart = initialize();
        failCleanup(failure);
        return chart;
      });
      const view = render(
        <StrictMode>
          <ComparisonChart report={comparisonReport()} />
        </StrictMode>,
      );
      expect(charts).toHaveLength(2);
      expect(observers[0].disconnect).toHaveBeenCalledTimes(1);
      expect(charts[0].dispose).toHaveBeenCalledTimes(1);
      observers[0].callback();
      expect(charts[0].resize).not.toHaveBeenCalled();
      expect(() => view.unmount()).not.toThrow();
      expect(observers[1].disconnect).toHaveBeenCalledTimes(1);
      expect(charts[1].dispose).toHaveBeenCalledTimes(1);
    },
  );

  it('routes deferred initialization errors to the boundary and fences queued callbacks', () => {
    width = 0;
    guardedChart();
    mocked.init.mockImplementation(() => {
      throw new Error('Canvas unavailable');
    });
    width = 390;
    expect(() =>
      act(() => {
        observers[0].callback();
        observers[0].callback();
      }),
    ).not.toThrow();
    expect(screen.getByRole('alert')).toHaveTextContent('Chart unavailable');
    expect(mocked.init).toHaveBeenCalledTimes(1);
    expect(observers[0].disconnect).toHaveBeenCalledTimes(1);
    observers[0].callback();
    expect(mocked.init).toHaveBeenCalledTimes(1);
  });

  it.each([false, true])('cleans up when setOption fails (deferred: %s)', (deferred) => {
    const chart = {
      setOption: vi.fn(() => {
        throw new Error('Renderer failed');
      }),
      resize: vi.fn(),
      dispose: vi.fn(),
    };
    mocked.init.mockReturnValueOnce(chart);
    if (deferred) width = 0;
    guardedChart();
    if (deferred) {
      width = 390;
      expect(() => act(() => observers[0].callback())).not.toThrow();
    }
    expect(screen.getByRole('alert')).toHaveTextContent('Chart unavailable');
    expect(chart.dispose).toHaveBeenCalledTimes(1);
    expect(observers[0].disconnect).toHaveBeenCalledTimes(1);
    observers[0].callback();
    expect(chart.resize).not.toHaveBeenCalled();
  });

  it('routes later resize errors to the boundary and disposes the chart only once', () => {
    const view = guardedChart();
    charts[0].resize.mockImplementation(() => {
      throw new Error('Resize failed');
    });
    expect(() => act(() => observers[0].callback())).not.toThrow();
    expect(screen.getByRole('alert')).toHaveTextContent('Chart unavailable');
    expect(charts[0].dispose).toHaveBeenCalledTimes(1);
    expect(observers[0].disconnect).toHaveBeenCalledTimes(1);
    observers[0].callback();
    view.unmount();
    expect(charts[0].resize).toHaveBeenCalledTimes(1);
    expect(charts[0].dispose).toHaveBeenCalledTimes(1);
  });

  it('keeps the real panel summary, details and export controls usable after chart failure', async () => {
    vi.spyOn(console, 'error').mockImplementation(() => undefined);
    const service = comparisonService();
    vi.stubGlobal('fetch', service.fetch);
    const client = new QueryClient({
      defaultOptions: { queries: { retry: false, gcTime: Infinity } },
    });
    clients.push(client);
    const user = userEvent.setup();
    render(
      <QueryClientProvider client={client}>
        <AccountComparison account={service.state.items[0]} scope="fixture" />
      </QueryClientProvider>,
    );
    await screen.findByRole('img');
    const returns = () =>
      [...document.querySelectorAll('.ac-returns dd')].map((element) => element.textContent);
    const originalReturns = returns();
    const current = charts[0];
    current.resize.mockImplementation(() => {
      throw new Error('Resize failed');
    });
    act(() => observers[0].callback());
    expect(screen.getByRole('alert')).toHaveTextContent(
      '图表暂不可绘制；摘要、日点和导出仍可查看。',
    );
    expect(screen.queryByRole('img')).not.toBeInTheDocument();
    expect(returns()).toEqual(originalReturns);
    expect(screen.getByRole('button', { name: '导出 CSV' })).toBeEnabled();
    expect(screen.getByRole('button', { name: '导出 JSON' })).toBeEnabled();
    await user.click(screen.getByText('费用与现金分红'));
    expect(screen.getByRole('table')).toBeVisible();
    expect(current.dispose).toHaveBeenCalledTimes(1);

    // Selecting history remounts the chart boundary, allowing a new draw without
    // recalculating or changing the selected immutable report's financial data.
    const report = service.comparison.histories.get(service.state.items[0].id)!.items[0];
    await user.click(screen.getByText('历史固定报告'));
    await user.click(
      screen.getByRole('button', { name: new RegExp(report.report_id.slice(0, 12)) }),
    );
    expect(await screen.findByRole('img')).toBeVisible();
    expect(screen.queryByRole('alert')).not.toBeInTheDocument();
    expect(returns()).toEqual(originalReturns);
    expect(charts).toHaveLength(2);
  });

  it.each(['disconnect', 'dispose', 'both'] as const)(
    'keeps real summary and exports after %s cleanup failures while switching current/history',
    async (failure) => {
      vi.spyOn(console, 'error').mockImplementation(() => undefined);
      const service = comparisonService();
      vi.stubGlobal('fetch', service.fetch);
      const client = new QueryClient({
        defaultOptions: { queries: { retry: false, gcTime: Infinity } },
      });
      clients.push(client);
      const user = userEvent.setup();
      render(
        <ChartTestBoundary>
          <QueryClientProvider client={client}>
            <AccountComparison account={service.state.items[0]} scope="fixture" />
          </QueryClientProvider>
        </ChartTestBoundary>,
      );
      await screen.findByRole('img');
      const returns = () =>
        [...document.querySelectorAll('.ac-returns dd')].map((element) => element.textContent);
      const originalReturns = returns();
      expect(originalReturns.length).toBeGreaterThan(0);
      const oldChart = charts[0];
      const oldObserver = observers[0];
      failCleanup(failure);
      const report = service.comparison.histories.get(service.state.items[0].id)!.items[0];
      await user.click(screen.getByText('历史固定报告'));
      await user.click(
        screen.getByRole('button', { name: new RegExp(report.report_id.slice(0, 12)) }),
      );
      expect(await screen.findByRole('img')).toBeVisible();
      expect(screen.queryByRole('alert')).not.toBeInTheDocument();
      expect(screen.getByText('历史固定报告 · 非当前结果')).toBeVisible();
      expect(returns()).toEqual(originalReturns);
      expect(screen.getByRole('button', { name: '导出 CSV' })).toBeEnabled();
      expect(screen.getByRole('button', { name: '导出 JSON' })).toBeEnabled();
      await user.click(screen.getByText('费用与现金分红'));
      expect(screen.getByRole('table')).toBeVisible();
      expect(oldObserver.disconnect).toHaveBeenCalledTimes(1);
      expect(oldChart.dispose).toHaveBeenCalledTimes(1);
      oldObserver.callback();
      expect(oldChart.resize).not.toHaveBeenCalled();
      expect(charts).toHaveLength(2);
      await user.click(screen.getByRole('button', { name: '返回当前结果' }));
      expect(await screen.findByRole('img')).toBeVisible();
      expect(returns()).toEqual(originalReturns);
      expect(charts).toHaveLength(3);
    },
  );
});
