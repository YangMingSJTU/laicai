import { Activity, type ReactNode } from 'react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { act, cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { StockDailyRefreshStatus } from './StockDailyRefresh';
import { StockProfileRefreshStatus } from './StockProfileRefresh';
import { useStockDailyRefresh } from './use-stock-daily-refresh';
import { useStockProfileRefresh } from './use-stock-profile-refresh';
import { StockDistributionHistory } from './StockDistributionHistory';
import { queryFixture } from './stock-distribution-query.test-support';
import { stockDailyRefreshFixture } from './stock-daily-refresh.test-support';
import { stockProfileRefreshFixture } from './stock-profile-refresh.test-support';
import { MarketDisclosureProvider } from './market-disclosures';
import { MarketQueryIntentProvider } from './market-query-intents';
import { MarketStrategyHistory, MarketStrategyProvider } from './MarketStrategy';
import {
  MARKET_STRATEGY_NOW,
  marketStrategyDirectory,
  marketStrategyHistory,
  marketStrategySummary,
} from './market-strategy.test-support';
import { MarketExperimentSummary } from './MarketExperimentSummary';

const api = vi.hoisted(() => ({
  strategySummary: vi.fn(),
  strategyHistory: vi.fn(),
  strategyDirectory: vi.fn(),
  experimentDirectory: vi.fn(),
  experimentSummary: vi.fn(),
  experimentReports: vi.fn(),
}));
vi.mock('./market-strategy-api', async (original) => ({
  ...(await original<typeof import('./market-strategy-api')>()),
  getMarketStrategySummary: api.strategySummary,
  getMarketStrategyHistory: api.strategyHistory,
  getMarketStrategyDirectory: api.strategyDirectory,
}));
vi.mock('./market-experiment-api', async (original) => ({
  ...(await original<typeof import('./market-experiment-api')>()),
  getMarketExperimentDirectory: api.experimentDirectory,
  getMarketExperimentSummary: api.experimentSummary,
  getMarketExperimentReports: api.experimentReports,
}));

const STOCK = 'XSHG:600519';
const FIXTURE = 'TEST:MKT05';
const CHECKED = '2026-10-20T12:00:00Z';
const DISCLOSURES = 'laicai.market-disclosures.v1';
const clients: QueryClient[] = [];
let queryValue = queryFixture();
let queryStatus = 200;
const cases = [
  ['daily', 'stock daily source-check plan'],
  ['profile', 'stock profile source-check plan'],
  ['row', 'immutable query row raw fields'],
  ['batch', 'query snapshot and receipt evidence'],
  ['page', 'query receipt round and page evidence'],
  ['context', 'registered release history context'],
  ['gates', 'empty experiment read-only data gates'],
] as const;
type Kind = (typeof cases)[number][0];
const json = (value: unknown, status = 200) =>
  new Response(JSON.stringify(value), {
    status,
    headers: { 'Content-Type': 'application/json', 'Cache-Control': 'no-store' },
  });

function Daily() {
  const status = useStockDailyRefresh(STOCK);
  return <StockDailyRefreshStatus status={status} />;
}
function Profile() {
  const status = useStockProfileRefresh(STOCK);
  return <StockProfileRefreshStatus status={status} />;
}
type StrategyOptions = { releaseId?: string; includeArchived?: boolean; researchEnabled?: boolean };
function Strategy({ releaseId, includeArchived = false, researchEnabled = true }: StrategyOptions) {
  const summary = marketStrategySummary(releaseId);
  return (
    <MarketStrategyProvider
      scope="fixture"
      instrumentId={FIXTURE}
      selection={{ kind: 'release', releaseId: summary.release.id, includeArchived }}
      selectionInvalid={false}
      onSelectionChange={vi.fn()}
      researchEnabled={researchEnabled}
    >
      <MarketStrategyHistory fixedSlot={<p>Independent fixed history</p>} />
    </MarketStrategyProvider>
  );
}
function body(kind: Kind, options: StrategyOptions): ReactNode {
  if (kind === 'daily') return <Daily />;
  if (kind === 'profile') return <Profile />;
  if (kind === 'context') return <Strategy {...options} />;
  if (kind === 'gates')
    return <MarketExperimentSummary instrumentId={FIXTURE} scope="fixture" onStrategy={vi.fn()} />;
  return <StockDistributionHistory instrumentId={STOCK} />;
}
function tree(kind: Kind, client: QueryClient, visible = true, options: StrategyOptions = {}) {
  const instrument = kind === 'context' || kind === 'gates' ? FIXTURE : STOCK;
  const scope = instrument.startsWith('TEST:') ? 'fixture' : 'real';
  return (
    <QueryClientProvider client={client}>
      <MarketDisclosureProvider scope={scope} instrumentId={instrument}>
        <MarketQueryIntentProvider scope={scope} instrumentId={instrument}>
          <Activity mode={visible ? 'visible' : 'hidden'}>{body(kind, options)}</Activity>
        </MarketQueryIntentProvider>
      </MarketDisclosureProvider>
    </QueryClientProvider>
  );
}
function client() {
  const value = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  clients.push(value);
  return value;
}
function open(details: HTMLDetailsElement, value = true) {
  act(() => {
    details.open = value;
    fireEvent(details, new Event('toggle'));
  });
}
function remember(instrument: string, values: Record<string, unknown>) {
  const scope = instrument.startsWith('TEST:') ? 'fixture' : 'real';
  sessionStorage.setItem(
    DISCLOSURES,
    JSON.stringify({ version: 1, items: { [`${scope}:${instrument}`]: values } }),
  );
}
function setStrategy(options: StrategyOptions) {
  const summary = marketStrategySummary(options.releaseId);
  summary.include_archived = options.includeArchived ?? false;
  api.strategySummary.mockResolvedValue(summary);
  api.strategyHistory.mockResolvedValue(marketStrategyHistory(summary));
}
async function detail(kind: Kind): Promise<HTMLDetailsElement> {
  if (kind === 'daily' || kind === 'profile') {
    const title = kind === 'daily' ? '展开日线核查记录与计划' : '展开股票核查记录与计划';
    await screen.findByText(kind === 'daily' ? '日线来源按计划核查' : '按计划核查股票资料来源');
    return screen.getByText(title).closest('details')!;
  }
  if (kind === 'context')
    return (await screen.findByText('查看本次观察上下文')).closest('details')!;
  if (kind === 'gates') {
    const choose = screen.queryByRole('button', { name: '选择实验' });
    if (choose) fireEvent.click(choose);
    await screen.findByRole('button', { name: '创建实验（未开放）' });
    return screen.getByText('查看数据门槛与来源').closest('details')!;
  }
  const outer = screen.getByText('展开查询所得历史').closest('details')!;
  if (!outer.open) open(outer);
  await screen.findByText('已读 5 / 查询 9 条');
  if (kind === 'page') open(document.querySelector<HTMLDetailsElement>('.stock-query-evidence')!);
  const selector =
    kind === 'row'
      ? '.stock-query-raw'
      : kind === 'batch'
        ? '.stock-query-evidence'
        : '.stock-query-page-proof';
  return document.querySelector<HTMLDetailsElement>(selector)!;
}

beforeEach(() => {
  vi.resetAllMocks();
  sessionStorage.clear();
  localStorage.clear();
  window.history.replaceState({}, '', '/?page=market');
  vi.spyOn(Date, 'now').mockReturnValue(Date.parse(CHECKED));
  queryValue = queryFixture();
  queryStatus = 200;
  const summary = marketStrategySummary();
  api.strategySummary.mockResolvedValue(summary);
  api.strategyHistory.mockResolvedValue(marketStrategyHistory(summary));
  api.strategyDirectory.mockResolvedValue(marketStrategyDirectory());
  api.experimentDirectory.mockResolvedValue({
    contract: 'market-experiment-directory/v1',
    scope: 'fixture',
    instrument_id: FIXTURE,
    include_archived: false,
    checked_at: CHECKED,
    simulation_enabled: false,
    items: [],
    total_count: 0,
    context: 'passive-empty-directory',
    next_cursor: null,
  });
  vi.stubGlobal(
    'fetch',
    vi.fn(async (input: RequestInfo | URL) => {
      const path = new URL(String(input), 'http://localhost').pathname;
      if (path.endsWith('/stock-daily-refresh')) return json(stockDailyRefreshFixture());
      if (path.endsWith('/stock-profile-refresh')) {
        const status = stockProfileRefreshFixture();
        Object.assign(status, {
          checked_at: CHECKED,
          expires_at: '2026-10-20T12:01:00Z',
          last_attempt_at: '2026-10-20T11:00:00Z',
          last_finished_at: '2026-10-20T11:00:30Z',
          last_success_at: '2026-10-20T11:00:30Z',
          next_attempt_at: '2026-10-20T23:00:30Z',
        });
        return json(status);
      }
      if (path.endsWith('/stock-distributions'))
        return json(queryStatus === 200 ? queryValue : { detail: 'UNAVAILABLE' }, queryStatus);
      throw new Error('UNEXPECTED_PASSIVE_TEST_GET');
    }),
  );
});
afterEach(() => {
  cleanup();
  clients.splice(0).forEach((value) => value.clear());
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

describe('seven passive market disclosure families', () => {
  it.each(cases)('restores %s (%s) on a real provider remount', async (kind) => {
    if (kind === 'context') vi.mocked(Date.now).mockReturnValue(Date.parse(MARKET_STRATEGY_NOW));
    const cache = client();
    const first = render(tree(kind, cache));
    const original = await detail(kind);
    open(original);
    expect(original).toHaveAttribute('open');
    first.unmount();
    render(tree(kind, cache));
    const restored = await detail(kind);
    expect(restored).not.toBe(original);
    await waitFor(() => expect(restored).toHaveAttribute('open'));
    expect(restored).toBeVisible();
  });

  it.each(cases)('persists an explicit close for %s (%s)', async (kind) => {
    if (kind === 'context') vi.mocked(Date.now).mockReturnValue(Date.parse(MARKET_STRATEGY_NOW));
    const cache = client();
    const first = render(tree(kind, cache));
    const original = await detail(kind);
    open(original);
    open(original, false);
    expect(original).not.toHaveAttribute('open');
    first.unmount();
    render(tree(kind, cache));
    expect(await detail(kind)).not.toHaveAttribute('open');
  });

  it.each(['row', 'batch', 'page'] as const)(
    'uses the immutable %s identity when a receipt changes but the snapshot is unchanged',
    async (kind) => {
      const initial = queryValue;
      const first = render(tree(kind, client()));
      open(await detail(kind));
      first.unmount();
      queryValue = queryFixture({ seconds: 60 });
      expect(queryValue.context.snapshot_id).toBe(initial.context.snapshot_id);
      expect(queryValue.context.receipt_id).not.toBe(initial.context.receipt_id);
      render(tree(kind, client()));
      const next = await detail(kind);
      expect(next.open).toBe(kind === 'row');
    },
  );

  it('does not transfer a raw row preference to a new immutable snapshot', async () => {
    const initial = queryValue.context.snapshot_id;
    const first = render(tree('row', client()));
    open(await detail('row'));
    first.unmount();
    queryValue = queryFixture({ cash: '2.34570' });
    expect(queryValue.context.snapshot_id).not.toBe(initial);
    render(tree('row', client()));
    expect(await detail('row')).not.toHaveAttribute('open');
  });

  it('keeps each receipt round and page separate while retaining the chosen page', async () => {
    const first = render(tree('page', client()));
    open(await detail('page'));
    const pages = [...document.querySelectorAll<HTMLDetailsElement>('.stock-query-page-proof')];
    expect(pages).toHaveLength(4);
    expect(pages.map((page) => page.open)).toEqual([true, false, false, false]);
    first.unmount();
    render(tree('page', client()));
    await detail('page');
    expect(
      [...document.querySelectorAll<HTMLDetailsElement>('.stock-query-page-proof')].map(
        (page) => page.open,
      ),
    ).toEqual([true, false, false, false]);
  });

  it.each(['release', 'archive'] as const)(
    'does not transfer registered context to another %s',
    async (change) => {
      vi.mocked(Date.now).mockReturnValue(Date.parse(MARKET_STRATEGY_NOW));
      const first = render(tree('context', client()));
      open(await detail('context'));
      first.unmount();
      const options =
        change === 'release'
          ? { releaseId: '00000000-0000-0000-0000-000000000002' }
          : { includeArchived: true };
      setStrategy(options);
      render(tree('context', client(), true, options));
      expect(await detail('context')).not.toHaveAttribute('open');
    },
  );

  it.each(['row', 'batch', 'page'] as const)(
    'a remembered %s never opens or queries the independent history reader',
    (kind) => {
      const { snapshot_id: snapshot, receipt_id: receipt } = queryValue.context;
      const key =
        kind === 'row'
          ? `stock.query-row:${snapshot}:1`
          : kind === 'batch'
            ? `stock.query-evidence:${snapshot}:${receipt}`
            : `stock.query-page:${receipt}:1:1`;
      remember(STOCK, { [key]: true });
      render(tree(kind, client()));
      expect(screen.getByText('展开查询所得历史').closest('details')).not.toHaveAttribute('open');
      expect(document.querySelector('.stock-query-raw')).toBeNull();
      expect(fetch).not.toHaveBeenCalled();
    },
  );

  it('the empty experiment gate preference neither chooses an account nor opens the directory', () => {
    remember(FIXTURE, { 'experiment.data-gates': true });
    render(tree('gates', client()));
    expect(screen.getByRole('button', { name: '选择实验' })).toHaveAttribute(
      'aria-expanded',
      'false',
    );
    expect(screen.queryByText('查看数据门槛与来源')).toBeNull();
    expect(api.experimentDirectory).not.toHaveBeenCalled();
    expect(api.experimentSummary).not.toHaveBeenCalled();
    expect(api.experimentReports).not.toHaveBeenCalled();
  });

  it('isolates the empty experiment gate when switching instruments and restores the original identity', async () => {
    const first = render(tree('gates', client()));
    open(await detail('gates'));
    first.unmount();
    const other = 'TEST:PASSIVE-OTHER';
    const cache = client();
    const next = render(
      <QueryClientProvider client={cache}>
        <MarketDisclosureProvider scope="fixture" instrumentId={other}>
          <MarketQueryIntentProvider scope="fixture" instrumentId={other}>
            <MarketExperimentSummary instrumentId={other} scope="fixture" onStrategy={vi.fn()} />
          </MarketQueryIntentProvider>
        </MarketDisclosureProvider>
      </QueryClientProvider>,
    );
    expect(screen.getByRole('button', { name: '选择实验' })).toHaveAttribute(
      'aria-expanded',
      'false',
    );
    expect(api.experimentDirectory).toHaveBeenCalledTimes(1);
    const originalResponse = await api.experimentDirectory.mock.results[0].value;
    api.experimentDirectory.mockResolvedValue({ ...originalResponse, instrument_id: other });
    expect(await detail('gates')).not.toHaveAttribute('open');
    next.unmount();
    api.experimentDirectory.mockResolvedValue(originalResponse);
    render(tree('gates', client()));
    expect(await detail('gates')).toHaveAttribute('open');
    expect(api.experimentSummary).not.toHaveBeenCalled();
    expect(api.experimentReports).not.toHaveBeenCalled();
  });

  it('a registered context preference cannot grant quote-only history access', async () => {
    vi.mocked(Date.now).mockReturnValue(Date.parse(MARKET_STRATEGY_NOW));
    const release = marketStrategySummary().release.id;
    remember(FIXTURE, { [`strategy.history-context:${release}:0`]: true });
    render(tree('context', client(), true, { researchEnabled: false }));
    await screen.findByRole('button', { name: '读取所选版本只读历史' });
    expect(screen.queryByText('查看本次观察上下文')).toBeNull();
    expect(api.strategyHistory).not.toHaveBeenCalled();
    expect(api.strategyDirectory).not.toHaveBeenCalled();
  });

  it('Activity preserves the passive row and existing reader without another query', async () => {
    const cache = client();
    const view = render(tree('row', cache));
    const row = await detail('row');
    open(row);
    expect(fetch).toHaveBeenCalledTimes(1);
    view.rerender(tree('row', cache, false));
    expect(row).not.toBeVisible();
    view.rerender(tree('row', cache));
    await waitFor(() => expect(row).toBeVisible());
    expect(row).toHaveAttribute('open');
    expect(fetch).toHaveBeenCalledTimes(1);
  });

  it.each(['daily', 'profile'] as const)(
    'opening %s evidence adds no status or source request',
    async (kind) => {
      render(tree(kind, client()));
      const details = await detail(kind);
      expect(fetch).toHaveBeenCalledTimes(1);
      open(details);
      open(details, false);
      expect(fetch).toHaveBeenCalledTimes(1);
      expect(
        vi.mocked(fetch).mock.calls.every(([, init]) => !init?.method || init.method === 'GET'),
      ).toBe(true);
    },
  );

  it.each(['daily', 'profile'] as const)(
    'an open %s preference cannot revive expired status facts',
    async (kind) => {
      const clock = vi.spyOn(performance, 'now').mockReturnValue(0);
      const cache = client();
      const view = render(tree(kind, cache));
      const details = await detail(kind);
      open(details);
      expect(details.querySelector('dl')).not.toBeNull();
      clock.mockReturnValue(60_001);
      view.rerender(tree(kind, cache));
      await screen.findByText(kind === 'daily' ? '日线核查状态待确认' : '股票核查状态待确认');
      expect(details).toHaveAttribute('open');
      expect(details.querySelector('dl')).toBeNull();
      expect(
        screen.queryByText(kind === 'daily' ? '日线来源按计划核查' : '按计划核查股票资料来源'),
      ).toBeNull();
    },
  );

  it.each([403, 404])(
    'a passive query preference cannot resurrect withdrawn records after HTTP%s',
    async (status) => {
      const first = render(tree('row', client()));
      open(await detail('row'));
      first.unmount();
      queryStatus = status;
      render(tree('row', client()));
      await screen.findByText(
        status === 403
          ? '查询展示权限已撤回，已撤下历史记录。'
          : '当前服务未提供此查询入口，已撤下该批历史。',
      );
      expect(document.querySelector('.stock-query-raw')).toBeNull();
      expect(document.querySelector('.stock-query-evidence')).toBeNull();
      expect(document.querySelector('.stock-query-row')).toBeNull();
      expect(fetch).toHaveBeenCalledTimes(2);
    },
  );

  it.each([
    '{bad-json',
    JSON.stringify({
      version: 1,
      items: { [`real:${STOCK}`]: { 'stock.daily-refresh-evidence': 'true' } },
    }),
  ])(
    'ignores malformed or nonboolean passive storage without changing the GET contract (%s)',
    async (saved) => {
      sessionStorage.setItem(DISCLOSURES, saved);
      render(tree('daily', client()));
      expect(await detail('daily')).not.toHaveAttribute('open');
      expect(fetch).toHaveBeenCalledTimes(1);
    },
  );
});
