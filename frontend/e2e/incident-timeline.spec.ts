import { fulfillDisabledMonitor } from './monitor-fixtures';
import { fileURLToPath } from 'node:url';
import { expect, test, type Page } from '@playwright/test';
import { testAttention } from '../src/platform/alerts.test-support';
import { createTestService, jsonResponse, TEST_INSTRUMENT } from '../src/market/api.test-support';
import { ALERT_COVERAGE, type AlertsPage } from '../src/platform/alerts-api';
import {
  CHECKED,
  hashId,
  incident,
  page as historyPage,
  task,
} from '../src/platform/incident-api.test-support';
import { timelineEntries, timelinePage } from '../src/platform/incident-timeline.test-support';
import type { TimelineEntry, TimelinePage } from '../src/platform/incident-timeline-api';
import { captureComparisonViewport } from './comparison-screenshots';
import { scanFixture } from './scan-fixtures';

// Explicit synthetic browser observations, never requests to a real business API.
// Historical events have no acknowledgement, retry, cancellation or write route.
const ORIGIN = 'http://127.0.0.1:5173';
const INCIDENTS = '/api/v1/system/incidents';
const EVENTS = `${INCIDENTS}/${incident().incident_id}/events`;
const screenshot = (width: number, view: string) =>
  fileURLToPath(new URL(`../../docs/assets/timeline-${width}-${view}.png`, import.meta.url));
function currentAlerts(): AlertsPage {
  return {
    scope: 'fixture',
    checked_at: CHECKED,
    coverage: [...ALERT_COVERAGE],
    counts: { active: 1, waiting: 0, recovered: 0, closed: 0 },
    attention: testAttention([task()]),
    filtered_count: 1,
    items: [{ ...task(), message: 'TEST：当前提醒独立投影，历史不改变数量' }],
    next_cursor: null,
  };
}
async function routes(page: Page) {
  const market = createTestService();
  const allowed = new Set([
    '/api/v1/system/alerts',
    '/api/v1/system/scans',
    INCIDENTS,
    EVENTS,
    '/api/v1/market-categories',
    '/api/v1/instruments',
    '/api/v1/watchlist',
    '/api/v1/research/collection-status',
    '/api/v1/research/runs',
    ...['overview', 'bars', 'profile', 'distributions', 'observations'].map(
      (key) => `/api/v1/instruments/${TEST_INSTRUMENT.id}/${key}`,
    ),
  ]);
  const calls: { path: string; method: string; params: [string, string][] }[] = [],
    rejected: string[] = [],
    errors: string[] = [];
  const contexts = new Map<number, TimelineEntry[]>(),
    cursors = new Map<string, { watermark: number; head: string; offset: number }>();
  const behavior = {
    total: 4,
    generation: 0,
    refusal: null as null | 'html403' | 'empty404' | 'broken-chain',
    cursorConflict: false,
    unavailable: false,
  };
  page.on('pageerror', (error) => errors.push(error.message));
  await page.addInitScript(() => sessionStorage.setItem('laicai.mode', '"demo"'));
  await page.route('**/*', async (route) => {
    const request = route.request(),
      url = new URL(request.url()),
      path = decodeURIComponent(url.pathname),
      api = path === '/api' || path.startsWith('/api/');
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
    calls.push({ path, method: request.method(), params: [...url.searchParams] });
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
      const watermark = 100 + behavior.generation;
      if (!contexts.has(watermark)) contexts.set(watermark, timelineEntries(behavior.total));
      response = jsonResponse(
        historyPage([contexts.get(watermark)![0].record], {
          watermark,
          checked_at:
            behavior.generation === 0 ? CHECKED : `2026-10-16T08:0${behavior.generation + 1}:00Z`,
        }),
      );
    } else if (path === EVENTS) {
      expect([...url.searchParams.keys()]).toEqual(
        url.searchParams.has('cursor')
          ? ['scope', 'head_event_id', 'watermark', 'limit', 'cursor']
          : ['scope', 'head_event_id', 'watermark', 'limit'],
      );
      expect(url.searchParams.get('scope')).toBe('fixture');
      expect(url.searchParams.get('limit')).toBe('20');
      const watermark = Number(url.searchParams.get('watermark')),
        entries = contexts.get(watermark)!;
      expect(entries).toBeDefined();
      expect(url.searchParams.get('head_event_id')).toBe(entries[0].record.event_id);
      const cursor = url.searchParams.get('cursor'),
        previous = cursor ? cursors.get(cursor)! : null;
      if (cursor)
        expect(previous).toEqual({ watermark, head: entries[0].record.event_id, offset: 20 });
      if (behavior.unavailable)
        response = jsonResponse(
          { detail: { code: 'INCIDENTS_STORAGE_UNAVAILABLE', message: 'PRIVATE_ERROR' } },
          503,
        );
      else if (behavior.refusal === 'html403' || behavior.refusal === 'empty404')
        response = new Response(
          behavior.refusal === 'html403' ? '<html>PRIVATE_PERMISSION</html>' : '',
          { status: behavior.refusal === 'html403' ? 403 : 404 },
        );
      else if (cursor && behavior.cursorConflict)
        response = jsonResponse({ detail: { code: 'INCIDENT_TIMELINE_CONTEXT_CHANGED' } }, 409);
      else {
        const offset = previous?.offset ?? 0;
        const value: TimelinePage = {
          ...timelinePage(entries.length, offset),
          watermark,
          checked_at: `2026-10-16T08:0${watermark - 99}:00.000100Z`,
          items: structuredClone(entries.slice(offset, offset + 20)),
        };
        if (offset + 20 < entries.length) {
          value.next_cursor = Buffer.from(
            `timeline:fixture:${watermark}:${value.head_event_id}:${offset + 20}`,
          ).toString('base64url');
          cursors.set(value.next_cursor, {
            watermark,
            head: value.head_event_id,
            offset: offset + 20,
          });
        }
        if (cursor && behavior.refusal === 'broken-chain') {
          value.items[0].previous_event_id = hashId(9999);
          value.items[0].record.snapshot.task!.message = 'PRIVATE_BROKEN_CHAIN';
        }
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
  return { calls, rejected, errors, behavior };
}
function clean(network: Awaited<ReturnType<typeof routes>>) {
  expect(network.rejected).toEqual([]);
  expect(network.errors).toEqual([]);
  expect(network.calls.every((call) => call.method === 'GET')).toBe(true);
  expect(
    network.calls
      .filter((call) => call.path.startsWith('/api/v1/system/'))
      .every((call) => new URLSearchParams(call.params).get('scope') === 'fixture'),
  ).toBe(true);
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
  await expect(history.locator('.incident-record')).toHaveCount(1);
  expect(network.calls.filter((call) => call.path === EVENTS)).toHaveLength(0);
  const timeline = history.getByRole('region', { name: '此记录的变化历史', exact: true });
  await timeline.getByRole('button', { name: '查看此记录的变化历史', exact: true }).click();
  await expect(timeline.locator('.incident-timeline-events > li')).toHaveCount(
    Math.min(20, network.behavior.total),
  );
  return { panel, history, timeline };
}
for (const viewport of [
  { width: 1440, height: 900 },
  { width: 1024, height: 768 },
  { width: 390, height: 844 },
]) {
  test(`strict GET timeline: historical changes and old knowledge remain separate ${viewport.width}`, async ({
    page,
  }) => {
    await page.setViewportSize(viewport);
    const network = await routes(page);
    await page.goto('/?page=market');
    const { history, timeline } = await open(page, network),
      original = page.url();
    await expect(timeline.locator('h5')).toHaveText([
      'v4 · 本次未再报告（未证明恢复）',
      'v3 · 来源观测',
      'v2 · 人工知悉（不是恢复）',
      'v1 · 来源观测',
    ]);
    await expect(timeline).toContainText('旧知悉不作用于新事件');
    await expect(timeline).toContainText('本次未再报告，未证明恢复');
    await expect(history.locator('.incident-counts dd')).toHaveText(['1', '1', '0']);
    await expect(history.locator('.incident-review-state')).toHaveText('此版本未知悉');
    await expect(timeline.getByRole('button', { name: /确认已知悉|重试任务|补做/ })).toHaveCount(0);
    await expect(history.getByRole('button', { name: '确认已知悉', exact: true })).toHaveCount(1);
    await captureComparisonViewport(
      page,
      timeline.locator('.incident-timeline-toggle'),
      screenshot(viewport.width, 'summary'),
    );
    const first = timeline.locator('.incident-timeline-events > li').first();
    await first.locator('summary').click();
    await expect(
      first.getByText(timelineEntries()[0].record.event_id, { exact: true }),
    ).toBeVisible();
    await expect(first).toContainText('TEST：第 3 次来源观测仍需核对');
    await expect(first).toContainText('不是金融账本版本');
    await captureComparisonViewport(
      page,
      first.locator('h5'),
      screenshot(viewport.width, 'details'),
    );
    const acknowledged = timeline.locator('[data-event-type="acknowledged"]');
    await acknowledged.locator('summary').click();
    await expect(acknowledged.getByText('当时知悉的事件', { exact: true })).toBeVisible();
    await expect(
      acknowledged.getByText(timelineEntries()[3].record.event_id, { exact: true }),
    ).toHaveCount(2);
    await expect(acknowledged.getByRole('button')).toHaveCount(0);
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
test('strict GET timeline: old-watermark pagination excludes a later head until upper refresh and explicit reopen', async ({
  page,
}) => {
  const network = await routes(page);
  network.behavior.total = 22;
  await page.goto('/?page=market');
  const { history, timeline } = await open(page, network);
  const first = timeline.locator('.incident-timeline-events > li').first();
  await first.locator('summary').click();
  network.behavior.total = 23;
  network.behavior.generation++;
  await timeline.getByRole('button', { name: '再加载 20 个更早事件', exact: true }).click();
  await expect(timeline.locator('.incident-timeline-events > li')).toHaveCount(22);
  await expect(first.locator('details')).toHaveAttribute('open', '');
  await expect(timeline.locator('.incident-timeline-reading')).toContainText('固定水位 100');
  await expect(timeline.locator('h5').first()).toHaveText('v22 · 来源观测');
  await expect(timeline.locator('h5').last()).toHaveText('v1 · 来源观测');
  const eventsBefore = network.calls.filter((call) => call.path === EVENTS).length;
  await history.getByRole('button', { name: '刷新异常记录', exact: true }).click();
  await expect(history.locator('.incident-toolbar')).toContainText('水位 101');
  const next = history.getByRole('region', { name: '此记录的变化历史', exact: true });
  await expect(
    next.getByRole('button', { name: '查看此记录的变化历史', exact: true }),
  ).toHaveAttribute('aria-expanded', 'false');
  expect(network.calls.filter((call) => call.path === EVENTS)).toHaveLength(eventsBefore);
  await next.getByRole('button', { name: '查看此记录的变化历史', exact: true }).click();
  await expect(next.locator('h5').first()).toHaveText('v23 · 来源观测');
  await expect(next.locator('.incident-timeline-reading')).toContainText('固定水位 101');
  clean(network);
});
test('strict GET timeline: a cursor conflict cannot silently switch to a new head', async ({
  page,
}) => {
  const network = await routes(page);
  network.behavior.total = 22;
  await page.goto('/?page=market');
  const { timeline } = await open(page, network);
  const firstReads = network.calls.filter((call) => call.path === EVENTS).length;
  network.behavior.cursorConflict = true;
  await timeline.getByRole('button', { name: '再加载 20 个更早事件', exact: true }).click();
  await expect(timeline.getByRole('alert')).toContainText('先刷新上层异常记录');
  await expect(timeline.getByRole('alert')).toContainText('未自动切换事件版本');
  await expect(timeline.locator('.incident-timeline-events > li')).toHaveCount(20);
  await expect(
    timeline.getByRole('button', { name: '再加载 20 个更早事件', exact: true }),
  ).toBeDisabled();
  expect(network.calls.filter((call) => call.path === EVENTS)).toHaveLength(firstReads + 1);
  expect(
    network.calls.filter(
      (call) => call.path === EVENTS && new URLSearchParams(call.params).has('cursor'),
    ),
  ).toHaveLength(1);
  clean(network);
});
for (const refusal of ['html403', 'empty404', 'broken-chain'] as const) {
  test(`strict GET timeline: ${refusal} withdraws event evidence and its outer subject`, async ({
    page,
  }) => {
    const network = await routes(page);
    network.behavior.total = 22;
    await page.goto('/?page=market');
    const { panel, history, timeline } = await open(page, network);
    const first = timeline.locator('.incident-timeline-events > li').first();
    await first.locator('summary').click();
    await expect(
      first.getByText(timelineEntries(22)[0].record.event_id, { exact: true }),
    ).toBeVisible();
    network.behavior.refusal = refusal;
    await timeline.getByRole('button', { name: '再加载 20 个更早事件', exact: true }).click();
    await expect(history.locator('.incident-record')).toHaveCount(0);
    await expect(history.getByRole('alert')).toContainText(
      refusal === 'broken-chain'
        ? '未通过核验'
        : refusal === 'empty404'
          ? '不可访问'
          : '不允许读取或知悉',
    );
    await expect(history.locator('.incident-timeline-events > li')).toHaveCount(0);
    await expect(history.getByRole('button', { name: '确认已知悉', exact: true })).toHaveCount(0);
    await expect(history).not.toContainText('PRIVATE');
    await expect(panel.locator('.sys-alert-record')).toHaveCount(1);
    clean(network);
  });
}
test('strict GET timeline: a later 503 cannot resurrect previously denied cached events', async ({
  page,
}) => {
  const network = await routes(page);
  network.behavior.total = 22;
  await page.goto('/?page=market');
  const { history, timeline } = await open(page, network);
  network.behavior.refusal = 'html403';
  await timeline.getByRole('button', { name: '再加载 20 个更早事件', exact: true }).click();
  await expect(history.locator('.incident-record')).toHaveCount(0);
  network.behavior.refusal = null;
  network.behavior.unavailable = true;
  await history.getByRole('button', { name: '刷新异常记录', exact: true }).click();
  await expect(history.locator('.incident-record')).toHaveCount(1);
  const reopened = history.getByRole('region', { name: '此记录的变化历史', exact: true });
  await reopened.getByRole('button', { name: '查看此记录的变化历史', exact: true }).click();
  await expect(reopened.getByRole('alert')).toContainText('暂时无法读取变化历史');
  await expect(reopened.locator('.incident-timeline-events > li')).toHaveCount(0);
  await expect(reopened).not.toContainText('保留的是固定时点的旧事件');
  await expect(
    history.getByText(timelineEntries(22).at(-1)!.record.event_id, { exact: true }),
  ).toHaveCount(0);
  clean(network);
});
