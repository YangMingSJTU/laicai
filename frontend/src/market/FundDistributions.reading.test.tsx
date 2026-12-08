import { Activity } from 'react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { act, cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { FundDistributions } from './FundDistributions';
import { jsonResponse, TEST_SECTION } from './api.test-support';
import { DISTRIBUTION_ID, distributionPage } from './distributions.test-support';
import { constrainMarketQueryReadingPosition } from './market-reading-position';

const A = DISTRIBUTION_ID;
const B = 'XSHG:510500';
const family = (id = A) => ['service', 'v1', id, 'distributions', 'disclosure-v1'];
const clients: QueryClient[] = [];
type Result = 200 | 403 | 409 | 503 | 'invalid' | 'unavailable';
function source(total = 23) {
  const calls: { url: URL; signal: AbortSignal | null | undefined }[] = [];
  const holds: { next: boolean; resolve: (response: Response) => void }[] = [];
  const state = { total, next: 200 as Result, first: 200 as Result };
  let nextHold: boolean | undefined;
  const response = (id: string, next: boolean, result = next ? state.next : state.first) => {
    if (typeof result === 'number' && result !== 200)
      return jsonResponse(
        { detail: { code: result === 403 ? 'DISTRIBUTIONS_DISABLED' : 'FAILED' } },
        result,
      );
    if (result === 'unavailable') return jsonResponse({ ...TEST_SECTION, instrument_id: id });
    const page = distributionPage({ id, total: state.total, offset: next ? 20 : 0 });
    if (result === 'invalid') page.snapshot_id = 'f'.repeat(64);
    return jsonResponse(page);
  };
  const fetch = vi.fn((input: RequestInfo | URL, options?: RequestInit) => {
    const url = new URL(String(input), 'http://localhost');
    expect([...url.searchParams.keys()].sort()).toEqual(
      url.searchParams.has('cursor') ? ['cursor', 'limit'] : ['limit'],
    );
    expect(url.searchParams.get('limit')).toBe('20');
    const match = /^\/api\/v1\/instruments\/([^/]+)\/distributions$/.exec(
      decodeURIComponent(url.pathname),
    );
    expect(match).not.toBeNull();
    const id = match![1];
    expect([A, B]).toContain(id);
    calls.push({ url, signal: options?.signal });
    const next = url.searchParams.has('cursor');
    if (nextHold === next) {
      nextHold = undefined;
      return new Promise<Response>((resolve) => holds.push({ next, resolve }));
    }
    return Promise.resolve(response(id, next));
  });
  return {
    state,
    calls,
    fetch,
    hold(next: boolean) {
      nextHold = next;
    },
    release(result: Result = 200, id = A) {
      const hold = holds.shift();
      expect(hold).toBeDefined();
      hold!.resolve(response(id, hold!.next, result));
    },
    held: () => holds.length,
  };
}
function mount(client = new QueryClient({ defaultOptions: { queries: { retry: false } } })) {
  clients.push(client);
  const view = (id = A, visible = true, present = true) => (
    <QueryClientProvider client={client}>
      <button>外部焦点</button>
      <div className="real-market">
        <div
          className="published-market"
          data-market-reading-scope="real"
          data-market-reading-instrument={id}
        >
          <Activity mode={visible ? 'visible' : 'hidden'}>
            {present && <FundDistributions id={id} />}
          </Activity>
        </div>
      </div>
    </QueryClientProvider>
  );
  const rendered = render(view());
  return {
    ...rendered,
    client,
    show: (id = A, visible = true, present = true) => rendered.rerender(view(id, visible, present)),
  };
}
const rows = () => screen.queryAllByRole('listitem');
const more = () => screen.getByRole('button', { name: '再加载 20 条分配公告' });
const refresh = () => screen.getByRole('button', { name: '刷新分配资料' });
async function loaded(count = 20) {
  await waitFor(() => expect(rows()).toHaveLength(count));
}
async function append() {
  fireEvent.click(more());
  await loaded(23);
}
function constrainedTop() {
  vi.spyOn(window, 'scrollY', 'get').mockReturnValue(0);
  vi.spyOn(HTMLElement.prototype, 'getBoundingClientRect').mockImplementation(function (
    this: HTMLElement,
  ) {
    const top = this.id === 'real-distributions' ? 100 : this.tagName === 'H2' ? 110 : 120;
    const height = this.matches('.published-market')
      ? 2000
      : this.id === 'real-distributions'
        ? 400
        : 24;
    return {
      x: 0,
      y: top,
      top,
      bottom: top + height,
      left: 0,
      right: 720,
      width: 720,
      height,
      toJSON: () => ({}),
    };
  });
  return () =>
    constrainMarketQueryReadingPosition(
      { scope: 'real', instrumentId: A },
      { sectionId: 'real-distributions', offset: 1000 },
      1000,
    );
}
afterEach(() => {
  cleanup();
  clients.splice(0).forEach((client) => client.clear());
  vi.unstubAllGlobals();
  vi.useRealTimers();
  vi.restoreAllMocks();
});

describe('owned ETF distribution reading', () => {
  it('starts a fresh first20 on real remount without restoring cached pages or cursors', async () => {
    const service = source();
    vi.stubGlobal('fetch', service.fetch);
    const first = mount();
    await loaded();
    await append();
    first.unmount();
    const before = service.calls.length;
    mount(first.client);
    await loaded();
    expect(service.calls.slice(before).map(({ url }) => url.searchParams.get('cursor'))).toEqual([
      null,
    ]);
  });

  it('manual refresh reads only the first20 and retains the old23 until new data is admitted', async () => {
    const service = source();
    vi.stubGlobal('fetch', service.fetch);
    mount();
    await loaded();
    await append();
    service.hold(false);
    const before = service.calls.length;
    fireEvent.click(refresh());
    await waitFor(() => expect(service.held()).toBe(1));
    expect(rows()).toHaveLength(23);
    expect(screen.getByText(/正在重新读取首批公告，暂保留原快照/)).toBeVisible();
    service.release();
    await loaded();
    expect(service.calls.slice(before).map(({ url }) => url.searchParams.get('cursor'))).toEqual([
      null,
    ]);
  });

  it('preserves the same focused append control through pending and terminal completion', async () => {
    const service = source();
    vi.stubGlobal('fetch', service.fetch);
    mount();
    await loaded();
    const button = more();
    const phases: { phase: string; count: number }[] = [];
    const listener = (event: Event) => {
      if (event instanceof CustomEvent && event.detail.control === button)
        phases.push({ phase: event.detail.phase, count: rows().length });
    };
    addEventListener('laicai:market-query-reading-focus', listener);
    button.focus();
    service.hold(true);
    try {
      fireEvent.click(button);
      fireEvent.click(button);
      await waitFor(() => expect(service.held()).toBe(1));
      expect(service.calls).toHaveLength(2);
      expect(button).not.toBeDisabled();
      expect(button).toHaveFocus();
      service.release();
      await loaded(23);
      expect(button.isConnected).toBe(true);
      expect(button).toHaveFocus();
      expect(button).toHaveAttribute('aria-disabled', 'true');
      expect(button.tabIndex).toBe(-1);
      expect(phases).toEqual([
        { phase: 'start', count: 20 },
        { phase: 'settled', count: 23 },
      ]);
      const before = service.calls.length;
      fireEvent.click(button);
      expect(service.calls).toHaveLength(before);
    } finally {
      removeEventListener('laicai:market-query-reading-focus', listener);
    }
  });

  it('retries a 503 on the same cursor and same focused append node', async () => {
    const service = source();
    service.state.next = 503;
    vi.stubGlobal('fetch', service.fetch);
    mount();
    await loaded();
    const button = more();
    button.focus();
    fireEvent.click(button);
    await screen.findByRole('heading', { name: '分配资料更新未完成' });
    expect(button).toHaveTextContent('重试此区块');
    expect(button).toHaveFocus();
    expect(rows()).toHaveLength(20);
    service.state.next = 200;
    fireEvent.click(button);
    await loaded(23);
    expect(button).toHaveFocus();
    expect(button).toHaveAttribute('aria-disabled', 'true');
    expect(service.calls.map(({ url }) => url.searchParams.get('cursor'))).toEqual([
      null,
      'page-20',
      'page-20',
    ]);
  });

  it.each([409, 'invalid'] as const)(
    'stops the old continuation after %s and manually replaces it from first20',
    async (failure) => {
      const service = source();
      service.state.next = failure;
      vi.stubGlobal('fetch', service.fetch);
      mount();
      await loaded();
      const button = more();
      fireEvent.click(button);
      await screen.findByRole('alert');
      expect(rows()).toHaveLength(20);
      expect(button).toHaveAttribute('aria-disabled', 'true');
      const before = service.calls.length;
      fireEvent.click(button);
      expect(service.calls).toHaveLength(before);
      service.state.next = 200;
      fireEvent.click(refresh());
      await waitFor(() => expect(service.calls).toHaveLength(before + 1));
      expect(service.calls.at(-1)!.url.searchParams.has('cursor')).toBe(false);
      await loaded();
      expect(more()).not.toHaveAttribute('aria-disabled', 'true');
    },
  );

  it('clears only the forbidden family and cannot revive it after a later503', async () => {
    const service = source();
    vi.stubGlobal('fetch', service.fetch);
    const view = mount();
    await loaded();
    const sentinel = { independent: true };
    view.client.setQueryData([...family(B), 'sentinel'], sentinel);
    view.client.setQueryData([...family(), 'inactive-sentinel'], { pages: [distributionPage()] });
    service.state.next = 403;
    fireEvent.click(more());
    await screen.findByRole('heading', { name: '收益分配展示已停用' });
    expect(rows()).toHaveLength(0);
    expect(
      view.client
        .getQueryCache()
        .findAll({ queryKey: family() })
        .every((query) => query.state.data === undefined),
    ).toBe(true);
    expect(view.client.getQueryData([...family(B), 'sentinel'])).toEqual(sentinel);
    service.state.first = 503;
    fireEvent.click(refresh());
    await screen.findByRole('heading', { name: '收益分配读取失败' });
    expect(rows()).toHaveLength(0);
    expect(screen.queryByText('最新公告每份分配')).not.toBeInTheDocument();
  });

  it('ignores a cancelled late403 after a fresh replacement reader has succeeded', async () => {
    const service = source();
    vi.stubGlobal('fetch', service.fetch);
    const view = mount();
    await loaded();
    service.hold(true);
    fireEvent.click(more());
    await waitFor(() => expect(service.held()).toBe(1));
    const old = service.calls.at(-1)!;
    view.show(A, true, false);
    await waitFor(() => expect(old.signal?.aborted).toBe(true));
    view.show();
    await loaded();
    await act(async () => service.release(403));
    expect(rows()).toHaveLength(20);
    expect(screen.queryByRole('alert')).not.toBeInTheDocument();
    expect(
      view.client
        .getQueryCache()
        .findAll({ queryKey: family() })
        .some((query) => query.state.data !== undefined),
    ).toBe(true);
  });

  it('keeps the same admitted Activity prefix without hidden reads or a resume refetch', async () => {
    vi.useFakeTimers({ toFake: ['Date'] });
    vi.setSystemTime(new Date('2026-10-11T10:01:01Z'));
    const service = source();
    vi.stubGlobal('fetch', service.fetch);
    const view = mount();
    await loaded();
    await append();
    const list = screen.getByRole('list');
    const before = service.calls.length;
    view.show(A, false);
    vi.setSystemTime(new Date('2026-10-11T10:03:01Z'));
    view.show();
    await loaded(23);
    expect(screen.getByRole('list')).toBe(list);
    expect(service.calls).toHaveLength(before);
  });

  it('retains an unconfirmed refresh fallback but never continues its old cursor', async () => {
    const service = source();
    vi.stubGlobal('fetch', service.fetch);
    mount();
    await loaded();
    await append();
    service.state.first = 503;
    const before = service.calls.length;
    fireEvent.click(refresh());
    await screen.findByRole('heading', { name: '分配资料更新未完成' });
    expect(rows()).toHaveLength(23);
    expect(document.querySelector('[data-market-distribution-append]')).toBeNull();
    service.state.first = 200;
    fireEvent.click(screen.getByRole('button', { name: '重试此区块' }));
    await loaded();
    expect(service.calls.slice(before).map(({ url }) => url.searchParams.get('cursor'))).toEqual([
      null,
      null,
    ]);
  });

  it('cancels only its exact Activity reader, not a visible sibling in the same family', async () => {
    const service = source();
    vi.stubGlobal('fetch', service.fetch);
    const view = mount();
    await loaded();
    let siblingSignal: AbortSignal | undefined;
    let completeSibling!: (value: string) => void;
    const sibling = view.client.fetchQuery({
      queryKey: [...family(), 'visible-sibling'],
      queryFn: ({ signal }) => {
        siblingSignal = signal;
        return new Promise<string>((resolve) => {
          completeSibling = resolve;
        });
      },
    });
    service.hold(true);
    fireEvent.click(more());
    await waitFor(() => expect(service.held()).toBe(1));
    const owned = service.calls.at(-1)!;
    view.show(A, false);
    await waitFor(() => expect(owned.signal?.aborted).toBe(true));
    expect(siblingSignal?.aborted).toBe(false);
    expect(view.client.getQueryState([...family(), 'visible-sibling'])?.fetchStatus).toBe(
      'fetching',
    );
    completeSibling('independent');
    await expect(sibling).resolves.toBe('independent');
    await act(async () => service.release());
    view.show();
    await loaded();
  });

  it('cancels an unfinished Activity append without settling reverted cached pages', async () => {
    const service = source();
    vi.stubGlobal('fetch', service.fetch);
    const phases: string[] = [];
    const listener = (event: Event) => {
      if (event instanceof CustomEvent) phases.push(event.detail.phase);
    };
    addEventListener('laicai:market-query-reading-focus', listener);
    try {
      const view = mount();
      await loaded();
      const button = more();
      button.focus();
      service.hold(true);
      fireEvent.click(button);
      await waitFor(() => expect(service.held()).toBe(1));
      const old = service.calls.at(-1)!;
      view.show(A, false);
      await waitFor(() => expect(old.signal?.aborted).toBe(true));
      await act(async () => service.release());
      view.show();
      await loaded();
      expect(phases).toEqual(['start', 'cancel']);
      expect(service.calls).toHaveLength(2);
    } finally {
      removeEventListener('laicai:market-query-reading-focus', listener);
    }
  });

  it('checks the original36h clock on the first restored render without rewriting snapshot time', async () => {
    vi.useFakeTimers({ toFake: ['Date'] });
    vi.setSystemTime(new Date('2026-10-12T22:00:59Z'));
    const service = source(1);
    vi.stubGlobal('fetch', service.fetch);
    const view = mount();
    await loaded(1);
    expect(screen.queryByText(/资料快照超过 36 小时/)).not.toBeInTheDocument();
    const snapshot = screen.getByText(/快照截至/).textContent;
    view.show(A, false);
    vi.setSystemTime(new Date('2026-10-12T22:01:01Z'));
    view.show();
    expect(screen.getByText(/资料快照超过 36 小时/)).toBeVisible();
    expect(screen.getByText(/快照截至/)).toHaveTextContent(snapshot!);
    expect(service.calls).toHaveLength(1);
  });

  it.each(['inside', 'outside'] as const)(
    'returns withdrawal focus only when it was still %s the removed records',
    async (location) => {
      const service = source();
      vi.stubGlobal('fetch', service.fetch);
      mount();
      await loaded();
      service.hold(true);
      const button = more();
      fireEvent.click(button);
      await waitFor(() => expect(service.held()).toBe(1));
      const external = screen.getByRole('button', { name: '外部焦点' });
      (location === 'inside' ? button : external).focus();
      await act(async () => service.release(403));
      await screen.findByRole('heading', { name: '收益分配展示已停用' });
      expect(
        location === 'inside' ? screen.getByRole('heading', { name: '收益分配' }) : external,
      ).toHaveFocus();
    },
  );

  it.each(['tail-toggle', 'tail-link', 'external', 'retained-row'] as const)(
    'keeps reading focus correctly when a fresh first20 removes the old tail: %s',
    async (location) => {
      const service = source();
      vi.stubGlobal('fetch', service.fetch);
      mount();
      await loaded();
      await append();
      const tail = rows()[22];
      const retainedRow = rows()[0];
      service.hold(false);
      fireEvent.click(refresh());
      await waitFor(() => expect(service.held()).toBe(1));
      expect(rows()).toHaveLength(23);
      const toggle = within(tail).getByRole('button', { name: '展开公告依据' });
      if (location === 'tail-link') fireEvent.click(toggle);
      const target =
        location === 'tail-link'
          ? within(tail).getByRole('link', { name: /上海证券交易所/ })
          : location === 'external'
            ? screen.getByRole('button', { name: '外部焦点' })
            : location === 'retained-row'
              ? within(retainedRow).getByRole('button', { name: '展开公告依据' })
              : toggle;
      const focus = vi.spyOn(HTMLElement.prototype, 'focus');
      target.focus();
      expect(target).toHaveFocus();
      focus.mockClear();
      service.release();
      await loaded();
      expect(tail.isConnected).toBe(false);
      expect(retainedRow.isConnected).toBe(true);
      if (location === 'tail-toggle' || location === 'tail-link') {
        const heading = screen.getByRole('heading', { name: '收益分配' });
        expect(heading).toHaveFocus();
        expect(focus).toHaveBeenCalledExactlyOnceWith({ preventScroll: true });
        expect(focus.mock.contexts).toEqual([heading]);
      } else {
        expect(target).toHaveFocus();
        expect(focus).not.toHaveBeenCalled();
      }
    },
  );

  it.each([0, 'unavailable', 503, 403] as const)(
    'does not invent admitted history or a terminal append for %s',
    async (state) => {
      const service = source(state === 0 ? 0 : 1);
      if (state !== 0) service.state.first = state;
      vi.stubGlobal('fetch', service.fetch);
      mount();
      if (state === 0) await screen.findByText(/本检索区间未找到可解析/);
      else
        await screen.findByRole('heading', {
          name:
            state === 503
              ? '收益分配读取失败'
              : state === 403
                ? '收益分配展示已停用'
                : '分配记录尚未接入',
        });
      expect(document.querySelector('[data-market-distribution-append]')).toBeNull();
      expect(document.querySelector('[data-market-distribution-history="fund"]') !== null).toBe(
        state === 0,
      );
      expect(constrainedTop()()).toBe(state === 0 ? 110 : 1000);
    },
  );

  it.each(['initial', 'refresh', 'append'] as const)(
    'keeps the actual owner constraint pending during %s layout changes',
    async (operation) => {
      const service = source();
      if (operation === 'initial') service.hold(false);
      vi.stubGlobal('fetch', service.fetch);
      mount();
      if (operation !== 'initial') {
        await loaded();
        if (operation === 'refresh') await append();
        service.hold(operation === 'append');
        fireEvent.click(operation === 'refresh' ? refresh() : more());
      }
      await waitFor(() => expect(service.held()).toBe(1));
      const constrain = constrainedTop();
      expect(constrain()).toBeNull();
      service.release();
      await loaded(operation === 'append' ? 23 : 20);
      await waitFor(() => expect(constrain()).toBe(110));
    },
  );

  it('marks only initial pending layout and its stable neutral heading', async () => {
    const service = source();
    service.hold(false);
    vi.stubGlobal('fetch', service.fetch);
    mount();
    await screen.findByText('正在读取收益分配');
    const section = screen.getByRole('region', { name: '收益分配' });
    expect(section).toHaveAttribute('data-market-distribution-history', 'fund');
    expect(section).toHaveAttribute('data-market-layout-pending', '');
    expect(screen.getByRole('heading', { name: '收益分配' })).toHaveAttribute(
      'data-market-distribution-reading-start',
      '',
    );
    service.release();
    await loaded();
    expect(section).not.toHaveAttribute('data-market-layout-pending');
  });
});
