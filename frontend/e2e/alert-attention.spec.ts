import { fileURLToPath } from 'node:url';
import { fulfillDisabledMonitor } from './monitor-fixtures';
import { expect, test, type Page } from '@playwright/test';
import { createTestService, jsonResponse, TEST_INSTRUMENT } from '../src/market/api.test-support';
import { ALERT_COVERAGE, type AlertsPage } from '../src/platform/alerts-api';
import { testAttentionItem, testDecisionRecord } from '../src/platform/alerts.test-support';
import { task } from '../src/platform/incident-api.test-support';
import { scanFixture } from './scan-fixtures';
import { captureComparisonViewport } from './comparison-screenshots';

// Strict synthetic GET fixtures. No API, database, financial writer or Worker.
const ORIGIN = 'http://127.0.0.1:5173',
  CHECKED = '2026-10-16T08:00:00.000100Z';
const picture = (width: number, view: string) =>
  fileURLToPath(new URL(`../../docs/assets/attention-${width}-${view}.png`, import.meta.url));
function samples() {
  const all = Array.from({ length: 7 }, (_, index) => {
    const item = testDecisionRecord(
      index,
      index === 0 || index === 1 || index === 5,
      index === 0 || index === 5,
    );
    const owner = `10000000-0000-4000-8000-${String(index + 1).padStart(12, '0')}`;
    item.object_id = item.decision_window!.account_id = owner;
    item.message = `TEST 原始登记 ${index}`;
    if (index === 6)
      Object.assign(item, {
        state: 'waiting',
        severity: 'info',
        reason_code: 'DECISION_WAITING_INPUT',
        source_status: 'waiting_input',
      });
    return item;
  });
  const entries = new Map(all.map((item) => [item.id, testAttentionItem(item)]));
  for (const index of [2, 3, 4]) {
    const entry = entries.get(all[index].id)!;
    entry.state = null;
    entry.reason_code = 'ACCOUNT_INACTIVE';
    entry.evidence!.desired_state = index === 3 ? 'stopped' : 'paused';
    entry.evidence!.archived = index === 4;
  }
  const successor = entries.get(all[5].id)!;
  successor.state = null;
  successor.reason_code = 'SUCCESSOR_REGISTERED';
  successor.evidence!.successor = {
    ...successor.evidence!.frontier!,
    window_id: 'f'.repeat(64),
    status: 'waiting',
    created_at: '2026-10-16T07:55:00Z',
    decision_close: '2026-10-17T07:00:00Z',
    window_start: '2026-10-17T07:30:00Z',
    window_end: '2026-10-17T08:30:00Z',
    next_check_at: '2026-10-17T07:30:00Z',
  };
  successor.evidence!.frontier = successor.evidence!.successor;
  all.sort(
    (a, b) => Date.parse(b.occurred_at) - Date.parse(a.occurred_at) || b.id.localeCompare(a.id),
  );
  return { all, entries };
}
function responsePage(status: string | null, paging = false, offset = 0): AlertsPage {
  let { all, entries } = samples();
  if (paging) {
    all = Array.from({ length: 21 }, (_, index) => ({
      ...task(index),
      occurred_at: new Date(Date.parse(CHECKED) - (index + 1) * 60_000).toISOString(),
    }));
    entries = new Map(all.map((item) => [item.id, testAttentionItem(item)]));
  }
  const projected = [...entries.values()];
  const filtered = all.filter((item) => status === 'all' || entries.get(item.id)!.state !== null);
  const items = filtered.slice(offset, offset + 20);
  return {
    scope: 'fixture',
    checked_at: CHECKED,
    coverage: [...ALERT_COVERAGE],
    counts: {
      active: all.filter((item) => item.state === 'active').length,
      waiting: all.filter((item) => item.state === 'waiting').length,
      recovered: 0,
      closed: 0,
    },
    attention: {
      contract: 'platform-alert-attention/v1',
      counts: {
        active: projected.filter((item) => item.state === 'active').length,
        waiting: projected.filter((item) => item.state === 'waiting').length,
        historical_missed: projected.filter((item) => item.historical_missed).length,
      },
      items: items.map((item) => entries.get(item.id)!),
    },
    filtered_count: filtered.length,
    items,
    next_cursor: offset + 20 < filtered.length ? 'cGFnZS0y' : null,
  };
}
async function routes(page: Page, paging = false) {
  const market = createTestService();
  const allowed = new Set([
    '/api/v1/system/alerts',
    '/api/v1/system/scans',
    '/api/v1/market-categories',
    '/api/v1/instruments',
    '/api/v1/watchlist',
    '/api/v1/research/collection-status',
    '/api/v1/research/runs',
    ...['overview', 'bars', 'profile', 'distributions', 'observations'].map(
      (section) => `/api/v1/instruments/${TEST_INSTRUMENT.id}/${section}`,
    ),
  ]);
  const behavior = { failure: null as null | 'changed' | 'bad' | 'forbidden' | 'unavailable' };
  const calls: string[] = [],
    rejected: string[] = [],
    errors: string[] = [];
  page.on('pageerror', (error) => errors.push(error.message));
  await page.addInitScript(() => sessionStorage.setItem('laicai.mode', '"demo"'));
  await page.route('**/*', async (route) => {
    const request = route.request(),
      url = new URL(request.url());
    if (await fulfillDisabledMonitor(route, url)) return;
    if (!url.pathname.startsWith('/api/') && url.origin === ORIGIN && request.method() === 'GET') {
      await route.continue();
      return;
    }
    if (url.origin !== ORIGIN || request.method() !== 'GET' || !allowed.has(url.pathname)) {
      rejected.push(`${request.method()} ${url.pathname}`);
      await route.abort();
      return;
    }
    calls.push(url.pathname);
    let result: Response;
    if (url.pathname === '/api/v1/system/alerts') {
      expect(url.searchParams.get('scope')).toBe('fixture');
      const cursor = url.searchParams.get('cursor');
      if (behavior.failure === 'forbidden')
        result = new Response('<html>PRIVATE_REFUSAL</html>', { status: 403 });
      else if (behavior.failure === 'unavailable')
        result = jsonResponse({ detail: { code: 'ALERTS_UNAVAILABLE' } }, 503);
      else if (behavior.failure === 'changed' && cursor)
        result = jsonResponse({ detail: { code: 'ALERTS_CONTEXT_CHANGED' } }, 409);
      else {
        const value = responsePage(url.searchParams.get('status'), paging, cursor ? 20 : 0);
        if (behavior.failure === 'bad') value.attention.items = [];
        result = jsonResponse(value);
      }
    } else if (url.pathname === '/api/v1/system/scans')
      result = jsonResponse(scanFixture('fixture', CHECKED));
    else result = await market.fetch(request.url(), { method: 'GET' });
    await route.fulfill({
      status: result.status,
      headers: Object.fromEntries(result.headers),
      body: Buffer.from(await result.arrayBuffer()),
    });
  });
  return { behavior, calls, rejected, errors };
}
function clean(network: Awaited<ReturnType<typeof routes>>) {
  expect(network.rejected).toEqual([]);
  expect(network.errors).toEqual([]);
  expect(network.calls.some((path) => path.startsWith('/api/v1/simulations/'))).toBe(false);
}
async function open(page: Page) {
  await page.getByRole('button', { name: /运行提醒 (2|21) · 测试范围/ }).click();
  return page.getByRole('region', { name: '后台任务提醒', exact: true });
}
for (const viewport of [
  { width: 1440, height: 900 },
  { width: 1024, height: 768 },
  { width: 390, height: 844 },
]) {
  test(`GET-only current attention and preserved original records ${viewport.width}`, async ({
    page,
  }) => {
    await page.setViewportSize(viewport);
    const network = await routes(page);
    await page.goto('/?page=market');
    const panel = await open(page);
    await expect(panel.locator('.sys-alert-record')).toHaveCount(2);
    await expect(panel.getByLabel('当前关注数量')).toHaveText('当前需核对1当前待证据1历史错过3');
    await expect(panel.getByRole('heading', { name: '当前后继窗口仍有登记缺口' })).toBeVisible();
    await captureComparisonViewport(
      page,
      panel.locator('.sys-alert-counts'),
      picture(viewport.width, 'current'),
    );
    await panel.getByRole('button', { name: '全部记录', exact: true }).click();
    await expect(panel.locator('.sys-alert-record')).toHaveCount(7);
    await expect(panel.locator('.sys-alert-record[data-current="false"]')).toHaveCount(5);
    const successor = panel
      .locator('.sys-alert-record')
      .filter({ has: page.getByRole('heading', { name: 'TEST 原始登记 5', exact: true }) });
    await expect(successor).toContainText('后继窗口已登记');
    await expect(successor).toContainText('原始诊断保留，不表示故障已恢复');
    await successor.getByText('查看当前关注核验依据', { exact: true }).click();
    await expect(successor.getByText('已登记后继', { exact: true })).toBeVisible();
    await panel.getByText('查看原始记录状态', { exact: true }).click();
    await expect(panel.locator('.sys-alert-raw-counts')).toContainText('待处理6');
    await captureComparisonViewport(page, successor, picture(viewport.width, 'history'));
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(
      true,
    );
    await expect(page.getByRole('navigation', { name: '主导航' }).getByRole('button')).toHaveCount(
      3,
    );
    expect(page.url()).toContain('?page=market');
    clean(network);
  });
}
test('GET-only changed current context does not mix pagination, refresh restores verified append', async ({
  page,
}) => {
  const network = await routes(page, true);
  await page.goto('/?page=market');
  const panel = await open(page);
  await expect(panel.locator('.sys-alert-record')).toHaveCount(20);
  network.behavior.failure = 'changed';
  await panel.getByRole('button', { name: '再加载 20 条提醒' }).click();
  await expect(panel.getByRole('alert')).toContainText('未混入新的分页记录');
  await expect(panel.locator('.sys-alert-record')).toHaveCount(20);
  network.behavior.failure = null;
  await panel.getByRole('button', { name: '刷新提醒列表' }).click();
  await expect(panel.getByRole('button', { name: '再加载 20 条提醒' })).toBeEnabled();
  await panel.getByRole('button', { name: '再加载 20 条提醒' }).click();
  await expect(panel.locator('.sys-alert-record')).toHaveCount(21);
  clean(network);
});
for (const failure of ['bad', 'forbidden', 'unavailable'] as const) {
  test(`GET-only ${failure} does not present old current evidence as a healthy zero`, async ({
    page,
  }) => {
    const network = await routes(page);
    await page.goto('/?page=market');
    const panel = await open(page);
    await expect(panel.locator('.sys-alert-record')).toHaveCount(2);
    network.behavior.failure = failure;
    await panel.getByRole('button', { name: '刷新提醒列表' }).click();
    await expect(panel.getByRole('alert')).toBeVisible();
    await expect(panel.locator('.sys-alert-record')).toHaveCount(failure === 'unavailable' ? 2 : 0);
    if (failure === 'unavailable')
      await expect(panel.getByRole('alert')).toContainText('旧记录，不代表当前状态');
    await expect(panel).not.toContainText('PRIVATE_REFUSAL');
    await expect(page.getByRole('navigation', { name: '主导航' }).getByRole('button')).toHaveCount(
      3,
    );
    clean(network);
  });
}
