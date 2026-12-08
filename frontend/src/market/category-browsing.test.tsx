import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { describe, expect, it, vi } from 'vitest';
import { CatalogWatchlist } from './CatalogWatchlist';
import { createCategoryTestService } from './category.test-support';
import { MARKET_BROWSER_KEY, readMarketBrowserPreferences } from './browser-preferences';
import { jsonResponse } from './api.test-support';

function setup(service = createCategoryTestService()) {
  vi.stubGlobal('fetch', vi.fn(service.fetch));
  const mount = () =>
    render(
      <QueryClientProvider
        client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}
      >
        <CatalogWatchlist onStrategy={vi.fn()} />
      </QueryClientProvider>,
    );
  return { ...service, mount };
}
const category = (name: string) =>
  within(screen.getByRole('navigation', { name: '市场分类' })).getByRole('button', {
    name: new RegExp(`^${name}`),
  });
const expand = () => fireEvent.click(screen.getByRole('button', { name: '展开品种与自选' }));

describe('synthetic category browsing acceptance (not live coverage)', () => {
  it('shares one canonical watchlist membership across listing and metals categories', async () => {
    const service = setup();
    service.mount();
    fireEvent.click(await screen.findByRole('button', { name: /^加入自选 合成黄金/ }));
    await screen.findByRole('button', { name: /^移出自选 合成黄金/ });
    fireEvent.click(category('贵金属'));
    expect(await screen.findByRole('button', { name: /^移出自选 合成黄金/ })).toBeEnabled();
    expect(service.saved.size).toBe(1);
    fireEvent.click(screen.getByRole('button', { name: /^移出自选 合成黄金/ }));
    await screen.findByRole('button', { name: /^加入自选 合成黄金/ });
    fireEvent.click(category('A股'));
    expect(await screen.findByRole('button', { name: /^加入自选 合成黄金/ })).toBeEnabled();
    expect(service.saved.size).toBe(0);
    expect(service.calls.filter((call) => call.method === 'PUT')).toEqual([
      { path: '/api/v1/watchlist/TEST:GOLD', method: 'PUT' },
    ]);
  });
  it('distinguishes same-code venues and keeps their quotes and memberships independent', async () => {
    const service = setup();
    service.mount();
    await screen.findByRole('heading', { name: '合成黄金 ETF' });
    expand();
    fireEvent.click(screen.getByRole('button', { name: '查看 合成同码 · 上海 XSHG:SAME' }));
    await waitFor(() =>
      expect(screen.getByRole('heading', { name: '合成同码 · 上海' })).toBeVisible(),
    );
    await waitFor(() =>
      expect(screen.getByRole('region', { name: '当前品种' })).toHaveTextContent('2.430'),
    );
    fireEvent.click(screen.getByRole('button', { name: /^加入自选 合成同码/ }));
    await screen.findByRole('button', { name: /^移出自选 合成同码/ });
    fireEvent.click(category('港股'));
    await waitFor(() =>
      expect(screen.getByRole('heading', { name: '合成同码 · 香港' })).toBeVisible(),
    );
    await waitFor(() =>
      expect(screen.getByRole('region', { name: '当前品种' })).toHaveTextContent('9.870'),
    );
    expect(screen.getByRole('region', { name: '当前品种' })).toHaveTextContent('HKD');
    fireEvent.click(screen.getByRole('button', { name: /^加入自选 合成同码/ }));
    await screen.findByRole('button', { name: /^移出自选 合成同码/ });
    fireEvent.click(screen.getByRole('button', { name: /^我的自选/ }));
    fireEvent.change(screen.getByLabelText('自选分类'), { target: { value: 'all' } });
    expect(screen.getByRole('button', { name: '查看 合成同码 · 上海 XSHG:SAME' })).toBeVisible();
    expect(screen.getByRole('button', { name: '查看 合成同码 · 香港 XHKG:SAME' })).toBeVisible();
    fireEvent.click(
      within(screen.getByRole('region', { name: '品种目录与自选' })).getAllByRole('button', {
        name: /^移出自选/,
      })[0],
    );
    await waitFor(() => expect([...service.saved]).toEqual(['XHKG:SAME']));
    expect(screen.getByRole('heading', { name: '合成同码 · 香港' })).toBeVisible();
  });
  it('shows configured quote-only data without observation, MA or scheduling requests', async () => {
    const service = setup();
    service.mount();
    await screen.findByRole('button', { name: '1 年' });
    expect(screen.getByRole('heading', { name: '仅行情' })).toBeVisible();
    expect(await screen.findByRole('region', { name: '日线走势' })).toBeVisible();
    expect(screen.getByText('策略观察、预测、模拟未开放')).toBeVisible();
    fireEvent.click(screen.getByRole('button', { name: '展开来源' }));
    expect(screen.getByText('未开放（仅行情）')).toBeVisible();
    expect(screen.queryByText('尚无有效记录')).not.toBeInTheDocument();
    expect(screen.queryByLabelText('显示 MA5 / MA20')).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: '查看策略规则' })).not.toBeInTheDocument();
    expect(
      service.calls.some((call) => /observations|collection-status|research\/runs/.test(call.path)),
    ).toBe(false);
    fireEvent.click(category('美股'));
    expect(await screen.findByRole('heading', { name: '该市场尚未接入行情' })).toBeVisible();
    expect(screen.queryByRole('region', { name: '当前品种' })).not.toBeInTheDocument();
    expect(screen.queryByText('2.430')).not.toBeInTheDocument();
  });
  it('restores per-category filters, selections and per-instrument reading preferences after remount', async () => {
    const service = setup();
    const first = service.mount();
    await screen.findByRole('heading', { name: '合成黄金 ETF' });
    fireEvent.click(await screen.findByRole('button', { name: '1 年' }));
    fireEvent.click(await screen.findByRole('button', { name: '展开来源' }));
    expand();
    fireEvent.change(screen.getByLabelText('搜索代码或名称'), { target: { value: 'GOLD' } });
    fireEvent.click(screen.getByRole('button', { name: '收起品种与自选' }));
    fireEvent.click(category('港股'));
    await screen.findByRole('heading', { name: '合成同码 · 香港' });
    fireEvent.click(await screen.findByRole('button', { name: '1 月' }));
    first.unmount();
    service.mount();
    expect(await screen.findByRole('heading', { name: '合成同码 · 香港' })).toBeVisible();
    expect(await screen.findByRole('button', { name: '1 月' })).toHaveAttribute(
      'aria-pressed',
      'true',
    );
    fireEvent.click(category('A股'));
    expect(await screen.findByRole('heading', { name: '合成黄金 ETF' })).toBeVisible();
    expect(await screen.findByRole('button', { name: '1 年' })).toHaveAttribute(
      'aria-pressed',
      'true',
    );
    expect(await screen.findByRole('button', { name: '收起来源' })).toBeVisible();
    expand();
    expect(screen.getByLabelText('搜索代码或名称')).toHaveValue('GOLD');
  });
  it('does not retire saved context when catalog reading fails; retries the same category', async () => {
    localStorage.setItem(
      MARKET_BROWSER_KEY,
      JSON.stringify({
        version: 1,
        categoryId: 'hong-kong',
        categories: {
          'hong-kong': {
            instrumentId: 'XHKG:SAME',
            query: 'SAME',
            scope: 'watchlist',
            watchlistCategory: 'all',
          },
        },
      }),
    );
    const service = setup();
    service.state.failCatalog = true;
    service.mount();
    await screen.findByRole('heading', { name: '品种目录读取失败' });
    expect(readMarketBrowserPreferences().categories['hong-kong'].instrumentId).toBe('XHKG:SAME');
    expect(screen.queryByText(/原品种已停用/)).not.toBeInTheDocument();
    service.state.failCatalog = false;
    fireEvent.click(
      within(screen.getByRole('region', { name: '品种目录与自选' })).getByRole('button', {
        name: '重试此区块',
      }),
    );
    expect(await screen.findByRole('heading', { name: '合成同码 · 香港' })).toBeVisible();
    expect(readMarketBrowserPreferences().categories['hong-kong'].query).toBe('SAME');
  });
  it('fails closed on unknown membership instead of showing another category quote', async () => {
    const service = setup();
    service.categories.items[0].instrument_ids.push('TEST:UNKNOWN');
    service.mount();
    expect(await screen.findByRole('heading', { name: '分类配置与目录不一致' })).toBeVisible();
    expect(screen.queryByRole('region', { name: '当前品种' })).not.toBeInTheDocument();
  });
  it('ignores a late quote from the category that was left', async () => {
    const service = createCategoryTestService();
    let finish: (value: Response) => void = () => {};
    vi.stubGlobal('fetch', (input: RequestInfo | URL, init?: RequestInit) =>
      String(input).includes('XHKG%3ASAME/overview')
        ? new Promise<Response>((resolve) => {
            finish = resolve;
          })
        : service.fetch(input, init),
    );
    const client = new QueryClient();
    render(
      <QueryClientProvider client={client}>
        <CatalogWatchlist onStrategy={vi.fn()} />
      </QueryClientProvider>,
    );
    await screen.findByRole('heading', { name: '合成黄金 ETF' });
    fireEvent.click(category('港股'));
    await screen.findByRole('heading', { name: '正在连接行情服务' });
    fireEvent.click(category('贵金属'));
    await screen.findByRole('heading', { name: '合成黄金 ETF' });
    finish(jsonResponse(service.fixtures[2].overview));
    await waitFor(() =>
      expect(screen.queryByRole('heading', { name: '合成同码 · 香港' })).not.toBeInTheDocument(),
    );
    expect(screen.getByRole('heading', { name: '合成黄金 ETF' })).toBeVisible();
  });
});
