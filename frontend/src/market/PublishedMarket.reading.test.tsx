import { Activity } from 'react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { PublishedMarket } from './PublishedMarket';
import { MarketDisclosureProvider } from './market-disclosures';
import { MarketQueryIntentProvider } from './market-query-intents';
import { createPublishedTestService, publishedFixture } from './published.test-support';
import { jsonResponse } from './api.test-support';
import { MARKET_QUERY_READING_FOCUS_EVENT } from './market-query-reading-focus';

vi.mock('./PriceChart', () => ({
  default: () => <div role="img" aria-label="固定历史测试走势" />,
}));
const fixture = () => publishedFixture('TEST:FIXED_READING');
type Fixture = ReturnType<typeof fixture>;
function tree(f: Fixture, client: QueryClient, visible = true, onRefresh = vi.fn()) {
  return (
    <QueryClientProvider client={client}>
      <MarketDisclosureProvider scope="fixture" instrumentId={f.instrument.id}>
        <MarketQueryIntentProvider scope="fixture" instrumentId={f.instrument.id}>
          <Activity mode={visible ? 'visible' : 'hidden'}>
            <PublishedMarket
              overview={f.overview}
              onRefresh={onRefresh}
              refreshing={false}
              onStrategy={vi.fn()}
            />
          </Activity>
        </MarketQueryIntentProvider>
      </MarketDisclosureProvider>
    </QueryClientProvider>
  );
}
const history = () => screen.getByRole('region', { name: '策略观察记录' });
const rows = () => within(history()).queryAllByRole('button', { name: /^(展开|收起)依据$/ });
function client() {
  return new QueryClient({ defaultOptions: { queries: { retry: false } } });
}
beforeEach(() => {
  localStorage.clear();
  sessionStorage.clear();
  window.history.replaceState({}, '', '/?page=market');
});
afterEach(() => vi.unstubAllGlobals());

describe('fixed MA history reading boundaries', () => {
  it('keeps the first three visible and starts a real remount from a fresh first three', async () => {
    const f = fixture(),
      service = createPublishedTestService([f]),
      cache = client();
    vi.stubGlobal('fetch', service.fetch);
    const first = render(tree(f, cache));
    await waitFor(() => expect(rows()).toHaveLength(3));
    fireEvent.click(within(history()).getByRole('button', { name: '再加载 20 条观察' }));
    await waitFor(() => expect(rows()).toHaveLength(23));
    const before = service.calls.filter((url) => url.pathname.endsWith('/observations')).length;
    first.unmount();
    render(tree(f, cache));
    await waitFor(() => expect(rows()).toHaveLength(3));
    const fresh = service.calls
      .filter((url) => url.pathname.endsWith('/observations'))
      .slice(before);
    expect(fresh).toHaveLength(1);
    expect(fresh[0].searchParams.get('limit')).toBe('3');
    expect(fresh[0].searchParams.has('cursor')).toBe(false);
  });

  it.each([403, 404, 'invalid'] as const)(
    'withdraws only fixed history after a current %s response',
    async (fault) => {
      const f = fixture(),
        service = createPublishedTestService([f]);
      vi.stubGlobal('fetch', (input: RequestInfo | URL) => {
        const url = new URL(String(input), 'http://localhost');
        return url.pathname.endsWith('/observations') && url.searchParams.has('cursor')
          ? jsonResponse(
              fault === 'invalid' ? {} : { detail: { code: 'HISTORY_WITHDRAWN' } },
              fault === 'invalid' ? 200 : fault,
            )
          : service.fetch(input);
      });
      render(tree(f, client()));
      await waitFor(() => expect(rows()).toHaveLength(3));
      fireEvent.click(within(history()).getByRole('button', { name: '再加载 20 条观察' }));
      await within(history()).findByRole('heading', { name: '观察记录读取失败' });
      expect(rows()).toHaveLength(0);
      expect(screen.getByRole('heading', { name: '偏多' })).toBeVisible();
      expect(await screen.findByRole('img', { name: '固定历史测试走势' })).toBeVisible();
    },
  );

  it('keeps one focused append control through a 503, same-cursor retry and completion', async () => {
    const f = fixture(),
      service = createPublishedTestService([f]);
    service.state.failNextPage = true;
    vi.stubGlobal('fetch', service.fetch);
    render(tree(f, client()));
    const append = await within(
      await screen.findByRole('region', { name: '策略观察记录' }),
    ).findByRole('button', { name: '再加载 20 条观察' });
    append.focus();
    fireEvent.click(append);
    const retry = await within(history()).findByRole('button', { name: '重试此区块' });
    expect(retry).toBe(append);
    expect(append).toHaveFocus();
    expect(rows()).toHaveLength(3);
    service.state.failNextPage = false;
    fireEvent.click(retry);
    await waitFor(() => expect(rows()).toHaveLength(23));
    expect(append).toHaveFocus();
    fireEvent.click(append);
    await waitFor(() => expect(rows()).toHaveLength(24));
    expect(append).toHaveFocus();
    expect(append).toHaveAttribute('aria-disabled', 'true');
    expect(append).toHaveTextContent('已读完本批观察');
    const requests = service.calls.filter((url) => url.pathname.endsWith('/observations'));
    expect(requests[1].searchParams.get('cursor')).toBe(requests[2].searchParams.get('cursor'));
    expect(requests[0].searchParams.get('limit')).toBe('3');
    expect(requests.slice(1).every((url) => url.searchParams.get('limit') === '20')).toBe(true);
  });

  it('retains the same admitted reader and rows through Activity hiding', async () => {
    const f = fixture(),
      service = createPublishedTestService([f]),
      cache = client();
    vi.stubGlobal('fetch', service.fetch);
    const view = render(tree(f, cache));
    const append = await within(
      await screen.findByRole('region', { name: '策略观察记录' }),
    ).findByRole('button', { name: '再加载 20 条观察' });
    fireEvent.click(append);
    await waitFor(() => expect(rows()).toHaveLength(23));
    const count = service.calls.filter((url) => url.pathname.endsWith('/observations')).length;
    view.rerender(tree(f, cache, false));
    view.rerender(tree(f, cache));
    await waitFor(() => expect(rows()).toHaveLength(23));
    expect(within(history()).getByRole('button', { name: '再加载 20 条观察' })).toBe(append);
    expect(service.calls.filter((url) => url.pathname.endsWith('/observations'))).toHaveLength(
      count,
    );
  });

  it('marks initial history layout as pending and keeps quote-only history unmounted', async () => {
    const f = fixture(),
      service = createPublishedTestService([f]);
    let done: (value: Response) => void = () => {};
    vi.stubGlobal('fetch', (input: RequestInfo | URL) =>
      String(input).includes('/observations?')
        ? new Promise<Response>((resolve) => {
            done = resolve;
          })
        : service.fetch(input),
    );
    const cache = client();
    const view = render(tree(f, cache));
    expect(
      await within(await screen.findByRole('region', { name: '策略观察记录' })).findByRole(
        'heading',
        { name: '正在读取观察记录' },
      ),
    ).toBeVisible();
    expect(history().querySelector('[data-market-layout-pending="true"]')).not.toBeNull();
    view.unmount();
    await act(async () => done(jsonResponse({})));
    render(
      <QueryClientProvider client={cache}>
        <PublishedMarket
          overview={f.overview}
          onRefresh={vi.fn()}
          refreshing={false}
          onStrategy={vi.fn()}
          researchDisabled
        />
      </QueryClientProvider>,
    );
    expect(screen.queryByRole('region', { name: '策略观察记录' })).not.toBeInTheDocument();
  });

  it('starts fixed history from three after an actual registered-strategy visit, without discarding quote data', async () => {
    const f = fixture(),
      service = createPublishedTestService([f]),
      cache = client();
    const otherReader = [
      'service',
      'fixed-observation-history',
      'fixture',
      f.instrument.id,
      'another-context',
      'another-reader',
    ];
    const otherValue = { testOnly: 'another exact reader must remain untouched' };
    cache.setQueryData(otherReader, otherValue);
    vi.stubGlobal('fetch', service.fetch);
    render(tree(f, cache));
    fireEvent.click(
      await within(await screen.findByRole('region', { name: '策略观察记录' })).findByRole(
        'button',
        { name: '再加载 20 条观察' },
      ),
    );
    await waitFor(() => expect(rows()).toHaveLength(23));
    const before = service.calls.filter((url) => url.pathname.endsWith('/observations')).length;
    const query = new URLSearchParams({
      page: 'market',
      market_observation_scope: 'fixture',
      market_observation_instrument: f.instrument.id,
      market_observation_kind: 'release',
      market_observation_release: '20000000-0000-4000-8000-000000000001',
      market_observation_archived: 'false',
    });
    act(() => {
      window.history.pushState({}, '', `/?${query}`);
      window.dispatchEvent(new PopStateEvent('popstate'));
    });
    await screen.findByRole('region', { name: '所选策略观察记录' });
    expect(screen.queryByRole('region', { name: '策略观察记录' })).not.toBeInTheDocument();
    expect(cache.getQueryData(otherReader)).toBe(otherValue);
    query.set('market_observation_kind', 'fixed');
    query.delete('market_observation_release');
    query.delete('market_observation_archived');
    act(() => {
      window.history.pushState({}, '', `/?${query}`);
      window.dispatchEvent(new PopStateEvent('popstate'));
    });
    await waitFor(() => expect(rows()).toHaveLength(3));
    const fresh = service.calls
      .filter((url) => url.pathname.endsWith('/observations'))
      .slice(before);
    expect(fresh).toHaveLength(1);
    expect(fresh[0].searchParams.has('cursor')).toBe(false);
    expect(fresh[0].searchParams.get('limit')).toBe('3');
    expect(screen.getByRole('img', { name: '固定历史测试走势' })).toBeVisible();
    expect(cache.getQueryData(otherReader)).toBe(otherValue);
  });

  it('retains an admitted prefix after 409 but cannot append again under that stale context', async () => {
    const f = fixture(),
      service = createPublishedTestService([f]),
      refresh = vi.fn();
    let nextReads = 0;
    vi.stubGlobal('fetch', (input: RequestInfo | URL) => {
      const url = new URL(String(input), 'http://localhost');
      if (url.pathname.endsWith('/observations') && url.searchParams.has('cursor')) {
        nextReads++;
        return jsonResponse({ detail: { code: 'VIEW_CONTEXT_MISMATCH' } }, 409);
      }
      return service.fetch(input);
    });
    render(tree(f, client(), true, refresh));
    const append = await within(
      await screen.findByRole('region', { name: '策略观察记录' }),
    ).findByRole('button', { name: '再加载 20 条观察' });
    append.focus();
    fireEvent.click(append);
    await within(history()).findByText(/仅保留本次已读前缀/);
    expect(rows()).toHaveLength(3);
    expect(append).toHaveAttribute('aria-disabled', 'true');
    expect(append).toHaveFocus();
    fireEvent.click(append);
    expect(nextReads).toBe(1);
    fireEvent.click(within(history()).getByRole('button', { name: '重试此区块' }));
    expect(refresh).toHaveBeenCalledTimes(1);
    expect(nextReads).toBe(1);
  });

  it('cancels an unfinished append on Activity without treating reverted cached data as completion', async () => {
    const f = fixture(),
      service = createPublishedTestService([f]),
      cache = client();
    let signal: AbortSignal | null | undefined,
      release: (value: Response) => void = () => {};
    let held = false;
    vi.stubGlobal('fetch', (input: RequestInfo | URL, init?: RequestInit) => {
      const url = new URL(String(input), 'http://localhost');
      if (url.pathname.endsWith('/observations') && url.searchParams.has('cursor') && !held) {
        held = true;
        signal = init?.signal;
        return new Promise<Response>((resolve) => {
          release = resolve;
        });
      }
      return service.fetch(input);
    });
    const phases: string[] = [];
    const listen = (event: Event) => phases.push((event as CustomEvent).detail.phase);
    window.addEventListener(MARKET_QUERY_READING_FOCUS_EVENT, listen);
    try {
      const view = render(tree(f, cache));
      const append = await within(
        await screen.findByRole('region', { name: '策略观察记录' }),
      ).findByRole('button', { name: '再加载 20 条观察' });
      append.focus();
      fireEvent.click(append);
      await waitFor(() => expect(signal).toBeDefined());
      expect(append).not.toBeDisabled();
      expect(append).toHaveAttribute('aria-disabled', 'true');
      view.rerender(tree(f, cache, false));
      expect(signal?.aborted).toBe(true);
      await act(async () => release(jsonResponse({ detail: { code: 'WITHDRAWN_OLD' } }, 403)));
      view.rerender(tree(f, cache));
      await waitFor(() => expect(rows()).toHaveLength(3));
      expect(phases).toContain('start');
      expect(phases).toContain('cancel');
      expect(phases).not.toContain('settled');
      append.focus();
      fireEvent.click(append);
      await waitFor(() => expect(rows()).toHaveLength(23));
      expect(phases.filter((phase) => phase === 'settled')).toHaveLength(1);
    } finally {
      window.removeEventListener(MARKET_QUERY_READING_FOCUS_EVENT, listen);
    }
  });

  it('ignores a late old 403 after replacing the snapshot reader and keeps the new first three', async () => {
    const f = fixture(),
      next = publishedFixture(f.instrument.id, 'snapshot-v2'),
      service = createPublishedTestService([f]),
      cache = client();
    let oldSignal: AbortSignal | null | undefined,
      release: (value: Response) => void = () => {};
    vi.stubGlobal('fetch', (input: RequestInfo | URL, init?: RequestInit) => {
      const url = new URL(String(input), 'http://localhost');
      if (
        url.pathname.endsWith('/observations') &&
        url.searchParams.has('cursor') &&
        url.searchParams.get('view_context') === f.context.id
      ) {
        oldSignal = init?.signal;
        return new Promise<Response>((resolve) => {
          release = resolve;
        });
      }
      return service.fetch(input);
    });
    const view = render(tree(f, cache));
    fireEvent.click(
      await within(await screen.findByRole('region', { name: '策略观察记录' })).findByRole(
        'button',
        { name: '再加载 20 条观察' },
      ),
    );
    await waitFor(() => expect(oldSignal).toBeDefined());
    service.state.useNewSnapshot = true;
    view.rerender(tree(next, cache));
    await waitFor(() => expect(rows()).toHaveLength(3));
    expect(oldSignal?.aborted).toBe(true);
    await act(async () => release(jsonResponse({ detail: { code: 'OLD_WITHDRAWN' } }, 403)));
    expect(rows()).toHaveLength(3);
    expect(
      within(history()).queryByRole('heading', { name: '观察记录读取失败' }),
    ).not.toBeInTheDocument();
    expect(history()).toHaveAttribute('data-market-strategy-history', 'fixed');
  });

  it.each([403, 404, 503, 'invalid'] as const)(
    'does not authorize a shrunken reading locator after an empty initial %s failure',
    async (fault) => {
      const f = fixture(),
        service = createPublishedTestService([f]);
      vi.stubGlobal('fetch', (input: RequestInfo | URL) =>
        String(input).includes('/observations?')
          ? jsonResponse(
              fault === 'invalid' ? {} : { detail: { code: 'HISTORY_UNAVAILABLE' } },
              fault === 'invalid' ? 200 : fault,
            )
          : service.fetch(input),
      );
      render(tree(f, client()));
      await within(await screen.findByRole('region', { name: '策略观察记录' })).findByRole(
        'heading',
        { name: '观察记录读取失败' },
      );
      expect(rows()).toHaveLength(0);
      expect(history()).not.toHaveAttribute('data-market-strategy-history');
    },
  );
});
