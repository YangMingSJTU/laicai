import { Activity } from 'react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import {
  MarketStrategyCard,
  MarketStrategyHistory,
  MarketStrategyProvider,
} from './MarketStrategy';
import { MarketDisclosureProvider } from './market-disclosures';
import { MarketQueryIntentProvider } from './market-query-intents';
import {
  MARKET_STRATEGY_NOW,
  marketStrategyChoice,
  marketStrategyDirectory,
  marketStrategyHistory,
  marketStrategySummary,
} from './market-strategy.test-support';
import type { MarketStrategySelection } from './market-strategy-api';
import { MarketStrategyApiError } from './market-strategy-api';
import {
  MARKET_QUERY_READING_FOCUS_EVENT,
  type MarketQueryReadingFocus,
} from './market-query-reading-focus';

const api = vi.hoisted(() => ({ directory: vi.fn(), history: vi.fn(), summary: vi.fn() }));
vi.mock('./market-strategy-api', async (original) => ({
  ...(await original<typeof import('./market-strategy-api')>()),
  getMarketStrategyDirectory: api.directory,
  getMarketStrategyHistory: api.history,
  getMarketStrategySummary: api.summary,
}));

const ID = 'TEST:MKT05';
const summary = marketStrategySummary();
const selection = {
  kind: 'release' as const,
  releaseId: summary.release.id,
  includeArchived: false,
};
function rows(count = 21) {
  return Array.from({ length: count }, (_, index) => ({
    ...structuredClone(summary.runtime.latest_observation!),
    id: (1000 - index).toString(16).padStart(64, '0'),
  }));
}
function page(next = false) {
  return {
    ...marketStrategyHistory(summary, next ? rows().slice(20) : rows().slice(0, 20)),
    total_count: 21,
    next_cursor: next ? null : 'history-next',
  };
}
function choices(next = false, archived = false) {
  const items = Array.from({ length: 21 }, (_, index) =>
    marketStrategyChoice(
      marketStrategySummary(
        `10000000-0000-4000-8000-${(1000 - index).toString().padStart(12, '0')}`,
      ),
    ),
  );
  return {
    ...marketStrategyDirectory(next ? items.slice(20) : items.slice(0, 20)),
    include_archived: archived,
    total_count: 21,
    context: `directory-${archived}`,
    next_cursor: next ? null : 'directory-next',
  };
}
function content(
  client: QueryClient,
  options: {
    visible?: boolean;
    research?: boolean;
    selected?: MarketStrategySelection;
    ready?: boolean;
  } = {},
) {
  return (
    <QueryClientProvider client={client}>
      <Activity mode={options.visible === false ? 'hidden' : 'visible'}>
        <MarketDisclosureProvider scope="fixture" instrumentId={ID}>
          <MarketQueryIntentProvider scope="fixture" instrumentId={ID}>
            <MarketStrategyProvider
              scope="fixture"
              instrumentId={ID}
              selection={options.selected ?? selection}
              selectionInvalid={false}
              onSelectionChange={vi.fn()}
              researchEnabled={options.research ?? true}
              readingReady={options.ready ?? true}
            >
              <MarketStrategyCard
                onStrategy={vi.fn()}
                fixedSlot={(selector) => <aside>{selector}固定价格卡</aside>}
              />
              <MarketStrategyHistory fixedSlot={<section>固定历史</section>} />
            </MarketStrategyProvider>
          </MarketQueryIntentProvider>
        </MarketDisclosureProvider>
      </Activity>
    </QueryClientProvider>
  );
}
function mount(options: Parameters<typeof content>[1] = {}, client = new QueryClient()) {
  const view = render(content(client, options));
  return {
    ...view,
    client,
    visible: (visible: boolean) => view.rerender(content(client, { ...options, visible })),
  };
}
const historyRegion = () => screen.getByRole('region', { name: '所选策略观察记录' });
const visibleRows = () => within(historyRegion()).getAllByText('展开本条观察依据');

beforeEach(() => {
  vi.resetAllMocks();
  sessionStorage.clear();
  vi.spyOn(Date, 'now').mockReturnValue(Date.parse(MARKET_STRATEGY_NOW));
  api.summary.mockResolvedValue(structuredClone(summary));
  api.directory.mockResolvedValue(marketStrategyDirectory());
  api.history.mockImplementation(async (options: { cursor?: string }) => page(!!options.cursor));
});
afterEach(() => {
  vi.restoreAllMocks();
  vi.useRealTimers();
});

describe('registered strategy independent reading continuity', () => {
  it('remembers requested directory opening but rereads a fresh first page on a real mount', async () => {
    const first = mount();
    fireEvent.focus(screen.getByRole('combobox'));
    await screen.findByText('已载入 1 / 1 个注册发布');
    first.unmount();
    mount({}, first.client);
    await waitFor(() => expect(api.directory).toHaveBeenCalledTimes(2));
    expect(await screen.findByText('已载入 1 / 1 个注册发布')).toBeVisible();
    expect(api.directory.mock.calls[1][0]).not.toHaveProperty('cursor', 'history-next');
  });

  it('does not replay old history page parameters after a true provider remount', async () => {
    const first = mount();
    const append = await screen.findByRole('button', { name: '再加载 20 条所选观察' });
    fireEvent.click(append);
    await waitFor(() => expect(visibleRows()).toHaveLength(21));
    first.unmount();
    mount({}, first.client);
    await waitFor(() => expect(api.history).toHaveBeenCalledTimes(3));
    expect(api.history.mock.calls[2][0].cursor).toBeUndefined();
    await waitFor(() => expect(visibleRows()).toHaveLength(20));
  });

  it('keeps the same focused append button throughout a pending page and terminal success', async () => {
    mount();
    const append = await screen.findByRole('button', { name: '再加载 20 条所选观察' });
    let finish!: (value: ReturnType<typeof page>) => void;
    api.history.mockImplementationOnce(() => new Promise((resolve) => (finish = resolve)));
    append.focus();
    fireEvent.click(append);
    expect(append).not.toBeDisabled();
    await waitFor(() => expect(append).toHaveAttribute('aria-disabled', 'true'));
    expect(append).toHaveFocus();
    await act(async () => finish(page(true)));
    await waitFor(() => expect(visibleRows()).toHaveLength(21));
    expect(append).toBeInTheDocument();
    expect(append).toHaveFocus();
    expect(append).toHaveAttribute('aria-disabled', 'true');
    expect(append).toHaveAttribute('tabindex', '-1');
  });

  it('remembers only expanded preview preference rather than the old fetched row count', async () => {
    const first = mount();
    fireEvent.click(await screen.findByRole('button', { name: '展开已读取的其余 17 条' }));
    await waitFor(() => expect(visibleRows()).toHaveLength(20));
    first.unmount();
    mount({}, first.client);
    await waitFor(() => expect(api.history).toHaveBeenCalledTimes(2));
    await waitFor(() => expect(visibleRows()).toHaveLength(20));
    expect(api.history.mock.calls[1][0].cursor).toBeUndefined();
  });

  it('restores exact immutable observation evidence disclosure on a fresh mount', async () => {
    const first = mount();
    const evidence = (await screen.findAllByText('展开本条观察依据'))[0].closest('details')!;
    fireEvent.click(within(evidence).getByText('展开本条观察依据'));
    expect(evidence).toHaveAttribute('open');
    fireEvent(evidence, new Event('toggle'));
    first.unmount();
    mount({}, first.client);
    await waitFor(() => expect(api.history).toHaveBeenCalledTimes(2));
    await waitFor(() => expect(visibleRows()[0].closest('details')).toHaveAttribute('open'));
  });

  it('never turns remembered opening into quote-only permission on a new mount', async () => {
    const first = mount({ research: false });
    expect(api.summary).not.toHaveBeenCalled();
    expect(api.history).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole('button', { name: '查看所选策略只读历史' }));
    await screen.findAllByText('展开本条观察依据');
    first.unmount();
    api.summary.mockClear();
    api.history.mockClear();
    mount({ research: false }, first.client);
    expect(api.summary).not.toHaveBeenCalled();
    expect(api.history).not.toHaveBeenCalled();
    expect(screen.getByRole('button', { name: '查看所选策略只读历史' })).toBeVisible();
  });

  it('uses one stable directory append control through same-cursor 503 retry and completion', async () => {
    api.directory.mockImplementation(async (options: { cursor?: string }) =>
      choices(!!options.cursor),
    );
    mount();
    fireEvent.focus(screen.getByRole('combobox'));
    const append = await screen.findByRole('button', { name: '加载更多策略' });
    api.directory.mockRejectedValueOnce(new MarketStrategyApiError('UNAVAILABLE', 503));
    append.focus();
    fireEvent.click(append);
    await screen.findByRole('button', { name: '重试本批策略下一页' });
    expect(append).toHaveFocus();
    expect(append).toBeInTheDocument();
    fireEvent.click(append);
    await screen.findByText('已载入 21 / 21 个注册发布');
    expect(api.directory.mock.calls[1][0]).toEqual(api.directory.mock.calls[2][0]);
    expect(append).toHaveTextContent('已读完本批策略');
    expect(append).toHaveFocus();
    expect(append).toHaveAttribute('aria-disabled', 'true');
    fireEvent.click(append);
    expect(api.directory).toHaveBeenCalledTimes(3);
  });

  it('closes only its pending directory and ignores a late refusal after reopening', async () => {
    mount();
    await screen.findAllByText('展开本条观察依据');
    let refuse!: (value: unknown) => void;
    let oldSignal!: AbortSignal;
    api.directory.mockImplementationOnce((_options, signal: AbortSignal) => {
      oldSignal = signal;
      return new Promise((_resolve, reject) => (refuse = reject));
    });
    fireEvent.focus(screen.getByRole('combobox'));
    const toggle = screen.getByRole('button', { name: '收起策略目录' });
    fireEvent.click(toggle);
    await waitFor(() => expect(oldSignal.aborted).toBe(true));
    fireEvent.click(toggle);
    await screen.findByText('已载入 1 / 1 个注册发布');
    await act(async () => refuse(new MarketStrategyApiError('UNAVAILABLE', 403)));
    expect(screen.getByText('已载入 1 / 1 个注册发布')).toBeVisible();
    expect(screen.getByText('当前有效观察')).toBeVisible();
    expect(api.history).toHaveBeenCalledTimes(1);
  });

  it('returns directory focus only when the removed subtree still owns it', async () => {
    mount();
    fireEvent.focus(screen.getByRole('combobox'));
    await screen.findByText('已载入 1 / 1 个注册发布');
    const toggle = screen.getByRole('button', { name: '收起策略目录' });
    screen.getByRole('checkbox', { name: '包含已归档策略' }).focus();
    fireEvent.click(toggle);
    expect(toggle).toHaveFocus();
    fireEvent.click(toggle);
    await screen.findByText('已载入 1 / 1 个注册发布');
    const select = screen.getByRole('combobox');
    select.focus();
    fireEvent.click(toggle);
    expect(select).toHaveFocus();
  });

  it('changes archive filters into a fresh directory without re-reading the history', async () => {
    api.directory.mockImplementation(
      async (options: { cursor?: string; includeArchived: boolean }) =>
        choices(!!options.cursor, options.includeArchived),
    );
    mount();
    await screen.findAllByText('展开本条观察依据');
    fireEvent.focus(screen.getByRole('combobox'));
    const more = await screen.findByRole('button', { name: '加载更多策略' });
    fireEvent.click(more);
    await screen.findByText('已载入 21 / 21 个注册发布');
    const archive = screen.getByRole('checkbox', { name: '包含已归档策略' });
    fireEvent.click(archive);
    await screen.findByText('已载入 20 / 21 个注册发布');
    fireEvent.click(archive);
    await waitFor(() => expect(api.directory).toHaveBeenCalledTimes(4));
    expect(api.directory.mock.calls[3][0]).toMatchObject({ includeArchived: false, limit: 20 });
    expect(api.directory.mock.calls[3][0].cursor).toBeUndefined();
    expect(api.history).toHaveBeenCalledTimes(1);
  });

  it('manually rereads a healthy directory from its first twenty without invalidating history', async () => {
    api.directory.mockImplementation(async (options: { cursor?: string }) =>
      choices(!!options.cursor),
    );
    mount();
    await screen.findAllByText('展开本条观察依据');
    fireEvent.focus(screen.getByRole('combobox'));
    fireEvent.click(await screen.findByRole('button', { name: '加载更多策略' }));
    await screen.findByText('已载入 21 / 21 个注册发布');
    fireEvent.click(screen.getByRole('button', { name: '重新读取策略目录' }));
    await screen.findByText('已载入 20 / 21 个注册发布');
    expect(api.directory).toHaveBeenCalledTimes(3);
    expect(api.directory.mock.calls[2][0]).toMatchObject({ limit: 20 });
    expect(api.directory.mock.calls[2][0].cursor).toBeUndefined();
    expect(api.history).toHaveBeenCalledTimes(1);
  });

  it('preserves a fixed history reader during Activity but rechecks current summary honestly', async () => {
    const view = mount();
    const append = await screen.findByRole('button', { name: '再加载 20 条所选观察' });
    fireEvent.click(append);
    await waitFor(() => expect(visibleRows()).toHaveLength(21));
    const oldRow = visibleRows()[0];
    let finish!: (value: typeof summary) => void;
    api.summary.mockImplementationOnce(() => new Promise((resolve) => (finish = resolve)));
    view.visible(false);
    view.visible(true);
    await screen.findByText('正在重新核对，旧观察非当前结果');
    expect(screen.queryByText('当前有效观察')).toBeNull();
    expect(visibleRows()[0]).toBe(oldRow);
    expect(api.history).toHaveBeenCalledTimes(2);
    await act(async () => finish(structuredClone(summary)));
    await screen.findByText('当前有效观察');
    expect(visibleRows()).toHaveLength(21);
    expect(api.history).toHaveBeenCalledTimes(2);
  });

  it('cancels an unfinished history append on Activity without a false settled event', async () => {
    const events: MarketQueryReadingFocus[] = [];
    const listen = (event: Event) =>
      events.push((event as CustomEvent<MarketQueryReadingFocus>).detail);
    window.addEventListener(MARKET_QUERY_READING_FOCUS_EVENT, listen);
    try {
      const view = mount();
      const append = await screen.findByRole('button', { name: '再加载 20 条所选观察' });
      let finish!: (value: ReturnType<typeof page>) => void;
      let signal!: AbortSignal;
      api.history.mockImplementationOnce((_options, _release, nextSignal: AbortSignal) => {
        signal = nextSignal;
        return new Promise((resolve) => (finish = resolve));
      });
      append.focus();
      fireEvent.click(append);
      await waitFor(() => expect(signal).toBeDefined());
      view.visible(false);
      expect(signal.aborted).toBe(true);
      await act(async () => finish(page(true)));
      view.visible(true);
      await screen.findByText('当前有效观察');
      expect(events.map((event) => event.phase)).toEqual(['start', 'cancel']);
      expect(visibleRows()).toHaveLength(20);
      expect(api.history).toHaveBeenCalledTimes(2);
    } finally {
      window.removeEventListener(MARKET_QUERY_READING_FOCUS_EVENT, listen);
    }
  });

  it('collapses preview locally, returning focus from removed evidence but never requesting a page', async () => {
    mount();
    const preview = await screen.findByRole('button', { name: '展开已读取的其余 17 条' });
    fireEvent.click(preview);
    const extra = visibleRows()[10];
    extra.focus();
    fireEvent.click(preview);
    expect(visibleRows()).toHaveLength(3);
    expect(preview).toHaveFocus();
    expect(preview).toHaveAttribute('aria-expanded', 'false');
    expect(api.history).toHaveBeenCalledTimes(1);
  });

  it('changes release without importing its predecessor preview preference', async () => {
    const view = mount();
    fireEvent.click(await screen.findByRole('button', { name: '展开已读取的其余 17 条' }));
    const next = marketStrategySummary('10000000-0000-4000-8000-000000000002');
    api.summary.mockResolvedValue(next);
    api.history.mockResolvedValue({
      ...marketStrategyHistory(
        next,
        rows()
          .slice(0, 20)
          .map((row) => ({
            ...row,
            release_id: next.release.id,
            strategy_version_id: next.release.strategy_version_id,
            config_hash: next.release.config_hash,
            code_hash: next.release.code_hash,
          })),
      ),
    });
    view.rerender(content(view.client, { selected: { ...selection, releaseId: next.release.id } }));
    await screen.findByRole('button', { name: '展开已读取的其余 17 条' });
    expect(visibleRows()).toHaveLength(3);
    expect(api.history.mock.calls.at(-1)![0]).toMatchObject({
      releaseId: next.release.id,
      limit: 20,
    });
  });

  it('does not start any registered reads during the provisional overview lifetime', async () => {
    sessionStorage.setItem(
      'laicai.market-query-intents.v1',
      JSON.stringify({
        version: 1,
        items: { [`fixture:${ID}`]: { 'strategy.directory': true } },
      }),
    );
    mount({ ready: false });
    expect(api.summary).not.toHaveBeenCalled();
    expect(api.history).not.toHaveBeenCalled();
    expect(api.directory).not.toHaveBeenCalled();
    expect(historyRegion()).not.toHaveAttribute('data-market-strategy-history');
  });

  it('does not expose a query-restoration marker before quote-only explicit reading', async () => {
    mount({ research: false });
    expect(historyRegion()).not.toHaveAttribute('data-market-strategy-history');
    fireEvent.click(screen.getByRole('button', { name: '查看所选策略只读历史' }));
    expect(historyRegion()).toHaveAttribute('data-market-strategy-history', 'registered');
    expect(historyRegion()).toHaveAttribute('data-market-layout-pending');
    await screen.findAllByText('展开本条观察依据');
    expect(historyRegion()).not.toHaveAttribute('data-market-layout-pending');
  });

  it.each([403, 404, 503])(
    'does not restore an unverified empty history after initial %s',
    async (status) => {
      api.history.mockRejectedValueOnce(new MarketStrategyApiError('UNAVAILABLE', status));
      mount();
      await within(historyRegion()).findByRole('alert');
      expect(historyRegion()).not.toHaveAttribute('data-market-strategy-history');
      expect(historyRegion()).not.toHaveAttribute('data-market-layout-pending');
    },
  );

  it('keeps focused history retry on the exact cursor and guards its completed control', async () => {
    mount();
    const append = await screen.findByRole('button', { name: '再加载 20 条所选观察' });
    api.history.mockRejectedValueOnce(new MarketStrategyApiError('UNAVAILABLE', 503));
    append.focus();
    fireEvent.click(append);
    await screen.findByRole('button', { name: '重试本批所选观察下一页' });
    expect(historyRegion()).toHaveAttribute('data-market-strategy-history', 'registered');
    expect(append).toHaveFocus();
    expect(visibleRows()).toHaveLength(20);
    fireEvent.click(append);
    await waitFor(() => expect(visibleRows()).toHaveLength(21));
    expect(api.history.mock.calls[1][0]).toEqual(api.history.mock.calls[2][0]);
    expect(append).toHaveFocus();
    expect(append).toHaveTextContent('已读完本批所选观察');
    fireEvent.click(append);
    expect(api.history).toHaveBeenCalledTimes(3);
  });

  it('keeps a 409 prefix without continuing it, then explicitly reads a new first page', async () => {
    mount();
    const append = await screen.findByRole('button', { name: '再加载 20 条所选观察' });
    api.history.mockRejectedValueOnce(new MarketStrategyApiError('UNAVAILABLE', 409));
    fireEvent.click(append);
    await screen.findByText('历史上下文已变化；仅保留此前固定时点的已读前缀，不继续拼接。');
    expect(visibleRows()).toHaveLength(20);
    expect(append).toHaveAttribute('aria-disabled', 'true');
    fireEvent.click(append);
    expect(api.history).toHaveBeenCalledTimes(2);
    fireEvent.click(screen.getByRole('button', { name: '重新读取本版本历史' }));
    await waitFor(() => expect(api.history).toHaveBeenCalledTimes(3));
    expect(api.history.mock.calls[2][0].cursor).toBeUndefined();
    await waitFor(() => expect(visibleRows()).toHaveLength(20));
  });

  it('moves focus to the surviving history heading when permission removes its expanded data', async () => {
    mount();
    fireEvent.click(await screen.findByRole('button', { name: '展开已读取的其余 17 条' }));
    visibleRows()[10].focus();
    api.summary.mockRejectedValueOnce(new MarketStrategyApiError('UNAVAILABLE', 403));
    fireEvent.click(screen.getByRole('button', { name: '刷新所选观察' }));
    await waitFor(() => expect(screen.queryByText('展开本条观察依据')).toBeNull());
    expect(screen.getByRole('heading', { name: '所选策略观察记录' })).toHaveFocus();
    expect(screen.queryByText('当前有效观察')).toBeNull();
    expect(historyRegion()).not.toHaveAttribute('data-market-strategy-history');
  });

  it.each([503, 403])(
    'disables the unavailable history refresh after summary %s but keeps explicit recovery',
    async (status) => {
      mount();
      await screen.findAllByText('展开本条观察依据');
      const card = screen.getByRole('complementary', { name: '所选注册策略观察' });
      const refresh = within(historyRegion()).getByRole('button', { name: '刷新所选历史' });
      api.summary.mockRejectedValueOnce(new MarketStrategyApiError('UNAVAILABLE', status));
      fireEvent.click(within(card).getByRole('button', { name: '刷新所选观察' }));
      await within(card).findByRole('alert');
      expect(refresh).toBeDisabled();
      const reads = api.history.mock.calls.length;
      fireEvent.click(refresh);
      expect(api.history).toHaveBeenCalledTimes(reads);
      fireEvent.click(within(card).getByRole('button', { name: '重新核对策略' }));
      await within(card).findByText('当前有效观察');
      await waitFor(() => expect(refresh).not.toBeDisabled());
      expect(api.summary).toHaveBeenCalledTimes(3);
      expect(api.history).toHaveBeenCalledTimes(reads + 1);
      expect(api.history.mock.calls.at(-1)![0].cursor).toBeUndefined();
      expect(visibleRows()).toHaveLength(3);
    },
  );

  it('settles a client-only preview append only after rendering new visible rows', async () => {
    const events: MarketQueryReadingFocus[] = [];
    const listen = (event: Event) =>
      events.push((event as CustomEvent<MarketQueryReadingFocus>).detail);
    window.addEventListener(MARKET_QUERY_READING_FOCUS_EVENT, listen);
    try {
      mount();
      const preview = await screen.findByRole('button', { name: '展开已读取的其余 17 条' });
      preview.focus();
      fireEvent.click(preview);
      expect(visibleRows()).toHaveLength(20);
      expect(events.map((event) => event.phase)).toEqual(['start', 'settled']);
      expect(events[0].token).toBe(events[1].token);
      expect(events[0].control).toBe(preview);
      expect(api.history).toHaveBeenCalledTimes(1);
    } finally {
      window.removeEventListener(MARKET_QUERY_READING_FOCUS_EVENT, listen);
    }
  });
});
