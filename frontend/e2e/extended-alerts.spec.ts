import { fulfillDisabledMonitor } from './monitor-fixtures';
import { createHash } from 'node:crypto';
import { fileURLToPath } from 'node:url';
import { expect, test, type Page } from '@playwright/test';
import { testAttention, testAttentionItem } from '../src/platform/alerts.test-support';
import { createTestService, jsonResponse, TEST_INSTRUMENT } from '../src/market/api.test-support';
import { ALERT_COVERAGE, type AlertsPage, type SystemAlert } from '../src/platform/alerts-api';
import type { ScansResponse } from '../src/platform/scans-api';
import { scanFixture } from './scan-fixtures';
import { createPredictionTestService } from '../src/strategies/prediction.test-support';
import { captureComparisonViewport } from './comparison-screenshots';
import { OFFLINE_ORIGIN } from './offline-origin';

// Chromium renders explicit synthetic GET responses. This proves neither live
// account/research coverage, financial permission, a running API nor Worker health.
const ORIGIN =
  process.env.LAICAI_DEFERRED_WORKSPACE_REGRESSION_E2E === '1'
    ? OFFLINE_ORIGIN
    : 'http://127.0.0.1:5173';
const CHECKED = '2026-10-16T08:00:00Z';
const OWNER = 'b1234567-1234-1234-1234-123456789abc';
const RELEASE = '10000000-0000-4000-8000-000000000002';
const hash = (value: string) => createHash('sha256').update(value).digest('hex');
const screenshot = (width: number, state: string) =>
  process.env.LAICAI_DEFERRED_WORKSPACE_REGRESSION_E2E === '1'
    ? test.info().outputPath(`timeline-regression-extended-${width}-${state}.png`)
    : fileURLToPath(
        new URL(
          `../../docs/assets/timeline-regression-extended-${width}-${state}.png`,
          import.meta.url,
        ),
      );
function records(): SystemAlert[] {
  const common = {
    instrument_id: 'TEST:PREDICTION',
    attempt: null,
    recovery: null,
    confirmation: null,
    account_job: null,
    comparison_job: null,
    prediction: null,
    decision_window: null,
    suggested_action: '查看封存依据与当前检查；本浏览器验收不运行后台任务或修改金融事实。',
  };
  const head = {
    current_revision: 9,
    last_seen_revision: 7,
    current_valuation_sequence: 104,
    last_seen_valuation_sequence: 101,
    valuation_checked_at: '2026-10-16T07:59:00.000001Z',
  };
  const comparison: SystemAlert = {
    ...common,
    id: hash('TEST:extended:comparison'),
    object_id: OWNER,
    kind: 'account_comparison',
    occurred_at: '2026-10-16T07:59:00Z',
    severity: 'info',
    state: 'waiting',
    reason_code: 'COMPARISON_WAITING_INPUT',
    source_status: 'blocked',
    message: 'TEST 合成比较 · 双侧依据待补齐',
    comparison_job: {
      account_id: OWNER,
      currency: 'CNY',
      next_check_at: '2026-10-16T08:14:00Z',
      strategy: head,
      benchmark: {
        ...head,
        current_revision: 11,
        last_seen_revision: 10,
        current_valuation_sequence: 109,
        last_seen_valuation_sequence: 108,
        valuation_checked_at: null,
      },
    },
  };
  const predictions: SystemAlert[] = [
    'pending',
    'missing',
    'anomalous',
    'repair-missing',
    'repair-anomalous',
  ].map((status, index) => {
    const occurred_at = `2026-10-16T07:${58 - index}:00Z`;
    const repaired = status.startsWith('repair-');
    const issueStatus = status.includes('anomalous') ? 'anomalous' : 'missing';
    const pending = status === 'pending';
    const version = issueStatus === 'missing' ? 3 : 7;
    const evaluation_id = hash(`TEST:extended:issue:${index}`);
    const issue = {
      evaluation_id,
      version,
      status: issueStatus as 'missing' | 'anomalous',
      recorded_at: occurred_at,
    };
    const revision = {
      evaluation_id: hash(`TEST:extended:revision:${index}`),
      version: version + 1,
      recorded_at: occurred_at,
    };
    return {
      ...common,
      id: hash(`TEST:extended:prediction:${index}`),
      object_id: RELEASE,
      kind: 'prediction_maturity',
      occurred_at,
      severity: pending || issueStatus === 'missing' ? 'info' : 'error',
      state: repaired ? 'recovered' : pending || issueStatus === 'missing' ? 'waiting' : 'active',
      reason_code: pending
        ? 'PREDICTION_EVALUATION_PENDING'
        : issueStatus === 'missing'
          ? 'PREDICTION_EVIDENCE_MISSING'
          : 'PREDICTION_EVALUATION_ANOMALOUS',
      source_status: repaired ? 'evaluated' : pending ? 'awaiting_evaluation' : issueStatus,
      message: [
        'TEST 合成预测 · 到期待评估',
        'TEST 合成预测 · 成熟依据缺失',
        'TEST 合成预测 · 评估数据异常',
        'TEST 合成预测 · 缺失依据已补齐',
        'TEST 合成预测 · 异常评估已修订',
      ][index],
      prediction: {
        prediction_id: hash(`TEST:extended:prediction-record:${index}`),
        release_id: RELEASE,
        prediction_kind: repaired ? 'backfill' : 'formal',
        matures_at: '2026-10-16T07:00:00Z',
        evaluation: pending
          ? {
              evaluation_id,
              version: 1,
              status: 'pending',
              evaluated_at: '2026-10-16T06:59:59.999999Z',
              recorded_at: '2026-10-16T07:20:00Z',
            }
          : repaired
            ? { ...revision, status: 'evaluated', evaluated_at: occurred_at }
            : { ...issue, evaluated_at: '2026-10-16T07:30:00Z' },
        issue: pending ? null : issue,
        revision_recovery: repaired ? revision : null,
      },
    };
  });
  return [comparison, ...predictions];
}
function alertPage(all: boolean): AlertsPage {
  return {
    scope: 'fixture',
    checked_at: CHECKED,
    coverage: [...ALERT_COVERAGE],
    counts: { active: 1, recovered: 2, closed: 0, waiting: 3 },
    attention: {
      ...testAttention(records()),
      items: records()
        .filter((item) => all || item.state === 'active' || item.state === 'waiting')
        .map(testAttentionItem),
    },
    filtered_count: all ? 6 : 4,
    items: records().filter((item) => all || item.state === 'active' || item.state === 'waiting'),
    next_cursor: null,
  };
}
function scans(): ScansResponse {
  return scanFixture('fixture', CHECKED);
}
async function routes(page: Page) {
  const market = createTestService();
  const prediction = createPredictionTestService();
  const selected = structuredClone(prediction.release);
  selected.id = RELEASE;
  selected.instance.release_id = RELEASE;
  selected.lifecycle.release_id = RELEASE;
  selected.version = 2;
  selected.archived = true;
  selected.lifecycle.archived = true;
  selected.config.name = 'TEST 精确版本 · 到期评估';
  prediction.release.config.name = '绝不可回退的首版本';
  prediction.state.releases.push(selected);
  const detailPath = `/api/v1/strategies/releases/${RELEASE}`;
  const predictionPath = `/api/v1/predictions/releases/${RELEASE}`;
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
    detailPath,
    predictionPath,
  ]);
  const behavior = { detailStatus: 200, alertWrongScope: false, predictionWrongScope: false };
  const calls: { path: string; method: string; params: [string, string][] }[] = [];
  const rejected: string[] = [],
    errors: string[] = [];
  page.on('pageerror', (error) => errors.push(error.message));
  await page.addInitScript(() => sessionStorage.setItem('laicai.mode', '"demo"'));
  await page.route('**/*', async (route) => {
    const request = route.request(),
      url = new URL(request.url());
    const path = decodeURIComponent(url.pathname),
      api = path === '/api' || path.startsWith('/api/');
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
      const value = alertPage(url.searchParams.get('status') === 'all');
      if (behavior.alertWrongScope) value.scope = 'real';
      response = jsonResponse(value);
    } else if (path === '/api/v1/system/scans') {
      expect([...url.searchParams]).toEqual([['scope', 'fixture']]);
      response = jsonResponse(scans());
    } else if (path === detailPath) {
      expect([...url.searchParams]).toEqual([]);
      response =
        behavior.detailStatus === 200
          ? jsonResponse(selected)
          : new Response('<html>PRIVATE_RELEASE_REFUSAL</html>', {
              status: behavior.detailStatus,
              headers: { 'Content-Type': 'text/html' },
            });
    } else if (path === predictionPath) {
      expect(['formal', 'backfill']).toContain(url.searchParams.get('scope'));
      expect(url.searchParams.get('limit')).toBe('20');
      expect(
        [...url.searchParams.keys()].every((key) =>
          ['scope', 'limit', 'context', 'cursor'].includes(key),
        ),
      ).toBe(true);
      response = await prediction.fetch(request.url(), { method: 'GET' });
      if (behavior.predictionWrongScope) {
        const value = await response.json();
        value.data_mode = 'real';
        response = jsonResponse(value);
      }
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
  return { calls, rejected, errors, behavior, prediction, detailPath, predictionPath };
}
function cleanNetwork(network: Awaited<ReturnType<typeof routes>>) {
  expect(network.rejected).toEqual([]);
  expect(network.errors).toEqual([]);
  expect(network.calls.every((call) => call.method === 'GET')).toBe(true);
  expect(
    network.calls
      .filter((call) => call.path.startsWith('/api/v1/strategies/'))
      .every((call) => call.path === network.detailPath),
  ).toBe(true);
  expect(network.calls.some((call) => call.path.startsWith('/api/v1/simulations/'))).toBe(false);
}
async function open(page: Page) {
  await page.getByRole('button', { name: '运行提醒 4 · 测试范围', exact: true }).click();
  const panel = page.getByRole('region', { name: '后台任务提醒', exact: true });
  await expect(panel.locator('.sys-alert-record')).toHaveCount(4);
  return panel;
}
const viewports = [
  { width: 1440, height: 900 },
  { width: 1024, height: 768 },
  { width: 390, height: 844 },
];
for (const viewport of viewports) {
  test(`strict GET fixtures: dual-head diagnostics, evaluation revisions and exact focus ${viewport.width}`, async ({
    page,
  }) => {
    await page.setViewportSize(viewport);
    const network = await routes(page);
    await page.goto('/?page=market');
    await expect(page.locator('.price-chart canvas').first()).toBeVisible();
    await expect(
      page.getByRole('button', { name: '运行提醒 4 · 测试范围', exact: true }),
    ).toBeVisible();
    const panel = await open(page),
      original = page.url();
    await expect(panel.locator('.sys-alert-counts dd')).toHaveText(['1', '3', '0']);
    const comparison = panel.locator('.sys-alert-record').filter({
      has: page.getByRole('heading', { name: 'TEST 合成比较 · 双侧依据待补齐', exact: true }),
    });
    const table = comparison.getByRole('table', { name: '比较检查双侧水位 · 已检查 / 当前' });
    await expect(table).toContainText('r7 / r9');
    await expect(table).toContainText('r10 / r11');
    await expect(table).toContainText('101 / 104');
    await expect(table).toContainText('108 / 109');
    await expect(table).toContainText('未记录');
    await expect(comparison).toContainText('最近比较检查未覆盖当前双侧水位');
    await expect(comparison).toContainText('存在晚于本次比较检查的估值检查，未纳入本次诊断');
    await expect(comparison).toContainText('水位一致也不证明比较报告有效');
    await captureComparisonViewport(
      page,
      panel.locator('.sys-alert-counts'),
      screenshot(viewport.width, 'summary'),
    );
    await comparison.getByText('查看最近检查依据', { exact: true }).click();
    await expect(comparison.getByText(OWNER, { exact: true })).toBeVisible();
    await expect(comparison.getByText('故障尝试', { exact: true })).toHaveCount(0);
    await expect(comparison.getByRole('link', { name: '查看账户', exact: true })).toHaveAttribute(
      'href',
      `/?page=simulation&simulation_scope=fixture&account=${OWNER}`,
    );
    await captureComparisonViewport(
      page,
      comparison.getByRole('heading'),
      screenshot(viewport.width, 'details'),
    );
    const pending = panel.locator('.sys-alert-record').filter({
      has: page.getByRole('heading', { name: 'TEST 合成预测 · 到期待评估', exact: true }),
    });
    await expect(pending).toContainText('不是预测失败，也不是零命中率');
    await expect(pending).toContainText('当前评估 v1');
    await expect(pending.getByText('待评估', { exact: true })).toBeVisible();
    await pending.getByText('查看到期与评估修订依据', { exact: true }).click();
    await expect(
      pending.getByText(records()[1].prediction!.prediction_id, { exact: true }),
    ).toBeVisible();
    await expect(pending.getByText('故障尝试', { exact: true })).toHaveCount(0);
    await expect(panel.locator('.sys-alert-record[data-state="active"]')).toContainText(
      '评估数据异常',
    );
    await expect(
      panel.locator('.sys-alert-record').filter({
        has: page.getByRole('heading', { name: 'TEST 合成预测 · 成熟依据缺失', exact: true }),
      }),
    ).toHaveAttribute('data-severity', 'info');
    await panel.getByRole('button', { name: '全部记录', exact: true }).click();
    await expect(panel.locator('.sys-alert-record')).toHaveCount(6);
    for (const [index, label] of [
      [4, '已补齐'],
      [5, '已修订'],
    ] as const) {
      const item = records()[index];
      const row = panel
        .locator('.sys-alert-record')
        .filter({ has: page.getByRole('heading', { name: item.message, exact: true }) });
      await expect(row.getByText(label, { exact: true })).toBeVisible();
      await row.getByText('查看到期与评估修订依据', { exact: true }).click();
      await expect(
        row.getByText(item.prediction!.issue!.evaluation_id, { exact: true }),
      ).toBeVisible();
      await expect(
        row.getByText(item.prediction!.revision_recovery!.evaluation_id, { exact: true }),
      ).toHaveCount(2);
      await expect(row).toContainText(`v${item.prediction!.issue!.version}`);
      await expect(row).toContainText(`v${item.prediction!.revision_recovery!.version}`);
      expect(item.prediction!.issue!.recorded_at).toBe(
        item.prediction!.revision_recovery!.recorded_at,
      );
      await expect(row).toContainText('不代表预测命中、盈利或任何订单成交');
      await expect(row.getByText('恢复尝试', { exact: true })).toHaveCount(0);
    }
    expect(page.url()).toBe(original);
    const selected = records()[viewport.width === 1024 ? 4 : 1];
    const row = panel
      .locator('.sys-alert-record')
      .filter({ has: page.getByRole('heading', { name: selected.message, exact: true }) });
    const link = row.getByRole('link', { name: '查看策略预测记录', exact: true });
    const scope = selected.prediction!.prediction_kind;
    await expect(link).toHaveAttribute(
      'href',
      `/?page=strategies&prediction_release=${RELEASE}&prediction_scope=${scope}&prediction_mode=fixture`,
    );
    await expect(link).not.toHaveAttribute('target');
    await link.click();
    const focus = page.getByRole('region', { name: '策略预测记录', exact: true });
    await expect(focus).toBeVisible();
    await expect(focus.getByLabel('完整预测快照统计')).toBeVisible();
    await expect(focus).toContainText('TEST 精确版本 · 到期评估');
    await expect(focus).toContainText('已归档（只读）');
    await expect(focus).not.toContainText('绝不可回退的首版本');
    await expect(focus.getByRole('tablist')).toHaveCount(0);
    await expect(focus.getByRole('combobox')).toHaveCount(0);
    await expect(focus.getByRole('button', { name: /保存|发布|运行策略|复制/ })).toHaveCount(0);
    await expect(focus.getByRole('link', { name: '返回策略工作区', exact: true })).toHaveAttribute(
      'href',
      '/?page=strategies',
    );
    await expect(page.getByRole('navigation', { name: '主导航' }).getByRole('button')).toHaveCount(
      3,
    );
    expect(await page.evaluate(() => sessionStorage.getItem('laicai.mode'))).toBe('"demo"');
    expect(
      network.calls
        .filter((call) => call.path === network.predictionPath)
        .every((call) => new URLSearchParams(call.params).get('scope') === scope),
    ).toBe(true);
    await captureComparisonViewport(
      page,
      focus.getByRole('heading', { name: '策略预测记录', exact: true }),
      screenshot(viewport.width, 'prediction-focus'),
    );
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(
      true,
    );
    cleanNetwork(network);
  });
}
for (const status of [403, 404]) {
  test(`strict GET fixture: exact release ${status} withdraws mounted records instead of fallback`, async ({
    page,
  }) => {
    const network = await routes(page);
    await page.goto(
      `/?page=strategies&prediction_release=${RELEASE}&prediction_scope=formal&prediction_mode=fixture`,
    );
    await expect(page.getByText('52.38%', { exact: true })).toBeVisible();
    await expect(page.getByRole('article')).toHaveCount(20);
    network.behavior.detailStatus = status;
    await page.evaluate(() => window.dispatchEvent(new Event('visibilitychange')));
    await expect(
      page.getByRole('heading', { name: '指定策略版本不可读取', exact: true }),
    ).toBeVisible();
    await expect(page.getByRole('article')).toHaveCount(0);
    await expect(page.getByText('52.38%', { exact: true })).toHaveCount(0);
    await expect(page.getByText('PRIVATE_RELEASE_REFUSAL', { exact: true })).toHaveCount(0);
    await expect(page.getByRole('combobox')).toHaveCount(0);
    expect(
      network.calls.filter((call) => call.path === network.detailPath).length,
    ).toBeGreaterThanOrEqual(2);
    cleanNetwork(network);
  });
}
test('strict GET fixture: incomplete, duplicate and mode-mismatched focus links never read a release', async ({
  page,
}) => {
  const network = await routes(page);
  const base = `page=strategies&prediction_release=${RELEASE}&prediction_scope=formal&prediction_mode=fixture`;
  for (const query of [
    base.replace('&prediction_scope=formal', ''),
    `${base}&prediction_release=${RELEASE}`,
    `${base}&prediction_mode=real`,
    base.replace(RELEASE, RELEASE.toUpperCase().replace(/2$/, 'A')),
    base.replace('prediction_scope=formal', 'prediction_scope=unknown'),
  ]) {
    await page.goto(`/?${query}`);
    await expect(
      page.getByRole('heading', { name: '预测记录链接无效', exact: true }),
    ).toBeVisible();
    await expect(page.getByRole('article')).toHaveCount(0);
  }
  await page.goto(`/?${base.replace('prediction_mode=fixture', 'prediction_mode=real')}`);
  await expect(
    page.getByRole('heading', { name: '预测链接与当前模式不匹配', exact: true }),
  ).toBeVisible();
  expect(
    network.calls.some(
      (call) => call.path === network.detailPath || call.path === network.predictionPath,
    ),
  ).toBe(false);
  cleanNetwork(network);
});
test('strict GET fixture: cross-scope alerts and prediction response never become fixture records', async ({
  page,
}) => {
  const network = await routes(page);
  network.behavior.alertWrongScope = true;
  await page.goto('/?page=market');
  await page.getByRole('button', { name: /运行提醒 待核对.*测试范围.*更新失败/ }).click();
  const panel = page.getByRole('region', { name: '后台任务提醒', exact: true });
  await expect(panel.getByRole('alert')).toContainText('未通过核验');
  await expect(panel.locator('.sys-alert-record')).toHaveCount(0);
  await expect(panel.getByRole('link', { name: '查看账户', exact: true })).toHaveCount(0);
  network.behavior.alertWrongScope = false;
  network.behavior.predictionWrongScope = true;
  await page.goto(
    `/?page=strategies&prediction_release=${RELEASE}&prediction_scope=formal&prediction_mode=fixture`,
  );
  await expect(page.getByRole('heading', { name: '预测记录读取失败', exact: true })).toBeVisible();
  await expect(page.getByRole('article')).toHaveCount(0);
  await expect(page.getByText('52.38%', { exact: true })).toHaveCount(0);
  cleanNetwork(network);
});
