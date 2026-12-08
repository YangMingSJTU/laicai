import { fulfillDisabledMonitor } from './monitor-fixtures';
import { readFile } from 'node:fs/promises';
import { testAttention } from '../src/platform/alerts.test-support';
import { fileURLToPath } from 'node:url';
import { expect, test, type Locator, type Page } from '@playwright/test';
import { comparisonService } from '../src/execution/comparison.test-support';
import { createTestService, TEST_INSTRUMENT } from '../src/market/api.test-support';
import { createPublishedTestService, publishedFixture } from '../src/market/published.test-support';
import { createBacktestTestService } from '../src/strategies/backtest.test-support';
import { captureComparisonViewport } from './comparison-screenshots';

// Real Chromium + ECharts; all business HTTP is explicit synthetic route data.
// These are renderer regressions, not live API, source, database or Worker acceptance.
const ORIGIN = 'http://127.0.0.1:5173';
const ALERTS_PATH = '/api/v1/system/alerts';
const SCANS_PATH = '/api/v1/system/scans';
type FixtureFetch = (input: string, init?: RequestInit) => Promise<Response>;
type FaultWindow = typeof window & {
  __chartIsolationFault: { enabled: boolean; failures: number };
};

function marketPaths(id: string) {
  return new Set([
    '/api/v1/market-categories',
    '/api/v1/instruments',
    '/api/v1/watchlist',
    '/api/v1/research/collection-status',
    '/api/v1/research/runs',
    ...['overview', 'bars', 'profile', 'distributions', 'observations'].map(
      (section) => `/api/v1/instruments/${id}/${section}`,
    ),
  ]);
}

async function fixtureRoutes(page: Page, allowed: Set<string>, fetchFixture: FixtureFetch) {
  const calls: string[] = [];
  const rejected: string[] = [];
  const pageErrors: string[] = [];
  page.on('pageerror', (error) => pageErrors.push(error.message));
  await page.route('**/*', async (route) => {
    const request = route.request();
    const url = new URL(request.url());
    const path = decodeURIComponent(url.pathname);
    const api = path === '/api' || path.startsWith('/api/');
    if (await fulfillDisabledMonitor(route, url)) return;
    if (!api && url.origin === ORIGIN && request.method() === 'GET') {
      await route.continue(); // Existing frontend assets only, never proxy an API request.
      return;
    }
    if (
      !api ||
      url.origin !== ORIGIN ||
      request.method() !== 'GET' ||
      (!allowed.has(path) && path !== ALERTS_PATH && path !== SCANS_PATH) ||
      (path.startsWith('/api/v1/simulations/accounts') &&
        url.searchParams.get('scope') !== 'fixture')
    ) {
      rejected.push(`${request.method()} ${path}`);
      await route.abort('blockedbyclient');
      throw new Error(`Unmocked or non-fixture request rejected: ${request.method()} ${path}`);
    }
    calls.push(path + url.search);
    if (path === SCANS_PATH) {
      // Explicitly unavailable, not silently sent to the daily API. Chart
      // acceptance does not certify background scanner health.
      await route.fulfill({
        status: 503,
        contentType: 'application/json',
        body: JSON.stringify({ detail: { code: 'SCANS_STORAGE_UNAVAILABLE' } }),
      });
      return;
    }
    if (path === ALERTS_PATH) {
      // The global entry must not reach a live API during chart-only acceptance.
      await route.fulfill({
        status: 200,
        contentType: 'application/json',
        body: JSON.stringify({
          scope: url.searchParams.get('scope') ?? 'real',
          checked_at: new Date().toISOString(),
          coverage: [
            'market_research',
            'registered_observation',
            'backtest',
            'order_confirmation',
            'corporate_action',
            'account_valuation',
            'account_comparison',
            'prediction_maturity',
            'decision_window',
          ],
          counts: { active: 0, recovered: 0, closed: 0, waiting: 0 },
          attention: testAttention([]),
          filtered_count: 0,
          items: [],
          next_cursor: null,
        }),
      });
      return;
    }
    const response = await fetchFixture(request.url(), { method: 'GET' });
    await route.fulfill({
      status: response.status,
      headers: Object.fromEntries(response.headers),
      body: Buffer.from(await response.arrayBuffer()),
    });
    expect(response.status, `Fixture must explicitly serve ${path}`).toBe(200);
  });
  return { calls, rejected, pageErrors };
}

async function breakCanvas(page: Page, selector: string) {
  await page.addInitScript((target) => {
    const fault = { enabled: true, failures: 0 };
    (window as FaultWindow).__chartIsolationFault = fault;
    const original = HTMLCanvasElement.prototype.getContext;
    HTMLCanvasElement.prototype.getContext = function (
      this: HTMLCanvasElement,
      ...args: Parameters<typeof original>
    ) {
      if (args[0] === '2d' && fault.enabled && this.closest(target)) {
        fault.failures += 1;
        throw new Error('TEST_RENDERER_CONTEXT_UNAVAILABLE');
      }
      return Reflect.apply(original, this, args);
    } as typeof original;
  }, selector);
}

async function restoreCanvas(page: Page) {
  expect(
    await page.evaluate(() => (window as FaultWindow).__chartIsolationFault.failures),
  ).toBeGreaterThan(0);
  await page.evaluate(() => {
    (window as FaultWindow).__chartIsolationFault.enabled = false;
  });
}

async function capture(page: Page, target: Locator, name: string) {
  await page.mouse.move(0, 0);
  const path = fileURLToPath(
    new URL(`../../docs/assets/timeline-regression-charts-${name}.png`, import.meta.url),
  );
  if (await target.evaluate((element) => !!element.closest('#trend'))) {
    // Demo has a second sticky navigation bar. Its existing scroll margin
    // accounts for both bars; the report screenshot helper only has one.
    await page
      .locator('#trend')
      .evaluate((element) => element.scrollIntoView({ block: 'start', behavior: 'instant' }));
    await expect(target).toBeInViewport();
    await expect
      .poll(() =>
        target.evaluate(async (element) => {
          await new Promise<void>((resolve) =>
            requestAnimationFrame(() => requestAnimationFrame(() => resolve())),
          );
          const rect = element.getBoundingClientRect();
          const hit = document.elementFromPoint(rect.left + rect.width / 2, rect.top + 12);
          return hit !== null && element.contains(hit);
        }),
      )
      .toBe(true);
    await page.screenshot({ path, fullPage: false, animations: 'disabled' });
    return;
  }
  await captureComparisonViewport(page, target, path);
}

for (const viewport of [
  { width: 1440, height: 900 },
  { width: 1024, height: 768 },
  { width: 390, height: 844 },
]) {
  test(`route fixture: published market isolates canvas failure and retries locally ${viewport.width}`, async ({
    page,
  }) => {
    await page.setViewportSize(viewport);
    const fixture = publishedFixture();
    const service = createPublishedTestService([fixture]);
    const network = await fixtureRoutes(page, marketPaths(fixture.instrument.id), service.fetch);
    await breakCanvas(page, '.price-chart');
    await page.goto('/?page=market');
    const alert = page.getByRole('alert').filter({ hasText: '走势图暂不可绘制' });
    await expect(alert).toBeVisible();
    await expect(page.locator('.price-chart')).toBeHidden();
    await expect(page.getByRole('region', { name: '当前品种' })).toContainText('2.430');
    await expect(page.getByRole('complementary', { name: '当前策略观察' })).toContainText('偏多');
    await expect(page.getByText('工程验收夹具 · 非真实行情', { exact: true })).toBeVisible();
    await page.getByRole('button', { name: '展开依据', exact: true }).first().click();
    const evidence = page.locator('.published-evidence').first();
    await expect(evidence).toContainText(fixture.observations[0].id);
    await expect(evidence.getByRole('row')).toHaveCount(21);
    await page.getByRole('button', { name: '展开来源', exact: true }).click();
    await expect(page.locator('#published-provenance')).toContainText('TEST:source-audit-v1');
    await capture(
      page,
      page.locator('#real-bars .chart-heading'),
      `market-${viewport.width}-fallback`,
    );

    const beforeRetry = [...network.calls];
    await restoreCanvas(page);
    await alert.getByRole('button', { name: '重新绘制走势图', exact: true }).click();
    await expect(alert).toHaveCount(0);
    await expect(page.locator('.price-chart canvas')).toBeVisible();
    await expect(page.getByRole('img', { name: /测试夹具日线收盘价走势图/ })).toBeVisible();
    await expect(page.getByRole('region', { name: '当前品种' })).toContainText('2.430');
    await expect(evidence).toContainText(fixture.observations[0].id);
    await expect(page.getByRole('button', { name: '收起来源', exact: true })).toBeAttached();
    expect(network.calls).toEqual(beforeRetry);
    await capture(
      page,
      page.locator('#real-bars .chart-heading'),
      `market-${viewport.width}-restored`,
    );
    expect(network.rejected).toEqual([]);
    expect(network.pageErrors).toEqual([]);
  });
}

test('route fixture: demo mount also preserves core information and retries without HTTP', async ({
  page,
}) => {
  const service = createTestService();
  const network = await fixtureRoutes(page, marketPaths(TEST_INSTRUMENT.id), service.fetch);
  await page.addInitScript(() => sessionStorage.setItem('laicai.mode', '"demo"'));
  await breakCanvas(page, '.price-chart');
  await page.goto('/?page=market');
  const alert = page.getByRole('alert').filter({ hasText: '走势图暂不可绘制' });
  await expect(alert).toBeVisible();
  await expect(page.locator('.primary-price')).toContainText('42.60');
  await expect(page.locator('.strategy-card')).toContainText('偏多');
  await page.getByRole('button', { name: '展开完整简介', exact: true }).click();
  await expect(page.getByRole('button', { name: '收起完整简介', exact: true })).toBeVisible();
  await capture(page, page.locator('#trend .chart-heading'), 'demo-1440-fallback');
  const beforeRetry = [...network.calls];
  await restoreCanvas(page);
  await alert.getByRole('button', { name: '重新绘制走势图', exact: true }).click();
  await expect(page.locator('.price-chart canvas')).toBeVisible();
  await expect(alert).toHaveCount(0);
  await expect(page.getByRole('button', { name: '收起完整简介', exact: true })).toBeAttached();
  expect(network.calls).toEqual(beforeRetry);
  await capture(page, page.locator('#trend .chart-heading'), 'demo-1440-restored');
  expect(network.rejected).toEqual([]);
  expect(network.pageErrors).toEqual([]);
});

test('route fixture: backtest canvas failure preserves fixed metrics, details and real download', async ({
  page,
}) => {
  const service = createBacktestTestService();
  const allowed = marketPaths(TEST_INSTRUMENT.id);
  for (const path of [
    '/api/v1/strategies/templates',
    '/api/v1/strategies/drafts',
    `/api/v1/strategies/drafts/${service.draft.id}`,
    '/api/v1/strategies/releases',
    `/api/v1/strategies/releases/${service.release.id}/runtime`,
    `/api/v1/strategies/releases/${service.release.id}/observations`,
    `/api/v1/predictions/releases/${service.release.id}`,
    '/api/v1/backtests/datasets',
    '/api/v1/backtests/runs',
    `/api/v1/backtests/reports/${service.report.id}`,
    `/api/v1/backtests/reports/${service.report.id}/export`,
  ])
    allowed.add(path);
  const network = await fixtureRoutes(page, allowed, service.fetch);
  await breakCanvas(page, '.bt-chart');
  await page.goto('/?page=strategies');
  await page.getByRole('button', { name: '查看回测报告' }).click();
  const report = page.getByRole('region', { name: '历史回测报告', exact: true });
  const alert = report.getByRole('alert').filter({ hasText: '净值图暂不可绘制' });
  await expect(alert).toBeVisible();
  await expect(report.getByText('12.00%', { exact: true })).toBeVisible();
  await report.locator('summary').filter({ hasText: '策略成交与成本' }).click();
  await expect(report.getByRole('table', { name: '策略成交与成本' })).toBeVisible();
  await expect(report.getByRole('button', { name: '导出衍生报告 JSON' })).toBeEnabled();
  await capture(page, alert, 'backtest-1440-fallback');
  const beforeRetry = [...network.calls];
  await restoreCanvas(page);
  await alert.getByRole('button', { name: '重试此区块', exact: true }).click();
  await expect(report.locator('.bt-chart canvas')).toBeVisible();
  await expect(alert).toHaveCount(0);
  await expect(report.getByText('12.00%', { exact: true })).toBeVisible();
  await expect(report.getByRole('table', { name: '策略成交与成本' })).toBeVisible();
  expect(network.calls).toEqual(beforeRetry);
  const downloadEvent = page.waitForEvent('download');
  await report.getByRole('button', { name: '导出衍生报告 JSON' }).click();
  const download = await downloadEvent;
  expect(JSON.parse(await readFile((await download.path())!, 'utf8')).id).toBe(service.report.id);
  expect(service.state.writes).toBe(0);
  await capture(page, report.locator('.bt-chart'), 'backtest-1440-restored');
  expect(network.rejected).toEqual([]);
  expect(network.pageErrors).toEqual([]);
});

test('route fixture: comparison canvas failure preserves summary and export, history remount recovers', async ({
  page,
}) => {
  const service = comparisonService();
  const market = createTestService();
  const account = service.state.items[0];
  const fixed = service.comparison.histories.get(account.id)!.items[0];
  const allowed = marketPaths(TEST_INSTRUMENT.id);
  const base = `/api/v1/simulations/accounts/${account.id}`;
  allowed.add('/api/v1/simulations/accounts');
  for (const suffix of [
    '',
    '/benchmark',
    '/decisions',
    '/corporate-actions',
    '/valuation-reports',
    '/resume-check',
    '/comparison-reports',
    `/comparison-reports/${fixed.report_id}`,
    `/comparison-reports/${fixed.report_id}/export`,
  ])
    allowed.add(base + suffix);
  const network = await fixtureRoutes(page, allowed, (input, init) =>
    new URL(input).pathname.startsWith('/api/v1/simulations/accounts')
      ? service.fetch(input, init)
      : market.fetch(input, init),
  );
  await breakCanvas(page, '.comparison-chart');
  await page.goto('/?page=simulation&simulation_scope=fixture');
  const panel = page.getByRole('region', { name: '收益与基准', exact: true });
  const alert = panel.getByRole('alert');
  await expect(alert).toContainText('图表暂不可绘制；摘要、日点和导出仍可查看。');
  await expect(panel.locator('.ac-returns')).toContainText('+6.00%');
  await expect(panel.locator('.ac-returns')).toContainText('+8.00%');
  await expect(panel.locator('.ac-returns')).toContainText('-2.00 pp');
  await panel.getByText('费用与现金分红', { exact: false }).click();
  await expect(panel.getByRole('table')).toBeVisible();
  await capture(page, panel.locator('.ac-chart-heading'), 'comparison-1440-fallback');
  const beforeRecovery = [...network.calls];
  await restoreCanvas(page);
  await panel.getByText('历史固定报告', { exact: false }).first().click();
  await panel.getByRole('button', { name: new RegExp(fixed.report_id.slice(0, 12)) }).click();
  await expect(panel.locator('.comparison-chart canvas')).toBeVisible();
  await expect(panel.getByRole('alert')).toHaveCount(0);
  await expect(panel.locator('.ac-returns')).toContainText('+6.00%');
  expect(network.calls).toEqual(beforeRecovery);
  const downloadEvent = page.waitForEvent('download');
  await panel.getByRole('button', { name: '导出 JSON', exact: true }).click();
  const download = await downloadEvent;
  const exported = JSON.parse(await readFile((await download.path())!, 'utf8'));
  expect(exported.report_id).toBe(fixed.report_id);
  expect(exported.points).toEqual(fixed.points);
  await capture(page, panel.locator('.ac-chart-heading'), 'comparison-1440-restored');
  expect(network.rejected).toEqual([]);
  expect(network.pageErrors).toEqual([]);
});
