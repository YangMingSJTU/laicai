import { StrictMode } from 'react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { act, cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, beforeAll, describe, expect, it, vi } from 'vitest';
import { IncidentHistory } from './IncidentHistory';
import type { AlertScope } from './alerts-api';
import {
  acknowledged,
  deferred,
  firstPage,
  hashId,
  incident,
  json,
  lastPage,
  page,
  receipt,
} from './incident-api.test-support';

const originalFetch = globalThis.fetch;
const clients: QueryClient[] = [];
beforeAll(async () => {
  // These cases test real HTTP/state contracts, not Vite's first module
  // transform. Keep the unchanged UI waits independent from that preparation;
  // IncidentHistoryLoading.test.tsx separately controls the lazy boundary.
  await import('./IncidentHistoryContent');
});
afterEach(() => {
  cleanup();
  clients.splice(0).forEach((client) => client.clear());
  vi.stubGlobal('fetch', originalFetch);
  vi.restoreAllMocks();
});
function setup(
  handler: (url: URL, init: RequestInit) => Response | Promise<Response>,
  strict = false,
  gcTime = 0,
) {
  const fetch = vi.fn((input: RequestInfo | URL, init: RequestInit = {}) =>
    handler(new URL(String(input), 'http://localhost'), init),
  );
  vi.stubGlobal('fetch', fetch);
  const client = new QueryClient({ defaultOptions: { queries: { retry: false, gcTime } } });
  clients.push(client);
  const content = (scope: AlertScope) => (
    <QueryClientProvider client={client}>
      {strict ? (
        <StrictMode>
          <IncidentHistory scope={scope} />
        </StrictMode>
      ) : (
        <IncidentHistory scope={scope} />
      )}
    </QueryClientProvider>
  );
  const view = render(content('fixture'));
  return { fetch, ...view, switchScope: (scope: AlertScope) => view.rerender(content(scope)) };
}
async function open() {
  fireEvent.click(screen.getByRole('button', { name: '异常记录与知悉' }));
  await screen.findByText(/已显示 \d+ \/ \d+ 条 · 后续变化请刷新/);
  return screen.getByRole('region', { name: '异常记录与知悉' });
}
describe('independent inline incident history', () => {
  it('names the independent cash-source scan in Chinese without claiming collection success', async () => {
    const row = incident();
    row.binding = {
      source_scope: 'real',
      source_type: 'scan',
      source_key: 'fund_cash_sources',
      source_id: '1e1a3d60f428260843402e6e9e17cc9e8f13dcfcd60b3d4565c04df43ba511eb',
      instrument_id: null,
    };
    row.source_occurred_at = '2026-10-16T07:01:00Z';
    row.snapshot = {
      task: null,
      monitor: null,
      scan: {
        record_fingerprint: hashId(7000),
        worker_mode: 'full',
        configuration_match: 'matched',
        cycle_started_at: '2026-10-16T07:00:00Z',
        item: {
          key: 'fund_cash_sources',
          execution_scope: 'real',
          state: 'late',
          started_at: '2026-10-16T07:00:00Z',
          last_scan: '2026-10-16T07:01:00Z',
          outcome: 'returned',
          reason_code: 'SCAN_OVERDUE',
        },
      },
    };
    const view = setup(() => json(page([row], { scope: 'real' })));
    view.switchScope('real');
    const region = await open();
    expect(within(region).getByText('基金现金资料核查')).toBeVisible();
    expect(region).not.toHaveTextContent('采集成功');
    expect(region).not.toHaveTextContent('分配率可用');
  });
  it('ignores an aborted old 403 after a replacement history GET was verified', async () => {
    const pending = deferred<Response>();
    let reads = 0,
      signal: AbortSignal | undefined;
    const newer = incident(1);
    setup(
      (_url, init) => {
        reads++;
        if (reads === 2) {
          signal = init.signal as AbortSignal;
          return pending.promise;
        }
        return json(page([reads >= 3 ? newer : incident()]));
      },
      false,
      300_000,
    );
    const region = await open();
    fireEvent.click(within(region).getByRole('button', { name: '刷新异常记录' }));
    await waitFor(() => expect(signal).toBeDefined());
    fireEvent.click(within(region).getByRole('button', { name: '异常记录与知悉' }));
    expect(signal?.aborted).toBe(true);
    fireEvent.click(within(region).getByRole('button', { name: '异常记录与知悉' }));
    await waitFor(() =>
      expect(within(region).getByRole('button', { name: '刷新异常记录' })).toBeEnabled(),
    );
    fireEvent.click(within(region).getByText('查看当时快照与知悉依据'));
    expect(within(region).getByText(newer.event_id)).toBeVisible();
    await act(async () =>
      pending.resolve(new Response('<html>PRIVATE_OLD_403</html>', { status: 403 })),
    );
    expect(within(region).getByText(newer.event_id)).toBeVisible();
    expect(within(region).queryByRole('alert')).not.toBeInTheDocument();
  });
  it.each([
    [403, 'refresh'],
    [404, 'refresh'],
    ['invalid200', 'refresh'],
    [403, 'collapse'],
    [404, 'collapse'],
    ['invalid200', 'collapse'],
  ] as const)(
    'never restores withdrawn history after %s then a 503 %s',
    async (failure, action) => {
      let phase: 'good' | 'denied' | 'unavailable' = 'good';
      setup(
        () =>
          phase === 'good'
            ? json(page())
            : phase === 'unavailable'
              ? json({ detail: { code: 'UNAVAILABLE' } }, 503)
              : failure === 'invalid200'
                ? json({ private: 'PRIVATE' })
                : new Response(failure === 403 ? '<html>PRIVATE</html>' : null, {
                    status: failure,
                  }),
        false,
        300_000,
      );
      const region = await open();
      fireEvent.click(within(region).getByText('查看当时快照与知悉依据'));
      expect(within(region).getByText(incident().event_id)).toBeVisible();
      phase = 'denied';
      fireEvent.click(within(region).getByRole('button', { name: '刷新异常记录' }));
      await within(region).findByRole('alert');
      expect(region.querySelectorAll('.incident-record')).toHaveLength(0);
      phase = 'unavailable';
      if (action === 'collapse') {
        fireEvent.click(within(region).getByRole('button', { name: '异常记录与知悉' }));
        fireEvent.click(within(region).getByRole('button', { name: '异常记录与知悉' }));
      } else fireEvent.click(within(region).getByRole('button', { name: '刷新异常记录' }));
      await waitFor(() =>
        expect(within(region).getByRole('alert')).toHaveTextContent('暂时无法更新异常记录'),
      );
      expect(region.querySelectorAll('.incident-record')).toHaveLength(0);
      expect(within(region).queryByText(incident().event_id)).not.toBeInTheDocument();
      expect(within(region).queryByRole('button', { name: '确认已知悉' })).not.toBeInTheDocument();
      phase = 'good';
      fireEvent.click(within(region).getByRole('button', { name: '刷新异常记录' }));
      await waitFor(() => expect(region.querySelectorAll('.incident-record')).toHaveLength(1));
      expect(within(region).getByRole('button', { name: '确认已知悉' })).toBeEnabled();
    },
  );
  it.each([403, 404, 'invalid200'] as const)(
    'never borrows a cached other-filter subject after %s then 503',
    async (failure) => {
      let phase: 'good' | 'denied' | 'unavailable' = 'good';
      setup(
        () =>
          phase === 'good'
            ? json(page())
            : phase === 'unavailable'
              ? json({ detail: { code: 'UNAVAILABLE' } }, 503)
              : failure === 'invalid200'
                ? json({ private: 'PRIVATE' })
                : new Response(null, { status: failure }),
        false,
        300_000,
      );
      const region = await open();
      fireEvent.click(within(region).getByRole('button', { name: '全部异常记录' }));
      await within(region).findByText('已显示 1 / 1 条 · 后续变化请刷新');
      fireEvent.click(within(region).getByRole('button', { name: '未知悉记录' }));
      await within(region).findByText('已显示 1 / 1 条 · 后续变化请刷新');
      await waitFor(() =>
        expect(within(region).getByRole('button', { name: '刷新异常记录' })).toBeEnabled(),
      );
      phase = 'denied';
      fireEvent.click(within(region).getByRole('button', { name: '刷新异常记录' }));
      await within(region).findByRole('alert');
      phase = 'unavailable';
      fireEvent.click(within(region).getByRole('button', { name: '全部异常记录' }));
      await waitFor(() =>
        expect(within(region).getByRole('alert')).toHaveTextContent('暂时无法更新异常记录'),
      );
      expect(region.querySelectorAll('.incident-record')).toHaveLength(0);
    },
  );
  it('stays folded without any fetch, and opens history without a dialog or navigation', async () => {
    const { fetch } = setup(() => json(page()));
    expect(fetch).not.toHaveBeenCalled();
    const region = await open();
    expect(within(region).getByText(/不是完整历史/)).toBeVisible();
    expect(within(region).getByText(/不隐藏当前故障、不减少上方提醒数量/)).toBeVisible();
    expect(within(region).getByRole('button', { name: '未知悉记录' })).toHaveAttribute(
      'aria-pressed',
      'true',
    );
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
    expect(region.querySelector('a')).toBeNull();
    expect(fetch).toHaveBeenCalledTimes(1);
  });
  it('shows orthogonal review/source counts and retains an acknowledged open problem in all records', async () => {
    setup((url) =>
      json(url.searchParams.get('status') === 'all' ? page([acknowledged()]) : page([])),
    );
    const region = await open();
    fireEvent.click(within(region).getByRole('button', { name: '全部异常记录' }));
    expect(await within(region).findByText('已知悉此版本')).toBeVisible();
    expect(within(region).getByText('当时需处理')).toBeVisible();
    expect(within(region).getByText(/当时需处理 1/)).toBeVisible();
    fireEvent.click(within(region).getByText('查看当时快照与知悉依据'));
    expect(within(region).getByText(incident().event_id)).toBeVisible();
    expect(within(region).getByText(/已知悉；不表示问题恢复/)).toBeVisible();
    expect(within(region).queryByRole('button', { name: '确认已知悉' })).not.toBeInTheDocument();
  });
  it('never treats a missing report or history terminal as recovery or a retry action', async () => {
    setup(() => json(page([{ ...incident(), state: 'unverified', history_terminal: true }])));
    const region = await open();
    expect(within(region).getByText(/本次未再报告，未证明恢复/)).toBeVisible();
    expect(within(region).getByText(/历史终态，不可补做/)).toBeVisible();
    expect(
      within(region).queryByRole('button', { name: /补做|重试任务|取消任务/ }),
    ).not.toBeInTheDocument();
  });
  it('expands the immutable identifiers and controlled snapshot inline as plain text', async () => {
    const row = incident();
    row.snapshot.task!.message = '<img src=x onerror=private()> 仅文本';
    setup(() => json(page([row])));
    const region = await open();
    const summary = within(region).getByText('查看当时快照与知悉依据');
    fireEvent.click(summary);
    expect(summary.closest('details')).toHaveAttribute('open');
    expect(within(region).getByText(row.event_id)).toBeVisible();
    expect(within(region).getByText('SOURCE_TEMPORARILY_UNAVAILABLE')).toBeVisible();
    expect(within(region).getByText('<img src=x onerror=private()> 仅文本')).toBeVisible();
    expect(region.querySelectorAll('img,iframe,a')).toHaveLength(0);
  });
  it('appends fixed-watermark records without closing earlier evidence', async () => {
    const { fetch } = setup((url) =>
      json(url.searchParams.has('cursor') ? lastPage() : firstPage()),
    );
    const region = await open();
    const detail = within(region).getAllByText('查看当时快照与知悉依据')[0].closest('details')!;
    fireEvent.click(detail.querySelector('summary')!);
    fireEvent.click(within(region).getByRole('button', { name: '再加载 20 条异常记录' }));
    await within(region).findByText('已显示 21 / 21 条 · 后续变化请刷新');
    expect(detail).toHaveAttribute('open');
    expect(
      fetch.mock.calls.filter(([url]) => String(url).includes('cursor=cGFnZS0y')),
    ).toHaveLength(1);
  });
  it('holds a fixed page after 409, disables append and resets only on explicit refresh', async () => {
    let refreshed = false;
    setup((url) =>
      url.searchParams.has('cursor')
        ? json({ detail: { code: 'INCIDENTS_CONTEXT_CHANGED', message: 'private' } }, 409)
        : json(refreshed ? page([]) : firstPage()),
    );
    const region = await open();
    fireEvent.click(within(region).getByRole('button', { name: '再加载 20 条异常记录' }));
    expect(await within(region).findByRole('alert')).toHaveTextContent('请刷新后重新核对');
    expect(within(region).getByRole('button', { name: '再加载 20 条异常记录' })).toBeDisabled();
    expect(within(region).getAllByRole('button', { name: '确认已知悉' })).toHaveLength(20);
    expect(screen.queryByText('private')).not.toBeInTheDocument();
    refreshed = true;
    fireEvent.click(within(region).getByRole('button', { name: '刷新异常记录' }));
    await within(region).findByText('已显示 0 / 0 条 · 后续变化请刷新');
    expect(within(region).queryByRole('alert')).not.toBeInTheDocument();
  });
  it.each([
    ['refresh', 403],
    ['refresh', 404],
    ['append', 403],
    ['append', 404],
  ] as const)(
    'withdraws old subjects on %s malformed %i, retaining refusal while replacement is pending',
    async (kind, status) => {
      let fail = false,
        replacement = false;
      const pending = deferred<Response>();
      setup((url) =>
        replacement
          ? pending.promise
          : fail && (kind === 'refresh' || url.searchParams.has('cursor'))
            ? new Response(kind === 'refresh' ? '<html>private</html>' : null, {
                status,
              })
            : json(kind === 'append' ? firstPage() : page()),
      );
      const region = await open();
      fireEvent.click(within(region).getAllByText('查看当时快照与知悉依据')[0]);
      fail = true;
      fireEvent.click(
        within(region).getByRole('button', {
          name: kind === 'refresh' ? '刷新异常记录' : '再加载 20 条异常记录',
        }),
      );
      await within(region).findByRole('alert');
      expect(within(region).queryByText('TEST:sample', { exact: false })).not.toBeInTheDocument();
      expect(within(region).queryByText(incident().event_id)).not.toBeInTheDocument();
      replacement = true;
      fireEvent.click(within(region).getByRole('button', { name: '刷新异常记录' }));
      expect(within(region).queryByRole('button', { name: '确认已知悉' })).not.toBeInTheDocument();
      await act(async () => pending.resolve(json(page([]))));
      await within(region).findByText('已显示 0 / 0 条 · 后续变化请刷新');
    },
  );
  it('withdraws old subjects rather than rendering an invalid append response', async () => {
    const invalid = { ...lastPage(), checked_at: '2026-10-16T08:00:00.000101Z' };
    setup((url) => json(url.searchParams.has('cursor') ? invalid : firstPage()));
    const region = await open();
    fireEvent.click(within(region).getByRole('button', { name: '再加载 20 条异常记录' }));
    expect(await within(region).findByRole('alert')).toHaveTextContent('未显示不可信主体');
    expect(within(region).queryByRole('button', { name: '确认已知悉' })).not.toBeInTheDocument();
  });
  it('retains explicitly historical rows on a transient 503, not a healthy or zero claim', async () => {
    let fail = false;
    setup(() =>
      fail ? json({ detail: { code: 'UNAVAILABLE', message: 'private' } }, 503) : json(page()),
    );
    const region = await open();
    fail = true;
    fireEvent.click(within(region).getByRole('button', { name: '刷新异常记录' }));
    expect(await within(region).findByRole('alert')).toHaveTextContent(
      '固定时点的旧记录，不代表当前状态',
    );
    expect(within(region).getByRole('button', { name: '确认已知悉' })).toBeVisible();
  });
  it('locks only the submitted row, does not optimistically decrement counts and verifies receipt before refresh', async () => {
    const pending = deferred<Response>();
    let reads = 0;
    const { fetch } = setup((_url, init) => {
      if (init.method === 'POST') return pending.promise;
      reads++;
      return json(
        reads === 1
          ? page([incident(), incident(1)])
          : page([incident(1)], { counts: { ...page([acknowledged(), incident(1)]).counts } }),
      );
    });
    const region = await open();
    const buttons = within(region).getAllByRole('button', { name: '确认已知悉' });
    fireEvent.click(buttons[0]);
    expect(within(region).getByRole('button', { name: '正在确认知悉' })).toBeDisabled();
    expect(within(region).getByRole('button', { name: '确认已知悉' })).toBeEnabled();
    expect(reads).toBe(1);
    expect(within(region).getByText('已显示 2 / 2 条 · 后续变化请刷新')).toBeVisible();
    const post = fetch.mock.calls.find(([, init]) => init?.method === 'POST')!;
    const command = JSON.parse(post[1]!.body as string);
    await act(async () => pending.resolve(json(receipt(incident(), command.request_id))));
    await within(region).findByText('已显示 1 / 1 条 · 后续变化请刷新');
    expect(reads).toBe(2);
    expect(post[1]?.signal).toBeUndefined();
  });
  it('retries an unknown network result with exactly the same request id and expected event', async () => {
    let writes = 0;
    const { fetch } = setup((_url, init) => {
      if (init.method !== 'POST') return json(page());
      writes++;
      if (writes === 1) return Promise.reject(new TypeError('private network detail'));
      return json(receipt(incident(), JSON.parse(init.body as string).request_id));
    });
    const region = await open();
    fireEvent.click(within(region).getByRole('button', { name: '确认已知悉' }));
    const retry = await within(region).findByRole('button', { name: '重试同一次知悉' });
    expect(within(region).getByRole('alert')).toHaveTextContent('提交结果尚未确认');
    fireEvent.click(retry);
    await waitFor(() => expect(writes).toBe(2));
    const posts = fetch.mock.calls.filter(([, init]) => init?.method === 'POST');
    expect(posts[0][1]!.body).toBe(posts[1][1]!.body);
    expect(screen.queryByText('private network detail')).not.toBeInTheDocument();
  });
  it('never automatically acknowledges a replacement head after a conflict', async () => {
    let refreshed = false;
    const { fetch } = setup((_url, init) =>
      init.method === 'POST'
        ? json({ detail: { code: 'INCIDENT_EVENT_CHANGED' } }, 409)
        : json(page([{ ...incident(), event_id: refreshed ? hashId(99) : incident().event_id }])),
    );
    const region = await open();
    fireEvent.click(within(region).getByRole('button', { name: '确认已知悉' }));
    expect(await within(region).findByRole('alert')).toHaveTextContent('未自动知悉新版本');
    expect(within(region).getByRole('button', { name: '确认已知悉' })).toBeDisabled();
    refreshed = true;
    fireEvent.click(within(region).getByRole('button', { name: '刷新异常记录' }));
    await waitFor(() =>
      expect(within(region).getByRole('button', { name: '确认已知悉' })).toBeEnabled(),
    );
    expect(fetch.mock.calls.filter(([, init]) => init?.method === 'POST')).toHaveLength(1);
  });
  it('keeps the unknown request identity across invalid-receipt withdrawal and a verified history refresh', async () => {
    let writes = 0;
    const { fetch } = setup((_url, init) => {
      if (init.method === 'POST') {
        writes++;
        return writes === 1
          ? json({ private: 'invalid' })
          : json(receipt(incident(), JSON.parse(init.body as string).request_id));
      }
      return json(page());
    });
    const region = await open();
    fireEvent.click(within(region).getByRole('button', { name: '确认已知悉' }));
    await within(region).findByRole('alert');
    expect(within(region).queryByRole('button', { name: '确认已知悉' })).not.toBeInTheDocument();
    fireEvent.click(within(region).getByRole('button', { name: '刷新异常记录' }));
    fireEvent.click(await within(region).findByRole('button', { name: '确认已知悉' }));
    await waitFor(() => expect(writes).toBe(2));
    const posts = fetch.mock.calls.filter(([, init]) => init?.method === 'POST');
    expect(posts[0][1]!.body).toBe(posts[1][1]!.body);
  });
  it.each([403, 404])(
    'withdraws subjects and pending identifiers after malformed write refusal %i',
    async (status) => {
      setup((_url, init) =>
        init.method === 'POST'
          ? new Response(status === 403 ? '<html>private</html>' : null, { status })
          : json(page()),
      );
      const region = await open();
      fireEvent.click(within(region).getByText('查看当时快照与知悉依据'));
      fireEvent.click(within(region).getByRole('button', { name: '确认已知悉' }));
      await within(region).findByRole('alert');
      expect(within(region).queryByText(incident().event_id)).not.toBeInTheDocument();
      expect(within(region).queryByRole('button', { name: '确认已知悉' })).not.toBeInTheDocument();
      expect(within(region).queryByText('来源暂不可读取')).not.toBeInTheDocument();
    },
  );
  it('aborts old GET pages on scope switch and ignores late results, without aborting an already-sent write', async () => {
    const write = deferred<Response>();
    let postInit: RequestInit | undefined;
    const view = setup((_url, init) => {
      if (init.method === 'POST') {
        postInit = init;
        return write.promise;
      }
      return json(page());
    });
    const region = await open();
    fireEvent.click(within(region).getByRole('button', { name: '确认已知悉' }));
    await waitFor(() => expect(postInit).toBeDefined());
    view.switchScope('real');
    expect(screen.queryByText(/TEST:sample/)).not.toBeInTheDocument();
    expect(postInit?.signal).toBeUndefined();
    await act(async () =>
      write.resolve(json(receipt(incident(), JSON.parse(postInit!.body as string).request_id))),
    );
    expect(screen.getByRole('button', { name: '异常记录与知悉' })).toHaveAttribute(
      'aria-expanded',
      'false',
    );
    expect(
      view.fetch.mock.calls.filter(([url]) => String(url).includes('scope=real')),
    ).toHaveLength(0);
  });
  it('does not post twice on a double click or StrictMode effect replay', async () => {
    const pending = deferred<Response>();
    const { fetch } = setup(
      (_url, init) => (init.method === 'POST' ? pending.promise : json(page())),
      true,
    );
    const region = await open();
    const button = within(region).getByRole('button', { name: '确认已知悉' });
    fireEvent.click(button);
    fireEvent.click(button);
    expect(fetch.mock.calls.filter(([, init]) => init?.method === 'POST')).toHaveLength(1);
  });
});
