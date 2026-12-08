import { openAdvancedTools } from './advanced-tools';
import { fulfillDisabledMonitor } from './monitor-fixtures';
import { createHash } from 'node:crypto';
import { fileURLToPath } from 'node:url';
import { expect, test, type Page } from '@playwright/test';
import { testAttention, testAttentionItem } from '../src/platform/alerts.test-support';
import { createTestService, jsonResponse, TEST_INSTRUMENT } from '../src/market/api.test-support';
import {
  ALERT_COVERAGE,
  type AlertScope,
  type AlertsPage,
  type SystemAlert,
} from '../src/platform/alerts-api';
import type { ScansResponse } from '../src/platform/scans-api';
import { TEMPLATE_FIXTURES } from '../src/strategies/strategy.test-support';
import { captureComparisonViewport } from './comparison-screenshots';
import { scanFixture } from './scan-fixtures';

// Synthetic GET route responses, never a live API, financial permission or Worker check.
const ORIGIN = 'http://127.0.0.1:5173';
const CHECKED = '2026-10-16T08:00:00.000000Z';
const OWNER = 'b1234567-1234-1234-1234-123456789abc';
const WAIT_ORDER = 'a'.repeat(64);
const BENCHMARK_ORDER = 'b'.repeat(64);
const hash = (value: string) => createHash('sha256').update(value).digest('hex');

function records(scope: AlertScope): SystemAlert[] {
  const base = {
    kind: 'order_confirmation' as const,
    instrument_id: scope === 'fixture' ? 'TEST:confirmation-alerts' : 'XSHG:510300',
    attempt: 1,
    recovery: null,
    account_job: null,
    comparison_job: null,
    prediction: null,
    decision_window: null,
    confirmation: {
      account_id: OWNER,
      account_role: 'strategy' as const,
      order_id: WAIT_ORDER,
      due_at: '2026-10-16T07:00:00Z',
      next_attempt_at: '2026-10-16T08:15:00Z',
    },
  };
  return [
    {
      ...base,
      id: hash('TEST:confirmation:waiting'),
      object_id: '10000000-0000-4000-8000-000000000001',
      occurred_at: '2026-10-16T07:59:00Z',
      severity: 'info',
      state: 'waiting',
      reason_code: 'CONFIRMATION_WAITING_EVIDENCE',
      source_status: 'waiting_evidence',
      message: 'TEST 合成确认 · 等待原开盘依据',
      suggested_action: '等候原始确认依据；不重复下单，不用样例价格补造成交。',
    },
    {
      ...base,
      id: hash('TEST:confirmation:failure'),
      object_id: '10000000-0000-4000-8000-000000000002',
      occurred_at: '2026-10-16T07:58:00Z',
      severity: 'error',
      state: 'active',
      reason_code: 'PROCESSING_FAILED',
      source_status: 'failed',
      confirmation: { ...base.confirmation, order_id: 'c'.repeat(64), next_attempt_at: null },
      message: 'TEST 合成确认 · 有限确认任务失败',
      suggested_action: '核对原订单和后台事实；本浏览器场景不运行确认任务。',
    },
    {
      ...base,
      id: hash('TEST:confirmation:recovery'),
      object_id: '10000000-0000-4000-8000-000000000003',
      occurred_at: '2026-10-16T07:57:00Z',
      severity: 'warning',
      state: 'recovered',
      reason_code: 'LEASE_EXPIRED',
      source_status: 'succeeded',
      confirmation: {
        ...base.confirmation,
        account_role: 'benchmark',
        order_id: BENCHMARK_ORDER,
        next_attempt_at: null,
      },
      recovery: {
        occurred_at: '2026-10-16T07:58:30Z',
        attempt: 2,
        message: 'TEST 合成事实：同一基准确认任务后续尝试已结束。',
      },
      message: 'TEST 合成确认 · 基准任务后续尝试结束',
      suggested_action: '从可见策略账户查看独立基准；任务完成不代表已成交。',
    },
  ];
}

function alertPage(scope: AlertScope, all: boolean): AlertsPage {
  return {
    scope,
    checked_at: CHECKED,
    coverage: [...ALERT_COVERAGE],
    counts: { active: 1, recovered: 1, closed: 0, waiting: 1 },
    attention: {
      ...testAttention(records(scope)),
      items: records(scope)
        .filter((item) => all || item.state === 'active' || item.state === 'waiting')
        .map(testAttentionItem),
    },
    filtered_count: all ? 3 : 2,
    items: records(scope).filter(
      (item) => all || item.state === 'active' || item.state === 'waiting',
    ),
    next_cursor: null,
  };
}
function scans(scope: AlertScope): ScansResponse {
  return scanFixture(scope, CHECKED);
}

async function routes(page: Page) {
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
    '/api/v1/system/alerts',
    '/api/v1/system/scans',
  ]);
  const calls: { path: string; scope: string | null; method: string }[] = [];
  const rejected: string[] = [];
  const errors: string[] = [];
  const behavior = { withdrawn: false, wrongScope: false };
  page.on('pageerror', (error) => errors.push(error.message));
  await page.addInitScript(() => {
    sessionStorage.setItem('laicai.mode', '"demo"');
  });
  await page.route('**/*', async (route) => {
    const request = route.request();
    const url = new URL(request.url());
    const path = decodeURIComponent(url.pathname);
    const api = path === '/api' || path.startsWith('/api/');
    if (await fulfillDisabledMonitor(route, url)) return;
    if (!api && url.origin === ORIGIN && request.method() === 'GET') {
      await route.continue();
      return;
    }
    if (!api || url.origin !== ORIGIN || request.method() !== 'GET' || !allowed.has(path)) {
      rejected.push(`${request.method()} ${path}`);
      await route.abort('blockedbyclient');
      throw new Error(`Unmocked or non-GET request refused: ${request.method()} ${path}`);
    }
    const scope = url.searchParams.get('scope');
    calls.push({ path, scope, method: request.method() });
    let response: Response;
    if (path === '/api/v1/system/alerts') {
      expect(scope).toBe('fixture');
      expect(url.searchParams.get('limit')).toBe('20');
      expect(['active', 'all']).toContain(url.searchParams.get('status'));
      expect([...url.searchParams.keys()]).toEqual(['scope', 'status', 'limit']);
      response = behavior.withdrawn
        ? jsonResponse(
            {
              detail: {
                code: 'ALERTS_FIXTURE_ISOLATION_REQUIRED',
                message: 'PRIVATE_TOKEN_DO_NOT_RENDER',
              },
            },
            403,
          )
        : jsonResponse(
            alertPage(
              behavior.wrongScope ? 'real' : 'fixture',
              url.searchParams.get('status') === 'all',
            ),
          );
    } else if (path === '/api/v1/system/scans') {
      expect(scope).toBe('fixture');
      expect([...url.searchParams.keys()]).toEqual(['scope']);
      response = jsonResponse(scans('fixture'));
    } else if (path === '/api/v1/strategies/templates')
      response = jsonResponse({ items: TEMPLATE_FIXTURES });
    else if (['/api/v1/strategies/drafts', '/api/v1/strategies/releases'].includes(path))
      response = jsonResponse({ items: [] });
    else {
      response = await market.fetch(request.url(), { method: 'GET' });
      expect(response.status).toBe(200);
    }
    await route.fulfill({
      status: response.status,
      headers: Object.fromEntries(response.headers),
      body: Buffer.from(await response.arrayBuffer()),
    });
  });
  return { calls, rejected, errors, behavior };
}
function cleanNetwork(network: Awaited<ReturnType<typeof routes>>) {
  expect(network.rejected).toEqual([]);
  expect(network.errors).toEqual([]);
  expect(network.calls.every((call) => call.method === 'GET')).toBe(true);
  expect(
    network.calls
      .filter((call) => call.path.startsWith('/api/v1/system/'))
      .every((call) => call.scope === 'fixture'),
  ).toBe(true);
  expect(network.calls.some((call) => call.path.startsWith('/api/v1/simulations/'))).toBe(false);
}
async function open(page: Page) {
  const trigger = page.getByRole('button', { name: '运行提醒 2 · 测试范围', exact: true });
  await expect(trigger).toBeVisible();
  await trigger.click();
  const panel = page.getByRole('region', { name: '后台任务提醒', exact: true });
  await expect(panel.locator('.sys-alert-record')).toHaveCount(2);
  return panel;
}
const viewports = [
  { width: 1440, height: 900 },
  { width: 1024, height: 768 },
  { width: 390, height: 844 },
];
for (const viewport of viewports) {
  test(`GET fixture: confirmation waiting, failure and benchmark recovery ${viewport.width}`, async ({
    page,
  }) => {
    await page.setViewportSize(viewport);
    const network = await routes(page);
    await page.goto('/?page=market');
    await expect(page.locator('.price-chart canvas').first()).toBeVisible();
    const panel = await open(page);
    const original = page.url();
    await expect(panel.locator('.sys-alert-counts dd')).toHaveText(['1', '1', '0']);
    const waiting = panel.locator('.sys-alert-record[data-state="waiting"]');
    const fault = panel.locator('.sys-alert-record[data-state="active"]');
    await expect(waiting).toHaveAttribute('data-severity', 'info');
    await expect(waiting.getByText('待证据', { exact: true })).toBeVisible();
    await expect(waiting.getByText('信息', { exact: true })).toBeVisible();
    await expect(waiting.getByText('错误', { exact: true })).toHaveCount(0);
    await expect(fault).toHaveAttribute('data-severity', 'error');
    await expect(waiting).toContainText('计划不等于已经执行');
    await expect(waiting).toContainText('不证明订单成交或资金已释放');
    await expect(waiting.locator('time[datetime="2026-10-16T07:00:00Z"]')).toHaveCount(1);
    await expect(waiting.locator('time[datetime="2026-10-16T08:15:00Z"]')).toHaveCount(1);
    await captureComparisonViewport(
      page,
      panel.locator('.sys-alert-counts'),
      fileURLToPath(
        new URL(
          `../../docs/assets/timeline-regression-confirmation-${viewport.width}-summary.png`,
          import.meta.url,
        ),
      ),
    );
    await waiting.getByText('查看任务依据', { exact: true }).click();
    await expect(waiting.getByText(OWNER, { exact: true })).toBeVisible();
    await expect(waiting.getByText(WAIT_ORDER, { exact: true })).toBeVisible();
    await expect(waiting.getByText('检查尝试', { exact: true })).toBeVisible();
    await expect(waiting.getByText('故障尝试', { exact: true })).toHaveCount(0);
    await panel.getByRole('button', { name: '全部记录', exact: true }).click();
    const recovered = panel.locator('.sys-alert-record[data-state="recovered"]');
    await expect(recovered).toHaveCount(1);
    await expect(recovered).toContainText('独立基准确认');
    await recovered.getByText('查看任务依据与恢复记录', { exact: true }).click();
    await expect(recovered.getByText(OWNER, { exact: true })).toBeVisible();
    await expect(recovered.getByText(BENCHMARK_ORDER, { exact: true })).toBeVisible();
    await expect(recovered).toContainText('仅表示任务尝试结束，不证明成交或资金释放');
    await expect(recovered).toContainText('独立基准（由可见策略账户查看）');
    await expect(recovered).toContainText('未安排下一次自动检查');
    const link = recovered.getByRole('link', { name: '查看账户', exact: true });
    const target = new URL((await link.getAttribute('href'))!, ORIGIN);
    expect(target.origin).toBe(ORIGIN);
    expect(target.pathname).toBe('/');
    expect(target.hash).toBe('');
    expect([...target.searchParams]).toEqual([
      ['page', 'simulation'],
      ['simulation_scope', 'fixture'],
      ['account', OWNER],
    ]);
    await expect(link).not.toHaveAttribute('target');
    await captureComparisonViewport(
      page,
      recovered.locator('details'),
      fileURLToPath(
        new URL(
          `../../docs/assets/timeline-regression-confirmation-${viewport.width}-details.png`,
          import.meta.url,
        ),
      ),
    );
    expect(page.url()).toBe(original);
    await expect(page.getByRole('navigation', { name: '主导航' }).getByRole('button')).toHaveCount(
      3,
    );
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(
      true,
    );
    cleanNetwork(network);
  });
  test(`GET fixture: exact isolation refusal hides cached confirmation bindings ${viewport.width}`, async ({
    page,
  }) => {
    await page.setViewportSize(viewport);
    const network = await routes(page);
    await page.goto('/?page=market');
    const panel = await open(page);
    await panel.locator('.sys-alert-record[data-state="waiting"] summary').click();
    await expect(panel.getByText(WAIT_ORDER, { exact: true })).toBeVisible();
    network.behavior.withdrawn = true;
    await panel.getByRole('button', { name: '刷新提醒列表', exact: true }).click();
    await expect(panel.getByRole('alert')).toContainText('独立测试数据库');
    await expect(panel.locator('.sys-alert-record')).toHaveCount(0);
    await expect(panel.getByRole('link', { name: '查看账户' })).toHaveCount(0);
    await expect(panel.getByText(OWNER, { exact: true })).toHaveCount(0);
    await expect(panel.getByText(WAIT_ORDER, { exact: true })).toHaveCount(0);
    await expect(panel).not.toContainText('PRIVATE_TOKEN_DO_NOT_RENDER');
    await expect(panel).not.toContainText('本次读取未发现待处理');
    await openAdvancedTools(page);
    await page
      .getByRole('navigation', { name: '主导航' })
      .getByRole('button', { name: '策略', exact: true })
      .click();
    await expect(
      page.getByRole('heading', { name: '让每一次判断，都有依据。', exact: true }),
    ).toBeVisible();
    cleanNetwork(network);
  });
}
test('GET fixture: rejects a real response to a fixture request without showing owner or order', async ({
  page,
}) => {
  const network = await routes(page);
  network.behavior.wrongScope = true;
  await page.goto('/?page=market');
  await page.getByRole('button', { name: /运行提醒 待核对.*测试范围.*更新失败/ }).click();
  const panel = page.getByRole('region', { name: '后台任务提醒', exact: true });
  await expect(panel.getByRole('alert')).toContainText('未通过核验');
  await expect(panel.locator('.sys-alert-record')).toHaveCount(0);
  await expect(panel.getByRole('link', { name: '查看账户' })).toHaveCount(0);
  await expect(panel).not.toContainText('XSHG:510300');
  await expect(panel).not.toContainText(OWNER);
  cleanNetwork(network);
});
