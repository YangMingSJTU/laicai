import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, expect, it, vi } from 'vitest';
import { StockMarket } from './StockMarket';
import { stockDailyResponse } from './stock-daily.test-support';
import { STOCK_TEST_INSTRUMENT, stockProfileFixture } from './stock-profile.test-support';
import { jsonResponse } from './api.test-support';

// Keep this lazy-plot boundary scoped to the original daily/profile readers.
vi.mock('./StockCashEvidence', () => ({ StockCashEvidence: () => null }));

// Separate module scope preserves React.lazy's real cached rejection behavior.
vi.mock('./PriceChart', async () => {
  throw new Error('PRIVATE_IMPORT_DIAGNOSTIC');
});
vi.mock('./use-stock-profile-refresh', () => ({
  useStockProfileRefresh: () => ({
    query: { isFetching: false, isError: false, refetch: vi.fn() },
    response: undefined,
    expired: false,
  }),
}));
vi.mock('./use-stock-daily-refresh', () => ({
  useStockDailyRefresh: () => ({
    query: { isFetching: false, isError: false, refetch: vi.fn() },
    response: undefined,
    expired: false,
  }),
}));
let client: QueryClient | undefined;
afterEach(() => {
  cleanup();
  client?.clear();
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

it('isolates a lazy module rejection to the plot and offers only an explicit warned page reload', async () => {
  const consoleError = vi.spyOn(console, 'error').mockImplementation(() => {});
  const fetcher = vi.fn(async (input: RequestInfo | URL) =>
    String(input).endsWith('/stock-daily')
      ? stockDailyResponse()
      : jsonResponse(stockProfileFixture()),
  );
  vi.stubGlobal('fetch', fetcher);
  const instrument = structuredClone(STOCK_TEST_INSTRUMENT);
  instrument.capabilities.daily_bars = {
    status: 'available',
    reason_code: 'STOCK_DAILY_DISPLAY_VERIFIED',
    reason: '展示专用',
  };
  client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(
    <QueryClientProvider client={client}>
      <StockMarket instrument={instrument} />
    </QueryClientProvider>,
  );
  expect(
    await screen.findByRole('heading', { name: '走势图组件未能加载' }, { timeout: 3000 }),
  ).toBeVisible();
  const core = screen.getByRole('region', { name: '当前股票' });
  const chart = screen.getByRole('region', { name: '股票日线走势' });
  expect(within(core).getByText('1,330')).toBeVisible();
  expect(within(chart).getByText('3,972,894')).toBeVisible();
  expect(screen.getByRole('region', { name: '公司与股本' })).toBeVisible();
  expect(
    within(chart).getByText('组件未能加载，其他内容仍可查看，请先保存编辑后刷新页面。'),
  ).toBeVisible();
  expect(within(chart).getByRole('button', { name: '刷新页面重新载入' })).toBeVisible();
  expect(within(chart).queryByRole('button', { name: /重试.*图表/ })).not.toBeInTheDocument();
  fireEvent.click(within(chart).getByText('展开日线来源、时点与完整指纹'));
  const evidence = chart.querySelector<HTMLElement>('.stock-daily-evidence')!;
  expect(within(evidence).getByText('a'.repeat(64), { exact: true })).toBeVisible();
  fireEvent.click(within(chart).getByText('展开原始日线与昨收口径'));
  await waitFor(() => expect(chart.querySelectorAll('.stock-daily-rows > li')).toHaveLength(3));
  expect(within(chart).getByText('3'.repeat(64), { exact: true })).toBeVisible();
  expect(document.body).not.toHaveTextContent('PRIVATE_IMPORT_DIAGNOSTIC');
  expect(fetcher).toHaveBeenCalledTimes(2);
  expect(
    consoleError.mock.calls
      .flat()
      .some((value) => String(value).includes('Not implemented: navigation')),
  ).toBe(false);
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
