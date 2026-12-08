import { fileURLToPath } from 'node:url';
import { expect, test, type Page } from '@playwright/test';
import {
  accountFixture,
  accountList,
  accountService,
} from '../src/execution/accounts.test-support';
import { parseAccount } from '../src/execution/accounts-api';
import { jsonResponse } from '../src/market/api.test-support';
import { createPublishedTestService, publishedFixture } from '../src/market/published.test-support';
import { etfCoverageFixture } from '../src/market/market-coverage.test-support';
import { ALERT_COVERAGE } from '../src/platform/alerts-api';
import { testAttention } from '../src/platform/alerts.test-support';
import { monitorFixture } from '../src/platform/incident-monitor.test-support';
import { draftFixture, releaseFixture } from '../src/strategies/strategy.test-support';
import { MARKET_RULE_TARGET, marketRuleFixture } from '../src/strategies/market-rule.test-support';
import { parseMarketRule } from '../src/strategies/market-rule-api';
import { parseFocusedRelease } from '../src/strategies/release-focus-api';
import { strategyTargetUrl } from '../src/strategies/strategy-links';
import { captureComparisonViewport } from './comparison-screenshots';
import { scanFixture } from './scan-fixtures';
import { OFFLINE_ORIGIN } from './offline-origin';

// Closed synthetic GET contracts only. Never connect to an actual API, seed,
// dispatch financial work, start services or infer live permissions from fixtures.
const ORIGIN =
  process.env.LAICAI_DEFERRED_WORKSPACE_REGRESSION_E2E === '1'
    ? OFFLINE_ORIGIN
    : 'http://127.0.0.1:5173';
const CHECKED = '2026-10-16T08:00:00Z';
const ACCOUNT = '30000000-0000-4000-8000-000000000003';
const RELEASE = '10000000-0000-4000-8000-000000000001';
const DRAFT_B = '20000000-0000-4000-8000-000000000002';
const INSTRUMENT = 'TEST:EXACT_RELEASE';
const MEMBERSHIP = 'fixture-exact-release-membership';
const accountUrl = `/?page=simulation&simulation_scope=fixture&account=${ACCOUNT}&include_archived=1&accounts_context=${MEMBERSHIP}`;
const marketUrl = `/?page=market&account=${ACCOUNT}`; // A latent account must not redefine the return page.
type Failure = null | 403 | 404 | 'invalid200';
const shot = (
  kind: 'release' | 'market-rule',
  width: number,
  view: 'summary' | 'details' | 'identifiers',
) =>
  process.env.LAICAI_DEFERRED_WORKSPACE_REGRESSION_E2E === '1'
    ? test.info().outputPath(`exact-${kind}-${width}-${view}.png`)
    : fileURLToPath(
        new URL(`../../docs/assets/exact-${kind}-${width}-${view}.png`, import.meta.url),
      );

function fixtures() {
  const newerDraft = draftFixture(DRAFT_B);
  newerDraft.config.name = '最新草稿 B · 不应误显示';
  newerDraft.updated_at = '2026-10-15T08:00:00Z';
  const release = releaseFixture(draftFixture());
  release.id = RELEASE;
  release.version = 2;
  release.strategy_version_id = `strategy:${release.draft_id}:v2`;
  release.config.name = '原发布 A · 固定研究';
  release.config.instrument_ids = [INSTRUMENT];
  release.archived = true;
  release.instance.release_id = RELEASE;
  release.lifecycle.release_id = RELEASE;
  release.lifecycle.archived = true;
  const account = accountFixture(ACCOUNT);
  account.release_id = RELEASE;
  account.name = '原发布 A 的 TEST 实验';
  account.instrument_id = INSTRUMENT;
  account.strategy_release = {
    id: RELEASE,
    version: release.version,
    algorithm_id: release.config.algorithm_id,
    published_at: release.published_at,
    config_hash: release.config_hash,
    code_hash: release.code_hash,
  };
  for (const position of account.positions) position.instrument_id = INSTRUMENT;
  for (const order of account.orders) order.instrument_id = INSTRUMENT;
  for (const event of account.events) if (event.instrument_id) event.instrument_id = INSTRUMENT;
  parseAccount(account, 'fixture', ACCOUNT);
  parseFocusedRelease(release, { releaseId: RELEASE, instrumentId: INSTRUMENT, scope: 'fixture' });

  const market = publishedFixture(MARKET_RULE_TARGET.instrumentId, 'a'.repeat(64));
  const rule = marketRuleFixture();
  Object.assign(rule.view_context!, { quote_cutoff: market.context.quote_cutoff });
  Object.assign(rule.observation!, {
    status: market.overview.strategy!.status,
    decision_date: market.overview.strategy!.decision_date,
    observed_at: market.overview.strategy!.observed_at,
    ma5: market.overview.strategy!.ma5,
    ma20: market.overview.strategy!.ma20,
    snapshot_id: market.context.snapshot_id,
  });
  Object.assign(market.context, rule.view_context!);
  Object.assign(market.overview.strategy!, rule.observation!);
  Object.assign(market.observations[0], rule.observation!);
  const latestMarket = publishedFixture(MARKET_RULE_TARGET.instrumentId, 'e'.repeat(64));
  latestMarket.context.id = `v1:${'e'.repeat(64)}:${'f'.repeat(64)}:8`;
  latestMarket.context.strategy_result_id = 'f'.repeat(64);
  latestMarket.overview.strategy!.id = 'f'.repeat(64);
  latestMarket.overview.strategy!.ma5 = '3.41';
  latestMarket.overview.strategy!.ma20 = '3.335';
  for (const field of ['open', 'high', 'low', 'close'] as const) {
    latestMarket.overview.quote[field] = String(Number(latestMarket.overview.quote[field]) + 1);
    for (const bar of latestMarket.barResponse.items) bar[field] = String(Number(bar[field]) + 1);
  }
  for (const bar of latestMarket.barResponse.items) {
    if (bar.ma5 !== null) bar.ma5 = String(Number(bar.ma5) + 1);
    if (bar.ma20 !== null) bar.ma20 = String(Number(bar.ma20) + 1);
  }
  market.barResponse.coverage = etfCoverageFixture(market.barResponse, market.overview.provenance);
  latestMarket.barResponse.coverage = etfCoverageFixture(
    latestMarket.barResponse,
    latestMarket.overview.provenance,
  );
  parseMarketRule(rule, MARKET_RULE_TARGET);
  return { account, release, newerDraft, market, latestMarket, rule };
}

function isReadonlyReleaseResult(path: string, params: [string, string][]) {
  const prefix = `/api/v1/strategies/releases/${RELEASE}`;
  const expected: Record<string, string> | null =
    path === `${prefix}/runtime`
      ? {}
      : path === `${prefix}/observations`
        ? { limit: '20' }
        : path === `${prefix}/accounts`
          ? {
              scope: 'fixture',
              instrument_id: INSTRUMENT,
              limit: '20',
              include_archived: 'true',
            }
          : path === `${prefix}/backtests`
            ? { scope: 'fixture', instrument_id: INSTRUMENT, limit: '20' }
            : null;
  if (expected === null || params.length !== Object.keys(expected).length) return false;
  const query = new URLSearchParams(params);
  return Object.entries(expected).every(
    ([key, value]) => query.getAll(key).length === 1 && query.get(key) === value,
  );
}

async function routes(page: Page, mode: 'real' | 'demo' = 'real') {
  const data = fixtures();
  const accounts = accountService([data.account]);
  const market = createPublishedTestService([data.market]);
  const behavior = { releaseFailure: null as Failure, ruleFailure: null as Failure, latest: false };
  const calls: { path: string; method: string; params: [string, string][] }[] = [];
  const rejected: string[] = [],
    errors: string[] = [];
  const accountPaths = new Set([
    `/api/v1/simulations/accounts/${ACCOUNT}`,
    ...['decisions', 'benchmark', 'valuation-reports', 'corporate-actions'].map(
      (suffix) => `/api/v1/simulations/accounts/${ACCOUNT}/${suffix}`,
    ),
  ]);
  const marketPaths = new Set([
    '/api/v1/market-categories',
    '/api/v1/instruments',
    '/api/v1/watchlist',
    '/api/v1/research/collection-status',
    '/api/v1/research/runs',
    ...['overview', 'bars', 'profile', 'distributions', 'observations'].map(
      (suffix) => `/api/v1/instruments/${MARKET_RULE_TARGET.instrumentId}/${suffix}`,
    ),
  ]);
  page.on('pageerror', (error) => errors.push(error.message));
  await page.addInitScript(
    (value) => sessionStorage.setItem('laicai.mode', JSON.stringify(value)),
    mode,
  );
  await page.route('**/*', async (route) => {
    const request = route.request(),
      url = new URL(request.url());
    const path = decodeURIComponent(url.pathname);
    const api = path === '/api' || path.startsWith('/api/');
    if (!api && url.origin === ORIGIN && request.method() === 'GET') {
      await route.continue();
      return;
    }
    if (url.origin !== ORIGIN || request.method() !== 'GET' || !api) {
      rejected.push(`${request.method()} ${path}`);
      await route.abort('blockedbyclient');
      return;
    }
    calls.push({ path, method: request.method(), params: [...url.searchParams] });
    let response: Response;
    const failure = (status: Exclude<Failure, null>) =>
      new Response('PRIVATE_REFUSAL_RESPONSE', { status: status === 'invalid200' ? 200 : status });
    if (path === '/api/v1/system/incident-monitor') {
      expect([...url.searchParams.keys()]).toEqual(['scope']);
      const scope = url.searchParams.get('scope');
      expect(['real', 'fixture']).toContain(scope);
      response = jsonResponse(monitorFixture(scope as 'real' | 'fixture', CHECKED));
    } else if (path === '/api/v1/system/scans') {
      expect([...url.searchParams.keys()]).toEqual(['scope']);
      const scope = url.searchParams.get('scope');
      expect(['real', 'fixture']).toContain(scope);
      response = jsonResponse(scanFixture(scope as 'real' | 'fixture', CHECKED));
    } else if (path === '/api/v1/system/alerts') {
      expect([...url.searchParams.keys()]).toEqual(['scope', 'status', 'limit']);
      const scope = url.searchParams.get('scope');
      expect(['real', 'fixture']).toContain(scope);
      expect(url.searchParams.get('status')).toBe('active');
      expect(url.searchParams.get('limit')).toBe('20');
      response = jsonResponse({
        scope,
        checked_at: CHECKED,
        coverage: [...ALERT_COVERAGE],
        counts: { active: 0, waiting: 0, recovered: 0, closed: 0 },
        attention: testAttention([]),
        filtered_count: 0,
        items: [],
        next_cursor: null,
      });
    } else if (path === `/api/v1/strategies/releases/${RELEASE}`) {
      expect([...url.searchParams]).toEqual([]);
      response = behavior.releaseFailure
        ? failure(behavior.releaseFailure)
        : jsonResponse(data.release);
    } else if (isReadonlyReleaseResult(path, [...url.searchParams])) {
      // This legacy fixture covers exact navigation, not successful research results.
      response = jsonResponse({ detail: { code: 'READONLY_RESULTS_NOT_AVAILABLE' } }, 404);
    } else if (path === '/api/v1/strategies/ma-5-20') {
      expect([...url.searchParams]).toEqual([
        ['instrument_id', MARKET_RULE_TARGET.instrumentId],
        ['data_mode', 'fixture'],
        ['context', MARKET_RULE_TARGET.context!],
      ]);
      response = behavior.ruleFailure ? failure(behavior.ruleFailure) : jsonResponse(data.rule);
    } else if (path === '/api/v1/simulations/accounts') {
      expect([...url.searchParams.keys()].sort()).toEqual([
        'context',
        'include_archived',
        'limit',
        'scope',
      ]);
      expect(url.searchParams.get('scope')).toBe('fixture');
      expect(url.searchParams.get('include_archived')).toBe('true');
      expect(url.searchParams.get('limit')).toBe('50');
      expect(url.searchParams.get('context')).toBe(MEMBERSHIP);
      response = jsonResponse({ ...accountList([data.account]), context: MEMBERSHIP });
    } else if (accountPaths.has(path)) {
      expect(url.searchParams.get('scope')).toBe('fixture');
      expect([...url.searchParams.keys()].every((key) => ['scope', 'limit'].includes(key))).toBe(
        true,
      );
      response = await accounts.fetch(request.url(), { method: 'GET' });
    } else if (marketPaths.has(path)) {
      expect(
        [...url.searchParams.keys()].every((key) =>
          ['q', 'category_id', 'view_context', 'interval', 'limit'].includes(key),
        ),
      ).toBe(true);
      if (path.endsWith('/overview'))
        response = jsonResponse(
          behavior.latest ? data.latestMarket.overview : data.market.overview,
        );
      else if (path.endsWith('/bars') || path.endsWith('/observations')) {
        const current =
          url.searchParams.get('view_context') === data.market.context.id
            ? data.market
            : data.latestMarket;
        expect(url.searchParams.get('view_context')).toBe(current.context.id);
        response = path.endsWith('/bars')
          ? jsonResponse(current.barResponse)
          : jsonResponse({
              instrument_id: current.instrument.id,
              data_mode: 'fixture',
              items: current.observations.slice(0, 3),
              view_context: current.context,
              as_of: current.context.quote_cutoff,
              next_cursor: null,
            });
      } else response = await market.fetch(request.url());
    } else {
      rejected.push(`${request.method()} ${path}`);
      await route.abort('blockedbyclient');
      return;
    }
    await route.fulfill({
      status: response.status,
      headers: Object.fromEntries(response.headers),
      body: Buffer.from(await response.arrayBuffer()),
    });
  });
  return { data, behavior, calls, rejected, errors };
}
function clean(network: Awaited<ReturnType<typeof routes>>) {
  expect(network.rejected).toEqual([]);
  expect(network.errors).toEqual([]);
  expect(network.calls.every((call) => call.method === 'GET')).toBe(true);
  expect(
    network.calls.some(
      (call) =>
        /\/drafts|\/templates|\/instances|\/backtests|\/predictions|\/export|\/resume|\/state|\/visibility|\/acknowledgements/.test(
          call.path,
        ) && !isReadonlyReleaseResult(call.path, call.params),
    ),
  ).toBe(false);
}
function releaseUrl(scope: 'fixture' | 'real' = 'fixture') {
  return strategyTargetUrl(
    {
      kind: 'release',
      releaseId: RELEASE,
      scope,
      instrumentId: scope === 'fixture' ? INSTRUMENT : 'XSHG:510300',
    },
    `${ORIGIN}${accountUrl}`,
  );
}
function ruleUrl(scope: 'fixture' | 'real' = 'fixture') {
  return strategyTargetUrl(
    {
      kind: 'market-rule',
      ...MARKET_RULE_TARGET,
      scope,
      instrumentId: scope === 'fixture' ? MARKET_RULE_TARGET.instrumentId : 'XSHG:510300',
    },
    `${ORIGIN}${marketUrl}`,
  );
}

for (const viewport of [
  { width: 1440, height: 900 },
  { width: 1024, height: 768 },
  { width: 390, height: 844 },
]) {
  test(`GET-only account → archived exact release A → original account context ${viewport.width}`, async ({
    page,
  }) => {
    await page.setViewportSize(viewport);
    const network = await routes(page);
    await page.goto(accountUrl);
    await expect(
      page.getByRole('heading', { name: network.data.account.name, exact: true }),
    ).toBeVisible();
    await expect(page.getByRole('checkbox', { name: '显示已归档' })).toBeChecked();
    await page.getByRole('link', { name: '查看策略', exact: true }).click();
    const heading = page.getByRole('heading', { name: network.data.release.config.name, level: 1 });
    await expect(heading).toBeVisible();
    await expect(page.getByText('已归档 · 只读', { exact: true })).toBeVisible();
    await expect(page.getByText(network.data.newerDraft.config.name, { exact: true })).toHaveCount(
      0,
    );
    await expect(page.getByRole('textbox')).toHaveCount(0);
    await expect(
      page.getByRole('button', { name: /^(保存|复制|发布版本|启用|暂停|停止|归档|运行回测)/ }),
    ).toHaveCount(0);
    const focused = new URL(page.url());
    expect(focused.searchParams.get('release')).toBe(RELEASE);
    expect(focused.searchParams.get('release_instrument')).toBe(INSTRUMENT);
    expect(focused.searchParams.get('release_scope')).toBe('fixture');
    expect(focused.searchParams.get('strategy_from')).toBe('simulation');
    await captureComparisonViewport(
      page,
      page.getByRole('region', { name: '精确发布概览' }),
      shot('release', viewport.width, 'summary'),
    );
    await page.getByText('展开冻结配置与发布依据', { exact: true }).click();
    await expect(
      page.getByText(network.data.release.strategy_version_id, { exact: true }),
    ).toBeVisible();
    await captureComparisonViewport(
      page,
      page.getByRole('heading', { name: '冻结配置与发布依据', exact: true }),
      shot('release', viewport.width, 'details'),
    );
    await captureComparisonViewport(
      page,
      page.getByRole('heading', { name: '发布追溯', exact: true }),
      shot('release', viewport.width, 'identifiers'),
    );
    await page.reload();
    await expect(heading).toBeVisible();
    await page.getByRole('button', { name: '返回上一页', exact: true }).click();
    await expect(
      page.getByRole('heading', { name: network.data.account.name, exact: true }),
    ).toBeVisible();
    let returned = new URL(page.url());
    expect(returned.searchParams.get('page')).toBe('simulation');
    expect(returned.searchParams.get('account')).toBe(ACCOUNT);
    expect(returned.searchParams.get('simulation_scope')).toBe('fixture');
    expect(returned.searchParams.get('include_archived')).toBe('1');
    expect(returned.searchParams.get('accounts_context')).toBe(MEMBERSHIP);
    expect(returned.searchParams.has('release')).toBe(false);
    await page.goBack();
    await expect(heading).toBeVisible();
    await page.goForward();
    await expect(
      page.getByRole('heading', { name: network.data.account.name, exact: true }),
    ).toBeVisible();
    await page.reload();
    returned = new URL(page.url());
    expect(returned.searchParams.get('account')).toBe(ACCOUNT);
    await expect(page.getByRole('checkbox', { name: '显示已归档' })).toBeChecked();
    clean(network);
  });
  test(`GET-only market → fixed MA old context → selected instrument, not latent account ${viewport.width}`, async ({
    page,
  }) => {
    await page.setViewportSize(viewport);
    const network = await routes(page);
    await page.goto(marketUrl);
    await expect(
      page.getByRole('heading', { name: network.data.market.instrument.name, level: 1 }),
    ).toBeVisible();
    await expect(page.locator('#real-bars canvas').first()).toBeVisible();
    await page.getByRole('button', { name: '查看策略规则', exact: true }).click();
    const heading = page.getByRole('heading', { name: '双均线趋势观察', level: 1 });
    await expect(heading).toBeVisible();
    expect(new URL(page.url()).searchParams.get('market_context')).toBe(MARKET_RULE_TARGET.context);
    expect(new URL(page.url()).searchParams.get('strategy_from')).toBe('market');
    const selectedMa5 = Number(network.data.rule.observation!.ma5).toLocaleString('zh-CN', {
      minimumFractionDigits: 3,
      maximumFractionDigits: 6,
    });
    await expect(
      page.locator('.mrf-summary').getByText(selectedMa5, { exact: true }),
    ).toBeVisible();
    await captureComparisonViewport(
      page,
      page.locator('.market-rule-focus .sw-page-heading'),
      shot('market-rule', viewport.width, 'summary'),
    );
    await page.getByText('展开输入口径与完整标识', { exact: true }).click();
    await expect(
      page
        .getByRole('region', { name: '规则与所选观察', exact: true })
        .getByText(MARKET_RULE_TARGET.context!, { exact: true }),
    ).toBeVisible();
    await captureComparisonViewport(
      page,
      page.locator('.mrf-details'),
      shot('market-rule', viewport.width, 'details'),
    );
    network.behavior.latest = true;
    await page.reload();
    await expect(heading).toBeVisible();
    await expect(
      page.locator('.mrf-summary').getByText(selectedMa5, { exact: true }),
    ).toBeVisible();
    await expect(page.locator('.mrf-summary').getByText('3.410', { exact: true })).toHaveCount(0);
    await page.getByRole('button', { name: '返回当前品种', exact: true }).click();
    await expect(
      page.getByRole('heading', { name: network.data.market.instrument.name, level: 1 }),
    ).toBeVisible();
    expect(new URL(page.url()).searchParams.get('page')).toBe('market');
    expect(new URL(page.url()).searchParams.get('account')).toBe(ACCOUNT);
    await expect(page.getByRole('heading', { name: '账户与订单', exact: true })).toHaveCount(0);
    await page.goBack();
    await expect(heading).toBeVisible();
    expect(new URL(page.url()).searchParams.get('market_context')).toBe(MARKET_RULE_TARGET.context);
    clean(network);
  });
}

for (const invalid of [
  `/?page=strategies&release=${RELEASE}`,
  `${releaseUrl()}&release=${RELEASE}`,
  `${releaseUrl()}&prediction_release=${RELEASE}&prediction_scope=formal&prediction_mode=fixture`,
  `${ruleUrl()}&prediction_release=${RELEASE}&prediction_scope=formal&prediction_mode=fixture`,
])
  test(`GET-only invalid or mixed link refuses all strategy reads: ${invalid}`, async ({
    page,
  }) => {
    const network = await routes(page);
    await page.goto(invalid);
    await expect(
      page.getByRole('heading', { name: '策略上下文链接无效', exact: true }),
    ).toBeVisible();
    expect(network.calls.some((call) => call.path.startsWith('/api/v1/strategies/'))).toBe(false);
    clean(network);
  });
for (const kind of ['release', 'market-rule'] as const) {
  test(`GET-only ${kind} real link in demo does not switch mode or request real details`, async ({
    page,
  }) => {
    const network = await routes(page, 'demo');
    await page.goto(kind === 'release' ? releaseUrl('real') : ruleUrl('real'));
    await expect(
      page.getByRole('heading', { name: '策略链接与当前模式不匹配', exact: true }),
    ).toBeVisible();
    expect(await page.evaluate(() => sessionStorage.getItem('laicai.mode'))).toBe('"demo"');
    expect(network.calls.some((call) => call.path.startsWith('/api/v1/strategies/'))).toBe(false);
    clean(network);
  });
  for (const failure of [403, 404, 'invalid200'] as const)
    test(`GET-only ${kind} refresh ${failure} withdraws old exact detail`, async ({ page }) => {
      const network = await routes(page);
      await page.goto(kind === 'release' ? releaseUrl() : ruleUrl());
      if (kind === 'release') {
        await expect(
          page.getByRole('heading', { name: network.data.release.config.name, level: 1 }),
        ).toBeVisible();
        network.behavior.releaseFailure = failure;
        await page.getByRole('button', { name: '刷新发布版本', exact: true }).click();
        await expect(
          page.getByRole('heading', { name: '指定发布版本不可读取', exact: true }),
        ).toBeVisible();
        await expect(
          page.getByRole('heading', { name: network.data.release.config.name, level: 1 }),
        ).toHaveCount(0);
        await expect(page.getByText(network.data.release.config_hash, { exact: true })).toHaveCount(
          0,
        );
      } else {
        await expect(page.locator('.mrf-summary')).toBeVisible();
        network.behavior.ruleFailure = failure;
        // The fixed-rule page has no write-like refresh action: use the actual browser reload.
        await page.reload();
        await expect(
          page.getByRole('heading', { name: '指定规则或观察不可读取', exact: true }),
        ).toBeVisible();
        await expect(page.locator('.mrf-summary')).toHaveCount(0);
        await expect(page.getByText(MARKET_RULE_TARGET.context!, { exact: true })).toHaveCount(0);
      }
      await expect(page.getByText('PRIVATE_REFUSAL_RESPONSE', { exact: true })).toHaveCount(0);
      clean(network);
    });
}
