import { act, cleanup, render, screen, waitFor } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import userEvent from '@testing-library/user-event';
import { StrictMode } from 'react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import BacktestChart from './BacktestChart';
import { BacktestPanel } from './BacktestPanel';
import { backtestDay } from './backtest-format';
import { backtestFixture, createBacktestTestService } from './backtest.test-support';
import { releaseReportExportResponse } from './release-report-export.test-support';

const mocked = vi.hoisted(() => ({ init: vi.fn(), use: vi.fn() }));
vi.mock('echarts/core', () => mocked);
vi.mock('echarts/charts', () => ({ LineChart: {} }));
vi.mock('echarts/components', () => ({ GridComponent: {}, TooltipComponent: {} }));
vi.mock('echarts/renderers', () => ({ CanvasRenderer: {} }));

type Chart = {
  setOption: ReturnType<typeof vi.fn>;
  resize: ReturnType<typeof vi.fn>;
  dispose: ReturnType<typeof vi.fn>;
};
let width: number;
let height: number;
let charts: Chart[];
let observers: {
  callback: () => void;
  disconnect: ReturnType<typeof vi.fn>;
  observe: ReturnType<typeof vi.fn>;
}[];
const clients: QueryClient[] = [];

function chart() {
  const report = backtestFixture().report;
  return <BacktestChart series={report.result.series} reportId={report.id} />;
}

function expectFallback() {
  expect(screen.getByRole('alert')).toHaveTextContent('净值图暂不可绘制');
  expect(screen.getByRole('alert')).toHaveTextContent('摘要、明细和导出仍可查看');
  expect(screen.getByRole('alert')).toHaveTextContent('不会使用样例曲线替代');
  expect(screen.queryByRole('img')).not.toBeInTheDocument();
}

beforeEach(() => {
  width = 390;
  height = 300;
  charts = [];
  observers = [];
  mocked.init.mockReset().mockImplementation(() => {
    const instance = { setOption: vi.fn(), resize: vi.fn(), dispose: vi.fn() };
    charts.push(instance);
    return instance;
  });
  vi.spyOn(HTMLElement.prototype, 'clientWidth', 'get').mockImplementation(() => width);
  vi.spyOn(HTMLElement.prototype, 'clientHeight', 'get').mockImplementation(() => height);
  vi.spyOn(console, 'error').mockImplementation(() => undefined);
  vi.stubGlobal(
    'ResizeObserver',
    class {
      constructor(callback: () => void) {
        observers.push({ callback, observe: this.observe, disconnect: this.disconnect });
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

describe('BacktestChart fault isolation and lifecycle', () => {
  it('preserves fixed report identity, actual range and unfilled valuation gaps', () => {
    const report = backtestFixture().report;
    report.result.series[1].strategy.nav = null;
    const frozen = structuredClone(report);
    render(<BacktestChart series={report.result.series} reportId={report.id} />);
    expect(screen.getByRole('img')).toHaveAccessibleName(expect.stringContaining(report.id));
    expect(screen.getByRole('img')).toHaveAccessibleName(
      expect.stringContaining(backtestDay(report.result.series[0].as_of)),
    );
    const options = charts[0].setOption.mock.calls[0][0];
    expect(options.series[0].data[1]).toBeNull();
    expect(options.series[0].connectNulls).toBe(false);
    expect(options.series[1].connectNulls).toBe(false);
    expect(report).toEqual(frozen);
  });

  it('waits for visible dimensions and does not resize a hidden chart', () => {
    width = 0;
    render(chart());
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

  it('invalidates queued callbacks after replacing or unmounting a fixed report', () => {
    const report = backtestFixture().report;
    const view = render(chart());
    const previous = observers[0].callback;
    view.rerender(<BacktestChart series={report.result.series} reportId={'9'.repeat(64)} />);
    expect(charts).toHaveLength(2);
    expect(charts[0].dispose).toHaveBeenCalledTimes(1);
    expect(observers[0].disconnect).toHaveBeenCalledTimes(1);
    previous();
    expect(charts[0].resize).not.toHaveBeenCalled();
    const current = observers[1].callback;
    view.unmount();
    current();
    expect(charts[1].dispose).toHaveBeenCalledTimes(1);
    expect(charts[1].resize).not.toHaveBeenCalled();
  });

  it('cannot initialize a removed hidden chart from a delayed notification', () => {
    width = 0;
    const view = render(chart());
    const callback = observers[0].callback;
    view.unmount();
    width = 390;
    callback();
    expect(mocked.init).not.toHaveBeenCalled();
  });

  it('keeps only the current chart alive through strict-effect remounts', () => {
    const view = render(<StrictMode>{chart()}</StrictMode>);
    expect(charts).toHaveLength(2);
    expect(charts[0].dispose).toHaveBeenCalledTimes(1);
    observers[0].callback();
    expect(charts[0].resize).not.toHaveBeenCalled();
    view.unmount();
    expect(charts[1].dispose).toHaveBeenCalledTimes(1);
  });

  it('does not leak a strict-effect remount when the first drawing attempt failed', () => {
    mocked.init.mockImplementationOnce(() => {
      throw new Error('First canvas failed');
    });
    render(<StrictMode>{chart()}</StrictMode>);
    expectFallback();
    expect(charts).toHaveLength(1);
    expect(charts[0].dispose).toHaveBeenCalledTimes(1);
    observers.at(-1)!.callback();
    expect(charts[0].resize).not.toHaveBeenCalled();
  });

  it.each([false, true])('contains initialization failure (deferred: %s)', (deferred) => {
    mocked.init.mockImplementation(() => {
      throw new Error('Canvas unavailable');
    });
    if (deferred) width = 0;
    expect(() => render(chart())).not.toThrow();
    if (deferred) {
      width = 390;
      expect(() => act(() => observers[0].callback())).not.toThrow();
    }
    expectFallback();
    expect(mocked.init).toHaveBeenCalledTimes(1);
    expect(observers[0].disconnect).toHaveBeenCalledTimes(1);
    observers[0].callback();
    expect(mocked.init).toHaveBeenCalledTimes(1);
  });

  it.each([false, true])('cleans up failed drawing without escaping (deferred: %s)', (deferred) => {
    const instance = {
      setOption: vi.fn(() => {
        throw new Error('Renderer failed');
      }),
      resize: vi.fn(),
      dispose: vi.fn(),
    };
    mocked.init.mockReturnValueOnce(instance);
    if (deferred) width = 0;
    const view = render(chart());
    if (deferred) {
      width = 390;
      expect(() => act(() => observers[0].callback())).not.toThrow();
    }
    expectFallback();
    expect(instance.dispose).toHaveBeenCalledTimes(1);
    expect(observers[0].disconnect).toHaveBeenCalledTimes(1);
    observers[0].callback();
    view.unmount();
    expect(instance.resize).not.toHaveBeenCalled();
    expect(instance.dispose).toHaveBeenCalledTimes(1);
  });

  it('contains later resize failure and stops drawing the failed instance', () => {
    const view = render(chart());
    charts[0].resize.mockImplementation(() => {
      throw new Error('Resize failed');
    });
    expect(() => act(() => observers[0].callback())).not.toThrow();
    expectFallback();
    observers[0].callback();
    view.unmount();
    expect(charts[0].resize).toHaveBeenCalledTimes(1);
    expect(charts[0].dispose).toHaveBeenCalledTimes(1);
    expect(observers[0].disconnect).toHaveBeenCalledTimes(1);
  });

  it('contains non-Error renderer failures without exposing implementation details', () => {
    width = 0;
    render(chart());
    mocked.init.mockImplementation(() => {
      throw 'sensitive renderer detail';
    });
    width = 390;
    expect(() => act(() => observers[0].callback())).not.toThrow();
    expectFallback();
    expect(screen.queryByText('sensitive renderer detail')).not.toBeInTheDocument();
  });

  it('attempts chart disposal even if disconnect fails, and contains both cleanup failures', () => {
    const view = render(chart());
    observers[0].disconnect.mockImplementation(() => {
      throw new Error('Disconnect failed');
    });
    charts[0].dispose.mockImplementation(() => {
      throw new Error('Dispose failed');
    });
    expect(() => view.unmount()).not.toThrow();
    observers[0].callback();
    expect(charts[0].dispose).toHaveBeenCalledTimes(1);
    expect(charts[0].resize).not.toHaveBeenCalled();
  });

  it('keeps a new fixed report usable after the previous canvas fails to dispose', () => {
    const view = render(chart());
    charts[0].dispose.mockImplementation(() => {
      throw new Error('Dispose failed');
    });
    const report = backtestFixture().report;
    expect(() =>
      view.rerender(<BacktestChart series={report.result.series} reportId={'9'.repeat(64)} />),
    ).not.toThrow();
    expect(screen.getByRole('img')).toHaveAccessibleName(expect.stringContaining('9'.repeat(64)));
    expect(charts).toHaveLength(2);
  });

  it('still shows the local fallback if disposing the failed draw also throws', () => {
    width = 0;
    render(chart());
    const instance = {
      setOption: vi.fn(() => {
        throw new Error('Renderer failed');
      }),
      resize: vi.fn(),
      dispose: vi.fn(() => {
        throw new Error('Dispose failed');
      }),
    };
    mocked.init.mockReturnValueOnce(instance);
    width = 390;
    expect(() => act(() => observers[0].callback())).not.toThrow();
    expectFallback();
    observers[0].callback();
    expect(instance.dispose).toHaveBeenCalledTimes(1);
  });

  it('does not reuse a failed instance and recovers when selecting a different fixed report', () => {
    const report = backtestFixture().report;
    const view = render(chart());
    charts[0].resize.mockImplementation(() => {
      throw new Error('Resize failed');
    });
    act(() => observers[0].callback());
    expectFallback();
    view.rerender(<BacktestChart series={report.result.series} reportId={report.id} />);
    expectFallback();
    expect(charts).toHaveLength(1);
    view.rerender(<BacktestChart series={report.result.series} reportId={'9'.repeat(64)} />);
    expect(screen.queryByRole('alert')).not.toBeInTheDocument();
    expect(screen.getByRole('img')).toHaveAccessibleName(expect.stringContaining('9'.repeat(64)));
    expect(charts).toHaveLength(2);
  });

  it('retries only the canvas without changing or retrieving the fixed report', async () => {
    const report = backtestFixture().report;
    const frozen = structuredClone(report);
    const fetch = vi.fn();
    vi.stubGlobal('fetch', fetch);
    render(<BacktestChart series={report.result.series} reportId={report.id} />);
    charts[0].resize.mockImplementation(() => {
      throw new Error('Resize failed');
    });
    act(() => observers[0].callback());
    expectFallback();
    await userEvent.setup().click(screen.getByRole('button', { name: '重试此区块' }));
    expect(screen.queryByRole('alert')).not.toBeInTheDocument();
    expect(screen.getByRole('img')).toHaveAccessibleName(expect.stringContaining(report.id));
    expect(charts).toHaveLength(2);
    expect(charts[0].dispose).toHaveBeenCalledTimes(1);
    expect(charts[1].setOption.mock.calls[0][0].series[0].data).toEqual(
      report.result.series.map((point) => Number(point.strategy.nav)),
    );
    expect(report).toEqual(frozen);
    expect(fetch).not.toHaveBeenCalled();
  });

  it('recovers in the same panel when selecting another fixed report', async () => {
    const service = createBacktestTestService();
    const secondReport = structuredClone(service.report);
    secondReport.id = '9'.repeat(64);
    secondReport.run_id = '20000000-0000-4000-8000-000000000002';
    service.state.runs.push({
      ...service.run,
      id: secondReport.run_id,
      report_id: secondReport.id,
    });
    const frozen = structuredClone(secondReport);
    vi.stubGlobal('fetch', service.fetch);
    const client = new QueryClient({
      defaultOptions: { queries: { retry: false, gcTime: Infinity } },
    });
    clients.push(client);
    const user = userEvent.setup();
    render(
      <QueryClientProvider client={client}>
        <BacktestPanel releases={[service.release]} />
      </QueryClientProvider>,
    );
    await screen.findAllByRole('button', { name: '查看回测报告' });
    await user.click(screen.getAllByRole('button', { name: '查看回测报告' })[0]);
    await screen.findByRole('img');
    charts[0].resize.mockImplementation(() => {
      throw new Error('Resize failed');
    });
    act(() => observers[0].callback());
    expectFallback();
    service.state.report = secondReport;
    await user.click(screen.getAllByRole('button', { name: '查看回测报告' })[1]);
    expect(await screen.findByRole('img')).toHaveAccessibleName(
      expect.stringContaining(secondReport.id),
    );
    expect(screen.queryByRole('alert')).not.toBeInTheDocument();
    expect(charts).toHaveLength(2);
    expect(service.state.writes).toBe(0);
    expect(secondReport).toEqual(frozen);
  });

  it('preserves the real panel summary, expandable evidence and both downloads after resize failure', async () => {
    const service = createBacktestTestService();
    // Explicit closed wire values for the current permission-checked export contract.
    service.report.result.series.forEach((point) =>
      Object.assign(point, {
        strategy_daily_return: null,
        benchmark_daily_return: null,
      }),
    );
    const frozen = structuredClone(service.report);
    vi.stubGlobal('fetch', async (input: RequestInfo | URL, init?: RequestInit) => {
      const response = await service.fetch(input, init);
      const url = new URL(String(input), window.location.href);
      if (url.pathname.endsWith('/export')) {
        const format = url.searchParams.get('format');
        if (format !== 'json' && format !== 'csv') throw new Error('UNEXPECTED_EXPORT_FORMAT');
        return releaseReportExportResponse(format, service.report);
      }
      return response;
    });
    const createUrl = vi.fn(() => 'blob:backtest-download');
    const anchorClick = vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(() => {});
    vi.stubGlobal('URL', class extends URL {});
    URL.createObjectURL = createUrl;
    URL.revokeObjectURL = vi.fn();
    const client = new QueryClient({
      defaultOptions: { queries: { retry: false, gcTime: Infinity } },
    });
    clients.push(client);
    const user = userEvent.setup();
    render(
      <QueryClientProvider client={client}>
        <BacktestPanel releases={[service.release]} />
      </QueryClientProvider>,
    );
    await user.click(await screen.findByRole('button', { name: '查看回测报告' }));
    await screen.findByRole('img');
    const metrics = () =>
      [...document.querySelectorAll('.bt-metrics dd')].map((element) => element.textContent);
    const originalMetrics = metrics();
    charts[0].resize.mockImplementation(() => {
      throw new Error('Resize failed');
    });
    expect(() => act(() => observers[0].callback())).not.toThrow();
    expectFallback();
    expect(metrics()).toEqual(originalMetrics);
    expect(screen.getByText('12.00%')).toBeVisible();
    expect(screen.getByText('9.60%')).toBeVisible();
    await user.click(screen.getByText('数据、成本与可复现清单'));
    expect(screen.getByText(service.report.id)).toBeVisible();
    await user.click(screen.getByText(/策略成交与成本/, { selector: 'summary' }));
    expect(screen.getByRole('table', { name: '策略成交与成本' })).toBeVisible();
    await user.click(screen.getByRole('button', { name: '再展开 20 条策略成交与成本' }));
    expect(
      screen.getByRole('table', { name: '策略成交与成本' }).querySelectorAll('tbody tr'),
    ).toHaveLength(25);
    await user.click(screen.getByRole('button', { name: '导出衍生报告 JSON' }));
    await waitFor(() => expect(anchorClick).toHaveBeenCalledTimes(1));
    await user.click(screen.getByRole('button', { name: '导出净值 CSV' }));
    await waitFor(() => expect(anchorClick).toHaveBeenCalledTimes(2));
    expect(service.calls.filter((call) => call.path.endsWith('/export'))).toHaveLength(2);
    expect(service.calls.every((call) => call.method === 'GET')).toBe(true);
    expect(service.state.writes).toBe(0);
    expect(service.report).toEqual(frozen);
  });
});
