import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { act, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { StockMarket } from './StockMarket';
import { STOCK_QUERY_ID } from './stock-distribution-query-api';
import { queryFixture } from './stock-distribution-query.test-support';
import {
  STOCK_TEST_INSTRUMENT,
  stockProfileFixture,
  stockUnavailable,
} from './stock-profile.test-support';

vi.mock('./use-stock-profile-refresh', () => ({
  useStockProfileRefresh: () => ({
    query: { isFetching: false, isError: false, refetch: vi.fn() },
    response: undefined,
    expired: false,
  }),
}));
// This suite keeps its original profile/history transport boundary; the new
// private cash reader is tested with real GETs in StockCashEvidence.test.tsx.
vi.mock('./StockCashEvidence', () => ({ StockCashEvidence: () => null }));

afterEach(() => vi.unstubAllGlobals());
const json = (value: unknown) => new Response(JSON.stringify(value));
const history = () => screen.getByRole('region', { name: '独立分红查询历史' });
function openHistory() {
  const details = screen.getByText('展开查询所得历史').closest('details')!;
  act(() => {
    details.open = true;
    fireEvent(details, new Event('toggle'));
  });
  return details;
}
function mount() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  const view = render(
    <QueryClientProvider client={client}>
      <StockMarket instrument={STOCK_TEST_INSTRUMENT} />
    </QueryClientProvider>,
  );
  return { ...view, client };
}

describe('stock query reader lifetime is independent of profile readiness', () => {
  it('keeps the same open reader and original prefix when a missing profile becomes ready', async () => {
    let ready = false;
    const queryReads: string[] = [];
    vi.stubGlobal(
      'fetch',
      vi.fn(async (input: RequestInfo | URL) => {
        const url = String(input);
        if (url.includes('/stock-distributions')) {
          queryReads.push(url);
          return json(queryFixture());
        }
        expect(decodeURIComponent(url)).toBe(`/api/v1/instruments/${STOCK_QUERY_ID}/stock-profile`);
        return json(ready ? stockProfileFixture() : stockUnavailable());
      }),
    );
    mount();
    await screen.findByText(stockUnavailable().quality.reason);
    const details = openHistory();
    await screen.findByText('已读 5 / 查询 9 条');
    const region = history();
    ready = true;
    fireEvent.click(screen.getByRole('button', { name: '重新读取股票资料' }));
    await screen.findByText('1,324.97');
    expect(screen.getByText('展开查询所得历史').closest('details')).toBe(details);
    expect(details.open).toBe(true);
    expect(history()).toBe(region);
    expect(history().querySelectorAll('.stock-query-row')).toHaveLength(5);
    expect(queryReads).toHaveLength(1);
  });

  it('does not cancel or duplicate an independent pending first page when the profile arrives', async () => {
    let profileReply!: (response: Response) => void;
    let queryReply!: (response: Response) => void;
    let querySignal: AbortSignal | undefined;
    const queryReads: string[] = [];
    vi.stubGlobal(
      'fetch',
      vi.fn((input: RequestInfo | URL, init?: RequestInit) => {
        const url = String(input);
        if (url.includes('/stock-distributions')) {
          queryReads.push(url);
          querySignal = init?.signal ?? undefined;
          return new Promise<Response>((resolve) => (queryReply = resolve));
        }
        expect(decodeURIComponent(url)).toBe(`/api/v1/instruments/${STOCK_QUERY_ID}/stock-profile`);
        return new Promise<Response>((resolve) => (profileReply = resolve));
      }),
    );
    mount();
    const details = openHistory();
    await waitFor(() => expect(queryReads).toHaveLength(1));
    await act(async () => profileReply(json(stockProfileFixture())));
    await screen.findByText('1,324.97');
    expect(screen.getByText('展开查询所得历史').closest('details')).toBe(details);
    expect(querySignal?.aborted).toBe(false);
    await act(async () => queryReply(json(queryFixture())));
    await screen.findByText('已读 5 / 查询 9 条');
    expect(queryReads).toHaveLength(1);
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
