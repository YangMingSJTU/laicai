import { StrictMode } from 'react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { act, cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { IncidentTimeline } from './IncidentTimeline';
import { IncidentHistory } from './IncidentHistory';
import { deferred, hashId, json, page as historyPage } from './incident-api.test-support';
import { timelineEntries, timelinePage } from './incident-timeline.test-support';
import type { IncidentRow } from './incident-api';

const originalFetch = globalThis.fetch;
const clients: QueryClient[] = [];
afterEach(() => {
  cleanup();
  clients.splice(0).forEach((client) => client.clear());
  vi.stubGlobal('fetch', originalFetch);
  vi.restoreAllMocks();
});
function setup(
  handler: (url: URL, init: RequestInit) => Response | Promise<Response>,
  total = 4,
  strict = false,
) {
  const fetch = vi.fn((url: RequestInfo | URL, init: RequestInit = {}) =>
    handler(new URL(String(url), 'http://localhost'), init),
  );
  vi.stubGlobal('fetch', fetch);
  const withdraw = vi.fn(),
    client = new QueryClient({ defaultOptions: { queries: { retry: false, gcTime: 0 } } });
  clients.push(client);
  const content = (
    watermark = 100,
    outer = timelineEntries(total)[0].record,
    scope: 'real' | 'fixture' = 'fixture',
  ) => {
    const timeline = (
      <IncidentTimeline
        key={`${scope}:${outer.event_id}:${watermark}`}
        scope={scope}
        outer={outer}
        watermark={watermark}
        withdraw={withdraw}
        renderSnapshot={(record) => (
          <div>
            <dt>测试快照</dt>
            <dd>{record.snapshot.task?.message}</dd>
          </div>
        )}
      />
    );
    return (
      <QueryClientProvider client={client}>
        {strict ? <StrictMode>{timeline}</StrictMode> : timeline}
      </QueryClientProvider>
    );
  };
  const view = render(content());
  return {
    ...view,
    fetch,
    withdraw,
    switchReading: (watermark: number, outer?: IncidentRow, scope?: 'real' | 'fixture') =>
      view.rerender(content(watermark, outer, scope)),
  };
}
async function open(total = 4) {
  fireEvent.click(screen.getByRole('button', { name: '查看此记录的变化历史' }));
  const region = screen.getByRole('region', { name: '此记录的变化历史' });
  await waitFor(() =>
    expect(within(region).getAllByRole('listitem')).toHaveLength(Math.min(total, 20)),
  );
  return region;
}
describe('same-page incident timeline is read-only', () => {
  it('ignores an aborted old 403 instead of withdrawing a verified replacement event prefix', async () => {
    const pending = deferred<Response>();
    let reads = 0,
      signal: AbortSignal | undefined;
    const { withdraw } = setup((_url, init) => {
      reads++;
      if (reads === 2) {
        signal = init.signal as AbortSignal;
        return pending.promise;
      }
      return json({
        ...timelinePage(),
        checked_at: reads >= 3 ? '2026-10-16T08:02:00Z' : timelinePage().checked_at,
      });
    });
    const region = await open();
    fireEvent.click(within(region).getByRole('button', { name: '查看此记录的变化历史' }));
    fireEvent.click(within(region).getByRole('button', { name: '查看此记录的变化历史' }));
    await waitFor(() => expect(signal).toBeDefined());
    fireEvent.click(within(region).getByRole('button', { name: '查看此记录的变化历史' }));
    expect(signal?.aborted).toBe(true);
    fireEvent.click(within(region).getByRole('button', { name: '查看此记录的变化历史' }));
    await waitFor(() =>
      expect(region.querySelector('time[datetime="2026-10-16T08:02:00Z"]')).toBeInTheDocument(),
    );
    await act(async () =>
      pending.resolve(new Response('<html>PRIVATE_OLD_403</html>', { status: 403 })),
    );
    expect(withdraw).not.toHaveBeenCalled();
    expect(within(region).getAllByRole('listitem')).toHaveLength(4);
  });
  it('is lazy and shows absence/old acknowledgement without claiming recovery or exposing another write control', async () => {
    const { fetch } = setup(() => json(timelinePage()));
    expect(fetch).not.toHaveBeenCalled();
    const region = await open();
    expect(within(region).getByText('v4 · 本次未再报告（未证明恢复）')).toBeVisible();
    expect(within(region).getByText('v2 · 人工知悉（不是恢复）')).toBeVisible();
    expect(within(region).getByText(/旧知悉不作用于新事件/)).toBeVisible();
    expect(
      within(region).queryByRole('button', { name: /确认已知悉|重试任务|补做/ }),
    ).not.toBeInTheDocument();
    expect(
      fetch.mock.calls.every(([, init]) => init?.method === 'GET' && init.body === undefined),
    ).toBe(true);
    expect(region.querySelector('a')).toBeNull();
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
  });
  it('expands the snapshot and the old acknowledgement target inline, not as a new action', async () => {
    setup(() => json(timelinePage()));
    const region = await open();
    const event = within(region).getByText('v2 · 人工知悉（不是恢复）').closest('li')!;
    fireEvent.click(within(event).getByText('展开此事件的当时依据'));
    expect(event.querySelector('details')).toHaveAttribute('open');
    expect(within(event).getAllByText(timelineEntries()[3].record.event_id)).toHaveLength(2);
    expect(within(event).getByText('当时知悉时点')).toBeVisible();
    expect(within(event).queryByRole('button')).not.toBeInTheDocument();
  });
  it('preserves expanded source evidence while appending old linked events', async () => {
    setup((url) => json(timelinePage(22, url.searchParams.has('cursor') ? 20 : 0)), 22);
    const region = await open(22),
      first = within(region).getAllByRole('listitem')[0];
    fireEvent.click(within(first).getByText('展开此事件的当时依据'));
    fireEvent.click(within(region).getByRole('button', { name: '再加载 20 个更早事件' }));
    expect(
      await within(region).findByText('已显示 22 / 22 个事件 · 新变化需刷新上层异常记录'),
    ).toBeVisible();
    expect(first.querySelector('details')).toHaveAttribute('open');
    expect(within(region).getByText('v1 · 来源观测')).toBeVisible();
  });
  it.each([400, 409])(
    'keeps one fixed old prefix on %i, blocks append and requires upper-history refresh',
    async (status) => {
      const { fetch, withdraw } = setup(
        (url) =>
          url.searchParams.has('cursor')
            ? json({ detail: { code: 'PRIVATE_ERROR' } }, status)
            : json(timelinePage(22)),
        22,
      );
      const region = await open(22);
      fireEvent.click(within(region).getByRole('button', { name: '再加载 20 个更早事件' }));
      expect(await within(region).findByRole('alert')).toHaveTextContent('先刷新上层异常记录');
      expect(within(region).getByRole('button', { name: '再加载 20 个更早事件' })).toBeDisabled();
      expect(within(region).getAllByRole('listitem')).toHaveLength(20);
      expect(withdraw).not.toHaveBeenCalled();
      expect(fetch.mock.calls.filter(([url]) => String(url).includes('cursor='))).toHaveLength(1);
      expect(screen.queryByText('PRIVATE_ERROR')).not.toBeInTheDocument();
    },
  );
  it.each(['html403', 'empty404', 'invalid200'] as const)(
    'withdraws prior event identifiers on %s and notifies the parent history',
    async (failure) => {
      let failing = false;
      const { withdraw } = setup((url) => {
        if (url.searchParams.has('cursor') && failing)
          return failure === 'invalid200'
            ? json({ private: 'PRIVATE' })
            : new Response(failure === 'html403' ? '<html>PRIVATE</html>' : null, {
                status: failure === 'html403' ? 403 : 404,
              });
        return json(timelinePage(22));
      }, 22);
      const region = await open(22),
        head = timelineEntries(22)[0].record;
      fireEvent.click(within(region).getAllByText('展开此事件的当时依据')[0]);
      expect(within(region).getByText(head.event_id)).toBeVisible();
      failing = true;
      fireEvent.click(within(region).getByRole('button', { name: '再加载 20 个更早事件' }));
      await within(region).findByRole('alert');
      expect(within(region).queryByRole('listitem')).not.toBeInTheDocument();
      expect(within(region).queryByText(head.event_id)).not.toBeInTheDocument();
      await waitFor(() => expect(withdraw).toHaveBeenCalled());
      expect(screen.queryByText('PRIVATE')).not.toBeInTheDocument();
    },
  );
  it('rejects an append with a broken previous-event edge rather than merging or saying recovered', async () => {
    const broken = timelinePage(22, 20);
    broken.items[0].record.event_id = hashId(9999);
    const { withdraw } = setup(
      (url) => json(url.searchParams.has('cursor') ? broken : timelinePage(22)),
      22,
    );
    const region = await open(22);
    fireEvent.click(within(region).getByRole('button', { name: '再加载 20 个更早事件' }));
    expect(await within(region).findByRole('alert')).toHaveTextContent('未通过核验');
    expect(within(region).queryByRole('listitem')).not.toBeInTheDocument();
    await waitFor(() => expect(withdraw).toHaveBeenCalled());
  });
  it('does not resurrect a denied prefix from query cache when reopening only gets a 503', async () => {
    let phase: 'good' | 'denied' | 'unavailable' = 'good';
    setup(
      (url) =>
        phase === 'unavailable'
          ? json({ detail: { code: 'UNAVAILABLE' } }, 503)
          : phase === 'denied' && url.searchParams.has('cursor')
            ? new Response(null, { status: 404 })
            : json(timelinePage(22)),
      22,
    );
    const region = await open(22);
    phase = 'denied';
    fireEvent.click(within(region).getByRole('button', { name: '再加载 20 个更早事件' }));
    await within(region).findByRole('alert');
    expect(within(region).queryByRole('listitem')).not.toBeInTheDocument();
    fireEvent.click(within(region).getByRole('button', { name: '查看此记录的变化历史' }));
    phase = 'unavailable';
    fireEvent.click(within(region).getByRole('button', { name: '查看此记录的变化历史' }));
    await within(region).findByRole('alert');
    expect(within(region).queryByRole('listitem')).not.toBeInTheDocument();
    expect(within(region).queryByText(/保留的是固定时点的旧事件/)).not.toBeInTheDocument();
  });
  it('withdraws the entire outer history subject when its timeline permission is revoked', async () => {
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    clients.push(client);
    const outer = timelineEntries(22)[0].record;
    vi.stubGlobal(
      'fetch',
      vi.fn((input: RequestInfo | URL) => {
        const url = new URL(String(input), 'http://localhost');
        if (url.pathname.endsWith('/events'))
          return Promise.resolve(
            url.searchParams.has('cursor')
              ? new Response('<html>PRIVATE</html>', { status: 403 })
              : json(timelinePage(22)),
          );
        return Promise.resolve(json(historyPage([outer])));
      }),
    );
    render(
      <QueryClientProvider client={client}>
        <IncidentHistory scope="fixture" />
      </QueryClientProvider>,
    );
    fireEvent.click(screen.getByRole('button', { name: '异常记录与知悉' }));
    await screen.findByText('已显示 1 / 1 条 · 后续变化请刷新');
    const region = await open(22);
    fireEvent.click(within(region).getAllByText('展开此事件的当时依据')[0]);
    expect(within(region).getByText(outer.event_id)).toBeVisible();
    fireEvent.click(within(region).getByRole('button', { name: '再加载 20 个更早事件' }));
    await waitFor(() => expect(document.querySelectorAll('.incident-record')).toHaveLength(0));
    expect(screen.queryByText(outer.event_id)).not.toBeInTheDocument();
    expect(screen.getByRole('alert')).toHaveTextContent('不允许读取或知悉');
  });
  it('aborts a cursor on collapse and ignores its late result', async () => {
    const pending = deferred<Response>();
    let signal: AbortSignal | undefined;
    setup((url, init) => {
      if (url.searchParams.has('cursor')) {
        signal = init.signal as AbortSignal;
        return pending.promise;
      }
      return json(timelinePage(22));
    }, 22);
    const region = await open(22);
    fireEvent.click(within(region).getByRole('button', { name: '再加载 20 个更早事件' }));
    await waitFor(() => expect(signal).toBeDefined());
    fireEvent.click(within(region).getByRole('button', { name: '查看此记录的变化历史' }));
    expect(signal?.aborted).toBe(true);
    await act(async () => pending.resolve(json(timelinePage(22, 20))));
    expect(within(region).queryByRole('listitem')).not.toBeInTheDocument();
  });
  it('starts folded after the outer watermark or head changes and never borrows cached entries', async () => {
    const view = setup(() => json(timelinePage()));
    await open();
    view.switchReading(101);
    expect(screen.getByRole('button', { name: '查看此记录的变化历史' })).toHaveAttribute(
      'aria-expanded',
      'false',
    );
    expect(screen.queryByRole('listitem')).not.toBeInTheDocument();
    expect(view.fetch).toHaveBeenCalledTimes(1);
    view.switchReading(101, { ...timelineEntries()[0].record, event_id: hashId(9999) });
    expect(screen.queryByRole('listitem')).not.toBeInTheDocument();
    expect(view.fetch).toHaveBeenCalledTimes(1);
  });
  it('aborts first-page reads on unmount or scope replacement without revealing a late TEST response', async () => {
    const pending = deferred<Response>();
    let signal: AbortSignal | undefined;
    const view = setup((_url, init) => {
      signal = init.signal as AbortSignal;
      return pending.promise;
    });
    fireEvent.click(screen.getByRole('button', { name: '查看此记录的变化历史' }));
    await waitFor(() => expect(signal).toBeDefined());
    view.switchReading(100, timelineEntries()[0].record, 'real');
    expect(signal?.aborted).toBe(true);
    await act(async () => pending.resolve(json(timelinePage())));
    expect(screen.queryByRole('listitem')).not.toBeInTheDocument();
  });
  it('retains a dated fixed prefix on network failure and permits only the same cursor retry', async () => {
    let fail = true;
    const { fetch } = setup(
      (url) =>
        !url.searchParams.has('cursor')
          ? json(timelinePage(22))
          : fail
            ? Promise.reject(new TypeError('PRIVATE'))
            : json(timelinePage(22, 20)),
      22,
    );
    const region = await open(22);
    fireEvent.click(within(region).getByRole('button', { name: '再加载 20 个更早事件' }));
    expect(await within(region).findByRole('alert')).toHaveTextContent('保留的是固定时点的旧事件');
    expect(within(region).getAllByRole('listitem')).toHaveLength(20);
    fail = false;
    fireEvent.click(within(region).getByRole('button', { name: '再加载 20 个更早事件' }));
    await within(region).findByText('已显示 22 / 22 个事件 · 新变化需刷新上层异常记录');
    const cursors = fetch.mock.calls.filter(([url]) => String(url).includes('cursor='));
    expect(cursors[0][0]).toBe(cursors[1][0]);
  });
  it('renders in StrictMode without a write, duplicate merge or uncached-getter warning', async () => {
    const errors = vi.spyOn(console, 'error'),
      warnings = vi.spyOn(console, 'warn');
    const { fetch } = setup(() => json(timelinePage()), 4, true);
    await open();
    expect(fetch.mock.calls.every(([, init]) => init?.method === 'GET')).toBe(true);
    expect(screen.getAllByRole('listitem')).toHaveLength(4);
    expect(errors).not.toHaveBeenCalled();
    expect(warnings).not.toHaveBeenCalled();
  });
});
