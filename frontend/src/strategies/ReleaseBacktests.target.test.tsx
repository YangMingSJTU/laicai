import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { act, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { useState } from 'react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import type { Release } from './api';
import { ReleaseBacktests } from './ReleaseBacktests';
import {
  directoryRelease,
  directoryResponse,
  installReleaseDirectoryCrypto,
  releaseBacktestsFixture,
} from './release-directory.test-support';
import { releaseReportTargetFixture } from './release-report-target.test-support';
import type { ReleaseReportTarget } from './strategy-links';

vi.mock('./BacktestChart', () => ({
  default: () => <div data-testid="direct-report-chart">direct synthetic chart</div>,
}));
const clients: QueryClient[] = [];
beforeEach(() => installReleaseDirectoryCrypto(vi.stubGlobal));
afterEach(() => {
  clients.splice(0).forEach((client) => client.clear());
  vi.unstubAllGlobals();
});
type Fixture = ReturnType<typeof releaseReportTargetFixture>;
type Handler = (url: URL, signal?: AbortSignal | null) => Response | Promise<Response>;
function Controlled({ release, initial }: { release: Release; initial?: ReleaseReportTarget }) {
  const [target, setTarget] = useState(initial);
  return (
    <ReleaseBacktests
      release={release}
      report={target}
      onReportChange={(next) => setTarget(next ?? undefined)}
    />
  );
}
function mount(handler: Handler, release: Release, initial?: ReleaseReportTarget) {
  const setLocation = (selected: Release, target?: ReleaseReportTarget) => {
    const parameters = new URLSearchParams({
      page: 'strategies',
      release: selected.id,
      release_scope: selected.config.instrument_ids[0].startsWith('TEST:') ? 'fixture' : 'real',
      release_instrument: selected.config.instrument_ids[0],
      ...(target ? { release_run: target.runId, release_report: target.reportId } : {}),
    });
    window.history.replaceState(null, '', '/?' + parameters);
  };
  setLocation(release, initial);
  const fetch = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    expect(init?.method ?? 'GET').toBe('GET');
    return handler(new URL(String(input), 'http://localhost'), init?.signal);
  });
  vi.stubGlobal('fetch', fetch);
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  clients.push(client);
  const tree = (selected: Release, target?: ReleaseReportTarget) => (
    <QueryClientProvider client={client}>
      <Controlled key={selected.id} release={selected} initial={target} />
    </QueryClientProvider>
  );
  const view = render(tree(release, initial));
  return {
    ...view,
    fetch,
    changeRelease: (selected: Release) => {
      setLocation(selected);
      view.rerender(tree(selected));
    },
  };
}
function deferred() {
  let resolve!: (value: Response) => void;
  const promise = new Promise<Response>((done) => {
    resolve = done;
  });
  return { promise, resolve };
}
function directoryPath(release: Release) {
  return `/api/v1/strategies/releases/${release.id}/backtests`;
}
function isReference(url: URL, fixture: Fixture) {
  return url.pathname === directoryPath(fixture.release) + '/' + fixture.target.runId;
}
function checkedReference(url: URL, fixture: Fixture) {
  expect(isReference(url, fixture)).toBe(true);
  expect([...url.searchParams.keys()]).toHaveLength(3);
  expect(Object.fromEntries(url.searchParams)).toEqual({
    scope: fixture.reference.scope,
    instrument_id: fixture.reference.instrument_id,
    report_id: fixture.target.reportId,
  });
  return directoryResponse(fixture.reference);
}
function isReport(url: URL, fixture: Fixture) {
  return url.pathname === `/api/v1/backtests/reports/${fixture.report.id}`;
}
function slot() {
  const value = document.getElementById('release-backtest-report');
  expect(value).not.toBeNull();
  return value!;
}

describe('controlled exact report targets independent of a directory prefix', () => {
  it('freshly reads an explicit task beyond100 without appending the first20 directory', async () => {
    const release = directoryRelease();
    const fixture = releaseReportTargetFixture(release, 1);
    const first = releaseBacktestsFixture(release, 111);
    expect(first.items.some((item) => item.id === fixture.run.id)).toBe(false);
    expect(
      releaseBacktestsFixture(release, 111, 100).items.some((item) => item.id === fixture.run.id),
    ).toBe(true);
    const calls: string[] = [];
    const { fetch } = mount(
      (url) => {
        calls.push(url.pathname);
        if (url.pathname === directoryPath(release)) {
          expect(url.searchParams.has('cursor')).toBe(false);
          expect(url.searchParams.has('context')).toBe(false);
          return directoryResponse(first);
        }
        if (isReference(url, fixture)) return checkedReference(url, fixture);
        if (isReport(url, fixture)) return directoryResponse(fixture.report);
        throw new Error('UNEXPECTED_READ');
      },
      release,
      fixture.target,
    );
    await screen.findByText(/已读取 20 \/ 111/);
    await screen.findByTestId('direct-report-chart');
    expect(fetch).toHaveBeenCalledTimes(3);
    expect(calls.indexOf(directoryPath(release) + '/' + fixture.run.id)).toBeLessThan(
      calls.indexOf(`/api/v1/backtests/reports/${fixture.report.id}`),
    );
    expect(slot()).toHaveAttribute('data-release-report-state', 'ready');
    expect(slot()).toHaveAttribute('data-release-report-run', fixture.run.id);
    expect(slot()).toHaveAttribute('data-release-report-id', fixture.report.id);
    expect(slot()).toHaveAttribute('data-release-report-release', release.id);
    expect(slot()).toHaveAttribute('data-release-report-instrument', fixture.run.instrument_id);
    expect(slot()).toHaveAttribute('data-release-report-scope', 'fixture');
    expect(slot()).toHaveAttribute('data-release-report-chart-required', 'true');
    expect(
      slot().compareDocumentPosition(screen.getByText(/已读取 20 \/ 111/)) &
        Node.DOCUMENT_POSITION_FOLLOWING,
    ).not.toBe(0);
    const link = new URL(
      screen.getByRole('link', { name: '报告直链' }).getAttribute('href')!,
      'http://localhost',
    );
    expect(link.searchParams.get('release_run')).toBe(fixture.run.id);
    expect(link.searchParams.get('release_report')).toBe(fixture.report.id);
    expect(link.hash).toBe('');
    expect(screen.getByRole('button', { name: '导出衍生报告 JSON' })).toBeEnabled();
    expect(screen.getByRole('button', { name: '导出净值 CSV' })).toBeEnabled();
    expect(calls.some((path) => path.endsWith('/export') || path.endsWith('/datasets'))).toBe(
      false,
    );
    expect(screen.queryByRole('button', { name: /运行回测|确认创建回测|取消任务/ })).toBeNull();
  });

  it('admits the direct report while its independent directory remains pending', async () => {
    const release = directoryRelease();
    const fixture = releaseReportTargetFixture(release);
    const directory = deferred();
    const { fetch } = mount(
      (url) => {
        if (url.pathname === directoryPath(release)) return directory.promise;
        if (isReference(url, fixture)) return checkedReference(url, fixture);
        if (isReport(url, fixture)) return directoryResponse(fixture.report);
        throw new Error('UNEXPECTED_READ');
      },
      release,
      fixture.target,
    );
    await screen.findByTestId('direct-report-chart');
    expect(screen.getByRole('heading', { name: '正在读取本版本回测目录' })).toBeVisible();
    expect(slot()).toHaveAttribute('data-release-report-state', 'ready');
    expect(fetch).toHaveBeenCalledTimes(3);
    await act(async () =>
      directory.resolve(directoryResponse(releaseBacktestsFixture(release, 111))),
    );
    await screen.findByText(/已读取 20 \/ 111/);
    expect(fetch).toHaveBeenCalledTimes(3);
  });

  it.each(['reference', 'report'] as const)(
    'changing A to B cancels the original pending %s and rejects its late response',
    async (phase) => {
      const release = directoryRelease();
      const a = releaseReportTargetFixture(release, 1);
      const b = releaseReportTargetFixture(release, 111);
      const late = deferred();
      let originalSignal: AbortSignal | null | undefined;
      const view = mount(
        (url, signal) => {
          if (url.pathname === directoryPath(release))
            return directoryResponse(releaseBacktestsFixture(release, 111));
          if (isReference(url, a)) {
            if (phase === 'reference') {
              originalSignal = signal;
              return late.promise;
            }
            return checkedReference(url, a);
          }
          if (isReport(url, a)) {
            originalSignal = signal;
            return late.promise;
          }
          if (isReference(url, b)) return checkedReference(url, b);
          if (isReport(url, b)) return directoryResponse(b.report);
          throw new Error('UNEXPECTED_READ');
        },
        release,
        a.target,
      );
      await screen.findByText(/已读取 20 \/ 111/);
      await waitFor(() => expect(originalSignal).toBeDefined());
      fireEvent.click(screen.getAllByRole('button', { name: '同页查看固定报告' })[0]);
      await screen.findByTestId('direct-report-chart');
      expect(originalSignal?.aborted).toBe(true);
      expect(slot()).toHaveAttribute('data-release-report-run', b.run.id);
      const chart = screen.getByTestId('direct-report-chart');
      expect(view.fetch).toHaveBeenCalledTimes(phase === 'reference' ? 4 : 5);
      const count = view.fetch.mock.calls.length;
      await act(async () =>
        late.resolve(directoryResponse(phase === 'reference' ? a.reference : a.report)),
      );
      expect(slot()).toHaveAttribute('data-release-report-run', b.run.id);
      expect(slot()).toHaveAttribute('data-release-report-state', 'ready');
      expect(screen.getByTestId('direct-report-chart')).toBe(chart);
      expect(view.fetch).toHaveBeenCalledTimes(count);
      expect(
        view.fetch.mock.calls.filter(([url]) => String(url).includes(`/reports/${a.report.id}`)),
      ).toHaveLength(phase === 'reference' ? 0 : 1);
    },
  );

  it.each(['collapse', 'reread'] as const)(
    '%s aborts a pending exact reference and its late body cannot start a report GET',
    async (action) => {
      const release = directoryRelease();
      const fixture = releaseReportTargetFixture(release);
      const late = deferred();
      let originalSignal: AbortSignal | null | undefined;
      const { fetch } = mount(
        (url, signal) => {
          if (url.pathname === directoryPath(release))
            return directoryResponse(releaseBacktestsFixture(release, 111));
          if (isReference(url, fixture)) {
            originalSignal = signal;
            return late.promise;
          }
          throw new Error('UNEXPECTED_READ');
        },
        release,
        fixture.target,
      );
      await screen.findByText(/已读取 20 \/ 111/);
      await waitFor(() => expect(originalSignal).toBeDefined());
      fireEvent.click(
        screen.getByRole('button', {
          name: action === 'collapse' ? '收起固定报告' : '重新读取回测目录',
        }),
      );
      await waitFor(() => expect(originalSignal?.aborted).toBe(true));
      if (action === 'reread') await waitFor(() => expect(fetch).toHaveBeenCalledTimes(3));
      expect(fetch).toHaveBeenCalledTimes(action === 'collapse' ? 2 : 3);
      const count = fetch.mock.calls.length;
      await act(async () => late.resolve(directoryResponse(fixture.reference)));
      expect(document.getElementById('release-backtest-report')).toBeNull();
      expect(screen.queryByTestId('direct-report-chart')).toBeNull();
      expect(fetch).toHaveBeenCalledTimes(count);
      expect(fetch.mock.calls.every(([url]) => !String(url).includes('/reports/'))).toBe(true);
    },
  );

  it('an App-like release change clears the pair and cannot revive an old exact reference', async () => {
    const release = directoryRelease();
    const next = directoryRelease('20000000-0000-4000-8000-000000000001');
    const fixture = releaseReportTargetFixture(release);
    const late = deferred();
    let originalSignal: AbortSignal | null | undefined;
    const view = mount(
      (url, signal) => {
        if (url.pathname === directoryPath(release))
          return directoryResponse(releaseBacktestsFixture(release, 111));
        if (url.pathname === directoryPath(next))
          return directoryResponse(releaseBacktestsFixture(next, 0));
        if (isReference(url, fixture)) {
          originalSignal = signal;
          return late.promise;
        }
        throw new Error('UNEXPECTED_READ');
      },
      release,
      fixture.target,
    );
    await waitFor(() => expect(originalSignal).toBeDefined());
    view.changeRelease(next);
    await screen.findByRole('heading', { name: '此发布尚无登记回测任务' });
    expect(originalSignal?.aborted).toBe(true);
    await act(async () => late.resolve(directoryResponse(fixture.reference)));
    expect(document.getElementById('release-backtest-report')).toBeNull();
    expect(view.fetch).toHaveBeenCalledTimes(3);
  });

  it('appending a directory page preserves the exact reader, slot and chart with no extra GET', async () => {
    const release = directoryRelease();
    const fixture = releaseReportTargetFixture(release);
    const append = deferred();
    const { fetch } = mount(
      (url) => {
        if (url.pathname === directoryPath(release))
          return url.searchParams.has('cursor')
            ? append.promise
            : directoryResponse(releaseBacktestsFixture(release, 111));
        if (isReference(url, fixture)) return checkedReference(url, fixture);
        if (isReport(url, fixture)) return directoryResponse(fixture.report);
        throw new Error('UNEXPECTED_READ');
      },
      release,
      fixture.target,
    );
    await screen.findByText(/已读取 20 \/ 111/);
    const chart = await screen.findByTestId('direct-report-chart');
    const originalSlot = slot();
    expect(fetch).toHaveBeenCalledTimes(3);
    fireEvent.click(screen.getByRole('button', { name: '继续读取20项回测任务' }));
    await waitFor(() => expect(fetch).toHaveBeenCalledTimes(4));
    expect(slot()).toBe(originalSlot);
    expect(slot()).toHaveAttribute('data-release-report-state', 'ready');
    expect(screen.getByTestId('direct-report-chart')).toBe(chart);
    await act(async () =>
      append.resolve(directoryResponse(releaseBacktestsFixture(release, 111, 20))),
    );
    await screen.findByText(/已读取 40 \/ 111/);
    expect(slot()).toBe(originalSlot);
    expect(screen.getByTestId('direct-report-chart')).toBe(chart);
    expect(fetch).toHaveBeenCalledTimes(4);
    expect(fetch.mock.calls.filter(([url]) => String(url).includes('/reports/'))).toHaveLength(1);
  });

  it.each([403, 404, 409, 422])(
    'keeps the explicit identity unavailable on target refusal%s without fetching a substitute',
    async (status) => {
      const release = directoryRelease();
      const fixture = releaseReportTargetFixture(release);
      const { fetch } = mount(
        (url) => {
          if (url.pathname === directoryPath(release))
            return directoryResponse(releaseBacktestsFixture(release, 111));
          if (isReference(url, fixture)) return directoryResponse({}, status);
          throw new Error('UNEXPECTED_READ');
        },
        release,
        fixture.target,
      );
      await screen.findByRole('heading', { name: '固定报告读取未通过' });
      expect(slot()).toHaveAttribute('data-release-report-state', 'unavailable');
      expect(slot()).toHaveAttribute('data-release-report-run', fixture.run.id);
      expect(screen.queryByTestId('direct-report-chart')).toBeNull();
      expect(fetch).toHaveBeenCalledTimes(2);
      expect(fetch.mock.calls.every(([url]) => !String(url).includes('/reports/'))).toBe(true);
    },
  );
});
