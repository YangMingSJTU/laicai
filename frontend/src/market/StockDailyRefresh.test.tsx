import { QueryClient, QueryClientProvider, focusManager } from '@tanstack/react-query';
import { act, cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { StockMarket } from './StockMarket';
import { STOCK_DAILY_ID, stockDailyKey } from './stock-daily-api';
import { stockDailyEmpty, stockDailyFixture, stockDailyResponse } from './stock-daily.test-support';
import { stockCoverageFixture } from './market-coverage.test-support';
import { stockDailyRefreshKey } from './stock-daily-refresh-api';
import {
  stockDailyRefreshFixture,
  stockDailyRefreshResponse,
} from './stock-daily-refresh.test-support';
import { STOCK_TEST_INSTRUMENT } from './stock-profile.test-support';
import type { Instrument } from './api';

vi.mock('./PriceChart', () => ({
  default: (props: { bars: { date: string; close: number }[] }) => (
    <div role="img" aria-label="当前日线测试图">
      {props.bars.at(-1)?.close}
    </div>
  ),
}));
vi.mock('./use-stock-profile-refresh', () => ({
  useStockProfileRefresh: () => ({
    query: { isFetching: false, isError: false, refetch: vi.fn() },
    response: undefined,
    expired: false,
  }),
}));
const clients: QueryClient[] = [];
afterEach(() => {
  cleanup();
  clients.splice(0).forEach((client) => client.clear());
  focusManager.setFocused(undefined);
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
  vi.useRealTimers();
});
function setup(capability: 'available' | 'initial' | 'withdrawn' = 'available') {
  const instrument = structuredClone(STOCK_TEST_INSTRUMENT);
  instrument.capabilities.daily_bars =
    capability === 'available'
      ? { status: 'available', reason_code: 'STOCK_DAILY_DISPLAY_VERIFIED', reason: '独立展示' }
      : {
          status: 'disabled',
          reason_code:
            capability === 'initial' ? 'STOCK_DAILY_BARS_NOT_APPROVED' : 'OPERATOR_WITHDRAWN',
          reason: '无展示授权',
        };
  const state = {
    daily: (capability === 'initial' ? stockDailyEmpty() : stockDailyFixture()) as unknown,
    dailyStatus: 200,
    refresh: stockDailyRefreshFixture(
      capability === 'initial' ? 'not_recorded' : 'scheduled',
    ) as unknown,
    refreshStatus: 200,
  };
  const fetcher = vi.fn<(input: RequestInfo | URL, init?: RequestInit) => Promise<Response>>(
    async (input) => {
      if (String(input).endsWith('/stock-daily-refresh'))
        return stockDailyRefreshResponse(state.refresh, state.refreshStatus);
      if (String(input).endsWith('/stock-daily'))
        return stockDailyResponse(state.daily, state.dailyStatus);
      throw new Error('UNEXPECTED_TEST_REQUEST');
    },
  );
  vi.stubGlobal('fetch', fetcher);
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  clients.push(client);
  const tree = (value: Instrument) => (
    <QueryClientProvider client={client}>
      <StockMarket instrument={value} disabled />
    </QueryClientProvider>
  );
  const view = render(tree(instrument));
  return {
    state,
    fetcher,
    client,
    ...view,
    update: (value: Instrument) => view.rerender(tree(value)),
    instrument,
    dailyCalls: () =>
      fetcher.mock.calls.filter(([input]) => String(input).endsWith('/stock-daily')),
    statusCalls: () =>
      fetcher.mock.calls.filter(([input]) => String(input).endsWith('/stock-daily-refresh')),
  };
}
const chart = () => screen.getByRole('region', { name: '股票日线走势' });
const core = () => screen.getByRole('region', { name: '当前股票' });
const expand = () => fireEvent.click(within(chart()).getByText('展开日线核查记录与计划'));
const readStatus = () =>
  fireEvent.click(within(chart()).getByRole('button', { name: '重新读取日线核查状态' }));
const visible = (value: 'visible' | 'hidden') => {
  vi.spyOn(document, 'visibilityState', 'get').mockReturnValue(value);
  document.dispatchEvent(new Event('visibilitychange'));
};
const settled = () => screen.findByText('日线来源按计划核查');

describe('independent, compact same-page daily source checks', () => {
  it('keeps status beside the chart, not the primary quote, and expands original clocks and references inline', async () => {
    const source = setup();
    await settled();
    await within(core()).findByText('1,330');
    expect(core()).not.toHaveTextContent('核查');
    expect(chart()).toContainElement(screen.getByText('日线来源按计划核查'));
    expect(screen.getByText('最近核查开始')).not.toBeVisible();
    expand();
    expect(screen.getByText('最近核查开始')).toBeVisible();
    expect(screen.getByText('下次核查计划')).toBeVisible();
    expect(screen.getByText(/2026\/10\/21 17:35:00/)).toBeVisible();
    expect(screen.getByText('不证明Worker配置或在线', { exact: false })).toBeVisible();
    expect(chart()).toHaveTextContent('来源内容未变；首次事实时点保留');
    expect(screen.queryByRole('dialog')).toBeNull();
    expect(source.dailyCalls()).toHaveLength(1);
    expect(source.statusCalls()).toHaveLength(1);
    expect(source.fetcher.mock.calls.every(([, init]) => init?.method === 'GET')).toBe(true);
  });
  it.each([
    'disabled',
    'not_recorded',
    'in_progress',
    'unconfirmed',
    'retry_wait',
    'overdue',
  ] as const)(
    'shows %s without changing the dated quote or pretending the Worker is live',
    async (state) => {
      const source = setup();
      await settled();
      expand();
      source.state.refresh = stockDailyRefreshFixture(state);
      readStatus();
      await waitFor(() =>
        expect(chart().querySelector('.stock-daily-refresh-status [data-state]')).toHaveAttribute(
          'data-state',
          state,
        ),
      );
      expect(within(core()).getByText('1,330')).toBeVisible();
      expect(source.dailyCalls()).toHaveLength(1);
    },
  );
  it.each([503, 404, 'bad', 'network'] as const)(
    'withdraws only untrusted status after %s, retaining the price and fact cache',
    async (mode) => {
      const source = setup();
      await settled();
      expand();
      if (mode === 'network')
        source.fetcher.mockImplementation(async () => {
          throw new Error('PRIVATE');
        });
      else {
        source.state.refreshStatus = typeof mode === 'number' ? mode : 200;
        source.state.refresh = { private: 'SECRET' };
      }
      readStatus();
      await screen.findByText('日线核查状态待确认');
      expect(screen.queryByText('日线来源按计划核查')).toBeNull();
      expect(within(core()).getByText('1,330')).toBeVisible();
      expect(source.client.getQueryData(stockDailyKey(STOCK_DAILY_ID))).toBeDefined();
      expect(source.client.getQueryData(stockDailyRefreshKey(STOCK_DAILY_ID))).toBeUndefined();
      expect(document.body).not.toHaveTextContent('SECRET');
      expect(source.dailyCalls()).toHaveLength(1);
    },
  );
  it('allows the exact initial empty identity to read status and daily facts, then syncs one new successful receipt', async () => {
    const source = setup('initial');
    await screen.findByText('等待首次日线核查记录');
    await screen.findByRole('heading', { name: '股票日线尚未收取' });
    const before = source.dailyCalls().length;
    source.state.daily = stockDailyFixture();
    source.state.refresh = stockDailyRefreshFixture();
    expand();
    readStatus();
    expect(await within(core()).findByText('1,330')).toBeVisible();
    await waitFor(() => expect(source.dailyCalls()).toHaveLength(before + 1));
  });
  it('makes at most one ordinary daily GET per new success receipt, preserving quote/chart agreement', async () => {
    const source = setup();
    await settled();
    await within(core()).findByText('1,330');
    expand();
    const next = stockDailyFixture();
    next.receipt.id = 'c'.repeat(64);
    next.snapshot.id = 'd'.repeat(64);
    next.receipt.snapshot_id = next.snapshot.id;
    next.coverage = stockCoverageFixture(next);
    Object.assign(next.snapshot.fact.rows.at(-1)!, { close: '1340', high: '1341' });
    source.state.daily = next;
    const status = stockDailyRefreshFixture();
    status.snapshot_id = next.snapshot.id;
    status.receipt_id = next.receipt.id;
    source.state.refresh = status;
    readStatus();
    await within(core()).findByText('1,340');
    await waitFor(() => expect(source.dailyCalls()).toHaveLength(2));
    expect(within(chart()).getByRole('img')).toHaveTextContent('1340');
    for (let i = 0; i < 3; i++) {
      readStatus();
      await waitFor(() => expect(source.statusCalls()).toHaveLength(i + 3));
      await waitFor(() =>
        expect(
          within(chart()).getByRole('button', { name: '重新读取日线核查状态' }),
        ).not.toBeDisabled(),
      );
    }
    expect(source.dailyCalls()).toHaveLength(2);
    source.state.refresh = stockDailyRefreshFixture('retry_wait');
    readStatus();
    await waitFor(() => expect(chart().querySelector('[data-state="retry_wait"]')).not.toBeNull());
    expect(source.dailyCalls()).toHaveLength(2);
    expect(within(core()).getByText('1,340')).toBeVisible();
  });
  it('treats an old ACCESS_WITHDRAWN attempt reason as history, not a current HTTP permission refusal', async () => {
    const source = setup();
    await settled();
    expand();
    const status = stockDailyRefreshFixture('retry_wait');
    status.reason_code = 'STOCK_DAILY_REFRESH_ACCESS_WITHDRAWN';
    source.state.refresh = status;
    readStatus();
    await screen.findByText('日线展示权限已撤回，本次尝试不重新授予权限。');
    expect(within(core()).getByText('1,330')).toBeVisible();
  });
  it('uses a status403 to cancel the whole daily family and rejects a late successful price', async () => {
    const source = setup();
    await settled();
    await within(core()).findByText('1,330');
    source.client.setQueryData([...stockDailyKey(STOCK_DAILY_ID), 'other'], stockDailyFixture());
    let finish!: (value: Response) => void;
    let signal: AbortSignal | null | undefined;
    source.fetcher.mockImplementation(async (input, init) => {
      if (String(input).endsWith('/stock-daily-refresh'))
        return stockDailyRefreshResponse({ private: 'SECRET' }, 403);
      signal = init?.signal;
      return new Promise<Response>((resolve) => {
        finish = resolve;
      });
    });
    fireEvent.click(within(core()).getByRole('button', { name: '重新读取股票日线' }));
    await screen.findByRole('heading', { name: '股票日线读取失败' });
    expect(signal?.aborted).toBe(true);
    await act(async () => finish(stockDailyResponse()));
    expect(within(core()).queryByText('1,330')).toBeNull();
    expect(screen.queryByText('日线来源按计划核查')).toBeNull();
    expect(source.client.getQueryData([...stockDailyKey(STOCK_DAILY_ID), 'other'])).toBeUndefined();
    expect(document.body).not.toHaveTextContent('SECRET');
  });
  it('does no read for an operator-withdrawn capability, even if profile is independently enabled elsewhere', () => {
    const source = setup('withdrawn');
    expect(source.fetcher).not.toHaveBeenCalled();
    expect(screen.getByRole('heading', { name: '股票日线展示尚未开放' })).toBeVisible();
  });
  it('a daily403 also cancels pending status and cannot be undone by its late success', async () => {
    const source = setup();
    await settled();
    let finish!: (value: Response) => void;
    let signal: AbortSignal | null | undefined;
    source.fetcher.mockImplementation(async (input, init) => {
      if (String(input).endsWith('/stock-daily')) return stockDailyResponse({}, 403);
      signal = init?.signal;
      return new Promise<Response>((resolve) => {
        finish = resolve;
      });
    });
    fireEvent.click(within(core()).getByRole('button', { name: '重新读取股票日线' }));
    await screen.findByRole('heading', { name: '股票日线读取失败' });
    expect(signal?.aborted).toBe(true);
    await act(async () => finish(stockDailyRefreshResponse()));
    expect(screen.queryByText('日线来源按计划核查')).toBeNull();
    expect(within(core()).queryByText('1,330')).toBeNull();
    expect(source.client.getQueryData(stockDailyRefreshKey(STOCK_DAILY_ID))).toBeUndefined();
  });
  it('pauses both readers after permission403 until an explicit read rechecks the server', async () => {
    vi.useFakeTimers();
    const source = setup();
    await act(async () => {
      await vi.advanceTimersByTimeAsync(1);
    });
    expand();
    source.state.refreshStatus = 403;
    readStatus();
    await act(async () => {
      await vi.advanceTimersByTimeAsync(1);
    });
    expect(within(core()).queryByText('1,330')).toBeNull();
    const before = source.statusCalls().length;
    await act(async () => {
      await vi.advanceTimersByTimeAsync(180000);
    });
    expect(source.statusCalls()).toHaveLength(before);
    expect(source.dailyCalls()).toHaveLength(1);
    source.state.refreshStatus = 200;
    fireEvent.click(within(core()).getByRole('button', { name: '重新读取股票日线' }));
    await act(async () => {
      await vi.advanceTimersByTimeAsync(1);
    });
    expect(within(core()).getByText('1,330')).toBeVisible();
    expect(screen.getByText('日线来源按计划核查')).toBeVisible();
    expect(source.statusCalls()).toHaveLength(before + 1);
    expect(source.dailyCalls()).toHaveLength(2);
  });
  it('does not poll an initially hidden document until it becomes visible', async () => {
    visible('hidden');
    const source = setup();
    await within(core()).findByText('1,330');
    expect(source.statusCalls()).toHaveLength(0);
    await act(async () => visible('visible'));
    await settled();
    expect(source.statusCalls()).toHaveLength(1);
  });
  it('cancels hidden status IO, rejects its late success and reads again only after visibility returns', async () => {
    const source = setup();
    await settled();
    expand();
    let finish!: (value: Response) => void;
    let signal: AbortSignal | null | undefined;
    source.fetcher.mockImplementation(async (_input, init) => {
      signal = init?.signal;
      return new Promise<Response>((resolve) => {
        finish = resolve;
      });
    });
    readStatus();
    await waitFor(() => expect(signal).toBeDefined());
    await act(async () => visible('hidden'));
    expect(signal?.aborted).toBe(true);
    const before = source.statusCalls().length;
    const stale = stockDailyRefreshFixture();
    stale.receipt_id = 'c'.repeat(64);
    await act(async () => finish(stockDailyRefreshResponse(stale)));
    expect(source.dailyCalls()).toHaveLength(1);
    expect(source.statusCalls()).toHaveLength(before);
    source.fetcher.mockImplementation(async (input) =>
      String(input).endsWith('/stock-daily-refresh')
        ? stockDailyRefreshResponse(stockDailyRefreshFixture('not_recorded'))
        : stockDailyResponse(),
    );
    await act(async () => visible('visible'));
    await screen.findByText('等待首次日线核查记录');
    expect(source.statusCalls()).toHaveLength(before + 1);
    expect(within(core()).getByText('1,330')).toBeVisible();
  });
  it('expires status by monotonic time while a read hangs and wall time reverses, without clearing quotes', async () => {
    vi.useFakeTimers();
    let now = 1000;
    vi.spyOn(performance, 'now').mockImplementation(() => now);
    const source = setup();
    await act(async () => {
      await vi.advanceTimersByTimeAsync(1);
    });
    expect(screen.getByText('日线来源按计划核查')).toBeVisible();
    source.fetcher.mockImplementation(() => new Promise<Response>(() => {}));
    expand();
    readStatus();
    now = 61000;
    vi.setSystemTime(new Date('2000-01-01T00:00:00Z'));
    await act(async () => {
      await vi.advanceTimersByTimeAsync(60000);
    });
    expect(screen.getByText('日线核查状态待确认')).toBeVisible();
    expect(within(core()).getByText('1,330')).toBeVisible();
  });
  it('stops polling while hidden and after unmount, cancelling in-flight readers', async () => {
    vi.useFakeTimers();
    const source = setup();
    await act(async () => {
      await vi.advanceTimersByTimeAsync(1);
    });
    expect(source.statusCalls()).toHaveLength(1);
    await act(async () => visible('hidden'));
    await act(async () => {
      await vi.advanceTimersByTimeAsync(180000);
    });
    expect(source.statusCalls()).toHaveLength(1);
    let signal: AbortSignal | null | undefined;
    source.fetcher.mockImplementation(async (_input, init) => {
      signal = init?.signal;
      return new Promise<Response>(() => {});
    });
    await act(async () => visible('visible'));
    expect(signal?.aborted).toBe(false);
    source.unmount();
    expect(signal?.aborted).toBe(true);
    await act(async () => {
      await vi.advanceTimersByTimeAsync(180000);
    });
    expect(source.statusCalls()).toHaveLength(2);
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
