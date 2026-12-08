import { fulfillDisabledMonitor } from './monitor-fixtures';
import { fileURLToPath } from 'node:url';
import { expect, test, type Page } from '@playwright/test';
import { testAttention } from '../src/platform/alerts.test-support';
import { createTestService, jsonResponse, TEST_INSTRUMENT } from '../src/market/api.test-support';
import { ALERT_COVERAGE, type AlertsPage } from '../src/platform/alerts-api';
import {
  CHECKED,
  hashId,
  page as historyPage,
  task,
} from '../src/platform/incident-api.test-support';
import {
  checkEvidence,
  financialCheckTimeline,
} from '../src/platform/financial-checks.test-support';
import { captureComparisonViewport } from './comparison-screenshots';
import { scanFixture } from './scan-fixtures';

// GET-only synthetic records: no real financial source, storage, Worker or ACK.
const ORIGIN = 'http://127.0.0.1:5173',
  INCIDENTS = '/api/v1/system/incidents';
const screenshot = (width: number, view: string) =>
  fileURLToPath(
    new URL(`../../docs/assets/financial-checks-${width}-${view}.png`, import.meta.url),
  );
function samples() {
  return [
    financialCheckTimeline('corporate_action'),
    financialCheckTimeline('account_comparison'),
    financialCheckTimeline('corporate_action', 'unverified'),
    financialCheckTimeline('account_comparison', 'unverified'),
  ].map((value, index) => {
    for (const entry of value.items) {
      entry.record.incident_id = hashId(1000 - index);
      entry.record.event_id = hashId((entry.record.version === 1 ? 2000 : 4100) - index);
      entry.record.binding.source_id = hashId(1000 - index);
      if (entry.record.snapshot.task) entry.record.snapshot.task.id = hashId(1000 - index);
      if (entry.record.snapshot.corporate || entry.record.snapshot.comparison)
        checkEvidence(entry.record).basis_event_id = hashId(2000 - index);
      entry.previous_event_id = entry.record.version === 1 ? null : hashId(2000 - index);
    }
    value.incident_id = value.items[0].record.incident_id;
    value.head_event_id = value.items[0].record.event_id;
    return value;
  });
}
function currentAlerts(): AlertsPage {
  return {
    scope: 'fixture',
    checked_at: CHECKED,
    coverage: [...ALERT_COVERAGE],
    counts: { active: 1, waiting: 0, recovered: 0, closed: 0 },
    attention: testAttention([task()]),
    filtered_count: 1,
    items: [{ ...task(), message: 'TEST：当前问题不因历史检查就绪或知悉而减少' }],
    next_cursor: null,
  };
}
async function routes(page: Page) {
  const market = createTestService(),
    data = samples();
  const events = new Map(data.map((value) => [`${INCIDENTS}/${value.incident_id}/events`, value]));
  const allowed = new Set([
    '/api/v1/system/alerts',
    '/api/v1/system/scans',
    INCIDENTS,
    ...events.keys(),
    '/api/v1/market-categories',
    '/api/v1/instruments',
    '/api/v1/watchlist',
    '/api/v1/research/collection-status',
    '/api/v1/research/runs',
    ...['overview', 'bars', 'profile', 'distributions', 'observations'].map(
      (key) => `/api/v1/instruments/${TEST_INSTRUMENT.id}/${key}`,
    ),
  ]);
  const rejected: string[] = [],
    errors: string[] = [],
    calls: { path: string; method: string }[] = [];
  const behavior = {
    refusal: null as null | 'html403' | 'empty404' | 'invalid200',
    unavailable: false,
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
      return;
    }
    calls.push({ path, method: request.method() });
    let response: Response;
    if (path === '/api/v1/system/alerts') {
      expect([...url.searchParams.keys()]).toEqual(['scope', 'status', 'limit']);
      expect(url.searchParams.get('scope')).toBe('fixture');
      expect(url.searchParams.get('limit')).toBe('20');
      expect(['active', 'all']).toContain(url.searchParams.get('status'));
      response = jsonResponse(currentAlerts());
    } else if (path === '/api/v1/system/scans') {
      expect([...url.searchParams]).toEqual([['scope', 'fixture']]);
      response = jsonResponse(scanFixture('fixture', CHECKED));
    } else if (path === INCIDENTS) {
      expect([...url.searchParams]).toEqual([
        ['scope', 'fixture'],
        ['status', 'unacknowledged'],
        ['limit', '20'],
      ]);
      if (behavior.unavailable) response = new Response(null, { status: 503 });
      else if (behavior.refusal === 'html403' || behavior.refusal === 'empty404')
        response = new Response(
          behavior.refusal === 'html403' ? '<html>PRIVATE_DENIED</html>' : null,
          { status: behavior.refusal === 'html403' ? 403 : 404 },
        );
      else {
        const body = historyPage(data.map((value) => value.items[0].record));
        if (behavior.refusal === 'invalid200')
          Object.assign(body.items[1].snapshot, { task: null, private: 'PRIVATE_INVALID' });
        response = jsonResponse(body);
      }
    } else if (events.has(path)) {
      const value = events.get(path)!;
      expect([...url.searchParams]).toEqual([
        ['scope', 'fixture'],
        ['head_event_id', value.head_event_id],
        ['watermark', '100'],
        ['limit', '20'],
      ]);
      response = jsonResponse(value);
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
  return { data, behavior, calls, rejected, errors };
}
function clean(network: Awaited<ReturnType<typeof routes>>) {
  expect(network.rejected).toEqual([]);
  expect(network.errors).toEqual([]);
  expect(network.calls.every((call) => call.method === 'GET')).toBe(true);
  expect(
    network.calls.some((call) => /acknowledgements|\/simulations\/|\/strategies\//.test(call.path)),
  ).toBe(false);
}
async function open(page: Page, network: Awaited<ReturnType<typeof routes>>) {
  await page.getByRole('button', { name: '运行提醒 1 · 测试范围', exact: true }).click();
  const panel = page.getByRole('region', { name: '后台任务提醒', exact: true });
  const history = panel.getByRole('region', { name: '异常记录与知悉', exact: true });
  expect(network.calls.filter((call) => call.path === INCIDENTS)).toHaveLength(0);
  await history.getByRole('button', { name: '异常记录与知悉', exact: true }).click();
  await expect(history.locator('.incident-record')).toHaveCount(4);
  return history;
}
for (const viewport of [
  { width: 1440, height: 900 },
  { width: 1024, height: 768 },
  { width: 390, height: 844 },
]) {
  test(`strict GET corporate/comparison references, rejected candidates and timeline ${viewport.width}`, async ({
    page,
  }) => {
    await page.setViewportSize(viewport);
    const network = await routes(page);
    await page.goto('/?page=market');
    const history = await open(page, network),
      original = page.url();
    const rows = history.locator('.incident-record'),
      corporate = rows.nth(0),
      comparison = rows.nth(1);
    await expect(
      corporate.getByText('后续检查已就绪，行动证据封存引用已核对', { exact: true }),
    ).toBeVisible();
    await expect(
      comparison.getByText('该次比较检查已就绪，封存哈希与当时双方头已核对', { exact: true }),
    ).toBeVisible();
    await expect(history.locator('.incident-counts dd')).toHaveText(['4', '4', '0']);
    await captureComparisonViewport(
      page,
      history.locator('.incident-toolbar'),
      screenshot(viewport.width, 'summary'),
    );
    await corporate.getByText('查看当时快照与知悉依据', { exact: true }).click();
    await expect(corporate).toContainText('不表示阶段全完成、分红到账或现金已核验');
    await expect(corporate).toContainText('不是平台入库或封存时刻');
    await expect(
      corporate.getByText(network.data[0].items[0].record.snapshot.corporate!.receipt!.receipt_id, {
        exact: true,
      }),
    ).toBeVisible();
    await captureComparisonViewport(
      page,
      corporate.getByText('后续公司行动检查', { exact: true }),
      screenshot(viewport.width, 'corporate'),
    );
    await comparison.getByText('查看当时快照与知悉依据', { exact: true }).click();
    await expect(comparison).toContainText('未核对每点最新选择、行情原引用、行动连续性或收益数学');
    await expect(comparison.getByText('r9 · 全局估值水位 20', { exact: true })).toBeVisible();
    await expect(comparison.getByText('r7 · 全局估值水位 24', { exact: true })).toBeVisible();
    await captureComparisonViewport(
      page,
      comparison.getByText('后续比较检查', { exact: true }),
      screenshot(viewport.width, 'comparison'),
    );
    for (const index of [2, 3]) {
      const candidate = rows.nth(index);
      await expect(
        candidate.getByText('后续候选未通过核验，未证明恢复', { exact: true }),
      ).toBeVisible();
      await candidate.getByText('查看当时快照与知悉依据', { exact: true }).click();
      await expect(
        candidate.getByText(/行动证据封存引用|封存比较报告|后续来源检查|已检查版本/, {
          exact: true,
        }),
      ).toHaveCount(0);
    }
    const timeline = rows.nth(3).getByRole('region', { name: '此记录的变化历史', exact: true });
    await timeline.getByRole('button', { name: '查看此记录的变化历史', exact: true }).click();
    await expect(timeline.locator('.incident-timeline-events > li')).toHaveCount(2);
    const event = timeline.locator('.incident-timeline-events > li').first();
    await expect(event.locator('h5')).toHaveText('v2 · 来源观测');
    await event.getByText('展开此事件的当时依据', { exact: true }).click();
    await expect(event).toContainText(
      '后续候选未通过核验，未证明恢复；未公开不可信来源时点、版本、行动证据或报告',
    );
    await expect(timeline.getByRole('button', { name: /确认已知悉|重试任务|补做/ })).toHaveCount(0);
    await captureComparisonViewport(
      page,
      event.getByText('后续比较检查', { exact: true }),
      screenshot(viewport.width, 'timeline'),
    );
    expect(page.url()).toBe(original);
    expect(await page.evaluate(() => sessionStorage.getItem('laicai.mode'))).toBe('"demo"');
    await expect(page.getByRole('navigation', { name: '主导航' }).getByRole('button')).toHaveText([
      '市场',
      '策略',
      '模拟盘',
    ]);
    await expect(
      page.getByRole('button', { name: '运行提醒 1 · 测试范围', exact: true }),
    ).toHaveAttribute('data-attention', 'true');
    await expect(history.locator('a')).toHaveCount(0);
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(
      true,
    );
    clean(network);
  });
}
for (const refusal of ['html403', 'empty404', 'invalid200'] as const) {
  test(`strict GET financial checks withdraw both references after ${refusal}, then remain hidden on 503`, async ({
    page,
  }) => {
    const network = await routes(page);
    await page.goto('/?page=market');
    const history = await open(page, network);
    for (const index of [0, 1])
      await history
        .locator('.incident-record')
        .nth(index)
        .getByText('查看当时快照与知悉依据', { exact: true })
        .click();
    network.behavior.refusal = refusal;
    await history.getByRole('button', { name: '刷新异常记录', exact: true }).click();
    await expect(history.getByRole('alert')).toBeVisible();
    await expect(history.locator('.incident-record')).toHaveCount(0);
    network.behavior.unavailable = true;
    await history.getByRole('button', { name: '刷新异常记录', exact: true }).click();
    await expect(history.getByRole('alert')).toContainText('暂时无法更新异常记录');
    await expect(history.locator('.incident-record')).toHaveCount(0);
    await expect(history).not.toContainText('PRIVATE');
    await expect(
      page.getByRole('button', { name: '运行提醒 1 · 测试范围', exact: true }),
    ).toHaveAttribute('data-attention', 'true');
    clean(network);
  });
}
