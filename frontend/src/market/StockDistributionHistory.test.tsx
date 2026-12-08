import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { Activity } from 'react';
import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { StockDistributionHistory } from './StockDistributionHistory';
import { StockMarket } from './StockMarket';
import { STOCK_QUERY_ID, stockQueryKey } from './stock-distribution-query-api';
import { emptyQueryFixture, queryFixture } from './stock-distribution-query.test-support';
import { STOCK_TEST_INSTRUMENT, stockUnavailable } from './stock-profile.test-support';
import { MarketQueryIntentProvider } from './market-query-intents';
import {
  MARKET_QUERY_READING_FOCUS_EVENT,
  type MarketQueryReadingFocus,
} from './market-query-reading-focus';

// This query-history suite keeps its original reader/request boundary.
vi.mock('./StockCashEvidence', () => ({ StockCashEvidence: () => null }));

vi.mock('./use-stock-profile-refresh', () => ({
  useStockProfileRefresh: () => ({
    query: { isFetching: false, isError: false, refetch: vi.fn() },
    response: undefined,
    expired: false,
  }),
}));
const focusListeners: (() => void)[] = [];
beforeEach(() => sessionStorage.clear());
afterEach(() => {
  focusListeners.splice(0).forEach((remove) => remove());
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
  sessionStorage.clear();
});
const json = (body: unknown, status = 200) => new Response(JSON.stringify(body), { status });
function mount() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  const view = (disabled: boolean, id = STOCK_QUERY_ID) => (
    <QueryClientProvider client={client}>
      <StockDistributionHistory instrumentId={id} disabled={disabled} />
      <p>其他模块保持可用</p>
    </QueryClientProvider>
  );
  const result = render(view(false));
  return {
    client,
    ...result,
    update: (disabled: boolean, id?: string) => result.rerender(view(disabled, id)),
  };
}
function expand() {
  const details = screen.getByText('展开查询所得历史').closest('details')!;
  act(() => {
    details.open = true;
    fireEvent(details, new Event('toggle'));
  });
}
function collapse() {
  const details = screen.getByText('展开查询所得历史').closest('details')!;
  act(() => {
    details.open = false;
    fireEvent(details, new Event('toggle'));
  });
}
const history = () => screen.getByRole('region', { name: '独立分红查询历史' });
function readingFocusMessages() {
  const messages: { message: MarketQueryReadingFocus; rows: number; error: boolean }[] = [];
  const listener = (event: Event) => {
    messages.push({
      message: (event as CustomEvent<MarketQueryReadingFocus>).detail,
      rows: document.querySelectorAll('.stock-query-row').length,
      error: screen.queryByRole('alert') !== null,
    });
  };
  window.addEventListener(MARKET_QUERY_READING_FOCUS_EVENT, listener);
  focusListeners.push(() => window.removeEventListener(MARKET_QUERY_READING_FOCUS_EVENT, listener));
  return messages;
}
function intentView(client: QueryClient, hidden = false) {
  return (
    <QueryClientProvider client={client}>
      <MarketQueryIntentProvider scope="real" instrumentId={STOCK_QUERY_ID}>
        <Activity mode={hidden ? 'hidden' : 'visible'}>
          <StockDistributionHistory instrumentId={STOCK_QUERY_ID} />
        </Activity>
      </MarketQueryIntentProvider>
    </QueryClientProvider>
  );
}
describe('same-page independent stock query history', () => {
  it('only reads on expansion and keeps pages fixed, dates, full amount and raw evidence', async () => {
    const first = queryFixture({ cash: '1.1234567890120000', sameDate: true });
    const second = queryFixture({ offset: 5, cash: '1.1234567890120000', sameDate: true });
    const fetch = vi.fn(async (url: string | URL | Request) =>
      json(String(url).includes('cursor=') ? second : first),
    );
    vi.stubGlobal('fetch', fetch);
    mount();
    expect(fetch).not.toHaveBeenCalled();
    expand();
    await screen.findByText('已读 5 / 查询 9 条');
    expect(history().querySelectorAll('article')).toHaveLength(5);
    expect(within(history()).getAllByText('1.123456789012')).toHaveLength(5);
    fireEvent.click(screen.getByRole('button', { name: '继续读取本批记录' }));
    await screen.findByText('已读 9 / 查询 9 条');
    expect(history().querySelectorAll('article')).toHaveLength(9);
    expect(screen.queryByRole('button', { name: '继续读取本批记录' })).toBeNull();
    expect(history()).toHaveTextContent('本次固定查询已列全');
    expect(history()).toHaveTextContent('不代表完整经济历史');
    expect(history()).toHaveTextContent('实施与支付状态未核验');
    expect(history()).toHaveTextContent(first.context.receipt_id);
    expect(history()).toHaveTextContent('A_AFTR_TAX_DIV');
    expect(history()).toHaveTextContent('1.2345或0.9876');
    expect(fetch).toHaveBeenCalledTimes(2);
    const url = new URL(String(fetch.mock.calls[1][0]), 'http://localhost');
    expect(url.searchParams.get('cursor')).toBe(first.next_cursor);
    expect(screen.getByText('其他模块保持可用')).toBeVisible();
  });
  it('refreshes the whole context instead of appending a new batch to old records', async () => {
    const first = queryFixture();
    const next = queryFixture({ offset: 5 });
    const fresh = queryFixture({ cash: '2.34570', seconds: 60 });
    const fetch = vi
      .fn()
      .mockResolvedValueOnce(json(first))
      .mockResolvedValueOnce(json(next))
      .mockResolvedValueOnce(json(fresh));
    vi.stubGlobal('fetch', fetch);
    mount();
    expand();
    await screen.findByText('已读 5 / 查询 9 条');
    fireEvent.click(screen.getByRole('button', { name: '继续读取本批记录' }));
    await screen.findByText('已读 9 / 查询 9 条');
    fireEvent.click(screen.getByRole('button', { name: '重新读取查询' }));
    await screen.findByText('已读 5 / 查询 9 条');
    expect(within(history()).queryByText('1.2345')).toBeNull();
    expect(within(history()).getAllByText('2.3457')).toHaveLength(5);
    expect(String(fetch.mock.calls[2][0])).not.toContain('cursor=');
  });
  it('keeps dated read pages on a transient append failure and retries the same fixed cursor', async () => {
    const first = queryFixture(),
      next = queryFixture({ offset: 5 });
    const fetch = vi
      .fn()
      .mockResolvedValueOnce(json(first))
      .mockResolvedValueOnce(json({}, 503))
      .mockResolvedValueOnce(json(next));
    vi.stubGlobal('fetch', fetch);
    mount();
    expand();
    await screen.findByText('已读 5 / 查询 9 条');
    fireEvent.click(screen.getByRole('button', { name: '继续读取本批记录' }));
    expect(await screen.findByRole('alert')).toHaveTextContent('后续页尚未加载完成');
    expect(history().querySelectorAll('article')).toHaveLength(5);
    fireEvent.click(screen.getByRole('button', { name: '重试本批下一页' }));
    await screen.findByText('已读 9 / 查询 9 条');
    expect(fetch.mock.calls[1][0]).toBe(fetch.mock.calls[2][0]);
  });
  it.each([403, 404, 409, 'invalid'] as const)(
    'withdraws all old pages on %s, without affecting other cache families',
    async (status) => {
      const bad = queryFixture({ offset: 5 });
      Object.assign(bad.items[0], { status: 'implemented' });
      const fetch = vi
        .fn()
        .mockResolvedValueOnce(json(queryFixture()))
        .mockResolvedValueOnce(status === 'invalid' ? json(bad) : json({}, status));
      vi.stubGlobal('fetch', fetch);
      const { client } = mount();
      client.setQueryData(['unrelated'], { intact: true });
      expand();
      await screen.findByText('已读 5 / 查询 9 条');
      fireEvent.click(screen.getByRole('button', { name: '继续读取本批记录' }));
      await screen.findByRole('alert');
      await waitFor(() => expect(history().querySelectorAll('article')).toHaveLength(0));
      expect(client.getQueryData(['unrelated'])).toEqual({ intact: true });
      expect(
        client
          .getQueryCache()
          .findAll({ queryKey: stockQueryKey(STOCK_QUERY_ID) })
          .every((q) => q.state.data === undefined),
      ).toBe(true);
    },
  );
  it('clears pending and old pages on display withdrawal; an ignored abort cannot revive them', async () => {
    let deliver!: (response: Response) => void;
    const pending = new Promise<Response>((resolve) => {
      deliver = resolve;
    });
    const fetch = vi.fn().mockResolvedValueOnce(json(queryFixture())).mockReturnValueOnce(pending);
    vi.stubGlobal('fetch', fetch);
    const { update, client } = mount();
    expand();
    await screen.findByText('已读 5 / 查询 9 条');
    fireEvent.click(screen.getByRole('button', { name: '继续读取本批记录' }));
    await waitFor(() => expect(fetch).toHaveBeenCalledTimes(2));
    update(true);
    await screen.findByText('查询展示已停用；历史未删除，本页不再展示。');
    await act(async () => {
      deliver(json(queryFixture({ offset: 5 })));
      await pending;
    });
    expect(history().querySelectorAll('article')).toHaveLength(0);
    expect(
      client
        .getQueryCache()
        .findAll({ queryKey: stockQueryKey(STOCK_QUERY_ID) })
        .every((q) => q.state.data === undefined),
    ).toBe(true);
  });
  it('does not call an unsupported identity or expose old rows when selection changes', async () => {
    const fetch = vi.fn(async () => json(queryFixture()));
    vi.stubGlobal('fetch', fetch);
    const { update } = mount();
    expand();
    await screen.findByText('已读 5 / 查询 9 条');
    update(false, 'XSHG:510300');
    await screen.findByRole('alert');
    expect(history().querySelectorAll('article')).toHaveLength(0);
    expect(fetch).toHaveBeenCalledTimes(1);
  });
  it('keeps a truthful empty state, not a successful zero-record history', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn(async () => json(emptyQueryFixture())),
    );
    mount();
    expand();
    await screen.findByText('尚未保存独立分红查询；空列表不代表无分红或完整历史。');
    expect(history()).not.toHaveTextContent('本次固定查询已列全');
  });
  it('works independently when the seven-source profile has not been collected', async () => {
    const fetch = vi.fn(async (url: string | URL | Request) =>
      json(String(url).includes('/stock-distributions?') ? queryFixture() : stockUnavailable()),
    );
    vi.stubGlobal('fetch', fetch);
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    render(
      <QueryClientProvider client={client}>
        <StockMarket instrument={STOCK_TEST_INSTRUMENT} />
      </QueryClientProvider>,
    );
    await screen.findByText('股票资料尚未就绪');
    expect(fetch).toHaveBeenCalledTimes(1);
    expand();
    await screen.findByText('已读 5 / 查询 9 条');
    expect(screen.queryByText('1,324.97')).toBeNull();
    expect(fetch).toHaveBeenCalledTimes(2);
  });

  it('keeps the appended control and keyboard focus when its final page completes', async () => {
    const fetch = vi
      .fn()
      .mockResolvedValueOnce(json(queryFixture()))
      .mockResolvedValueOnce(json(queryFixture({ offset: 5 })));
    vi.stubGlobal('fetch', fetch);
    mount();
    expand();
    await screen.findByText('已读 5 / 查询 9 条');
    const append = screen.getByRole('button', { name: '继续读取本批记录' });
    append.focus();
    fireEvent.click(append);
    await screen.findByText('已读 9 / 查询 9 条');
    const completed = screen.getByRole('button', { name: '已读完本批记录' });
    expect(completed).toBe(append);
    expect(completed).toHaveFocus();
    expect(completed).not.toBeDisabled();
    expect(completed).toHaveAttribute('aria-disabled', 'true');
    expect(completed).toHaveAttribute('tabindex', '-1');
    fireEvent.click(completed);
    expect(fetch).toHaveBeenCalledTimes(2);
  });

  it('uses the same focused append control for a transient failure and its exact-cursor retry', async () => {
    const fetch = vi
      .fn()
      .mockResolvedValueOnce(json(queryFixture()))
      .mockResolvedValueOnce(json({}, 503))
      .mockResolvedValueOnce(json(queryFixture({ offset: 5 })));
    vi.stubGlobal('fetch', fetch);
    mount();
    expand();
    await screen.findByText('已读 5 / 查询 9 条');
    const append = screen.getByRole('button', { name: '继续读取本批记录' });
    append.focus();
    fireEvent.click(append);
    await screen.findByRole('alert');
    const retry = screen.getByRole('button', { name: '重试本批下一页' });
    expect(retry).toBe(append);
    expect(retry).toHaveFocus();
    expect(history().querySelectorAll('article')).toHaveLength(5);
    fireEvent.click(retry);
    await screen.findByText('已读 9 / 查询 9 条');
    expect(screen.getByRole('button', { name: '已读完本批记录' })).toBe(append);
    expect(append).toHaveFocus();
    expect(fetch.mock.calls[1][0]).toBe(fetch.mock.calls[2][0]);
  });

  it('cancels only its closed pending append, preserves its prefix, and ignores a late result', async () => {
    let deliver!: (response: Response) => void;
    const pending = new Promise<Response>((resolve) => {
      deliver = resolve;
    });
    const signals: AbortSignal[] = [];
    const fetch = vi.fn(async (_url: RequestInfo | URL, init?: RequestInit) => {
      signals.push(init!.signal as AbortSignal);
      if (signals.length === 2) return pending;
      return json(queryFixture(signals.length === 1 ? {} : { offset: 5 }));
    });
    vi.stubGlobal('fetch', fetch);
    const { client } = mount();
    client.setQueryData(['unrelated'], { intact: true });
    expand();
    await screen.findByText('已读 5 / 查询 9 条');
    fireEvent.click(screen.getByRole('button', { name: '继续读取本批记录' }));
    await waitFor(() => expect(fetch).toHaveBeenCalledTimes(2));
    collapse();
    await waitFor(() => expect(signals[1].aborted).toBe(true));
    expect(screen.queryByRole('region', { name: '独立分红查询历史' })).toBeNull();
    await act(async () => {
      deliver(json(queryFixture({ offset: 5 })));
      await pending;
    });
    expand();
    await screen.findByText('已读 5 / 查询 9 条');
    expect(history().querySelectorAll('article')).toHaveLength(5);
    expect(screen.queryByRole('button', { name: '已读完本批记录' })).toBeNull();
    expect(fetch).toHaveBeenCalledTimes(2);
    fireEvent.click(screen.getByRole('button', { name: '继续读取本批记录' }));
    await screen.findByText('已读 9 / 查询 9 条');
    expect(fetch.mock.calls[1][0]).toBe(fetch.mock.calls[2][0]);
    expect(client.getQueryData(['unrelated'])).toEqual({ intact: true });
  });

  it.each([false, true])(
    'returns withdrawn content focus to its summary only when focus remains inside (outside=%s)',
    async (outside) => {
      vi.stubGlobal(
        'fetch',
        vi.fn(async () => json(queryFixture())),
      );
      const { update } = mount();
      expand();
      await screen.findByText('已读 5 / 查询 9 条');
      const outer = screen.getByText('展开查询所得历史').closest('summary')!,
        focused = history().querySelector<HTMLElement>('.stock-query-raw > summary')!;
      focused.focus();
      const outsideTarget = screen.getByText('其他模块保持可用');
      outsideTarget.tabIndex = 0;
      if (outside) outsideTarget.focus();
      const focus = vi.spyOn(outer, 'focus');
      update(true);
      await screen.findByText('查询展示已停用；历史未删除，本页不再展示。');
      expect(history().querySelectorAll('article')).toHaveLength(0);
      if (outside) {
        expect(outsideTarget).toHaveFocus();
        expect(focus).not.toHaveBeenCalled();
      } else {
        expect(outer).toHaveFocus();
        expect(focus).toHaveBeenCalledWith({ preventScroll: true });
      }
    },
  );

  it('does not add a completed append control to an initially single-page query', async () => {
    const fetch = vi.fn(async () => json(queryFixture({ total: 5 })));
    vi.stubGlobal('fetch', fetch);
    mount();
    expand();
    await screen.findByText('已读 5 / 查询 5 条');
    expect(screen.queryByRole('button', { name: '继续读取本批记录' })).toBeNull();
    expect(screen.queryByRole('button', { name: '已读完本批记录' })).toBeNull();
    expect(fetch).toHaveBeenCalledTimes(1);
  });

  it('restores only the query intent on remount and reads a fresh first page rather than old nine rows', async () => {
    const fetch = vi
      .fn()
      .mockResolvedValueOnce(json(queryFixture()))
      .mockResolvedValueOnce(json(queryFixture({ offset: 5 })))
      .mockResolvedValueOnce(json(queryFixture({ cash: '2.34570', seconds: 60 })));
    vi.stubGlobal('fetch', fetch);
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    const first = render(intentView(client));
    expect(fetch).not.toHaveBeenCalled();
    expand();
    await screen.findByText('已读 5 / 查询 9 条');
    fireEvent.click(screen.getByRole('button', { name: '继续读取本批记录' }));
    await screen.findByText('已读 9 / 查询 9 条');
    first.unmount();
    render(intentView(client));
    expect(screen.queryByText('已读 9 / 查询 9 条')).toBeNull();
    await screen.findByText('已读 5 / 查询 9 条');
    expect(within(history()).getAllByText('2.3457')).toHaveLength(5);
    expect(within(history()).queryByText('1.2345', { exact: true })).toBeNull();
    expect(fetch).toHaveBeenCalledTimes(3);
    expect(String(fetch.mock.calls[2][0])).not.toContain('cursor=');
    expect(JSON.parse(sessionStorage.getItem('laicai.market-query-intents.v1')!)).toEqual({
      version: 1,
      items: { [`real:${STOCK_QUERY_ID}`]: { 'stock.distribution-history': true } },
    });
  });

  it('persists explicit closure without reading on the next mount', async () => {
    const fetch = vi.fn(async () => json(queryFixture()));
    vi.stubGlobal('fetch', fetch);
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    const first = render(intentView(client));
    expand();
    await screen.findByText('已读 5 / 查询 9 条');
    collapse();
    first.unmount();
    render(intentView(client));
    expect(screen.getByText('展开查询所得历史').closest('details')).not.toHaveAttribute('open');
    expect(screen.queryByRole('region', { name: '独立分红查询历史' })).toBeNull();
    expect(fetch).toHaveBeenCalledTimes(1);
  });

  it('keeps one reader epoch and its admitted prefix through Activity hide and show', async () => {
    const fetch = vi.fn(async () => json(queryFixture()));
    vi.stubGlobal('fetch', fetch);
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    const view = render(intentView(client));
    expand();
    await screen.findByText('已读 5 / 查询 9 条');
    const original = client.getQueryCache().findAll({ queryKey: stockQueryKey(STOCK_QUERY_ID) });
    expect(original).toHaveLength(1);
    view.rerender(intentView(client, true));
    view.rerender(intentView(client));
    await screen.findByText('已读 5 / 查询 9 条');
    expect(fetch).toHaveBeenCalledTimes(1);
    expect(client.getQueryCache().findAll({ queryKey: stockQueryKey(STOCK_QUERY_ID) })).toEqual(
      original,
    );
  });

  it('does not treat an Activity-cancelled append with reverted cached success as a completed page', async () => {
    let deliver!: (response: Response) => void;
    const pending = new Promise<Response>((resolve) => {
      deliver = resolve;
    });
    let appendSignal: AbortSignal | undefined;
    let calls = 0;
    const fetch = vi.fn(async (_url: RequestInfo | URL, init?: RequestInit) => {
      calls += 1;
      if (calls === 2) {
        appendSignal = init!.signal as AbortSignal;
        return pending;
      }
      return json(queryFixture(calls === 1 ? {} : { offset: 5 }));
    });
    vi.stubGlobal('fetch', fetch);
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    const view = render(intentView(client));
    expand();
    await screen.findByText('已读 5 / 查询 9 条');
    fireEvent.click(screen.getByRole('button', { name: '继续读取本批记录' }));
    await waitFor(() => expect(appendSignal).toBeDefined());
    view.rerender(intentView(client, true));
    await waitFor(() => expect(appendSignal!.aborted).toBe(true));
    await act(async () => {
      deliver(json(queryFixture({ offset: 5 })));
      await pending;
    });
    view.rerender(intentView(client));
    await screen.findByText('已读 5 / 查询 9 条');
    expect(screen.queryByRole('button', { name: '已读完本批记录' })).toBeNull();
    expect(fetch).toHaveBeenCalledTimes(2);
    fireEvent.click(screen.getByRole('button', { name: '继续读取本批记录' }));
    await screen.findByText('已读 9 / 查询 9 条');
    expect(fetch.mock.calls[1][0]).toBe(fetch.mock.calls[2][0]);
  });

  it('cannot let an unmounted reader late refusal withdraw a new restored reader', async () => {
    let deliver!: (response: Response) => void;
    const pending = new Promise<Response>((resolve) => {
      deliver = resolve;
    });
    let oldSignal: AbortSignal | undefined;
    let calls = 0;
    const fetch = vi.fn(async (_url: RequestInfo | URL, init?: RequestInit) => {
      calls += 1;
      if (calls === 1) {
        oldSignal = init!.signal as AbortSignal;
        return pending;
      }
      return json(queryFixture({ cash: '2.34570', seconds: 60 }));
    });
    vi.stubGlobal('fetch', fetch);
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    const first = render(intentView(client));
    expand();
    await waitFor(() => expect(oldSignal).toBeDefined());
    expect(history().querySelector('[data-market-layout-pending="true"]')).not.toBeNull();
    expect(screen.getByText('展开查询所得历史').closest('summary')).toHaveAttribute(
      'data-market-query-reading-start',
      '',
    );
    first.unmount();
    expect(oldSignal!.aborted).toBe(true);
    render(intentView(client));
    await screen.findByText('已读 5 / 查询 9 条');
    await act(async () => {
      deliver(json({}, 403));
      await pending;
    });
    expect(within(history()).getAllByText('2.3457')).toHaveLength(5);
    expect(screen.queryByRole('alert')).toBeNull();
    expect(fetch).toHaveBeenCalledTimes(2);
  });

  it('settles focused append visibility only after a genuinely new page has rendered', async () => {
    let deliver!: (response: Response) => void;
    const pending = new Promise<Response>((resolve) => {
      deliver = resolve;
    });
    vi.stubGlobal(
      'fetch',
      vi.fn().mockResolvedValueOnce(json(queryFixture())).mockReturnValueOnce(pending),
    );
    const messages = readingFocusMessages();
    mount();
    expand();
    await screen.findByText('已读 5 / 查询 9 条');
    const append = screen.getByRole('button', { name: '继续读取本批记录' });
    append.focus();
    fireEvent.click(append);
    expect(messages.map(({ message }) => message.phase)).toEqual(['start']);
    expect(messages[0].rows).toBe(5);
    expect(messages[0].message.control).toBe(append);
    await act(async () => {
      deliver(json(queryFixture({ offset: 5 })));
      await pending;
    });
    await screen.findByText('已读 9 / 查询 9 条');
    expect(messages.map(({ message }) => message.phase)).toEqual(['start', 'settled']);
    expect(messages[1].rows).toBe(9);
    expect(messages[1].message.token).toBe(messages[0].message.token);
    expect(messages[1].message.control).toBe(append);
    expect(append).toHaveFocus();
    fireEvent.click(append);
    expect(messages).toHaveLength(2);
  });

  it('settles a focused append failure after its notice renders and gives its retry a new token', async () => {
    vi.stubGlobal(
      'fetch',
      vi
        .fn()
        .mockResolvedValueOnce(json(queryFixture()))
        .mockResolvedValueOnce(json({}, 503))
        .mockResolvedValueOnce(json(queryFixture({ offset: 5 }))),
    );
    const messages = readingFocusMessages();
    mount();
    expand();
    await screen.findByText('已读 5 / 查询 9 条');
    const append = screen.getByRole('button', { name: '继续读取本批记录' });
    append.focus();
    fireEvent.click(append);
    await screen.findByRole('alert');
    expect(messages.map(({ message }) => message.phase)).toEqual(['start', 'settled']);
    expect(messages[1].error).toBe(true);
    expect(messages[1].rows).toBe(5);
    expect(messages[1].message.token).toBe(messages[0].message.token);
    fireEvent.click(screen.getByRole('button', { name: '重试本批下一页' }));
    await screen.findByText('已读 9 / 查询 9 条');
    expect(messages.map(({ message }) => message.phase)).toEqual([
      'start',
      'settled',
      'start',
      'settled',
    ]);
    expect(messages[2].message.token).not.toBe(messages[0].message.token);
    expect(messages[3].message.token).toBe(messages[2].message.token);
    expect(messages[3].rows).toBe(9);
    expect(append).toHaveFocus();
  });

  it('does not request append visibility for a click while focus is outside its control', async () => {
    vi.stubGlobal(
      'fetch',
      vi
        .fn()
        .mockResolvedValueOnce(json(queryFixture()))
        .mockResolvedValueOnce(json(queryFixture({ offset: 5 }))),
    );
    const messages = readingFocusMessages();
    mount();
    expand();
    await screen.findByText('已读 5 / 查询 9 条');
    const outside = screen.getByText('其他模块保持可用');
    outside.tabIndex = 0;
    outside.focus();
    fireEvent.click(screen.getByRole('button', { name: '继续读取本批记录' }));
    await screen.findByText('已读 9 / 查询 9 条');
    expect(messages).toEqual([]);
    expect(outside).toHaveFocus();
  });

  it.each(['close', 'withdraw', 'identity', 'unmount', 'cancel'] as const)(
    'cancels the focused visibility token on %s without settling reverted or late pages',
    async (boundary) => {
      let deliver!: (response: Response) => void;
      const pending = new Promise<Response>((resolve) => {
        deliver = resolve;
      });
      vi.stubGlobal(
        'fetch',
        vi.fn().mockResolvedValueOnce(json(queryFixture())).mockReturnValueOnce(pending),
      );
      const messages = readingFocusMessages();
      const view = mount();
      expand();
      await screen.findByText('已读 5 / 查询 9 条');
      const append = screen.getByRole('button', { name: '继续读取本批记录' });
      append.focus();
      fireEvent.click(append);
      await screen.findByRole('button', { name: '正在读取本批记录' });
      if (boundary === 'close') collapse();
      else if (boundary === 'withdraw') view.update(true);
      else if (boundary === 'identity') view.update(false, 'XSHG:510300');
      else if (boundary === 'unmount') view.unmount();
      else await act(() => view.client.cancelQueries({ queryKey: stockQueryKey(STOCK_QUERY_ID) }));
      await waitFor(() =>
        expect(messages.map(({ message }) => message.phase)).toEqual(['start', 'cancel']),
      );
      expect(messages[1].message.token).toBe(messages[0].message.token);
      expect(messages[1].message.control).toBe(append);
      await act(async () => {
        deliver(json(queryFixture({ offset: 5 })));
        await pending;
      });
      expect(messages.map(({ message }) => message.phase)).toEqual(['start', 'cancel']);
      expect(screen.queryByText('已读 9 / 查询 9 条')).toBeNull();
    },
  );

  it('cancels focused visibility on Activity cleanup even when the append promise reverts to success', async () => {
    let deliver!: (response: Response) => void;
    const pending = new Promise<Response>((resolve) => {
      deliver = resolve;
    });
    vi.stubGlobal(
      'fetch',
      vi.fn().mockResolvedValueOnce(json(queryFixture())).mockReturnValueOnce(pending),
    );
    const messages = readingFocusMessages();
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    const view = render(intentView(client));
    expand();
    await screen.findByText('已读 5 / 查询 9 条');
    const append = screen.getByRole('button', { name: '继续读取本批记录' });
    append.focus();
    fireEvent.click(append);
    await screen.findByRole('button', { name: '正在读取本批记录' });
    view.rerender(intentView(client, true));
    await waitFor(() =>
      expect(messages.map(({ message }) => message.phase)).toEqual(['start', 'cancel']),
    );
    await act(async () => {
      deliver(json(queryFixture({ offset: 5 })));
      await pending;
    });
    view.rerender(intentView(client));
    await screen.findByText('已读 5 / 查询 9 条');
    expect(messages.map(({ message }) => message.phase)).toEqual(['start', 'cancel']);
    expect(messages[1].message.token).toBe(messages[0].message.token);
    expect(append).toBe(screen.getByRole('button', { name: '继续读取本批记录' }));
  });

  it('does not settle or reclaim focus after the reader focuses another control during append', async () => {
    let deliver!: (response: Response) => void;
    const pending = new Promise<Response>((resolve) => {
      deliver = resolve;
    });
    vi.stubGlobal(
      'fetch',
      vi.fn().mockResolvedValueOnce(json(queryFixture())).mockReturnValueOnce(pending),
    );
    const messages = readingFocusMessages();
    mount();
    expand();
    await screen.findByText('已读 5 / 查询 9 条');
    const append = screen.getByRole('button', { name: '继续读取本批记录' });
    append.focus();
    fireEvent.click(append);
    const outside = screen.getByText('其他模块保持可用');
    outside.tabIndex = 0;
    outside.focus();
    await act(async () => {
      deliver(json(queryFixture({ offset: 5 })));
      await pending;
    });
    await screen.findByText('已读 9 / 查询 9 条');
    expect(messages.map(({ message }) => message.phase)).toEqual(['start', 'cancel']);
    expect(outside).toHaveFocus();
  });
});

// Keep this suite's original closed transport boundary. The independent share
// reader is covered with its real decoder/lifecycle in StockShareEvidence.test.tsx.
vi.mock('./use-stock-share-evidence', () => ({
  useStockShareEvidence: () => ({
    query: { isFetching: false, isError: false, refetch: vi.fn() },
    response: undefined,
  }),
  useStockShareEvidenceWithdrawal: () => undefined,
}));
