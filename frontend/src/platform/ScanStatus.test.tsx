import { QueryClient, QueryClientProvider, focusManager } from '@tanstack/react-query';
import { act, cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import type { AlertScope } from './alerts-api';
import { ScanStatus } from './ScanStatus';
import { useScanStatus } from './use-scan-status';
import {
  SCAN_COVERAGE,
  FINANCIAL_SCANS,
  SCAN_SCOPES,
  SCAN_REASONS,
  type ScanItem,
  type ScansResponse,
} from './scans-api';

const clients: QueryClient[] = [];
const originalFetch = globalThis.fetch;
function page(
  scope: AlertScope = 'real',
  mode: ScansResponse['worker_mode'] = 'full',
): ScansResponse {
  return {
    scope,
    checked_at: '2026-10-13T08:00:00Z',
    expires_at: '2026-10-13T08:01:00Z',
    threshold_seconds: 180,
    coverage: [...SCAN_COVERAGE],
    worker_mode: mode,
    configuration_match: mode === null ? 'unrecorded' : 'matched',
    cycle_started_at: mode === null ? null : '2026-10-13T07:50:00Z',
    items: SCAN_COVERAGE.map((key) => {
      const execution_scope = SCAN_SCOPES[key];
      const reason =
        scope === 'fixture' && execution_scope === 'real'
          ? 'COMPONENT_OTHER_SCOPE'
          : mode === 'research_only' && FINANCIAL_SCANS.includes(key)
            ? 'RESEARCH_ONLY_NOT_SCHEDULED'
            : null;
      return {
        key,
        execution_scope,
        state: reason ? 'not_scheduled' : mode === null ? 'missing' : 'fresh',
        reason_code: reason ?? (mode === null ? 'SCAN_NOT_RECORDED' : 'RECENT_SCAN'),
        started_at: reason || mode === null ? null : '2026-10-13T07:59:00Z',
        last_scan: reason || mode === null ? null : '2026-10-13T07:59:30Z',
        outcome: reason || mode === null ? null : 'returned',
      };
    }),
  };
}
function setItem(body: ScansResponse, key: ScanItem['key'], changes: Partial<ScanItem>) {
  Object.assign(body.items[SCAN_COVERAGE.indexOf(key)], changes);
}
const response = (body: ScansResponse, status = 200) =>
  new Response(JSON.stringify(body), { status });
function pending() {
  let resolve!: (value: Response) => void;
  const promise = new Promise<Response>((accept) => {
    resolve = accept;
  });
  return { promise, resolve };
}
function Probe({ scope }: { scope: AlertScope }) {
  const status = useScanStatus(scope);
  return (
    <>
      <span aria-label="扫描需要核对">{String(status.attention)}</span>
      <ScanStatus status={status} />
      <button>其他页面功能</button>
    </>
  );
}
function component(
  handler: (url: URL, init?: RequestInit) => Response | Promise<Response>,
  scope: AlertScope = 'real',
) {
  const fetch = vi.fn((input: RequestInfo | URL, init?: RequestInit) =>
    Promise.resolve(handler(new URL(String(input), 'http://localhost'), init)),
  );
  vi.stubGlobal('fetch', fetch);
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  clients.push(client);
  const tree = (current: AlertScope) => (
    <QueryClientProvider client={client}>
      <Probe key={current} scope={current} />
    </QueryClientProvider>
  );
  const view = render(tree(scope));
  return { ...view, fetch, switchScope: (current: AlertScope) => view.rerender(tree(current)) };
}
function expand() {
  fireEvent.click(screen.getByText('查看全部 15 项扫描与判定依据'));
  return screen.getByLabelText('15 项后台扫描状态');
}
afterEach(() => {
  cleanup();
  clients.splice(0).forEach((client) => client.clear());
  focusManager.setFocused(undefined);
  vi.stubGlobal('fetch', originalFetch);
  vi.restoreAllMocks();
  vi.useRealTimers();
});
async function flush() {
  await act(async () => {
    await vi.advanceTimersByTimeAsync(1);
  });
}
describe('compact fifteen-component scans, independent of task outcomes', () => {
  it('shows independent cash-source scanning without claiming source or yield success', async () => {
    component(() => response(page()));
    await waitFor(() =>
      expect(screen.getByLabelText('后台扫描汇总')).toHaveTextContent('近期完成15'),
    );
    const items = expand();
    const cash = within(items).getByText('基金现金资料核查').closest('div')!;
    expect(cash).toHaveTextContent('近期完成扫描');
    expect(cash).toHaveTextContent('本次扫描已返回，不代表业务任务成功');
    expect(cash).not.toHaveTextContent('采集成功');
    expect(cash).not.toHaveTextContent('分配率可用');
  });
  it.each(['disabled', 'mismatch', 'failed'] as const)(
    'keeps cash-source %s independent of fund-profile success',
    async (phase) => {
      const body = page();
      if (phase === 'mismatch') body.configuration_match = 'mismatch';
      setItem(body, 'fund_cash_sources', {
        state: phase === 'mismatch' ? 'invalid' : phase,
        reason_code:
          phase === 'mismatch'
            ? 'SCAN_CONFIGURATION_MISMATCH'
            : phase === 'disabled'
              ? 'COMPONENT_DISABLED'
              : 'SCAN_RAISED',
        started_at: phase === 'failed' ? '2026-10-13T07:59:00Z' : null,
        last_scan: phase === 'failed' ? '2026-10-13T07:59:30Z' : null,
        outcome: phase === 'failed' ? 'raised' : null,
      });
      component(() => response(body));
      await waitFor(() =>
        expect(screen.getByLabelText('后台扫描汇总')).toHaveTextContent('近期完成14'),
      );
      const items = expand();
      const cash = within(items).getByText('基金现金资料核查').closest('div')!;
      expect(cash).toHaveTextContent(
        phase === 'mismatch' ? '配置不一致' : phase === 'disabled' ? '组件已停用' : '扫描异常返回',
      );
      expect(cash).not.toHaveTextContent('本次扫描已返回');
      expect(within(items).getByText('基金资料核查').closest('div')).toHaveTextContent(
        '近期完成扫描',
      );
      expect(screen.getByLabelText('扫描需要核对')).toHaveTextContent(
        phase === 'disabled' ? 'false' : 'true',
      );
    },
  );
  it('separates default-off stock collection from the active fund check without claiming stock collection success', async () => {
    const body = page();
    setItem(body, 'stock_profiles', {
      state: 'disabled',
      reason_code: 'COMPONENT_DISABLED',
      started_at: null,
      last_scan: null,
      outcome: null,
    });
    component(() => response(body));
    await waitFor(() =>
      expect(screen.getByLabelText('后台扫描汇总')).toHaveTextContent(
        '近期完成14待扫/进行中0待核对0未安排1',
      ),
    );
    const items = expand();
    const stock = within(items).getByText('股票资料核查').closest('div')!;
    expect(stock).toHaveTextContent('组件已停用');
    expect(stock).not.toHaveTextContent('本次扫描已返回');
    expect(within(items).getByText('基金资料核查').closest('div')).toHaveTextContent(
      '近期完成扫描',
    );
  });
  it('defaults to four compact counts and expands all fifteen in place without a health claim', async () => {
    component(() => response(page()));
    const summary = await screen.findByLabelText('后台扫描汇总');
    await waitFor(() => expect(summary).toHaveTextContent('近期完成15待扫/进行中0待核对0未安排0'));
    expect(screen.getByLabelText('扫描需要核对')).toHaveTextContent('false');
    const toggle = screen.getByText('查看全部 15 项扫描与判定依据');
    expect(toggle.closest('details')).not.toHaveAttribute('open');
    expect(
      screen.getAllByText('近期完成扫描', { exact: true })[0].closest('details'),
    ).not.toBeVisible();
    const items = expand();
    expect(items.children).toHaveLength(15);
    expect(within(items).getAllByText('近期完成扫描')).toHaveLength(15);
    expect(screen.getByRole('region', { name: '后台扫描状态' })).toHaveTextContent('阈值 180 秒');
    expect(screen.getByRole('region', { name: '后台扫描状态' })).toHaveTextContent(
      '不代表任务成功、持续在线或整个系统健康',
    );
    expect(screen.getByRole('region', { name: '后台扫描状态' })).toHaveTextContent(
      '共享扫描范围不授予金融操作或来源许可',
    );
  });
  it('keeps completed, in-progress, questionable and unscheduled buckets mutually exclusive', async () => {
    const body = page();
    body.cycle_started_at = '2026-10-13T07:59:00Z';
    setItem(body, 'registered_observation', {
      state: 'running',
      reason_code: 'SCAN_RUNNING',
      last_scan: null,
      outcome: null,
    });
    setItem(body, 'market_research', { outcome: 'dispatch_errors' });
    setItem(body, 'fund_distributions', {
      state: 'disabled',
      reason_code: 'COMPONENT_DISABLED',
      started_at: null,
      last_scan: null,
      outcome: null,
    });
    setItem(body, 'backtest', { state: 'failed', reason_code: 'SCAN_RAISED', outcome: 'raised' });
    setItem(body, 'prediction', {
      state: 'pending',
      reason_code: 'SCAN_PENDING',
      started_at: null,
      last_scan: null,
      outcome: null,
    });
    component(() => response(body));
    await waitFor(() =>
      expect(screen.getByLabelText('后台扫描汇总')).toHaveTextContent(
        '近期完成10待扫/进行中2待核对2未安排1',
      ),
    );
    expect(screen.getByLabelText('扫描需要核对')).toHaveTextContent('true');
    const items = expand();
    expect(within(items).getByText('尚未开始')).toBeVisible();
    expect(within(items).getByText('扫描进行中')).toBeVisible();
    expect(within(items).getByText('扫描已返回 · 部分处理失败')).toBeVisible();
    expect(within(items).getByText(/调用返回，部分发现、登记或调度失败/)).toBeVisible();
    expect(within(items).getByText('扫描异常返回')).toBeVisible();
  });
  it.each(['late', 'missing', 'invalid', 'failed'] as const)(
    'makes %s attention without manufacturing a task incident',
    async (state) => {
      const body = page();
      setItem(body, 'market_collection', {
        state,
        reason_code: SCAN_REASONS[state],
        started_at:
          state === 'late'
            ? '2026-10-13T07:56:58Z'
            : state === 'failed'
              ? '2026-10-13T07:59:00Z'
              : null,
        last_scan:
          state === 'late'
            ? '2026-10-13T07:56:59Z'
            : state === 'failed'
              ? '2026-10-13T07:59:30Z'
              : null,
        outcome: state === 'late' ? 'returned' : state === 'failed' ? 'raised' : null,
      });
      component(() => response(body));
      await waitFor(() => expect(screen.getByLabelText('扫描需要核对')).toHaveTextContent('true'));
      await screen.findByText(/需核对：行情采集/);
      expect(screen.getByLabelText('后台扫描汇总')).toHaveTextContent('待核对1');
    },
  );
  it.each(['real', 'fixture'] as const)(
    'shows research-only %s coverage clearly without calling the financial components offline',
    async (scope) => {
      const { fetch } = component(() => response(page(scope, 'research_only')), scope);
      await waitFor(() =>
        expect(screen.getByLabelText('后台扫描汇总')).toHaveTextContent(
          scope === 'fixture'
            ? '近期完成3待扫/进行中0待核对0未安排12'
            : '近期完成10待扫/进行中0待核对0未安排5',
        ),
      );
      expect(screen.getByText(/本模式未安排金融扫描，不等于金融离线/)).toBeVisible();
      expect(screen.getByLabelText('扫描需要核对')).toHaveTextContent('false');
      const items = expand();
      expect(within(items).getAllByText('研究模式未安排金融扫描')).toHaveLength(5);
      expect(within(items).getAllByText('共享扫描（非私有任务结果）')).toHaveLength(8);
      expect(within(items).queryAllByText('属于真实范围，本次不读取')).toHaveLength(
        scope === 'fixture' ? 7 : 0,
      );
      expect(fetch.mock.calls.every(([url]) => String(url).endsWith(`scope=${scope}`))).toBe(true);
    },
  );
  it('allows actual full-mode fixture heartbeats but never imports the seven real component timestamps', async () => {
    component(() => response(page('fixture')), 'fixture');
    await waitFor(() =>
      expect(screen.getByLabelText('后台扫描汇总')).toHaveTextContent(
        '近期完成8待扫/进行中0待核对0未安排7',
      ),
    );
    const items = expand();
    const rows = Array.from(items.children);
    expect(rows.filter((row) => row.getAttribute('data-state') === 'fresh')).toHaveLength(8);
    rows.forEach((row, index) => {
      if (SCAN_SCOPES[SCAN_COVERAGE[index]] === 'real')
        expect(row.querySelector('time')).toBeNull();
    });
    expect(screen.getByText(/仅读取隔离测试库自身的共享及金融扫描/)).toBeVisible();
  });
  it('does not disguise no recorded profile as a known stopped process', async () => {
    component(() => response(page('real', null)));
    await waitFor(() =>
      expect(screen.getByLabelText('后台扫描汇总')).toHaveTextContent(
        '近期完成0待扫/进行中0待核对15未安排0',
      ),
    );
    expect(screen.getByText(/不据此推断整个系统离线/)).toBeVisible();
    expect(
      screen.getByText(/需核对：行情采集、注册策略观察、行情研究派发，另 12 项/),
    ).toBeVisible();
  });
  it('explains one configuration mismatch without claiming all real toggles were applied', async () => {
    const body = page();
    body.configuration_match = 'mismatch';
    setItem(body, 'market_collection', {
      state: 'invalid',
      reason_code: 'SCAN_CONFIGURATION_MISMATCH',
      started_at: null,
      last_scan: null,
      outcome: null,
    });
    component(() => response(body));
    await waitFor(() =>
      expect(screen.getByRole('status')).toHaveTextContent('当前接口开关不代表后台实际开关状态'),
    );
    const items = expand();
    expect(within(items).getByText('配置不一致')).toBeVisible();
    expect(screen.getByLabelText('扫描需要核对')).toHaveTextContent('true');
  });
  it('keeps old raised records failed, with real start and completion rather than a late success', async () => {
    const body = page();
    body.cycle_started_at = '2026-10-12T07:00:00Z';
    setItem(body, 'market_research', {
      state: 'failed',
      reason_code: 'SCAN_RAISED',
      started_at: '2026-10-12T07:10:00Z',
      last_scan: '2026-10-12T07:11:00Z',
      outcome: 'raised',
    });
    component(() => response(body));
    await waitFor(() => expect(screen.getByLabelText('后台扫描汇总')).toHaveTextContent('待核对1'));
    const items = expand();
    expect(within(items).getByText('扫描异常返回')).toBeVisible();
    expect(items.querySelector('time[datetime="2026-10-12T07:11:00Z"]')).toBeVisible();
    expect(within(items).queryByText('扫描已超时')).not.toBeInTheDocument();
  });
  it('does not silently show a quiet zero when the initial request hangs', async () => {
    component(() => pending().promise);
    expect(screen.getByLabelText('后台扫描汇总')).toHaveTextContent(
      '近期完成—待扫/进行中—待核对—未安排—',
    );
    expect(screen.getByLabelText('扫描需要核对')).toHaveTextContent('true');
    expect(screen.getByRole('status')).toHaveTextContent('正在读取 15 项扫描范围');
    expect(screen.getByRole('button', { name: '其他页面功能' })).toBeEnabled();
  });
  it.each([403, 404, 503])(
    'withdraws all old completed records and times after malformed %s refresh refusal',
    async (status) => {
      let failed = false;
      component(() =>
        failed ? new Response('<private-token><a>secret</a>', { status }) : response(page()),
      );
      await waitFor(() =>
        expect(screen.getByLabelText('后台扫描汇总')).toHaveTextContent('近期完成15'),
      );
      expand();
      failed = true;
      fireEvent.click(screen.getByRole('button', { name: '刷新扫描状态' }));
      await screen.findByRole('status');
      expect(screen.getByLabelText('后台扫描汇总')).toHaveTextContent('近期完成—');
      expect(screen.queryByText('近期完成扫描')).not.toBeInTheDocument();
      expect(document.querySelector('time')).toBeNull();
      expect(screen.queryByText(/private-token/)).not.toBeInTheDocument();
      expect(document.querySelector('a')).toBeNull();
      expect(screen.getByLabelText('扫描需要核对')).toHaveTextContent('true');
    },
  );
  it('rejects a cross-scope response without displaying fixture outcomes as real', async () => {
    component(() => response(page('fixture')));
    await waitFor(() => expect(screen.getByRole('status')).toHaveTextContent('响应未通过核验'));
    expect(screen.getByLabelText('后台扫描汇总')).toHaveTextContent('近期完成—');
    expect(screen.queryByText(/后台记录为完整模式/)).not.toBeInTheDocument();
  });
  it('aborts old scope requests and never resurrects their real timestamps', async () => {
    const previous = pending();
    let signal: AbortSignal | undefined;
    const view = component((url, init) => {
      if (url.searchParams.get('scope') === 'real') {
        signal = init?.signal as AbortSignal;
        return previous.promise;
      }
      return response(page('fixture'));
    });
    await waitFor(() => expect(signal).toBeDefined());
    view.switchScope('fixture');
    expect(signal!.aborted).toBe(true);
    await waitFor(() =>
      expect(screen.getByLabelText('后台扫描汇总')).toHaveTextContent('近期完成8'),
    );
    await act(async () => {
      previous.resolve(response(page()));
    });
    expect(screen.getByLabelText('后台扫描汇总')).toHaveTextContent('近期完成8');
  });
  it('aborts requests on unmount', async () => {
    let signal: AbortSignal | undefined;
    const view = component((_, init) => {
      signal = init?.signal as AbortSignal;
      return pending().promise;
    });
    await waitFor(() => expect(signal).toBeDefined());
    view.unmount();
    expect(signal!.aborted).toBe(true);
  });
  it('revokes returned records at the shortest server deadline while a refresh hangs despite wall-clock reversal', async () => {
    vi.useFakeTimers();
    let now = 0;
    vi.spyOn(performance, 'now').mockImplementation(() => now);
    const body = page();
    body.items[0].started_at = '2026-10-13T07:57:00Z';
    body.items[0].last_scan = '2026-10-13T07:57:30Z';
    body.expires_at = '2026-10-13T08:00:30Z';
    let calls = 0;
    component(() => (++calls === 1 ? response(body) : pending().promise));
    await flush();
    expect(screen.getByLabelText('后台扫描汇总')).toHaveTextContent('近期完成15');
    fireEvent.click(screen.getByRole('button', { name: '刷新扫描状态' }));
    now = 30000;
    vi.setSystemTime(new Date('2000-01-01T00:00:00Z'));
    await act(async () => {
      await vi.advanceTimersByTimeAsync(30000);
    });
    expect(screen.getByLabelText('后台扫描汇总')).toHaveTextContent('近期完成—');
    expect(screen.getByRole('status')).toHaveTextContent('读取已过期');
    expect(screen.getByLabelText('扫描需要核对')).toHaveTextContent('true');
  });
  it('cannot retain completion when deadline passes between cached render and subscription without warnings', async () => {
    const errors = vi.spyOn(console, 'error'),
      warnings = vi.spyOn(console, 'warn');
    vi.useFakeTimers();
    const times = [0, 0.5, 2];
    let call = 0;
    vi.spyOn(performance, 'now').mockImplementation(
      () => times[Math.min(call++, times.length - 1)],
    );
    const body = page();
    body.items[0].started_at = '2026-10-13T07:57:00Z';
    body.items[0].last_scan = '2026-10-13T07:57:00.001Z';
    body.expires_at = '2026-10-13T08:00:00.001Z';
    component(() => response(body));
    await flush();
    await flush();
    expect(screen.getByLabelText('后台扫描汇总')).toHaveTextContent('近期完成—');
    expect(screen.getByRole('status')).toHaveTextContent('读取已过期');
    expect(call).toBeGreaterThanOrEqual(3);
    expect(errors).not.toHaveBeenCalled();
    expect(warnings).not.toHaveBeenCalled();
  });
  it('never shows current completion when the response consumed its whole lifetime', async () => {
    vi.useFakeTimers();
    let now = 0;
    vi.spyOn(performance, 'now').mockImplementation(() => now);
    component(() => {
      now = 61000;
      return response(page());
    });
    await flush();
    expect(screen.getByLabelText('后台扫描汇总')).toHaveTextContent('近期完成—');
    expect(screen.getByRole('status')).toHaveTextContent('读取已过期');
  });
  it('refreshes every 60 seconds and upon focus with independent no-store GET only', async () => {
    vi.useFakeTimers();
    const { fetch } = component(() => response(page()));
    await flush();
    expect(fetch).toHaveBeenCalledTimes(1);
    await act(async () => {
      focusManager.setFocused(false);
      focusManager.setFocused(true);
      await vi.advanceTimersByTimeAsync(1);
    });
    expect(fetch).toHaveBeenCalledTimes(2);
    await act(async () => {
      await vi.advanceTimersByTimeAsync(60000);
    });
    expect(fetch).toHaveBeenCalledTimes(3);
    expect(
      fetch.mock.calls.every(
        ([, init]) =>
          init?.method === 'GET' && init.cache === 'no-store' && init.body === undefined,
      ),
    ).toBe(true);
  });
});
