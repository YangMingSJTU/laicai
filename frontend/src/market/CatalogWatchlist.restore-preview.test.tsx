import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { cleanup, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, expect, it, vi } from 'vitest';
import { CatalogWatchlist } from './CatalogWatchlist';
import { PublishedMarket } from './PublishedMarket';
import { jsonResponse } from './api.test-support';
import { createPublishedTestService, publishedFixture } from './published.test-support';
import { cashYieldFixture } from './fund-cash-yield.test-support';
import { fundCashRefreshFixture } from './fund-cash-refresh.test-support';
import { fundProfileFixture } from './fund-profile.test-support';
import { fundProfileRefreshFixture } from './fund-profile-refresh.test-support';

vi.mock('./PriceChart', () => ({ default: () => <div role="img" aria-label="测试曲线" /> }));
const ID = 'TEST:RESTORE_COLLECTION';
const clients: QueryClient[] = [];
afterEach(() => {
  cleanup();
  clients.forEach((client) => client.clear());
  clients.length = 0;
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
  sessionStorage.clear();
});

it.each(['published', 'unavailable', 'failed'] as const)(
  'keeps %s facts independent while the read-only catalog omits global operational readers',
  async (state) => {
    sessionStorage.setItem(
      'laicai.market-query-intents.v1',
      JSON.stringify({ version: 1, items: { [`fixture:${ID}`]: { 'etf.collection-runs': true } } }),
    );
    const fixture = publishedFixture(ID);
    const service = createPublishedTestService([fixture]);
    const fetch = vi.fn(async (input: RequestInfo | URL) => {
      if (String(input).includes('/overview') && state !== 'published')
        return state === 'failed'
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
      return service.fetch(input);
    });
    vi.stubGlobal('fetch', fetch);
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    clients.push(client);
    const view = (readOnly: boolean) => (
      <QueryClientProvider client={client}>
        <CatalogWatchlist readOnly={readOnly} onStrategy={vi.fn()} />
      </QueryClientProvider>
    );
    const result = render(view(true));
    await waitFor(() =>
      expect(service.calls.some((url) => url.pathname.endsWith('/profile'))).toBe(true),
    );
    await waitFor(() =>
      expect(service.calls.some((url) => url.pathname.endsWith('/distributions'))).toBe(true),
    );
    if (state === 'published') {
      expect(document.querySelector('.published-market')).not.toBeNull();
      expect(service.calls.some((url) => url.pathname.endsWith('/bars'))).toBe(true);
    } else {
      expect(document.querySelector('.unpublished-market')).not.toBeNull();
      expect(document.querySelector('.published-market')).toBeNull();
    }
    expect(screen.queryByRole('region', { name: '自动观察运行状态' })).not.toBeInTheDocument();
    expect(
      fetch.mock.calls.filter(([input]) =>
        /research\/(collection-status|runs)/.test(String(input)),
      ),
    ).toHaveLength(0);
    expect(client.getQueryState(['service', 'v1', 'collection-status'])).toBeUndefined();
    expect(sessionStorage.getItem('laicai.market-query-intents.v1')).toContain(
      'etf.collection-runs',
    );
    // Leaving read-only presentation mounts the original observer and respects
    // its independent saved intent; no facts or permission are rewritten.
    result.rerender(view(false));
    expect(await screen.findByRole('button', { name: '收起运行信息' })).toHaveAttribute(
      'aria-expanded',
      'true',
    );
    expect(await screen.findByText('尚无运行记录。')).toBeVisible();
    expect(
      fetch.mock.calls.filter(([input]) => String(input).includes('collection-status')),
    ).toHaveLength(1);
    expect(
      fetch.mock.calls.filter(([input]) => String(input).includes('/research/runs')),
    ).toHaveLength(1);
  },
);

it('retains admitted fund profile, cash-yield facts and own refresh telemetry in read-only presentation', async () => {
  const { overview, response } = cashYieldFixture();
  vi.spyOn(Date, 'now').mockReturnValue(Date.parse(response.checked_at));
  const fetch = vi.fn(async (input: RequestInfo | URL) => {
    const path = new URL(String(input), 'http://localhost').pathname;
    if (path.endsWith('/cash-yield')) return jsonResponse(response);
    if (path.endsWith('/fund-cash-refresh'))
      return jsonResponse(fundCashRefreshFixture('disabled'));
    if (path.endsWith('/profile-refresh'))
      return jsonResponse(fundProfileRefreshFixture('disabled'));
    if (path.endsWith('/profile')) return jsonResponse(fundProfileFixture());
    return jsonResponse({ detail: { code: 'TEST_OTHER_SECTION_UNAVAILABLE' } }, 503);
  });
  vi.stubGlobal('fetch', fetch);
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  clients.push(client);
  render(
    <QueryClientProvider client={client}>
      <PublishedMarket
        overview={overview}
        readOnly
        onRefresh={vi.fn()}
        refreshing={false}
        onStrategy={vi.fn()}
      />
    </QueryClientProvider>,
  );
  expect(
    await within(await screen.findByRole('region', { name: '基金资料' })).findByText('1,643.21'),
  ).toBeVisible();
  await waitFor(() =>
    expect(
      within(screen.getByRole('region', { name: '当前品种' })).getByText('2.46%'),
    ).toBeVisible(),
  );
  expect(screen.getByRole('region', { name: '近12月现金分配率' })).toBeVisible();
  for (const endpoint of ['/profile', '/profile-refresh', '/cash-yield', '/fund-cash-refresh'])
    expect(
      fetch.mock.calls.filter(([input]) =>
        new URL(String(input), 'http://localhost').pathname.endsWith(endpoint),
      ),
    ).toHaveLength(1);
  expect(
    fetch.mock.calls.filter(([input]) => /research\/(collection-status|runs)/.test(String(input))),
  ).toHaveLength(0);
  expect(screen.queryByRole('region', { name: '自动观察运行状态' })).not.toBeInTheDocument();
});
