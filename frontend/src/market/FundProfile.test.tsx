import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { FundProfile } from './FundProfile';
import { CatalogWatchlist } from './CatalogWatchlist';
import { FUND_PROFILE_ID, fundProfileKey, getFundProfile } from './fund-profile-api';
import { fundProfileFixture, unavailableFundProfile } from './fund-profile.test-support';
import { createTestService, jsonResponse } from './api.test-support';
import { createPublishedTestService, publishedFixture } from './published.test-support';

vi.mock('./PriceChart', () => ({ default: () => <div role="img" aria-label="测试曲线" /> }));
// Existing immutable-report withdrawal tests keep their one-GET boundary;
// independent operational refresh is covered with its real hook separately.
vi.mock('./use-fund-profile-refresh', () => ({
  useFundProfileRefresh: () => ({
    query: { isFetching: false, isError: false, refetch: vi.fn() },
    response: undefined,
    expired: false,
  }),
}));
afterEach(() => {
  vi.unstubAllGlobals();
  localStorage.clear();
});
function mount(id = FUND_PROFILE_ID, disabled = false) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  const view = (instrumentId: string, withdrawn: boolean) => (
    <QueryClientProvider client={client}>
      <FundProfile id={instrumentId} disabled={withdrawn} />
      <div aria-label="独立实验">固定报告 B · 90日</div>
    </QueryClientProvider>
  );
  const result = render(view(id, disabled));
  return {
    client,
    ...result,
    update: (instrumentId = id, withdrawn = disabled) =>
      result.rerender(view(instrumentId, withdrawn)),
  };
}
function service() {
  const state = { status: 200, body: fundProfileFixture() as unknown };
  const fetch = vi.fn<(input: RequestInfo | URL, init?: RequestInit) => Promise<Response>>(
    async () => jsonResponse(state.body, state.status),
  );
  return { state, fetch };
}
const profile = () => screen.getByRole('region', { name: '基金资料' });

describe('reported fund profile same-page reading', () => {
  it('keeps only reported net assets and annual fees prominent, never current price or stock fields', async () => {
    const source = service();
    vi.stubGlobal('fetch', source.fetch);
    mount();
    expect(await screen.findByText('1,643.21')).toBeVisible();
    expect(within(profile()).getByText('期末基金净资产')).toBeVisible();
    expect(within(profile()).getByText('0.15%')).toBeVisible();
    expect(within(profile()).getByText('托管费 0.05% / 年')).toBeVisible();
    expect(within(profile()).getByText(/报告期 2026-01-01 — 2026-06-30/)).toBeVisible();
    expect(within(profile()).getByText('公告日 2026-08-29')).toBeVisible();
    expect(within(profile()).getByText(/不代表当前规模、现行费率或完整持有成本/)).toBeVisible();
    expect(screen.queryByText('期末份额净值')).toBeNull();
    expect(screen.queryByRole('link')).toBeNull();
    expect(profile()).not.toHaveTextContent(/市盈率|股息率|TTM/);
    expect(source.fetch).toHaveBeenCalledTimes(1);
    expect(screen.getByLabelText('独立实验')).toHaveTextContent('固定报告 B · 90日');
  });
  it('expands all identity, dates and evidence inline, with only the SSE homepage as a link', async () => {
    vi.stubGlobal('fetch', service().fetch);
    mount();
    fireEvent.click(await screen.findByRole('button', { name: '展开报告资料与来源' }));
    expect(screen.getByText('TEST 基金管理人')).toBeVisible();
    expect(screen.getByText('TEST 基金托管人')).toBeVisible();
    expect(screen.getByText('TEST 沪深300指数')).toBeVisible();
    expect(screen.getByText('164,321,050,123.45 元人民币')).toBeVisible();
    expect(screen.getByText(/1.6432 元 \/ 份；不是实时交易价格/)).toBeVisible();
    expect(screen.getByText(/报告未提供；不能推断当前适用费率/)).toBeVisible();
    expect(screen.getByText('报告实际获取')).toBeVisible();
    expect(screen.getByText(/PDF 第 5、7、21、23 页/)).toBeVisible();
    expect(screen.getByText(fundProfileFixture().summary.report.document_url)).toBeVisible();
    expect(screen.getByText('a'.repeat(64))).toBeVisible();
    expect(screen.getAllByRole('link')).toHaveLength(1);
    expect(screen.getByRole('link', { name: '上海证券交易所' })).toHaveAttribute(
      'href',
      'https://www.sse.com.cn',
    );
    expect(screen.queryByRole('dialog')).toBeNull();
    expect(screen.queryByText('首次获取')).toBeNull();
    expect(screen.queryByText('本次获取')).toBeNull();
    fireEvent.click(screen.getByRole('button', { name: '收起报告资料与来源' }));
    expect(screen.queryByText('a'.repeat(64))).toBeNull();
  });
  it('never rounds a positive accepted amount or annual fee to a fabricated zero', async () => {
    const source = service(),
      body = fundProfileFixture();
    body.summary.net_assets_cny = '0.00000001';
    body.summary.management_fee_annual_rate = '0.00000001';
    source.state.body = body;
    vi.stubGlobal('fetch', source.fetch);
    mount();
    expect(await screen.findByText('0.00000001')).toBeVisible();
    expect(screen.getByText('0.000001%')).toBeVisible();
    expect(profile()).not.toHaveTextContent('0.00%');
  });
  it.each(['published', 'quote-unavailable'] as const)(
    'reads independently on a %s page with research disabled',
    async (mode) => {
      const fixture = publishedFixture(FUND_PROFILE_ID);
      fixture.instrument.verification_status = 'verified';
      fixture.overview.data_mode = 'real';
      fixture.instrument.capabilities.research = {
        status: 'disabled',
        reason_code: 'QUOTE_ONLY',
        reason: '只读行情',
      };
      const source =
        mode === 'published' ? createPublishedTestService([fixture]) : createTestService();
      vi.stubGlobal('fetch', async (input: RequestInfo | URL, init?: RequestInit) => {
        const path = new URL(String(input), 'http://localhost').pathname;
        if (path.endsWith('/profile')) return jsonResponse(fundProfileFixture());
        if (mode === 'quote-unavailable' && path.endsWith('/overview')) {
          const base = await source.fetch(input, init);
          const payload = await base.json();
          payload.instrument.capabilities.research = fixture.instrument.capabilities.research;
          return jsonResponse(payload);
        }
        return source.fetch(input);
      });
      render(
        <QueryClientProvider
          client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}
        >
          <CatalogWatchlist onStrategy={vi.fn()} />
        </QueryClientProvider>,
      );
      await waitFor(() => expect(within(profile()).getByText('1,643.21')).toBeVisible());
      expect(screen.getByRole('heading', { name: '仅行情' })).toBeVisible();
      expect(screen.getAllByRole('region', { name: '基金资料' })).toHaveLength(1);
      expect(screen.getByRole('link', { name: '基金资料' })).toHaveAttribute(
        'href',
        '#real-profile',
      );
    },
  );
  it('retains the dated verified report on 503 and retries only the profile', async () => {
    const source = service();
    vi.stubGlobal('fetch', source.fetch);
    mount();
    await screen.findByText('1,643.21');
    source.state.status = 503;
    source.state.body = { detail: { private: 'PRIVATE' } };
    fireEvent.click(screen.getByRole('button', { name: '刷新基金资料' }));
    expect(await screen.findByText('基金资料刷新未完成')).toBeVisible();
    expect(screen.getByText('1,643.21')).toBeVisible();
    expect(profile()).toHaveTextContent('保留所列报告期的已核验快照');
    expect(profile()).not.toHaveTextContent('PRIVATE');
    source.state.status = 200;
    source.state.body = fundProfileFixture();
    fireEvent.click(screen.getByRole('button', { name: '重试此区块' }));
    await waitFor(() => expect(screen.queryByRole('alert')).toBeNull());
    expect(source.fetch).toHaveBeenCalledTimes(3);
  });
  it.each([403, 404, 'bad200', 503] as const)(
    'shares one profile read and %s handling between the quote stat and same-page report',
    async (failure) => {
      const fixture = publishedFixture(FUND_PROFILE_ID);
      fixture.instrument.verification_status = 'verified';
      fixture.overview.data_mode = 'real';
      const market = createPublishedTestService([fixture]),
        source = service();
      vi.stubGlobal('fetch', async (input: RequestInfo | URL, init?: RequestInit) =>
        String(input).endsWith('/profile') ? source.fetch(input, init) : market.fetch(input),
      );
      render(
        <QueryClientProvider
          client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}
        >
          <CatalogWatchlist onStrategy={vi.fn()} />
        </QueryClientProvider>,
      );
      await waitFor(() =>
        expect(
          within(screen.getByRole('region', { name: '当前品种' })).getByText('1,643.21'),
        ).toBeVisible(),
      );
      const quote = screen.getByRole('region', { name: '当前品种' });
      const metrics = () => Array.from(quote.querySelectorAll('.core-metrics > div'));
      expect(metrics()).toHaveLength(5);
      expect(metrics().map((item) => item.querySelector('dt')!.textContent)).toEqual([
        '期末基金净资产',
        '最高 / 最低',
        '成交额',
        '成交量',
        '近12月现金分配率',
      ]);
      expect(
        metrics()
          .slice(0, 4)
          .map((item) => item.querySelector('dd')!.textContent),
      ).toEqual(['1,643.21亿元', '2.440 / 2.420', '24.30 万', '10.00 万']);
      expect(metrics()[4].querySelector('dd')).toHaveTextContent('—');
      expect(within(quote).getByText('截至 2026-06-30 · 报告期末')).toBeVisible();
      expect(within(profile()).getByText('1,643.21')).toBeVisible();
      expect(source.fetch).toHaveBeenCalledTimes(1);
      source.state.status = failure === 'bad200' ? 200 : failure;
      source.state.body =
        failure === 'bad200' ? { ...fundProfileFixture(), as_of: '2026-10-19' } : {};
      fireEvent.click(within(profile()).getByRole('button', { name: '刷新基金资料' }));
      await within(profile()).findByRole('alert');
      if (failure === 503) {
        expect(within(quote).getByText('1,643.21')).toBeVisible();
        expect(within(quote).getByText('资料刷新未完成')).toBeVisible();
        expect(within(profile()).getByText('1,643.21')).toBeVisible();
      } else {
        expect(within(quote).queryByText('1,643.21')).toBeNull();
        expect(within(quote).getByText('开盘')).toBeVisible();
        expect(within(profile()).queryByText('1,643.21')).toBeNull();
      }
      expect(metrics()).toHaveLength(5);
      expect(
        metrics()
          .slice(0, 4)
          .map((item) => item.querySelector('dt')!.textContent),
      ).toEqual([failure === 503 ? '期末基金净资产' : '开盘', '最高 / 最低', '成交额', '成交量']);
      expect(
        metrics()
          .slice(0, 4)
          .map((item) => item.querySelector('dd')!.textContent),
      ).toEqual([
        failure === 503 ? '1,643.21亿元' : '2.430',
        '2.440 / 2.420',
        '24.30 万',
        '10.00 万',
      ]);
      expect(metrics()[4].querySelector('dd')).toHaveTextContent('—');
      expect(source.fetch).toHaveBeenCalledTimes(2);
    },
  );
  it.each([403, 404, 'bad200'] as const)(
    'withdraws all profile family data after %s, keeping independent report context',
    async (failure) => {
      const source = service();
      vi.stubGlobal('fetch', source.fetch);
      const { client } = mount();
      await screen.findByText('1,643.21');
      client.setQueryData([...fundProfileKey(FUND_PROFILE_ID), 'hidden'], fundProfileFixture());
      source.state.status = failure === 'bad200' ? 200 : failure;
      source.state.body =
        failure === 'bad200'
          ? { ...fundProfileFixture(), as_of: '2026-10-19' }
          : { detail: { private: 'PRIVATE' } };
      fireEvent.click(screen.getByRole('button', { name: '刷新基金资料' }));
      await screen.findByRole('alert');
      expect(screen.queryByText('1,643.21')).toBeNull();
      expect(screen.queryByText('展开报告资料与来源')).toBeNull();
      for (const cached of client
        .getQueryCache()
        .findAll({ queryKey: fundProfileKey(FUND_PROFILE_ID) }))
        expect(cached.state.data).toBeUndefined();
      expect(screen.getByLabelText('独立实验')).toHaveTextContent('固定报告 B · 90日');
      expect(profile()).not.toHaveTextContent('PRIVATE');
    },
  );
  it('withdraws immediately on known catalog permission loss, even with an older enabled overview', async () => {
    const fixture = publishedFixture(FUND_PROFILE_ID);
    fixture.instrument.verification_status = 'verified';
    fixture.overview.data_mode = 'real';
    const source = createPublishedTestService([fixture]),
      client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    vi.stubGlobal('fetch', async (input: RequestInfo | URL) =>
      String(input).endsWith('/profile') ? jsonResponse(fundProfileFixture()) : source.fetch(input),
    );
    render(
      <QueryClientProvider client={client}>
        <CatalogWatchlist onStrategy={vi.fn()} />
      </QueryClientProvider>,
    );
    await waitFor(() => within(profile()).getByText('1,643.21'));
    const key = ['service', 'v1', 'catalog', ''];
    const directory = client.getQueryData<{ items: (typeof fixture.instrument)[] }>(key)!;
    act(() =>
      client.setQueryData(key, {
        ...directory,
        items: directory.items.map((item) => ({
          ...item,
          capabilities: {
            ...item.capabilities,
            profile: { status: 'disabled', reason_code: 'WITHDRAWN', reason: '展示权限撤回' },
          },
        })),
      }),
    );
    expect(await screen.findByText('基金资料展示已停用')).toBeVisible();
    expect(screen.queryByText('1,643.21')).toBeNull();
    expect(client.getQueryData(fundProfileKey(FUND_PROFILE_ID))).toBeUndefined();
  });
  it('does not fetch disabled profiles and cannot revive a cancelled late successful read', async () => {
    let finish: (value: Response) => void = () => {};
    let signal: AbortSignal | null | undefined;
    const fetch = vi.fn((_input: RequestInfo | URL, init?: RequestInit) => {
      signal = init?.signal;
      return new Promise<Response>((resolve) => {
        finish = resolve;
      });
    });
    vi.stubGlobal('fetch', fetch);
    const { update, client } = mount(FUND_PROFILE_ID, true);
    expect(screen.getByText('基金资料展示已停用')).toBeVisible();
    expect(fetch).not.toHaveBeenCalled();
    update(FUND_PROFILE_ID, false);
    await waitFor(() => expect(fetch).toHaveBeenCalledOnce());
    update(FUND_PROFILE_ID, true);
    await waitFor(() => expect(signal?.aborted).toBe(true));
    await act(async () => finish(jsonResponse(fundProfileFixture())));
    expect(screen.queryByText('1,643.21')).toBeNull();
    expect(client.getQueryData(fundProfileKey(FUND_PROFILE_ID))).toBeUndefined();
  });
  it('cancels in-flight siblings on withdrawal and does not let their old successful read revive data', async () => {
    const source = service();
    vi.stubGlobal('fetch', source.fetch);
    const { client } = mount();
    await screen.findByText('1,643.21');
    let finish: (response: Response) => void = () => {};
    let siblingSignal: AbortSignal | undefined;
    const siblingKey = [...fundProfileKey(FUND_PROFILE_ID), 'hidden'];
    vi.stubGlobal(
      'fetch',
      vi.fn((input: RequestInfo | URL, init?: RequestInit) =>
        init?.signal === siblingSignal
          ? new Promise<Response>((resolve) => {
              finish = resolve;
            })
          : source.fetch(input, init),
      ),
    );
    const pending = client
      .fetchQuery({
        queryKey: siblingKey,
        staleTime: 0,
        queryFn: ({ signal }) => {
          siblingSignal = signal;
          return getFundProfile(FUND_PROFILE_ID, signal);
        },
      })
      .catch(() => undefined);
    source.state.status = 403;
    fireEvent.click(screen.getByRole('button', { name: '刷新基金资料' }));
    await screen.findByRole('alert');
    expect(siblingSignal?.aborted).toBe(true);
    await act(async () => {
      finish(jsonResponse(fundProfileFixture()));
      await pending;
    });
    expect(client.getQueryData(siblingKey)).toBeUndefined();
    expect(screen.queryByText('1,643.21')).toBeNull();
  });
  it('switches instruments without borrowing the real report and resets expanded evidence', async () => {
    let finish: (response: Response) => void = () => {};
    const fetch = vi.fn(async (input: RequestInfo | URL) =>
      String(input).includes('TEST%3APROFILE')
        ? jsonResponse(unavailableFundProfile('TEST:PROFILE'))
        : new Promise<Response>((resolve) => {
            finish = resolve;
          }),
    );
    vi.stubGlobal('fetch', fetch);
    const { update } = mount();
    await waitFor(() => expect(fetch).toHaveBeenCalledOnce());
    update('TEST:PROFILE');
    expect(await screen.findByText('基金资料尚未接入')).toBeVisible();
    await act(async () => finish(jsonResponse(fundProfileFixture())));
    expect(screen.queryByText('1,643.21')).toBeNull();
    expect(screen.queryByText('0.00%')).toBeNull();
  });
  it('shows explicit unavailable information without fake zeroes', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn(async () => jsonResponse(unavailableFundProfile())),
    );
    mount();
    expect(await screen.findByText('尚未收取可核验的基金报告资料。')).toBeVisible();
    expect(screen.getByText('基金资料尚未接入')).toBeVisible();
    expect(screen.queryByText('0.00%')).toBeNull();
  });
});
