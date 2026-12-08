import { act, cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { BacktestReportView } from './BacktestReportView';
import { backtestFixture } from './backtest.test-support';
import { attachHostJournalRegistration } from '../platform/host-journal-export-registration';

vi.mock('./BacktestChart', () => ({ default: () => <canvas aria-label="合成导出图表探针" /> }));
const originalCreate = Object.getOwnPropertyDescriptor(URL, 'createObjectURL');
const originalRevoke = Object.getOwnPropertyDescriptor(URL, 'revokeObjectURL');
type ExportRequest = (format: 'json' | 'csv', signal: AbortSignal) => Promise<Blob>;
let create: ReturnType<typeof vi.fn>;
let revoke: ReturnType<typeof vi.fn>;
let clicks: { download: string; href: string; connected: boolean }[];
function deferred<T>() {
  let resolve!: (value: T) => void;
  let reject!: (error: unknown) => void;
  const promise = new Promise<T>((done, fail) => {
    resolve = done;
    reject = fail;
  });
  return { promise, resolve, reject };
}
const blob = (format: 'json' | 'csv' = 'json') =>
  new Blob([format === 'json' ? '{"synthetic":"derived"}' : '\ufeffdate,value\r\n'], {
    type: format === 'json' ? 'application/json' : 'text/csv',
  });
const button = (format: 'json' | 'csv') =>
  screen.getByRole('button', {
    name: format === 'json' ? '导出衍生报告 JSON' : '导出净值 CSV',
  });
beforeEach(() => {
  clicks = [];
  let ordinal = 0;
  create = vi.fn(() => `blob:test-report-${++ordinal}`);
  revoke = vi.fn();
  Object.defineProperty(URL, 'createObjectURL', { configurable: true, value: create });
  Object.defineProperty(URL, 'revokeObjectURL', { configurable: true, value: revoke });
  vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(function (
    this: HTMLAnchorElement,
  ) {
    clicks.push({ download: this.download, href: this.href, connected: this.isConnected });
  });
  vi.spyOn(document, 'hidden', 'get').mockReturnValue(false);
  vi.stubGlobal(
    'fetch',
    vi.fn(() => Promise.reject(new Error('UNDECLARED_TEST_GET'))),
  );
});
afterEach(() => {
  cleanup();
  vi.useRealTimers();
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
  if (originalCreate) Object.defineProperty(URL, 'createObjectURL', originalCreate);
  else Reflect.deleteProperty(URL, 'createObjectURL');
  if (originalRevoke) Object.defineProperty(URL, 'revokeObjectURL', originalRevoke);
  else Reflect.deleteProperty(URL, 'revokeObjectURL');
});

describe('explicit fixed-report export controls', () => {
  it('does not guess a legacy endpoint for an unbound report even when its dataset allows export', () => {
    const { report, dataset } = backtestFixture();
    render(
      <BacktestReportView report={report} dataset={{ ...dataset, derived_export_allowed: true }} />,
    );
    expect(button('json')).toBeDisabled();
    expect(button('csv')).toBeDisabled();
    expect(screen.getByText('当前展示未绑定可核验的发布版本与报告，不能准备下载。')).toBeVisible();
    fireEvent.click(button('json'));
    expect(fetch).not.toHaveBeenCalled();
    expect(create).not.toHaveBeenCalled();
  });
  it.each(['recorded', 'unconfirmed', 'disabled'] as const)(
    'reports server preparation and %s separately from a disk save',
    async (status) => {
      const headers = new Headers({ 'X-Laicai-Host-Journal-Status': status });
      if (status !== 'disabled') headers.set('X-Laicai-Host-Journal-ID', 'a'.repeat(32));
      const body = attachHostJournalRegistration(blob(), headers),
        request = vi.fn<ExportRequest>(async () => body);
      render(<BacktestReportView report={backtestFixture().report} requestExport={request} />);
      expect(screen.queryByText(/本机操作登记/)).toBeNull();
      fireEvent.click(button('json'));
      await waitFor(() => expect(clicks).toHaveLength(1));
      const feedback = screen.getByText(/服务端已准备本次导出正文/);
      expect(feedback).toHaveAttribute('role', 'status');
      expect(feedback).toHaveTextContent(
        status === 'recorded'
          ? '本机操作登记已确认'
          : status === 'disabled'
            ? '本机操作登记未启用'
            : '本机操作登记尚未确认，导出正文仍可使用',
      );
      expect(feedback).toHaveTextContent('这不证明文件已保存到磁盘');
      expect(create).toHaveBeenCalledWith(body);
      fireEvent.click(button('csv'));
      expect(screen.queryByText(/本机操作登记/)).toBeNull();
      await waitFor(() => expect(clicks).toHaveLength(2));
    },
  );
  it('does not revive registration when an old completed Blob arrives after withdrawal', async () => {
    const gate = deferred<Blob>(),
      request = vi.fn<ExportRequest>(() => gate.promise);
    const view = render(
      <BacktestReportView report={backtestFixture().report} requestExport={request} />,
    );
    fireEvent.click(button('json'));
    view.unmount();
    const body = attachHostJournalRegistration(
      blob(),
      new Headers({
        'X-Laicai-Host-Journal-Status': 'recorded',
        'X-Laicai-Host-Journal-ID': 'a'.repeat(32),
      }),
    );
    await act(async () => gate.resolve(body));
    expect(create).not.toHaveBeenCalled();
    expect(clicks).toHaveLength(0);
    expect(screen.queryByText(/本机操作登记/)).toBeNull();
  });
  it('clears admitted feedback when document hiding cancels its own download owner', async () => {
    const body = attachHostJournalRegistration(
      blob(),
      new Headers({ 'X-Laicai-Host-Journal-Status': 'disabled' }),
    );
    render(
      <BacktestReportView report={backtestFixture().report} requestExport={async () => body} />,
    );
    fireEvent.click(button('json'));
    await waitFor(() => expect(clicks).toHaveLength(1));
    expect(screen.getByText(/服务端已准备本次导出正文/)).toHaveTextContent('本机操作登记未启用');
    vi.spyOn(document, 'hidden', 'get').mockReturnValue(true);
    fireEvent(document, new Event('visibilitychange'));
    expect(screen.queryByText(/本机操作登记/)).toBeNull();
  });
  it('offers an on-demand permission check without a dataset or automatic reads', () => {
    const request = vi.fn(async () => blob());
    render(<BacktestReportView report={backtestFixture().report} requestExport={request} />);
    expect(button('json')).toBeEnabled();
    expect(button('csv')).toBeEnabled();
    expect(
      screen.getByText('点击后核验本次许可并下载；每次重新核验，不预先认定已获允许。'),
    ).toBeVisible();
    expect(request).not.toHaveBeenCalled();
    expect(fetch).not.toHaveBeenCalled();
    expect(create).not.toHaveBeenCalled();
  });

  it.each(['json', 'csv'] as const)(
    'downloads only explicit %s with a fixed local filename and unchanged metrics',
    async (format) => {
      const { report } = backtestFixture();
      const body = blob(format);
      const request = vi.fn<ExportRequest>(async () => body);
      render(<BacktestReportView report={report} requestExport={request} />);
      const metrics = document.querySelector('.bt-metrics')!.textContent;
      fireEvent.click(button(format));
      await waitFor(() => expect(create).toHaveBeenCalledWith(body));
      expect(request).toHaveBeenCalledTimes(1);
      expect(request.mock.calls[0][0]).toBe(format);
      expect(request.mock.calls[0][1]).toBeInstanceOf(AbortSignal);
      expect(clicks).toEqual([
        {
          download: `backtest-${report.id}.${format}`,
          href: 'blob:test-report-1',
          connected: true,
        },
      ]);
      expect(document.querySelector('a[download]')).toBeNull();
      expect(document.querySelector('.bt-metrics')!.textContent).toBe(metrics);
      expect(fetch).not.toHaveBeenCalled();
      expect(button('json')).toBeEnabled();
      expect(button('csv')).toBeEnabled();
    },
  );

  it('holds one active lease across double clicks and freshly checks every subsequent explicit click', async () => {
    const gate = deferred<Blob>();
    const request = vi.fn<ExportRequest>(() => gate.promise);
    render(<BacktestReportView report={backtestFixture().report} requestExport={request} />);
    const json = button('json');
    fireEvent.click(json);
    fireEvent.click(json);
    fireEvent.click(button('csv'));
    expect(request).toHaveBeenCalledTimes(1);
    expect(screen.getByRole('button', { name: '正在核验并下载 JSON' })).toBeDisabled();
    expect(button('csv')).toBeDisabled();
    expect(screen.getByText('正在核验本次导出许可 · JSON')).toBeVisible();
    await act(async () => gate.resolve(blob()));
    await waitFor(() => expect(button('json')).toBeEnabled());
    fireEvent.click(button('json'));
    await waitFor(() => expect(clicks).toHaveLength(2));
    expect(request).toHaveBeenCalledTimes(2);
    expect(request.mock.calls[0][1]).not.toBe(request.mock.calls[1][1]);
  });

  it('shows format-specific CSV pending state and retries a failed check without leaking its body', async () => {
    const retry = deferred<Blob>();
    const request = vi
      .fn()
      .mockRejectedValueOnce(new Error('private-connection-url-and-response-body'))
      .mockImplementationOnce(() => retry.promise);
    render(
      <BacktestReportView
        report={backtestFixture().report}
        requestExport={request}
        exportErrorMessage={() => '本次服务许可核验未通过，请稍后明确重试。'}
      />,
    );
    fireEvent.click(button('csv'));
    await screen.findByRole('heading', { name: '导出未完成' });
    expect(screen.getByRole('alert')).toHaveTextContent('本次服务许可核验未通过');
    expect(document.body).not.toHaveTextContent('private-connection');
    expect(create).not.toHaveBeenCalled();
    fireEvent.click(button('csv'));
    expect(screen.queryByRole('alert')).toBeNull();
    expect(screen.getByRole('button', { name: '正在核验并下载 CSV' })).toBeDisabled();
    expect(screen.getByText('正在核验本次导出许可 · CSV')).toBeVisible();
    await act(async () => retry.resolve(blob('csv')));
    await waitFor(() => expect(clicks).toHaveLength(1));
    expect(request).toHaveBeenCalledTimes(2);
  });

  it('uses a static fallback if a custom error formatter itself fails', async () => {
    render(
      <BacktestReportView
        report={backtestFixture().report}
        requestExport={async () => {
          throw new Error('private-provider-error');
        }}
        exportErrorMessage={() => {
          throw new Error('private-formatter-error');
        }}
      />,
    );
    fireEvent.click(button('json'));
    await screen.findByRole('heading', { name: '导出未完成' });
    expect(screen.getByRole('alert')).toHaveTextContent(
      '本次导出未完成，请重新点击核验；未生成替代文件。',
    );
    expect(document.body).not.toHaveTextContent('private-');
    expect(create).not.toHaveBeenCalled();
  });

  it.each(['resolve', 'reject'] as const)(
    'aborts on unmount and ignores late %s without a download or error',
    async (outcome) => {
      const gate = deferred<Blob>();
      const request = vi.fn<ExportRequest>(() => gate.promise);
      const view = render(
        <BacktestReportView report={backtestFixture().report} requestExport={request} />,
      );
      fireEvent.click(button('json'));
      const signal = request.mock.calls[0][1];
      view.unmount();
      expect(signal.aborted).toBe(true);
      await act(async () => {
        if (outcome === 'resolve') gate.resolve(blob());
        else gate.reject(new Error('private-late-error'));
      });
      expect(create).not.toHaveBeenCalled();
      expect(clicks).toEqual([]);
      expect(screen.queryByRole('alert')).toBeNull();
    },
  );

  it.each(['report', 'release', 'instrument', 'scope'] as const)(
    'cancels an old %s identity before displaying a replacement',
    async (axis) => {
      const { report } = backtestFixture();
      const replacement = structuredClone(report);
      if (axis === 'report') replacement.id = 'b'.repeat(64);
      if (axis === 'release') replacement.release_id = '20000000-0000-4000-8000-000000000002';
      if (axis === 'instrument') replacement.result.manifest.input.instrument_id = 'TEST:ANOTHER';
      if (axis === 'scope') {
        replacement.data_mode = 'real';
        replacement.result.manifest.input.instrument_id = 'XSHG:600519';
      }
      const gate = deferred<Blob>();
      const request = vi.fn<ExportRequest>(() => gate.promise);
      const view = render(<BacktestReportView report={report} requestExport={request} />);
      fireEvent.click(button('json'));
      view.rerender(<BacktestReportView report={replacement} requestExport={request} />);
      expect(request.mock.calls[0][1].aborted).toBe(true);
      expect(button('json')).toBeEnabled();
      await act(async () => gate.resolve(blob()));
      expect(create).not.toHaveBeenCalled();
      expect(clicks).toEqual([]);
    },
  );

  it('cancels on hiding and does not let an old error finish a newer visible request', async () => {
    const old = deferred<Blob>();
    const next = deferred<Blob>();
    const request = vi
      .fn<ExportRequest>(() => old.promise)
      .mockImplementationOnce(() => old.promise)
      .mockImplementationOnce(() => next.promise);
    render(<BacktestReportView report={backtestFixture().report} requestExport={request} />);
    fireEvent.click(button('json'));
    vi.spyOn(document, 'hidden', 'get').mockReturnValue(true);
    fireEvent(document, new Event('visibilitychange'));
    expect(request.mock.calls[0][1].aborted).toBe(true);
    expect(button('json')).toBeEnabled();
    vi.spyOn(document, 'hidden', 'get').mockReturnValue(false);
    fireEvent(document, new Event('visibilitychange'));
    expect(request).toHaveBeenCalledTimes(1);
    fireEvent.click(button('csv'));
    await act(async () => old.reject(new Error('private-stale-error')));
    expect(screen.queryByRole('alert')).toBeNull();
    expect(screen.getByRole('button', { name: '正在核验并下载 CSV' })).toBeDisabled();
    expect(create).not.toHaveBeenCalled();
    await act(async () => next.resolve(blob('csv')));
    await waitFor(() => expect(clicks).toHaveLength(1));
    expect(clicks[0].download).toMatch(/\.csv$/);
  });

  it('revokes object URLs after the original1000ms and clears each detached anchor', async () => {
    vi.useFakeTimers();
    const { report } = backtestFixture();
    render(<BacktestReportView report={report} requestExport={async () => blob()} />);
    await act(async () => fireEvent.click(button('json')));
    expect(create).toHaveBeenCalledTimes(1);
    expect(document.querySelector('a[download]')).toBeNull();
    expect(revoke).not.toHaveBeenCalled();
    act(() => vi.advanceTimersByTime(999));
    expect(revoke).not.toHaveBeenCalled();
    act(() => vi.advanceTimersByTime(1));
    expect(revoke).toHaveBeenCalledExactlyOnceWith('blob:test-report-1');
  });

  it('revokes a completed object URL on unmount and cancels its later timer', async () => {
    vi.useFakeTimers();
    const view = render(
      <BacktestReportView report={backtestFixture().report} requestExport={async () => blob()} />,
    );
    await act(async () => fireEvent.click(button('json')));
    view.unmount();
    expect(revoke).toHaveBeenCalledExactlyOnceWith('blob:test-report-1');
    act(() => vi.advanceTimersByTime(2000));
    expect(revoke).toHaveBeenCalledTimes(1);
  });

  it('removes the anchor and revokes its object URL if browser download activation fails', async () => {
    vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(() => {
      throw new Error('private-browser-error');
    });
    render(
      <BacktestReportView report={backtestFixture().report} requestExport={async () => blob()} />,
    );
    fireEvent.click(button('json'));
    await screen.findByRole('heading', { name: '导出未完成' });
    expect(revoke).toHaveBeenCalledExactlyOnceWith('blob:test-report-1');
    expect(document.querySelector('a[download]')).toBeNull();
    expect(document.body).not.toHaveTextContent('private-browser-error');
  });

  it('preserves the original dataset-disabled behavior when no on-demand callback is supplied', () => {
    const { report, dataset } = backtestFixture();
    render(
      <BacktestReportView
        report={report}
        dataset={{ ...dataset, derived_export_allowed: false }}
      />,
    );
    expect(button('json')).toBeDisabled();
    expect(button('csv')).toBeDisabled();
    fireEvent.click(button('json'));
    expect(fetch).not.toHaveBeenCalled();
    expect(create).not.toHaveBeenCalled();
    expect(screen.getByText('该数据集的衍生导出权限尚未确认。')).toBeVisible();
  });
});
