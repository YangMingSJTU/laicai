import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { act, cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { SystemAlerts } from './SystemAlerts';
import { testAttention } from './alerts.test-support';
import { ALERT_COVERAGE, type AlertsPage, type AlertScope, type SystemAlert } from './alerts-api';
import { CHECKED, deferred, json, page as incidentPage, task } from './incident-api.test-support';

// These independent operational readers have their own full suites. Only the
// original alerts queries and real fixed-history reader are exercised here.
vi.mock('./use-scan-status', () => ({
  useScanStatus: () => ({ attention: false, pending: false }),
}));
vi.mock('./ScanStatus', () => ({ ScanStatus: () => null }));
vi.mock('./use-incident-monitor', () => ({
  useIncidentMonitor: () => ({ attention: false, pending: false, response: undefined }),
}));
vi.mock('./IncidentMonitorStatus', () => ({ IncidentMonitorStatus: () => null }));

const NEXT = '2026-10-16T08:01:00.000100Z';
const originalFetch = globalThis.fetch;
const clients: QueryClient[] = [];

function alertPage(items: SystemAlert[] = [], overrides: Partial<AlertsPage> = {}): AlertsPage {
  return {
    scope: 'fixture',
    checked_at: CHECKED,
    coverage: [...ALERT_COVERAGE],
    counts: {
      active: items.filter((item) => item.state === 'active').length,
      waiting: items.filter((item) => item.state === 'waiting').length,
      recovered: items.filter((item) => item.state === 'recovered').length,
      closed: items.filter((item) => item.state === 'closed').length,
    },
    attention: testAttention(items, overrides.counts),
    filtered_count: items.length,
    items,
    next_cursor: null,
    ...overrides,
  };
}

type Reply = (url: URL) => Response | Promise<Response>;
function component(reply: Reply) {
  const fetch = vi.fn((input: RequestInfo | URL) => {
    const url = new URL(String(input), 'http://localhost');
    if (url.pathname === '/api/v1/system/incidents') return Promise.resolve(json(incidentPage([])));
    if (url.pathname !== '/api/v1/system/alerts') throw new Error('unexpected request');
    return Promise.resolve(reply(url)).then((response) => response.clone());
  });
  vi.stubGlobal('fetch', fetch);
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  clients.push(client);
  const tree = (scope: AlertScope) => (
    <QueryClientProvider client={client}>
      <SystemAlerts scope={scope} />
      <div id="system-alerts-host" />
    </QueryClientProvider>
  );
  const view = render(tree('fixture'));
  return {
    ...view,
    client,
    fetch,
    switchScope: (scope: AlertScope) => view.rerender(tree(scope)),
    refetchSummary: () =>
      client.refetchQueries({
        queryKey: ['service', 'system-alerts', 'summary', 'fixture'],
        exact: true,
      }),
    alertCalls: () => fetch.mock.calls.filter(([url]) => String(url).includes('/system/alerts')),
  };
}

async function open() {
  fireEvent.click(await screen.findByRole('button', { name: /运行提醒/ }));
  return screen.findByRole('region', { name: '后台任务提醒' });
}
function current() {
  return screen.getByRole('status', { name: '最近当前关注核对' });
}
afterEach(() => {
  cleanup();
  clients.splice(0).forEach((client) => client.clear());
  vi.stubGlobal('fetch', originalFetch);
  vi.restoreAllMocks();
  vi.useRealTimers();
});

describe('current attention beside a fixed reminder read', () => {
  it('reuses the original summary response and labels the independent fixed cutoff', async () => {
    const waiting: SystemAlert = {
      ...task(1),
      kind: 'account_valuation',
      state: 'waiting',
      severity: 'info',
      reason_code: 'ACCOUNT_JOB_WAITING_INPUT',
      source_status: 'blocked',
      attempt: null,
      account_job: {
        account_id: task().object_id,
        account_role: 'strategy',
        currency: 'CNY',
        current_revision: 2,
        last_seen_revision: 2,
        next_check_at: '2026-10-16T08:15:00Z',
      },
    };
    const view = component(() => json(alertPage([task(), waiting])));
    const region = await open();
    expect(await within(region).findByText(/最近核对的当前关注 2/)).toBeVisible();
    expect(current().querySelector('time')).toHaveAttribute('datetime', CHECKED);
    expect(current()).toHaveAttribute('data-state', 'verified');
    expect(within(region).getByText(/以下固定读取截至/)).toBeVisible();
    expect(view.alertCalls()).toHaveLength(2); // Original header + original list; no new reader.
  });

  it('polls only the existing summary every60s without replacing the open fixed list', async () => {
    vi.useFakeTimers();
    let latest = alertPage([task()]);
    const view = component(() => json(latest));
    await act(async () => {
      await vi.advanceTimersByTimeAsync(1);
    });
    fireEvent.click(screen.getByRole('button', { name: /运行提醒/ }));
    await act(async () => {
      await vi.advanceTimersByTimeAsync(1);
    });
    expect(current()).toHaveTextContent('最近核对的当前关注 1');
    const region = screen.getByRole('region', { name: '后台任务提醒' });
    const record = within(region).getByRole('heading', { name: task().message });
    latest = alertPage([], { checked_at: NEXT });
    await act(async () => {
      await vi.advanceTimersByTimeAsync(60_000);
    });
    expect(current()).toHaveTextContent('最近核对的当前关注 0');
    expect(current().querySelector('time')).toHaveAttribute('datetime', NEXT);
    expect(within(region).getByRole('heading', { name: task().message })).toBe(record);
    expect(
      within(region)
        .getByText(/以下固定读取截至/)
        .querySelector('time'),
    ).toHaveAttribute('datetime', CHECKED);
    expect(view.alertCalls()).toHaveLength(3);
    expect(region.querySelector('.sys-alert-record[data-state="recovered"]')).toBeNull();
  });

  it('preserves appended pages, filters, disclosure, focus and fixed history while the summary changes', async () => {
    const items = Array.from({ length: 21 }, (_, index) => ({
      ...task(index),
      message: `固定任务 ${index}`,
    }));
    const counts = { active: 21, recovered: 0, closed: 0, waiting: 0 };
    const first = alertPage(items.slice(0, 20), {
      counts,
      filtered_count: 21,
      next_cursor: 'cGFnZS0y',
    });
    let latest = first;
    const view = component((url) =>
      json(
        url.searchParams.has('cursor')
          ? alertPage(items.slice(20), { counts, filtered_count: 21 })
          : latest,
      ),
    );
    const region = await open();
    fireEvent.click(within(region).getByRole('button', { name: '全部记录' }));
    fireEvent.click(await within(region).findByRole('button', { name: '再加载 20 条提醒' }));
    await within(region).findByText('已显示 21 / 21 条 · 固定读取上下文');
    const disclosure = within(region).getAllByText('查看任务依据')[0].closest('details')!;
    fireEvent.click(disclosure.querySelector('summary')!);
    const history = within(region).getByRole('button', { name: '异常记录与知悉' });
    fireEvent.click(history);
    await within(region).findByText(/本次固定读取没有未知悉记录。/);
    history.focus();
    const calls = view.fetch.mock.calls.length;
    const scroll = vi.spyOn(window, 'scrollTo');
    scroll.mockClear();
    latest = alertPage([], { checked_at: NEXT });
    await act(async () => {
      await view.refetchSummary();
    });
    await waitFor(() => expect(current()).toHaveTextContent('最近核对的当前关注 0'));
    expect(disclosure).toHaveAttribute('open');
    expect(history).toHaveAttribute('aria-expanded', 'true');
    expect(history).toHaveFocus();
    expect(within(region).getByRole('button', { name: '全部记录', pressed: true })).toBeVisible();
    expect(within(region).getByText('已显示 21 / 21 条 · 固定读取上下文')).toBeVisible();
    expect(view.fetch.mock.calls.length).toBe(calls + 1);
    expect(scroll).not.toHaveBeenCalled();
  });

  it('reads a same-task recovery only after explicit list refresh, not a lower current total', async () => {
    const original = task();
    const recovered: SystemAlert = {
      ...original,
      state: 'recovered',
      source_status: 'succeeded',
      recovery: {
        occurred_at: '2026-10-16T08:00:30Z',
        attempt: 2,
        message: '同一任务的后续成功依据',
      },
    };
    let latest = alertPage([original]);
    const view = component((url) =>
      json(
        latest.items[0]?.state === 'recovered' && url.searchParams.get('status') !== 'all'
          ? alertPage([], { checked_at: NEXT, counts: latest.counts })
          : latest,
      ),
    );
    const region = await open();
    fireEvent.click(within(region).getByRole('button', { name: '全部记录' }));
    const oldRecord = (
      await within(region).findByRole('heading', { name: original.message })
    ).closest('li')!;
    latest = alertPage([recovered], { checked_at: NEXT });
    await act(async () => {
      await view.refetchSummary();
    });
    await waitFor(() => expect(current()).toHaveTextContent('最近核对的当前关注 0'));
    expect(oldRecord).toHaveAttribute('data-state', 'active');
    expect(within(region).queryByText(recovered.recovery!.message)).not.toBeInTheDocument();
    fireEvent.click(within(region).getByRole('button', { name: '刷新提醒列表' }));
    await waitFor(() => expect(oldRecord).toHaveAttribute('data-state', 'recovered'));
    fireEvent.click(within(oldRecord).getByText('查看任务依据与恢复记录'));
    expect(within(oldRecord).getByText(recovered.recovery!.message)).toBeVisible();
    expect(within(oldRecord).getByText(original.object_id)).toBeVisible();
    expect(
      within(region)
        .getByText(/以下固定读取截至/)
        .querySelector('time'),
    ).toHaveAttribute('datetime', NEXT);
    expect(within(region).getByRole('button', { name: '全部记录', pressed: true })).toBeVisible();
  });

  it('marks a retained count as the previous check while its original summary read is pending', async () => {
    let reply: Response | Promise<Response> = json(alertPage([task()]));
    const view = component(() => reply);
    await open();
    expect(await screen.findByText(/最近核对的当前关注 1/)).toBeVisible();
    const request = deferred<Response>();
    reply = request.promise;
    let pending!: Promise<void>;
    act(() => {
      pending = view.refetchSummary();
    });
    await waitFor(() => expect(current()).toHaveAttribute('data-state', 'checking'));
    expect(current()).toHaveTextContent('正在核对');
    expect(current()).toHaveTextContent('上次核对的当前关注 1');
    expect(current().querySelector('time')).toHaveAttribute('datetime', CHECKED);
    await act(async () => {
      request.resolve(json(alertPage([], { checked_at: NEXT })));
      await pending;
    });
    await waitFor(() => expect(current()).toHaveTextContent('最近核对的当前关注 0'));
  });

  it('labels an ordinary503 retained value unconfirmed without changing the fixed read', async () => {
    let reply = json(alertPage([task()]));
    const view = component(() => reply);
    const region = await open();
    await within(region).findByRole('heading', { name: task().message });
    reply = json({ detail: { code: 'ALERTS_UNAVAILABLE', message: 'private-original' } }, 503);
    await act(async () => {
      await view.refetchSummary();
    });
    await waitFor(() => expect(current()).toHaveAttribute('data-state', 'unconfirmed'));
    expect(current()).toHaveTextContent('上次核对的当前关注 1');
    expect(current()).toHaveTextContent('本次未确认');
    expect(current().querySelector('time')).toHaveAttribute('datetime', CHECKED);
    expect(within(region).getByRole('heading', { name: task().message })).toBeVisible();
    expect(screen.queryByText('private-original')).not.toBeInTheDocument();
  });

  it.each([403, 404, 'invalid'] as const)(
    'clears the matching current count after %s rather than claiming zero',
    async (failure) => {
      let reply = json(alertPage([task()]));
      const view = component(() => reply);
      await open();
      expect(await screen.findByText(/最近核对的当前关注 1/)).toBeVisible();
      reply =
        failure === 'invalid'
          ? json({ ...alertPage(), extra: true })
          : json({ detail: { code: 'ALERTS_UNAVAILABLE', message: 'private-original' } }, failure);
      await act(async () => {
        await view.refetchSummary();
      });
      await waitFor(() => expect(current()).toHaveAttribute('data-state', 'unknown'));
      expect(current()).toHaveTextContent('当前关注尚未核验');
      expect(current()).not.toHaveTextContent(/当前关注 [01]/);
      expect(current().querySelector('time')).toBeNull();
      expect(screen.queryByRole('heading', { name: task().message })).not.toBeInTheDocument();
    },
  );

  it('keeps an initial503 unknown and does not carry another scope count into a new reader', async () => {
    const request = deferred<Response>();
    const view = component((url) =>
      url.searchParams.get('scope') === 'real'
        ? request.promise
        : json({ detail: { code: 'ALERTS_UNAVAILABLE' } }, 503),
    );
    await open();
    await waitFor(() => expect(current()).toHaveTextContent('当前关注尚未核验'));
    expect(current()).not.toHaveTextContent('当前关注 0');
    view.switchScope('real');
    fireEvent.click(await screen.findByRole('button', { name: /运行提醒/ }));
    expect(current()).toHaveTextContent('正在核对当前关注');
    expect(current().querySelector('time')).toBeNull();
    await act(async () => {
      request.resolve(json(alertPage([], { scope: 'real', checked_at: NEXT })));
    });
    await waitFor(() => expect(current()).toHaveTextContent('最近核对的当前关注 0'));
  });
});
