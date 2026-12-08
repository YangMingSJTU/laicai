import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { act, cleanup, render, screen, waitFor } from '@testing-library/react';
import { afterEach, expect, it, vi } from 'vitest';
import { CatalogWatchlist } from './CatalogWatchlist';
import { jsonResponse } from './api.test-support';
import { createPublishedTestService, publishedFixture } from './published.test-support';

vi.mock('./PriceChart', () => ({
  default: () => <div role="img" aria-label="入口生命周期走势" />,
}));
const ID = 'TEST:STRATEGY_LIFETIME';
const RELEASE = '20000000-0000-4000-8000-000000000001';
const clients: QueryClient[] = [];
afterEach(() => {
  cleanup();
  clients.forEach((client) => client.clear());
  clients.length = 0;
  vi.unstubAllGlobals();
});

it.each(['published', 'unavailable', 'failed'] as const)(
  'waits out initial overview without temporary strategy readers, then reads independently in %s state',
  async (result) => {
    localStorage.setItem(
      'laicai.market-strategy-choice.v1',
      JSON.stringify({
        version: 1,
        items: {
          [`fixture:${ID}`]: {
            scope: 'fixture',
            instrumentId: ID,
            selection: { kind: 'release', releaseId: RELEASE, includeArchived: false },
          },
        },
      }),
    );
    sessionStorage.setItem(
      'laicai.market-query-intents.v1',
      JSON.stringify({ version: 1, items: { [`fixture:${ID}`]: { 'strategy.directory': true } } }),
    );
    const fixture = publishedFixture(ID),
      service = createPublishedTestService([fixture]);
    let release!: () => void;
    const gate = new Promise<void>((resolve) => {
      release = resolve;
    });
    let requested = false;
    const fetch = vi.fn(async (input: RequestInfo | URL) => {
      const url = new URL(String(input), 'http://localhost');
      if (url.pathname.startsWith('/api/v1/market-strategies'))
        return jsonResponse({ detail: { code: 'DATABASE_UNAVAILABLE' } }, 503);
      if (url.pathname.endsWith('/overview')) {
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
              reason: '合成缺失行情。',
            },
            view_context: { id: 'test-unavailable', instrument_id: ID },
          });
      }
      return service.fetch(input);
    });
    vi.stubGlobal('fetch', fetch);
    const cache = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    clients.push(cache);
    render(
      <QueryClientProvider client={cache}>
        <CatalogWatchlist onStrategy={vi.fn()} />
      </QueryClientProvider>,
    );
    const reads = () =>
      fetch.mock.calls.filter(([input]) =>
        new URL(String(input), 'http://localhost').pathname.startsWith('/api/v1/market-strategies'),
      );
    try {
      await waitFor(() => expect(requested).toBe(true));
      expect(reads()).toHaveLength(0);
    } finally {
      await act(async () => release());
    }
    await waitFor(() => expect(reads()).toHaveLength(2));
    expect(
      reads().filter(
        ([input]) =>
          new URL(String(input), 'http://localhost').pathname ===
          `/api/v1/market-strategies/${RELEASE}`,
      ),
    ).toHaveLength(1);
    expect(
      reads().some(([input]) =>
        new URL(String(input), 'http://localhost').pathname.endsWith('/observations'),
      ),
    ).toBe(false);
    const card = await screen.findByRole('complementary', { name: '所选注册策略观察' });
    expect(card.closest('[data-market-reading-instrument]')).toHaveAttribute(
      'data-market-reading-instrument',
      ID,
    );
    expect(document.querySelectorAll('.msc-selector')).toHaveLength(1);
    expect(document.querySelectorAll('#real-observations')).toHaveLength(1);
  },
);
