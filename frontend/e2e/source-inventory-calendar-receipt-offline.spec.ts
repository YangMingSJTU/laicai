import { readFile } from 'node:fs/promises';
import { extname, resolve, sep } from 'node:path';
import { fileURLToPath } from 'node:url';
import { JSDOM } from 'jsdom';
import { expect, test, type Locator, type Page } from '@playwright/test';

const ROOT = fileURLToPath(new URL('../../', import.meta.url));
const ORIGIN = 'https://laicai.invalid';
const selected = process.env.LAICAI_SOURCE_CALENDAR_UI_DIST;
if (
  selected !== undefined &&
  (!selected ||
    ![
      'source-inventory-calendar-ui-red-dist-20261026',
      'source-inventory-calendar-ui-green-dist-20261026',
      'source-inventory-calendar-ui-root-red-dist-20261026',
      'source-inventory-calendar-ui-root-green-dist-20261026',
    ].some((name) => resolve(selected) === resolve(ROOT, '.local', name)))
)
  throw new Error('Exact owned offline build required');
const DIST = selected === undefined ? null : resolve(selected);
test.skip(DIST === null, 'Requires an explicit owned source-calendar presentation build');
const MIME: Record<string, string> = {
  '.html': 'text/html',
  '.js': 'text/javascript',
  '.css': 'text/css',
  '.svg': 'image/svg+xml',
  '.woff2': 'font/woff2',
  '.png': 'image/png',
};

// These wire-fixture modules share the application's one-time DOM marker read.
// Bootstrap their Node import with a real local DOM; browser documents stay native.
const fixtureDom = new JSDOM('<!doctype html><html><head></head><body></body></html>', {
  url: ORIGIN,
});
const priorDocument = Object.getOwnPropertyDescriptor(globalThis, 'document');
Object.defineProperty(globalThis, 'document', {
  configurable: true,
  value: fixtureDom.window.document,
});
const { createReadinessTestService, READINESS_INSTRUMENT } =
  await import('../src/execution/readiness.test-support');
const { sourceInventoryFixture, withCalendarCollectionReceipt } =
  await import('../src/execution/source-inventory.test-support');
if (priorDocument) Object.defineProperty(globalThis, 'document', priorDocument);
else Reflect.deleteProperty(globalThis, 'document');
fixtureDom.window.close();

async function connect(page: Page) {
  if (DIST === null) throw new Error('Exact owned offline build required');
  const service = createReadinessTestService();
  const value = withCalendarCollectionReceipt(sourceInventoryFixture(READINESS_INSTRUMENT));
  service.state.inventories.set(READINESS_INSTRUMENT.id, value);
  const rejected: string[] = [],
    errors: string[] = [];
  page.on('pageerror', (error) => errors.push(error.message));
  await page.route('**/*', async (route) => {
    const request = route.request(),
      url = new URL(request.url());
    if (url.origin !== ORIGIN || request.method() !== 'GET') {
      rejected.push(request.method() + ' ' + url.origin + url.pathname);
      await route.abort('blockedbyclient');
      return;
    }
    if (!url.pathname.startsWith('/api/')) {
      const relative = url.pathname === '/' ? 'index.html' : url.pathname.slice(1),
        filename = resolve(DIST, relative);
      if (
        !(relative === 'index.html' || /^assets\/[A-Za-z0-9._-]+$/.test(relative)) ||
        !filename.startsWith(DIST + sep) ||
        !MIME[extname(filename)]
      ) {
        rejected.push(url.pathname);
        await route.abort('blockedbyclient');
        return;
      }
      await route.fulfill({
        status: 200,
        contentType: MIME[extname(filename)],
        body: await readFile(filename),
      });
      return;
    }
    if (
      url.pathname.startsWith('/api/v1/system/') ||
      url.pathname === '/api/v1/simulations/accounts'
    ) {
      expect([
        '/api/v1/system/alerts',
        '/api/v1/system/scans',
        '/api/v1/system/incident-monitor',
        '/api/v1/simulations/accounts',
      ]).toContain(url.pathname);
      await route.fulfill({
        status: 503,
        contentType: 'application/json',
        body: '{"code":"OFFLINE_UNRELATED_PANEL"}',
      });
      return;
    }
    expect([
      '/api/v1/instruments',
      '/api/v1/simulations/readiness',
      '/api/v1/simulations/sources',
    ]).toContain(url.pathname);
    const response = await service.fetch(request.url(), { method: 'GET' });
    await route.fulfill({
      status: response.status,
      headers: Object.fromEntries(response.headers),
      body: Buffer.from(await response.arrayBuffer()),
    });
  });
  await page.goto('/?page=simulation');
  const panel = page.getByRole('region', { name: '已存来源与模拟缺项', exact: true });
  await expect(panel).toContainText('日线行情 183 条 · 交易日历 242 条');
  return { service, value, panel, rejected, errors };
}
async function hit(page: Page, locator: Locator) {
  await expect(locator).toBeVisible();
  await locator.evaluate((element) => {
    const header = document.querySelector('.site-header')?.getBoundingClientRect().bottom ?? 0;
    window.scrollTo({
      top: window.scrollY + element.getBoundingClientRect().top - header - 16,
      behavior: 'instant',
    });
  });
  const observation = await locator.evaluate((element) => {
    const r = element.getBoundingClientRect(),
      target = document.elementFromPoint((r.left + r.right) / 2, (r.top + r.bottom) / 2);
    return {
      height: r.height,
      width: r.width,
      hit: target === element || element.contains(target),
    };
  });
  expect(observation.height).toBeGreaterThanOrEqual(44);
  expect(observation.hit).toBe(true);
}
for (const width of [1440, 1024, 390, 320])
  test(`paired calendar receipt and refresh44px at client${width}`, async ({ page }, info) => {
    const height = width <= 390 ? 844 : 900;
    await page.setViewportSize({ width, height });
    const { service, value, panel, rejected, errors } = await connect(page);
    const before = await page.evaluate(() => ({
      inner: innerWidth,
      client: document.documentElement.clientWidth,
    }));
    if (before.client !== width) {
      expect(before.inner).toBe(width);
      const delta = before.inner - before.client;
      expect(delta).toBeGreaterThan(0);
      await page.setViewportSize({ width: width + delta, height });
    }
    expect(await page.evaluate(() => document.documentElement.clientWidth)).toBe(width);
    const refresh = panel.getByRole('button', { name: '刷新来源库存', exact: true });
    await hit(page, refresh);
    const count = () =>
      service.calls.filter((call) => call.path === '/api/v1/simulations/sources').length;
    expect(count()).toBe(1);
    await refresh.click();
    await expect.poll(count).toBe(2);
    const afterRefresh = count(),
      outer = panel.getByText('展开来源库存明细', { exact: true });
    await hit(page, outer);
    await outer.click();
    const calendar = panel.getByRole('region', { name: '已存交易日历', exact: true });
    await expect(calendar).toContainText('已配对 SDK 采集收据');
    await expect(calendar).toContainText('SDK 实际收取时间');
    const summary = calendar.getByText('展开日历采集收据', { exact: true });
    await hit(page, summary);
    await summary.click();
    await expect(
      calendar.getByText(value.items[1].collection_receipt!.registered_at, { exact: true }),
    ).toBeVisible();
    await expect(calendar).toContainText('数据库登记时点不是提交完成时点');
    expect(count()).toBe(afterRefresh);
    expect(
      await page.evaluate(
        () => document.documentElement.scrollWidth <= document.documentElement.clientWidth,
      ),
    ).toBe(true);
    await page.screenshot({ path: info.outputPath(`calendar-${width}.png`), fullPage: true });
    expect(rejected).toEqual([]);
    expect(errors).toEqual([]);
  });
