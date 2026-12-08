import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { cleanup, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, expect, it, vi } from 'vitest';
import { PublishedMarket } from './PublishedMarket';
import { cashYieldFixture } from './fund-cash-yield.test-support';
import { fundCashRefreshFixture } from './fund-cash-refresh.test-support';

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});
it('wires one independent cash read into the fifth core stat and same-page section without changing the quote', async () => {
  const { overview, response } = cashYieldFixture();
  vi.spyOn(Date, 'now').mockReturnValue(Date.parse(response.checked_at));
  const fetcher = vi.fn(async (input: RequestInfo | URL) => {
    const url = new URL(String(input), 'http://localhost');
    return url.pathname.endsWith('/cash-yield')
      ? new Response(JSON.stringify(response))
      : url.pathname.endsWith('/fund-cash-refresh')
        ? new Response(JSON.stringify(fundCashRefreshFixture()))
        : new Response('{}', { status: 503 });
  });
  vi.stubGlobal('fetch', fetcher);
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  const view = render(
    <QueryClientProvider client={client}>
      <PublishedMarket
        overview={overview}
        onRefresh={vi.fn()}
        refreshing={false}
        onStrategy={vi.fn()}
        researchDisabled
      />
    </QueryClientProvider>,
  );
  await waitFor(() =>
    expect(
      within(screen.getByRole('region', { name: '当前品种' })).getByText('2.46%'),
    ).toBeVisible(),
  );
  expect(
    within(screen.getByRole('region', { name: '当前品种' })).getByText('5.000', {
      selector: 'strong',
    }),
  ).toBeVisible();
  expect(screen.getByRole('region', { name: '近12月现金分配率' })).toBeVisible();
  await waitFor(() =>
    expect(screen.getByRole('status', { name: '来源核查状态' })).toHaveTextContent('按计划核查'),
  );
  expect(
    fetcher.mock.calls.filter(([input]) => String(input).includes('/cash-yield')),
  ).toHaveLength(1);
  expect(
    fetcher.mock.calls.filter(([input]) => String(input).includes('/fund-cash-refresh')),
  ).toHaveLength(1);
  expect(document.querySelector('.core-metrics')!.children).toHaveLength(5);
  view.unmount();
  client.clear();
});
