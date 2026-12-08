import { openAdvancedTools } from './advanced-tools';
import { fulfillDisabledMonitor } from './monitor-fixtures';
import { createHash } from 'node:crypto';
import { fileURLToPath } from 'node:url';
import { expect, test, type Page } from '@playwright/test';
import { testAttention, testAttentionItem } from '../src/platform/alerts.test-support';
import { createTestService, jsonResponse, TEST_INSTRUMENT } from '../src/market/api.test-support';
import { ALERT_COVERAGE, type AlertsPage, type SystemAlert } from '../src/platform/alerts-api';
import type { ScansResponse } from '../src/platform/scans-api';
import { scanFixture } from './scan-fixtures';
import { captureComparisonViewport } from './comparison-screenshots';

// Explicit synthetic GET responses only. No actual API, database, scheduler,
// financial execution permission or Worker health is inferred from this spec.
const ORIGIN = 'http://127.0.0.1:5173';
const CHECKED = '2026-10-16T08:00:00Z';
const OWNER = 'b1234567-1234-1234-1234-123456789abc';
const RELEASE = 'c1234567-1234-1234-1234-123456789abc';
const hash = (value: string) => createHash('sha256').update(value).digest('hex');
const screenshot = (width: number, view: string) =>
  fileURLToPath(
    new URL(
      `../../docs/assets/timeline-regression-decision-window-${width}-${view}.png`,
      import.meta.url,
    ),
  );
function records(): SystemAlert[] {
  const reasons = [
    'DECISION_WAITING_INPUT',
    'DECISION_CHECK_BLOCKED',
    'DECISION_WINDOW_OVERDUE',
    'DECISION_WINDOW_MISSED',
    'DECISION_NEXT_COVERAGE_MISSING',
  ] as const;
  const labels = [
    '正式输入待补齐',
    '当前检查阻断',
    '原窗口结束但登记未更新',
    '历史错过仍需核对',
    '原无需下单结果与后续缺口',
  ];
  return reasons.map((reason_code, index) => {
    const overdue = index === 2,
      terminal = index >= 3;
    const occurred_at = `2026-10-16T07:${59 - index}:00Z`;
    return {
      id: hash(`TEST:decision-window-alert:${index}`),
      kind: 'decision_window',
      object_id: OWNER,
      instrument_id: 'TEST:decision-window-alerts',
      occurred_at,
      severity: index === 0 ? 'info' : overdue || index === 4 ? 'warning' : 'error',
      state: index === 0 ? 'waiting' : 'active',
      reason_code,
      message: `TEST 窗口提醒 · ${labels[index]}`,
      suggested_action: '仅查看原登记与账户依据；浏览器场景不补做、不恢复、不提交订单。',
      source_status: (['waiting_input', 'blocked', 'waiting', 'missed', 'no_trade'] as const)[
        index
      ],
      attempt: null,
      recovery: null,
      confirmation: null,
      account_job: null,
      comparison_job: null,
      prediction: null,
      decision_window: {
        account_id: OWNER,
        window_id: hash(`TEST:decision-window:${index}`),
        resume_fact_id: hash(`TEST:decision-epoch:${index}`),
        release_id: RELEASE,
        decision_close: '2026-10-16T07:00:00Z',
        window_start: '2026-10-16T07:30:00Z',
        window_end: overdue ? occurred_at : '2026-10-16T09:00:00Z',
        opens_at: '2026-10-17T01:30:00Z',
        execution_closes_at: '2026-10-17T07:00:00Z',
        last_checked_at: overdue ? null : occurred_at,
        next_check_at: overdue ? '2026-10-16T07:30:00Z' : terminal ? null : '2026-10-16T08:15:00Z',
        successor_missing: index === 4,
      },
    };
  });
}
function alertPage(resolved: boolean, all = false): AlertsPage {
  const full = records().filter((_, index) => !resolved || index >= 3);
  const items = full.filter((item) => all || testAttentionItem(item).state !== null);
  return {
    scope: 'fixture',
    checked_at: resolved ? '2026-10-16T08:00:01Z' : CHECKED,
    coverage: [...ALERT_COVERAGE],
    counts: {
      active: full.filter((item) => item.state === 'active').length,
      waiting: full.filter((item) => item.state === 'waiting').length,
      recovered: 0,
      closed: 0,
    },
    attention: { ...testAttention(full), items: items.map(testAttentionItem) },
    filtered_count: items.length,
    items,
    next_cursor: null,
  };
}
function scans(): ScansResponse {
  return scanFixture('fixture', CHECKED);
}
async function routes(page: Page) {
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
  const calls: { path: string; method: string; params: [string, string][] }[] = [],
    rejected: string[] = [],
    errors: string[] = [];
  const behavior = {
    refusal: null as null | 'html403' | 'empty404',
    wrongScope: false,
    invalidClock: false,
    resolved: false,
  };
  page.on('pageerror', (error) => errors.push(error.message));
  await page.addInitScript(() => sessionStorage.setItem('laicai.mode', '"demo"'));
  await page.route('**/*', async (route) => {
    const request = route.request(),
      url = new URL(request.url()),
      path = decodeURIComponent(url.pathname);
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
    calls.push({ path, method: request.method(), params: [...url.searchParams] });
    let response: Response;
    if (path === '/api/v1/system/alerts') {
      expect([...url.searchParams.keys()]).toEqual(['scope', 'status', 'limit']);
      expect(url.searchParams.get('scope')).toBe('fixture');
      expect(url.searchParams.get('limit')).toBe('20');
      expect(['active', 'all']).toContain(url.searchParams.get('status'));
      if (behavior.refusal)
        response = new Response(
          behavior.refusal === 'html403' ? '<html>PRIVATE_WINDOW_REFUSAL</html>' : '',
          {
            status: behavior.refusal === 'html403' ? 403 : 404,
            headers: {
              'Content-Type': behavior.refusal === 'html403' ? 'text/html' : 'text/plain',
            },
          },
        );
      else {
        const value = alertPage(behavior.resolved, url.searchParams.get('status') === 'all');
        if (behavior.wrongScope) value.scope = 'real';
        if (behavior.invalidClock) {
          value.items[0].occurred_at = '2026-10-16T08:00:00.000001Z';
          value.items[0].decision_window!.last_checked_at = value.items[0].occurred_at;
          value.items[0].message = 'PRIVATE_WINDOW_CLOCK';
        }
        response = jsonResponse(value);
      }
    } else if (path === '/api/v1/system/scans') {
      expect([...url.searchParams]).toEqual([['scope', 'fixture']]);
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
      .every((call) => new URLSearchParams(call.params).get('scope') === 'fixture'),
  ).toBe(true);
  expect(
    network.calls.some(
      (call) =>
        call.path.startsWith('/api/v1/simulations/') || call.path.startsWith('/api/v1/strategies/'),
    ),
  ).toBe(false);
}
async function open(page: Page) {
  await page.getByRole('button', { name: '运行提醒 4 · 测试范围', exact: true }).click();
  const panel = page.getByRole('region', { name: '后台任务提醒', exact: true });
  await expect(panel.locator('.sys-alert-record')).toHaveCount(4);
  return panel;
}
for (const viewport of [
  { width: 1440, height: 900 },
  { width: 1024, height: 768 },
  { width: 390, height: 844 },
]) {
  test(`strict GET fixtures: current registration, historical missed and successor gap ${viewport.width}`, async ({
    page,
  }) => {
    await page.setViewportSize(viewport);
    const network = await routes(page);
    await page.goto('/?page=market');
    const panel = await open(page),
      original = page.url();
    await expect(panel.locator('.sys-alert-counts dd')).toHaveText(['3', '1', '1']);
    await expect(panel).toContainText('顶部仅统计当前关注；历史错过独立保留');
    await captureComparisonViewport(
      page,
      panel.locator('.sys-alert-counts'),
      screenshot(viewport.width, 'summary'),
    );
    const items = records();
    await panel.getByRole('button', { name: '全部记录', exact: true }).click();
    await expect(panel.locator('.sys-alert-record')).toHaveCount(5);
    for (const [index, item] of items.entries()) {
      const row = panel.locator('.sys-alert-record').filter({
        has: page.getByRole('heading', {
          name: index === 4 ? '当前后继窗口仍有登记缺口' : item.message,
          exact: true,
        }),
      });
      const subject = item.decision_window!;
      await expect(row).toHaveAttribute('data-severity', item.severity);
      await expect(row.locator(`time[datetime="${subject.decision_close}"]`)).toHaveCount(2);
      await expect(row.locator(`time[datetime="${subject.window_start}"]`)).toHaveCount(
        index === 2 ? 2 : 1,
      );
      await expect(row.locator(`time[datetime="${subject.window_end}"]`)).toHaveCount(
        index === 2 ? 2 : 1,
      );
      const link = row.getByRole('link', { name: '查看账户', exact: true }),
        target = new URL((await link.getAttribute('href'))!, ORIGIN);
      expect(target.origin).toBe(ORIGIN);
      expect([...target.searchParams]).toEqual([
        ['page', 'simulation'],
        ['simulation_scope', 'fixture'],
        ['account', OWNER],
      ]);
      await expect(link).not.toHaveAttribute('target');
      await row.getByText('查看窗口登记与检查依据', { exact: true }).click();
      for (const value of [OWNER, subject.window_id, subject.resume_fact_id, subject.release_id])
        await expect(row.getByText(value, { exact: true }).last()).toBeVisible();
      await expect(row.locator(`time[datetime="${subject.opens_at}"]`)).toBeVisible();
      await expect(row.locator(`time[datetime="${subject.execution_closes_at}"]`)).toBeVisible();
      await expect(row.getByText('原始任务编号', { exact: true })).toHaveCount(0);
      await expect(row.getByText('故障尝试', { exact: true })).toHaveCount(0);
      await expect(row.getByText('检查尝试', { exact: true })).toHaveCount(0);
      await expect(row.getByText('恢复尝试', { exact: true })).toHaveCount(0);
      await expect(row.getByText('原始订单编号', { exact: true })).toHaveCount(0);
      await expect(row.getByRole('button', { name: /重试|补做|恢复|下单/ })).toHaveCount(0);
      if (index === 0) {
        await expect(row.getByText('等待输入', { exact: true })).toBeVisible();
        await expect(row).toContainText('原计划不等于已经执行');
        await expect(row).toContainText('本条记录未标记后续覆盖缺口，不推断后续已就绪');
      }
      if (index === 1) {
        await expect(row).toContainText('检查阻断');
        await expect(row.getByText('任务失败', { exact: true })).toHaveCount(0);
      }
      if (index === 2) {
        await expect(row.getByText('登记待更新', { exact: true })).toBeVisible();
        await expect(row).toContainText('最近检查 尚无检查记录');
        await expect(row).toContainText(
          '原窗口已结束，登记尚未更新；不是已经持久化的错过或未交易证明',
        );
        await expect(row.getByText('历史错过', { exact: true })).toHaveCount(0);
      }
      if (index === 3) {
        await expect(row.getByText('非当前关注', { exact: true })).toBeVisible();
        await expect(row).toContainText('历史错过 · 仍需核对；不能补做');
        expect(Date.parse(subject.last_checked_at!)).toBeLessThan(Date.parse(subject.window_end));
        await expect(row).toContainText('已登记的历史错过不会因为新窗口成功而变成恢复');
      }
      if (index === 4) {
        await expect(row).toContainText('原窗口登记：无需下单');
        await expect(row).toContainText(
          '原窗口后续日历覆盖不足，该次推进未登记新窗口；不表示后来没有新窗口',
        );
        await expect(row).toContainText('不证明订单成交、资金释放，也不把后续缺口算作原结果失败');
        await expect(row).toContainText('原检查参考时点不是缺口发现时间');
      }
    }
    const overdue = panel
      .locator('.sys-alert-record')
      .filter({ has: page.getByRole('heading', { name: items[2].message, exact: true }) });
    await captureComparisonViewport(
      page,
      overdue.getByRole('heading'),
      screenshot(viewport.width, 'details'),
    );
    expect(page.url()).toBe(original);
    expect(await page.evaluate(() => sessionStorage.getItem('laicai.mode'))).toBe('"demo"');
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(
      true,
    );
    const nav = page.getByRole('navigation', { name: '主导航' });
    await expect(nav.getByRole('button')).toHaveCount(3);
    await openAdvancedTools(page);
    await nav.getByRole('button', { name: '策略', exact: true }).click();
    await expect(
      page.getByRole('heading', { name: '让每一次判断，都有依据。', exact: true }),
    ).toBeVisible();
    await openAdvancedTools(page);
    await nav.getByRole('button', { name: '模拟盘', exact: true }).click();
    await expect(
      page.getByRole('heading', { name: '模拟盘正在等待前置能力', exact: true }),
    ).toBeVisible();
    cleanNetwork(network);
  });
}
for (const refusal of ['html403', 'empty404'] as const) {
  test(`strict GET fixtures: ${refusal} withdraws cached window bindings and plans`, async ({
    page,
  }) => {
    const network = await routes(page);
    await page.goto('/?page=market');
    const panel = await open(page);
    const window = records()[0].decision_window!;
    await panel
      .locator('.sys-alert-record')
      .first()
      .getByText('查看窗口登记与检查依据', { exact: true })
      .click();
    await expect(panel.getByText(window.window_id, { exact: true }).last()).toBeVisible();
    network.behavior.refusal = refusal;
    await panel.getByRole('button', { name: '刷新提醒列表', exact: true }).click();
    await expect(panel.getByRole('alert')).toContainText('不允许读取此范围');
    await expect(panel.locator('.sys-alert-record')).toHaveCount(0);
    await expect(panel.getByText(window.window_id, { exact: true })).toHaveCount(0);
    await expect(panel.getByRole('link', { name: '查看账户', exact: true })).toHaveCount(0);
    await expect(panel).not.toContainText('PRIVATE_WINDOW_REFUSAL');
    await expect(panel).not.toContainText('本次读取未发现待处理');
    cleanNetwork(network);
  });
}
for (const scenario of ['wrongScope', 'invalidClock'] as const) {
  test(`strict GET fixtures: ${scenario} rejects the complete list without private record content`, async ({
    page,
  }) => {
    const network = await routes(page);
    network.behavior[scenario] = true;
    await page.goto('/?page=market');
    await page.getByRole('button', { name: /运行提醒 待核对.*测试范围.*更新失败/ }).click();
    const panel = page.getByRole('region', { name: '后台任务提醒', exact: true });
    await expect(panel.getByRole('alert')).toContainText('未通过核验');
    await expect(panel.locator('.sys-alert-record')).toHaveCount(0);
    await expect(panel.getByRole('link', { name: '查看账户', exact: true })).toHaveCount(0);
    await expect(panel).not.toContainText('PRIVATE_WINDOW_CLOCK');
    await expect(panel.getByText(OWNER, { exact: true })).toHaveCount(0);
    cleanNetwork(network);
  });
}
test('strict GET fixtures: normal new registration removes current diagnostics but never repairs historical missed', async ({
  page,
}) => {
  const network = await routes(page);
  await page.goto('/?page=market');
  const panel = await open(page);
  network.behavior.resolved = true;
  await panel.getByRole('button', { name: '刷新提醒列表', exact: true }).click();
  await expect(panel.locator('.sys-alert-record')).toHaveCount(1);
  await expect(panel.locator('.sys-alert-counts dd')).toHaveText(['1', '0', '1']);
  await expect(
    page.getByRole('button', { name: '运行提醒 1 · 测试范围', exact: true }),
  ).toBeVisible();
  await expect(panel.getByRole('heading', { name: records()[3].message, exact: true })).toHaveCount(
    0,
  );
  await expect(panel.getByRole('heading', { name: records()[0].message, exact: true })).toHaveCount(
    0,
  );
  await panel.getByRole('button', { name: '全部记录', exact: true }).click();
  await expect(panel.locator('.sys-alert-record')).toHaveCount(2);
  await expect(panel.locator('.sys-alert-record[data-state="recovered"]')).toHaveCount(0);
  await expect(panel.getByText('非当前关注', { exact: true })).toBeVisible();
  cleanNetwork(network);
});
