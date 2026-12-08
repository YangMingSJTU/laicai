import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { act, cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { AccountComparison } from './AccountComparison';
import type { AccountDetail, AccountScope } from './accounts-api';
import { accountFixture } from './accounts.test-support';
import type { ComparisonReport } from './comparison-api';
import {
  comparisonHistory,
  comparisonRangeReport,
  comparisonReport,
  comparisonService,
} from './comparison.test-support';

vi.mock('./ComparisonChart', () => ({
  default: ({ report }: { report: ComparisonReport }) => (
    <div
      role="img"
      aria-label={`固定报告图 ${report.report_id}`}
      data-start={report.start_at}
      data-end={report.end_at}
    />
  ),
}));

const clients: QueryClient[] = [];
let createUrl: ReturnType<typeof vi.fn<(value: Blob | MediaSource) => string>>;
let revokeUrl: ReturnType<typeof vi.fn<(value: string) => void>>;
let anchors: { href: string; download: string }[];
beforeEach(() => {
  createUrl = vi.fn<(value: Blob | MediaSource) => string>(() => 'blob:fixed-comparison');
  revokeUrl = vi.fn<(value: string) => void>();
  anchors = [];
  const BaseURL = URL;
  vi.stubGlobal(
    'URL',
    class extends BaseURL {
      static createObjectURL = createUrl;
      static revokeObjectURL = revokeUrl;
    },
  );
  vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(function (
    this: HTMLAnchorElement,
  ) {
    anchors.push({ href: this.href, download: this.download });
  });
});
afterEach(async () => {
  cleanup();
  clients.splice(0).forEach((client) => client.clear());
  // The real component revokes a downloaded URL after one second; retain its
  // browser stub until that bounded cleanup has run, without mocking query time.
  if (createUrl.mock.calls.length) await new Promise((resolve) => window.setTimeout(resolve, 1050));
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});

function deferred() {
  let resolve!: () => void;
  const promise = new Promise<void>((done) => {
    resolve = done;
  });
  return { promise, resolve };
}
type Service = ReturnType<typeof comparisonService>;
function setup(service = comparisonService(), fetcher: typeof fetch = service.fetch) {
  vi.stubGlobal('fetch', fetcher);
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false, gcTime: Infinity }, mutations: { retry: false } },
  });
  clients.push(client);
  const content = (
    account = service.state.items[0],
    scope: AccountScope = 'fixture',
    readVersion = 0,
  ) => (
    <QueryClientProvider client={client}>
      <AccountComparison account={account} scope={scope} readVersion={readVersion} />
    </QueryClientProvider>
  );
  const view = render(content());
  return {
    ...view,
    service,
    client,
    user: userEvent.setup(),
    change: (account?: AccountDetail, scope?: AccountScope, readVersion?: number) =>
      view.rerender(content(account, scope, readVersion)),
  };
}
function selected() {
  return document.querySelector<HTMLElement>('.ac-report');
}
async function ready() {
  await screen.findByRole('button', { name: '导出 CSV' });
}
function fullReport(service: Service, accountId = service.state.items[0].id) {
  return service.comparison.histories.get(accountId)!.items[0];
}
function requests(service: Service) {
  return service.calls.filter((call) => call.url.includes('/comparison-reports'));
}
async function chooseRange(user: ReturnType<typeof userEvent.setup>, start: string, end: string) {
  const summary = screen.getByText('自定义区间');
  if (!(summary.parentElement as HTMLDetailsElement).open) await user.click(summary);
  await user.selectOptions(screen.getByRole('combobox', { name: '收益区间起点' }), start);
  await user.selectOptions(screen.getByRole('combobox', { name: '收益区间终点' }), end);
  await user.click(screen.getByRole('button', { name: '应用区间' }));
}

describe('fixed account comparison selection and honest missing state', () => {
  it.each(['blocked', 'pending', 'waiting'] as const)(
    'does not substitute latest when current is null (%s)',
    async (status) => {
      const service = comparisonService();
      const account = service.state.items[0];
      const report = fullReport(service);
      service.comparison.histories.set(
        account.id,
        comparisonHistory(account, [report], { status, currentReportId: null }),
      );
      setup(service);
      expect(await screen.findByText(/暂无可作为当前结果的报告/)).toBeVisible();
      expect(selected()).toBeNull();
      expect(screen.queryByRole('button', { name: '导出 CSV' })).not.toBeInTheDocument();
      expect(requests(service)).toHaveLength(1);
      expect(requests(service)[0].url).not.toContain(report.report_id);
    },
  );

  it('loads the explicitly current old report even when absent from the first history page', async () => {
    const service = comparisonService();
    const account = service.state.items[0];
    const latest = fullReport(service);
    const old = comparisonReport(account, { reportId: 'b'.repeat(64) });
    service.comparison.reports.set(old.report_id, old);
    service.comparison.histories.set(
      account.id,
      comparisonHistory(account, [latest], { currentReportId: old.report_id }),
    );
    setup(service);
    await ready();
    expect(selected()).toHaveAttribute('data-report-id', old.report_id);
    expect(screen.getByText('当前固定报告')).toBeVisible();
    expect(requests(service).some((call) => call.url.includes('/' + old.report_id))).toBe(true);
    expect(requests(service).some((call) => call.url.includes('/' + latest.report_id))).toBe(false);
  });

  it('permits explicitly viewing history without relabeling blocked status as current', async () => {
    const service = comparisonService();
    const account = service.state.items[0];
    const report = fullReport(service);
    service.comparison.histories.set(
      account.id,
      comparisonHistory(account, [report], { status: 'blocked' }),
    );
    const { user } = setup(service);
    await screen.findByText('当前报告被阻断');
    await user.click(screen.getByText('历史固定报告'));
    await user.click(
      screen.getByRole('button', { name: new RegExp(report.report_id.slice(0, 12)) }),
    );
    await ready();
    expect(screen.getByText('历史固定报告 · 非当前结果')).toBeVisible();
    expect(screen.getByText('当前报告被阻断')).toBeVisible();
    await user.click(screen.getByRole('button', { name: '返回当前结果' }));
    expect(selected()).toBeNull();
    expect(screen.queryByRole('button', { name: '导出 JSON' })).not.toBeInTheDocument();
  });

  it('shows valid endpoint returns and an explicit middle-gap warning together', async () => {
    const service = comparisonService();
    const account = service.state.items[0];
    const report = comparisonReport(account, { kind: 'middle_gap' });
    service.comparison.reports.set(report.report_id, report);
    service.comparison.histories.set(account.id, comparisonHistory(account, [report]));
    setup(service);
    await ready();
    expect(screen.getByText('区间证据不完整 · 1 个时点不可比')).toBeVisible();
    expect(screen.getByText(/不代表中间日点完整/)).toBeVisible();
    expect(within(selected()!).getAllByText('+6.00%')[0]).toBeVisible();
    expect(within(selected()!).getAllByText('+8.00%')[0]).toBeVisible();
    expect(screen.getByText('-2.00 pp')).toBeVisible();
  });

  it('keeps a missing actual endpoint null rather than displaying zero or an earlier return', async () => {
    const service = comparisonService();
    const account = service.state.items[0];
    const report = comparisonReport(account, { kind: 'end_gap' });
    service.comparison.reports.set(report.report_id, report);
    service.comparison.histories.set(account.id, comparisonHistory(account, [report]));
    setup(service);
    await ready();
    const returns = selected()!.querySelector('.ac-returns')!;
    expect(within(returns as HTMLElement).getAllByText('—')).toHaveLength(3);
    expect(within(returns as HTMLElement).queryByText('0.00%')).not.toBeInTheDocument();
  });

  it('keeps costs, dividend tax and fixed daily references expandable in the same panel', async () => {
    const { user } = setup();
    await ready();
    await user.click(screen.getByText('费用与现金分红'));
    const table = screen.getByRole('table');
    expect(within(table).getByRole('row', { name: '区间交易费用 20.00 20.00' })).toBeVisible();
    expect(within(table).getByRole('row', { name: '区间净分红入账 180.00 180.00' })).toBeVisible();
    expect(within(table).getByRole('row', { name: '区间分红税 20.00 20.00' })).toBeVisible();
    expect(screen.getByText('已计入权益，不重复扣减')).toBeVisible();
    await user.click(screen.getByText('逐点数据与估值依据'));
    await screen.findByText('开户原点');
    expect(selected()!.querySelectorAll('.ac-points article')).toHaveLength(4);
    const first = selected()!.querySelector('.ac-points article') as HTMLElement;
    await user.click(within(first).getByText('查看此点的权益与固定引用'));
    expect(within(first).getAllByText(/开户原点 \/ 尚无估值引用/)).toHaveLength(2);
    expect(screen.getByRole('region', { name: '收益与基准' })).toContainElement(table);
  });
});

describe('server-selected comparison ranges', () => {
  it('opens the full report when switching current/history contexts with the same report ID', async () => {
    const service = comparisonService();
    const account = service.state.items[0];
    const report = comparisonReport(account, { kind: 'middle_gap' });
    service.comparison.reports.set(report.report_id, report);
    service.comparison.histories.set(account.id, comparisonHistory(account, [report]));
    const { user } = setup(service);
    await ready();
    await chooseRange(user, report.start_at, report.points[2].as_of);
    await waitFor(() =>
      expect(selected()).toHaveAttribute('data-range-end', report.points[2].as_of),
    );
    await user.click(screen.getByText('历史固定报告'));
    await user.click(
      screen.getByRole('button', { name: new RegExp(report.report_id.slice(0, 12)) }),
    );
    expect(screen.getByText('历史固定报告 · 非当前结果')).toBeVisible();
    await waitFor(() => expect(selected()).toHaveAttribute('data-range-end', report.end_at));
    expect(selected()).toHaveAttribute('data-range-start', report.start_at);
    await chooseRange(user, report.points[1].as_of, report.end_at);
    await waitFor(() =>
      expect(selected()).toHaveAttribute('data-range-start', report.points[1].as_of),
    );
    await user.click(screen.getByRole('button', { name: '返回当前结果' }));
    await waitFor(() => expect(selected()).toHaveAttribute('data-range-start', report.start_at));
    expect(selected()).toHaveAttribute('data-range-end', report.end_at);
  });

  it('cancels a clipped download when opening the same report in history', async () => {
    const service = comparisonService();
    const pending = deferred();
    let signal: AbortSignal | null | undefined;
    const { user } = setup(service, async (input, init) => {
      const result = await service.fetch(input, init);
      if (String(input).includes('/export')) {
        signal = init?.signal;
        await pending.promise;
      }
      return result;
    });
    await ready();
    const report = fullReport(service);
    await chooseRange(user, report.points[1].as_of, report.end_at);
    await waitFor(() =>
      expect(selected()).toHaveAttribute('data-range-start', report.points[1].as_of),
    );
    await user.click(screen.getByRole('button', { name: '导出 JSON' }));
    await waitFor(() => expect(signal).toBeDefined());
    await user.click(screen.getByText('历史固定报告'));
    await user.click(
      screen.getByRole('button', { name: new RegExp(report.report_id.slice(0, 12)) }),
    );
    await waitFor(() => expect(signal!.aborted).toBe(true));
    await act(async () => pending.resolve());
    expect(createUrl).not.toHaveBeenCalled();
    expect(selected()).toHaveAttribute('data-range-start', report.start_at);
  });

  it('uses only exact existing points and removes the previous summary and exports while loading', async () => {
    const { service, user } = setup();
    await ready();
    const report = fullReport(service);
    const pending = deferred();
    service.comparison.pending = pending.promise;
    await chooseRange(user, report.points[1].as_of, report.points[3].as_of);
    expect(await screen.findByText(/旧摘要与导出已清空/)).toBeVisible();
    expect(selected()).toBeNull();
    expect(screen.queryByRole('button', { name: '导出 CSV' })).not.toBeInTheDocument();
    const selects = screen.getAllByRole('combobox') as HTMLSelectElement[];
    expect([...selects[0].options].map((option) => option.value)).toEqual(
      report.points.map((point) => point.as_of),
    );
    const request = new URL(requests(service).at(-1)!.url);
    expect(request.searchParams.get('start_at')).toBe(report.points[1].as_of);
    expect(request.searchParams.get('end_at')).toBe(report.points[3].as_of);
    await act(async () => {
      service.comparison.pending = null;
      pending.resolve();
    });
    await ready();
    expect(selected()).toHaveAttribute('data-range-start', report.points[1].as_of);
    expect(selected()).toHaveAttribute('data-range-end', report.points[3].as_of);
    expect(screen.getByText('+3.92%')).toBeVisible();
    expect(screen.getByText(/自开户累计 \+6.00%/)).toBeVisible();
  });

  it('forbids reversed ranges without issuing a request', async () => {
    const { service, user } = setup();
    await ready();
    const report = fullReport(service);
    const count = requests(service).length;
    await chooseRange(user, report.end_at, report.start_at);
    expect(screen.getByRole('button', { name: '应用区间' })).toBeDisabled();
    expect(screen.getByText('终点不能早于起点。')).toBeVisible();
    expect(requests(service)).toHaveLength(count);
    expect(selected()).toHaveAttribute('data-range-start', report.start_at);
  });

  it('accepts same-endpoint ranges and returns to the original complete point set', async () => {
    const { service, user } = setup();
    await ready();
    const report = fullReport(service);
    await chooseRange(user, report.points[1].as_of, report.points[1].as_of);
    await waitFor(() =>
      expect(selected()).toHaveAttribute('data-range-end', report.points[1].as_of),
    );
    expect(selected()).toHaveAttribute('data-range-start', report.points[1].as_of);
    expect(within(selected()!).getAllByText('0.00%')).toHaveLength(2);
    await user.click(screen.getByRole('button', { name: '全部' }));
    expect(selected()).toHaveAttribute('data-range-start', report.start_at);
    expect(selected()).toHaveAttribute('data-range-end', report.end_at);
  });

  it('does not restore an old summary after a range request fails', async () => {
    const { service, user } = setup();
    await ready();
    service.comparison.fail = true;
    const report = fullReport(service);
    await chooseRange(user, report.points[1].as_of, report.end_at);
    expect(await screen.findByRole('button', { name: '重试区间' })).toBeVisible();
    expect(selected()).toBeNull();
    expect(screen.queryByRole('button', { name: '导出 CSV' })).not.toBeInTheDocument();
    service.comparison.fail = false;
    await user.click(screen.getByRole('button', { name: '重试区间' }));
    await ready();
    expect(selected()).toHaveAttribute('data-range-start', report.points[1].as_of);
  });

  it('keeps the explicitly selected report when loading the next historical page fails', async () => {
    const service = comparisonService();
    const account = service.state.items[0];
    const report = fullReport(service);
    service.comparison.histories.set(
      account.id,
      comparisonHistory(account, [report], { hasMore: true, nextCursor: 'next-page' }),
    );
    const { user } = setup(service);
    await ready();
    await user.click(screen.getByText('历史固定报告'));
    await user.click(
      screen.getByRole('button', { name: new RegExp(report.report_id.slice(0, 12)) }),
    );
    service.comparison.fail = true;
    await user.click(screen.getByRole('button', { name: '加载更多历史报告' }));
    expect(await screen.findByText('历史下一页未通过校验；已选报告保持不变。')).toBeVisible();
    expect(selected()).toHaveAttribute('data-report-id', report.report_id);
    expect(screen.getByText('历史固定报告 · 非当前结果')).toBeVisible();
    expect(screen.getByRole('button', { name: '导出 CSV' })).toBeEnabled();
  });
});

describe('comparison request and download ownership', () => {
  it('attaches admitted original registration to the fixed range and clears it with the URL on hiding', async () => {
    const service = comparisonService();
    const fetcher: typeof fetch = async (input, init) => {
      const response = await service.fetch(input, init);
      if (String(input).includes('/export')) {
        response.headers.set('X-Laicai-Host-Journal-ID', 'a'.repeat(32));
        response.headers.set('X-Laicai-Host-Journal-Status', 'recorded');
      }
      return response;
    };
    const { user } = setup(service, fetcher);
    await ready();
    expect(anchors).toHaveLength(0);
    await user.click(screen.getByRole('button', { name: '导出 JSON' }));
    await waitFor(() => expect(anchors).toHaveLength(1));
    expect(screen.getByText(/服务端已准备本次导出正文/)).toHaveTextContent(
      '本机操作登记已确认（原件已核验）',
    );
    expect(screen.getByText(/这不证明文件已保存到磁盘/)).toBeVisible();
    vi.spyOn(document, 'hidden', 'get').mockReturnValue(true);
    fireEvent(document, new Event('visibilitychange'));
    expect(screen.queryByText(/本机操作登记已确认/)).toBeNull();
    expect(revokeUrl).toHaveBeenCalledExactlyOnceWith('blob:fixed-comparison');
  });
  it('aborts the current download on hiding and ignores an actual late response with recorded metadata', async () => {
    const service = comparisonService(),
      gate = deferred();
    let signal: AbortSignal | null | undefined;
    const fetcher: typeof fetch = async (input, init) => {
      const response = await service.fetch(input, init);
      if (String(input).includes('/export')) {
        signal = init?.signal;
        response.headers.set('X-Laicai-Host-Journal-ID', 'a'.repeat(32));
        response.headers.set('X-Laicai-Host-Journal-Status', 'recorded');
        await gate.promise;
      }
      return response;
    };
    const { user } = setup(service, fetcher);
    await ready();
    await user.click(screen.getByRole('button', { name: '导出 JSON' }));
    await waitFor(() => expect(signal).toBeDefined());
    vi.spyOn(document, 'hidden', 'get').mockReturnValue(true);
    fireEvent(document, new Event('visibilitychange'));
    expect(signal!.aborted).toBe(true);
    await act(async () => gate.resolve());
    expect(anchors).toHaveLength(0);
    expect(createUrl).not.toHaveBeenCalled();
    expect(screen.queryByText(/本机操作登记已确认/)).toBeNull();
  });
  it.each(['account', 'scope', 'refresh', 'read-version'] as const)(
    'aborts an old download on %s change and ignores its late result',
    async (transition) => {
      const first = accountFixture('first-account');
      const second = accountFixture('second-account');
      const service = comparisonService([first, second]);
      const pending = deferred();
      let signal: AbortSignal | null | undefined;
      const fetcher: typeof fetch = async (input, init) => {
        const result = await service.fetch(input, init);
        if (String(input).includes('/export')) {
          signal = init?.signal;
          await pending.promise;
        }
        return result;
      };
      const { user, change } = setup(service, fetcher);
      await ready();
      await user.click(screen.getByRole('button', { name: '导出 CSV' }));
      await waitFor(() => expect(signal).toBeDefined());
      if (transition === 'account') change(second);
      if (transition === 'scope') change(first, 'real');
      if (transition === 'refresh')
        await user.click(screen.getByRole('button', { name: '刷新收益报告' }));
      if (transition === 'read-version') change(first, 'fixture', 1);
      await waitFor(() => expect(signal!.aborted).toBe(true));
      await act(async () => {
        pending.resolve();
      });
      expect(createUrl).not.toHaveBeenCalled();
      expect(anchors).toHaveLength(0);
      if (transition === 'scope')
        expect(screen.getByText(/独立基准未通过身份、计划或账本校验/)).toBeVisible();
      else await ready();
      if (transition === 'account')
        expect(selected()).toHaveAttribute(
          'data-report-id',
          fullReport(service, second.id).report_id,
        );
    },
  );

  it.each(['account', 'scope', 'refresh', 'read-version'] as const)(
    'aborts a range read on %s change and ignores a late obsolete response',
    async (transition) => {
      const first = accountFixture('first-account'),
        second = accountFixture('second-account');
      const service = comparisonService([first, second]);
      const pending = deferred();
      let signal: AbortSignal | null | undefined;
      const fetcher: typeof fetch = async (input, init) => {
        const result = await service.fetch(input, init);
        if (String(input).includes('start_at=')) {
          signal = init?.signal;
          await pending.promise;
        }
        return result;
      };
      const { user, change } = setup(service, fetcher);
      await ready();
      const report = fullReport(service);
      await chooseRange(user, report.points[1].as_of, report.end_at);
      await screen.findByText(/旧摘要与导出已清空/);
      if (transition === 'account') change(second);
      if (transition === 'scope') change(first, 'real');
      if (transition === 'refresh')
        await user.click(screen.getByRole('button', { name: '刷新收益报告' }));
      if (transition === 'read-version') change(first, 'fixture', 1);
      await waitFor(() => expect(signal!.aborted).toBe(true));
      await act(async () => {
        pending.resolve();
      });
      if (transition === 'scope') {
        expect(selected()).toBeNull();
        expect(screen.getByText(/独立基准未通过身份、计划或账本校验/)).toBeVisible();
      } else {
        await ready();
        const current = fullReport(service, transition === 'account' ? second.id : first.id);
        expect(selected()).toHaveAttribute('data-report-id', current.report_id);
        expect(selected()).toHaveAttribute('data-range-start', current.start_at);
      }
    },
  );

  it.each(['csv', 'json'] as const)(
    'exports the selected fixed %s range, not the full or previous report',
    async (format) => {
      const { service, user } = setup();
      await ready();
      const report = fullReport(service);
      const range = { start_at: report.points[1].as_of, end_at: report.end_at };
      const expected = comparisonRangeReport(report, range);
      await chooseRange(user, range.start_at, range.end_at);
      await waitFor(() => expect(selected()).toHaveAttribute('data-range-start', range.start_at));
      await user.click(screen.getByRole('button', { name: `导出 ${format.toUpperCase()}` }));
      await waitFor(() => expect(createUrl).toHaveBeenCalledTimes(1));
      const request = new URL(requests(service).at(-1)!.url);
      expect(request.pathname).toContain('/' + report.report_id + '/export');
      expect(request.searchParams.get('format')).toBe(format);
      expect(request.searchParams.get('start_at')).toBe(range.start_at);
      expect(request.searchParams.get('end_at')).toBe(range.end_at);
      expect(anchors).toEqual([
        {
          href: 'blob:fixed-comparison',
          download: `comparison-${report.report_id.slice(0, 12)}-${range.start_at.slice(0, 10)}-${range.end_at.slice(0, 10)}.${format}`,
        },
      ]);
      expect(createUrl.mock.calls[0][0]).toBeInstanceOf(Blob);
      if (format === 'json') {
        const blob = createUrl.mock.calls[0][0] as Blob;
        const text = await new Promise<string>((resolve) => {
          const reader = new FileReader();
          reader.onload = () => resolve(reader.result as string);
          reader.readAsText(blob);
        });
        const result = JSON.parse(text);
        expect(result.start_at).toBe(expected.start_at);
        expect(result.points).toEqual(expected.points);
        expect(result.summary).toEqual(expected.summary);
      }
      expect(document.querySelector('a[download]')).toBeNull();
    },
  );

  it('aborts a download when a different range is selected', async () => {
    const service = comparisonService();
    const pending = deferred();
    let signal: AbortSignal | null | undefined;
    const { user } = setup(service, async (input, init) => {
      const result = await service.fetch(input, init);
      if (String(input).includes('/export')) {
        signal = init?.signal;
        await pending.promise;
      }
      return result;
    });
    await ready();
    await user.click(screen.getByRole('button', { name: '导出 JSON' }));
    await waitFor(() => expect(signal).toBeDefined());
    const report = fullReport(service);
    await chooseRange(user, report.points[1].as_of, report.end_at);
    await ready();
    expect(signal!.aborted).toBe(true);
    await act(async () => {
      pending.resolve();
    });
    expect(createUrl).not.toHaveBeenCalled();
  });
});
