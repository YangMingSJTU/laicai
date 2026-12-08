import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { useEffect, useState } from 'react';
import {
  MarketStrategyProvider,
  MarketStrategyCard,
  MarketStrategyHistory,
} from './MarketStrategy';
import {
  MARKET_STRATEGY_NOW,
  marketStrategySummary,
  marketStrategyChoice,
  marketStrategyDirectory,
  marketStrategyHistory,
} from './market-strategy.test-support';
import type { MarketStrategySelection, MarketStrategySummary } from './market-strategy-api';

const json = (v: unknown) =>
  new Response(JSON.stringify(v), { headers: { 'Content-Type': 'application/json' } });
const id = marketStrategySummary().release.id;
const registered = { kind: 'release' as const, releaseId: id, includeArchived: false };
beforeEach(() => vi.spyOn(Date, 'now').mockReturnValue(Date.parse(MARKET_STRATEGY_NOW)));
afterEach(() => {
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
  vi.useRealTimers();
});
function setup(
  initial: MarketStrategySelection = registered,
  researchEnabled = true,
  prepare?: (summary: MarketStrategySummary) => void,
) {
  const summary = marketStrategySummary();
  prepare?.(summary);
  const state = {
    summary,
    directory: marketStrategyDirectory(),
    directoryNext: marketStrategyDirectory(),
    history: marketStrategyHistory(summary),
    historyNext: marketStrategyHistory(summary, []),
    intercept: null as
      | null
      | ((url: URL, init?: RequestInit) => Response | Promise<Response> | undefined),
  };
  const calls: { url: URL; init?: RequestInit }[] = [];
  const fetch = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = new URL(String(input), 'http://localhost');
    calls.push({ url, init });
    const custom = state.intercept?.(url, init);
    if (custom) return custom;
    if (url.pathname.endsWith('/observations'))
      return json(url.searchParams.has('cursor') ? state.historyNext : state.history);
    if (url.pathname === '/api/v1/market-strategies')
      return json(url.searchParams.has('cursor') ? state.directoryNext : state.directory);
    if (url.pathname === `/api/v1/market-strategies/${state.summary.release.id}`)
      return json(state.summary);
    throw new Error(`Unexpected fixture read ${url.pathname}`);
  });
  vi.stubGlobal('fetch', fetch);
  let select!: (value: MarketStrategySelection) => void;
  const onStrategy = vi.fn(),
    client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  function Harness() {
    const [selection, setSelection] = useState(initial);
    useEffect(() => {
      select = setSelection;
    }, [setSelection]);
    return (
      <QueryClientProvider client={client}>
        <MarketStrategyProvider
          scope="fixture"
          instrumentId="TEST:MKT05"
          selection={selection}
          selectionInvalid={selection === null}
          onSelectionChange={setSelection}
          researchEnabled={researchEnabled}
        >
          <MarketStrategyCard
            onStrategy={onStrategy}
            fixedSlot={(selector) => (
              <aside aria-label="固定价格观察">
                {selector}
                <h2>原固定 MA 卡</h2>
              </aside>
            )}
          />
          <div aria-label="独立实验报告">账户 B · fixed-report · 自选范围不变</div>
          <MarketStrategyHistory fixedSlot={<section>原固定 MA 历史</section>} />
        </MarketStrategyProvider>
      </QueryClientProvider>
    );
  }
  const view = render(<Harness />);
  return {
    state,
    calls,
    client,
    fetch,
    onStrategy,
    select: (value: MarketStrategySelection) => act(() => select(value)),
    ...view,
  };
}
const card = () => screen.getByRole('complementary', { name: '所选注册策略观察' });
describe('same-page independently selected market strategy', () => {
  it.each(['valid-until', 'worker-heartbeat', 'reading-age'] as const)(
    'expires %s evidence while refetch is pending, without wall-clock reactivation',
    async (kind) => {
      vi.useFakeTimers();
      vi.setSystemTime(new Date(MARKET_STRATEGY_NOW));
      let now = 0;
      vi.spyOn(performance, 'now').mockImplementation(() => now);
      const view = setup(registered, true, (summary) => {
        if (kind === 'valid-until')
          summary.runtime.latest_observation!.valid_until = '2026-09-16T11:00:01Z';
        if (kind === 'worker-heartbeat') summary.runtime.worker_last_scan = '2026-09-16T10:57:01Z';
      });
      await act(async () => {
        await vi.advanceTimersByTimeAsync(1);
      });
      expect(within(card()).getByText('当前有效观察')).toBeVisible();
      view.state.intercept = () => new Promise<Response>(() => {});
      fireEvent.click(within(card()).getByRole('button', { name: '刷新所选观察' }));
      now = kind === 'reading-age' ? 180001 : 1002;
      vi.setSystemTime(new Date('2000-01-01T00:00:00Z'));
      await act(async () => {
        await vi.advanceTimersByTimeAsync(now);
      });
      expect(within(card()).queryByText('当前有效观察')).toBeNull();
      expect(within(card()).getByText('记录目标仓位')).toBeVisible();
      expect(within(card()).queryByText('本次后台心跳已核对')).toBeNull();
      view.unmount();
    },
  );
  it('starts fixed without eagerly fetching the directory, and loads choices only when requested', async () => {
    const { calls } = setup({ kind: 'fixed' });
    expect(screen.getByText('原固定 MA 卡')).toBeVisible();
    expect(screen.getByText('原固定 MA 历史')).toBeVisible();
    expect(calls).toHaveLength(0);
    fireEvent.focus(screen.getByRole('combobox', { name: '选择市场策略' }));
    expect(await screen.findByRole('option', { name: '双均线趋势 · v1' })).toBeInTheDocument();
    expect(calls).toHaveLength(1);
  });
  it('shows useful judgment, metadata and times without needing provenance expansion', async () => {
    const { onStrategy, calls } = setup();
    await within(card()).findByText('当前有效观察');
    expect(within(card()).getByText('偏多')).toBeVisible();
    expect(within(card()).getByText('90%')).toBeVisible();
    expect(within(card()).getByText('现金 10%')).toBeVisible();
    expect(within(card()).getByText(/TEST:MKT05 · 方向与目标权重/)).toBeVisible();
    expect(within(card()).getByText('记录有效至')).toBeVisible();
    expect(within(card()).getByText('输入截止')).toBeVisible();
    expect(within(card()).getByText('实际生成')).toBeVisible();
    expect(
      within(card()).queryByText(marketStrategySummary().runtime.latest_observation!.explanation),
    ).toBeNull();
    fireEvent.click(within(card()).getByRole('button', { name: '查看此发布策略' }));
    expect(onStrategy).toHaveBeenCalledWith({
      kind: 'release',
      releaseId: id,
      scope: 'fixture',
      instrumentId: 'TEST:MKT05',
    });
    expect(
      calls.every((c) => c.init?.method === 'GET' && c.init.cache === 'no-store' && !c.init.body),
    ).toBe(true);
    expect(calls.some((c) => c.url.pathname === '/api/v1/market-strategies')).toBe(false);
    expect(screen.getByLabelText('独立实验报告')).toHaveTextContent(
      '账户 B · fixed-report · 自选范围不变',
    );
  });
  it.each([
    'expired',
    'old-revision',
    'insufficient',
    'initialization',
    'paused',
    'research-disabled',
    'failure',
  ] as const)('does not treat %s as a current valid signal', async (kind) => {
    const { state } = setup();
    const row = state.summary.runtime.latest_observation!;
    if (kind === 'expired') row.valid_until = '2026-09-16T10:59:59Z';
    if (kind === 'old-revision')
      state.summary.release.instance.revision = state.summary.runtime.instance.revision = 2;
    if (kind === 'insufficient')
      Object.assign(row, {
        status: 'insufficient',
        direction: null,
        target_weight: null,
        cash_weight: null,
        reason_code: 'INSUFFICIENT_SAMPLES',
        metrics: [],
      });
    if (kind === 'initialization') row.kind = 'initialization';
    if (kind === 'paused')
      state.summary.release.instance.desired_state =
        state.summary.runtime.instance.desired_state =
        state.summary.release.instance.actual_state =
        state.summary.runtime.instance.actual_state =
          'paused';
    if (kind === 'research-disabled') state.summary.instrument_research_enabled = false;
    if (kind === 'failure') {
      state.summary.release.instance.actual_state = state.summary.runtime.instance.actual_state =
        'blocked';
      state.summary.runtime.last_run!.status = 'failed';
      state.summary.runtime.last_run!.reason_code = 'PROCESSING_FAILED';
    }
    await within(card()).findByText('当前有效观察');
    fireEvent.click(within(card()).getByRole('button', { name: '刷新所选观察' }));
    await within(card()).findByText('记录目标仓位');
    expect(within(card()).queryByText('当前有效观察')).toBeNull();
    if (kind === 'insufficient') {
      expect(within(card()).queryByText('中性')).toBeNull();
      expect(within(card()).queryByText('0%')).toBeNull();
    }
    if (kind === 'failure')
      expect(within(card()).getByText(/最近任务：计算失败 · PROCESSING_FAILED/)).toBeVisible();
  });
  it('requires an explicit read for quote-only historical evidence and never activates it', async () => {
    const { calls } = setup(registered, false);
    expect(calls).toHaveLength(0);
    fireEvent.click(within(card()).getByRole('button', { name: '查看所选策略只读历史' }));
    expect(await within(card()).findByText('记录目标仓位')).toBeVisible();
    expect(within(card()).getByText(/仅行情能力/)).toBeVisible();
    expect(within(card()).queryByText('当前有效观察')).toBeNull();
    expect(await screen.findByText('展开本条观察依据')).toBeVisible();
  });
  it('holds full calculation, source hashes and record evidence on the same page', async () => {
    setup();
    const history = screen.getByRole('region', { name: '所选策略观察记录' });
    fireEvent.click(await within(history).findByText('展开本条观察依据'));
    expect(
      within(history).getByText(marketStrategySummary().runtime.latest_observation!.explanation),
    ).toBeVisible();
    expect(within(history).getByText('输入 / 计算指纹')).toBeVisible();
    expect(screen.queryByRole('dialog')).toBeNull();
  });
  it.each([403, 404, 'bad200'] as const)(
    'withdraws both summary and history on a later %s response',
    async (failure) => {
      const { state, client } = setup();
      await within(card()).findByText('当前有效观察');
      fireEvent.click(await screen.findByText('展开本条观察依据'));
      state.intercept = (url) =>
        !url.pathname.endsWith('/observations') && url.pathname.endsWith(id)
          ? failure === 'bad200'
            ? json({
                ...state.summary,
                runtime: { ...state.summary.runtime, worker_status: ['online'] },
              })
            : new Response('<html>PRIVATE</html>', { status: failure })
          : undefined;
      fireEvent.click(within(card()).getByRole('button', { name: '刷新所选观察' }));
      await within(card()).findByRole('alert');
      expect(screen.queryByText('当前有效观察')).toBeNull();
      expect(screen.queryByText('输入 / 计算指纹')).toBeNull();
      expect(screen.queryByText('PRIVATE')).toBeNull();
      expect(
        client
          .getQueryCache()
          .findAll({ queryKey: ['service', 'market-strategies', 'fixture', 'TEST:MKT05'] })
          .every((q) => q.state.data === undefined),
      ).toBe(true);
      expect(screen.getByLabelText('独立实验报告')).toHaveTextContent('fixed-report');
    },
  );
  it('does not fall back from an invalid selection to saved or newest versions', () => {
    const { calls } = setup(null);
    expect(within(card()).getByText(/策略选择无效/)).toBeVisible();
    expect(calls).toHaveLength(0);
    expect(screen.queryByText('原固定 MA 卡')).toBeNull();
  });
  it.each(['directory', 'history'] as const)(
    'withdraws the entire registered subject on invalid cross-page %s members',
    async (kind) => {
      const { state } = setup();
      await within(card()).findByText('当前有效观察');
      await screen.findByText('展开本条观察依据');
      if (kind === 'directory') {
        state.directory = {
          ...marketStrategyDirectory(),
          total_count: 2,
          next_cursor: 'next-page',
        };
        state.directoryNext = { ...marketStrategyDirectory(), total_count: 2 };
        fireEvent.focus(screen.getByRole('combobox'));
        fireEvent.click(await screen.findByRole('button', { name: '加载更多策略' }));
      } else {
        state.history = {
          ...marketStrategyHistory(state.summary),
          total_count: 2,
          next_cursor: 'next-page',
        };
        state.historyNext = { ...marketStrategyHistory(state.summary), total_count: 2 };
        fireEvent.click(screen.getByRole('button', { name: '刷新所选历史' }));
        fireEvent.click(await screen.findByRole('button', { name: '再加载 20 条所选观察' }));
      }
      expect((await within(card()).findAllByRole('alert')).length).toBeGreaterThan(0);
      expect(screen.queryByText('当前有效观察')).toBeNull();
      expect(screen.queryByText('展开本条观察依据')).toBeNull();
      expect(screen.getByLabelText('独立实验报告')).toHaveTextContent('fixed-report');
    },
  );
  it('changes explicitly between a registered release and fixed rule without changing experiment context', async () => {
    setup({ kind: 'fixed' });
    fireEvent.focus(screen.getByRole('combobox'));
    await screen.findByRole('option', { name: '双均线趋势 · v1' });
    fireEvent.change(screen.getByRole('combobox'), { target: { value: id } });
    await within(card()).findByText('当前有效观察');
    fireEvent.change(screen.getByRole('combobox'), { target: { value: 'fixed' } });
    expect(screen.getByText('原固定 MA 卡')).toBeVisible();
    expect(screen.getByText('原固定 MA 历史')).toBeVisible();
    expect(screen.getByLabelText('独立实验报告')).toHaveTextContent('账户 B');
  });
  it('withdraws directory choices on 409 and refreshes only its context, preserving expanded history', async () => {
    const { state, calls } = setup();
    fireEvent.click(await screen.findByText('展开本条观察依据'));
    const last = marketStrategyChoice(
      marketStrategySummary('10000000-0000-4000-8000-000000000002'),
    );
    state.directory = {
      ...marketStrategyDirectory([last]),
      total_count: 2,
      next_cursor: 'next-page',
    };
    state.intercept = (url) =>
      url.pathname === '/api/v1/market-strategies' && url.searchParams.has('cursor')
        ? new Response('', { status: 409 })
        : undefined;
    fireEvent.focus(screen.getByRole('combobox'));
    await screen.findByText('已载入 1 / 2 个注册发布');
    const previousHistoryReads = calls.filter((c) =>
      c.url.pathname.endsWith('/observations'),
    ).length;
    fireEvent.click(screen.getByRole('button', { name: '加载更多策略' }));
    await waitFor(() =>
      expect(screen.queryByRole('option', { name: '双均线趋势 · v1' })).not.toBeNull(),
    );
    await screen.findByText('固定读取上下文已变化，请刷新本区块重新核对。');
    expect(screen.queryByText('已载入 1 / 2 个注册发布')).toBeNull();
    state.directory = marketStrategyDirectory();
    fireEvent.click(screen.getByRole('button', { name: '重新核对策略' }));
    await screen.findByText('已载入 1 / 1 个注册发布');
    expect(screen.getByText('输入 / 计算指纹')).toBeVisible();
    expect(calls.filter((c) => c.url.pathname.endsWith('/observations'))).toHaveLength(
      previousHistoryReads,
    );
  });
  it.each([409, 503])(
    'handles history continuation %s with the appropriate new-context or same-cursor action',
    async (status) => {
      const { state, calls } = setup();
      const rows = Array.from({ length: 21 }, (_, n) => ({
        ...structuredClone(state.summary.runtime.latest_observation!),
        id: (n + 101).toString(16).padStart(64, '0'),
      }));
      state.history = {
        ...marketStrategyHistory(state.summary, rows.slice(0, 20)),
        total_count: 21,
        next_cursor: 'next-page',
      };
      state.historyNext = {
        ...marketStrategyHistory(state.summary, rows.slice(20)),
        total_count: 21,
      };
      let refuse = true;
      state.intercept = (url) =>
        url.pathname.endsWith('/observations') && url.searchParams.has('cursor') && refuse
          ? new Response('', { status })
          : undefined;
      const history = screen.getByRole('region', { name: '所选策略观察记录' });
      fireEvent.click(await within(history).findByRole('button', { name: '再加载 20 条所选观察' }));
      await within(history).findByRole('alert');
      expect(within(history).getAllByText('展开本条观察依据').length).toBeGreaterThan(0);
      refuse = false;
      if (status === 409) {
        state.history = { ...state.history, context: 'new-history-context' };
        fireEvent.click(within(history).getByRole('button', { name: '重新读取本版本历史' }));
        await waitFor(() =>
          expect(
            calls.filter(
              (c) => c.url.pathname.endsWith('/observations') && !c.url.searchParams.has('cursor'),
            ).length,
          ).toBe(2),
        );
      } else {
        fireEvent.click(within(history).getByRole('button', { name: '重新核对策略' }));
        await waitFor(() => expect(within(history).queryByRole('alert')).toBeNull());
        expect(
          calls.filter(
            (c) => c.url.pathname.endsWith('/observations') && !c.url.searchParams.has('cursor'),
          ),
        ).toHaveLength(1);
      }
    },
  );
  it('aborts an old exact release and cannot let its late refusal withdraw the new subject', async () => {
    const { state, select } = setup();
    await within(card()).findByText('当前有效观察');
    let finish!: (value: Response) => void, signal: AbortSignal | null | undefined;
    state.intercept = (url, init) =>
      url.pathname.endsWith(id)
        ? ((signal = init?.signal),
          new Promise((resolve) => {
            finish = resolve;
          }))
        : undefined;
    fireEvent.click(within(card()).getByRole('button', { name: '刷新所选观察' }));
    await waitFor(() => expect(signal).toBeDefined());
    state.summary = marketStrategySummary('10000000-0000-4000-8000-000000000002');
    state.history = marketStrategyHistory(state.summary);
    select({ ...registered, releaseId: state.summary.release.id });
    await within(card()).findByText('当前有效观察');
    await act(async () => finish(new Response('', { status: 403 })));
    expect(signal!.aborted).toBe(true);
    expect(within(card()).getByText('当前有效观察')).toBeVisible();
  });
});
