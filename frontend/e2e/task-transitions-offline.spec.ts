import { readFile } from 'node:fs/promises';
import { extname, resolve, sep } from 'node:path';
import { fileURLToPath } from 'node:url';
import { expect, test, type Locator, type Page, type TestInfo } from '@playwright/test';
import { ALERT_COVERAGE } from '../src/platform/alerts-api';
import { testAttention } from '../src/platform/alerts.test-support';
import { CHECKED, page as historyPage, task } from '../src/platform/incident-api.test-support';
import { monitorFixture } from '../src/platform/incident-monitor.test-support';
import {
  taskTransition,
  taskTransitionTimeline,
} from '../src/platform/task-transition.test-support';
import { scanFixture } from './scan-fixtures';

const ORIGIN = 'https://laicai.invalid';
const DIST = fileURLToPath(new URL('../dist/', import.meta.url));
const INCIDENTS = '/api/v1/system/incidents';
const mime: Record<string, string> = {
  '.html': 'text/html',
  '.js': 'text/javascript',
  '.css': 'text/css',
  '.svg': 'image/svg+xml',
  '.woff2': 'font/woff2',
  '.png': 'image/png',
};

async function fixture(page: Page, timeline = taskTransitionTimeline()) {
  const rejected: string[] = [],
    errors: string[] = [],
    calls: string[] = [];
  const behavior = { refusal: null as null | 'html403' | 'empty404' | 'bad200' };
  const outer = timeline.items[0].record;
  const cursor = Buffer.from('source-page-2').toString('base64url');
  const allowed = new Set([
    '/api/v1/system/alerts',
    '/api/v1/system/scans',
    '/api/v1/system/incident-monitor',
    INCIDENTS,
    `${INCIDENTS}/${outer.incident_id}/events`,
  ]);
  page.on('pageerror', (error) => errors.push(error.message));
  await page.clock.install({ time: new Date(CHECKED) });
  await page.addInitScript(() => sessionStorage.setItem('laicai.mode', '"demo"'));
  await page.route('**/*', async (route) => {
    const request = route.request(),
      url = new URL(request.url());
    // There is deliberately no route.continue/fetch/proxy fallback here.
    if (url.origin !== ORIGIN || request.method() !== 'GET') {
      rejected.push(`${request.method()} ${url.origin}${url.pathname}`);
      await route.abort('blockedbyclient');
      return;
    }
    if (!url.pathname.startsWith('/api/')) {
      if (url.pathname === '/favicon.ico') {
        await route.fulfill({ status: 204, body: '' });
        return;
      }
      const relative = url.pathname === '/' ? 'index.html' : url.pathname.slice(1);
      const path = resolve(DIST, relative);
      if (
        !(relative === 'index.html' || /^assets\/[A-Za-z0-9._-]+$/.test(relative)) ||
        !path.startsWith(`${resolve(DIST)}${sep}`) ||
        !mime[extname(path)]
      ) {
        rejected.push(`asset ${url.pathname}`);
        await route.abort('blockedbyclient');
        return;
      }
      await route.fulfill({
        status: 200,
        contentType: mime[extname(path)],
        body: await readFile(path),
      });
      return;
    }
    if (!allowed.has(url.pathname)) {
      rejected.push(`API ${url.pathname}`);
      await route.abort('blockedbyclient');
      return;
    }
    calls.push(url.pathname);
    expect(url.searchParams.getAll('scope')).toEqual(['fixture']);
    let body: unknown;
    if (url.pathname === '/api/v1/system/alerts') {
      expect([...url.searchParams.keys()]).toEqual(['scope', 'status', 'limit']);
      const current = {
        ...task(),
        message: 'TEST：当前任务提醒独立于历史转换，历史不减少当前数量',
      };
      body = {
        scope: 'fixture',
        checked_at: CHECKED,
        coverage: [...ALERT_COVERAGE],
        counts: { active: 1, waiting: 0, recovered: 0, closed: 0 },
        attention: testAttention([current]),
        filtered_count: 1,
        items: [current],
        next_cursor: null,
      };
    } else if (url.pathname === '/api/v1/system/scans') {
      expect([...url.searchParams.keys()]).toEqual(['scope']);
      body = scanFixture('fixture', CHECKED);
    } else if (url.pathname === '/api/v1/system/incident-monitor') {
      expect([...url.searchParams.keys()]).toEqual(['scope']);
      body = monitorFixture('fixture', CHECKED);
    } else if (url.pathname === INCIDENTS) {
      expect([...url.searchParams.keys()]).toEqual(['scope', 'status', 'limit']);
      expect(url.searchParams.get('limit')).toBe('20');
      if (behavior.refusal === 'html403' || behavior.refusal === 'empty404') {
        await route.fulfill({
          status: behavior.refusal === 'html403' ? 403 : 404,
          contentType: 'text/html',
          body: 'PRIVATE_REFUSAL',
        });
        return;
      }
      body = historyPage([outer], { watermark: timeline.watermark });
      if (behavior.refusal === 'bad200') body = { ...(body as object), history_complete: true };
    } else {
      const offset = url.searchParams.has('cursor') ? 20 : 0;
      expect([...url.searchParams.keys()]).toEqual([
        'scope',
        'head_event_id',
        'watermark',
        'limit',
        ...(offset ? ['cursor'] : []),
      ]);
      expect(url.searchParams.get('head_event_id')).toBe(outer.event_id);
      expect(url.searchParams.get('watermark')).toBe(String(timeline.watermark));
      expect(url.searchParams.get('limit')).toBe('20');
      if (offset) expect(url.searchParams.get('cursor')).toBe(cursor);
      body = {
        ...timeline,
        items: timeline.items.slice(offset, offset + 20),
        next_cursor: offset + 20 < timeline.total_events ? cursor : null,
      };
    }
    await route.fulfill({
      status: 200,
      contentType: 'application/json',
      body: JSON.stringify(body),
    });
  });
  return { behavior, rejected, errors, calls };
}
async function openHistory(page: Page) {
  await page.goto(`${ORIGIN}/?page=market`);
  await page.getByRole('button', { name: /^运行提醒/ }).click();
  const alerts = page.getByRole('region', { name: '后台任务提醒' });
  await alerts.getByRole('button', { name: '异常记录与知悉' }).click();
  const history = alerts.getByRole('region', { name: '异常记录与知悉' });
  await expect(history.getByText(/已显示 1 \/ 1 条/)).toBeVisible();
  return history;
}
async function snapshot(page: Page, anchor: Locator, info: TestInfo, name: string) {
  await anchor.evaluate((element) => {
    const header = document.querySelector('.site-header')?.getBoundingClientRect().height ?? 104;
    window.scrollTo({
      top: window.scrollY + element.getBoundingClientRect().top - header - 14,
      behavior: 'instant',
    });
  });
  await expect
    .poll(() =>
      page.evaluate(
        () => document.documentElement.scrollWidth <= document.documentElement.clientWidth + 1,
      ),
    )
    .toBe(true);
  await page.screenshot({ path: info.outputPath(name), animations: 'disabled' });
}

for (const width of [1440, 1024, 390])
  test(`offline received source transitions and inline evidence ${width}`, async ({
    page,
  }, info) => {
    await page.setViewportSize({ width, height: width === 390 ? 844 : width === 1024 ? 768 : 900 });
    const state = await fixture(page),
      history = await openHistory(page);
    const record = history.locator('.incident-record').first();
    const core = record.getByLabel('当时来源转换', { exact: true });
    await expect(core).toContainText('来源发生');
    await expect(core).toContainText('平台收取');
    await expect(core).toContainText('来源事件 #40 · 平台版本 v6');
    await expect(core).toContainText('不代表当前任务状态或积压已追平');
    await snapshot(page, record, info, `task-transition-${width}-summary.png`);
    const evidence = record.locator(':scope > details');
    await evidence.locator('summary').click();
    await expect(evidence.getByText('NEW 自己的行 · 结束')).toBeVisible();
    await expect(
      evidence.getByText('仅为本次 SQL 捕获时的父身份，不是 OLD 中过去的父状态。'),
    ).toBeVisible();
    await snapshot(
      page,
      evidence.getByText('OLD 自己的行 · 任务编号'),
      info,
      `task-transition-${width}-old-new.png`,
    );
    await evidence.locator('summary').click();
    await record.getByRole('button', { name: '查看此记录的变化历史' }).click();
    const events = record.getByRole('list', { name: '此记录已保留的事件' });
    await expect(events.locator('li')).toHaveCount(6);
    await expect(events.getByText('v3 · 人工知悉（不是恢复）')).toBeVisible();
    await snapshot(page, events, info, `task-transition-${width}-timeline.png`);
    await expect(history.getByText('保留记录', { exact: true })).toBeVisible();
    expect(state.rejected).toEqual([]);
    expect(state.errors).toEqual([]);
    expect(state.calls.some((path) => path.endsWith('/events'))).toBe(true);
  });

test('offline source timeline pagination preserves source IDs through ACK and across own-row relations', async ({
  page,
}) => {
  const timeline = taskTransitionTimeline([
    'fault',
    ...Array.from({ length: 21 }, () => 'continuing' as const),
  ]);
  const state = await fixture(page, timeline),
    history = await openHistory(page);
  await history.getByRole('button', { name: '查看此记录的变化历史' }).click();
  const events = history.getByRole('list', { name: '此记录已保留的事件' });
  await expect(events.locator('li')).toHaveCount(20);
  await history.getByRole('button', { name: '再加载 20 个更早事件' }).click();
  await expect(events.locator('li')).toHaveCount(24);
  await expect(events.getByText('v3 · 人工知悉（不是恢复）')).toBeVisible();
  expect(state.rejected).toEqual([]);
  expect(state.errors).toEqual([]);
});
for (const refusal of ['html403', 'empty404', 'bad200'] as const)
  test(`offline new source withdrawal ${refusal}`, async ({ page }) => {
    const state = await fixture(page),
      history = await openHistory(page);
    await expect(history.getByLabel('当时来源转换', { exact: true })).toBeVisible();
    state.behavior.refusal = refusal;
    await history.getByRole('button', { name: '刷新异常记录' }).click();
    await expect(history.getByRole('alert')).toBeVisible();
    await expect(history.getByLabel('当时来源转换', { exact: true })).toHaveCount(0);
    await expect(history).not.toContainText('PRIVATE_REFUSAL');
    expect(state.rejected).toEqual([]);
    expect(state.errors).toEqual([]);
  });

test('offline cancellation is historical, not recovery', async ({ page }) => {
  const timeline = taskTransitionTimeline(['fault', 'cancelled']);
  // This test keeps the original fault while inspecting the delivered cancellation.
  expect(taskTransition('cancelled').snapshot.task_transition!.result).toBeNull();
  const state = await fixture(page, timeline),
    history = await openHistory(page);
  await expect(history.getByText('当时已取消；此前失败仍保留')).toBeVisible();
  await expect(history.getByLabel('当时来源转换', { exact: true })).toContainText('取消不等于恢复');
  expect(state.rejected).toEqual([]);
  expect(state.errors).toEqual([]);
});
