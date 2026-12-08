import { QueryClient, QueryClientProvider, focusManager } from '@tanstack/react-query';
import { act, cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import type { AlertScope } from './alerts-api';
import { IncidentMonitorStatus } from './IncidentMonitorStatus';
import { monitorLabels, monitorTopLabel } from './incident-monitor-labels';
import {
  IncidentMonitorApiError,
  getIncidentMonitor,
  MONITOR_STATES,
  type IncidentMonitorStatus as Status,
} from './incident-monitor-api';
import { monitorFixture } from './incident-monitor.test-support';
import { useIncidentMonitor, withdrawMonitorReads } from './use-incident-monitor';

const CHECKED = '2026-10-16T08:00:00Z',
  originalFetch = globalThis.fetch;
const clients: QueryClient[] = [];
const response = (value: Status) => new Response(JSON.stringify(value));
function pending() {
  let resolve!: (value: Response) => void;
  const promise = new Promise<Response>((accept) => {
    resolve = accept;
  });
  return { resolve, promise };
}
function Probe({ scope }: { scope: AlertScope }) {
  const status = useIncidentMonitor(scope);
  return (
    <>
      <span aria-label="监测顶栏说明">{monitorTopLabel(status)}</span>
      <span aria-label="监测需核对">{String(status.attention)}</span>
      <IncidentMonitorStatus status={status} />
      <button>其他页面功能</button>
    </>
  );
}
function component(
  handler: (url: URL, init?: RequestInit) => Response | Promise<Response>,
  scope: AlertScope = 'fixture',
) {
  const fetch = vi.fn((input: RequestInfo | URL, init?: RequestInit) =>
    Promise.resolve(handler(new URL(String(input), 'http://localhost'), init)),
  );
  vi.stubGlobal('fetch', fetch);
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  clients.push(client);
  const tree = (value: AlertScope) => (
    <QueryClientProvider client={client}>
      <Probe key={value} scope={value} />
    </QueryClientProvider>
  );
  const view = render(tree(scope));
  return { ...view, client, fetch, switchScope: (value: AlertScope) => view.rerender(tree(value)) };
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
describe('serving API sampling stays separate from history, Worker scans and task counts', () => {
  it.each([
    ['recorded', 'sampled', 'no_pending', false],
    ['delivery_pending', 'sampled', 'pending', true],
    ['source_unavailable', 'unavailable', 'no_pending', true],
    ['source_unavailable', 'unavailable', 'pending', true],
  ] as const)(
    'shows both %s axes (%s, %s) before expanding any evidence',
    async (state, source, delivery, attention) => {
      const value = monitorFixture('fixture', CHECKED, state);
      value.last_commit!.source_outcome = source;
      value.last_commit!.delivery_outcome = delivery;
      component(() => response(value));
      await screen.findByText(monitorLabels[state], { exact: true });
      const axes = screen.getByLabelText('本轮监测两项结论');
      expect(axes.closest('details')).toBeNull();
      expect(
        within(axes).getByText(
          delivery === 'pending' ? '本轮仍有待收取事件' : '本轮可见已提交事件无待收取',
        ),
      ).toBeVisible();
      expect(
        within(axes).getByText(
          source === 'sampled' ? '本轮其他来源读取完成' : '本轮其他来源读取失败',
        ),
      ).toBeVisible();
      expect(screen.getByLabelText('监测需核对')).toHaveTextContent(String(attention));
      expect(screen.getByText('本 API 不透明标识')).not.toBeVisible();
      expect(screen.getByText(/不涵盖未提交事务、未来提交或完整历史/)).toBeVisible();
      if (source === 'sampled') expect(axes).not.toHaveTextContent('读取失败');
    },
  );
  it.each(['busy', 'failed', 'late', 'stopping', 'stopped'] as const)(
    'does not turn an earlier successful cycle into current dual-axis conclusions during %s',
    async (state) => {
      const value = monitorFixture('fixture', CHECKED, 'failed');
      value.state = state;
      if (state === 'busy') value.attempt!.outcome = 'busy';
      value.last_commit = {
        cycle: 1,
        source_checked_at: '2026-10-16T07:58:30Z',
        confirmed_at: '2026-10-16T07:59:00Z',
        source_outcome: 'sampled',
        delivery_outcome: 'no_pending',
      };
      component(() => response(value));
      await screen.findByText(monitorLabels[state], { exact: true });
      const axes = screen.getByLabelText('本轮监测两项结论');
      expect(within(axes).getAllByText('本次尚无有效确认依据')).toHaveLength(2);
      expect(axes).not.toHaveTextContent('无待收取');
      expect(axes).not.toHaveTextContent('读取完成');
    },
  );
  it.each(['legacy-contract', 'delivery-array', 'source-array'] as const)(
    'withdraws both pending delivery and failed sampling together on malformed %s',
    async (malformed) => {
      let rejected = false;
      const value = monitorFixture('fixture', CHECKED, 'source_unavailable');
      value.last_commit!.delivery_outcome = 'pending';
      const invalid = structuredClone(value);
      if (malformed === 'legacy-contract')
        Object.assign(invalid, { contract: 'platform-incident-monitor/v1' });
      else
        Object.assign(
          invalid.last_commit!,
          malformed === 'delivery-array'
            ? { delivery_outcome: ['pending'] }
            : { source_outcome: ['unavailable'] },
        );
      component(() => (rejected ? new Response(JSON.stringify(invalid)) : response(value)));
      await screen.findByText('本轮仍有待收取事件');
      expect(screen.getByText('本轮其他来源读取失败')).toBeVisible();
      rejected = true;
      fireEvent.click(screen.getByRole('button', { name: '刷新监测状态' }));
      await screen.findByRole('status');
      expect(screen.queryByText('本轮仍有待收取事件')).toBeNull();
      expect(screen.queryByText('本轮其他来源读取失败')).toBeNull();
      expect(screen.queryByText('本轮可见已提交事件无待收取')).toBeNull();
      expect(
        within(screen.getByLabelText('本轮监测两项结论')).getAllByText('本次尚无有效确认依据'),
      ).toHaveLength(2);
    },
  );
  it.each(MONITOR_STATES)('shows %s locally with no whole-system claim', async (state) => {
    component(() => response(monitorFixture('fixture', CHECKED, state)));
    const panel = screen.getByRole('region', { name: '本 API 异常监测' });
    expect(await within(panel).findByText(monitorLabels[state], { exact: true })).toBeVisible();
    expect(within(panel).getByText(/不是跨实例监控，也不属于 Worker 扫描组件/)).toBeVisible();
    const toggle = within(panel).getByText('查看本 API 监测依据');
    expect(toggle.closest('details')).not.toHaveAttribute('open');
    fireEvent.click(toggle);
    expect(within(panel).getByText('本 API 不透明标识')).toBeVisible();
    expect(within(panel).getByText(/history_complete=false/)).toBeVisible();
    expect(screen.getByRole('button', { name: '其他页面功能' })).toBeEnabled();
  });
  it('does not equate disabled with no historical observations or other instances disabled', async () => {
    component(() => response(monitorFixture('fixture', CHECKED)));
    expect(
      await screen.findByText(/仅表示当前提供页面的 API 没有启用异常监测；其他实例未知/),
    ).toBeVisible();
    expect(screen.getByLabelText('监测顶栏说明')).toHaveTextContent('监测未启用');
    expect(screen.getByLabelText('监测需核对')).toHaveTextContent('false');
    expect(screen.queryByLabelText('最近监测调用')).toBeNull();
  });
  it.each(['queued', 'running', 'failed'] as const)(
    'keeps the latest %s call time visible without opening evidence or implying success',
    async (state) => {
      const value = monitorFixture('fixture', CHECKED, state);
      component(() => response(value));
      const recent = await screen.findByLabelText('最近监测调用');
      expect(recent).toBeVisible();
      expect(recent).toHaveTextContent('最近调用 · 第 2 次');
      expect(recent).toHaveTextContent('北京时间');
      expect(recent.querySelector('time')).toHaveAttribute(
        'dateTime',
        value.attempt!.finished_at ?? value.attempt!.started_at ?? value.attempt!.queued_at,
      );
      expect(recent.closest('details')).toBeNull();
      expect(recent).not.toHaveTextContent(/成功|已提交/);
    },
  );
  it('distinguishes a confirmed platform submission from source availability and keeps past commit separate', async () => {
    const value = monitorFixture('fixture', CHECKED, 'source_unavailable');
    component(() => response(value));
    expect(await screen.findByText(/本轮其他来源读取失败/)).toBeVisible();
    fireEvent.click(screen.getByText('查看本 API 监测依据'));
    expect(screen.getByText('该次来源读取失败；不是恢复')).toBeVisible();
    expect(screen.queryByText('该次来源读取完成；不是来源全正常')).toBeNull();
  });
  it('retains the original running outcome when the current state is late', async () => {
    component(() => response(monitorFixture('fixture', CHECKED, 'late')));
    await screen.findByText('本 API 监测状态已超期', { exact: true });
    fireEvent.click(screen.getByText('查看本 API 监测依据'));
    expect(screen.getByText('第 2 次 · 正在监测')).toBeVisible();
    expect(screen.getByText('尚未返回，不编造完成时点')).toBeVisible();
  });
  it('does not call failed a rollback or borrow an old commit as current success', async () => {
    const value = monitorFixture('fixture', CHECKED, 'failed');
    value.last_commit = {
      cycle: 1,
      source_checked_at: '2026-10-16T07:58:30Z',
      confirmed_at: '2026-10-16T07:59:00Z',
      source_outcome: 'sampled',
      delivery_outcome: 'no_pending',
    };
    component(() => response(value));
    expect(await screen.findByText(/不能判断是否已提交；旧提交不作本次成功依据/)).toBeVisible();
    expect(screen.getByText(/不据此宣称事务已回滚/)).toBeVisible();
  });
  it.each([200, 503])(
    'cancels the other actual pending query on 403 and ignores its late %s result',
    async (lateStatus) => {
      const current = pending(),
        other = pending();
      const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
      clients.push(client);
      let calls = 0,
        currentSignal: AbortSignal | undefined,
        otherSignal: AbortSignal | undefined;
      vi.stubGlobal(
        'fetch',
        vi.fn(() => (++calls === 1 ? current.promise : other.promise)),
      );
      const currentKey = ['service', 'incident-monitor', 'fixture'] as const;
      const otherKey = [...currentKey, 'pending-other'] as const;
      const currentRead = client
        .fetchQuery({
          queryKey: currentKey,
          queryFn: async ({ signal, queryKey }) => {
            currentSignal = signal;
            try {
              return await getIncidentMonitor('fixture', signal);
            } catch (error) {
              if (!signal.aborted)
                withdrawMonitorReads(client, 'fixture', error, { currentQueryKey: queryKey });
              throw error;
            }
          },
        })
        .catch((error) => error);
      const otherRead = client
        .fetchQuery({
          queryKey: otherKey,
          queryFn: ({ signal }) => {
            otherSignal = signal;
            return getIncidentMonitor('fixture', signal);
          },
        })
        .catch((error) => error);
      await waitFor(() => expect(otherSignal).toBeDefined());
      current.resolve(new Response('<html>PRIVATE</html>', { status: 403 }));
      await currentRead;
      expect(currentSignal!.aborted).toBe(false);
      expect(otherSignal!.aborted).toBe(true);
      other.resolve(
        lateStatus === 200
          ? response(monitorFixture('fixture', CHECKED, 'recorded'))
          : new Response('PRIVATE_DRIVER', { status: 503 }),
      );
      await otherRead;
      expect(client.getQueryData(currentKey)).toBeUndefined();
      expect(client.getQueryData(otherKey)).toBeUndefined();
      expect(client.getQueryState(otherKey)?.error).toMatchObject({ status: 403 });
    },
  );
  it('initial hanging GET remains unverified instead of a quiet healthy zero', () => {
    component(() => pending().promise);
    expect(screen.getByLabelText('监测顶栏说明')).toHaveTextContent('监测读取中');
    expect(screen.getByLabelText('监测需核对')).toHaveTextContent('true');
    expect(screen.getByRole('status')).toHaveTextContent('不能用空历史判断监测已开启');
  });
  it.each([403, 404, 503, 'invalid200'] as const)(
    'withdraws old positive state and opaque context after %s',
    async (failure) => {
      let phase = false;
      component(() =>
        phase
          ? failure === 'invalid200'
            ? new Response('{"private":"PRIVATE"}')
            : new Response('<html>PRIVATE</html>', { status: failure })
          : response(monitorFixture('fixture', CHECKED, 'recorded')),
      );
      await screen.findByText('本轮监测已确认', { exact: true });
      fireEvent.click(screen.getByText('查看本 API 监测依据'));
      expect(screen.getByText('f'.repeat(64))).toBeVisible();
      phase = true;
      fireEvent.click(screen.getByRole('button', { name: '刷新监测状态' }));
      await screen.findByRole('status');
      expect(screen.queryByText('本轮监测已确认', { exact: true })).toBeNull();
      expect(screen.queryByText('f'.repeat(64))).toBeNull();
      expect(document.querySelector('time')).toBeNull();
      expect(screen.queryByText('PRIVATE')).toBeNull();
      expect(screen.getByLabelText('监测需核对')).toHaveTextContent('true');
    },
  );
  it('a 503 after authority withdrawal cannot resurrect cached recorded evidence', async () => {
    let phase = 0;
    component(() =>
      ++phase === 1
        ? response(monitorFixture('fixture', CHECKED, 'recorded'))
        : new Response(null, { status: phase === 2 ? 403 : 503 }),
    );
    await screen.findByText('本轮监测已确认', { exact: true });
    fireEvent.click(screen.getByRole('button', { name: '刷新监测状态' }));
    await screen.findByRole('status');
    fireEvent.click(screen.getByRole('button', { name: '刷新监测状态' }));
    await waitFor(() => expect(screen.getByRole('status')).toHaveTextContent('暂时无法核对'));
    expect(screen.queryByText('本轮监测已确认', { exact: true })).toBeNull();
  });
  it('scope switch aborts old request and an old refusal does not revoke the new context', async () => {
    const old = pending();
    let signal: AbortSignal | undefined;
    const view = component((url, init) => {
      if (url.searchParams.get('scope') === 'fixture') {
        signal = init?.signal as AbortSignal;
        return old.promise;
      }
      return response({
        ...monitorFixture('real', CHECKED, 'recorded'),
        observer_context: 'a'.repeat(64),
      });
    });
    await waitFor(() => expect(signal).toBeDefined());
    view.switchScope('real');
    expect(signal!.aborted).toBe(true);
    await screen.findByText('本轮监测已确认', { exact: true });
    await act(async () => old.resolve(new Response('<html>PRIVATE</html>', { status: 403 })));
    fireEvent.click(screen.getByText('查看本 API 监测依据'));
    expect(screen.getByText('a'.repeat(64))).toBeVisible();
    expect(screen.queryByRole('status')).toBeNull();
  });
  it('cancels GET on unmount', async () => {
    let signal: AbortSignal | undefined;
    const view = component((_, init) => {
      signal = init?.signal as AbortSignal;
      return pending().promise;
    });
    await waitFor(() => expect(signal).toBeDefined());
    view.unmount();
    expect(signal!.aborted).toBe(true);
  });
  it('expires while a refetch hangs, unaffected by wall-clock reversal', async () => {
    vi.useFakeTimers();
    let now = 0,
      calls = 0;
    vi.spyOn(performance, 'now').mockImplementation(() => now);
    const value = monitorFixture('fixture', CHECKED, 'recorded');
    value.valid_until = '2026-10-16T08:00:30Z';
    component(() => (++calls === 1 ? response(value) : pending().promise));
    await flush();
    expect(screen.getByLabelText('监测顶栏说明')).toHaveTextContent('本轮已确认');
    fireEvent.click(screen.getByRole('button', { name: '刷新监测状态' }));
    now = 30000;
    vi.setSystemTime(new Date('2000-01-01T00:00:00Z'));
    await act(async () => {
      await vi.advanceTimersByTimeAsync(30000);
    });
    expect(screen.getByRole('status')).toHaveTextContent('监测读取已过期');
    expect(screen.queryByText('本轮监测已确认', { exact: true })).toBeNull();
  });
  it('cannot preserve positive state when expiration crosses render and subscription', async () => {
    vi.useFakeTimers();
    const values = [0, 0.5, 2];
    let calls = 0;
    vi.spyOn(performance, 'now').mockImplementation(
      () => values[Math.min(calls++, values.length - 1)],
    );
    const value = monitorFixture('fixture', CHECKED, 'recorded');
    value.valid_until = '2026-10-16T08:00:00.001Z';
    component(() => response(value));
    await flush();
    await flush();
    expect(screen.getByRole('status')).toHaveTextContent('监测读取已过期');
    expect(screen.queryByText('本轮监测已确认', { exact: true })).toBeNull();
  });
  it('rejects a response whose entire validity elapsed in transit', async () => {
    vi.useFakeTimers();
    let now = 0;
    vi.spyOn(performance, 'now').mockImplementation(() => now);
    component(() => {
      now = 61000;
      return response(monitorFixture('fixture', CHECKED, 'recorded'));
    });
    await flush();
    expect(screen.getByRole('status')).toHaveTextContent('监测读取已过期');
  });
  it('polls every 60 seconds and focus without touching historical or task query namespaces', async () => {
    vi.useFakeTimers();
    const view = component(() => response(monitorFixture('fixture', CHECKED)));
    await flush();
    expect(view.fetch).toHaveBeenCalledTimes(1);
    view.client.setQueryData(['service', 'incident-history', 'fixture', 'all'], {
      privateHistory: 1,
    });
    view.client.setQueryData(['service', 'system-alerts', 'summary', 'fixture'], { count: 8 });
    await act(async () => {
      focusManager.setFocused(false);
      focusManager.setFocused(true);
      await vi.advanceTimersByTimeAsync(1);
    });
    expect(view.fetch).toHaveBeenCalledTimes(2);
    await act(async () => {
      await vi.advanceTimersByTimeAsync(60000);
    });
    expect(view.fetch).toHaveBeenCalledTimes(3);
    withdrawMonitorReads(
      view.client,
      'fixture',
      new IncidentMonitorApiError('MONITOR_UNAVAILABLE', 403),
    );
    expect(view.client.getQueryData(['service', 'incident-history', 'fixture', 'all'])).toEqual({
      privateHistory: 1,
    });
    expect(view.client.getQueryData(['service', 'system-alerts', 'summary', 'fixture'])).toEqual({
      count: 8,
    });
    expect(
      view.fetch.mock.calls.every(
        ([url, init]) =>
          String(url).includes('/system/incident-monitor?scope=fixture') &&
          init?.method === 'GET' &&
          init.cache === 'no-store' &&
          init.body === undefined,
      ),
    ).toBe(true);
  });
});
