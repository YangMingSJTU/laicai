import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { App } from './App';
import { createTestService, jsonResponse } from './market/api.test-support';
import { accountFixture, accountList, accountService } from './execution/accounts.test-support';
import {
  createPredictionTestService,
  realPredictionFixture,
} from './strategies/prediction.test-support';
import { draftFixture, releaseFixture } from './strategies/strategy.test-support';
import { createPublishedTestService, publishedFixture } from './market/published.test-support';
import { FIXTURE_VERSION } from './market/fixtures';
import { EXPECTED_API_SCHEMA } from './platform/api-runtime';

const originalFetch = globalThis.fetch;
beforeEach(() => {
  window.history.replaceState(null, '', '/?page=market');
  sessionStorage.setItem('laicai.mode', '"demo"');
  vi.stubGlobal('fetch', vi.fn(createTestService().fetch));
});
afterEach(() => vi.stubGlobal('fetch', originalFetch));

vi.mock('./market/PriceChart', () => ({
  default: ({ viewIdentity }: { viewIdentity?: string }) => (
    <div role="img" aria-label="演示日线走势图" data-view-identity={viewIdentity} />
  ),
}));

function renderApp(
  client = new QueryClient({ defaultOptions: { queries: { retry: false, staleTime: Infinity } } }),
) {
  return render(
    <QueryClientProvider client={client}>
      <App />
    </QueryClientProvider>,
  );
}

describe('single-page market preview', () => {
  it('binds demo chart view identity to its fixture, asset, scenario and range, not MA', async () => {
    const user = userEvent.setup();
    renderApp();
    const identity = () => screen.getByRole('img', { name: '演示日线走势图' });
    expect(await screen.findByRole('img', { name: '演示日线走势图' })).toHaveAttribute(
      'data-view-identity',
      JSON.stringify(['demo', 'demo-stock', FIXTURE_VERSION, 'normal', '3m']),
    );
    await user.click(screen.getByRole('button', { name: '均线' }));
    expect(identity()).toHaveAttribute(
      'data-view-identity',
      JSON.stringify(['demo', 'demo-stock', FIXTURE_VERSION, 'normal', '3m']),
    );
    await user.click(screen.getByRole('button', { name: '1 年' }));
    await waitFor(() =>
      expect(identity()).toHaveAttribute(
        'data-view-identity',
        JSON.stringify(['demo', 'demo-stock', FIXTURE_VERSION, 'normal', '1y']),
      ),
    );
    await user.selectOptions(screen.getByLabelText('预览品种'), 'demo-etf');
    await waitFor(() =>
      expect(identity()).toHaveAttribute(
        'data-view-identity',
        JSON.stringify(['demo', 'demo-etf', FIXTURE_VERSION, 'normal', '1y']),
      ),
    );
    await user.click(screen.getByRole('button', { name: '预览设置' }));
    await user.selectOptions(screen.getByLabelText('演示状态'), 'insufficient');
    await waitFor(() =>
      expect(identity()).toHaveAttribute(
        'data-view-identity',
        JSON.stringify(['demo', 'demo-etf', FIXTURE_VERSION, 'insufficient', '1y']),
      ),
    );
  });
  it('mounts an idle API diagnostic only in settings without changing the page or data mode', async () => {
    const service = createTestService();
    const fetcher = vi.fn((input: RequestInfo | URL, init?: RequestInit) => {
      if (String(input) === '/api/v1/runtime')
        return Promise.resolve(
          new Response(
            JSON.stringify({
              contract: 'local-runtime/v2',
              scope: 'api_process',
              schema_revision: EXPECTED_API_SCHEMA,
              source_fingerprint: 'a'.repeat(64),
              database_target_fingerprint: 'b'.repeat(64),
              access_policy_fingerprint: 'c'.repeat(64),
              api_instance_id: '12345678-1234-4234-8234-123456789abc',
              started_at: '2026-10-21T01:02:03Z',
            }),
            { headers: { 'Content-Type': 'application/json', 'Cache-Control': 'no-store' } },
          ),
        );
      return service.fetch(input, init);
    });
    vi.stubGlobal('fetch', fetcher);
    const user = userEvent.setup();
    renderApp();
    await screen.findByText('42.60');
    const calls = () => fetcher.mock.calls.filter(([url]) => String(url) === '/api/v1/runtime');
    expect(calls()).toHaveLength(0);
    expect(screen.queryByRole('region', { name: 'API连接诊断' })).not.toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: '预览设置' }));
    expect(screen.getByRole('region', { name: 'API连接诊断' })).toBeVisible();
    expect(calls()).toHaveLength(0);
    await user.click(screen.getByRole('button', { name: '核对API版本' }));
    await screen.findByText('API结构版本一致');
    expect(calls()).toHaveLength(1);
    expect(screen.getByLabelText('数据模式')).toHaveValue('demo');
    expect(screen.getByText('42.60')).toBeVisible();
    await user.click(screen.getByRole('button', { name: '预览设置' }));
    await user.click(screen.getByRole('button', { name: '预览设置' }));
    expect(
      within(screen.getByRole('region', { name: 'API连接诊断' })).getByRole('status'),
    ).toHaveTextContent('尚未核对');
    expect(calls()).toHaveLength(1);
  });
  it('shows the quote, useful summaries and records without secondary detail pages', async () => {
    renderApp();
    expect(await screen.findByText('42.60')).toBeVisible();
    expect(screen.getByRole('heading', { name: '公司概览' })).toBeVisible();
    expect(await screen.findByText('每 10 股派 5.63 元')).toBeVisible();
    expect(screen.getByRole('link', { name: '分红记录' })).toHaveAttribute(
      'href',
      '#distributions',
    );
    expect(screen.getAllByRole('button', { name: '查看依据' })).toHaveLength(3);
  });
  it('appends twenty observations and keeps an expanded row in place', async () => {
    const user = userEvent.setup();
    renderApp();
    const buttons = await screen.findAllByRole('button', { name: '查看依据' });
    await user.click(buttons[0]);
    expect(screen.getByText(/snapshot:/)).toBeVisible();
    await user.click(screen.getByRole('button', { name: /展开更多观察记录/ }));
    await waitFor(() =>
      expect(screen.getAllByRole('button', { name: '查看依据' })).toHaveLength(22),
    );
    expect(screen.getByRole('button', { name: '收起依据' })).toHaveAttribute(
      'aria-expanded',
      'true',
    );
  });
  it('switches to ETF fields and reports unknown distributions instead of zero', async () => {
    const user = userEvent.setup();
    renderApp();
    await user.click(screen.getByRole('button', { name: '1 年' }));
    await user.selectOptions(screen.getByLabelText('预览品种'), 'demo-etf');
    expect(await screen.findByText('4.260')).toBeVisible();
    expect(screen.queryByText('总市值')).not.toBeInTheDocument();
    expect(screen.queryByText('市盈率 TTM')).not.toBeInTheDocument();
    expect(screen.getByRole('button', { name: '1 年' })).toHaveAttribute('aria-pressed', 'true');
    expect(screen.getByRole('heading', { name: '基金概览' })).toBeVisible();
    expect(screen.getByRole('heading', { name: '分配覆盖尚未验证' })).toBeVisible();
  });
  it('isolates real mode without any demo prices or dividend records', async () => {
    const user = userEvent.setup();
    renderApp();
    await screen.findByText('42.60');
    await user.click(screen.getByRole('button', { name: '预览设置' }));
    await user.selectOptions(screen.getByLabelText('数据模式'), 'real');
    expect(await screen.findByRole('heading', { name: '真实行情还没有就绪' })).toBeVisible();
    expect(screen.queryByText('42.60')).not.toBeInTheDocument();
    expect(screen.queryByText('每 10 股派 5.63 元')).not.toBeInTheDocument();
  });
  it('restores market range and expansion after visiting the strategy', async () => {
    const user = userEvent.setup();
    renderApp();
    await screen.findByText('42.60');
    await user.click(screen.getByRole('button', { name: '1 年' }));
    await user.click(await screen.findByRole('button', { name: '展开完整简介' }));
    await user.click(screen.getByRole('button', { name: '查看策略' }));
    expect(screen.getByRole('heading', { name: '让每一次判断，都有依据。' })).toBeVisible();
    await user.click(screen.getByRole('button', { name: /返回 示例股份 行情/ }));
    expect(screen.getByRole('button', { name: '1 年' })).toHaveAttribute('aria-pressed', 'true');
    expect(screen.getByRole('button', { name: '收起完整简介' })).toHaveAttribute(
      'aria-expanded',
      'true',
    );
  });
  it('keeps a failed dividend section local and allows retry', async () => {
    const user = userEvent.setup();
    renderApp();
    await screen.findByText('42.60');
    await user.click(screen.getByRole('button', { name: '预览设置' }));
    await user.selectOptions(screen.getByLabelText('演示状态'), 'error');
    expect(screen.getByRole('heading', { name: '分红资料暂时无法获取' })).toBeVisible();
    expect(await screen.findByText('42.60')).toBeVisible();
    await user.click(screen.getByRole('button', { name: '重试此区块' }));
    expect(await screen.findByText('每 10 股派 5.63 元')).toBeVisible();
  });
  it('keeps the simulation unenabled and does not display account returns', async () => {
    const user = userEvent.setup();
    renderApp();
    await user.click(
      within(screen.getByRole('navigation', { name: '主导航' })).getByRole('button', {
        name: '模拟盘',
      }),
    );
    expect(screen.getByRole('heading', { name: '模拟盘正在等待前置能力' })).toBeVisible();
    expect(screen.queryByRole('button', { name: /创建账户/ })).not.toBeInTheDocument();
  });
  it('recovers from invalid stored asset and preference shapes', async () => {
    sessionStorage.setItem('laicai.asset', '"invalid-id"');
    sessionStorage.setItem('laicai.preferences', '{}');
    renderApp();
    expect(await screen.findByText('42.60')).toBeVisible();
  });
});

describe('canonical exact prediction app navigation', () => {
  const releaseId = '10000000-0000-4000-8000-000000000001';
  const query = `page=strategies&prediction_release=${releaseId}&prediction_scope=formal&prediction_mode=fixture`;
  function focusService(service = createPredictionTestService()) {
    const fetcher = vi.fn((input: RequestInfo | URL, init?: RequestInit) => {
      const url = new URL(String(input), 'http://localhost');
      const target = service.state.releases.find(
        (release) => url.pathname === `/api/v1/strategies/releases/${release.id}`,
      );
      return target ? Promise.resolve(jsonResponse(target)) : service.fetch(input, init);
    });
    vi.stubGlobal('fetch', fetcher);
    return { service, fetcher };
  }
  it.each(['demo', 'real'] as const)(
    'opens explicit fixture prediction focus in global %s without switching mode',
    async (mode) => {
      sessionStorage.setItem('laicai.mode', JSON.stringify(mode));
      window.history.replaceState(null, '', `/?${query}`);
      const { fetcher } = focusService();
      renderApp();
      await screen.findByText('52.38%');
      expect(screen.getByRole('region', { name: '策略预测记录' })).toBeVisible();
      expect(
        screen.getByRole('navigation', { name: '主导航' }).querySelectorAll('button'),
      ).toHaveLength(4);
      expect(sessionStorage.getItem('laicai.mode')).toBe(JSON.stringify(mode));
      expect(screen.queryByRole('heading', { name: '策略工作区' })).not.toBeInTheDocument();
      expect(
        fetcher.mock.calls
          .filter(([input]) => String(input).includes('/api/v1/strategies'))
          .map(([input]) => String(input)),
      ).toEqual([`/api/v1/strategies/releases/${releaseId}`]);
      const alerts = fetcher.mock.calls.filter(([input]) =>
        String(input).includes('/system/alerts'),
      );
      expect(
        alerts.every(
          ([input]) =>
            new URL(String(input), 'http://localhost').searchParams.get('scope') ===
            (mode === 'demo' ? 'fixture' : 'real'),
        ),
      ).toBe(true);
      expect(fetcher.mock.calls.every(([, init]) => !init?.method || init.method === 'GET')).toBe(
        true,
      );
    },
  );
  it.each([
    `page=strategies&prediction_release=${releaseId}`,
    `page=strategies&prediction_scope=formal&prediction_mode=fixture`,
    `${query}&prediction_release=${releaseId}`,
    `${query}&prediction_scope=backfill`,
    `${query}&prediction_mode=real`,
    `${query}&page=strategies`,
    query.replace(releaseId, '10000000-0000-4000-8000-00000000000A'),
    query.replace('prediction_scope=formal', 'prediction_scope=other'),
    query.replace('prediction_mode=fixture', 'prediction_mode=unknown'),
  ])('rejects invalid or ambiguous focus before reading any strategy (%s)', async (params) => {
    window.history.replaceState(null, '', `/?${params}`);
    const { fetcher } = focusService();
    renderApp();
    await screen.findByRole('heading', { name: '预测记录链接无效' });
    expect(
      fetcher.mock.calls.some(([input]) =>
        /\/api\/v1\/(strategies|predictions)/.test(String(input)),
      ),
    ).toBe(false);
    expect(
      screen.queryByRole('heading', { name: '让每一次判断，都有依据。' }),
    ).not.toBeInTheDocument();
  });
  it('does not read real predictions from a real target while global mode is demo', async () => {
    window.history.replaceState(
      null,
      '',
      `/?${query.replace('prediction_mode=fixture', 'prediction_mode=real')}`,
    );
    const { fetcher } = focusService();
    renderApp();
    await screen.findByRole('heading', { name: '预测链接与当前模式不匹配' });
    expect(
      fetcher.mock.calls.some(([input]) =>
        /\/api\/v1\/(strategies|predictions)/.test(String(input)),
      ),
    ).toBe(false);
    expect(sessionStorage.getItem('laicai.mode')).toBe('"demo"');
  });
  it('allows explicit real-compatible prediction focus without changing global mode', async () => {
    sessionStorage.setItem('laicai.mode', '"real"');
    window.history.replaceState(
      null,
      '',
      `/?${query.replace('prediction_mode=fixture', 'prediction_mode=real')}`,
    );
    // A distinct postreview wire fixture; never relabel the September TEST history.
    focusService(createPredictionTestService(realPredictionFixture()));
    renderApp();
    await screen.findByText('52.38%');
    expect(screen.getByText('真实行情 · 正式预测范围')).toBeVisible();
    expect(sessionStorage.getItem('laicai.mode')).toBe('"real"');
  });
  it('restores exact fixed scope on popstate and returns through the existing strategy navigation', async () => {
    window.history.replaceState(null, '', '/?page=strategies');
    const { service } = focusService();
    renderApp();
    await screen.findByRole('heading', { name: '让每一次判断，都有依据。' });
    window.history.pushState(null, '', `/?${query}`);
    fireEvent.popState(window);
    await screen.findByText('52.38%');
    window.history.pushState(
      null,
      '',
      `/?${query.replace('prediction_scope=formal', 'prediction_scope=backfill')}`,
    );
    fireEvent.popState(window);
    await screen.findByText('100.00%');
    expect(screen.queryByText('52.38%')).not.toBeInTheDocument();
    expect(service.calls.at(-1)?.scope).toBe('backfill');
    expect(screen.getByRole('link', { name: '返回策略工作区' })).toHaveAttribute(
      'href',
      '/?page=strategies',
    );
    await userEvent.click(
      within(screen.getByRole('navigation', { name: '主导航' })).getByRole('button', {
        name: '策略',
      }),
    );
    await screen.findByRole('heading', { name: '让每一次判断，都有依据。' });
    expect(window.location.search).toBe('?page=strategies');
  });
  it('aborts a pending exact-focus read when popstate removes the target and never opens an editor from its late result', async () => {
    window.history.replaceState(null, '', `/?${query}`);
    const { service } = focusService();
    let resolve!: (response: Response) => void;
    const pending = new Promise<Response>((done) => {
      resolve = done;
    });
    let signal: AbortSignal | null | undefined;
    const fallback = service.fetch;
    vi.stubGlobal(
      'fetch',
      vi.fn((input: RequestInfo | URL, init?: RequestInit) => {
        if (String(input) === `/api/v1/strategies/releases/${releaseId}`) {
          signal = init?.signal;
          return pending;
        }
        return fallback(input, init);
      }),
    );
    renderApp();
    await screen.findByRole('heading', { name: '正在读取指定策略版本' });
    window.history.pushState(null, '', '/?page=strategies');
    fireEvent.popState(window);
    await screen.findByRole('heading', { name: '让每一次判断，都有依据。' });
    expect(signal?.aborted).toBe(true);
    await act(async () => {
      resolve(jsonResponse(service.release));
    });
    expect(screen.queryByRole('region', { name: '策略预测记录' })).not.toBeInTheDocument();
    expect(service.calls).toHaveLength(0);
  });
});

describe('current simulation app', () => {
  const accountId = 'b1234567-1234-1234-1234-123456789abc';
  function fixtureAccountService() {
    const accounts = accountService([accountFixture(accountId)]);
    const market = createTestService();
    const fetcher = vi.fn((input: RequestInfo | URL, init?: RequestInit) => {
      const url = new URL(String(input), 'http://localhost');
      return url.pathname.startsWith('/api/v1/simulations/accounts')
        ? accounts.fetch(input, init)
        : market.fetch(input, init);
    });
    vi.stubGlobal('fetch', fetcher);
    return fetcher;
  }
  it('opens an explicit canonical TEST account link in demo without switching global mode or scope', async () => {
    window.history.replaceState(
      {},
      '',
      `/?page=simulation&simulation_scope=fixture&account=${accountId}`,
    );
    const fetcher = fixtureAccountService();
    renderApp();
    expect(await screen.findByRole('heading', { name: '账户与订单' })).toBeVisible();
    expect(await screen.findByText('TEST 隔离验收账户 · 合成数据')).toBeVisible();
    expect(await screen.findByRole('heading', { name: '趋势观察 · 隔离验收' })).toBeVisible();
    expect(sessionStorage.getItem('laicai.mode')).toBe('"demo"');
    expect(
      screen.queryByRole('heading', { name: '模拟盘正在等待前置能力' }),
    ).not.toBeInTheDocument();
    const scoped = fetcher.mock.calls.filter(([input]) =>
      /\/system\/(alerts|scans)|\/simulations\/accounts/.test(String(input)),
    );
    expect(scoped.length).toBeGreaterThan(0);
    expect(
      scoped.every(
        ([input, init]) =>
          new URL(String(input), 'http://localhost').searchParams.get('scope') === 'fixture' &&
          (!init?.method || init.method === 'GET'),
      ),
    ).toBe(true);
  });
  it.each([
    '&account=not-canonical',
    `&account=${accountId.toUpperCase()}`,
    `&account=${accountId}&account=${accountId}`,
    `&account=${accountId}&simulation_scope=real`,
    '',
  ])('keeps other demo simulation entries unchanged (%s)', async (extra) => {
    window.history.replaceState({}, '', `/?page=simulation&simulation_scope=fixture${extra}`);
    const fetcher = fixtureAccountService();
    renderApp();
    expect(await screen.findByRole('heading', { name: '模拟盘正在等待前置能力' })).toBeVisible();
    expect(
      fetcher.mock.calls.some(([input]) => String(input).includes('/simulations/accounts')),
    ).toBe(false);
  });
  it('responds to a same-page history change into an explicit fixture account without enabling real mode', async () => {
    window.history.replaceState({}, '', '/?page=simulation');
    fixtureAccountService();
    renderApp();
    await screen.findByRole('heading', { name: '模拟盘正在等待前置能力' });
    window.history.pushState(
      {},
      '',
      `/?page=simulation&simulation_scope=fixture&account=${accountId}`,
    );
    fireEvent.popState(window);
    expect(await screen.findByRole('heading', { name: '账户与订单' })).toBeVisible();
    expect(await screen.findByText('TEST 隔离验收账户 · 合成数据')).toBeVisible();
    expect(sessionStorage.getItem('laicai.mode')).toBe('"demo"');
  });
  it.each(['', '&simulation_source=product'])(
    'uses the current account workspace and never a historical gateway (%s)',
    async (extraQuery) => {
      sessionStorage.setItem('laicai.mode', '"real"');
      window.history.replaceState(
        {},
        '',
        `/?page=simulation&simulation_scope=fixture${extraQuery}`,
      );
      const market = createTestService();
      const fetcher = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
        const url = new URL(String(input), 'http://localhost');
        if (url.pathname === '/api/v1/simulations/accounts')
          return jsonResponse(accountList([], 'fixture'));
        return market.fetch(input, init);
      });
      vi.stubGlobal('fetch', fetcher);
      renderApp();
      expect(await screen.findByText('尚无 TEST 验收账户')).toBeVisible();
      expect(screen.getByRole('heading', { name: '账户与订单' })).toBeVisible();
      expect(screen.queryByRole('group', { name: '切换账户来源' })).not.toBeInTheDocument();
      expect(screen.queryByRole('button', { name: 'Product TEST · 只读' })).not.toBeInTheDocument();
      expect(screen.queryByRole('button', { name: '查看运行版本' })).not.toBeInTheDocument();
      expect(
        fetcher.mock.calls.some(([input]) =>
          String(input).startsWith('/api/v1/simulations/accounts?'),
        ),
      ).toBe(true);
      expect(
        fetcher.mock.calls.some(([input]) =>
          String(input).includes('/simulations/product-accounts'),
        ),
      ).toBe(false);
      expect(fetcher.mock.calls.every(([, init]) => !init?.method || init.method === 'GET')).toBe(
        true,
      );
      await userEvent.click(
        within(screen.getByRole('navigation', { name: '主导航' })).getByRole('button', {
          name: '市场',
        }),
      );
      expect(await screen.findByRole('heading', { name: '真实行情还没有就绪' })).toBeVisible();
    },
  );
});

describe('exact strategy context app navigation', () => {
  const releaseId = '10000000-0000-4000-8000-000000000001';
  const accountId = 'b1234567-1234-1234-1234-123456789abc';
  const releaseQuery = `page=strategies&release=${releaseId}&release_scope=fixture&release_instrument=TEST%3Acontext`;
  const context = `v1:${'a'.repeat(64)}:none:24`;
  const marketQuery = `page=strategies&market_strategy=ma-5-20&market_instrument=TEST%3ASNAPSHOT&market_mode=fixture&market_context=${encodeURIComponent(context)}`;
  function contextService(instrumentId = 'TEST:context') {
    const market = createTestService();
    const frozen = releaseFixture(draftFixture());
    frozen.config.name = '账户原发布上下文';
    frozen.config.instrument_ids = [instrumentId];
    frozen.strategy_version_id = `strategy:${frozen.draft_id}:v${frozen.version}`;
    const fetcher = vi.fn((input: RequestInfo | URL, init?: RequestInit) => {
      const url = new URL(String(input), 'http://localhost');
      if (url.pathname === `/api/v1/strategies/releases/${releaseId}`) {
        if ((init?.method ?? 'GET') !== 'GET' || url.search || init?.body)
          throw new Error('Only the exact release GET is allowed');
        return Promise.resolve(jsonResponse(frozen));
      }
      const result = new RegExp(
        `^/api/v1/strategies/releases/${releaseId}/(runtime|observations|accounts|backtests)$`,
      ).exec(url.pathname);
      if (result) {
        const scope = instrumentId.startsWith('TEST:') ? 'fixture' : 'real';
        const expected =
          result[1] === 'runtime'
            ? {}
            : result[1] === 'observations'
              ? { limit: '20' }
              : {
                  scope,
                  instrument_id: instrumentId,
                  limit: '20',
                  ...(result[1] === 'accounts' ? { include_archived: 'true' } : {}),
                };
        if (
          (init?.method ?? 'GET') !== 'GET' ||
          init?.body ||
          url.searchParams.size !== Object.keys(expected).length ||
          Object.entries(expected).some(([key, value]) => url.searchParams.get(key) !== value)
        )
          throw new Error('Only the exact readonly result GET and closed query are allowed');
        // These navigation tests have no result source. Never return the market
        // placeholder as a successful research/financial response.
        return Promise.resolve(
          jsonResponse({ detail: { code: 'READONLY_RESULTS_NOT_AVAILABLE' } }, 404),
        );
      }
      if (url.pathname === '/api/v1/strategies/ma-5-20') {
        const selectedContext = url.searchParams.get('context');
        const instrumentId = url.searchParams.get('instrument_id');
        const selectedId = selectedContext?.split(':')[2];
        return Promise.resolve(
          jsonResponse({
            contract: 'fixed-market-strategy/v1',
            id: 'ma-5-20',
            strategy_version_id: 'ma-5-20/v1',
            instrument_id: instrumentId,
            data_mode: url.searchParams.get('data_mode'),
            state: selectedContext ? 'observed' : 'rules_only',
            view_context: selectedContext
              ? {
                  id: selectedContext,
                  instrument_id: instrumentId,
                  snapshot_id: 'a'.repeat(64),
                  quote_cutoff: '2026-09-16T07:30:00Z',
                  strategy_result_id: selectedId === 'none' ? null : selectedId,
                }
              : null,
            observation:
              selectedId && selectedId !== 'none'
                ? {
                    id: selectedId,
                    strategy_version_id: 'ma-5-20/v1',
                    kind: 'formal',
                    status: 'bullish',
                    reason_code: null,
                    decision_date: '2026-09-16',
                    observed_at: '2026-09-16T08:00:00Z',
                    ma5: '2.4',
                    ma20: '2.3',
                    snapshot_id: 'a'.repeat(64),
                    input_hash: 'b'.repeat(64),
                    run_id: releaseId,
                    attempt: 1,
                    revises_id: null,
                  }
                : null,
            parameters: { fast_period: 5, slow_period: 20 },
            price_basis: 'unadjusted',
            rule: 'MA5 高于 MA20 时偏多，其余中性。',
            output_type: 'trend_observation',
            limitations: ['所选历史依据，不代表账户收益。'],
          }),
        );
      }
      return market.fetch(input, init);
    });
    vi.stubGlobal('fetch', fetcher);
    return fetcher;
  }
  const strategyCalls = (fetcher: ReturnType<typeof contextService>) =>
    fetcher.mock.calls.filter(([input]) =>
      /\/api\/v1\/(strategies|predictions)/.test(String(input)),
    );
  async function expectExactReleaseReads(
    fetcher: ReturnType<typeof contextService>,
    instrumentId: string,
    scope: 'real' | 'fixture',
  ) {
    await waitFor(() => expect(strategyCalls(fetcher)).toHaveLength(5));
    const expected = new Map<string, Record<string, string>>([
      [`/api/v1/strategies/releases/${releaseId}`, {}],
      [`/api/v1/strategies/releases/${releaseId}/runtime`, {}],
      [`/api/v1/strategies/releases/${releaseId}/observations`, { limit: '20' }],
      [
        `/api/v1/strategies/releases/${releaseId}/accounts`,
        { scope, instrument_id: instrumentId, limit: '20', include_archived: 'true' },
      ],
      [
        `/api/v1/strategies/releases/${releaseId}/backtests`,
        { scope, instrument_id: instrumentId, limit: '20' },
      ],
    ]);
    const seen = new Set<string>();
    for (const [input, init] of strategyCalls(fetcher)) {
      const url = new URL(String(input), 'http://localhost');
      expect(init?.method ?? 'GET').toBe('GET');
      expect(init?.body).toBeUndefined();
      expect(expected.has(url.pathname)).toBe(true);
      expect(seen.has(url.pathname)).toBe(false);
      seen.add(url.pathname);
      expect(url.searchParams.size).toBe(Object.keys(expected.get(url.pathname)!).length);
      expect(Object.fromEntries(url.searchParams)).toEqual(expected.get(url.pathname));
    }
    expect(seen).toEqual(new Set(expected.keys()));
    expect(screen.queryByRole('heading', { name: '策略工作区' })).not.toBeInTheDocument();
    expect(screen.queryByRole('textbox', { name: '策略名称' })).not.toBeInTheDocument();
  }
  it('rejects the old incomplete release link instead of silently opening another strategy', async () => {
    window.history.replaceState(
      null,
      '',
      '/?page=strategies&release=10000000-0000-4000-8000-000000000001',
    );
    const fetcher = vi.fn(createTestService().fetch);
    vi.stubGlobal('fetch', fetcher);
    renderApp();
    expect(await screen.findByRole('heading', { name: '策略上下文链接无效' })).toBeVisible();
    expect(
      screen.queryByRole('heading', { name: '让每一次判断，都有依据。' }),
    ).not.toBeInTheDocument();
    expect(
      fetcher.mock.calls.some(([input]) =>
        /\/api\/v1\/(strategies|predictions)/.test(String(input)),
      ),
    ).toBe(false);
  });
  it.each([
    `${releaseQuery}&release=${releaseId}`,
    `${releaseQuery}&release_scope=real`,
    `${releaseQuery}&release_instrument=TEST%3Aother`,
    `${releaseQuery}&strategy_from=market&strategy_from=simulation`,
    `${releaseQuery}&strategy_from=unknown`,
    `${releaseQuery}&strategy_from=`,
    `${releaseQuery}&page=strategies`,
    `${releaseQuery}&market_strategy=ma-5-20`,
    `${releaseQuery}&prediction_release=${releaseId}&prediction_scope=formal&prediction_mode=fixture`,
    releaseQuery.replace('release_scope=fixture', 'release_scope=real'),
    releaseQuery.replace('TEST%3Acontext', 'XSHG%3A510300'),
    releaseQuery.replace(releaseId, releaseId.toUpperCase().replace('1', 'A')),
    `${marketQuery}&market_context=${encodeURIComponent(context)}`,
    marketQuery.replace('market_mode=fixture', 'market_mode=other'),
    marketQuery.replace(encodeURIComponent(context), 'empty%3AXSHG%3A510300'),
    marketQuery.replace('market_strategy=ma-5-20', 'market_strategy=dual-ma'),
    marketQuery.replace('TEST%3ASNAPSHOT', 'XSHG%3A510300'),
    'page=strategies&market_instrument=XSHG%3A510300&market_mode=real',
  ])(
    'rejects ambiguous or incomplete exact targets before reading strategies (%s)',
    async (query) => {
      window.history.replaceState(null, '', `/?${query}`);
      const fetcher = contextService();
      renderApp();
      await screen.findByRole('heading', { name: '策略上下文链接无效' });
      expect(strategyCalls(fetcher)).toHaveLength(0);
      expect(screen.queryByRole('heading', { name: '策略工作区' })).not.toBeInTheDocument();
    },
  );
  it.each(['demo', 'real'] as const)(
    'opens the exact TEST release in global %s without selecting a draft or changing mode',
    async (mode) => {
      sessionStorage.setItem('laicai.mode', JSON.stringify(mode));
      window.history.replaceState(null, '', `/?${releaseQuery}`);
      const fetcher = contextService();
      renderApp();
      expect(await screen.findByRole('heading', { name: '账户原发布上下文' })).toBeVisible();
      await expectExactReleaseReads(fetcher, 'TEST:context', 'fixture');
      expect(screen.queryByRole('textbox', { name: '策略名称' })).not.toBeInTheDocument();
      expect(sessionStorage.getItem('laicai.mode')).toBe(JSON.stringify(mode));
    },
  );
  it.each([
    `page=strategies&release=${releaseId}&release_scope=real&release_instrument=XSHG%3A510300`,
    'page=strategies&market_strategy=ma-5-20&market_instrument=XSHG%3A510300&market_mode=real',
  ])('rejects real exact targets in demo without switching mode (%s)', async (query) => {
    window.history.replaceState(null, '', `/?${query}`);
    const fetcher = contextService();
    renderApp();
    await screen.findByRole('heading', { name: '策略链接与当前模式不匹配' });
    expect(strategyCalls(fetcher)).toHaveLength(0);
    expect(sessionStorage.getItem('laicai.mode')).toBe('"demo"');
  });
  it('reads an explicit real release only when global real mode already matches', async () => {
    sessionStorage.setItem('laicai.mode', '"real"');
    window.history.replaceState(
      null,
      '',
      `/?page=strategies&release=${releaseId}&release_scope=real&release_instrument=XSHG%3A510300`,
    );
    const fetcher = contextService('XSHG:510300');
    renderApp();
    expect(await screen.findByRole('heading', { name: '账户原发布上下文' })).toBeVisible();
    expect(screen.getByText('真实范围 · 精确发布只读')).toBeVisible();
    await expectExactReleaseReads(fetcher, 'XSHG:510300', 'real');
    expect(sessionStorage.getItem('laicai.mode')).toBe('"real"');
  });
  it('aborts a pending release on popstate and does not revive it over the next exact market target', async () => {
    window.history.replaceState(null, '', `/?${releaseQuery}`);
    const fallback = contextService();
    let resolve!: (response: Response) => void;
    const pending = new Promise<Response>((done) => {
      resolve = done;
    });
    let signal: AbortSignal | null | undefined;
    vi.stubGlobal('fetch', (input: RequestInfo | URL, init?: RequestInit) => {
      if (String(input) === `/api/v1/strategies/releases/${releaseId}`) {
        signal = init?.signal;
        return pending;
      }
      return fallback(input, init);
    });
    renderApp();
    await screen.findByRole('heading', { name: '正在读取指定发布版本' });
    window.history.pushState(null, '', `/?${marketQuery}`);
    fireEvent.popState(window);
    await screen.findByText('MA5 高于 MA20 时偏多，其余中性。');
    expect(signal?.aborted).toBe(true);
    const late = releaseFixture(draftFixture());
    late.config.name = '迟到的旧发布';
    await act(async () => {
      resolve(jsonResponse(late));
    });
    expect(screen.queryByRole('heading', { name: '迟到的旧发布' })).not.toBeInTheDocument();
    expect(screen.getByRole('heading', { name: '双均线趋势观察' })).toBeVisible();
  });
  it('opens the fixed market rule with its exact TEST fixture context', async () => {
    window.history.replaceState(null, '', `/?${marketQuery}`);
    const fetcher = contextService();
    renderApp();
    expect(await screen.findByText('MA5 高于 MA20 时偏多，其余中性。')).toBeVisible();
    const calls = strategyCalls(fetcher);
    expect(calls).toHaveLength(1);
    const params = new URL(String(calls[0][0]), 'http://localhost').searchParams;
    expect(params.get('context')).toBe(context);
    expect(params.get('data_mode')).toBe('fixture');
    expect(params.get('instrument_id')).toBe('TEST:SNAPSHOT');
    expect(sessionStorage.getItem('laicai.mode')).toBe('"demo"');
  });
  it('allows fixture rules-only for a configured non-TEST market without reading an observation', async () => {
    window.history.replaceState(
      null,
      '',
      '/?page=strategies&market_strategy=ma-5-20&market_instrument=XSHG%3A510300&market_mode=fixture',
    );
    const fetcher = contextService();
    renderApp();
    await screen.findByText('MA5 高于 MA20 时偏多，其余中性。');
    const params = new URL(String(strategyCalls(fetcher)[0][0]), 'http://localhost').searchParams;
    expect(params.get('instrument_id')).toBe('XSHG:510300');
    expect(params.get('data_mode')).toBe('fixture');
    expect(params.has('context')).toBe(false);
  });
  it('returns an exact release to its original account URL without deleting list context or enabling real mode', async () => {
    const accounts = accountService([accountFixture(accountId)]);
    const list = await accounts
      .fetch('/api/v1/simulations/accounts?scope=fixture&include_archived=true')
      .then((response) => response.json());
    window.history.replaceState(
      null,
      '',
      `/?${releaseQuery}&strategy_from=simulation&simulation_scope=fixture&account=${accountId}&include_archived=1&accounts_context=${encodeURIComponent(list.context)}`,
    );
    const fallback = contextService();
    vi.stubGlobal('fetch', (input: RequestInfo | URL, init?: RequestInit) =>
      String(input).startsWith('/api/v1/simulations/accounts')
        ? accounts.fetch(input, init)
        : fallback(input, init),
    );
    renderApp();
    await screen.findByRole('heading', { name: '账户原发布上下文' });
    fireEvent.click(screen.getByRole('button', { name: '返回上一页' }));
    expect(await screen.findByRole('heading', { name: '账户与订单' })).toBeVisible();
    expect(await screen.findByRole('heading', { name: '趋势观察 · 隔离验收' })).toBeVisible();
    const params = new URLSearchParams(window.location.search);
    expect(Object.fromEntries(params)).toEqual({
      page: 'simulation',
      simulation_scope: 'fixture',
      account: accountId,
      include_archived: '1',
      accounts_context: list.context,
    });
    expect(sessionStorage.getItem('laicai.mode')).toBe('"demo"');
  });
  it('restores exact targets on same-page popstate and ordinary navigation clears every focus field', async () => {
    window.history.replaceState(null, '', `/?${releaseQuery}`);
    const fetcher = contextService();
    renderApp();
    await screen.findByRole('heading', { name: '账户原发布上下文' });
    window.history.pushState(null, '', `/?${marketQuery}`);
    fireEvent.popState(window);
    await screen.findByText('MA5 高于 MA20 时偏多，其余中性。');
    expect(screen.queryByRole('heading', { name: '账户原发布上下文' })).not.toBeInTheDocument();
    window.history.pushState(
      null,
      '',
      `/?${releaseQuery}&market_strategy=ma-5-20&market_instrument=XSHG%3A510300&market_mode=fixture&market_context=${encodeURIComponent(context)}&prediction_release=${releaseId}&prediction_scope=formal&prediction_mode=fixture&account=${accountId}`,
    );
    fireEvent.popState(window);
    await screen.findByRole('heading', { name: '策略上下文链接无效' });
    fireEvent.click(
      within(screen.getByRole('navigation', { name: '主导航' })).getByRole('button', {
        name: '策略',
      }),
    );
    expect(await screen.findByRole('heading', { name: '让每一次判断，都有依据。' })).toBeVisible();
    expect(Object.fromEntries(new URLSearchParams(window.location.search))).toEqual({
      page: 'strategies',
      account: accountId,
    });
    expect(strategyCalls(fetcher).every(([, init]) => !init?.method || init.method === 'GET')).toBe(
      true,
    );
  });
  it('opens an unpublished real-market rule then restores the existing market selection and discovery state', async () => {
    sessionStorage.setItem('laicai.mode', '"real"');
    const fetcher = contextService();
    renderApp();
    fireEvent.click(await screen.findByRole('button', { name: '展开品种与自选' }));
    fireEvent.change(screen.getByLabelText('搜索代码或名称'), { target: { value: '510300' } });
    fireEvent.click(await screen.findByRole('button', { name: '查看策略规则' }));
    await screen.findByText('MA5 高于 MA20 时偏多，其余中性。');
    const params = new URLSearchParams(window.location.search);
    expect(params.get('market_instrument')).toBe('XSHG:510300');
    expect(params.get('market_mode')).toBe('real');
    expect(params.has('market_context')).toBe(false);
    fireEvent.click(screen.getByRole('button', { name: '返回当前品种' }));
    expect(screen.getByLabelText('搜索代码或名称')).toHaveValue('510300');
    expect(strategyCalls(fetcher)).toHaveLength(1);
  });
  it('returns a market strategy CTA to market even when its URL retains an unrelated old account', async () => {
    sessionStorage.setItem('laicai.mode', '"real"');
    window.history.replaceState(
      null,
      '',
      `/?page=market&account=${accountId}&simulation_scope=fixture&include_archived=1&accounts_context=retained-list`,
    );
    const fetcher = contextService();
    renderApp();
    fireEvent.click(await screen.findByRole('button', { name: '查看策略规则' }));
    await screen.findByText('MA5 高于 MA20 时偏多，其余中性。');
    expect(new URLSearchParams(window.location.search).get('strategy_from')).toBe('market');
    fireEvent.click(screen.getByRole('button', { name: '返回当前品种' }));
    expect(Object.fromEntries(new URLSearchParams(window.location.search))).toEqual({
      page: 'market',
      account: accountId,
      simulation_scope: 'fixture',
      include_archived: '1',
      accounts_context: 'retained-list',
      market_experiment_scope: 'real',
      market_experiment_instrument: 'XSHG:510300',
      market_observation_scope: 'real',
      market_observation_instrument: 'XSHG:510300',
      market_observation_kind: 'fixed',
    });
    expect(
      within(screen.getByRole('navigation', { name: '主导航' })).getByRole('button', {
        name: '市场',
      }),
    ).toHaveAttribute('aria-current', 'page');
    expect(
      fetcher.mock.calls.some(([input]) => String(input).includes('/simulations/accounts')),
    ).toBe(false);
  });
  it('opens exact strategy context at the top without losing ordinary market or workspace scroll', async () => {
    sessionStorage.setItem('laicai.mode', '"real"');
    window.history.replaceState(null, '', '/?page=strategies');
    contextService();
    let position = 850;
    const descriptor = Object.getOwnPropertyDescriptor(window, 'scrollY')!;
    const heightDescriptor = Object.getOwnPropertyDescriptor(
      document.documentElement,
      'scrollHeight',
    );
    Object.defineProperty(window, 'scrollY', { configurable: true, get: () => position });
    // The retained workspace position belongs to a scrollable document. jsdom
    // otherwise reports zero height even after the async workspace is loaded.
    Object.defineProperty(document.documentElement, 'scrollHeight', {
      configurable: true,
      value: 6000,
    });
    const scroll = vi.spyOn(window, 'scrollTo');
    const frame = vi.spyOn(window, 'requestAnimationFrame').mockImplementation((callback) => {
      callback(0);
      return 1;
    });
    try {
      renderApp();
      const navigation = within(screen.getByRole('navigation', { name: '主导航' }));
      fireEvent.click(navigation.getByRole('button', { name: '市场' }));
      position = 310;
      fireEvent.click(await screen.findByRole('button', { name: '查看策略规则' }));
      await screen.findByText('MA5 高于 MA20 时偏多，其余中性。');
      expect(scroll).toHaveBeenLastCalledWith({ top: 0, behavior: 'instant' });
      position = 0;
      fireEvent.click(screen.getByRole('button', { name: '返回当前品种' }));
      await waitFor(() =>
        expect(scroll).toHaveBeenLastCalledWith({ top: 310, behavior: 'instant' }),
      );
      position = 310;
      fireEvent.click(navigation.getByRole('button', { name: '策略' }));
      await waitFor(() =>
        expect(scroll).toHaveBeenLastCalledWith({ top: 850, behavior: 'instant' }),
      );
    } finally {
      frame.mockRestore();
      scroll.mockRestore();
      Object.defineProperty(window, 'scrollY', descriptor);
      if (heightDescriptor)
        Object.defineProperty(document.documentElement, 'scrollHeight', heightDescriptor);
      else Reflect.deleteProperty(document.documentElement, 'scrollHeight');
    }
  });
  it('returns a version-list focus to the strategy workspace rather than a latent account or market', async () => {
    sessionStorage.setItem('laicai.mode', '"real"');
    window.history.replaceState(
      null,
      '',
      `/?${releaseQuery}&strategy_from=strategies&account=${accountId}&include_archived=1`,
    );
    contextService();
    renderApp();
    await screen.findByRole('heading', { name: '账户原发布上下文' });
    fireEvent.click(screen.getByRole('button', { name: '返回上一页' }));
    expect(Object.fromEntries(new URLSearchParams(window.location.search))).toEqual({
      page: 'strategies',
      account: accountId,
      include_archived: '1',
    });
    expect(
      await screen.findByRole('heading', { name: '把想法，写成可验证的规则。' }),
    ).toBeVisible();
  });
  it.each([
    { query: releaseQuery, button: '返回上一页', page: 'strategies' },
    { query: marketQuery, button: '返回当前品种', page: 'market' },
  ])(
    'uses the explicit target-kind default when an older direct $page focus has no origin marker',
    async ({ query, button, page }) => {
      sessionStorage.setItem('laicai.mode', '"real"');
      window.history.replaceState(null, '', `/?${query}&account=${accountId}`);
      contextService();
      renderApp();
      if (page === 'strategies') await screen.findByRole('heading', { name: '账户原发布上下文' });
      else await screen.findByText('MA5 高于 MA20 时偏多，其余中性。');
      fireEvent.click(screen.getByRole('button', { name: button }));
      // A cold hidden market initializes its exact URL context only once revealed.
      await waitFor(() =>
        expect(Object.fromEntries(new URLSearchParams(window.location.search))).toEqual({
          page,
          account: accountId,
          ...(page === 'market'
            ? {
                market_experiment_scope: 'real',
                market_experiment_instrument: 'XSHG:510300',
                market_observation_scope: 'real',
                market_observation_instrument: 'XSHG:510300',
                market_observation_kind: 'fixed',
              }
            : {}),
        }),
      );
    },
  );
  it('forwards the published market context through Catalog and App without substituting a release', async () => {
    sessionStorage.setItem('laicai.mode', '"real"');
    const fixture = publishedFixture('TEST:SNAPSHOT', 'a'.repeat(64));
    fixture.overview.strategy!.id = 'b'.repeat(64);
    fixture.context.strategy_result_id = 'b'.repeat(64);
    const publishedContext = `v1:${'a'.repeat(64)}:${'b'.repeat(64)}:24`;
    fixture.context.id = publishedContext;
    const market = createPublishedTestService([fixture]);
    const focus = contextService();
    vi.stubGlobal('fetch', (input: RequestInfo | URL, init?: RequestInit) =>
      String(input).startsWith('/api/v1/strategies/') ? focus(input, init) : market.fetch(input),
    );
    renderApp();
    await screen.findByText('工程验收夹具 · 非真实行情');
    fireEvent.click(await screen.findByRole('button', { name: '查看策略规则' }));
    await screen.findByText('MA5 高于 MA20 时偏多，其余中性。');
    const params = new URLSearchParams(window.location.search);
    expect(params.get('market_context')).toBe(publishedContext);
    expect(params.get('market_mode')).toBe('fixture');
    expect(params.has('release')).toBe(false);
  });
});
