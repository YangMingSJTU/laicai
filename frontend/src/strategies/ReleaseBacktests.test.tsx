import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { act, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { useState } from 'react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { ReleaseBacktests } from './ReleaseBacktests';
import {
  directoryRelease,
  directoryResponse,
  installReleaseDirectoryCrypto,
  releaseBacktestsFixture,
} from './release-directory.test-support';
import { releaseReportTargetFixture } from './release-report-target.test-support';
import type { ReleaseReportTarget } from './strategy-links';
import type { Release } from './api';

vi.mock('./BacktestChart', () => ({
  default: () => <div data-testid="fixed-report-chart">fixed chart</div>,
}));
const clients: QueryClient[] = [];
beforeEach(() => installReleaseDirectoryCrypto(vi.stubGlobal));
afterEach(() => {
  clients.splice(0).forEach((client) => client.clear());
  vi.unstubAllGlobals();
});
type Handle = (url: URL, signal?: AbortSignal | null) => Promise<Response> | Response;
function ControlledBacktests({ release }: { release: Release }) {
  const [report, setReport] = useState<ReleaseReportTarget>();
  return (
    <ReleaseBacktests
      release={release}
      report={report}
      onReportChange={(next) => setReport(next ?? undefined)}
    />
  );
}
function mount(handler?: Handle, release = directoryRelease()) {
  const responses = [
    releaseBacktestsFixture(release, 21),
    releaseBacktestsFixture(release, 21, 20),
  ];
  const fetch = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    if ((init?.method ?? 'GET') !== 'GET') throw new Error('UNEXPECTED_WRITE');
    const url = new URL(String(input), 'http://localhost');
    if (handler) return handler(url, init?.signal);
    if (url.pathname !== `/api/v1/strategies/releases/${release.id}/backtests`)
      throw new Error('UNEXPECTED_READ');
    return directoryResponse(responses[url.searchParams.has('cursor') ? 1 : 0]);
  });
  vi.stubGlobal('fetch', fetch);
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  clients.push(client);
  const tree = (selected: Release) => (
    <QueryClientProvider client={client}>
      <ControlledBacktests key={selected.id} release={selected} />
    </QueryClientProvider>
  );
  const view = render(tree(release));
  return {
    ...view,
    fetch,
    client,
    release,
    responses,
    change: (next: Release) => view.rerender(tree(next)),
  };
}
function deferred() {
  let resolve!: (value: Response) => void;
  const promise = new Promise<Response>((done) => {
    resolve = done;
  });
  return { promise, resolve };
}

describe('read-only exact-release backtest directory and explicit report selection', () => {
  it('reads 20 then the remaining item, without a report GET or task write', async () => {
    const { fetch, release, responses } = mount();
    await screen.findByText(/已读取 20 \/ 21/);
    expect(screen.getAllByRole('button', { name: '同页查看固定报告' })).toHaveLength(20);
    expect(screen.queryByRole('heading', { name: '历史回测报告' })).not.toBeInTheDocument();
    const append = screen.getByRole('button', { name: '继续读取20项回测任务' });
    append.focus();
    fireEvent.click(append);
    await screen.findByText(/已读取 21 \/ 21/);
    expect(fetch).toHaveBeenCalledTimes(2);
    const url = new URL(String(fetch.mock.calls[1][0]), 'http://localhost');
    expect(url.pathname).toBe(`/api/v1/strategies/releases/${release.id}/backtests`);
    expect(url.searchParams.get('context')).toBe(responses[0].context);
    expect(url.searchParams.get('cursor')).toBe(responses[0].next_cursor);
    expect(screen.getAllByRole('button', { name: '同页查看固定报告' })).toHaveLength(21);
    expect(screen.getByRole('button', { name: '已读取全部 21 项回测任务' })).toBe(append);
    expect(append).toHaveFocus();
    expect(append).toHaveAttribute('aria-disabled', 'true');
    fireEvent.click(append);
    expect(fetch).toHaveBeenCalledTimes(2);
  });
  it('has no false zero while the directory is pending or unavailable', async () => {
    const pending = deferred();
    mount(() => pending.promise);
    expect(await screen.findByRole('heading', { name: '正在读取本版本回测目录' })).toBeVisible();
    expect(screen.queryByText(/已读取 0/)).toBeNull();
    await act(async () =>
      pending.resolve(directoryResponse({ detail: { code: 'UNAVAILABLE' } }, 503)),
    );
    expect(await screen.findByText(/尚未确认目录，不能判断本版本没有任务/)).toBeVisible();
    expect(screen.queryByText(/尚无登记回测任务/)).toBeNull();
  });
  it('admits a verified empty directory without implying zero performance', async () => {
    const release = directoryRelease();
    mount(() => directoryResponse(releaseBacktestsFixture(release, 0)), release);
    expect(await screen.findByRole('heading', { name: '此发布尚无登记回测任务' })).toBeVisible();
    expect(screen.getByText(/不代表无风险、零收益/)).toBeVisible();
  });
  it('only reads the report after selection and never loads mutable dataset or editor state', async () => {
    const release = directoryRelease();
    const page = releaseBacktestsFixture(release, 1);
    const { report, reference, target } = releaseReportTargetFixture(release);
    const { fetch } = mount((url) => {
      if (url.pathname.endsWith('/backtests')) return directoryResponse(page);
      if (url.pathname.endsWith('/backtests/' + target.runId)) return directoryResponse(reference);
      if (url.pathname === `/api/v1/backtests/reports/${report.id}`)
        return directoryResponse(report);
      throw new Error('UNEXPECTED_READ');
    }, release);
    await screen.findByText(/已读取 1 \/ 1/);
    expect(fetch).toHaveBeenCalledOnce();
    fireEvent.click(screen.getByRole('button', { name: '同页查看固定报告' }));
    await screen.findByRole('region', { name: '历史回测报告' });
    expect(await screen.findByTestId('fixed-report-chart')).toBeVisible();
    expect(fetch).toHaveBeenCalledTimes(3);
    expect(screen.getByRole('button', { name: '导出衍生报告 JSON' })).toBeEnabled();
    expect(
      screen.getByText('点击后核验本次许可并下载；每次重新核验，不预先认定已获允许。'),
    ).toBeVisible();
    expect(fetch.mock.calls.some(([input]) => /\/export|\/datasets/.test(String(input)))).toBe(
      false,
    );
    expect(screen.queryByRole('button', { name: /运行回测|确认创建回测|取消任务/ })).toBeNull();
    fireEvent.click(screen.getByRole('button', { name: '收起固定报告' }));
    expect(screen.queryByTestId('fixed-report-chart')).toBeNull();
  });
  it.each(['code', 'parameters', 'delay'])(
    'withdraws a mismatched fixed report (%s) without trying an older one',
    async (field) => {
      const release = directoryRelease();
      const page = releaseBacktestsFixture(release, 1);
      const { report, reference, target } = releaseReportTargetFixture(release);
      const input = report.result.manifest.input;
      if (field === 'code') (input.strategy as Record<string, unknown>).code_hash = 'c'.repeat(64);
      else if (field === 'parameters')
        (input.strategy as Record<string, unknown>).parameters = [
          ['fast_period', 10],
          ['slow_period', 20],
        ];
      else input.decision_delay_minutes = 60;
      const { fetch } = mount((url) => {
        if (url.pathname === `/api/v1/strategies/releases/${release.id}/backtests`)
          return directoryResponse(page);
        if (url.pathname.endsWith('/backtests/' + target.runId))
          return directoryResponse(reference);
        if (url.pathname === `/api/v1/backtests/reports/${report.id}`)
          return directoryResponse(report);
        throw new Error('UNEXPECTED_READ');
      }, release);
      await screen.findByText(/已读取 1 \/ 1/);
      fireEvent.click(screen.getByRole('button', { name: '同页查看固定报告' }));
      expect(await screen.findByRole('heading', { name: '固定报告读取未通过' })).toBeVisible();
      expect(screen.queryByTestId('fixed-report-chart')).toBeNull();
      expect(fetch).toHaveBeenCalledTimes(3);
    },
  );
  it.each([403, 404, 409, 422])(
    'clears the directory and selected report on denied append %s',
    async (status) => {
      const release = directoryRelease();
      const page = releaseBacktestsFixture(release, 21);
      const { report, reference, target } = releaseReportTargetFixture(release, 21);
      let reportSignal: AbortSignal | null | undefined;
      const late = deferred();
      mount((url, signal) => {
        if (url.pathname === `/api/v1/backtests/reports/${report.id}`) {
          reportSignal = signal;
          return late.promise;
        }
        if (url.pathname.endsWith('/backtests/' + target.runId))
          return directoryResponse(reference);
        if (url.pathname !== `/api/v1/strategies/releases/${release.id}/backtests`)
          throw new Error('UNEXPECTED_READ');
        if (url.searchParams.has('cursor'))
          return directoryResponse({ detail: { code: 'RELEASE_RESULTS_CONTEXT_CHANGED' } }, status);
        return directoryResponse(page);
      }, release);
      await screen.findByText(/已读取 20 \/ 21/);
      fireEvent.click(screen.getAllByRole('button', { name: '同页查看固定报告' })[0]);
      await screen.findByRole('heading', { name: '正在核对所选固定报告' });
      await waitFor(() => expect(reportSignal).toBeDefined());
      fireEvent.click(screen.getByRole('button', { name: '继续读取20项回测任务' }));
      await screen.findByRole('heading', { name: '回测目录需要重新核对' });
      expect(reportSignal?.aborted).toBe(true);
      await act(async () => late.resolve(directoryResponse(report)));
      expect(screen.queryByTestId('fixed-report-chart')).toBeNull();
      expect(screen.queryByText(/已读取 20/)).toBeNull();
      expect(screen.getByRole('heading', { name: '固定报告已撤下' })).toBeVisible();
      expect(document.getElementById('release-backtest-report')).toHaveAttribute(
        'data-release-report-state',
        'unavailable',
      );
    },
  );
  it('retains an explicitly unconfirmed prefix on append503 and retries the original cursor', async () => {
    const release = directoryRelease();
    const pages = [releaseBacktestsFixture(release, 21), releaseBacktestsFixture(release, 21, 20)];
    let attempts = 0;
    const { fetch } = mount((url) => {
      if (!url.searchParams.has('cursor')) return directoryResponse(pages[0]);
      return ++attempts === 1 ? directoryResponse({}, 503) : directoryResponse(pages[1]);
    }, release);
    await screen.findByText(/已读取 20 \/ 21/);
    fireEvent.click(screen.getByRole('button', { name: '继续读取20项回测任务' }));
    await screen.findByText(/已读前缀只代表原核对时点/);
    fireEvent.click(screen.getByRole('button', { name: '重试读取后20项回测任务' }));
    await screen.findByText(/已读取 21 \/ 21/);
    expect(String(fetch.mock.calls[1][0])).toBe(String(fetch.mock.calls[2][0]));
  });
  it('fresh mounts and explicit rereads start a new first page rather than replaying cursors', async () => {
    const release = directoryRelease();
    const page = releaseBacktestsFixture(release, 21);
    const view = mount(() => directoryResponse(page), release);
    await screen.findByText(/已读取 20 \/ 21/);
    fireEvent.click(screen.getByRole('button', { name: '重新读取回测目录' }));
    await waitFor(() => expect(view.fetch).toHaveBeenCalledTimes(2));
    expect(
      new URL(String(view.fetch.mock.calls[1][0]), 'http://localhost').searchParams.has('context'),
    ).toBe(false);
    view.unmount();
    render(
      <QueryClientProvider client={view.client}>
        <ControlledBacktests release={release} />
      </QueryClientProvider>,
    );
    await screen.findByText(/已读取 20 \/ 21/);
    expect(view.fetch).toHaveBeenCalledTimes(3);
    expect(
      new URL(String(view.fetch.mock.calls[2][0]), 'http://localhost').searchParams.has('context'),
    ).toBe(false);
  });
  it.each(['collapse', 'reread', 'release change'] as const)(
    'cancels a selected pending report on %s and rejects its late body',
    async (action) => {
      const release = directoryRelease();
      const next = directoryRelease('20000000-0000-4000-8000-000000000001');
      const page = releaseBacktestsFixture(release, 1);
      const { report, reference, target } = releaseReportTargetFixture(release);
      const late = deferred();
      let signal: AbortSignal | null | undefined;
      const view = mount((url, requestSignal) => {
        if (url.pathname === `/api/v1/backtests/reports/${report.id}`) {
          signal = requestSignal;
          return late.promise;
        }
        if (url.pathname.endsWith('/backtests/' + target.runId))
          return directoryResponse(reference);
        if (url.pathname === `/api/v1/strategies/releases/${next.id}/backtests`)
          return directoryResponse(releaseBacktestsFixture(next, 0));
        if (url.pathname === `/api/v1/strategies/releases/${release.id}/backtests`)
          return directoryResponse(page);
        throw new Error('UNEXPECTED_READ');
      }, release);
      await screen.findByText(/已读取 1 \/ 1/);
      fireEvent.click(screen.getByRole('button', { name: '同页查看固定报告' }));
      await screen.findByRole('heading', { name: '正在核对所选固定报告' });
      await waitFor(() => expect(signal).toBeDefined());
      if (action === 'collapse')
        fireEvent.click(screen.getByRole('button', { name: '收起固定报告' }));
      else if (action === 'reread')
        fireEvent.click(screen.getByRole('button', { name: '重新读取回测目录' }));
      else view.change(next);
      await waitFor(() => expect(signal?.aborted).toBe(true));
      await act(async () => late.resolve(directoryResponse(report)));
      expect(screen.queryByTestId('fixed-report-chart')).toBeNull();
      expect(screen.queryByRole('button', { name: '收起固定报告' })).toBeNull();
      if (action === 'release change')
        expect(
          await screen.findByRole('heading', { name: '此发布尚无登记回测任务' }),
        ).toBeVisible();
    },
  );
});
