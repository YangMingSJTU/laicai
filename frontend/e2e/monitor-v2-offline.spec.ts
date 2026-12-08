import { readFile } from 'node:fs/promises';
import { extname, resolve, sep } from 'node:path';
import { fileURLToPath } from 'node:url';
import { expect, test, type Locator, type Page, type TestInfo } from '@playwright/test';
import { ALERT_COVERAGE } from '../src/platform/alerts-api';
import { testAttention } from '../src/platform/alerts.test-support';
import { CHECKED, page as historyPage, task } from '../src/platform/incident-api.test-support';
import type { IncidentMonitorStatus } from '../src/platform/incident-monitor-api';
import { monitorFixture } from '../src/platform/incident-monitor.test-support';
import { scanFixture } from './scan-fixtures';

const ORIGIN = 'https://laicai.invalid',
  DIST = fileURLToPath(new URL('../dist/', import.meta.url)),
  MONITOR = '/api/v1/system/incident-monitor';
const mime: Record<string, string> = {
  '.html': 'text/html',
  '.js': 'text/javascript',
  '.css': 'text/css',
  '.svg': 'image/svg+xml',
  '.woff2': 'font/woff2',
  '.png': 'image/png',
};
async function fixture(page: Page) {
  // Explicit TEST DTOs only: these do not prove actual delivery or an online API.
  const behavior = {
    value: monitorFixture('fixture', CHECKED, 'delivery_pending'),
    failure: null as null | 'html403' | 'empty404' | 'bad200' | 'array200' | 'unavailable',
  };
  const rejected: string[] = [],
    errors: string[] = [],
    calls: string[] = [];
  const allowed = new Set([
    MONITOR,
    '/api/v1/system/alerts',
    '/api/v1/system/scans',
    '/api/v1/system/incidents',
  ]);
  page.on('pageerror', (error) => errors.push(error.message));
  await page.clock.install({ time: new Date(CHECKED) });
  await page.addInitScript(() => sessionStorage.setItem('laicai.mode', '"demo"'));
  await page.route('**/*', async (route) => {
    const request = route.request(),
      url = new URL(request.url());
    // Every asset and API is fulfilled. Deliberately no continue/fetch/proxy.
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
      const relative = url.pathname === '/' ? 'index.html' : url.pathname.slice(1),
        path = resolve(DIST, relative);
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
    if (url.pathname === MONITOR) {
      expect([...url.searchParams.keys()]).toEqual(['scope']);
      if (behavior.failure && !['bad200', 'array200'].includes(behavior.failure)) {
        await route.fulfill({
          status:
            behavior.failure === 'html403' ? 403 : behavior.failure === 'empty404' ? 404 : 503,
          contentType: 'text/html',
          body: 'PRIVATE_MONITOR_REFUSAL',
        });
        return;
      }
      body =
        behavior.failure === 'bad200'
          ? { ...behavior.value, contract: 'platform-incident-monitor/v1' }
          : behavior.failure === 'array200'
            ? {
                ...behavior.value,
                state: 'recorded',
                attempt: { ...behavior.value.attempt, outcome: 'recorded' },
                last_commit: {
                  ...behavior.value.last_commit,
                  delivery_outcome: ['pending'],
                },
              }
            : behavior.value;
    } else if (url.pathname === '/api/v1/system/alerts') {
      expect([...url.searchParams.keys()]).toEqual(['scope', 'status', 'limit']);
      const items = [{ ...task(), message: 'TEST 当前任务独立保留，不受监测状态影响' }];
      body = {
        scope: 'fixture',
        checked_at: CHECKED,
        coverage: [...ALERT_COVERAGE],
        counts: { active: 1, waiting: 0, recovered: 0, closed: 0 },
        attention: testAttention(items),
        filtered_count: 1,
        items,
        next_cursor: null,
      };
    } else if (url.pathname === '/api/v1/system/scans') {
      expect([...url.searchParams.keys()]).toEqual(['scope']);
      body = scanFixture('fixture', CHECKED);
    } else {
      expect([...url.searchParams]).toEqual([
        ['scope', 'fixture'],
        ['status', 'unacknowledged'],
        ['limit', '20'],
      ]);
      body = historyPage([]);
    }
    await route.fulfill({
      status: 200,
      contentType: 'application/json',
      body: JSON.stringify(body),
    });
  });
  return { behavior, rejected, errors, calls };
}
async function open(page: Page) {
  await page.goto(`${ORIGIN}/?page=market`);
  const trigger = page.getByRole('button', { name: '运行提醒 1 · 测试范围', exact: true });
  await trigger.click();
  const panel = page.getByRole('region', { name: '后台任务提醒', exact: true }),
    monitor = panel.getByRole('region', { name: '本 API 异常监测', exact: true });
  await expect(monitor.getByText('本轮仍有待收取事件', { exact: true })).toBeVisible();
  await panel.getByRole('button', { name: '异常记录与知悉', exact: true }).click();
  await expect(panel.getByText('本次固定读取没有未知悉记录。', { exact: false })).toBeVisible();
  return { trigger, panel, monitor };
}
async function refresh(monitor: Locator) {
  await monitor.getByRole('button', { name: '刷新监测状态', exact: true }).click();
}
async function screenshot(
  page: Page,
  monitor: Locator,
  info: TestInfo,
  name: string,
  anchor = monitor.locator('.incident-monitor-heading'),
) {
  await anchor.evaluate((element) => {
    const header = document.querySelector('.site-header')?.getBoundingClientRect().height ?? 104;
    window.scrollTo({
      top: scrollY + element.getBoundingClientRect().top - header - 14,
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
function clean(state: Awaited<ReturnType<typeof fixture>>) {
  expect(state.rejected).toEqual([]);
  expect(state.errors).toEqual([]);
}
function next(value: IncidentMonitorStatus, state: IncidentMonitorStatus['state']) {
  const result = monitorFixture('fixture', CHECKED, state),
    cycle = (value.attempt?.cycle ?? 0) + 1;
  if (result.attempt) result.attempt.cycle = cycle;
  if (result.last_commit) result.last_commit.cycle = cycle;
  return result;
}
for (const viewport of [
  { width: 1440, height: 900 },
  { width: 1024, height: 768 },
  { width: 390, height: 844 },
])
  test(`offline v2 dual-axis monitor and inline evidence ${viewport.width}`, async ({
    page,
  }, info) => {
    await page.setViewportSize(viewport);
    const state = await fixture(page),
      { monitor, trigger, panel } = await open(page);
    await expect(monitor.getByText('本轮其他来源读取完成', { exact: true })).toBeVisible();
    await expect(monitor).not.toContainText('本轮其他来源读取失败');
    await screenshot(page, monitor, info, `monitor-v2-${viewport.width}-pending.png`);
    const tasks = state.calls.filter((path) => path.endsWith('/alerts')).length,
      histories = state.calls.filter((path) => path.endsWith('/incidents')).length;
    state.behavior.value = next(state.behavior.value, 'source_unavailable');
    state.behavior.value.last_commit!.delivery_outcome = 'pending';
    await refresh(monitor);
    await expect(monitor.getByText('本轮其他来源读取失败', { exact: true })).toBeVisible();
    await expect(monitor.getByText('本轮仍有待收取事件', { exact: true })).toBeVisible();
    await screenshot(page, monitor, info, `monitor-v2-${viewport.width}-both.png`);
    await monitor.getByText('查看本 API 监测依据', { exact: true }).click();
    await expect(monitor.getByText('f'.repeat(64), { exact: true })).toBeVisible();
    await screenshot(
      page,
      monitor,
      info,
      `monitor-v2-${viewport.width}-details.png`,
      monitor.getByText('上次确认提交', { exact: true }),
    );
    await expect(trigger).toHaveAttribute('aria-label', '运行提醒 1 · 测试范围');
    await expect(panel.locator('.sys-alert-record')).toHaveCount(1);
    expect(state.calls.filter((path) => path.endsWith('/alerts'))).toHaveLength(tasks);
    expect(state.calls.filter((path) => path.endsWith('/incidents'))).toHaveLength(histories);
    clean(state);
  });

test('offline v2 pending is not a source failure and no-pending is not a health guarantee', async ({
  page,
}) => {
  const state = await fixture(page),
    { monitor } = await open(page);
  for (const target of ['recorded', 'source_unavailable'] as const) {
    state.behavior.value = next(state.behavior.value, target);
    await refresh(monitor);
    await expect(monitor.getByText('本轮可见已提交事件无待收取', { exact: true })).toBeVisible();
    await expect(
      monitor.getByText(target === 'recorded' ? '本轮其他来源读取完成' : '本轮其他来源读取失败', {
        exact: true,
      }),
    ).toBeVisible();
    await expect(monitor).toContainText('不涵盖未提交事务、未来提交或完整历史');
  }
  clean(state);
});
for (const target of ['busy', 'failed'] as const)
  test(`offline v2 ${target} cannot borrow an older successful commit`, async ({ page }) => {
    const state = await fixture(page),
      { monitor } = await open(page),
      old = state.behavior.value.last_commit!;
    state.behavior.value = next(state.behavior.value, target);
    state.behavior.value.last_commit = old;
    await refresh(monitor);
    await expect(
      monitor.getByLabel('本轮监测两项结论').getByText('本次尚无有效确认依据', { exact: true }),
    ).toHaveCount(2);
    await expect(monitor.getByText('本轮仍有待收取事件', { exact: true })).toHaveCount(0);
    await expect(monitor).toContainText(
      target === 'busy' ? '未证明新增投递、采样或提交' : '不能判断是否已提交',
    );
    clean(state);
  });
for (const failure of ['html403', 'empty404', 'bad200', 'array200', 'unavailable'] as const)
  test(`offline v2 ${failure} withdraws both axes without touching tasks or history`, async ({
    page,
  }) => {
    const state = await fixture(page),
      { monitor, panel, trigger } = await open(page);
    await monitor.getByText('查看本 API 监测依据', { exact: true }).click();
    await expect(monitor.getByText('f'.repeat(64), { exact: true })).toBeVisible();
    state.behavior.failure = failure;
    await refresh(monitor);
    await expect(monitor.getByRole('status')).toBeVisible();
    await expect(monitor.getByText('本轮仍有待收取事件', { exact: true })).toHaveCount(0);
    await expect(monitor.locator('time')).toHaveCount(0);
    await expect(monitor.getByText('f'.repeat(64), { exact: true })).toHaveCount(0);
    await expect(monitor).not.toContainText('PRIVATE');
    await expect(panel.locator('.sys-alert-record')).toHaveCount(1);
    await expect(trigger).toHaveAttribute('aria-label', '运行提醒 1 · 测试范围');
    await expect(panel).toContainText('本次固定读取没有未知悉记录');
    clean(state);
  });
test('offline v2 a new serving API process does not inherit the old dual-axis evidence', async ({
  page,
}) => {
  const state = await fixture(page),
    { monitor } = await open(page);
  state.behavior.value = monitorFixture('fixture', CHECKED, 'starting');
  state.behavior.value.observer_context = 'a'.repeat(64);
  await refresh(monitor);
  await expect(monitor.getByText('本 API 异常监测启动中', { exact: true })).toBeVisible();
  await expect(monitor.getByText('本轮仍有待收取事件', { exact: true })).toHaveCount(0);
  await monitor.getByText('查看本 API 监测依据', { exact: true }).click();
  await expect(monitor.getByText('a'.repeat(64), { exact: true })).toBeVisible();
  await expect(monitor).toContainText('本 API 尚无确认提交依据');
  clean(state);
});
test('offline v2 expired validity withdraws both axes without waiting for polling', async ({
  page,
}) => {
  const state = await fixture(page),
    { monitor } = await open(page);
  state.behavior.value.valid_until = '2026-10-16T08:00:00.001Z';
  await refresh(monitor);
  await page.clock.runFor(5);
  await expect(monitor.getByRole('status')).toContainText('监测读取已过期');
  await expect(monitor.getByText('本轮仍有待收取事件', { exact: true })).toHaveCount(0);
  await expect(monitor.getByText('本轮其他来源读取完成', { exact: true })).toHaveCount(0);
  clean(state);
});
