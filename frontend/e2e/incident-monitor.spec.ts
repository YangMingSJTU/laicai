import { fileURLToPath } from 'node:url';
import { expect, test, type Page } from '@playwright/test';
import { createTestService, jsonResponse, TEST_INSTRUMENT } from '../src/market/api.test-support';
import { ALERT_COVERAGE, type AlertsPage } from '../src/platform/alerts-api';
import { testAttention } from '../src/platform/alerts.test-support';
import { CHECKED, page as historyPage, task } from '../src/platform/incident-api.test-support';
import { monitorFixture } from '../src/platform/incident-monitor.test-support';
import type { IncidentMonitorStatus } from '../src/platform/incident-monitor-api';
import { captureComparisonViewport } from './comparison-screenshots';
import { scanFixture } from './scan-fixtures';

// Strict synthetic GETs only. Empty history and API-local states are fixtures,
// never evidence of actual collection, database commits or a running Worker.
const ORIGIN = 'http://127.0.0.1:5173',
  MONITOR = '/api/v1/system/incident-monitor';
const picture = (width: number, view: string) =>
  fileURLToPath(
    new URL(`../../docs/assets/incident-monitor-${width}-${view}.png`, import.meta.url),
  );
function alerts(): AlertsPage {
  const items = [{ ...task(), message: 'TEST 当前问题独立保留，不受采样状态影响' }];
  return {
    scope: 'fixture',
    checked_at: CHECKED,
    coverage: [...ALERT_COVERAGE],
    counts: { active: 1, waiting: 0, recovered: 0, closed: 0 },
    attention: testAttention(items),
    filtered_count: 1,
    items,
    next_cursor: null,
  };
}
async function routes(page: Page) {
  const market = createTestService();
  const allowed = new Set([
    MONITOR,
    '/api/v1/system/alerts',
    '/api/v1/system/scans',
    '/api/v1/system/incidents',
    '/api/v1/market-categories',
    '/api/v1/instruments',
    '/api/v1/watchlist',
    '/api/v1/research/collection-status',
    '/api/v1/research/runs',
    ...['overview', 'bars', 'profile', 'distributions', 'observations'].map(
      (section) => `/api/v1/instruments/${TEST_INSTRUMENT.id}/${section}`,
    ),
  ]);
  const behavior = {
    state: 'disabled' as IncidentMonitorStatus['state'],
    failure: null as null | 'html403' | 'empty404' | 'invalid200' | 'unavailable' | 'expired',
  };
  const calls: { path: string; method: string }[] = [],
    rejected: string[] = [],
    errors: string[] = [];
  page.on('pageerror', (error) => errors.push(error.message));
  await page.addInitScript(() => sessionStorage.setItem('laicai.mode', '"demo"'));
  await page.route('**/*', async (route) => {
    const request = route.request(),
      url = new URL(request.url());
    if (!url.pathname.startsWith('/api/') && url.origin === ORIGIN && request.method() === 'GET') {
      await route.continue();
      return;
    }
    if (url.origin !== ORIGIN || request.method() !== 'GET' || !allowed.has(url.pathname)) {
      rejected.push(`${request.method()} ${url.pathname}`);
      await route.abort();
      return;
    }
    calls.push({ path: url.pathname, method: request.method() });
    let response: Response;
    if (url.pathname === MONITOR) {
      expect([...url.searchParams]).toEqual([['scope', 'fixture']]);
      if (behavior.failure === 'html403' || behavior.failure === 'empty404')
        response = new Response(
          behavior.failure === 'html403' ? '<html>PRIVATE_MONITOR_DENIAL</html>' : '',
          { status: behavior.failure === 'html403' ? 403 : 404 },
        );
      else if (behavior.failure === 'unavailable')
        response = new Response('PRIVATE_DRIVER', { status: 503 });
      else if (behavior.failure === 'invalid200')
        response = jsonResponse({
          ...monitorFixture('fixture', CHECKED, 'recorded'),
          observer_context: 'PRIVATE',
        });
      else {
        const value = monitorFixture('fixture', CHECKED, behavior.state);
        if (behavior.failure === 'expired') value.valid_until = '2026-10-16T08:00:00.000101Z';
        response = jsonResponse(value);
      }
    } else if (url.pathname === '/api/v1/system/alerts') response = jsonResponse(alerts());
    else if (url.pathname === '/api/v1/system/scans')
      response = jsonResponse(scanFixture('fixture', CHECKED));
    else if (url.pathname === '/api/v1/system/incidents') {
      expect([...url.searchParams]).toEqual([
        ['scope', 'fixture'],
        ['status', 'unacknowledged'],
        ['limit', '20'],
      ]);
      response = jsonResponse(historyPage([]));
    } else response = await market.fetch(request.url(), { method: 'GET' });
    await route.fulfill({
      status: response.status,
      headers: Object.fromEntries(response.headers),
      body: Buffer.from(await response.arrayBuffer()),
    });
  });
  return { behavior, calls, rejected, errors };
}
function clean(network: Awaited<ReturnType<typeof routes>>) {
  expect(network.rejected).toEqual([]);
  expect(network.errors).toEqual([]);
  expect(network.calls.every((call) => call.method === 'GET')).toBe(true);
  expect(network.calls.some((call) => /\/simulations\/|\/acknowledgements/.test(call.path))).toBe(
    false,
  );
}
async function open(page: Page) {
  const trigger = page.getByRole('button', { name: '运行提醒 1 · 测试范围', exact: true });
  await trigger.click();
  const panel = page.getByRole('region', { name: '后台任务提醒', exact: true });
  const monitor = panel.getByRole('region', { name: '本 API 异常监测', exact: true });
  await expect(monitor.getByText('本 API 未启用异常监测', { exact: true })).toBeVisible();
  await panel.getByRole('button', { name: '异常记录与知悉', exact: true }).click();
  const history = panel.getByRole('region', { name: '异常记录与知悉', exact: true });
  await expect(history).toContainText('本次固定读取没有未知悉记录');
  return { panel, monitor, history, trigger };
}
for (const viewport of [
  { width: 1440, height: 900 },
  { width: 1024, height: 768 },
  { width: 390, height: 844 },
]) {
  test(`GET-only API sampling and empty history stay independent ${viewport.width}`, async ({
    page,
  }) => {
    await page.setViewportSize(viewport);
    const network = await routes(page);
    await page.goto('/?page=market');
    const { panel, monitor, history, trigger } = await open(page);
    await expect(trigger).toHaveAttribute('data-monitor-state', 'disabled');
    await expect(monitor).toContainText('其他实例未知');
    await expect(history).toContainText('不证明异常观测已开启');
    await captureComparisonViewport(
      page,
      monitor.locator('.incident-monitor-heading'),
      picture(viewport.width, 'summary'),
    );
    const oldTaskCalls = network.calls.filter(
      (call) => call.path === '/api/v1/system/alerts',
    ).length;
    const oldHistoryCalls = network.calls.filter(
      (call) => call.path === '/api/v1/system/incidents',
    ).length;
    network.behavior.state = 'source_unavailable';
    await monitor.getByRole('button', { name: '刷新监测状态', exact: true }).click();
    await expect(monitor).toContainText('本轮其他来源读取失败');
    await monitor.getByText('查看本 API 监测依据', { exact: true }).click();
    await expect(monitor.getByText('该次来源读取失败；不是恢复', { exact: true })).toBeVisible();
    await captureComparisonViewport(
      page,
      monitor.locator('.incident-monitor-heading'),
      picture(viewport.width, 'details'),
    );
    await expect(panel.locator('.sys-alert-record')).toHaveCount(1);
    await expect(trigger).toHaveAttribute('aria-label', '运行提醒 1 · 测试范围');
    expect(network.calls.filter((call) => call.path === '/api/v1/system/alerts')).toHaveLength(
      oldTaskCalls,
    );
    expect(network.calls.filter((call) => call.path === '/api/v1/system/incidents')).toHaveLength(
      oldHistoryCalls,
    );
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(
      true,
    );
    await expect(page.getByRole('navigation', { name: '主导航' }).getByRole('button')).toHaveCount(
      3,
    );
    clean(network);
  });
}
for (const failure of ['html403', 'empty404', 'invalid200', 'unavailable'] as const) {
  test(`GET-only ${failure} withdraws monitor evidence, not fixed history or task counts`, async ({
    page,
  }) => {
    const network = await routes(page);
    await page.goto('/?page=market');
    const { panel, monitor, history, trigger } = await open(page);
    network.behavior.state = 'recorded';
    await monitor.getByRole('button', { name: '刷新监测状态' }).click();
    await expect(monitor.getByText('本轮监测已确认', { exact: true })).toBeVisible();
    await monitor.getByText('查看本 API 监测依据', { exact: true }).click();
    await expect(monitor.getByText('f'.repeat(64), { exact: true })).toBeVisible();
    network.behavior.failure = failure;
    await monitor.getByRole('button', { name: '刷新监测状态' }).click();
    await expect(monitor.getByRole('status')).toBeVisible();
    await expect(monitor.getByText('本轮监测已确认', { exact: true })).toHaveCount(0);
    await expect(monitor.getByText('f'.repeat(64), { exact: true })).toHaveCount(0);
    await expect(monitor.locator('time')).toHaveCount(0);
    await expect(monitor).not.toContainText('PRIVATE');
    await expect(panel.locator('.sys-alert-record')).toHaveCount(1);
    await expect(history).toContainText('本次固定读取没有未知悉记录');
    await expect(trigger).toHaveAttribute('aria-label', '运行提醒 1 · 测试范围');
    clean(network);
  });
}
test('GET-only a reading expired in transit cannot display a current submitted state', async ({
  page,
}) => {
  const network = await routes(page);
  await page.goto('/?page=market');
  const { monitor } = await open(page);
  network.behavior.state = 'recorded';
  network.behavior.failure = 'expired';
  await monitor.getByRole('button', { name: '刷新监测状态' }).click();
  await expect(monitor.getByRole('status')).toContainText('监测读取已过期');
  await expect(monitor.getByText('本轮监测已确认', { exact: true })).toHaveCount(0);
  clean(network);
});
