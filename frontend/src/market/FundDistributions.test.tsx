import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { FundDistributions } from './FundDistributions';
import { CatalogWatchlist } from './CatalogWatchlist';
import {
  createTestService,
  jsonResponse,
  TEST_INSTRUMENT,
  TEST_OVERVIEW,
  TEST_SECTION,
} from './api.test-support';
import { createPublishedTestService, publishedFixture } from './published.test-support';
import { DISTRIBUTION_ID, distributionPage } from './distributions.test-support';

const originalFetch = globalThis.fetch;
afterEach(() => {
  vi.stubGlobal('fetch', originalFetch);
  vi.useRealTimers();
});
function mount(id = DISTRIBUTION_ID) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  const view = (instrumentId: string) => (
    <QueryClientProvider client={client}>
      <FundDistributions id={instrumentId} />
    </QueryClientProvider>
  );
  const result = render(view(id));
  return { ...result, changeId: (instrumentId: string) => result.rerender(view(instrumentId)) };
}
function service(total = 1) {
  const state = {
    failFirst: false,
    failNext: false,
    changedSnapshot: false,
    nextBatchMismatch: false,
    disabled: false,
  };
  const calls: URL[] = [];
  const fetch = vi.fn(async (input: RequestInfo | URL) => {
    const url = new URL(String(input), 'http://localhost');
    calls.push(url);
    const offset = url.searchParams.has('cursor') ? 20 : 0;
    if (state.disabled) return jsonResponse({ detail: { code: 'DISTRIBUTIONS_DISABLED' } }, 403);
    if ((offset && state.failNext) || (!offset && state.failFirst))
      return jsonResponse({ detail: { code: 'DATABASE_UNAVAILABLE', raw: 'secret' } }, 503);
    const page = distributionPage({ total: state.changedSnapshot ? 1 : total, offset });
    if (state.changedSnapshot) {
      page.snapshot_id = 'c'.repeat(64);
      page.items[0].id = 'd'.repeat(64);
      page.items[0].cash_per_unit = '0.2230';
    }
    if (offset && state.nextBatchMismatch) page.snapshot_id = 'f'.repeat(64);
    return jsonResponse(page);
  });
  return { state, fetch, calls };
}

describe('official ETF distributions same-page reading', () => {
  it.each(['published', 'quote-unavailable'])(
    'loads independently inside the %s market page',
    async (mode) => {
      const fixture = publishedFixture(DISTRIBUTION_ID);
      fixture.instrument.verification_status = 'verified';
      fixture.overview.data_mode = 'real';
      const source =
        mode === 'published' ? createPublishedTestService([fixture]) : createTestService();
      vi.stubGlobal('fetch', async (input: RequestInfo | URL) => {
        const path = new URL(String(input), 'http://localhost').pathname;
        if (path.endsWith('/distributions')) return jsonResponse(distributionPage());
        return source.fetch(input);
      });
      render(
        <QueryClientProvider
          client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}
        >
          <CatalogWatchlist onStrategy={vi.fn()} />
        </QueryClientProvider>,
      );
      await waitFor(() =>
        expect(screen.getByRole('heading', { name: '基金资料尚未接入' })).toBeVisible(),
      );
      await waitFor(() =>
        expect(
          within(screen.getByRole('region', { name: '收益分配' })).getByText('0.1230', {
            selector: 'dd',
          }),
        ).toBeVisible(),
      );
      const region = screen.getByRole('region', { name: '收益分配' });
      expect(within(region).queryByText('分配记录尚未接入')).not.toBeInTheDocument();
      expect(screen.getByRole('link', { name: '收益分配' })).toHaveAttribute(
        'href',
        '#real-distributions',
      );
      expect(screen.getAllByRole('region', { name: '收益分配' })).toHaveLength(1);
      expect(await screen.findByRole('heading', { name: '基金资料尚未接入' })).toBeVisible();
    },
  );
  it('shows the latest per-unit amount, ex-date and bounded count without a fake yield', async () => {
    const source = service();
    vi.stubGlobal('fetch', source.fetch);
    mount();
    expect(await screen.findByText('最新公告每份分配')).toBeVisible();
    expect(screen.getByText('0.1230', { selector: 'dd' })).toBeVisible();
    expect(screen.getByText('2026-10-07', { selector: 'dd' })).toBeVisible();
    expect(screen.getByText('本区间分配公告')).toBeVisible();
    expect(screen.getByText(/未核验完整历史，不计算 TTM 分配率/)).toBeVisible();
    expect(screen.getByText(/快照截至.*公告资料非实时行情/)).toBeVisible();
    expect(screen.queryByText('0.00%')).not.toBeInTheDocument();
    expect(screen.queryByText('公告派息日')).not.toBeInTheDocument();
    expect(screen.queryByRole('link')).not.toBeInTheDocument();
    expect(source.calls).toHaveLength(1);
  });
  it('shows the independently connected distribution capability even without daily bars', async () => {
    const source = createTestService();
    const instrument = structuredClone(TEST_INSTRUMENT);
    instrument.verification_status = 'verified';
    instrument.capabilities.distributions = {
      status: 'available',
      reason_code: 'DISCLOSURE_RECORDS_ONLY',
      reason: '官方分配公告已接入，覆盖有限。',
    };
    vi.stubGlobal('fetch', async (input: RequestInfo | URL) => {
      const url = new URL(String(input), 'http://localhost');
      if (url.pathname.endsWith('/distributions')) return jsonResponse(distributionPage());
      if (url.pathname.endsWith('/overview')) return jsonResponse({ ...TEST_OVERVIEW, instrument });
      if (url.pathname === '/api/v1/instruments')
        return jsonResponse({ items: [instrument], catalog_source: 'registered_catalog' });
      return source.fetch(input);
    });
    render(
      <QueryClientProvider
        client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}
      >
        <CatalogWatchlist onStrategy={vi.fn()} />
      </QueryClientProvider>,
    );
    const strip = await screen.findByLabelText('数据能力');
    expect(within(strip).getByText('收益分配').parentElement).toHaveTextContent('已接入');
    expect(within(strip).getByText('日线行情').parentElement).toHaveTextContent('未接入');
    expect(await screen.findByText('0.1230', { selector: 'dd' })).toBeVisible();
  });
  it.each([
    ['2026-10-12T22:01:00Z', false],
    ['2026-10-12T22:01:01Z', true],
  ])(
    'keeps trusted records with an explicit 36-hour freshness boundary at %s',
    async (now, stale) => {
      vi.useFakeTimers({ toFake: ['Date'] });
      vi.setSystemTime(new Date(now));
      vi.stubGlobal('fetch', service().fetch);
      mount();
      expect(await screen.findByText('0.1230', { selector: 'dd' })).toBeVisible();
      const notice = screen.queryByText(/资料快照超过 36 小时/);
      if (stale) expect(notice).toBeVisible();
      else expect(notice).not.toBeInTheDocument();
      expect(screen.getByText(/快照截至.*公告资料非实时行情/)).toBeVisible();
    },
  );
  it('expands dates, exact file path and fingerprint in place, linking only the official homepage', async () => {
    vi.stubGlobal('fetch', service().fetch);
    mount();
    fireEvent.click(await screen.findByRole('button', { name: '展开公告依据' }));
    const region = screen.getByRole('region', { name: '收益分配' });
    expect(within(region).getByText('权益登记日')).toBeVisible();
    expect(within(region).getByText('公告派息日')).toBeVisible();
    expect(within(region).getByText('实际收取')).toBeVisible();
    expect(within(region).getByText('a'.repeat(64))).toBeVisible();
    expect(
      within(region).getByText(
        '/disclosure/fund/announcement/c/new/2026-09-30/510300_20260930_VTCZ.pdf',
      ),
    ).toBeVisible();
    const link = within(region).getByRole('link', { name: /上海证券交易所/ });
    expect(link).toHaveAttribute('href', 'https://www.sse.com.cn');
    expect(link).toHaveAttribute('rel', 'noopener noreferrer');
    expect(link).toHaveAttribute('referrerpolicy', 'no-referrer');
    expect(region.querySelector('iframe')).toBeNull();
    expect(screen.getByText(/不是账户资格、扣税结果或实际到账凭证/)).toBeVisible();
    fireEvent.click(screen.getByRole('button', { name: '收起公告依据' }));
    expect(screen.queryByText('公告派息日')).not.toBeInTheDocument();
    expect(window.location.href).not.toContain('distribution');
  });
  it('keeps retrieval scope and full source details collapsed until explicitly opened', async () => {
    vi.stubGlobal('fetch', service().fetch);
    mount();
    const button = await screen.findByRole('button', { name: '展开检索范围与来源' });
    expect(button).toHaveAttribute('aria-expanded', 'false');
    expect(screen.queryByText('b'.repeat(64))).not.toBeInTheDocument();
    fireEvent.click(button);
    expect(screen.getByText('2026-01-05 至 2026-10-10')).toBeVisible();
    expect(screen.getByText('1 / 1 条')).toBeVisible();
    expect(screen.getByText('b'.repeat(64))).toBeVisible();
    expect(screen.getByText(/不授予未来行动、预测或模拟权限/)).toBeVisible();
    expect(screen.getByText(/ETF 每份口径，不套用股票每股指标/)).toBeVisible();
  });
  it('shows an empty search as unknown history, not zero distribution or zero yield', async () => {
    vi.stubGlobal('fetch', service(0).fetch);
    mount();
    expect(
      await screen.findByText('本检索区间未找到可解析的分配公告，不等于没有分配。'),
    ).toBeVisible();
    expect(screen.getAllByText('—', { selector: 'dd' })).toHaveLength(2);
    expect(screen.queryByText('0.00%')).not.toBeInTheDocument();
    expect(screen.queryByRole('list')).not.toBeInTheDocument();
  });
  it('preserves honest unavailable source explanations', async () => {
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(jsonResponse(TEST_SECTION)));
    mount();
    expect(await screen.findByRole('heading', { name: '分配记录尚未接入' })).toBeVisible();
    expect(screen.getByText(TEST_SECTION.quality.reason)).toBeVisible();
    expect(screen.getByText('本区尚未提供基金分配记录；缺少记录不等于没有分红。')).toBeVisible();
    expect(screen.queryByText(/近12个月现金分配率暂未提供/)).not.toBeInTheDocument();
    expect(screen.queryByText(/股息率/)).not.toBeInTheDocument();
    expect(screen.queryByText('最新公告每份分配')).not.toBeInTheDocument();
  });
  it('appends twenty-row pages without losing open evidence or changing the original summary', async () => {
    const source = service(23);
    vi.stubGlobal('fetch', source.fetch);
    mount();
    await waitFor(() =>
      expect(screen.getAllByRole('button', { name: '展开公告依据' })).toHaveLength(20),
    );
    fireEvent.click(screen.getAllByRole('button', { name: '展开公告依据' })[0]);
    fireEvent.click(screen.getByRole('button', { name: '展开检索范围与来源' }));
    fireEvent.click(screen.getByRole('button', { name: '再加载 20 条分配公告' }));
    await waitFor(() => expect(screen.getAllByRole('listitem')).toHaveLength(23));
    expect(screen.getByRole('button', { name: '收起公告依据' })).toHaveAttribute(
      'aria-expanded',
      'true',
    );
    expect(screen.getByText('23 / 23 条')).toBeVisible();
    expect(screen.queryByRole('button', { name: '再加载 20 条分配公告' })).not.toBeInTheDocument();
    expect(source.calls[1].searchParams.get('cursor')).toBe('page-20');
    expect(source.calls.every((url) => url.pathname.endsWith('/distributions'))).toBe(true);
  });
  it('retains the first page after an append failure and retries only the failed page', async () => {
    const source = service(23);
    source.state.failNext = true;
    vi.stubGlobal('fetch', source.fetch);
    mount();
    fireEvent.click(await screen.findByRole('button', { name: '再加载 20 条分配公告' }));
    expect(await screen.findByRole('heading', { name: '分配资料更新未完成' })).toBeVisible();
    expect(screen.getAllByRole('listitem')).toHaveLength(20);
    expect(screen.getByText('0.1230', { selector: 'dd' })).toBeVisible();
    expect(screen.queryByText('secret')).not.toBeInTheDocument();
    source.state.failNext = false;
    fireEvent.click(screen.getByRole('button', { name: '重试此区块' }));
    await waitFor(() => expect(screen.getAllByRole('listitem')).toHaveLength(23));
    expect(source.calls.filter((url) => !url.searchParams.has('cursor'))).toHaveLength(1);
    expect(source.calls.filter((url) => url.searchParams.get('cursor') === 'page-20')).toHaveLength(
      2,
    );
  });
  it('does not show any record on an initially withdrawn capability', async () => {
    const source = service();
    source.state.disabled = true;
    vi.stubGlobal('fetch', source.fetch);
    mount();
    expect(await screen.findByRole('heading', { name: '收益分配展示已停用' })).toBeVisible();
    expect(screen.queryByText('最新公告每份分配')).not.toBeInTheDocument();
    expect(screen.queryByRole('list')).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: '展开检索范围与来源' })).not.toBeInTheDocument();
  });
  it.each(['refresh', 'append'])(
    'withdraws cached records and source details after a forbidden %s',
    async (operation) => {
      const source = service(23);
      vi.stubGlobal('fetch', source.fetch);
      mount();
      await screen.findByRole('button', { name: '再加载 20 条分配公告' });
      fireEvent.click(screen.getAllByRole('button', { name: '展开公告依据' })[0]);
      fireEvent.click(screen.getByRole('button', { name: '展开检索范围与来源' }));
      expect(screen.getByText('b'.repeat(64))).toBeVisible();
      source.state.disabled = true;
      fireEvent.click(
        screen.getByRole('button', {
          name: operation === 'refresh' ? '刷新分配资料' : '再加载 20 条分配公告',
        }),
      );
      expect(await screen.findByRole('heading', { name: '收益分配展示已停用' })).toBeVisible();
      expect(screen.getByText(/历史资料未删除/)).toBeVisible();
      expect(screen.queryByText('最新公告每份分配')).not.toBeInTheDocument();
      expect(screen.queryByRole('list')).not.toBeInTheDocument();
      expect(screen.queryByText('b'.repeat(64))).not.toBeInTheDocument();
      expect(screen.queryByText('a'.repeat(64))).not.toBeInTheDocument();
      expect(screen.queryByRole('link', { name: /上海证券交易所/ })).not.toBeInTheDocument();
      expect(screen.queryByText(/已显示的公告仍保留原快照/)).not.toBeInTheDocument();
    },
  );
  it('refuses a different snapshot on append while retaining all trusted prior rows', async () => {
    const source = service(23);
    source.state.nextBatchMismatch = true;
    vi.stubGlobal('fetch', source.fetch);
    mount();
    fireEvent.click(await screen.findByRole('button', { name: '再加载 20 条分配公告' }));
    expect(await screen.findByText(/服务响应与当前页面不兼容/)).toBeVisible();
    expect(screen.getAllByRole('listitem')).toHaveLength(20);
    expect(screen.getByText(/不与其他批次拼接/)).toBeVisible();
    expect(screen.queryByText('f'.repeat(64))).not.toBeInTheDocument();
  });
  it('retries initial failure locally without displaying partial response content', async () => {
    const source = service();
    source.state.failFirst = true;
    vi.stubGlobal('fetch', source.fetch);
    mount();
    expect(await screen.findByRole('heading', { name: '收益分配读取失败' })).toBeVisible();
    expect(screen.queryByText('最新公告每份分配')).not.toBeInTheDocument();
    source.state.failFirst = false;
    fireEvent.click(screen.getByRole('button', { name: '重试此区块' }));
    expect(await screen.findByText('0.1230', { selector: 'dd' })).toBeVisible();
  });
  it('retains a dated prior snapshot on refresh failure and replaces it atomically after retry', async () => {
    const source = service(23);
    vi.stubGlobal('fetch', source.fetch);
    mount();
    fireEvent.click(await screen.findByRole('button', { name: '再加载 20 条分配公告' }));
    await waitFor(() => expect(screen.getAllByRole('listitem')).toHaveLength(23));
    fireEvent.click(screen.getByRole('button', { name: '展开检索范围与来源' }));
    source.state.failFirst = true;
    fireEvent.click(screen.getByRole('button', { name: '刷新分配资料' }));
    expect(await screen.findByRole('heading', { name: '分配资料更新未完成' })).toBeVisible();
    expect(screen.getAllByRole('listitem')).toHaveLength(23);
    expect(screen.getByText('b'.repeat(64))).toBeVisible();
    source.state.failFirst = false;
    source.state.changedSnapshot = true;
    fireEvent.click(screen.getByRole('button', { name: '重试此区块' }));
    expect(await screen.findByText('0.2230', { selector: 'dd' })).toBeVisible();
    expect(screen.getAllByRole('listitem')).toHaveLength(1);
    expect(screen.getByText('c'.repeat(64))).toBeVisible();
    expect(screen.queryByText('b'.repeat(64))).not.toBeInTheDocument();
  });
  it('cancels an old instrument request and does not show its late failure or expanded details', async () => {
    let oldSignal: AbortSignal | null | undefined;
    let finishOld: (response: Response) => void = () => {};
    vi.stubGlobal('fetch', (input: RequestInfo | URL, options?: RequestInit) => {
      if (decodeURIComponent(String(input)).includes(DISTRIBUTION_ID)) {
        oldSignal = options?.signal;
        return new Promise<Response>((resolve) => {
          finishOld = resolve;
        });
      }
      return Promise.resolve(jsonResponse(distributionPage({ id: 'XSHG:510500' })));
    });
    const view = mount();
    await waitFor(() => expect(oldSignal).toBeDefined());
    view.changeId('XSHG:510500');
    expect(await screen.findByText('0.1230', { selector: 'dd' })).toBeVisible();
    expect(oldSignal?.aborted).toBe(true);
    finishOld(jsonResponse({ detail: { code: 'CONNECTION_FAILED' } }, 503));
    await waitFor(() => expect(screen.queryByRole('alert')).not.toBeInTheDocument());
    fireEvent.click(screen.getByRole('button', { name: '展开公告依据' }));
    expect(
      screen.getByText('/disclosure/fund/announcement/c/new/2026-09-30/510500_20260930_VTCZ.pdf'),
    ).toBeVisible();
    view.changeId('XSHG:510880');
    await waitFor(() => expect(screen.queryByText('公告派息日')).not.toBeInTheDocument());
  });
});
