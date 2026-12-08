import { openAdvancedTools } from './advanced-tools';
import { fulfillDisabledMonitor } from './monitor-fixtures';
import { createHash } from 'node:crypto';
import { fileURLToPath } from 'node:url';
import { expect, test, type Page } from '@playwright/test';
import { createTestService, jsonResponse, TEST_INSTRUMENT } from '../src/market/api.test-support';
import type { AlertFilter, AlertScope, AlertsPage, SystemAlert } from '../src/platform/alerts-api';
import type { ScansResponse } from '../src/platform/scans-api';
import { TEMPLATE_FIXTURES } from '../src/strategies/strategy.test-support';
import { captureComparisonViewport } from './comparison-screenshots';
import { scanFixture } from './scan-fixtures';
import { testAttention, testAttentionItem } from '../src/platform/alerts.test-support';

// Real Chromium against the already running frontend, with explicit synthetic
// GET responses only. This does not establish PostgreSQL or Worker health.
const ORIGIN = 'http://127.0.0.1:5173';
const CHECKED = '2026-10-12T08:00:00.000000Z';
const COVERAGE = ['market_research', 'registered_observation', 'backtest'] as const;

function scanPage(scope: AlertScope, behavior: string): ScansResponse {
  return scanFixture(scope, CHECKED, behavior);
}

function nextCursor(scope: string, status: string) {
  return Buffer.from(`fixture:${scope}:${status}:offset20`).toString('base64url');
}

function records(scope: AlertScope): SystemAlert[] {
  return Array.from({ length: 25 }, (_, index) => {
    const state = index === 1 ? 'recovered' : index === 2 ? 'closed' : 'active';
    const kind = COVERAGE[index % COVERAGE.length];
    const occurred = new Date(Date.parse(CHECKED) - (index + 2) * 60_000).toISOString();
    return {
      id: createHash('sha256').update(`TEST:alerts:${scope}:${index}`).digest('hex'),
      kind,
      object_id: `10000000-0000-4000-8000-${(index + 1).toString().padStart(12, '0')}`,
      instrument_id: scope === 'fixture' ? 'TEST:alerts-fixture' : 'XSHG:510300',
      occurred_at: occurred,
      severity: state === 'recovered' ? 'warning' : 'error',
      state,
      reason_code: state === 'recovered' ? 'LEASE_EXPIRED' : 'PROCESSING_FAILED',
      message: `TEST 合成响应 · ${scope === 'fixture' ? '测试' : '真实查询'}范围 · 第 ${index + 1} 项任务异常`,
      suggested_action: '核对任务输入与后台记录；本浏览器验收没有运行真实后台任务。',
      attempt: 1,
      source_status:
        state === 'recovered' ? 'succeeded' : state === 'closed' ? 'cancelled' : 'failed',
      recovery:
        state === 'recovered'
          ? {
              occurred_at: new Date(Date.parse(occurred) + 30_000).toISOString(),
              attempt: 2,
              message: 'TEST 合成恢复事实：同一任务第二次尝试成功；不代表真实服务恢复。',
            }
          : null,
      confirmation: null,
      account_job: null,
      comparison_job: null,
      prediction: null,
      decision_window: null,
    };
  });
}

function fixturePage(
  scope: AlertScope,
  status: AlertFilter,
  offset = 0,
  generation = 0,
): AlertsPage {
  const all = records(scope);
  const filtered = status === 'active' ? all.filter((item) => item.state === 'active') : all;
  return {
    scope,
    checked_at: new Date(Date.parse(CHECKED) + generation * 1000).toISOString(),
    coverage: [
      ...COVERAGE,
      'order_confirmation',
      'corporate_action',
      'account_valuation',
      'account_comparison',
      'prediction_maturity',
      'decision_window',
    ],
    counts: { active: 23, recovered: 1, closed: 1, waiting: 0 },
    attention: {
      ...testAttention(all),
      items: filtered.slice(offset, offset + 20).map(testAttentionItem),
    },
    filtered_count: filtered.length,
    items: filtered.slice(offset, offset + 20),
    next_cursor: offset + 20 < filtered.length ? nextCursor(scope, status) : null,
  };
}

async function routes(page: Page, mode: 'demo' | 'real' = 'demo') {
  const market = createTestService();
  const allowed = new Set([
    '/api/v1/market-categories',
    '/api/v1/instruments',
    '/api/v1/watchlist',
    '/api/v1/research/collection-status',
    '/api/v1/research/runs',
    '/api/v1/strategies/templates',
    '/api/v1/strategies/drafts',
    '/api/v1/strategies/releases',
    ...['overview', 'bars', 'profile', 'distributions', 'observations'].map(
      (section) => `/api/v1/instruments/${TEST_INSTRUMENT.id}/${section}`,
    ),
  ]);
  const calls: { path: string; scope: string | null; cursor: string | null }[] = [];
  const rejected: string[] = [];
  const pageErrors: string[] = [];
  const behavior = {
    unavailable: false,
    conflictNext: false,
    readGeneration: 0,
    tasksEmpty: false,
    scans: 'fresh',
  };
  page.on('pageerror', (error) => pageErrors.push(error.message));
  await page.addInitScript((initialMode) => {
    sessionStorage.setItem('laicai.mode', JSON.stringify(initialMode));
  }, mode);
  await page.route('**/*', async (route) => {
    const request = route.request();
    const url = new URL(request.url());
    const path = decodeURIComponent(url.pathname);
    const api = path === '/api' || path.startsWith('/api/');
    if (await fulfillDisabledMonitor(route, url)) return;
    if (!api && url.origin === ORIGIN && request.method() === 'GET') {
      await route.continue(); // Frontend assets only; no API is ever proxied.
      return;
    }
    if (
      !api ||
      url.origin !== ORIGIN ||
      request.method() !== 'GET' ||
      !(allowed.has(path) || ['/api/v1/system/alerts', '/api/v1/system/scans'].includes(path))
    ) {
      rejected.push(`${request.method()} ${path}`);
      await route.abort('blockedbyclient');
      throw new Error(`Unmocked or non-GET request rejected: ${request.method()} ${path}`);
    }
    calls.push({
      path,
      scope: url.searchParams.get('scope'),
      cursor: url.searchParams.get('cursor'),
    });
    let response: Response;
    if (path === '/api/v1/system/scans') {
      const scope = url.searchParams.get('scope');
      expect(['real', 'fixture']).toContain(scope);
      expect([...url.searchParams.keys()]).toEqual(['scope']);
      response =
        behavior.scans === 'unavailable'
          ? jsonResponse(
              { detail: { code: 'SCANS_STORAGE_UNAVAILABLE', message: 'TEST 扫描读取失败' } },
              503,
            )
          : jsonResponse(scanPage(scope as AlertScope, behavior.scans));
    } else if (path === '/api/v1/system/alerts') {
      const scope = url.searchParams.get('scope');
      const status = url.searchParams.get('status');
      const cursor = url.searchParams.get('cursor');
      expect(['real', 'fixture']).toContain(scope);
      expect(['active', 'all']).toContain(status);
      expect(url.searchParams.get('limit')).toBe('20');
      expect(
        [...url.searchParams.keys()].every((key) =>
          ['scope', 'status', 'limit', 'cursor'].includes(key),
        ),
      ).toBe(true);
      if (behavior.unavailable)
        response = jsonResponse(
          { detail: { code: 'ALERTS_STORAGE_UNAVAILABLE', message: 'TEST 服务读取失败' } },
          503,
        );
      else if (cursor && behavior.conflictNext)
        response = jsonResponse(
          { detail: { code: 'ALERTS_CONTEXT_CHANGED', message: 'TEST 快照已变化' } },
          409,
        );
      else {
        if (cursor) expect(cursor).toBe(nextCursor(scope!, status!));
        const body = fixturePage(
          scope as AlertScope,
          status as AlertFilter,
          cursor ? 20 : 0,
          behavior.readGeneration,
        );
        response = jsonResponse(
          behavior.tasksEmpty
            ? {
                ...body,
                counts: { active: 0, recovered: 0, closed: 0, waiting: 0 },
                attention: testAttention([]),
                filtered_count: 0,
                items: [],
                next_cursor: null,
              }
            : body,
        );
      }
    } else if (path === '/api/v1/strategies/templates') {
      response = jsonResponse({ items: TEMPLATE_FIXTURES });
    } else if (['/api/v1/strategies/drafts', '/api/v1/strategies/releases'].includes(path)) {
      response = jsonResponse({ items: [] });
    } else {
      response = await market.fetch(request.url(), { method: 'GET' });
      expect(response.status).toBe(200);
    }
    await route.fulfill({
      status: response.status,
      headers: Object.fromEntries(response.headers),
      body: Buffer.from(await response.arrayBuffer()),
    });
  });
  return { calls, rejected, pageErrors, behavior };
}

async function cleanNetwork(network: Awaited<ReturnType<typeof routes>>) {
  expect(network.rejected).toEqual([]);
  expect(network.pageErrors).toEqual([]);
}

async function openAlerts(page: Page) {
  await page.getByRole('button', { name: /^运行提醒 23/ }).click();
  const panel = page.getByRole('region', { name: '后台任务提醒', exact: true });
  await expect(panel).toBeVisible();
  await expect(panel.locator('.sys-alert-record')).toHaveCount(20);
  return panel;
}

for (const viewport of [
  { width: 1440, height: 900 },
  { width: 1024, height: 768 },
  { width: 390, height: 844 },
]) {
  test(`route fixture: compact same-page alerts and recovery details ${viewport.width}`, async ({
    page,
  }) => {
    await page.setViewportSize(viewport);
    const network = await routes(page);
    await page.goto('/?page=market');
    const trigger = page.getByRole('button', { name: '运行提醒 23 · 测试范围', exact: true });
    await expect(trigger).toBeVisible();
    const navigation = page.getByRole('navigation', { name: '主导航' });
    await expect(navigation.getByRole('button')).toHaveCount(3);
    await expect(navigation.getByRole('button')).toHaveText(['市场', '策略', '模拟盘']);
    await expect(page.getByText('视觉预览 · 演示数据', { exact: true })).toBeAttached();
    await expect(page.getByRole('region', { name: '后台任务提醒' })).toHaveCount(0);
    await expect(page.locator('.primary-price')).toBeInViewport();
    await expect(page.locator('.price-chart canvas').first()).toBeVisible();
    expect(
      await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth),
    ).toBe(true);
    const header = await page.locator('.site-header').boundingBox();
    expect(header!.height).toBeLessThanOrEqual(viewport.width < 640 ? 150 : 100);
    await page.mouse.move(0, 0);
    await page.screenshot({
      path: fileURLToPath(
        new URL(
          `../../docs/assets/timeline-regression-system-${viewport.width}-tasks.png`,
          import.meta.url,
        ),
      ),
      fullPage: false,
      animations: 'disabled',
    });

    const panel = await openAlerts(page);
    await expect(panel).toContainText('当前为 TEST 合成任务范围，不代表真实市场运行。');
    await expect(panel).toContainText('不展示金融账本');
    await panel.getByRole('button', { name: '全部记录', exact: true }).click();
    await expect(panel.getByRole('button', { name: '全部记录', exact: true })).toHaveAttribute(
      'aria-pressed',
      'true',
    );
    const recovered = panel.locator('.sys-alert-record[data-state="recovered"]');
    await expect(recovered).toHaveCount(1);
    await recovered.locator('summary').click();
    await expect(recovered).toContainText('同一任务第 2 次成功尝试');
    await expect(recovered).toContainText('TEST 合成恢复事实');
    await expect(recovered.locator('details')).toHaveAttribute('open', '');
    await captureComparisonViewport(
      page,
      panel.locator('.sys-alert-heading'),
      fileURLToPath(
        new URL(
          `../../docs/assets/timeline-regression-system-${viewport.width}-tasks-expanded.png`,
          import.meta.url,
        ),
      ),
    );
    await panel.getByRole('button', { name: '再加载 20 条提醒', exact: true }).click();
    await expect(panel.locator('.sys-alert-record')).toHaveCount(25);
    await expect(panel).toContainText('已显示 25 / 25 条');
    const closed = panel.locator('.sys-alert-record[data-state="closed"]');
    await closed.locator('summary').click();
    await expect(closed).toContainText('关闭不等于成功恢复');
    await panel.getByRole('button', { name: '收起提醒', exact: true }).click();
    await expect(panel).toHaveCount(0);
    await expect(trigger).toBeFocused();
    expect(new URL(page.url()).searchParams.get('page')).toBe('market');
    expect(
      network.calls
        .filter((call) => call.path.endsWith('/system/alerts'))
        .every((call) => call.scope === 'fixture'),
    ).toBe(true);
    await cleanNetwork(network);
  });
}

test('route fixture: active pagination and 409 retain one fixed page without mixing records', async ({
  page,
}) => {
  const network = await routes(page);
  await page.goto('/?page=market');
  const panel = await openAlerts(page);
  expect(await panel.locator('.sys-alert-record[data-state="active"]').count()).toBe(20);
  await panel.getByRole('button', { name: '再加载 20 条提醒', exact: true }).click();
  await expect(panel.locator('.sys-alert-record')).toHaveCount(23);
  await expect(panel).toContainText('已显示 23 / 23 条');
  network.behavior.readGeneration += 1; // A new server read has a new checked_at.
  await panel.getByRole('button', { name: '刷新提醒列表', exact: true }).click();
  await expect(panel.locator('.sys-alert-record')).toHaveCount(20);
  network.behavior.conflictNext = true;
  await panel.getByRole('button', { name: '再加载 20 条提醒', exact: true }).click();
  await expect(panel.getByRole('alert')).toContainText('刷新');
  await expect(panel.getByRole('alert')).toContainText('旧记录');
  await expect(panel.locator('.sys-alert-record')).toHaveCount(20);
  await expect(panel.getByRole('button', { name: '再加载 20 条提醒', exact: true })).toBeDisabled();
  network.behavior.conflictNext = false;
  network.behavior.readGeneration += 1;
  await panel.getByRole('button', { name: '刷新提醒列表', exact: true }).click();
  await expect(panel.getByRole('alert')).toHaveCount(0);
  await expect(panel.getByRole('button', { name: '再加载 20 条提醒', exact: true })).toBeEnabled();
  await cleanNetwork(network);
});

test('route fixture: local 503 never blocks the three existing navigation entries', async ({
  page,
}) => {
  const network = await routes(page);
  network.behavior.unavailable = true;
  await page.goto('/?page=market');
  await page.getByRole('button', { name: /运行提醒 待核对.*测试范围.*更新失败/ }).click();
  const panel = page.getByRole('region', { name: '后台任务提醒' });
  await expect(panel.getByRole('alert')).toBeVisible();
  await expect(panel.locator('.sys-alert-record')).toHaveCount(0);
  await expect(panel).not.toContainText('未发现待处理');
  const navigation = page.getByRole('navigation', { name: '主导航' });
  for (const [name, value] of [
    ['策略', 'strategies'],
    ['模拟盘', 'simulation'],
    ['市场', 'market'],
  ]) {
    await navigation.getByRole('button', { name, exact: true }).click();
    await expect.poll(() => new URL(page.url()).searchParams.get('page')).toBe(value);
    await expect(panel.getByRole('alert')).toBeVisible();
  }
  await cleanNetwork(network);
});

test('route fixture: switching demo and real clears the other scope without a write', async ({
  page,
}) => {
  const network = await routes(page);
  await page.goto('/?page=market');
  let panel = await openAlerts(page);
  await expect(panel.locator('.sys-alert-record').first()).toContainText('测试范围');
  await page.getByRole('button', { name: '预览设置', exact: true }).click();
  await page.getByRole('combobox', { name: '数据模式', exact: true }).selectOption('real');
  await expect(page.getByRole('region', { name: '后台任务提醒' })).toHaveCount(0);
  await expect(
    page.getByRole('button', { name: '运行提醒 23 · 真实范围', exact: true }),
  ).toBeVisible();
  panel = await openAlerts(page);
  await expect(panel.locator('.sys-alert-record').first()).toContainText('真实查询范围');
  await expect(panel).not.toContainText('TEST:alerts-fixture');
  await panel.getByRole('button', { name: '收起提醒', exact: true }).click();
  await page.getByRole('combobox', { name: '数据模式', exact: true }).selectOption('demo');
  await expect(page.getByRole('region', { name: '后台任务提醒' })).toHaveCount(0);
  await expect(
    page.getByRole('button', { name: '运行提醒 23 · 测试范围', exact: true }),
  ).toBeVisible();
  panel = await openAlerts(page);
  await expect(panel.locator('.sys-alert-record').first()).toContainText('测试范围');
  await expect(panel).not.toContainText('真实查询范围');
  expect(
    new Set(
      network.calls
        .filter((call) => call.path.endsWith('/system/alerts'))
        .map((call) => call.scope),
    ),
  ).toEqual(new Set(['fixture', 'real']));
  await cleanNetwork(network);
});

for (const viewport of [
  { width: 1440, height: 900 },
  { width: 1024, height: 768 },
  { width: 390, height: 844 },
]) {
  test(`route fixture: zero task failures still exposes overdue scans ${viewport.width}`, async ({
    page,
  }) => {
    await page.setViewportSize(viewport);
    const network = await routes(page, 'real');
    network.behavior.tasksEmpty = true;
    network.behavior.scans = 'late';
    await page.goto('/?page=market');
    const trigger = page.getByRole('button', { name: '运行提醒 0 · 真实范围 · 扫描待核对' });
    await expect(trigger).toHaveAttribute('data-attention', 'true');
    await expect(trigger).toBeInViewport();
    await page.screenshot({
      path: fileURLToPath(
        new URL(
          `../../docs/assets/timeline-regression-system-${viewport.width}-overdue-top.png`,
          import.meta.url,
        ),
      ),
      fullPage: false,
      animations: 'disabled',
    });
    await trigger.click();
    const panel = page.getByRole('region', { name: '后台任务提醒', exact: true });
    const scans = page.getByRole('region', { name: '后台扫描状态', exact: true });
    await expect(scans).toBeVisible();
    await scans.locator('summary').click();
    await expect(scans.getByText('扫描已超时', { exact: true })).toHaveCount(15);
    await expect(panel.locator('.sys-alert-record')).toHaveCount(0);
    await expect(panel).toContainText('这不代表整个系统正常');
    await expect(scans).toContainText('不生成恢复历史');
    await captureComparisonViewport(
      page,
      panel.locator('.sys-alert-heading'),
      fileURLToPath(
        new URL(
          `../../docs/assets/timeline-regression-system-${viewport.width}-overdue-expanded.png`,
          import.meta.url,
        ),
      ),
    );
    expect(
      await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth),
    ).toBe(true);
    network.behavior.scans = 'fresh';
    await scans.getByRole('button', { name: '刷新扫描状态', exact: true }).click();
    await expect(scans.getByText('近期完成扫描', { exact: true })).toHaveCount(15);
    await expect(
      page.getByRole('button', { name: '运行提醒 0 · 真实范围', exact: true }),
    ).toHaveAttribute('data-attention', 'false');
    await expect(panel.locator('.sys-alert-counts')).toContainText('当前需核对0');
    await expect(panel.locator('.sys-alert-record')).toHaveCount(0);
    await cleanNetwork(network);
  });
}

test('route fixture: scan refresh never replaces an appended task context', async ({ page }) => {
  const network = await routes(page, 'real');
  await page.goto('/?page=market');
  const panel = await openAlerts(page);
  await panel.getByRole('button', { name: '再加载 20 条提醒', exact: true }).click();
  await expect(panel.locator('.sys-alert-record')).toHaveCount(23);
  const taskCalls = network.calls.filter((call) => call.path.endsWith('/system/alerts')).length;
  const originalRead = await panel.locator('.sys-alert-list-toolbar').innerText();
  network.behavior.readGeneration += 1;
  network.behavior.scans = 'late';
  const scans = page.getByRole('region', { name: '后台扫描状态', exact: true });
  await scans.getByRole('button', { name: '刷新扫描状态', exact: true }).click();
  await scans.locator('summary').click();
  await expect(scans.getByText('扫描已超时', { exact: true })).toHaveCount(15);
  await expect(panel.locator('.sys-alert-record')).toHaveCount(23);
  expect(await panel.locator('.sys-alert-list-toolbar').innerText()).toBe(originalRead);
  expect(network.calls.filter((call) => call.path.endsWith('/system/alerts')).length).toBe(
    taskCalls,
  );
  await cleanNetwork(network);
});

test('route fixture: scan 503 is visible with zero task reminders and navigation remains usable', async ({
  page,
}) => {
  const network = await routes(page, 'real');
  network.behavior.tasksEmpty = true;
  network.behavior.scans = 'unavailable';
  await page.goto('/?page=market');
  const trigger = page.getByRole('button', { name: '运行提醒 0 · 真实范围 · 扫描待核对' });
  await expect(trigger).toHaveAttribute('data-attention', 'true');
  await trigger.click();
  const scans = page.getByRole('region', { name: '后台扫描状态', exact: true });
  await scans.locator('summary').click();
  await expect(
    scans.locator('.sys-scans-components').getByText('待核对', { exact: true }),
  ).toHaveCount(15);
  await expect(scans).toContainText('不代表后台没有异常');
  await openAdvancedTools(page);
  await page
    .getByRole('navigation', { name: '主导航' })
    .getByRole('button', { name: '策略', exact: true })
    .click();
  await expect.poll(() => new URL(page.url()).searchParams.get('page')).toBe('strategies');
  await expect(scans).toBeVisible();
  await cleanNetwork(network);
});

test('route fixture: expired fresh readings never remain green or become recovery records', async ({
  page,
}) => {
  const network = await routes(page, 'real');
  network.behavior.tasksEmpty = true;
  network.behavior.scans = 'expired';
  await page.goto('/?page=market');
  await page.getByRole('button', { name: '运行提醒 0 · 真实范围 · 扫描待核对' }).click();
  const scans = page.getByRole('region', { name: '后台扫描状态', exact: true });
  await scans.locator('summary').click();
  await expect(scans.getByText('近期完成扫描', { exact: true })).toHaveCount(0);
  await expect(
    scans.locator('.sys-scans-components').getByText('待核对', { exact: true }),
  ).toHaveCount(15);
  await expect(scans).toContainText('扫描读取已过期');
  await expect(page.locator('.sys-alert-record[data-state="recovered"]')).toHaveCount(0);
  await cleanNetwork(network);
});

for (const viewport of [
  { width: 1440, height: 900 },
  { width: 1024, height: 768 },
  { width: 390, height: 844 },
]) {
  test(`route fixture: full fourteen-scan summary and same-page evidence ${viewport.width}`, async ({
    page,
  }) => {
    await page.setViewportSize(viewport);
    const network = await routes(page);
    network.behavior.scans = 'mixed';
    await page.goto('/?page=market');
    const panel = await openAlerts(page);
    const scans = panel.getByRole('region', { name: '后台扫描状态', exact: true });
    await expect(scans.locator('dl[aria-label="后台扫描汇总"] dd')).toHaveText([
      '2',
      '2',
      '4',
      '7',
    ]);
    await expect(scans.locator('details')).not.toHaveAttribute('open');
    await expect(scans.getByText('扫描已返回 · 部分处理失败', { exact: true })).not.toBeVisible();
    await captureComparisonViewport(
      page,
      scans,
      fileURLToPath(
        new URL(`../../docs/assets/timeline-scans-${viewport.width}-summary.png`, import.meta.url),
      ),
    );
    const taskCount = await panel.locator('.sys-alert-record').count();
    const taskRequests = network.calls.filter((call) =>
      call.path.endsWith('/system/alerts'),
    ).length;
    await scans.locator('summary').click();
    const details = scans.locator('dl[aria-label="15 项后台扫描状态"]');
    await expect(details.locator(':scope > div')).toHaveCount(15);
    await expect(details.getByText('扫描已返回 · 部分处理失败', { exact: true })).toBeVisible();
    await expect(details.getByText('尚未开始', { exact: true })).toBeVisible();
    await expect(details.getByText('扫描进行中', { exact: true })).toBeVisible();
    await expect(details.getByText('扫描异常返回', { exact: true })).toBeVisible();
    await expect(details.getByText('属于真实范围，本次不读取', { exact: true })).toHaveCount(7);
    await expect(details.getByText('共享扫描（非私有任务结果）', { exact: true })).toHaveCount(8);
    await expect(scans).toContainText('不生成恢复历史');
    await captureComparisonViewport(
      page,
      scans.locator('summary'),
      fileURLToPath(
        new URL(`../../docs/assets/timeline-scans-${viewport.width}-details.png`, import.meta.url),
      ),
    );
    expect(await panel.locator('.sys-alert-record').count()).toBe(taskCount);
    expect(network.calls.filter((call) => call.path.endsWith('/system/alerts')).length).toBe(
      taskRequests,
    );
    expect(
      await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth),
    ).toBe(true);
    await cleanNetwork(network);
  });
}
