import { useState } from 'react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { act, cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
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

const bridge = vi.hoisted(() => ({ request: vi.fn() }));
vi.mock('./release-report-export-api', () => ({
  exportReleaseReport: bridge.request,
  releaseReportExportError: () => '本次指定报告导出未通过核验。',
}));
vi.mock('./BacktestChart', () => ({ default: () => <canvas aria-label="合成固定报告图表探针" /> }));
const createDescriptor = Object.getOwnPropertyDescriptor(URL, 'createObjectURL');
const revokeDescriptor = Object.getOwnPropertyDescriptor(URL, 'revokeObjectURL');
const clients: QueryClient[] = [];
let create: ReturnType<typeof vi.fn>;
let revoke: ReturnType<typeof vi.fn>;
beforeEach(() => {
  installReleaseDirectoryCrypto(vi.stubGlobal);
  sessionStorage.clear();
  bridge.request.mockReset();
  create = vi.fn(() => 'blob:exact-report-export');
  revoke = vi.fn();
  Object.defineProperty(URL, 'createObjectURL', { configurable: true, value: create });
  Object.defineProperty(URL, 'revokeObjectURL', { configurable: true, value: revoke });
  vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(() => undefined);
  vi.spyOn(document, 'hidden', 'get').mockReturnValue(false);
});
afterEach(() => {
  cleanup();
  clients.splice(0).forEach((client) => client.clear());
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
  if (createDescriptor) Object.defineProperty(URL, 'createObjectURL', createDescriptor);
  else Reflect.deleteProperty(URL, 'createObjectURL');
  if (revokeDescriptor) Object.defineProperty(URL, 'revokeObjectURL', revokeDescriptor);
  else Reflect.deleteProperty(URL, 'revokeObjectURL');
});
function deferred() {
  let resolve!: (value: Blob) => void;
  const promise = new Promise<Blob>((done) => {
    resolve = done;
  });
  return { promise, resolve };
}
function mount() {
  const release = directoryRelease();
  const a = releaseReportTargetFixture(release, 111);
  const b = releaseReportTargetFixture(release, 1);
  const initial = b.target;
  const params = new URLSearchParams({
    page: 'strategies',
    release: release.id,
    release_scope: 'fixture',
    release_instrument: release.config.instrument_ids[0],
    release_run: initial.runId,
    release_report: initial.reportId,
  });
  window.history.replaceState(null, '', '/?' + params);
  const calls: { path: string; query: Record<string, string>; method: string }[] = [];
  const fetcher = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = new URL(String(input), 'http://localhost');
    const method = init?.method ?? 'GET';
    calls.push({ path: url.pathname, query: Object.fromEntries(url.searchParams), method });
    expect(method).toBe('GET');
    const directory = `/api/v1/strategies/releases/${release.id}/backtests`;
    if (url.pathname === directory) {
      expect(Object.fromEntries(url.searchParams)).toEqual({
        scope: 'fixture',
        instrument_id: release.config.instrument_ids[0],
        limit: '20',
      });
      return directoryResponse(releaseBacktestsFixture(release, 111));
    }
    for (const fixture of [a, b]) {
      if (url.pathname === `${directory}/${fixture.run.id}`) {
        expect(Object.fromEntries(url.searchParams)).toEqual({
          scope: 'fixture',
          instrument_id: fixture.run.instrument_id,
          report_id: fixture.report.id,
        });
        return directoryResponse(fixture.reference);
      }
      if (url.pathname === `/api/v1/backtests/reports/${fixture.report.id}`) {
        expect(url.search).toBe('');
        return directoryResponse(fixture.report);
      }
    }
    throw new Error('UNDECLARED_TEST_GET');
  });
  vi.stubGlobal('fetch', fetcher);
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  clients.push(client);
  function Controlled() {
    const [target, setTarget] = useState<ReleaseReportTarget | undefined>(initial);
    return (
      <ReleaseBacktests
        release={release}
        report={target}
        onReportChange={(next) => setTarget(next ?? undefined)}
      />
    );
  }
  const view = render(
    <QueryClientProvider client={client}>
      <Controlled />
    </QueryClientProvider>,
  );
  return { ...view, release, a, b, fetcher, calls };
}

describe('exact reader delegates only an explicitly clicked current report export', () => {
  it.each(['json', 'csv'] as const)(
    'passes original release, reference, report and %s to its independent export reader',
    async (format) => {
      bridge.request.mockResolvedValue(
        new Blob(['synthetic derived UI bridge'], { type: 'application/octet-stream' }),
      );
      const { release, b, calls } = mount();
      await screen.findByRole('heading', { name: '历史回测报告' });
      await screen.findByText(/已读取 20 \/ 111/);
      expect(calls).toHaveLength(3);
      expect(bridge.request).not.toHaveBeenCalled();
      expect(calls.some((call) => /\/export$|\/datasets/.test(call.path))).toBe(false);
      expect(screen.getByRole('button', { name: '导出衍生报告 JSON' })).toBeEnabled();
      expect(screen.getByRole('button', { name: '导出净值 CSV' })).toBeEnabled();
      fireEvent.click(
        screen.getByRole('button', {
          name: format === 'json' ? '导出衍生报告 JSON' : '导出净值 CSV',
        }),
      );
      await waitFor(() => expect(create).toHaveBeenCalledTimes(1));
      expect(bridge.request).toHaveBeenCalledTimes(1);
      expect(bridge.request.mock.calls[0].slice(0, 4)).toEqual([
        release,
        b.reference,
        b.report,
        format,
      ]);
      expect(bridge.request.mock.calls[0][4]).toBeInstanceOf(AbortSignal);
      expect(calls).toHaveLength(3);
      expect(screen.getAllByRole('button', { name: '同页查看固定报告' })).toHaveLength(20);
    },
  );

  it('closing the fixed slot aborts its export and rejects a late Blob', async () => {
    const late = deferred();
    bridge.request.mockReturnValue(late.promise);
    const { calls } = mount();
    await screen.findByRole('heading', { name: '历史回测报告' });
    fireEvent.click(screen.getByRole('button', { name: '导出衍生报告 JSON' }));
    const signal = bridge.request.mock.calls[0][4] as AbortSignal;
    fireEvent.click(screen.getByRole('button', { name: '收起固定报告' }));
    expect(signal.aborted).toBe(true);
    expect(screen.queryByRole('heading', { name: '历史回测报告' })).toBeNull();
    await act(async () => late.resolve(new Blob(['late derived bytes'])));
    expect(create).not.toHaveBeenCalled();
    expect(screen.queryByRole('alert')).toBeNull();
    expect(calls).toHaveLength(3);
  });

  it('selecting another exact task cancels the old export without replacing the new report or starting another download', async () => {
    const late = deferred();
    bridge.request.mockReturnValue(late.promise);
    const { a, b, calls } = mount();
    await screen.findByRole('heading', { name: '历史回测报告' });
    await screen.findByText(/已读取 20 \/ 111/);
    fireEvent.click(screen.getByRole('button', { name: '导出净值 CSV' }));
    expect(bridge.request.mock.calls[0][1]).toEqual(b.reference);
    const signal = bridge.request.mock.calls[0][4] as AbortSignal;
    fireEvent.click(screen.getAllByRole('button', { name: '同页查看固定报告' })[0]);
    expect(signal.aborted).toBe(true);
    await waitFor(() =>
      expect(document.getElementById('release-backtest-report')).toHaveAttribute(
        'data-release-report-run',
        a.run.id,
      ),
    );
    await screen.findByRole('heading', { name: '历史回测报告' });
    await act(async () => late.resolve(new Blob(['late old derived bytes'])));
    expect(create).not.toHaveBeenCalled();
    expect(bridge.request).toHaveBeenCalledTimes(1);
    expect(calls).toHaveLength(5);
    expect(screen.getByRole('button', { name: '导出净值 CSV' })).toBeEnabled();
  });
});
