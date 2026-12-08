import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { act, cleanup, render, screen, waitFor } from '@testing-library/react';
import { afterEach, expect, it, vi } from 'vitest';
import { CatalogWatchlist } from './CatalogWatchlist';
import { jsonResponse } from './api.test-support';
import { createPublishedTestService, publishedFixture } from './published.test-support';
import { DISTRIBUTION_ID, distributionPage } from './distributions.test-support';
import { unavailableFundProfile } from './fund-profile.test-support';
import { fundProfileRefreshFixture } from './fund-profile-refresh.test-support';
import { resolveMarketStartupReadingPosition } from './market-reading-position';

vi.mock('./PriceChart', () => ({
  default: () => <div role="img" aria-label="分配入口生命周期走势" />,
}));
const clients: QueryClient[] = [];
afterEach(() => {
  cleanup();
  clients.forEach((client) => client.clear());
  clients.length = 0;
  vi.unstubAllGlobals();
});

it.each(['published', 'unavailable', 'failed'] as const)(
  'does not create temporary fund readers while overview is pending, then reads each once in %s',
  async (result) => {
    const fixture = publishedFixture(DISTRIBUTION_ID);
    fixture.instrument.verification_status = 'verified';
    fixture.overview.data_mode = 'real';
    const service = createPublishedTestService([fixture]);
    let release!: () => void;
    const gate = new Promise<void>((resolve) => {
      release = resolve;
    });
    let requested = false;
    const fetch = vi.fn(async (input: RequestInfo | URL) => {
      const url = new URL(String(input), 'http://localhost');
      if (url.pathname.endsWith('/distributions')) return jsonResponse(distributionPage());
      if (url.pathname.endsWith('/profile')) return jsonResponse(unavailableFundProfile());
      if (url.pathname.endsWith('/profile-refresh'))
        return jsonResponse(fundProfileRefreshFixture('not_recorded'));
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
            view_context: { id: 'test-unavailable', instrument_id: DISTRIBUTION_ID },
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
        new URL(String(input), 'http://localhost').pathname.endsWith('/distributions'),
      );
    const profileReads = (suffix: '/profile' | '/profile-refresh') =>
      fetch.mock.calls.filter(([input]) =>
        new URL(String(input), 'http://localhost').pathname.endsWith(suffix),
      );
    try {
      await waitFor(() => expect(requested).toBe(true));
      expect(reads()).toHaveLength(0);
      expect(profileReads('/profile')).toHaveLength(0);
      expect(profileReads('/profile-refresh')).toHaveLength(0);
      // A paused initial read has no fetching count, but its drawn placeholder
      // must not become the final page-bottom restore position.
      const overview = cache.getQueryCache().find({
        queryKey: ['service', 'v1', DISTRIBUTION_ID, 'overview'],
        exact: true,
      })!;
      act(() => overview.setState({ fetchStatus: 'paused' }));
      expect(overview.state.status).toBe('pending');
      expect(
        cache.isFetching({ predicate: (query) => query.queryKey.includes(DISTRIBUTION_ID) }),
      ).toBe(0);
      const root = document.querySelector<HTMLElement>('.unpublished-market')!;
      expect(root).toHaveAttribute('data-market-reading-instrument', DISTRIBUTION_ID);
      expect(root.querySelector('#real-observations')).not.toBeNull();
      const geometry = vi
        .spyOn(HTMLElement.prototype, 'getBoundingClientRect')
        .mockImplementation(function (this: HTMLElement) {
          if (this === root) return new DOMRect(0, 0, 1360, 1795);
          if (root.contains(this))
            return new DOMRect(0, this.id === 'real-observations' ? 600 : 100, 1360, 200);
          return new DOMRect();
        });
      const height = vi
        .spyOn(document.documentElement, 'scrollHeight', 'get')
        .mockReturnValue(1795);
      const viewport = vi
        .spyOn(document.documentElement, 'clientHeight', 'get')
        .mockReturnValue(900);
      try {
        expect(
          resolveMarketStartupReadingPosition(
            { scope: 'real', instrumentId: DISTRIBUTION_ID },
            { sectionId: 'real-observations', offset: 2403.078125 },
            4282,
          ),
        ).toBeNull();
      } finally {
        geometry.mockRestore();
        height.mockRestore();
        viewport.mockRestore();
      }
    } finally {
      await act(async () => release());
    }
    await waitFor(() => expect(reads()).toHaveLength(1));
    const region = await screen.findByRole('region', { name: '收益分配' });
    await waitFor(() => expect(region.querySelector('.fund-distribution-records')).not.toBeNull());
    expect(await screen.findByRole('heading', { name: '基金资料尚未接入' })).toBeVisible();
    expect(await screen.findByText('等待首次核查记录')).toBeVisible();
    expect(reads()).toHaveLength(1);
    expect(profileReads('/profile')).toHaveLength(1);
    expect(profileReads('/profile-refresh')).toHaveLength(1);
    expect(document.querySelectorAll('#real-distributions')).toHaveLength(1);
    expect(document.querySelectorAll('#real-profile')).toHaveLength(1);
    expect(document.querySelector('.quote-panel[data-market-layout-pending]')).toBeNull();
  },
);
