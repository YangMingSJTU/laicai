import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { act, cleanup, render, screen, waitFor } from '@testing-library/react';
import { afterEach, expect, it, vi } from 'vitest';
import { CatalogWatchlist } from './CatalogWatchlist';
import { jsonResponse } from './api.test-support';
import { createPublishedTestService, publishedFixture } from './published.test-support';
import {
  captureMarketReadingPosition,
  resolveMarketReadingPosition,
} from './market-reading-position';

const ID = 'TEST:COLLECTION_LIFETIME';
const originalFetch = globalThis.fetch;
const clients: QueryClient[] = [];
afterEach(() => {
  cleanup();
  clients.forEach((client) => client.clear());
  clients.length = 0;
  vi.stubGlobal('fetch', originalFetch);
  vi.restoreAllMocks();
  sessionStorage.clear();
});

it.each(['published', 'unavailable', 'failed'] as const)(
  'does not create a provisional reader while overview is pending, then independently reads in %s state',
  async (result) => {
    sessionStorage.setItem(
      'laicai.market-query-intents.v1',
      JSON.stringify({
        version: 1,
        items: { [`fixture:${ID}`]: { 'etf.collection-runs': true } },
      }),
    );
    const fixture = publishedFixture(ID);
    const service = createPublishedTestService([fixture]);
    let release!: () => void;
    const gate = new Promise<void>((resolve) => (release = resolve));
    let requested = false;
    const fetch = vi.fn(async (input: RequestInfo | URL) => {
      if (String(input).includes('/overview')) {
        requested = true;
        await gate;
        if (result === 'failed')
          return jsonResponse({ detail: { code: 'DATABASE_UNAVAILABLE' } }, 503);
        if (result === 'unavailable')
          return jsonResponse({
            instrument: fixture.instrument,
            data_mode: 'unavailable',
            quote: null,
            metrics: [],
            strategy: null,
            quality: {
              status: 'not_connected',
              reason_code: 'TEST_UNAVAILABLE',
              reason: '合成缺失行情，不限制独立运行信息读取。',
            },
            view_context: { id: 'test-unavailable', instrument_id: ID },
          });
      }
      return service.fetch(input);
    });
    vi.stubGlobal('fetch', fetch);
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    clients.push(client);
    render(
      <QueryClientProvider client={client}>
        <CatalogWatchlist onStrategy={vi.fn()} />
      </QueryClientProvider>,
    );
    try {
      await waitFor(() => expect(requested).toBe(true));
      expect(screen.queryByRole('region', { name: '自动观察运行状态' })).not.toBeInTheDocument();
      expect(document.querySelector('.published-market')).toBeNull();
      expect(
        fetch.mock.calls.filter(([url]) => /research\/(collection-status|runs)/.test(String(url))),
      ).toHaveLength(0);
    } finally {
      await act(async () => release());
    }
    expect(await screen.findByRole('button', { name: '收起运行信息' })).toHaveAttribute(
      'aria-expanded',
      'true',
    );
    expect(await screen.findByText('尚无运行记录。')).toBeVisible();
    expect(
      fetch.mock.calls.filter(([url]) => String(url).includes('collection-status')),
    ).toHaveLength(1);
    const runs = fetch.mock.calls.filter(([url]) => String(url).includes('/research/runs'));
    expect(runs).toHaveLength(1);
    const url = new URL(String(runs[0][0]), 'http://localhost');
    expect([...url.searchParams]).toEqual([
      ['instrument_id', ID],
      ['limit', '20'],
    ]);
  },
);

it('does not let a saved open intent mount a quote-only collection panel', async () => {
  sessionStorage.setItem(
    'laicai.market-query-intents.v1',
    JSON.stringify({ version: 1, items: { [`fixture:${ID}`]: { 'etf.collection-runs': true } } }),
  );
  const fixture = publishedFixture(ID);
  fixture.instrument.capabilities.research = {
    status: 'disabled',
    reason_code: 'TEST_QUOTES_ONLY',
    reason: '仅行情测试。',
  };
  const service = createPublishedTestService([fixture]);
  const fetch = vi.fn(service.fetch);
  vi.stubGlobal('fetch', fetch);
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  clients.push(client);
  render(
    <QueryClientProvider client={client}>
      <CatalogWatchlist onStrategy={vi.fn()} />
    </QueryClientProvider>,
  );
  expect(await screen.findByRole('heading', { name: '仅行情' })).toBeVisible();
  expect(screen.queryByRole('region', { name: '自动观察运行状态' })).not.toBeInTheDocument();
  expect(
    fetch.mock.calls.filter(([url]) => /research\/(collection-status|runs)/.test(String(url))),
  ).toHaveLength(0);
});

it.each(['unavailable', 'failed'] as const)(
  'gives the actual %s overview branch a matching root for collection reading',
  async (result) => {
    const fixture = publishedFixture(ID);
    const service = createPublishedTestService([fixture]);
    vi.stubGlobal('fetch', async (input: RequestInfo | URL) => {
      if (!String(input).includes('/overview')) return service.fetch(input);
      return result === 'failed'
        ? jsonResponse({ detail: { code: 'DATABASE_UNAVAILABLE' } }, 503)
        : jsonResponse({
            instrument: fixture.instrument,
            data_mode: 'unavailable',
            quote: null,
            metrics: [],
            strategy: null,
            quality: {
              status: 'not_connected',
              reason_code: 'TEST_UNAVAILABLE',
              reason: '合成缺失行情。',
            },
            view_context: { id: 'test-unavailable', instrument_id: ID },
          });
    });
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    clients.push(client);
    render(
      <QueryClientProvider client={client}>
        <CatalogWatchlist onStrategy={vi.fn()} />
      </QueryClientProvider>,
    );
    const collection = await screen.findByRole('region', { name: '自动观察运行状态' });
    const root = collection.closest('[data-market-reading-instrument]');
    expect(root).not.toBeNull();
    expect(root).toHaveClass('unpublished-market');
    expect(root).not.toHaveClass('published-market');
    expect(root).toHaveAttribute('data-market-reading-instrument', ID);
    expect(root).toHaveAttribute('data-market-reading-scope', 'fixture');
    expect(root).toHaveAttribute('data-mode', 'unavailable');
    expect(document.querySelectorAll('[data-market-reading-instrument]')).toHaveLength(1);
    vi.spyOn(window, 'scrollY', 'get').mockReturnValue(500);
    vi.spyOn(HTMLElement.prototype, 'getBoundingClientRect').mockImplementation(function (
      this: HTMLElement,
    ) {
      if (this === root) return new DOMRect(0, -200, 720, 3000);
      if (this === collection) return new DOMRect(0, -10, 720, 900);
      return new DOMRect();
    });
    const identity = { scope: 'fixture' as const, instrumentId: ID };
    expect(captureMarketReadingPosition()).toEqual({
      identity,
      position: { sectionId: 'real-collection', offset: 10 },
    });
    expect(
      resolveMarketReadingPosition(identity, { sectionId: 'real-collection', offset: 10 }),
    ).toBe(500);
  },
);

it('has exactly one reading root and fresh reader across real published/unavailable transitions', async () => {
  sessionStorage.setItem(
    'laicai.market-query-intents.v1',
    JSON.stringify({ version: 1, items: { [`fixture:${ID}`]: { 'etf.collection-runs': true } } }),
  );
  const fixture = publishedFixture(ID);
  const service = createPublishedTestService([fixture]);
  let unavailable = false;
  const fetch = vi.fn(async (input: RequestInfo | URL) => {
    if (unavailable && String(input).includes('/overview'))
      return jsonResponse({
        instrument: fixture.instrument,
        data_mode: 'unavailable',
        quote: null,
        metrics: [],
        strategy: null,
        quality: {
          status: 'not_connected',
          reason_code: 'TEST_UNAVAILABLE',
          reason: '合成缺失行情。',
        },
        view_context: { id: 'test-unavailable', instrument_id: ID },
      });
    return service.fetch(input);
  });
  vi.stubGlobal('fetch', fetch);
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  clients.push(client);
  render(
    <QueryClientProvider client={client}>
      <CatalogWatchlist onStrategy={vi.fn()} />
    </QueryClientProvider>,
  );
  for (const [index, next] of [false, true, false].entries()) {
    if (index > 0) {
      unavailable = next;
      await act(() => client.refetchQueries({ queryKey: ['service', 'v1', ID, 'overview'] }));
    }
    await screen.findByText('尚无运行记录。');
    await waitFor(() =>
      expect(
        fetch.mock.calls.filter(([url]) => String(url).includes('/research/runs')),
      ).toHaveLength(index + 1),
    );
    expect(screen.getAllByRole('region', { name: '自动观察运行状态' })).toHaveLength(1);
    expect(screen.getByRole('button', { name: '收起运行信息' })).toHaveAttribute(
      'aria-expanded',
      'true',
    );
    expect(document.querySelectorAll('[data-market-reading-instrument]')).toHaveLength(1);
    expect(document.querySelector('[data-market-reading-instrument]')).toHaveAttribute(
      'data-mode',
      next ? 'unavailable' : 'fixture',
    );
  }
});
