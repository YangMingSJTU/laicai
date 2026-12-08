import { readFile } from 'node:fs/promises';
import { extname, resolve, sep } from 'node:path';
import { fileURLToPath } from 'node:url';
import { expect, test, type Locator, type Page, type TestInfo } from '@playwright/test';
import { ALERT_COVERAGE } from '../src/platform/alerts-api';
import { testAttention } from '../src/platform/alerts.test-support';
import { CHECKED, page as historyPage, task } from '../src/platform/incident-api.test-support';
import { monitorFixture } from '../src/platform/incident-monitor.test-support';
import { decisionTimeline, DECISION_OWNER } from '../src/platform/decision-transition.test-support';
import { scanFixture } from './scan-fixtures';

const ORIGIN = 'https://laicai.invalid',
  DIST = fileURLToPath(new URL('../dist/', import.meta.url)),
  INCIDENTS = '/api/v1/system/incidents';
const mime: Record<string, string> = {
  '.html': 'text/html',
  '.js': 'text/javascript',
  '.css': 'text/css',
  '.svg': 'image/svg+xml',
  '.woff2': 'font/woff2',
  '.png': 'image/png',
};
async function fixture(page: Page, timeline = decisionTimeline('fault')) {
  const rejected: string[] = [],
    errors: string[] = [];
  const behavior = { refusal: null as null | 'html403' | 'empty404' | 'bad200' | 'private200' };
  const outer = timeline.items[0].record,
    cursor = Buffer.from('decision-page-2').toString('base64url');
  const allowed = new Set([
    '/api/v1/system/alerts',
    '/api/v1/system/scans',
    '/api/v1/system/incident-monitor',
    INCIDENTS,
    `${INCIDENTS}/${outer.incident_id}/events`,
  ]);
  page.on('pageerror', (e) => errors.push(e.message));
  await page.clock.install({ time: new Date(CHECKED) });
  await page.addInitScript(() => sessionStorage.setItem('laicai.mode', '"demo"'));
  await page.route('**/*', async (route) => {
    const request = route.request(),
      url = new URL(request.url());
    // Reject every unknown route. There is no continue, fetch or proxy fallback.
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
    expect(url.searchParams.getAll('scope')).toEqual(['fixture']);
    let body: unknown;
    if (url.pathname === '/api/v1/system/alerts') {
      expect([...url.searchParams.keys()]).toEqual(['scope', 'status', 'limit']);
      const current = {
        ...task(),
        message: 'TEST：原窗口登记历史独立于当前提醒，不代表当前权限或已成交',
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
          body: behavior.refusal === 'html403' ? 'PRIVATE_REFUSAL' : '',
        });
        return;
      }
      body = historyPage([outer], { watermark: timeline.watermark });
      if (behavior.refusal === 'bad200') body = { ...(body as object), history_complete: true };
      if (behavior.refusal === 'private200') {
        body = structuredClone(body);
        const corrupt = body as {
          items: {
            snapshot: { decision_transition: { source_projection: Record<string, unknown> } };
          }[];
        };
        corrupt.items[0].snapshot.decision_transition.source_projection.run_id =
          'PRIVATE_BENCHMARK_UUID';
        corrupt.items[0].snapshot.decision_transition.source_projection.context = {
          pair_id: 'PRIVATE_PAIR',
        };
      }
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
  return { behavior, rejected, errors };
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
async function geometry(page: Page, region: Locator) {
  expect(
    await page.evaluate(
      () => document.documentElement.scrollWidth <= document.documentElement.clientWidth + 1,
    ),
  ).toBe(true);
  expect(
    await region.locator('button,summary,dt,dd,code').evaluateAll((elements) =>
      elements
        .filter((el) => el.getClientRects().length && el.getBoundingClientRect().width)
        .every((el) => {
          const r = el.getBoundingClientRect();
          return (
            r.left >= -1 &&
            r.right <= document.documentElement.clientWidth + 1 &&
            el.scrollWidth <= el.clientWidth + 1
          );
        }),
    ),
  ).toBe(true);
}
async function screenshot(page: Page, anchor: Locator, info: TestInfo, name: string) {
  await anchor.evaluate((el) => {
    const header = document.querySelector('.site-header')?.getBoundingClientRect().height ?? 104;
    window.scrollTo({
      top: window.scrollY + el.getBoundingClientRect().top - header - 14,
      behavior: 'instant',
    });
  });
  await page.screenshot({ path: info.outputPath(name), animations: 'disabled' });
}
for (const width of [1440, 1024, 390, 305])
  test(
    'offline decision lifecycle ' + width + (width === 305 ? ' engineering companion' : ''),
    async ({ page }, info) => {
      await page.setViewportSize({ width, height: width <= 390 ? 844 : 900 });
      const state = await fixture(page),
        history = await openHistory(page),
        record = history.locator('.incident-record').first(),
        core = record.getByLabel('当时决策窗口转换', { exact: true });
      await expect(core).toContainText('登记前缀 P6');
      await expect(core).toContainText('不是当时账户投影 H');
      await expect(core).toContainText('此前采样故障');
      await expect(core).toContainText('原无需下单收据与命令已核对');
      await expect(core).toContainText('当次后继覆盖不足');
      await expect(core).toContainText('知悉不是恢复');
      await expect(core).not.toContainText('原已登记错过 · 历史保留');
      await geometry(page, history);
      await screenshot(page, record, info, 'decision-' + width + '-summary.png');
      const detail = record.locator(':scope > details');
      await detail.locator('summary').click();
      await expect(detail.getByText(DECISION_OWNER, { exact: true })).toBeVisible();
      await expect(detail.getByText('OLD 公开登记 · 原状态')).toBeVisible();
      await expect(detail).toContainText('不声称四源审批重演或交易许可');
      await expect(detail).toContainText('不等于当时账户投影 H');
      await geometry(page, history);
      await screenshot(
        page,
        detail.getByText('可见策略所有者 / 原发布', { exact: true }),
        info,
        'decision-' + width + '-public-evidence.png',
      );
      await detail.locator('summary').click();
      await record.getByRole('button', { name: '查看此记录的变化历史' }).click();
      const events = record.getByRole('list', { name: '此记录已保留的事件' });
      await expect(events.locator('li')).toHaveCount(8);
      await expect(events.getByText('v7 · 人工知悉（不是恢复）')).toBeVisible();
      await geometry(page, history);
      await screenshot(page, events, info, 'decision-' + width + '-timeline.png');
      expect(state.rejected).toEqual([]);
      expect(state.errors).toEqual([]);
    },
  );
test('offline decision keeps exact old sampled fault across fixed pagination', async ({ page }) => {
  const state = await fixture(page, decisionTimeline('fault', 21)),
    history = await openHistory(page);
  await history.getByRole('button', { name: '查看此记录的变化历史' }).click();
  const events = history.getByRole('list', { name: '此记录已保留的事件' });
  await expect(events.locator('li')).toHaveCount(20);
  await history.getByRole('button', { name: '再加载 20 个更早事件' }).click();
  await expect(events.locator('li')).toHaveCount(21);
  await expect(events.getByText('v1 · 来源观测')).toBeVisible();
  expect(state.rejected).toEqual([]);
  expect(state.errors).toEqual([]);
});
for (const refusal of ['html403', 'empty404', 'bad200', 'private200'] as const)
  test('offline decision withdrawal ' + refusal, async ({ page }) => {
    const state = await fixture(page),
      history = await openHistory(page);
    await expect(history.getByLabel('当时决策窗口转换', { exact: true })).toBeVisible();
    state.behavior.refusal = refusal;
    await history.getByRole('button', { name: '刷新异常记录' }).click();
    await expect(history.getByRole('alert')).toBeVisible();
    await expect(history.getByLabel('当时决策窗口转换', { exact: true })).toHaveCount(0);
    for (const value of ['PRIVATE_REFUSAL', 'PRIVATE_BENCHMARK_UUID', 'PRIVATE_PAIR'])
      await expect(history).not.toContainText(value);
    expect(state.rejected).toEqual([]);
    expect(state.errors).toEqual([]);
  });
test('offline derived overdue is not persisted missed or a recoverable fault', async ({ page }) => {
  const state = await fixture(page, decisionTimeline('overdue')),
    history = await openHistory(page),
    core = history.getByLabel('当时决策窗口转换', { exact: true });
  await expect(core).toContainText('自然过截止提醒，不据此虚构已登记 missed');
  await expect(core).not.toContainText('原已登记错过 · 历史保留');
  await expect(core).not.toContainText('原故障');
  await history.getByText('查看当时快照与知悉依据').click();
  await expect(history.getByText('原采样提醒引用')).toBeVisible();
  await expect(history.getByText('原故障引用', { exact: true })).toHaveCount(0);
  expect(state.rejected).toEqual([]);
  expect(state.errors).toEqual([]);
});
test('offline persistent missed stays historical and never becomes filled', async ({ page }) => {
  const state = await fixture(page, decisionTimeline('missed')),
    history = await openHistory(page),
    core = history.getByLabel('当时决策窗口转换', { exact: true });
  await expect(core).toContainText('原已登记错过 · 历史保留');
  await expect(core).toContainText('后续窗口不恢复本条 missed');
  await expect(core).toContainText('非金融因果证明');
  await history.getByText('查看当时快照与知悉依据').click();
  await expect(history.getByText('原 missed 引用')).toBeVisible();
  await expect(history.getByText('原消费类型 / 引用')).toHaveCount(0);
  expect(state.rejected).toEqual([]);
  expect(state.errors).toEqual([]);
});
