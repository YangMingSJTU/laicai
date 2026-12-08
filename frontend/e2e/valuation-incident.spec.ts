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
import { valuationTimeline } from '../src/platform/valuation-incident.test-support';
import { captureComparisonViewport } from './comparison-screenshots';
import { scanFixture } from './scan-fixtures';

// Synthetic public observations only; never real API or financial service evidence.
const ORIGIN = 'http://127.0.0.1:5173';
const INCIDENTS = '/api/v1/system/incidents';
const screenshot = (width: number, view: string) =>
  fileURLToPath(
    new URL(`../../docs/assets/valuation-incident-${width}-${view}.png`, import.meta.url),
  );
function samples() {
  const verified = valuationTimeline(),
    unverified = valuationTimeline('unverified');
  for (const entry of unverified.items) {
    entry.record.incident_id = hashId(999);
    entry.record.event_id = hashId(entry.record.version === 1 ? 1999 : 3999);
    entry.record.binding.source_id = hashId(999);
    if (entry.record.snapshot.task) {
      entry.record.snapshot.task.id = hashId(999);
      entry.record.snapshot.task.account_job!.account_role = 'benchmark';
    }
    if (entry.record.snapshot.valuation) {
      entry.record.snapshot.valuation.account_role = 'benchmark';
      entry.record.snapshot.valuation.basis_event_id = hashId(1999);
    }
    entry.previous_event_id = entry.record.version === 1 ? null : hashId(1999);
  }
  unverified.incident_id = hashId(999);
  unverified.head_event_id = hashId(3999);
  return { verified, unverified };
}
function currentAlerts(): AlertsPage {
  return {
    scope: 'fixture',
    checked_at: CHECKED,
    coverage: [...ALERT_COVERAGE],
    counts: { active: 1, waiting: 0, recovered: 0, closed: 0 },
    attention: testAttention([task()]),
    filtered_count: 1,
    items: [{ ...task(), message: 'TEST：当前问题不因历史估值恢复或知悉而减少' }],
    next_cursor: null,
  };
}
async function routes(page: Page) {
  const market = createTestService(),
    data = samples();
  const events = new Map(
    [data.verified, data.unverified].map((value) => [
      `${INCIDENTS}/${value.incident_id}/events`,
      value,
    ]),
  );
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
          {
            status: behavior.refusal === 'html403' ? 403 : 404,
          },
        );
      else {
        const body = historyPage([data.verified.items[0].record, data.unverified.items[0].record]);
        if (behavior.refusal === 'invalid200')
          Object.assign(body.items[0].snapshot, { task: null, payload: 'PRIVATE_INVALID' });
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
  await expect(panel.locator('.sys-alert-record')).toHaveCount(1);
  const history = panel.getByRole('region', { name: '异常记录与知悉', exact: true });
  expect(network.calls.filter((call) => call.path === INCIDENTS)).toHaveLength(0);
  await history.getByRole('button', { name: '异常记录与知悉', exact: true }).click();
  await expect(history.locator('.incident-record')).toHaveCount(2);
  return { panel, history };
}

for (const viewport of [
  { width: 1440, height: 900 },
  { width: 1024, height: 768 },
  { width: 390, height: 844 },
]) {
  test(`strict GET valuation evidence, unverified candidate and immutable timeline ${viewport.width}`, async ({
    page,
  }) => {
    await page.setViewportSize(viewport);
    const network = await routes(page);
    await page.goto('/?page=market');
    const { history } = await open(page, network),
      original = page.url();
    const verified = history.locator('.incident-record').nth(0),
      unverified = history.locator('.incident-record').nth(1);
    await expect(
      verified.getByText('后续检查已就绪，已核对完整报告封存依据', { exact: true }),
    ).toBeVisible();
    await expect(
      unverified.getByText('后续候选未通过核验，未证明恢复', { exact: true }),
    ).toBeVisible();
    await expect(history.locator('.incident-counts dd')).toHaveText(['2', '2', '0']);
    await captureComparisonViewport(
      page,
      history.locator('.incident-toolbar'),
      screenshot(viewport.width, 'summary'),
    );
    await verified.getByText('查看当时快照与知悉依据', { exact: true }).click();
    await expect(verified).toContainText(
      '不表示数值已重演、当前净值正确、具备交易许可或现金已核验',
    );
    await expect(
      verified.getByText(
        network.data.verified.items[0].record.snapshot.valuation!.report!.report_id,
        { exact: true },
      ),
    ).toBeVisible();
    await expect(verified).toContainText('r9 / r7；报告前缀不一定是检查时的最新版本');
    await captureComparisonViewport(
      page,
      verified.getByText('后续估值检查', { exact: true }),
      screenshot(viewport.width, 'details'),
    );
    await unverified.getByText('查看当时快照与知悉依据', { exact: true }).click();
    await expect(unverified.getByText('封存报告', { exact: true })).toHaveCount(0);
    await expect(unverified.getByText('后续来源检查', { exact: true })).toHaveCount(0);
    await expect(unverified).toContainText('独立基准侧 · CNY；版本属于独立基准侧');
    const timeline = unverified.getByRole('region', { name: '此记录的变化历史', exact: true });
    await timeline.getByRole('button', { name: '查看此记录的变化历史', exact: true }).click();
    await expect(timeline.locator('.incident-timeline-events > li')).toHaveCount(2);
    const candidate = timeline.locator('.incident-timeline-events > li').first();
    await expect(candidate.locator('h5')).toHaveText('v2 · 来源观测');
    await candidate.getByText('展开此事件的当时依据', { exact: true }).click();
    await expect(candidate).toContainText(
      '后续候选未通过核验，未证明恢复；未公开不可信来源时点、版本或报告',
    );
    await expect(candidate.getByText('封存报告', { exact: true })).toHaveCount(0);
    await expect(timeline.getByRole('button', { name: /确认已知悉|重试任务|补做/ })).toHaveCount(0);
    await captureComparisonViewport(
      page,
      candidate.getByText('后续估值检查', { exact: true }),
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
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(
      true,
    );
    clean(network);
  });
}
for (const refusal of ['html403', 'empty404', 'invalid200'] as const) {
  test(`strict GET valuation report withdrawal stays latched after ${refusal} then 503`, async ({
    page,
  }) => {
    const network = await routes(page);
    await page.goto('/?page=market');
    const { history } = await open(page, network);
    const verified = history.locator('.incident-record').first();
    await verified.getByText('查看当时快照与知悉依据', { exact: true }).click();
    const reportId = network.data.verified.items[0].record.snapshot.valuation!.report!.report_id;
    await expect(verified.getByText(reportId, { exact: true })).toBeVisible();
    network.behavior.refusal = refusal;
    await history.getByRole('button', { name: '刷新异常记录', exact: true }).click();
    await expect(history.getByRole('alert')).toBeVisible();
    await expect(history.locator('.incident-record')).toHaveCount(0);
    network.behavior.unavailable = true;
    await history.getByRole('button', { name: '刷新异常记录', exact: true }).click();
    await expect(history.getByRole('alert')).toContainText('暂时无法更新异常记录');
    await expect(history.getByText(reportId, { exact: true })).toHaveCount(0);
    await expect(history.locator('.incident-record')).toHaveCount(0);
    await expect(history).not.toContainText('PRIVATE');
    await expect(
      page.getByRole('button', { name: '运行提醒 1 · 测试范围', exact: true }),
    ).toHaveAttribute('data-attention', 'true');
    clean(network);
  });
}
