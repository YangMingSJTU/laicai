import { fulfillDisabledMonitor } from './monitor-fixtures';
import { createHash } from 'node:crypto';
import { fileURLToPath } from 'node:url';
import { expect, test, type Page } from '@playwright/test';
import { testAttention } from '../src/platform/alerts.test-support';
import { createTestService, jsonResponse, TEST_INSTRUMENT } from '../src/market/api.test-support';
import {
  ALERT_COVERAGE,
  type AlertScope,
  type AlertsPage,
  type SystemAlert,
} from '../src/platform/alerts-api';
import type { ScansResponse } from '../src/platform/scans-api';
import { scanFixture } from './scan-fixtures';
import { captureComparisonViewport } from './comparison-screenshots';

// Synthetic, strictly GET-only route responses; no real API, database or Worker.
const ORIGIN = 'http://127.0.0.1:5173';
const CHECKED = '2026-10-16T08:00:00.000000Z';
const OWNER = 'b1234567-1234-1234-1234-123456789abc';
const PAST_PLAN = '2026-10-16T07:59:00Z';
const hash = (value: string) => createHash('sha256').update(value).digest('hex');
const COVERAGE = [
  'market_research',
  'registered_observation',
  'backtest',
  'order_confirmation',
  'corporate_action',
  'account_valuation',
  'account_comparison',
  'prediction_maturity',
  'decision_window',
] as const;

function records(scope: AlertScope): SystemAlert[] {
  const common = {
    object_id: OWNER,
    instrument_id: scope === 'fixture' ? 'TEST:account-job-alerts' : 'XSHG:510300',
    attempt: null,
    recovery: null,
    confirmation: null,
    comparison_job: null,
    prediction: null,
    decision_window: null,
  };
  return [
    {
      ...common,
      id: hash('TEST:account-job:corporate:strategy'),
      kind: 'corporate_action',
      occurred_at: '2026-10-16T07:59:00Z',
      severity: 'info',
      state: 'waiting',
      reason_code: 'ACCOUNT_JOB_WAITING_INPUT',
      source_status: 'blocked',
      message: 'TEST 合成诊断 · 公司行动依据待补充',
      suggested_action: '等待可核验的完整行动依据；缺少依据不是确定没有行动。',
      account_job: {
        account_id: OWNER,
        account_role: 'strategy',
        currency: 'CNY',
        current_revision: 4,
        last_seen_revision: 4,
        next_check_at: '2026-10-16T08:14:00Z',
      },
    },
    {
      ...common,
      id: hash('TEST:account-job:valuation:benchmark'),
      kind: 'account_valuation',
      occurred_at: '2026-10-16T07:58:00Z',
      severity: 'error',
      state: 'active',
      reason_code: 'ACCOUNT_JOB_BLOCKED',
      source_status: 'blocked',
      message: 'TEST 合成诊断 · 独立基准核算阻断',
      suggested_action: '核对原账本与核验记录；本浏览器场景不重算、不修改金融事实。',
      account_job: {
        account_id: OWNER,
        account_role: 'benchmark',
        currency: 'CNY',
        current_revision: 9,
        last_seen_revision: 7,
        // A persisted plan may already be past; it is not a completed scan.
        next_check_at: PAST_PLAN,
      },
    },
  ];
}

function alertPage(scope: AlertScope): AlertsPage {
  return {
    scope,
    checked_at: CHECKED,
    coverage: [...COVERAGE],
    counts: { active: 1, recovered: 0, closed: 0, waiting: 1 },
    attention: testAttention(records(scope)),
    filtered_count: 2,
    items: records(scope),
    next_cursor: null,
  };
}

function scans(): ScansResponse {
  return scanFixture('fixture', CHECKED);
}

async function routes(page: Page) {
  const market = createTestService();
  const allowed = new Set([
    '/api/v1/market-categories',
    '/api/v1/instruments',
    '/api/v1/watchlist',
    '/api/v1/research/collection-status',
    '/api/v1/research/runs',
    ...['overview', 'bars', 'profile', 'distributions', 'observations'].map(
      (section) => `/api/v1/instruments/${TEST_INSTRUMENT.id}/${section}`,
    ),
    '/api/v1/system/alerts',
    '/api/v1/system/scans',
  ]);
  const calls: { path: string; scope: string | null; method: string }[] = [];
  const rejected: string[] = [];
  const errors: string[] = [];
  const behavior = {
    withdrawn: false,
    wrongScope: false,
    refusal: null as null | 'html403' | 'empty404',
  };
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
      response = behavior.refusal
        ? new Response(
            behavior.refusal === 'html403' ? '<html>PRIVATE_ACCOUNT_JOB_DO_NOT_RENDER</html>' : '',
            {
              status: behavior.refusal === 'html403' ? 403 : 404,
              headers: {
                'Content-Type': behavior.refusal === 'html403' ? 'text/html' : 'text/plain',
              },
            },
          )
        : behavior.withdrawn
          ? jsonResponse(
              {
                detail: {
                  code: 'ALERTS_FIXTURE_ISOLATION_REQUIRED',
                  message: 'PRIVATE_ACCOUNT_JOB_DO_NOT_RENDER',
                },
              },
              403,
            )
          : jsonResponse(alertPage(behavior.wrongScope ? 'real' : 'fixture'));
    } else if (path === '/api/v1/system/scans') {
      expect(scope).toBe('fixture');
      expect([...url.searchParams.keys()]).toEqual(['scope']);
      response = jsonResponse(scans());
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
  await page.getByRole('button', { name: '运行提醒 2 · 测试范围', exact: true }).click();
  const panel = page.getByRole('region', { name: '后台任务提醒', exact: true });
  await expect(panel.locator('.sys-alert-record')).toHaveCount(2);
  return panel;
}

for (const viewport of [
  { width: 1440, height: 900 },
  { width: 1024, height: 768 },
  { width: 390, height: 844 },
]) {
  test(`GET fixture: current account checks, not run or recovery history ${viewport.width}`, async ({
    page,
  }) => {
    expect(ALERT_COVERAGE).toEqual(COVERAGE);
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
    await expect(waiting).toContainText('公司行动依据待补充');
    await expect(waiting).toContainText('检查版本 r4 / 当前版本 r4');
    await expect(waiting.locator('.sys-alert-account-job')).toHaveAttribute(
      'data-revision-stale',
      'false',
    );
    await expect(fault).toHaveAttribute('data-severity', 'error');
    await expect(fault).toContainText('独立基准账户诊断');
    await expect(fault).toContainText('检查版本 r7 / 当前版本 r9');
    await expect(fault).toContainText('上述版本属于独立基准侧，不是可见策略账户版本');
    await expect(fault).toContainText('当前账户已变化，最近检查结果不代表当前版本已核验');
    await expect(fault.locator('.sys-alert-account-job')).toHaveAttribute(
      'data-revision-stale',
      'true',
    );
    await expect(fault.locator(`time[datetime="${PAST_PLAN}"]`)).toHaveCount(1);
    expect(Date.parse(PAST_PLAN)).toBeLessThan(Date.parse(CHECKED));
    for (const record of [waiting, fault]) {
      await expect(record).toContainText('计划不等于已经执行');
      await expect(record).toContainText('不证明公司行动已入账或估值已经完成');
      const link = record.getByRole('link', { name: '查看账户', exact: true });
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
    }
    await captureComparisonViewport(
      page,
      waiting,
      fileURLToPath(
        new URL(
          `../../docs/assets/timeline-regression-account-jobs-${viewport.width}-summary.png`,
          import.meta.url,
        ),
      ),
    );
    for (const record of [waiting, fault]) {
      await record.getByText('查看最近检查依据', { exact: true }).click();
      await expect(record.getByText(OWNER, { exact: true })).toBeVisible();
      await expect(record.getByText('可见策略账户', { exact: true })).toBeVisible();
      await expect(record.getByText('原始任务编号', { exact: true })).toHaveCount(0);
      for (const label of ['故障尝试', '检查尝试', '恢复时点', '恢复尝试', '恢复依据']) {
        await expect(record.getByText(label, { exact: true })).toHaveCount(0);
      }
      await expect(record.locator('summary')).not.toContainText('恢复记录');
      await expect(record).toContainText('不推断首次故障、成功尝试或恢复历史');
    }
    await expect(waiting.getByText('ACCOUNT_JOB_WAITING_INPUT', { exact: true })).toBeVisible();
    await expect(fault.getByText('ACCOUNT_JOB_BLOCKED', { exact: true })).toBeVisible();
    await captureComparisonViewport(
      page,
      fault.locator('.sys-alert-account-job'),
      fileURLToPath(
        new URL(
          `../../docs/assets/timeline-regression-account-jobs-${viewport.width}-details.png`,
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
}

test('GET fixture: isolation refusal withdraws cached account diagnostics and safe owner links', async ({
  page,
}) => {
  const network = await routes(page);
  await page.goto('/?page=market');
  const panel = await open(page);
  const fault = panel.locator('.sys-alert-record[data-state="active"]');
  await fault.locator('summary').click();
  await expect(fault.getByText(OWNER, { exact: true })).toBeVisible();
  network.behavior.withdrawn = true;
  await panel.getByRole('button', { name: '刷新提醒列表', exact: true }).click();
  await expect(panel.getByRole('alert')).toContainText('独立测试数据库');
  await expect(panel.locator('.sys-alert-record')).toHaveCount(0);
  await expect(panel.getByRole('link', { name: '查看账户' })).toHaveCount(0);
  await expect(panel.getByText(OWNER, { exact: true })).toHaveCount(0);
  await expect(panel).not.toContainText('PRIVATE_ACCOUNT_JOB_DO_NOT_RENDER');
  await expect(panel).not.toContainText('本次读取未发现待处理');
  await expect(page.getByRole('navigation', { name: '主导航' })).toBeVisible();
  cleanNetwork(network);
});

test('GET fixture: rejects cross-scope account diagnostics without showing real bindings', async ({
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

for (const refusal of ['html403', 'empty404'] as const) {
  test(`GET fixture: ${refusal} withdraws cached owner, subjects and revisions`, async ({
    page,
  }) => {
    const network = await routes(page);
    await page.goto('/?page=market');
    const panel = await open(page);
    const fault = panel.locator('.sys-alert-record[data-state="active"]');
    await fault.locator('summary').click();
    await expect(fault.getByText(OWNER, { exact: true })).toBeVisible();
    await expect(fault).toContainText('检查版本 r7 / 当前版本 r9');
    network.behavior.refusal = refusal;
    await panel.getByRole('button', { name: '刷新提醒列表', exact: true }).click();
    await expect(panel.locator('.sys-alert-record')).toHaveCount(0);
    await expect(panel.getByRole('alert')).toContainText('当前服务不允许读取此范围');
    await expect(panel.locator('.sys-alert-account-job')).toHaveCount(0);
    await expect(panel.getByRole('link', { name: '查看账户' })).toHaveCount(0);
    await expect(panel.getByText(OWNER, { exact: true })).toHaveCount(0);
    await expect(panel).not.toContainText('检查版本 r7');
    await expect(panel).not.toContainText('PRIVATE_ACCOUNT_JOB_DO_NOT_RENDER');
    await expect(panel).not.toContainText('本次读取未发现待处理');
    await expect(panel.locator('.sys-alert-counts')).toHaveCount(0);
    cleanNetwork(network);
  });
}
