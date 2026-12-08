import type { ReactNode } from 'react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { act, cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { FundDistributions } from './FundDistributions';
import { FundProfile } from './FundProfile';
import { PublishedMarket } from './PublishedMarket';
import { StockMarket } from './StockMarket';
import { MarketDisclosureProvider } from './market-disclosures';
import { jsonResponse } from './api.test-support';
import { distributionPage } from './distributions.test-support';
import { FUND_PROFILE_ID } from './fund-profile-api';
import { fundProfileFixture, unavailableFundProfile } from './fund-profile.test-support';
import { fundProfileRefreshFixture } from './fund-profile-refresh.test-support';
import { createPublishedTestService, publishedFixture } from './published.test-support';
import { stockDailyFixture, stockDailyResponse } from './stock-daily.test-support';
import { STOCK_DAILY_ID, stockDailyKey } from './stock-daily-api';
import { stockProfileKey } from './stock-profile-api';
import { STOCK_TEST_INSTRUMENT, stockProfileFixture } from './stock-profile.test-support';

const operational = vi.hoisted(() => ({ fund: undefined as unknown }));
// The independent cash reader has separate full-page integration coverage.
vi.mock('./StockCashEvidence', () => ({ StockCashEvidence: () => null }));
const queryOnly = () => ({ isFetching: false, isError: false, refetch: vi.fn() });
vi.mock('./PriceChart', () => ({
  default: () => <div role="img" aria-label="披露偏好测试图" />,
}));
vi.mock('./use-stock-daily-refresh', () => ({
  useStockDailyRefresh: () => ({ query: queryOnly(), response: undefined, expired: false }),
}));
vi.mock('./use-stock-profile-refresh', () => ({
  useStockProfileRefresh: () => ({ query: queryOnly(), response: undefined, expired: false }),
}));
vi.mock('./use-fund-profile-refresh', () => ({
  useFundProfileRefresh: () => ({ query: queryOnly(), response: operational.fund, expired: false }),
}));

// The operational hooks are independently tested elsewhere. This suite keeps
// normal saved-data readers/decoders and proves disclosure controls add no IO.
const clients: QueryClient[] = [];
afterEach(() => {
  cleanup();
  clients.splice(0).forEach((client) => client.clear());
  operational.fund = undefined;
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
  sessionStorage.clear();
});

function mountSubject(child: ReactNode, id: string, scope: 'real' | 'fixture' = 'real') {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  clients.push(client);
  const view = render(
    <QueryClientProvider client={client}>
      <MarketDisclosureProvider scope={scope} instrumentId={id}>
        {child}
      </MarketDisclosureProvider>
    </QueryClientProvider>,
  );
  return { ...view, client };
}
function passiveDetails(summary: string) {
  return screen.getByText(summary, { exact: true }).closest('details')!;
}
async function openPassive(summary: string) {
  const element = passiveDetails(summary);
  fireEvent.click(within(element).getByText(summary, { exact: true }));
  await waitFor(() => expect(element).toHaveAttribute('open'));
}
function stockService() {
  const state = { profileStatus: 200, dailyStatus: 200 };
  const fetcher = vi.fn(async (input: RequestInfo | URL) => {
    const path = decodeURIComponent(new URL(String(input), 'http://localhost').pathname);
    if (path === `/api/v1/instruments/${STOCK_DAILY_ID}/stock-profile`)
      return jsonResponse(stockProfileFixture(), state.profileStatus);
    if (path === `/api/v1/instruments/${STOCK_DAILY_ID}/stock-daily`)
      return stockDailyResponse(stockDailyFixture(), state.dailyStatus);
    throw new Error('UNEXPECTED_DISCLOSURE_TEST_READ');
  });
  vi.stubGlobal('fetch', fetcher);
  const instrument = structuredClone(STOCK_TEST_INSTRUMENT);
  instrument.capabilities.daily_bars = {
    status: 'available',
    reason_code: 'STOCK_DAILY_DISPLAY_VERIFIED',
    reason: '仅测试展示',
  };
  return { state, fetcher, instrument };
}
const stockSummaries = [
  '展开分类口径与股本说明',
  '展开原值与财务口径',
  '展开分红日期、税务与覆盖说明',
  '展开最近收取依据与指纹',
  '展开原始快照与原始依据',
  '展开日线来源、时点与完整指纹',
];

describe('passive market disclosure wiring', () => {
  it('restores six stock reading panels without enabling independent query history', async () => {
    const source = stockService();
    const first = mountSubject(<StockMarket instrument={source.instrument} />, STOCK_DAILY_ID);
    await screen.findByRole('region', { name: '公司与股本' });
    await screen.findByRole('img', { name: '披露偏好测试图' });
    const root = document.querySelector('.stock-market')!;
    expect(root).toHaveAttribute('data-market-reading-scope', 'real');
    expect(root).toHaveAttribute('data-market-reading-instrument', STOCK_DAILY_ID);
    const reads = source.fetcher.mock.calls.length;
    for (const summary of stockSummaries) await openPassive(summary);
    expect(source.fetcher).toHaveBeenCalledTimes(reads);
    first.unmount();
    first.client.clear();

    mountSubject(<StockMarket instrument={source.instrument} />, STOCK_DAILY_ID);

    await screen.findByRole('region', { name: '公司与股本' });
    await screen.findByRole('img', { name: '披露偏好测试图' });
    for (const summary of stockSummaries) expect(passiveDetails(summary)).toHaveAttribute('open');
    expect(document.querySelector('.stock-query-history')).not.toHaveAttribute('open');
    expect(screen.queryByRole('region', { name: '独立分红查询历史' })).not.toBeInTheDocument();
    expect(source.fetcher).toHaveBeenCalledTimes(reads + 2);
    const saved = sessionStorage.getItem('laicai.market-disclosures.v1')!;
    expect(saved).not.toContain('1324.97');
    expect(saved).not.toContain('"snapshot"');
    expect(saved).not.toContain('"rows"');
    expect(saved).not.toContain('"capabilities"');
  });

  it('keeps remembered stock panels subordinate to independent fact withdrawal', async () => {
    const source = stockService();
    const view = mountSubject(<StockMarket instrument={source.instrument} />, STOCK_DAILY_ID);
    await screen.findByRole('region', { name: '公司与股本' });
    await screen.findByText('展开原始快照与原始依据');
    await openPassive('展开原始快照与原始依据');
    await openPassive('展开日线来源、时点与完整指纹');
    source.state.profileStatus = 403;
    await act(async () => {
      await view.client.refetchQueries({ queryKey: stockProfileKey(STOCK_DAILY_ID) });
    });
    await screen.findByRole('heading', { name: '股票资料读取失败' });
    expect(screen.queryByRole('region', { name: '公司与股本' })).not.toBeInTheDocument();
    expect(screen.queryByText('展开原始快照与原始依据')).not.toBeInTheDocument();
    expect(passiveDetails('展开日线来源、时点与完整指纹')).toHaveAttribute('open');
    source.state.dailyStatus = 403;
    await act(async () => {
      await view.client.refetchQueries({ queryKey: stockDailyKey(STOCK_DAILY_ID) });
    });
    await screen.findByRole('heading', { name: '股票日线读取失败' });
    expect(screen.queryByText('展开日线来源、时点与完整指纹')).not.toBeInTheDocument();
    expect(screen.queryByRole('img', { name: '披露偏好测试图' })).not.toBeInTheDocument();
  });

  it('remembers the current fund report panel but never substitutes a disabled report', async () => {
    const fetcher = vi.fn(async () => jsonResponse(fundProfileFixture()));
    vi.stubGlobal('fetch', fetcher);
    const first = mountSubject(<FundProfile id={FUND_PROFILE_ID} />, FUND_PROFILE_ID);
    fireEvent.click(await screen.findByRole('button', { name: '展开报告资料与来源' }));
    expect(screen.getByText('TEST 基金管理人')).toBeVisible();
    expect(fetcher).toHaveBeenCalledTimes(1);
    first.unmount();
    first.client.clear();
    const second = mountSubject(<FundProfile id={FUND_PROFILE_ID} />, FUND_PROFILE_ID);
    expect(await screen.findByRole('button', { name: '收起报告资料与来源' })).toHaveAttribute(
      'aria-expanded',
      'true',
    );
    expect(fetcher).toHaveBeenCalledTimes(2);
    second.unmount();
    second.client.clear();

    mountSubject(<FundProfile id={FUND_PROFILE_ID} disabled />, FUND_PROFILE_ID);

    expect(await screen.findByRole('heading', { name: '基金资料展示已停用' })).toBeVisible();
    expect(screen.queryByText('TEST 基金管理人')).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: '收起报告资料与来源' })).not.toBeInTheDocument();
    expect(fetcher).toHaveBeenCalledTimes(2);
  });

  it('restores the passive refresh-only explanation without creating a report', async () => {
    operational.fund = fundProfileRefreshFixture();
    const fetcher = vi.fn(async () => jsonResponse(unavailableFundProfile()));
    vi.stubGlobal('fetch', fetcher);
    const first = mountSubject(<FundProfile id={FUND_PROFILE_ID} />, FUND_PROFILE_ID);
    await screen.findByRole('heading', { name: '基金资料尚未接入' });
    await openPassive('展开核查记录与计划');
    first.unmount();
    first.client.clear();

    mountSubject(<FundProfile id={FUND_PROFILE_ID} />, FUND_PROFILE_ID);

    await screen.findByRole('heading', { name: '基金资料尚未接入' });
    expect(passiveDetails('展开核查记录与计划')).toHaveAttribute('open');
    expect(screen.queryByText('期末基金净资产')).not.toBeInTheDocument();
    expect(fetcher).toHaveBeenCalledTimes(2);
  });

  it('restores fund coverage and the exact announcement ID without restoring another page', async () => {
    let page = distributionPage({ total: 21 });
    const fetcher = vi.fn<(input: RequestInfo | URL) => Promise<Response>>(async () =>
      jsonResponse(page),
    );
    vi.stubGlobal('fetch', fetcher);
    const first = mountSubject(<FundDistributions id={FUND_PROFILE_ID} />, FUND_PROFILE_ID);
    fireEvent.click(await screen.findByRole('button', { name: '展开检索范围与来源' }));
    fireEvent.click((await screen.findAllByRole('button', { name: '展开公告依据' }))[0]);
    expect(screen.getByRole('button', { name: '收起公告依据' })).toBeVisible();
    expect(fetcher).toHaveBeenCalledTimes(1);
    first.unmount();
    first.client.clear();
    const second = mountSubject(<FundDistributions id={FUND_PROFILE_ID} />, FUND_PROFILE_ID);
    expect(await screen.findByRole('button', { name: '收起检索范围与来源' })).toHaveAttribute(
      'aria-expanded',
      'true',
    );
    expect(screen.getByRole('button', { name: '收起公告依据' })).toHaveAttribute(
      'aria-expanded',
      'true',
    );
    expect(screen.getAllByRole('button', { name: '展开公告依据' })).toHaveLength(19);
    expect(fetcher).toHaveBeenCalledTimes(2);
    expect(screen.getByRole('button', { name: '再加载 20 条分配公告' })).toBeVisible();
    second.unmount();
    second.client.clear();
    page = structuredClone(page);
    page.items[0].id = 'd'.repeat(64);

    mountSubject(<FundDistributions id={FUND_PROFILE_ID} />, FUND_PROFILE_ID);

    await screen.findByText('最新公告每份分配');
    expect(screen.queryByRole('button', { name: '收起公告依据' })).not.toBeInTheDocument();
    expect(screen.getAllByRole('button', { name: '展开公告依据' })).toHaveLength(20);
    expect(fetcher).toHaveBeenCalledTimes(3);
    expect(
      fetcher.mock.calls.every(
        ([input]) => !new URL(String(input), 'http://localhost').searchParams.has('cursor'),
      ),
    ).toBe(true);
  });

  it('restores only the same ETF observation ID, never more history or running task reads', async () => {
    const value = publishedFixture('TEST:DISCLOSURE', 'a'.repeat(64));
    // Use explicit immutable hash IDs, like the normal public writer. Legacy
    // descriptive fixture IDs are intentionally not durable preference keys.
    value.observations.forEach((row, index) => {
      row.id = index.toString(16).padStart(64, '0');
    });
    value.context.strategy_result_id = value.observations[0].id;
    const source = createPublishedTestService([value]);
    const fetcher = vi.fn(source.fetch);
    vi.stubGlobal('fetch', fetcher);
    const child = () => (
      <PublishedMarket
        overview={value.overview}
        refreshing={false}
        onRefresh={vi.fn()}
        onStrategy={vi.fn()}
      />
    );
    const first = mountSubject(child(), value.instrument.id, 'fixture');
    fireEvent.click((await screen.findAllByRole('button', { name: '展开依据' }))[1]);
    const reads = fetcher.mock.calls.length;
    expect(screen.getByRole('button', { name: '收起依据' })).toHaveAttribute(
      'aria-expanded',
      'true',
    );
    expect(document.querySelector('.published-market')).toHaveAttribute(
      'data-market-reading-scope',
      'fixture',
    );
    expect(document.querySelector('.published-market')).toHaveAttribute(
      'data-market-reading-instrument',
      value.instrument.id,
    );
    expect(fetcher).toHaveBeenCalledTimes(reads);
    first.unmount();
    first.client.clear();
    const second = mountSubject(child(), value.instrument.id, 'fixture');
    expect(await screen.findByRole('button', { name: '收起依据' })).toHaveAttribute(
      'aria-expanded',
      'true',
    );
    expect(screen.getAllByRole('button', { name: '展开依据' })).toHaveLength(2);
    expect(
      source.calls
        .filter((url) => url.pathname.endsWith('/observations'))
        .every((url) => url.searchParams.get('limit') === '3' && !url.searchParams.has('cursor')),
    ).toBe(true);
    expect(source.calls.filter((url) => url.pathname.endsWith('/runs'))).toHaveLength(0);
    second.unmount();
    second.client.clear();
    value.observations[1].id = 'd'.repeat(64);

    mountSubject(child(), value.instrument.id, 'fixture');

    await screen.findAllByRole('button', { name: '展开依据' });
    expect(screen.queryByRole('button', { name: '收起依据' })).not.toBeInTheDocument();
    expect(screen.getAllByRole('button', { name: '展开依据' })).toHaveLength(3);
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
