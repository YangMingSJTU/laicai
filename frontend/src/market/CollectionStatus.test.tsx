import { QueryClient, QueryClientProvider, useQuery } from '@tanstack/react-query';
import { Activity } from 'react';
import { act, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, expect, it, vi } from 'vitest';
import { CollectionStatus } from './CollectionStatus';
import { jsonResponse, TEST_COLLECTION_STATUS } from './api.test-support';
import { MarketQueryIntentProvider } from './market-query-intents';
import { getCollectionStatus, type ResearchRun } from './api';

const STATUS = TEST_COLLECTION_STATUS;
const originalFetch = globalThis.fetch;
afterEach(() => {
  vi.stubGlobal('fetch', originalFetch);
  vi.useRealTimers();
});
const ID = 'XSHG:510300';
const ORIGINAL_RUN = '10000000-0000-4000-8000-000000000001';
const FRESH_RUN = '10000000-0000-4000-8000-000000000002';
const family = (id = ID) => ['service', 'v1', id, 'research-runs'];
function run(id = ID, runId = ORIGINAL_RUN): ResearchRun {
  return {
    id: runId,
    instrument_id: id,
    decision_date: '2026-10-20',
    kind: 'formal',
    data_mode: id.startsWith('TEST:') ? 'fixture' : 'real',
    window_start: '2026-10-20T07:30:00Z',
    window_end: '2026-10-20T13:00:00Z',
    status: 'succeeded',
    reason_code: null,
    attempt: 1,
    observation_id: 'a'.repeat(64),
    snapshot_id: 'b'.repeat(64),
  };
}
function mount() {
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false, gcTime: Infinity } },
  });
  const view = (id: string) => (
    <QueryClientProvider client={client}>
      <CollectionStatus id={id} />
      <button>其他模块操作</button>
    </QueryClientProvider>
  );
  const result = render(view(ID));
  return { ...result, client, update: (id: string) => result.rerender(view(id)) };
}
function remembered(client: QueryClient, hidden = false) {
  return (
    <QueryClientProvider client={client}>
      <MarketQueryIntentProvider scope="real" instrumentId={ID}>
        <Activity mode={hidden ? 'hidden' : 'visible'}>
          <CollectionStatus id={ID} />
        </Activity>
      </MarketQueryIntentProvider>
    </QueryClientProvider>
  );
}

it('shows a blocked source honestly and only requests task history on inline expansion', async () => {
  const fetch = vi.fn(async (input: RequestInfo | URL) =>
    jsonResponse(String(input).includes('collection-status') ? STATUS : { items: [] }),
  );
  vi.stubGlobal('fetch', fetch);
  mount();
  expect(await screen.findByText('品种与日历待就绪')).toBeVisible();
  expect(screen.getByText('后台扫描待确认')).toBeVisible();
  expect(fetch).toHaveBeenCalledTimes(1);
  fireEvent.click(screen.getByRole('button', { name: '展开运行信息' }));
  expect(await screen.findByText(/尚无运行记录/)).toBeVisible();
  expect(screen.getByText(/采集是否完成以任务结果为准/)).toBeVisible();
  expect(fetch.mock.calls[1][0]).toContain('instrument_id=XSHG%3A510300');
});

it.each([
  ['online', '后台扫描正常'],
  ['late', '后台扫描暂未更新'],
  ['unknown', '后台扫描待确认'],
] as const)('separates configured source from %s worker state', async (worker_status, label) => {
  const status = {
    ...STATUS,
    status: 'configured',
    reason_code: null,
    metadata_as_of: '2026-10-11T08:00:00Z',
    worker_status,
    worker_last_scan: worker_status === 'unknown' ? null : '2026-10-11T08:01:00Z',
  };
  vi.stubGlobal(
    'fetch',
    vi.fn(async (input: RequestInfo | URL) =>
      jsonResponse(String(input).includes('collection-status') ? status : { items: [] }),
    ),
  );
  mount();
  expect(await screen.findByText('来源与日历已就绪')).toBeVisible();
  expect(screen.getByText(label)).toBeVisible();
  expect(screen.queryByText('基础信息更新')).not.toBeInTheDocument();
  fireEvent.click(screen.getByRole('button', { name: '展开运行信息' }));
  expect(screen.getByText('基础信息更新')).toBeVisible();
  expect(screen.getByText('2026/10/11 16:00')).toBeVisible();
  if (worker_status !== 'unknown') expect(screen.getByText('2026/10/11 16:01')).toBeVisible();
});

it.each([
  ['COLLECTION_DISABLED', '自动观察未启用'],
  ['CALENDAR_COVERAGE_EXPIRED', '交易日历待更新'],
  ['METADATA_REFRESH_FAILED', '基础信息更新失败'],
] as const)('explains the actual blocking reason %s', async (reason_code, label) => {
  vi.stubGlobal('fetch', vi.fn().mockResolvedValue(jsonResponse({ ...STATUS, reason_code })));
  mount();
  expect(await screen.findByText(label)).toBeVisible();
  expect(screen.queryByText(/来源核验未通过/)).not.toBeInTheDocument();
});

it('does not turn a successful worker scan reason into an error hint', async () => {
  vi.stubGlobal(
    'fetch',
    vi.fn(async (input: RequestInfo | URL) =>
      jsonResponse(
        String(input).includes('collection-status')
          ? {
              ...STATUS,
              status: 'configured',
              reason_code: null,
              worker_status: 'online',
              worker_last_scan: '2026-10-11T08:01:00Z',
              worker_reason: 'OK',
            }
          : { items: [] },
      ),
    ),
  );
  mount();
  expect(await screen.findByText('后台扫描正常')).toBeVisible();
  fireEvent.click(screen.getByRole('button', { name: '展开运行信息' }));
  expect(screen.queryByText('后台提示')).not.toBeInTheDocument();
  expect(screen.queryByText(/后台处理遇到问题/)).not.toBeInTheDocument();
});

it('updates local diagnostics each minute and preserves inline expansion', async () => {
  vi.useFakeTimers();
  let worker_status = 'unknown';
  const fetch = vi.fn(async (input: RequestInfo | URL) =>
    jsonResponse(
      String(input).includes('collection-status')
        ? {
            ...STATUS,
            status: 'configured',
            reason_code: null,
            worker_status,
            worker_last_scan: worker_status === 'unknown' ? null : '2026-10-11T08:01:00Z',
          }
        : { items: [] },
    ),
  );
  vi.stubGlobal('fetch', fetch);
  mount();
  await act(async () => vi.advanceTimersByTimeAsync(1));
  expect(screen.getByText('后台扫描待确认')).toBeVisible();
  fireEvent.click(screen.getByRole('button', { name: '展开运行信息' }));
  await act(async () => vi.advanceTimersByTimeAsync(1));
  worker_status = 'online';
  await act(async () => vi.advanceTimersByTimeAsync(60_001));
  expect(screen.getByText('后台扫描正常')).toBeVisible();
  expect(screen.getByRole('button', { name: '收起运行信息' })).toHaveAttribute(
    'aria-expanded',
    'true',
  );
  expect(
    fetch.mock.calls.filter(([url]) => String(url).includes('collection-status')),
  ).toHaveLength(2);
  expect(
    fetch.mock.calls.every(([url]) => /research\/(collection-status|runs)/.test(String(url))),
  ).toBe(true);
});

it('does not turn a task read failure into empty history and permits a local retry', async () => {
  let fail = true;
  const fetch = vi.fn(async (input: RequestInfo | URL) =>
    String(input).includes('collection-status')
      ? jsonResponse(STATUS)
      : fail
        ? jsonResponse({ detail: { code: 'DATABASE_UNAVAILABLE' } }, 503)
        : jsonResponse({ items: [] }),
  );
  vi.stubGlobal('fetch', fetch);
  mount();
  fireEvent.click(await screen.findByRole('button', { name: '展开运行信息' }));
  expect(await screen.findByRole('button', { name: '重试任务记录' })).toBeVisible();
  expect(screen.queryByText(/尚无运行记录/)).not.toBeInTheDocument();
  fail = false;
  fireEvent.click(screen.getByRole('button', { name: '重试任务记录' }));
  expect(await screen.findByText(/尚无运行记录/)).toBeVisible();
  expect(
    fetch.mock.calls.filter(([url]) => String(url).includes('collection-status')),
  ).toHaveLength(1);
});

it('cancels only a closing pending runs read and ignores its late response', async () => {
  let deliver!: (value: Response) => void;
  const pending = new Promise<Response>((resolve) => (deliver = resolve));
  let signal: AbortSignal | undefined;
  const fetch = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    if (String(input).includes('collection-status')) return jsonResponse(STATUS);
    signal = init!.signal as AbortSignal;
    return pending;
  });
  vi.stubGlobal('fetch', fetch);
  const { client } = mount();
  client.setQueryData(['unrelated'], { intact: true });
  fireEvent.click(screen.getByRole('button', { name: '展开运行信息' }));
  await waitFor(() => expect(signal).toBeDefined());
  const toggle = screen.getByRole('button', { name: '收起运行信息' });
  toggle.focus();
  fireEvent.click(toggle);
  try {
    await waitFor(() => expect(signal!.aborted).toBe(true));
    expect(toggle).toHaveFocus();
  } finally {
    await act(async () => deliver(jsonResponse({ items: [run()] })));
  }
  expect(screen.queryByText(ORIGINAL_RUN)).toBeNull();
  expect(
    client
      .getQueryCache()
      .findAll({ queryKey: family() })
      .every((q) => !q.state.data),
  ).toBe(true);
  expect(client.getQueryData(['unrelated'])).toEqual({ intact: true });
});

it.each([403, 404, 'invalid'] as const)(
  'withdraws every old reader for this instrument on %s without clearing other families',
  async (rejection) => {
    let failed = false;
    vi.stubGlobal(
      'fetch',
      vi.fn(async (input: RequestInfo | URL) =>
        String(input).includes('collection-status')
          ? jsonResponse(STATUS)
          : failed
            ? rejection === 'invalid'
              ? jsonResponse({ items: [run('XSHG:OTHER')] })
              : jsonResponse({}, rejection)
            : jsonResponse({ items: [run()] }),
      ),
    );
    const { client } = mount();
    fireEvent.click(screen.getByRole('button', { name: '展开运行信息' }));
    await screen.findByText(ORIGINAL_RUN);
    client.setQueryData([...family(), 'old-reader'], { items: [run()] });
    client.setQueryData([...family('TEST:OTHER'), 'another-reader'], { intact: true });
    client.setQueryData(['unrelated'], { intact: true });
    failed = true;
    await act(() => client.refetchQueries({ queryKey: family(), type: 'active' }));
    await screen.findByRole('alert');
    expect(screen.queryByText(ORIGINAL_RUN)).toBeNull();
    expect(
      client
        .getQueryCache()
        .findAll({ queryKey: family() })
        .every((q) => !q.state.data),
    ).toBe(true);
    expect(client.getQueryData([...family('TEST:OTHER'), 'another-reader'])).toEqual({
      intact: true,
    });
    expect(client.getQueryData(['unrelated'])).toEqual({ intact: true });
    expect(client.getQueryState(['service', 'v1', 'collection-status'])?.status).toBe('success');
  },
);

it('retains explicitly unconfirmed runs on 503 and one focused retry control through success', async () => {
  let calls = 0;
  let deliver!: (value: Response) => void;
  const pending = new Promise<Response>((resolve) => (deliver = resolve));
  vi.stubGlobal(
    'fetch',
    vi.fn(async (input: RequestInfo | URL) => {
      if (String(input).includes('collection-status')) return jsonResponse(STATUS);
      calls += 1;
      return calls === 1
        ? jsonResponse({ items: [run()] })
        : calls === 2
          ? jsonResponse({}, 503)
          : pending;
    }),
  );
  const { client } = mount();
  fireEvent.click(screen.getByRole('button', { name: '展开运行信息' }));
  await screen.findByText(ORIGINAL_RUN);
  await act(() => client.refetchQueries({ queryKey: family(), type: 'active' }));
  expect(await screen.findByRole('alert')).toHaveTextContent(
    '任务记录更新失败，保留上次结果；尚未确认当前状态。',
  );
  expect(screen.getByText(ORIGINAL_RUN)).toBeVisible();
  expect(screen.queryByText('尚无运行记录。')).toBeNull();
  const retry = screen.getByRole('button', { name: '重试任务记录' });
  retry.focus();
  fireEvent.click(retry);
  await waitFor(() => expect(calls).toBe(3));
  expect(screen.getByRole('button', { name: '正在读取任务记录' })).toBe(retry);
  expect(retry).toHaveFocus();
  expect(retry).not.toBeDisabled();
  await act(async () => deliver(jsonResponse({ items: [run(ID, FRESH_RUN)] })));
  await screen.findByText(FRESH_RUN);
  expect(screen.getByRole('button', { name: '重新读取任务记录' })).toBe(retry);
  expect(retry).toHaveFocus();
  expect(screen.queryByText(ORIGINAL_RUN)).toBeNull();
  expect(screen.getByText('最多显示最近20条任务，每分钟更新；不代表完整运行历史。')).toBeVisible();
});

it('remembers only expansion intent and reads a fresh limit20 result on each real mount', async () => {
  let runCalls = 0;
  const fetch = vi.fn(async (input: RequestInfo | URL) => {
    if (String(input).includes('collection-status')) return jsonResponse(STATUS);
    runCalls += 1;
    return jsonResponse({ items: [run(ID, runCalls === 1 ? ORIGINAL_RUN : FRESH_RUN)] });
  });
  vi.stubGlobal('fetch', fetch);
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false, gcTime: Infinity } },
  });
  const first = render(remembered(client));
  fireEvent.click(screen.getByRole('button', { name: '展开运行信息' }));
  await screen.findByText(ORIGINAL_RUN);
  first.unmount();
  render(remembered(client));
  expect(screen.getByRole('button', { name: '收起运行信息' })).toHaveAttribute(
    'aria-expanded',
    'true',
  );
  expect(screen.queryByText(ORIGINAL_RUN)).toBeNull();
  await screen.findByText(FRESH_RUN);
  expect(runCalls).toBe(2);
  for (const [input] of fetch.mock.calls.filter(([input]) => String(input).includes('/runs?'))) {
    const url = new URL(String(input), 'http://localhost');
    expect([...url.searchParams]).toEqual([
      ['instrument_id', ID],
      ['limit', '20'],
    ]);
  }
  expect(JSON.parse(sessionStorage.getItem('laicai.market-query-intents.v1')!)).toEqual({
    version: 1,
    items: { [`real:${ID}`]: { 'etf.collection-runs': true } },
  });
});

it('retains one reader through Activity while cleanup cancels only its pending runs request', async () => {
  let deliver!: (value: Response) => void;
  const pending = new Promise<Response>((resolve) => (deliver = resolve));
  let signal: AbortSignal | undefined;
  let calls = 0;
  vi.stubGlobal(
    'fetch',
    vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      if (String(input).includes('collection-status')) return jsonResponse(STATUS);
      calls += 1;
      if (calls === 2) {
        signal = init!.signal as AbortSignal;
        return pending;
      }
      return jsonResponse({ items: [run()] });
    }),
  );
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false, gcTime: Infinity } },
  });
  const view = render(remembered(client));
  fireEvent.click(screen.getByRole('button', { name: '展开运行信息' }));
  await screen.findByText(ORIGINAL_RUN);
  const original = client.getQueryCache().findAll({ queryKey: family() });
  const refetch = client.refetchQueries({ queryKey: family(), type: 'active' });
  await waitFor(() => expect(signal).toBeDefined());
  view.rerender(remembered(client, true));
  await waitFor(() => expect(signal!.aborted).toBe(true));
  await act(async () => {
    deliver(jsonResponse({ items: [run(ID, FRESH_RUN)] }));
    await refetch;
  });
  view.rerender(remembered(client));
  await screen.findByText(ORIGINAL_RUN);
  expect(screen.queryByText(FRESH_RUN)).toBeNull();
  expect(client.getQueryCache().findAll({ queryKey: family() })).toEqual(original);
  expect(calls).toBe(2);
});

it('does not cancel a pending shared status request when Activity hides its own runs reader', async () => {
  let statusSignal: AbortSignal | undefined, runsSignal: AbortSignal | undefined;
  let deliverStatus!: (value: Response) => void, deliverRuns!: (value: Response) => void;
  const statusPending = new Promise<Response>((resolve) => (deliverStatus = resolve));
  const runsPending = new Promise<Response>((resolve) => (deliverRuns = resolve));
  vi.stubGlobal(
    'fetch',
    vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      if (String(input).includes('collection-status')) {
        statusSignal = init!.signal as AbortSignal;
        return statusPending;
      }
      runsSignal = init!.signal as AbortSignal;
      return runsPending;
    }),
  );
  function VisibleStatus() {
    const query = useQuery({
      queryKey: ['service', 'v1', 'collection-status'],
      queryFn: ({ signal }) => getCollectionStatus(signal),
      retry: false,
    });
    return <p>{query.data ? '共享状态已读取' : '共享状态等待中'}</p>;
  }
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  const content = (hidden: boolean) => (
    <QueryClientProvider client={client}>
      <Activity mode={hidden ? 'hidden' : 'visible'}>
        <CollectionStatus id={ID} />
      </Activity>
      <VisibleStatus />
    </QueryClientProvider>
  );
  const view = render(content(false));
  fireEvent.click(screen.getByRole('button', { name: '展开运行信息' }));
  await waitFor(() => expect(runsSignal).toBeDefined());
  view.rerender(content(true));
  await waitFor(() => expect(runsSignal!.aborted).toBe(true));
  expect(statusSignal!.aborted).toBe(false);
  await act(async () => {
    deliverStatus(jsonResponse(STATUS));
    deliverRuns(jsonResponse({ items: [run()] }));
  });
  await screen.findByText('共享状态已读取');
  expect(
    client
      .getQueryCache()
      .findAll({ queryKey: family() })
      .every((q) => !q.state.data),
  ).toBe(true);
});

it('marks only an expanded initial global status or runs layout as pending', async () => {
  let deliver!: (value: Response) => void;
  const pending = new Promise<Response>((resolve) => (deliver = resolve));
  vi.stubGlobal(
    'fetch',
    vi.fn(async (input: RequestInfo | URL) =>
      String(input).includes('collection-status') ? pending : jsonResponse({ items: [] }),
    ),
  );
  const view = mount();
  const panel = screen.getByRole('region', { name: '自动观察运行状态' });
  expect(panel).toHaveAttribute('id', 'real-collection');
  expect(panel.querySelector('[data-market-layout-pending]')).toBeNull();
  fireEvent.click(screen.getByRole('button', { name: '展开运行信息' }));
  const toggle = screen.getByRole('button', { name: '收起运行信息' });
  expect(toggle).toHaveAttribute('data-market-collection-reading-start', '');
  await screen.findByText('尚无运行记录。');
  expect(panel.querySelector('[data-market-layout-pending="true"]')).not.toBeNull();
  expect(view.client.getQueryState(['service', 'v1', 'collection-status'])?.status).toBe('pending');
  await act(async () => deliver(jsonResponse(STATUS)));
  await screen.findByText('品种与日历待就绪');
  expect(panel.querySelector('[data-market-layout-pending]')).toBeNull();
  toggle.focus();
  fireEvent.click(toggle);
  expect(toggle).toHaveFocus();
  expect(toggle).not.toHaveAttribute('data-market-collection-reading-start');
});

it.each([false, true])(
  'returns removed run focus to the toggle only when still inside withdrawn content (outside=%s)',
  async (outside) => {
    let refused = false;
    vi.stubGlobal(
      'fetch',
      vi.fn(async (input: RequestInfo | URL) =>
        String(input).includes('collection-status')
          ? jsonResponse(STATUS)
          : refused
            ? jsonResponse({}, 403)
            : jsonResponse({ items: [run()] }),
      ),
    );
    const { client } = mount();
    fireEvent.click(screen.getByRole('button', { name: '展开运行信息' }));
    const code = await screen.findByText(ORIGINAL_RUN);
    code.tabIndex = 0;
    code.focus();
    const outer = screen.getByRole('button', { name: '收起运行信息' });
    const elsewhere = screen.getByRole('button', { name: '其他模块操作' });
    if (outside) elsewhere.focus();
    const focus = vi.spyOn(outer, 'focus');
    refused = true;
    await act(() => client.refetchQueries({ queryKey: family(), type: 'active' }));
    await screen.findByRole('alert');
    expect(screen.queryByText(ORIGINAL_RUN)).toBeNull();
    if (outside) {
      expect(elsewhere).toHaveFocus();
      expect(focus).not.toHaveBeenCalled();
    } else {
      expect(outer).toHaveFocus();
      expect(focus).toHaveBeenCalledWith({ preventScroll: true });
    }
  },
);

it('ignores an aborted old 403 after a new remembered reader has admitted its own result', async () => {
  let deliver!: (value: Response) => void;
  const pending = new Promise<Response>((resolve) => (deliver = resolve));
  let oldSignal: AbortSignal | undefined;
  let calls = 0;
  vi.stubGlobal(
    'fetch',
    vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      if (String(input).includes('collection-status')) return jsonResponse(STATUS);
      calls += 1;
      if (calls === 1) {
        oldSignal = init!.signal as AbortSignal;
        return pending;
      }
      return jsonResponse({ items: [run(ID, FRESH_RUN)] });
    }),
  );
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  const first = render(remembered(client));
  fireEvent.click(screen.getByRole('button', { name: '展开运行信息' }));
  await waitFor(() => expect(oldSignal).toBeDefined());
  first.unmount();
  expect(oldSignal!.aborted).toBe(true);
  render(remembered(client));
  await screen.findByText(FRESH_RUN);
  await act(async () => deliver(jsonResponse({}, 403)));
  expect(screen.getByText(FRESH_RUN)).toBeVisible();
  expect(screen.queryByRole('alert')).toBeNull();
  expect(calls).toBe(2);
});

it('persists closure and performs no task read when a new mount starts closed', async () => {
  let calls = 0;
  vi.stubGlobal(
    'fetch',
    vi.fn(async (input: RequestInfo | URL) => {
      if (String(input).includes('collection-status')) return jsonResponse(STATUS);
      calls += 1;
      return jsonResponse({ items: [run()] });
    }),
  );
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  const first = render(remembered(client));
  fireEvent.click(screen.getByRole('button', { name: '展开运行信息' }));
  await screen.findByText(ORIGINAL_RUN);
  const toggle = screen.getByRole('button', { name: '收起运行信息' });
  toggle.focus();
  fireEvent.click(toggle);
  expect(toggle).toHaveFocus();
  first.unmount();
  render(remembered(client));
  expect(screen.getByRole('button', { name: '展开运行信息' })).toHaveAttribute(
    'aria-expanded',
    'false',
  );
  expect(screen.queryByText(ORIGINAL_RUN)).toBeNull();
  expect(calls).toBe(1);
  expect(JSON.parse(sessionStorage.getItem('laicai.market-query-intents.v1')!)).toEqual({
    version: 1,
    items: { [`real:${ID}`]: { 'etf.collection-runs': false } },
  });
});

it('does not expose the previous instrument while the same component reads a different identity', async () => {
  let deliver!: (value: Response) => void;
  const pending = new Promise<Response>((resolve) => (deliver = resolve));
  const otherId = 'TEST:COLLECTION_OTHER';
  vi.stubGlobal(
    'fetch',
    vi.fn(async (input: RequestInfo | URL) => {
      if (String(input).includes('collection-status')) return jsonResponse(STATUS);
      return new URL(String(input), 'http://localhost').searchParams.get('instrument_id') === ID
        ? jsonResponse({ items: [run()] })
        : pending;
    }),
  );
  const view = mount();
  fireEvent.click(screen.getByRole('button', { name: '展开运行信息' }));
  await screen.findByText(ORIGINAL_RUN);
  view.update(otherId);
  expect(screen.queryByText(ORIGINAL_RUN)).toBeNull();
  await act(async () => deliver(jsonResponse({ items: [run(otherId, FRESH_RUN)] })));
  await screen.findByText(FRESH_RUN);
  expect(view.client.getQueryData([...family(), 'unrelated'])).toBeUndefined();
});

it('keeps the original single minute poll while open and stops only task polling after closure', async () => {
  vi.useFakeTimers();
  const fetch = vi.fn(async (input: RequestInfo | URL) =>
    jsonResponse(String(input).includes('collection-status') ? STATUS : { items: [run()] }),
  );
  vi.stubGlobal('fetch', fetch);
  mount();
  await act(async () => vi.advanceTimersByTimeAsync(1));
  fireEvent.click(screen.getByRole('button', { name: '展开运行信息' }));
  await act(async () => vi.advanceTimersByTimeAsync(1));
  const counts = () => ({
    status: fetch.mock.calls.filter(([input]) => String(input).includes('collection-status'))
      .length,
    runs: fetch.mock.calls.filter(([input]) => String(input).includes('/runs?')).length,
  });
  expect(counts()).toEqual({ status: 1, runs: 1 });
  await act(async () => vi.advanceTimersByTimeAsync(60_001));
  expect(counts()).toEqual({ status: 2, runs: 2 });
  fireEvent.click(screen.getByRole('button', { name: '收起运行信息' }));
  await act(async () => vi.advanceTimersByTimeAsync(60_001));
  expect(counts()).toEqual({ status: 3, runs: 2 });
});

it('labels retained mutable results as checking rather than current while their update is pending', async () => {
  let updating = false;
  let deliverStatus!: (value: Response) => void, deliverRuns!: (value: Response) => void;
  const statusPending = new Promise<Response>((resolve) => (deliverStatus = resolve));
  const runsPending = new Promise<Response>((resolve) => (deliverRuns = resolve));
  const online = {
    ...STATUS,
    status: 'configured',
    reason_code: null,
    worker_status: 'online',
    worker_last_scan: '2026-10-20T10:00:00Z',
  };
  vi.stubGlobal(
    'fetch',
    vi.fn(async (input: RequestInfo | URL) =>
      String(input).includes('collection-status')
        ? updating
          ? statusPending
          : jsonResponse(online)
        : updating
          ? runsPending
          : jsonResponse({ items: [run()] }),
    ),
  );
  const { client } = mount();
  fireEvent.click(screen.getByRole('button', { name: '展开运行信息' }));
  await screen.findByText(ORIGINAL_RUN);
  expect(screen.getByText('后台扫描正常')).toBeVisible();
  updating = true;
  let refresh!: Promise<void>;
  act(() => {
    refresh = client.refetchQueries({ queryKey: ['service', 'v1'], type: 'active' });
  });
  expect(await screen.findByText('正在核对最新任务，暂保留上次记录。')).toBeVisible();
  expect(screen.getByText('正在更新后台扫描状态，暂保留上次结果')).toHaveAttribute(
    'data-status',
    'unknown',
  );
  expect(screen.queryByText('后台扫描正常')).toBeNull();
  expect(screen.getByText(ORIGINAL_RUN)).toBeVisible();
  expect(document.querySelector('[data-market-layout-pending]')).toBeNull();
  await act(async () => {
    deliverStatus(jsonResponse(online));
    deliverRuns(jsonResponse({ items: [run(ID, FRESH_RUN)] }));
    await refresh;
  });
  await screen.findByText(FRESH_RUN);
  expect(screen.getByText('后台扫描正常')).toBeVisible();
  expect(screen.queryByText('正在核对最新任务，暂保留上次记录。')).toBeNull();
});
