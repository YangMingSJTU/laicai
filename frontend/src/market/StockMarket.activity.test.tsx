import { Activity } from 'react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { act, cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { StockMarket } from './StockMarket';
import { STOCK_DAILY_ID, stockDailyKey } from './stock-daily-api';
import { stockDailyFixture, stockDailyResponse } from './stock-daily.test-support';
import { stockCoverageFixture } from './market-coverage.test-support';
import { stockDailyRefreshKey } from './stock-daily-refresh-api';
import {
  stockDailyRefreshFixture,
  stockDailyRefreshResponse,
} from './stock-daily-refresh.test-support';
import { STOCK_TEST_INSTRUMENT } from './stock-profile.test-support';

// Only canvas rendering is replaced. Activity, query observers, abort handling,
// withdrawal and the public response decoders all use their production code.
vi.mock('./PriceChart', () => ({
  default: ({ bars }: { bars: { close: number }[] }) => (
    <div role="img" aria-label="当前日线测试图">
      {bars.at(-1)?.close}
    </div>
  ),
}));

const clients: QueryClient[] = [];
afterEach(() => {
  cleanup();
  clients.splice(0).forEach((client) => client.clear());
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

function setup() {
  const instrument = structuredClone(STOCK_TEST_INSTRUMENT);
  instrument.capabilities.daily_bars = {
    status: 'available',
    reason_code: 'STOCK_DAILY_DISPLAY_VERIFIED',
    reason: '独立展示',
  };
  const next = stockDailyFixture();
  next.snapshot.id = 'd'.repeat(64);
  next.receipt.id = 'c'.repeat(64);
  next.receipt.snapshot_id = next.snapshot.id;
  next.receipt.ordinal = 2;
  next.coverage = stockCoverageFixture(next);
  Object.assign(next.snapshot.fact.rows.at(-1)!, { close: '1340', high: '1341' });
  const status = stockDailyRefreshFixture();
  const state = {
    status,
    daily: stockDailyFixture() as unknown,
    dailyStatus: 200,
    holdNext: false,
  };
  const held: { signal: AbortSignal; finish: (response: Response) => void }[] = [];
  const fetcher = vi.fn<(input: RequestInfo | URL, init?: RequestInit) => Promise<Response>>(
    async (input, init) => {
      if (String(input).endsWith('/stock-daily-refresh'))
        return stockDailyRefreshResponse(state.status);
      if (!String(input).endsWith('/stock-daily')) throw new Error('UNEXPECTED_ACTIVITY_REQUEST');
      if (state.holdNext) {
        state.holdNext = false;
        return new Promise<Response>((finish) => held.push({ signal: init!.signal!, finish }));
      }
      return stockDailyResponse(state.daily, state.dailyStatus);
    },
  );
  vi.stubGlobal('fetch', fetcher);
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  clients.push(client);
  const tree = (shown: boolean, item = instrument) => (
    <QueryClientProvider client={client}>
      <Activity mode={shown ? 'visible' : 'hidden'}>
        <StockMarket instrument={item} disabled />
      </Activity>
    </QueryClientProvider>
  );
  const view = render(tree(true));
  return {
    client,
    state,
    next,
    held,
    instrument,
    fetcher,
    show: (shown: boolean) => view.rerender(tree(shown)),
    update: (item: typeof instrument) => view.rerender(tree(true, item)),
    dailyCalls: () =>
      fetcher.mock.calls.filter(([input]) => String(input).endsWith('/stock-daily')),
    publishNext: async (body: unknown = next) => {
      state.daily = body;
      state.status = {
        ...status,
        snapshot_id: next.snapshot.id,
        receipt_id: next.receipt.id,
      };
      await act(async () => {
        await client.refetchQueries({
          queryKey: stockDailyRefreshKey(STOCK_DAILY_ID),
          exact: true,
        });
      });
    },
    readStatus: async () => {
      await act(async () => {
        await client.refetchQueries({
          queryKey: stockDailyRefreshKey(STOCK_DAILY_ID),
          exact: true,
        });
      });
    },
  };
}
const core = () => screen.getByRole('region', { name: '当前股票' });

describe('stock receipt synchronization across native Activity', () => {
  it('resumes an unfinished R2 sync after hide cancellation reverts the query to fresh R1', async () => {
    const source = setup();
    await within(core()).findByText('1,330');
    source.state.holdNext = true;
    await source.publishNext();
    await waitFor(() => expect(source.held).toHaveLength(1));
    const originalNode = core();
    const oldState = source.client.getQueryState(stockDailyKey(STOCK_DAILY_ID))!;

    await act(async () => source.show(false));

    expect(source.held[0].signal.aborted).toBe(true);
    const reverted = source.client.getQueryState(stockDailyKey(STOCK_DAILY_ID))!;
    expect(reverted.status).toBe('success');
    expect(reverted.dataUpdateCount).toBe(oldState.dataUpdateCount);
    expect(reverted.data).toMatchObject({ receipt: { id: 'b'.repeat(64) } });

    await act(async () => source.show(true));

    expect(core()).toBe(originalNode);
    expect(await within(core()).findByText('1,340')).toBeVisible();
    expect(source.dailyCalls()).toHaveLength(3);
    await act(async () => source.held[0].finish(stockDailyResponse({}, 403)));
    expect(within(core()).getByText('1,340')).toBeVisible();
    await source.readStatus();
    expect(source.dailyCalls()).toHaveLength(3);
  });

  it('deduplicates a normally completed R2 sync and retains chart range and native details', async () => {
    const source = setup();
    await within(core()).findByText('1,330');
    fireEvent.click(screen.getByRole('button', { name: '1 年' }));
    const detail = screen.getByText('展开日线来源、时点与完整指纹').closest('details')!;
    fireEvent.click(detail.querySelector('summary')!);
    await source.publishNext();
    await within(core()).findByText('1,340');
    await source.readStatus();
    await source.readStatus();
    expect(source.dailyCalls()).toHaveLength(2);
    await act(async () => source.show(false));
    await act(async () => source.show(true));
    expect(screen.getByRole('button', { name: '1 年' })).toHaveAttribute('aria-pressed', 'true');
    expect(detail).toHaveAttribute('open');
    expect(within(core()).getByText('1,340')).toBeVisible();
    expect(source.dailyCalls()).toHaveLength(2);
  });

  it('does not mistake a completed HTTP response containing unchanged R1 for cancellation', async () => {
    const source = setup();
    await within(core()).findByText('1,330');
    const before = source.client.getQueryState(stockDailyKey(STOCK_DAILY_ID))!.dataUpdateCount;

    await source.publishNext(stockDailyFixture());

    await waitFor(() => expect(source.dailyCalls()).toHaveLength(2));
    await waitFor(() =>
      expect(source.client.getQueryState(stockDailyKey(STOCK_DAILY_ID))!.dataUpdateCount).toBe(
        before + 1,
      ),
    );
    for (let index = 0; index < 3; index++) await source.readStatus();
    await act(async () => source.show(false));
    await act(async () => source.show(true));
    expect(source.dailyCalls()).toHaveLength(2);
    expect(within(core()).getByText('1,330')).toBeVisible();
    expect(within(core()).queryByText('1,340')).toBeNull();
  });

  it('keeps a cancelled original query separate from its replacement cache family', async () => {
    const source = setup();
    await within(core()).findByText('1,330');
    source.state.holdNext = true;
    await source.publishNext();
    await waitFor(() => expect(source.held).toHaveLength(1));
    const key = stockDailyKey(STOCK_DAILY_ID);
    const original = source.client.getQueryCache().find({ queryKey: key, exact: true });

    await act(async () => {
      source.show(false);
      source.client.removeQueries({ queryKey: key, exact: true });
      source.client.setQueryData(key, stockDailyFixture());
    });

    const replacement = source.client.getQueryCache().find({ queryKey: key, exact: true });
    expect(replacement).not.toBe(original);
    expect(source.held[0].signal.aborted).toBe(true);
    await act(async () => source.show(true));
    expect(await within(core()).findByText('1,340')).toBeVisible();
    await act(async () => source.held[0].finish(stockDailyResponse({}, 403)));
    await source.readStatus();
    expect(source.client.getQueryCache().find({ queryKey: key, exact: true })).toBe(replacement);
    expect(within(core()).getByText('1,340')).toBeVisible();
    expect(source.dailyCalls()).toHaveLength(3);
  });

  it('does not release an old cancelled attempt into a withdrawn capability context', async () => {
    const source = setup();
    await within(core()).findByText('1,330');
    source.state.holdNext = true;
    await source.publishNext();
    await waitFor(() => expect(source.held).toHaveLength(1));
    const withdrawn = structuredClone(source.instrument);
    withdrawn.capabilities.daily_bars = {
      status: 'disabled',
      reason_code: 'OPERATOR_WITHDRAWN',
      reason: '明确撤回',
    };

    await act(async () => source.update(withdrawn));

    expect(source.held[0].signal.aborted).toBe(true);
    await act(async () => source.held[0].finish(stockDailyResponse(source.next)));
    expect(screen.getByRole('heading', { name: '股票日线展示尚未开放' })).toBeVisible();
    expect(within(core()).queryByText('1,330')).toBeNull();
    expect(within(core()).queryByText('1,340')).toBeNull();
    expect(source.dailyCalls()).toHaveLength(2);
    expect(source.client.getQueryData(stockDailyKey(STOCK_DAILY_ID))).toBeUndefined();
  });

  it.each([503, 403, 'invalid'] as const)(
    'does not loop a receipt after an ordinary %s result or revive its old daily facts',
    async (status) => {
      const source = setup();
      await within(core()).findByText('1,330');
      source.state.dailyStatus = status === 'invalid' ? 200 : status;
      await source.publishNext(status === 'invalid' ? { private: 'UNTRUSTED' } : source.next);
      await waitFor(() => expect(source.dailyCalls()).toHaveLength(2));
      await screen.findByRole('heading', { name: '股票日线读取失败' });
      for (let index = 0; index < 3; index++) await source.readStatus();
      expect(source.dailyCalls()).toHaveLength(2);
      expect(within(core()).queryByText('1,330')).toBeNull();
      expect(within(core()).queryByText('1,340')).toBeNull();
      expect(document.body).not.toHaveTextContent('UNTRUSTED');
    },
  );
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
