import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { act, cleanup, render, screen, waitFor } from '@testing-library/react';
import { afterEach, expect, it, vi } from 'vitest';
import { CatalogWatchlist } from './CatalogWatchlist';
import { jsonResponse } from './api.test-support';
import { createPublishedTestService, publishedFixture } from './published.test-support';

const ID = 'TEST:EXPERIMENT_LIFETIME';
const ACCOUNT = '10000000-0000-4000-8000-000000000001';
const originalFetch = globalThis.fetch;
const clients: QueryClient[] = [];
afterEach(() => {
  cleanup();
  clients.forEach((client) => client.clear());
  clients.length = 0;
  vi.stubGlobal('fetch', originalFetch);
  vi.restoreAllMocks();
  localStorage.clear();
  sessionStorage.clear();
});

it.each(['published', 'unavailable', 'failed'] as const)(
  'does not provisionally verify a saved experiment during initial overview, then independently reads in %s state',
  async (result) => {
    localStorage.setItem(
      'laicai.market-experiments.v1',
      JSON.stringify({
        version: 1,
        items: {
          [`fixture:${ID}`]: {
            scope: 'fixture',
            instrumentId: ID,
            accountId: ACCOUNT,
            releaseId: '20000000-0000-4000-8000-000000000001',
            includeArchived: false,
          },
        },
      }),
    );
    const fixture = publishedFixture(ID);
    const service = createPublishedTestService([fixture]);
    let release!: () => void;
    const gate = new Promise<void>((resolve) => (release = resolve));
    let requested = false;
    const fetch = vi.fn(async (input: RequestInfo | URL) => {
      if (String(input).includes(`/market-experiments/${ACCOUNT}`))
        return jsonResponse({ detail: { code: 'DATABASE_UNAVAILABLE' } }, 503);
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
              reason: '合成缺失行情。',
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
      expect(screen.queryByRole('region', { name: '所选实验摘要' })).not.toBeInTheDocument();
      expect(
        fetch.mock.calls.filter(([url]) => String(url).includes('/market-experiments/')),
      ).toHaveLength(0);
    } finally {
      await act(async () => release());
    }
    const section = await screen.findByRole('region', { name: '所选实验摘要' });
    await screen.findByText('实验信息暂不可读取，未保留旧收益或以示例数据替代。');
    expect(
      fetch.mock.calls.filter(([url]) => String(url).includes(`/market-experiments/${ACCOUNT}`)),
    ).toHaveLength(1);
    expect(section.closest('[data-market-reading-instrument]')).toHaveAttribute(
      'data-market-reading-instrument',
      ID,
    );
    expect(document.querySelectorAll('#market-experiment')).toHaveLength(1);
  },
);
