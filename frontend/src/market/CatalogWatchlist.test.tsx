import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { App } from '../App';
import { CatalogWatchlist } from './CatalogWatchlist';
import { MARKET_BROWSER_KEY } from './browser-preferences';
import {
  createTestService,
  categoryFixture,
  jsonResponse,
  TEST_INSTRUMENT,
  TEST_WATCH_ITEM,
} from './api.test-support';

const originalFetch = globalThis.fetch;
afterEach(() => vi.stubGlobal('fetch', originalFetch));
function renderMarket(useApp = false) {
  if (useApp) {
    const url = new URL(window.location.href);
    if (!url.searchParams.has('page')) url.searchParams.set('page', 'market');
    window.history.replaceState(window.history.state, '', url);
  }
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
  });
  return render(
    <QueryClientProvider client={client}>
      {useApp ? <App /> : <CatalogWatchlist onStrategy={vi.fn()} />}
    </QueryClientProvider>,
  );
}
function stubService(initialSaved = false) {
  const service = createTestService(initialSaved);
  const fetch = vi.fn(service.fetch);
  vi.stubGlobal('fetch', fetch);
  return { ...service, fetch };
}

describe('catalog and server-persisted watchlist', () => {
  it('links an unpublished market to rules only without inventing a context or release', async () => {
    stubService();
    const onStrategy = vi.fn();
    render(
      <QueryClientProvider
        client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}
      >
        <CatalogWatchlist onStrategy={onStrategy} />
      </QueryClientProvider>,
    );
    fireEvent.click(await screen.findByRole('button', { name: '查看策略规则' }));
    expect(onStrategy).toHaveBeenCalledExactlyOnceWith({
      kind: 'market-rule',
      instrumentId: TEST_INSTRUMENT.id,
      scope: 'real',
    });
  });
  it('defaults to the service and displays unavailable sections without demo values', async () => {
    stubService();
    renderMarket(true);
    expect(await screen.findByRole('heading', { name: TEST_INSTRUMENT.name })).toBeVisible();
    expect(await screen.findByRole('heading', { name: '日线走势尚未接入' })).toBeVisible();
    expect(screen.getByRole('link', { name: '收益分配' })).toHaveAttribute(
      'href',
      '#real-distributions',
    );
    expect(screen.queryByText('42.60')).not.toBeInTheDocument();
    expect(screen.queryByLabelText('预览品种')).not.toBeInTheDocument();
    expect(screen.getAllByText(/XSHG:510300/).length).toBeGreaterThan(0);
    expect(screen.getByRole('button', { name: '展开品种与自选' })).toHaveAttribute(
      'aria-expanded',
      'false',
    );
    expect(screen.queryByLabelText('搜索代码或名称')).not.toBeInTheDocument();
  });
  it('keeps search and scope while opening and closing the directory without reloading the overview', async () => {
    const service = stubService(true);
    renderMarket();
    fireEvent.click(await screen.findByRole('button', { name: '展开品种与自选' }));
    fireEvent.change(screen.getByLabelText('搜索代码或名称'), { target: { value: '510300' } });
    await waitFor(() =>
      expect(service.fetch.mock.calls.some(([input]) => String(input).includes('q=510300'))).toBe(
        true,
      ),
    );
    fireEvent.click(screen.getByRole('button', { name: /^我的自选/ }));
    fireEvent.click(screen.getByRole('button', { name: '收起品种与自选' }));
    expect(screen.queryByLabelText('搜索代码或名称')).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: '展开品种与自选' }));
    expect(screen.getByLabelText('搜索代码或名称')).toHaveValue('510300');
    expect(screen.getByRole('button', { name: /^我的自选/ })).toHaveAttribute(
      'aria-pressed',
      'true',
    );
    expect(
      service.fetch.mock.calls.filter(([input]) => String(input).endsWith('/overview')),
    ).toHaveLength(1);
    fireEvent.click(screen.getByRole('button', { name: /^查看 测试/ }));
    expect(screen.getByRole('button', { name: '展开品种与自选' })).toBeVisible();
    expect(screen.queryByLabelText('搜索代码或名称')).not.toBeInTheDocument();
  });
  it('keeps full discovery visible when the catalog is empty', async () => {
    const service = createTestService();
    vi.stubGlobal('fetch', (input: RequestInfo | URL, init?: RequestInit) =>
      new URL(String(input), 'http://localhost').pathname === '/api/v1/market-categories'
        ? Promise.resolve(jsonResponse(categoryFixture([])))
        : new URL(String(input), 'http://localhost').pathname === '/api/v1/instruments'
          ? Promise.resolve(jsonResponse({ items: [], catalog_source: 'configured_candidate' }))
          : service.fetch(input, init),
    );
    renderMarket();
    expect(await screen.findByRole('heading', { name: '目录暂未收录品种' })).toBeVisible();
    expect(screen.getByLabelText('搜索代码或名称')).toBeVisible();
    expect(screen.queryByRole('button', { name: '展开品种与自选' })).not.toBeInTheDocument();
  });
  it('keeps discovery visible for a saved identity no longer in the catalog', async () => {
    localStorage.setItem(
      MARKET_BROWSER_KEY,
      JSON.stringify({
        version: 1,
        categoryId: 'a-shares',
        categories: {
          'a-shares': {
            instrumentId: 'XSHG:UNKNOWN',
            query: '',
            scope: 'all',
            watchlistCategory: 'current',
          },
        },
      }),
    );
    stubService();
    renderMarket();
    expect(await screen.findByRole('button', { name: '展开品种与自选' })).toBeVisible();
    expect(screen.getByText(/原品种已停用或移出本分类/)).toBeVisible();
    expect(screen.getByRole('heading', { name: TEST_INSTRUMENT.name })).toBeVisible();
  });
  it('keeps catalog errors and retry visible rather than hiding them in a compact summary', async () => {
    const service = createTestService();
    let failed = true;
    vi.stubGlobal('fetch', (input: RequestInfo | URL, init?: RequestInit) =>
      new URL(String(input), 'http://localhost').pathname === '/api/v1/instruments' && failed
        ? Promise.resolve(jsonResponse({ detail: { code: 'DATABASE_UNAVAILABLE' } }, 503))
        : service.fetch(input, init),
    );
    renderMarket();
    const directory = screen.getByRole('region', { name: '品种目录与自选' });
    expect(
      await within(directory).findByRole('heading', { name: '品种目录读取失败' }),
    ).toBeVisible();
    expect(screen.getByLabelText('搜索代码或名称')).toBeVisible();
    failed = false;
    fireEvent.click(within(directory).getByRole('button', { name: '重试此区块' }));
    expect(await screen.findByRole('button', { name: '收起品种与自选' })).toBeVisible();
    expect(screen.getByLabelText('搜索代码或名称')).toBeVisible();
    expect(screen.getByRole('button', { name: /^查看 测试/ })).toBeVisible();
  });
  it('writes through the server and reads saved state after a new component and query cache', async () => {
    const service = stubService();
    const user = userEvent.setup();
    const first = renderMarket();
    await user.click(await screen.findByRole('button', { name: /^加入自选/ }));
    expect(await screen.findByRole('button', { name: /^移出自选/ })).toBeEnabled();
    expect(service.isSaved()).toBe(true);
    first.unmount();
    renderMarket();
    expect(await screen.findByRole('button', { name: /^移出自选/ })).toBeEnabled();
    await user.click(screen.getByRole('button', { name: /^我的自选/ }));
    await user.click(screen.getByRole('button', { name: /^移出自选/ }));
    expect(await screen.findByRole('heading', { name: '还没有自选品种' })).toBeVisible();
    expect(screen.getByRole('heading', { name: TEST_INSTRUMENT.name })).toBeVisible();
    expect(service.isSaved()).toBe(false);
    expect(sessionStorage.getItem('watchlist')).toBeNull();
  });
  it('disables duplicate writes until acknowledgement and readback completes', async () => {
    const service = createTestService();
    let finish: (value: Response) => void = () => {};
    const fetch = vi.fn((input: RequestInfo | URL, init?: RequestInit) =>
      init?.method === 'PUT'
        ? new Promise<Response>((resolve) => {
            finish = resolve;
          })
        : service.fetch(input, init),
    );
    vi.stubGlobal('fetch', fetch);
    renderMarket();
    const button = await screen.findByRole('button', { name: /^加入自选/ });
    fireEvent.click(button);
    await waitFor(() => expect(button).toBeDisabled());
    fireEvent.click(screen.getByRole('button', { name: '展开品种与自选' }));
    fireEvent.click(screen.getByRole('button', { name: /^查看 测试/ }));
    expect(button).toBeDisabled();
    expect(screen.getByText(/正在保存 XSHG:510300/)).toBeVisible();
    fireEvent.click(button);
    expect(fetch.mock.calls.filter((call) => call[1]?.method === 'PUT')).toHaveLength(1);
    await service.fetch('/api/v1/watchlist/XSHG%3A510300', { method: 'PUT' });
    finish(jsonResponse(TEST_WATCH_ITEM));
    expect(await screen.findByRole('button', { name: /^移出自选/ })).toBeEnabled();
    expect(screen.getByText(/XSHG:510300 · 已加入自选/)).toBeVisible();
  });
  it('keeps a delayed write failure visible with its operation identity after selecting a row', async () => {
    const service = createTestService();
    let fail: (error: Error) => void = () => {};
    vi.stubGlobal(
      'fetch',
      vi.fn((input: RequestInfo | URL, init?: RequestInit) =>
        init?.method === 'PUT'
          ? new Promise<Response>((_resolve, reject) => {
              fail = reject;
            })
          : service.fetch(input, init),
      ),
    );
    renderMarket();
    const button = await screen.findByRole('button', { name: /^加入自选/ });
    fireEvent.click(button);
    await waitFor(() => expect(button).toBeDisabled());
    fireEvent.click(screen.getByRole('button', { name: '展开品种与自选' }));
    fireEvent.click(screen.getByRole('button', { name: /^查看 测试/ }));
    expect(button).toBeDisabled();
    fail(new TypeError('Connection lost'));
    expect(await screen.findByText(/XSHG:510300 自选保存未确认/)).toBeVisible();
    expect(screen.getByRole('button', { name: /^加入自选/ })).toBeEnabled();
  });
  it('keeps the global write lock across mode unmounts until write and fresh readback both finish', async () => {
    const service = createTestService();
    let acknowledge: (value: Response) => void = () => {};
    let readBack: (value: Response) => void = () => {};
    let holdReadback = false;
    const fetch = vi.fn((input: RequestInfo | URL, init?: RequestInit) => {
      if (init?.method === 'PUT')
        return new Promise<Response>((resolve) => {
          acknowledge = resolve;
        });
      if (String(input) === '/api/v1/watchlist' && holdReadback)
        return new Promise<Response>((resolve) => {
          readBack = resolve;
        });
      return service.fetch(input, init);
    });
    vi.stubGlobal('fetch', fetch);
    const user = userEvent.setup();
    renderMarket(true);
    await user.click(await screen.findByRole('button', { name: /^加入自选/ }));
    await user.click(screen.getByRole('button', { name: '预览设置' }));
    await user.selectOptions(screen.getByLabelText('数据模式'), 'demo');
    await user.selectOptions(screen.getByLabelText('数据模式'), 'real');
    const button = await screen.findByRole('button', { name: /^加入自选/ });
    expect(button).toBeDisabled();
    expect(screen.getByText(/正在保存 XSHG:510300/)).toBeVisible();
    fireEvent.click(button);
    expect(fetch.mock.calls.filter((call) => call[1]?.method === 'PUT')).toHaveLength(1);
    await service.fetch('/api/v1/watchlist/XSHG%3A510300', { method: 'PUT' });
    holdReadback = true;
    acknowledge(jsonResponse(TEST_WATCH_ITEM));
    await waitFor(() =>
      expect(screen.getByRole('button', { name: /^自选状态待确认/ })).toBeDisabled(),
    );
    expect(screen.getByText(/正在保存 XSHG:510300/)).toBeVisible();
    readBack(jsonResponse({ items: [TEST_WATCH_ITEM], total: 1 }));
    expect(await screen.findByRole('button', { name: /^移出自选/ })).toBeEnabled();
    expect(screen.getByText(/XSHG:510300 · 已加入自选/)).toBeVisible();
  });
  it('shows watchlist database failures as unknown, not an empty list or successful save', async () => {
    const service = createTestService();
    vi.stubGlobal(
      'fetch',
      vi.fn((input: RequestInfo | URL, init?: RequestInit) =>
        String(input) === '/api/v1/watchlist'
          ? Promise.resolve(jsonResponse({ detail: { code: 'DATABASE_UNAVAILABLE' } }, 503))
          : service.fetch(input, init),
      ),
    );
    const user = userEvent.setup();
    renderMarket();
    expect(await screen.findByRole('heading', { name: '自选状态暂不可用' })).toBeVisible();
    expect(screen.getByRole('button', { name: /^自选状态待确认/ })).toBeDisabled();
    await user.click(screen.getByRole('button', { name: /^我的自选/ }));
    expect(screen.getByRole('heading', { name: '自选列表读取失败' })).toBeVisible();
    expect(screen.queryByText('还没有自选品种')).not.toBeInTheDocument();
  });
  it('keeps a failed mutation unchanged, reconciles, and allows a later retry', async () => {
    const service = createTestService();
    let reject = true;
    vi.stubGlobal(
      'fetch',
      vi.fn((input: RequestInfo | URL, init?: RequestInit) =>
        init?.method === 'PUT' && reject
          ? Promise.reject(new TypeError('Network failed'))
          : service.fetch(input, init),
      ),
    );
    const user = userEvent.setup();
    renderMarket();
    await user.click(await screen.findByRole('button', { name: /^加入自选/ }));
    expect(await screen.findByText(/自选保存未确认/)).toBeVisible();
    expect(screen.getByRole('button', { name: /^加入自选/ })).toBeEnabled();
    reject = false;
    await user.click(screen.getByRole('button', { name: /^加入自选/ }));
    expect(await screen.findByRole('button', { name: /^移出自选/ })).toBeEnabled();
    expect(screen.queryByText(/自选保存未确认/)).not.toBeInTheDocument();
  });
  it('keeps a section failure local and retries only that section', async () => {
    const service = createTestService();
    let fail = true;
    const fetch = vi.fn((input: RequestInfo | URL, init?: RequestInit) =>
      String(input).endsWith('/profile') && fail
        ? Promise.reject(new TypeError('Offline'))
        : service.fetch(input, init),
    );
    vi.stubGlobal('fetch', fetch);
    const user = userEvent.setup();
    renderMarket();
    expect(await screen.findByRole('heading', { name: '基金资料读取失败' })).toBeVisible();
    expect(await screen.findByRole('heading', { name: '分配记录尚未接入' })).toBeVisible();
    const overviewCalls = fetch.mock.calls.filter(([path]) =>
      String(path).endsWith('/overview'),
    ).length;
    fail = false;
    await user.click(
      within(screen.getByRole('region', { name: '基金资料' })).getByRole('button', {
        name: '重试此区块',
      }),
    );
    expect(await screen.findByRole('heading', { name: '基金资料尚未接入' })).toBeVisible();
    expect(fetch.mock.calls.filter(([path]) => String(path).endsWith('/overview'))).toHaveLength(
      overviewCalls,
    );
  });
  it('cancels superseded searches and does not replace current identity with a late result', async () => {
    const service = createTestService();
    let oldSignal: AbortSignal | null | undefined;
    let finish: (value: Response) => void = () => {};
    vi.stubGlobal(
      'fetch',
      vi.fn((input: RequestInfo | URL, init?: RequestInit) => {
        if (String(input).includes('q=old')) {
          oldSignal = init?.signal;
          return new Promise<Response>((resolve) => {
            finish = resolve;
          });
        }
        return service.fetch(input, init);
      }),
    );
    renderMarket();
    await screen.findByRole('heading', { name: TEST_INSTRUMENT.name });
    fireEvent.click(screen.getByRole('button', { name: '展开品种与自选' }));
    fireEvent.change(screen.getByLabelText('搜索代码或名称'), { target: { value: 'old' } });
    await waitFor(() => expect(oldSignal).toBeDefined());
    fireEvent.change(screen.getByLabelText('搜索代码或名称'), { target: { value: 'missing' } });
    expect(await screen.findByRole('heading', { name: '没有匹配的品种' })).toBeVisible();
    expect(oldSignal?.aborted).toBe(true);
    finish(jsonResponse({ items: [TEST_INSTRUMENT], catalog_source: 'configured_candidate' }));
    await waitFor(() =>
      expect(screen.queryByRole('button', { name: /^查看 测试/ })).not.toBeInTheDocument(),
    );
    expect(screen.getByRole('heading', { name: TEST_INSTRUMENT.name })).toBeVisible();
  });
});
