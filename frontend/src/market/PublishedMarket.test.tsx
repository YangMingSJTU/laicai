import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { CatalogWatchlist } from './CatalogWatchlist';
import { createPublishedTestService, publishedFixture } from './published.test-support';

vi.mock('./PriceChart', () => ({
  default: ({ viewIdentity }: { viewIdentity?: string }) => (
    <div role="img" aria-label="测试快照曲线" data-view-identity={viewIdentity} />
  ),
}));
const originalFetch = globalThis.fetch;
afterEach(() => vi.stubGlobal('fetch', originalFetch));
function mount(
  onStrategy = vi.fn(),
  client = new QueryClient({ defaultOptions: { queries: { retry: false } } }),
) {
  return render(
    <QueryClientProvider client={client}>
      <CatalogWatchlist onStrategy={onStrategy} />
    </QueryClientProvider>,
  );
}

describe('published market same-page reading', () => {
  it('binds published chart view identity to scope, instrument, context and range, not MA', async () => {
    const fixture = publishedFixture('TEST:CHART_IDENTITY');
    const service = createPublishedTestService([fixture]);
    vi.stubGlobal('fetch', service.fetch);
    mount();
    const identity = () => screen.getByRole('img', { name: '测试快照曲线' });
    const expected = (context = fixture.context.id, range = '3m') =>
      JSON.stringify(['published', 'fixture', fixture.instrument.id, context, range]);
    expect(await screen.findByRole('img', { name: '测试快照曲线' })).toHaveAttribute(
      'data-view-identity',
      expected(),
    );
    fireEvent.click(screen.getByRole('checkbox', { name: '显示价格参考均线 MA5 / MA20' }));
    expect(identity()).toHaveAttribute('data-view-identity', expected());
    fireEvent.click(screen.getByRole('button', { name: '1 月' }));
    await waitFor(() =>
      expect(identity()).toHaveAttribute('data-view-identity', expected(undefined, '1m')),
    );
    service.state.useNewSnapshot = true;
    fireEvent.click(screen.getByRole('button', { name: '刷新品种' }));
    await waitFor(() =>
      expect(identity()).toHaveAttribute(
        'data-view-identity',
        expected(publishedFixture(fixture.instrument.id, 'snapshot-v2').context.id, '1m'),
      ),
    );
  });
  it('immediately honors a known catalog research restriction while an old overview is retained', async () => {
    const fixture = publishedFixture();
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    vi.stubGlobal('fetch', createPublishedTestService([fixture]).fetch);
    mount(vi.fn(), client);
    await screen.findByRole('heading', { name: '偏多' });
    const key = ['service', 'v1', 'catalog', ''];
    const directory = client.getQueryData<{ items: (typeof fixture.instrument)[] }>(key)!;
    expect(directory.items).toContainEqual(fixture.instrument);
    act(() =>
      client.setQueryData(key, {
        ...directory,
        items: directory.items.map((item) => ({
          ...item,
          capabilities: {
            ...item.capabilities,
            research: { status: 'disabled', reason: 'Research withdrawn' },
          },
        })),
      }),
    );
    expect(await screen.findByRole('heading', { name: '仅行情' })).toBeVisible();
    expect(screen.queryByRole('heading', { name: '偏多' })).not.toBeInTheDocument();
    expect(screen.queryByRole('region', { name: '策略观察记录' })).not.toBeInTheDocument();
    expect(
      screen.queryByRole('checkbox', { name: '显示价格参考均线 MA5 / MA20' }),
    ).not.toBeInTheDocument();
  });
  it('passes the displayed market scope, identity and exact sealed context to its strategy entry', async () => {
    const fixture = publishedFixture('TEST:SNAPSHOT', 'a'.repeat(64));
    fixture.overview.strategy!.id = 'b'.repeat(64);
    fixture.context.strategy_result_id = 'b'.repeat(64);
    fixture.context.id = `v1:${'a'.repeat(64)}:${'b'.repeat(64)}:24`;
    const onStrategy = vi.fn();
    vi.stubGlobal('fetch', createPublishedTestService([fixture]).fetch);
    mount(onStrategy);
    await screen.findByText('工程验收夹具 · 非真实行情');
    fireEvent.click(await screen.findByRole('button', { name: '查看策略规则' }));
    expect(onStrategy).toHaveBeenCalledExactlyOnceWith({
      kind: 'market-rule',
      instrumentId: fixture.instrument.id,
      scope: 'fixture',
      context: fixture.context.id,
    });
  });
  it('labels stale prices and changed strategy inputs without rewriting the original observation', async () => {
    const fixture = publishedFixture();
    fixture.overview.strategy_inputs_changed = true;
    fixture.overview.strategy_lagging = true;
    fixture.overview.quality = {
      status: 'stale',
      reason_code: 'NEW_SESSION_NOT_COLLECTED',
      reason: '保存的历史行情，尚未覆盖当前观察窗口。',
    };
    vi.stubGlobal('fetch', createPublishedTestService([fixture]).fetch);
    mount();
    expect(await screen.findByText(/行情尚未更新/)).toBeVisible();
    expect(screen.getByText('当前行情有修订，正式观察保留原输入版本。')).toBeVisible();
    expect(screen.getByRole('heading', { name: '偏多' })).toBeVisible();
  });
  it('prominently labels server fixture, renders core values and expands evidence in place', async () => {
    const service = createPublishedTestService();
    vi.stubGlobal('fetch', service.fetch);
    mount();
    expect(await screen.findByText('工程验收夹具 · 非真实行情')).toBeVisible();
    expect(
      within(screen.getByRole('region', { name: '当前品种' })).getByText('2.430', {
        selector: 'strong',
      }),
    ).toBeVisible();
    expect(await screen.findByRole('img', { name: '测试快照曲线' })).toBeVisible();
    expect(screen.getByRole('heading', { name: '偏多' })).toBeVisible();
    fireEvent.click((await screen.findAllByRole('button', { name: '展开依据' }))[0]);
    const openedEvidence = screen.getByRole('button', { name: '收起依据' }).closest('li')!;
    expect(within(openedEvidence).getByText('c'.repeat(64))).toBeVisible();
    expect(screen.getByRole('table')).toBeVisible();
    fireEvent.click(screen.getByRole('button', { name: '展开来源' }));
    expect(screen.getByText('来源未提供')).toBeVisible();
    expect(await screen.findByRole('heading', { name: '分配记录尚未接入' })).toBeVisible();
    expect(screen.getByText('基金规模、管理费率和持仓资料暂未提供。')).toBeVisible();
    expect(screen.getByText('本区尚未提供基金分配记录；缺少记录不等于没有分红。')).toBeVisible();
    expect(screen.queryByText(/当前无真实行情/)).not.toBeInTheDocument();
  });
  it('retains the first page on append failure and locally retries exactly that page', async () => {
    const service = createPublishedTestService();
    service.state.failNextPage = true;
    vi.stubGlobal('fetch', service.fetch);
    mount();
    const next = await screen.findByRole('button', { name: '再加载 20 条观察' });
    fireEvent.click(next);
    expect(await screen.findByRole('heading', { name: '观察记录读取失败' })).toBeVisible();
    expect(screen.getAllByRole('button', { name: '展开依据' })).toHaveLength(3);
    service.state.failNextPage = false;
    fireEvent.click(
      within(screen.getByRole('region', { name: '策略观察记录' })).getByRole('button', {
        name: '重试此区块',
      }),
    );
    await waitFor(() =>
      expect(screen.getAllByRole('button', { name: '展开依据' })).toHaveLength(23),
    );
    expect(service.calls.filter((url) => url.pathname.endsWith('/overview'))).toHaveLength(1);
  });
  it('preserves expanded evidence and source details while opening, closing and reselecting the directory', async () => {
    const service = createPublishedTestService();
    vi.stubGlobal('fetch', service.fetch);
    mount();
    fireEvent.click((await screen.findAllByRole('button', { name: '展开依据' }))[0]);
    fireEvent.click(screen.getByRole('button', { name: '展开来源' }));
    fireEvent.click(screen.getByRole('button', { name: '展开品种与自选' }));
    fireEvent.click(screen.getByRole('button', { name: '收起品种与自选' }));
    expect(screen.getByRole('button', { name: '收起依据' })).toHaveAttribute(
      'aria-expanded',
      'true',
    );
    expect(screen.getByRole('button', { name: '收起来源' })).toHaveAttribute(
      'aria-expanded',
      'true',
    );
    fireEvent.click(screen.getByRole('button', { name: '展开品种与自选' }));
    fireEvent.click(screen.getByRole('button', { name: /^查看 / }));
    expect(screen.getByRole('button', { name: '展开品种与自选' })).toBeVisible();
    expect(screen.getByRole('button', { name: '收起依据' })).toHaveAttribute(
      'aria-expanded',
      'true',
    );
    expect(screen.getByRole('button', { name: '收起来源' })).toHaveAttribute(
      'aria-expanded',
      'true',
    );
    expect(service.calls.filter((url) => url.pathname.endsWith('/overview'))).toHaveLength(1);
  });
  it('resets history and its context when refreshing to a newly published snapshot', async () => {
    const service = createPublishedTestService();
    vi.stubGlobal('fetch', service.fetch);
    mount();
    fireEvent.click(await screen.findByRole('button', { name: '再加载 20 条观察' }));
    await waitFor(() =>
      expect(screen.getAllByRole('button', { name: '展开依据' })).toHaveLength(23),
    );
    service.state.useNewSnapshot = true;
    fireEvent.click(screen.getByRole('button', { name: '刷新品种' }));
    await waitFor(() =>
      expect(screen.getAllByRole('button', { name: '展开依据' })).toHaveLength(3),
    );
    expect(
      service.calls
        .filter((url) => /\/(bars|observations)$/.test(url.pathname))
        .at(-1)
        ?.searchParams.get('view_context'),
    ).toContain('snapshot-v2');
    fireEvent.click(screen.getAllByRole('button', { name: '展开依据' })[0]);
    expect(
      within(screen.getByRole('button', { name: '收起依据' }).closest('li')!).getByText(
        'snapshot-v2-observation-23',
      ),
    ).toBeVisible();
    expect(screen.queryByText('snapshot-v1-observation-23')).not.toBeInTheDocument();
  });
  it('cancels an old instrument curve and never displays its late error in the new identity', async () => {
    const first = publishedFixture('TEST:FIRST');
    const second = publishedFixture('TEST:SECOND');
    const service = createPublishedTestService([first, second]);
    let oldSignal: AbortSignal | null | undefined;
    let resolve: (value: Response) => void = () => {};
    vi.stubGlobal('fetch', (input: RequestInfo | URL, init?: RequestInit) => {
      if (decodeURIComponent(String(input)).includes('TEST:FIRST/bars')) {
        oldSignal = init?.signal;
        return new Promise<Response>((done) => {
          resolve = done;
        });
      }
      return service.fetch(input);
    });
    mount();
    await waitFor(() => expect(oldSignal).toBeDefined());
    fireEvent.click(screen.getByRole('button', { name: '展开品种与自选' }));
    fireEvent.click(
      screen.getByRole('button', {
        name: `查看 ${second.instrument.name} ${second.instrument.id}`,
      }),
    );
    await waitFor(() =>
      expect(screen.getByRole('heading', { name: second.instrument.name })).toBeVisible(),
    );
    expect(oldSignal?.aborted).toBe(true);
    resolve(new Response('{}', { status: 503 }));
    expect(await screen.findByRole('img', { name: '测试快照曲线' })).toBeVisible();
    expect(screen.queryByRole('heading', { name: '日线走势读取失败' })).not.toBeInTheDocument();
  });
  it('keeps collection status on the published page and isolates status and run failures', async () => {
    const service = createPublishedTestService();
    service.state.failCollection = true;
    service.state.failRuns = true;
    vi.stubGlobal('fetch', service.fetch);
    mount();
    await screen.findByRole('img', { name: '测试快照曲线' });
    const status = screen.getByRole('region', { name: '自动观察运行状态' });
    expect(await within(status).findByRole('button', { name: '重试运行状态' })).toBeVisible();
    expect(
      within(screen.getByRole('region', { name: '当前品种' })).getByText('2.430', {
        selector: 'strong',
      }),
    ).toBeVisible();
    expect(await screen.findByRole('img', { name: '测试快照曲线' })).toBeVisible();
    fireEvent.click(within(status).getByRole('button', { name: '展开运行信息' }));
    expect(await within(status).findByRole('button', { name: '重试任务记录' })).toBeVisible();
    expect(within(status).queryByText(/尚无运行记录/)).not.toBeInTheDocument();
    const overviewCount = service.calls.filter((url) => url.pathname.endsWith('/overview')).length;
    service.state.failCollection = false;
    service.state.failRuns = false;
    fireEvent.click(within(status).getByRole('button', { name: '重试运行状态' }));
    fireEvent.click(within(status).getByRole('button', { name: '重试任务记录' }));
    expect(await within(status).findByText('品种与日历待就绪')).toBeVisible();
    expect(await within(status).findByText(/尚无运行记录/)).toBeVisible();
    expect(service.calls.filter((url) => url.pathname.endsWith('/overview'))).toHaveLength(
      overviewCount,
    );
  });
  it('retains an explicitly dated published snapshot when overview refresh fails and can retry', async () => {
    const service = createPublishedTestService();
    vi.stubGlobal('fetch', service.fetch);
    mount();
    await screen.findByRole('img', { name: '测试快照曲线' });
    fireEvent.click((await screen.findAllByRole('button', { name: '展开依据' }))[0]);
    service.state.failOverview = true;
    fireEvent.click(screen.getByRole('button', { name: '刷新品种' }));
    expect(await screen.findByText('刷新失败，保留已发布快照')).toBeVisible();
    expect(screen.getByText(/尚未确认有无更新/)).toHaveTextContent(
      publishedFixture().overview.quote.trading_date,
    );
    expect(screen.getByRole('img', { name: '测试快照曲线' })).toBeVisible();
    expect(screen.getByRole('button', { name: '收起依据' })).toHaveAttribute(
      'aria-expanded',
      'true',
    );
    expect(screen.queryByText('真实行情还没有就绪')).not.toBeInTheDocument();
    service.state.failOverview = false;
    fireEvent.click(screen.getByRole('button', { name: '重试行情刷新' }));
    await waitFor(() =>
      expect(screen.queryByText('刷新失败，保留已发布快照')).not.toBeInTheDocument(),
    );
  });
  it('renders only public evidence refs in place, without executing text or exposing credentials', async () => {
    const fixture = publishedFixture();
    fixture.overview.provenance!.source_evidence!.evidence_refs.push(
      'javascript:alert(1)',
      '<img src=x onerror=alert(1)>',
      'https://user:secret@example.org',
    );
    Object.assign(fixture.overview.provenance!.source_evidence!, {
      password: 'never-display-this-field',
    });
    vi.stubGlobal('fetch', createPublishedTestService([fixture]).fetch);
    mount();
    fireEvent.click(await screen.findByRole('button', { name: '展开来源' }));
    const source = screen.getByRole('region', { name: '数据来源与版本' });
    const link = within(source).getByRole('link', { name: 'https://example.org/data/daily-bars' });
    expect(link).toHaveAttribute('href', 'https://example.org/data/daily-bars');
    expect(link).toHaveAttribute('rel', 'noopener noreferrer');
    expect(link).toHaveAttribute('referrerpolicy', 'no-referrer');
    expect(within(source).getByText('TEST:source-audit-v1')).toBeVisible();
    expect(within(source).getByText('javascript:alert(1)')).toBeVisible();
    expect(
      within(source).queryByRole('link', { name: 'javascript:alert(1)' }),
    ).not.toBeInTheDocument();
    expect(within(source).getByText('<img src=x onerror=alert(1)>')).toBeVisible();
    expect(within(source).getByText('含认证信息的引用已隐藏')).toBeVisible();
    expect(source.innerHTML).not.toContain('never-display-this-field');
    expect(source.innerHTML).not.toContain('user:secret');
  });
  it('labels missing public source references without inventing links or approvals', async () => {
    const fixture = publishedFixture();
    delete fixture.overview.provenance;
    vi.stubGlobal('fetch', createPublishedTestService([fixture]).fetch);
    mount();
    fireEvent.click(await screen.findByRole('button', { name: '展开来源' }));
    const source = screen.getByRole('region', { name: '数据来源与版本' });
    expect(within(source).getAllByText('来源未提供公开引用')).toHaveLength(2);
    expect(within(source).queryAllByRole('link')).toHaveLength(0);
    expect(await screen.findByText('品种与日历待就绪')).toBeVisible();
  });
});
