import { QueryClient, QueryClientProvider, focusManager } from '@tanstack/react-query';
import { act, cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { StockMarket } from './StockMarket';
import { STOCK_PROFILE_ID, stockProfileKey } from './stock-profile-api';
import { stockProfileRefreshKey } from './stock-profile-refresh-api';
import { stockProfileRefreshFixture } from './stock-profile-refresh.test-support';
import {
  STOCK_TEST_INSTRUMENT,
  stockProfileFixture,
  stockUnavailable,
} from './stock-profile.test-support';

const clients: QueryClient[] = [];
// The independent cash reader is covered with the real page in its own suite.
vi.mock('./StockCashEvidence', () => ({ StockCashEvidence: () => null }));
afterEach(() => {
  cleanup();
  clients.splice(0).forEach((client) => client.clear());
  focusManager.setFocused(undefined);
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
  vi.useRealTimers();
});
function setup() {
  const state = {
    profile: stockProfileFixture() as unknown,
    profileStatus: 200,
    refresh: stockProfileRefreshFixture() as unknown,
    refreshStatus: 200,
  };
  const fetch = vi.fn<(input: RequestInfo | URL, init?: RequestInit) => Promise<Response>>(
    async (input) => {
      const refresh = String(input).endsWith('/stock-profile-refresh');
      return new Response(JSON.stringify(refresh ? state.refresh : state.profile), {
        status: refresh ? state.refreshStatus : state.profileStatus,
      });
    },
  );
  vi.stubGlobal('fetch', fetch);
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  clients.push(client);
  const tree = (disabled = false) => (
    <QueryClientProvider client={client}>
      <StockMarket instrument={STOCK_TEST_INSTRUMENT} disabled={disabled} />
      <p>独立ETF观察不变</p>
    </QueryClientProvider>
  );
  const view = render(tree());
  return {
    state,
    fetch,
    client,
    ...view,
    update: (disabled = false) => view.rerender(tree(disabled)),
    refreshCalls: () =>
      fetch.mock.calls.filter(([input]) => String(input).endsWith('/stock-profile-refresh')),
    profileCalls: () =>
      fetch.mock.calls.filter(([input]) => String(input).endsWith('/stock-profile')),
  };
}
const expand = () => fireEvent.click(screen.getByText('展开股票核查记录与计划'));
describe('independent stock source checks on the same page', () => {
  it('keeps a compact bottom status separate from core facts and expands all timelines inline', async () => {
    const source = setup();
    expect(await screen.findByText('按计划核查股票资料来源')).toBeVisible();
    expect(await screen.findByText('1,324.97')).toBeVisible();
    const core = screen.getByRole('region', { name: '当前股票' });
    expect(core).not.toHaveTextContent('核查');
    expect(screen.getByText(/最近核查成功 2026\/10\/19 21:00:30/)).toBeVisible();
    expect(screen.getByText('最近尝试')).not.toBeVisible();
    expand();
    expect(screen.getByText('最近尝试')).toBeVisible();
    expect(screen.getByText('最近尝试结束')).toBeVisible();
    expect(screen.getByText('最近成功收据')).toBeVisible();
    expect(screen.getByText('下次核查计划')).toBeVisible();
    expect(screen.getByText(/显示事实未变；保留原始快照时点/)).toBeVisible();
    expect(screen.getByText(/重新读取仅查询已有记录，不发起来源采集/)).toBeVisible();
    expect(screen.queryByRole('dialog')).toBeNull();
    expect(source.refreshCalls()).toHaveLength(1);
    expect(source.profileCalls()).toHaveLength(1);
    expect(
      source.fetch.mock.calls.every(
        ([input, init]) =>
          /\/stock-profile(?:-refresh)?$/.test(String(input)) && init?.method === 'GET',
      ),
    ).toBe(true);
  });
  it.each([
    'disabled',
    'not_recorded',
    'in_progress',
    'unconfirmed',
    'retry_wait',
    'overdue',
  ] as const)(
    'presents %s without promoting API configuration into permission or Worker liveness',
    async (state) => {
      const source = setup();
      await screen.findByText('按计划核查股票资料来源');
      source.state.refresh = stockProfileRefreshFixture(state);
      expand();
      fireEvent.click(screen.getByRole('button', { name: '重新读取核查状态' }));
      const labels = {
        disabled: '本接口核查配置关闭',
        not_recorded: '等待首次股票核查记录',
        in_progress: '正在核查股票资料来源',
        unconfirmed: '上次股票核查尚未确认结束',
        retry_wait: '上次股票核查未完成，等待重试',
        overdue: '股票核查计划已过期，待核对',
      };
      expect(await screen.findByText(labels[state])).toBeVisible();
      expect(screen.getByText('1,324.97')).toBeVisible();
      expect(screen.getByText(/不代表Worker实际配置或在线/)).toBeVisible();
      expect(source.profileCalls()).toHaveLength(1);
    },
  );
  it('reads check records even when no profile has been collected', async () => {
    const source = setup();
    await screen.findByText('按计划核查股票资料来源');
    source.state.profile = stockUnavailable();
    fireEvent.click(screen.getByRole('button', { name: '重新读取股票资料' }));
    expect(await screen.findByRole('heading', { name: '股票资料尚未就绪' })).toBeVisible();
    expect(screen.getByText('按计划核查股票资料来源')).toBeVisible();
    expand();
    expect(screen.getByText('最近尝试')).toBeVisible();
    expect(screen.queryByText('1,324.97')).toBeNull();
    expect(screen.getAllByRole('region', { name: '股票资料来源' })).toHaveLength(1);
  });
  it('does not call a published return to an existing snapshot a newly created fact', async () => {
    const source = setup();
    await screen.findByText('按计划核查股票资料来源');
    const refresh = stockProfileRefreshFixture();
    source.state.refresh = {
      ...refresh,
      outcome: 'published',
      reason_code: 'STOCK_PROFILE_REFRESH_PUBLISHED',
    };
    expand();
    fireEvent.click(screen.getByRole('button', { name: '重新读取核查状态' }));
    expect(
      await screen.findByText(/本次核验资料与上次展示不同；已关联事实快照及独立收据/),
    ).toBeVisible();
    expect(document.body).not.toHaveTextContent('新的资料事实快照');
  });
  it('shows the capped failure count as six-or-more without changing known lower counts', async () => {
    const source = setup();
    await screen.findByText('按计划核查股票资料来源');
    expand();
    for (const count of [5, 6]) {
      const refresh = stockProfileRefreshFixture('retry_wait');
      refresh.consecutive_failures = count;
      refresh.next_attempt_at = new Date(
        Date.parse(refresh.last_attempt_at!) + Math.min(15 * 2 ** (count - 1), 360) * 60_000,
      ).toISOString();
      source.state.refresh = refresh;
      fireEvent.click(screen.getByRole('button', { name: '重新读取核查状态' }));
      await waitFor(() =>
        expect(
          screen
            .getByText('连续未成功次数')
            .nextElementSibling?.textContent?.startsWith(count === 6 ? '6+；' : '5；'),
        ).toBe(true),
      );
    }
  });
  it.each([404, 503, 'bad200'] as const)(
    'hides unconfirmed status after %s but retains the dated verified stock facts',
    async (failure) => {
      const source = setup();
      await screen.findByText('按计划核查股票资料来源');
      expand();
      source.state.refreshStatus = failure === 'bad200' ? 200 : failure;
      source.state.refresh =
        failure === 'bad200'
          ? { ...stockProfileRefreshFixture(), state: 'healthy', private: 'PRIVATE' }
          : { private: 'PRIVATE' };
      fireEvent.click(screen.getByRole('button', { name: '重新读取核查状态' }));
      expect(await screen.findByText('股票核查状态待确认')).toBeVisible();
      expect(screen.queryByText('按计划核查股票资料来源')).toBeNull();
      expect(screen.getByText('1,324.97')).toBeVisible();
      expect(document.body).not.toHaveTextContent('PRIVATE');
      expect(source.client.getQueryData(stockProfileKey(STOCK_PROFILE_ID))).toBeDefined();
      if (failure !== 503)
        expect(
          source.client.getQueryData(stockProfileRefreshKey(STOCK_PROFILE_ID)),
        ).toBeUndefined();
    },
  );
  it('uses refresh 403 to withdraw all facts and cancel a late successful profile read', async () => {
    const source = setup();
    await screen.findByText('按计划核查股票资料来源');
    let finish!: (response: Response) => void;
    let signal: AbortSignal | null | undefined;
    source.client.setQueryData(
      [...stockProfileKey(STOCK_PROFILE_ID), 'other-view'],
      stockProfileFixture(),
    );
    source.fetch.mockImplementation(async (input, init) => {
      if (String(input).endsWith('/stock-profile-refresh'))
        return new Response('PRIVATE', { status: 403 });
      signal = init?.signal;
      return new Promise<Response>((resolve) => {
        finish = resolve;
      });
    });
    fireEvent.click(screen.getByRole('button', { name: '重新读取股票资料' }));
    expect(await screen.findByRole('heading', { name: '股票资料读取失败' })).toBeVisible();
    expect(signal?.aborted).toBe(true);
    await act(async () => {
      finish(new Response(JSON.stringify(stockProfileFixture())));
    });
    expect(screen.queryByText('1,324.97')).toBeNull();
    expect(screen.queryByText('按计划核查股票资料来源')).toBeNull();
    expect(
      source.client.getQueryData([...stockProfileKey(STOCK_PROFILE_ID), 'other-view']),
    ).toBeUndefined();
    expect(source.client.getQueryData(stockProfileRefreshKey(STOCK_PROFILE_ID))).toBeUndefined();
    expect(screen.getByText('独立ETF观察不变')).toBeVisible();
  });
  it.each([403, 404, 'bad200'] as const)(
    'a profile refusal %s clears and pauses check status, including an outstanding successful status read',
    async (failure) => {
      const source = setup();
      await screen.findByText('按计划核查股票资料来源');
      let finish!: (response: Response) => void;
      let signal: AbortSignal | null | undefined;
      source.fetch.mockImplementation(async (input, init) => {
        if (String(input).endsWith('/stock-profile-refresh')) {
          signal = init?.signal;
          return new Promise<Response>((resolve) => {
            finish = resolve;
          });
        }
        return new Response(JSON.stringify(failure === 'bad200' ? { private: 'PRIVATE' } : {}), {
          status: failure === 'bad200' ? 200 : failure,
        });
      });
      fireEvent.click(screen.getByRole('button', { name: '重新读取股票资料' }));
      expect(await screen.findByRole('heading', { name: '股票资料读取失败' })).toBeVisible();
      expect(signal?.aborted).toBe(true);
      await act(async () => {
        finish(new Response(JSON.stringify(stockProfileRefreshFixture())));
      });
      expect(screen.queryByText('按计划核查股票资料来源')).toBeNull();
      expect(screen.queryByText('1,324.97')).toBeNull();
      expect(source.client.getQueryData(stockProfileRefreshKey(STOCK_PROFILE_ID))).toBeUndefined();
      expect(document.body).not.toHaveTextContent('PRIVATE');
    },
  );
  it('known display withdrawal cancels both readers without mistaking collector-off for withdrawal', async () => {
    const source = setup();
    await screen.findByText('按计划核查股票资料来源');
    source.state.refresh = stockProfileRefreshFixture('disabled');
    fireEvent.click(screen.getByRole('button', { name: '重新读取股票资料' }));
    expect(await screen.findByText('本接口核查配置关闭')).toBeVisible();
    expect(screen.getByText('1,324.97')).toBeVisible();
    source.update(true);
    expect(screen.getByRole('heading', { name: '股票资料展示已停用' })).toBeVisible();
    await waitFor(() =>
      expect(source.client.getQueryData(stockProfileRefreshKey(STOCK_PROFILE_ID))).toBeUndefined(),
    );
    expect(source.client.getQueryData(stockProfileKey(STOCK_PROFILE_ID))).toBeUndefined();
  });
  it('expires by monotonic time while the next read hangs, even after wall-clock reversal', async () => {
    vi.useFakeTimers();
    let now = 1000;
    vi.spyOn(performance, 'now').mockImplementation(() => now);
    const source = setup();
    await act(async () => {
      await vi.advanceTimersByTimeAsync(1);
    });
    expect(screen.getByText('按计划核查股票资料来源')).toBeVisible();
    vi.stubGlobal(
      'fetch',
      vi.fn(() => new Promise<Response>(() => {})),
    );
    expand();
    fireEvent.click(screen.getByRole('button', { name: '重新读取核查状态' }));
    now = 61000;
    vi.setSystemTime(new Date('2000-01-01T00:00:00Z'));
    await act(async () => {
      await vi.advanceTimersByTimeAsync(60000);
    });
    expect(screen.getByText('股票核查状态待确认')).toBeVisible();
    expect(screen.queryByText('按计划核查股票资料来源')).toBeNull();
    expect(
      within(screen.getByRole('region', { name: '当前股票' })).getByText('1,324.97'),
    ).toBeVisible();
    expect(source.refreshCalls()).toHaveLength(1);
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
