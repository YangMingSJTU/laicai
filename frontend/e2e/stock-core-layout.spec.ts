import { OFFLINE_ORIGIN as ORIGIN } from './offline-origin';
import { createHash } from 'node:crypto';
import { readFile, readdir, writeFile } from 'node:fs/promises';
import { expect, test, type Locator, type Page, type TestInfo } from '@playwright/test';
import { categoryFixture } from '../src/market/api.test-support';
import { stockDailyFixture } from '../src/market/stock-daily.test-support';
import { stockDailyRefreshFixture } from '../src/market/stock-daily-refresh.test-support';
import { stockProfileRefreshFixture } from '../src/market/stock-profile-refresh.test-support';
import { stockEmptyOverview, stockProfileFixture } from '../src/market/stock-profile.test-support';
import { ALERT_COVERAGE } from '../src/platform/alerts-api';
import { testAttention } from '../src/platform/alerts.test-support';
import { monitorFixture } from '../src/platform/incident-monitor.test-support';
import { scanFixture } from './scan-fixtures';

const enabled = process.env.LAICAI_STOCK_CORE_LAYOUT_E2E === '1';
test.skip(!enabled, 'Explicit isolated built stock layout opt-in required');
const DIST = new URL('../dist/', import.meta.url);
const CHECKED = '2026-10-20T12:00:00Z';
const STOCK = '/api/v1/instruments/XSHG:600519';
const TARGET =
  '/?page=market&market_experiment_scope=real&market_experiment_instrument=XSHG%3A600519';
const digest = (value: Buffer | string) => createHash('sha256').update(value).digest('hex');

async function fixture(page: Page) {
  // Reuse explicit synthetic public contracts, never ignored actual captures.
  const daily = stockDailyFixture(),
    profile = stockProfileFixture(),
    overview = stockEmptyOverview(),
    dailyRefresh = stockDailyRefreshFixture(),
    profileRefresh = stockProfileRefreshFixture();
  overview.instrument.capabilities.daily_bars = {
    status: 'available',
    reason_code: 'STOCK_DAILY_DISPLAY_VERIFIED',
    reason: '离线合成布局夹具：独立日线仅供展示，不授予研究或模拟许可。',
  };
  Object.assign(profileRefresh, {
    checked_at: CHECKED,
    expires_at: '2026-10-20T12:01:00Z',
    last_attempt_at: '2026-10-20T11:00:00Z',
    last_finished_at: '2026-10-20T11:00:30Z',
    last_success_at: '2026-10-20T11:00:30Z',
    next_attempt_at: '2026-10-20T23:00:30Z',
  });
  const files = await readdir(new URL('assets/', DIST));
  const assets = new Map<string, string>([
    ['/', digest(await readFile(new URL('index.html', DIST)))],
  ]);
  for (const name of files) {
    expect(name).toMatch(/^[A-Za-z0-9_-][A-Za-z0-9._-]*$/);
    assets.set(`/assets/${name}`, digest(await readFile(new URL(`assets/${name}`, DIST))));
  }
  const calls: { path: string; query: string; method: string; status: number }[] = [];
  const rejected: string[] = [],
    errors: string[] = [];
  const state = { denied: false };
  page.on('pageerror', () => errors.push('pageerror'));
  await page.clock.setFixedTime(new Date(CHECKED));
  await page.addInitScript(() => {
    sessionStorage.clear();
    localStorage.clear();
    sessionStorage.setItem('laicai.mode', '"real"');
  });
  await page.routeWebSocket('**/*', (socket) => {
    rejected.push('WEBSOCKET');
    socket.close();
  });
  await page.route('**/*', async (route) => {
    const request = route.request(),
      url = new URL(request.url()),
      pathname = decodeURIComponent(url.pathname);
    if (url.origin !== ORIGIN || request.method() !== 'GET') {
      rejected.push(`${request.method()} ${url.origin}${pathname}`);
      await route.abort('blockedbyclient');
      return;
    }
    if (!pathname.startsWith('/api/')) {
      if (
        !assets.has(pathname) ||
        (pathname === '/' ? url.search !== new URL(TARGET, ORIGIN).search : url.search !== '')
      ) {
        rejected.push(`ASSET ${pathname}${url.search}`);
        await route.abort('blockedbyclient');
        return;
      }
      // Successful HTML, JavaScript and CSS are the actual built preview bytes.
      await route.continue();
      return;
    }
    let body: unknown,
      status = 200;
    if (url.search === '') {
      if (pathname === '/api/v1/market-categories')
        body = categoryFixture([overview.instrument.id]);
      else if (pathname === '/api/v1/instruments')
        body = { items: [overview.instrument], catalog_source: 'configured_candidate' };
      else if (pathname === '/api/v1/watchlist') body = { items: [], total: 0 };
      else if (pathname === `${STOCK}/overview`) body = overview;
      else if (pathname === `${STOCK}/stock-profile`) body = profile;
      else if (pathname === `${STOCK}/stock-profile-refresh`) body = profileRefresh;
      else if (pathname === `${STOCK}/stock-daily`) body = daily;
      else if (pathname === `${STOCK}/stock-daily-refresh`) body = dailyRefresh;
      if (
        state.denied &&
        [STOCK + '/stock-daily', STOCK + '/stock-daily-refresh'].includes(pathname)
      ) {
        status = 403;
        body = { detail: { code: 'STOCK_DAILY_DISPLAY_NOT_APPROVED' } };
      }
    } else if (
      pathname === '/api/v1/system/alerts' &&
      url.search === '?scope=real&status=active&limit=20'
    )
      body = {
        scope: 'real',
        checked_at: CHECKED,
        coverage: [...ALERT_COVERAGE],
        counts: { active: 0, waiting: 0, recovered: 0, closed: 0 },
        attention: testAttention([]),
        filtered_count: 0,
        items: [],
        next_cursor: null,
      };
    else if (pathname === '/api/v1/system/scans' && url.search === '?scope=real')
      body = scanFixture('real', CHECKED);
    else if (pathname === '/api/v1/system/incident-monitor' && url.search === '?scope=real')
      body = monitorFixture('real', CHECKED, 'disabled');
    if (body === undefined) {
      rejected.push(`API ${pathname}${url.search}`);
      await route.abort('blockedbyclient');
      return;
    }
    calls.push({ path: pathname, query: url.search, method: 'GET', status });
    await route.fulfill({
      status,
      contentType: 'application/json',
      headers: { 'Cache-Control': 'no-store' },
      body: JSON.stringify(body),
    });
  });
  return { calls, rejected, errors, state, assets, daily, profile };
}

async function geometry(page: Page) {
  return page.locator('.stock-market').evaluate((root) => {
    const width = document.documentElement.clientWidth;
    const bad = [root, ...root.querySelectorAll('*')].flatMap((node) => {
      const element = node as HTMLElement;
      if (!element.getClientRects().length || getComputedStyle(element).visibility === 'hidden')
        return [];
      const rect = element.getBoundingClientRect();
      return rect.left < -1 ||
        rect.right > width + 1 ||
        (element.clientWidth > 0 && element.scrollWidth > element.clientWidth + 1)
        ? [{ tag: element.tagName, class: element.className, left: rect.left, right: rect.right }]
        : [];
    });
    return { width, scrollWidth: document.documentElement.scrollWidth, bad };
  });
}
async function canvasReading(canvas: Locator) {
  return canvas.evaluate((element) => {
    const image = element as HTMLCanvasElement,
      rect = image.getBoundingClientRect(),
      header = document.querySelector('.site-header')!.getBoundingClientRect(),
      pixels = image.getContext('2d')!.getImageData(0, 0, image.width, image.height).data;
    let opaque = 0,
      blue = 0;
    for (let i = 0; i < pixels.length; i += 4) {
      if (pixels[i + 3] > 0) opaque++;
      if (
        pixels[i + 3] > 100 &&
        pixels[i + 2] > 150 &&
        pixels[i + 2] > pixels[i] + 60 &&
        pixels[i + 1] < 180
      )
        blue++;
    }
    return {
      left: rect.left,
      right: rect.right,
      top: rect.top,
      bottom: rect.bottom,
      width: rect.width,
      height: rect.height,
      header_bottom: header.bottom,
      viewport_height: document.documentElement.clientHeight,
      pixel_width: image.width,
      pixel_height: image.height,
      opaque_pixels: opaque,
      blue_pixels: blue,
    };
  });
}
async function save(info: TestInfo, name: string, value: unknown) {
  await writeFile(info.outputPath(name), JSON.stringify(value, null, 2) + '\n', { flag: 'wx' });
  await info.attach(name, { path: info.outputPath(name), contentType: 'application/json' });
}
function closed(value: Awaited<ReturnType<typeof fixture>>) {
  expect(value.rejected).toEqual([]);
  expect(value.errors).toEqual([]);
  expect(value.calls.every((call) => call.method === 'GET')).toBe(true);
  expect(
    value.calls.some((call) =>
      /\/(?:bars|observations|accounts|predictions|market-strategies)(?:\/|$)/.test(call.path),
    ),
  ).toBe(false);
}

async function coreMetric(page: Page, core: Locator, label: string, value: RegExp) {
  const metric = core.locator('dl.stock-core-metrics > div').filter({
    has: page.locator('dt').filter({ hasText: new RegExp(`^${label}$`) }),
  });
  await expect(metric).toHaveCount(1);
  await expect(metric.locator('dd')).toHaveText(value);
}

test('core chart actual canvas fits the desktop first viewport and details remain same-page', async ({
  page,
  browser,
}, info) => {
  const setup = await fixture(page),
    started = new Date().toISOString();
  try {
    await page.goto(TARGET, { waitUntil: 'networkidle' });
    const core = page.getByRole('region', { name: '当前股票', exact: true });
    const chart = page.getByRole('region', { name: '股票日线走势', exact: true });
    const picture = chart.getByRole('img', { name: /^独立展示快照日线收盘价走势图/ });
    await expect(core.getByText('1,330', { exact: true })).toBeVisible();
    await coreMetric(page, core, '市盈率 PE TTM', /^20\.34\s*倍$/);
    await coreMetric(page, core, '市净率 PB MRQ', /^6\.59\s*倍$/);
    await coreMetric(page, core, '所列最近每股分红', /^28\.02423\s*元 · 税前$/);
    await coreMetric(page, core, 'TTM 股息率', /^待核验$/);
    await expect(core).toContainText('资料日期 2026-10-19');
    await expect(core).toContainText('2026-06-26 除息');
    await expect(core).toContainText('2026-10-20 独立日线收盘');
    await expect(core).toContainText('较来源昨收 · 非收益');
    await expect(picture.locator('canvas')).toHaveCount(1);
    await expect
      .poll(async () => (await canvasReading(picture.locator('canvas'))).blue_pixels)
      .toBeGreaterThan(30);
    await page.evaluate(() => window.scrollTo(0, 0));
    await expect.poll(() => page.evaluate(() => window.scrollY)).toBe(0);
    const first = await canvasReading(picture.locator('canvas'));
    const layout = await geometry(page);
    const coreViewport = await core.evaluate((root) => {
      const header = document.querySelector('.site-header')!.getBoundingClientRect();
      return [...root.querySelectorAll('.stock-primary-price, dl.stock-core-metrics > div')].map(
        (element) => {
          const rect = element.getBoundingClientRect();
          const hit = document.elementFromPoint(
            rect.left + rect.width / 2,
            rect.top + rect.height / 2,
          );
          return {
            label: element.matches('.stock-primary-price')
              ? '独立日线报价与口径'
              : element.querySelector('dt')!.textContent,
            left: rect.left,
            right: rect.right,
            top: rect.top,
            bottom: rect.bottom,
            width: rect.width,
            height: rect.height,
            header_bottom: header.bottom,
            viewport_height: document.documentElement.clientHeight,
            client_width: document.documentElement.clientWidth,
            uncovered: hit !== null && (element === hit || element.contains(hit)),
          };
        },
      );
    });
    await save(info, 'first-viewport-geometry.json', {
      viewport: page.viewportSize(),
      canvas: first,
      core: coreViewport,
      layout,
    });
    await page.screenshot({ path: info.outputPath('summary.png'), animations: 'disabled' });
    expect(first.width).toBeGreaterThanOrEqual(page.viewportSize()!.width >= 1280 ? 480 : 160);
    expect(first.height).toBeGreaterThanOrEqual(240);
    expect(first.opaque_pixels).toBeGreaterThan(1000);
    expect(first.blue_pixels).toBeGreaterThan(30);
    expect(layout.scrollWidth).toBeLessThanOrEqual(layout.width + 1);
    expect(layout.bad).toEqual([]);
    if (page.viewportSize()!.width >= 1280) {
      expect(
        first.top,
        'Actual plot, not just its heading, starts below the fixed header',
      ).toBeGreaterThanOrEqual(first.header_bottom);
      expect(
        first.bottom,
        'The complete actual plot must fit within the wide 900px-high default viewport',
      ).toBeLessThanOrEqual(first.viewport_height);
      expect(coreViewport).toHaveLength(5);
      for (const metric of coreViewport) {
        expect(metric.width, `${metric.label} has actual width`).toBeGreaterThan(0);
        expect(metric.height, `${metric.label} has actual height`).toBeGreaterThan(0);
        expect(metric.left, `${metric.label} stays inside the viewport`).toBeGreaterThanOrEqual(0);
        expect(metric.right, `${metric.label} stays inside the viewport`).toBeLessThanOrEqual(
          metric.client_width,
        );
        expect(metric.top, `${metric.label} stays below the fixed header`).toBeGreaterThanOrEqual(
          metric.header_bottom,
        );
        expect(
          metric.bottom,
          `${metric.label} is fully within the first viewport`,
        ).toBeLessThanOrEqual(metric.viewport_height);
        expect(metric.uncovered, `${metric.label} is not obscured by another layer`).toBe(true);
      }
    }
    const metrics = chart.locator('.stock-daily-metrics');
    await expect(metrics.locator(':scope > div')).toHaveCount(4);
    const flow = await metrics.evaluate((element) => ({
      metrics_top: element.getBoundingClientRect().top,
      plot_bottom: element.closest('section')!.querySelector('canvas')!.getBoundingClientRect()
        .bottom,
    }));
    expect(
      flow.metrics_top,
      'Four trading details remain visible in normal flow after the plot',
    ).toBeGreaterThanOrEqual(flow.plot_bottom);
    const amount = metrics
      .locator(':scope > div')
      .filter({ has: page.locator('dt').filter({ hasText: /^成交额$/ }) });
    await expect(amount.locator('dd')).toContainText('5,200,000,000.12');
    const amountLines = await amount.locator('dd').evaluate((element) => {
      const text = [...element.childNodes].find(
        (node) =>
          node.nodeType === Node.TEXT_NODE && node.textContent?.includes('5,200,000,000.12'),
      )!;
      const range = document.createRange();
      range.selectNodeContents(text);
      return [...range.getClientRects()].map((rect) => ({ left: rect.left, right: rect.right }));
    });
    expect(amountLines).toHaveLength(1);
    expect(amountLines[0].left).toBeGreaterThanOrEqual(0);
    expect(amountLines[0].right).toBeLessThanOrEqual(layout.width);
    for (const name of ['1 月', '6 月', '1 年', '3 月']) {
      await chart.getByRole('button', { name, exact: true }).click();
      await expect(chart.getByRole('button', { name, exact: true })).toHaveAttribute(
        'aria-pressed',
        'true',
      );
      await expect
        .poll(async () => (await canvasReading(picture.locator('canvas'))).blue_pixels)
        .toBeGreaterThan(30);
    }
    await chart.getByText('展开日线来源、时点与完整指纹', { exact: true }).click();
    const evidence = chart.locator('.stock-daily-evidence');
    await expect(evidence.getByText(setup.daily.snapshot.id, { exact: true })).toBeVisible();
    await expect(evidence.getByText(setup.daily.receipt.id, { exact: true })).toBeVisible();
    await expect(chart).toContainText(
      '独立日线仅供本地盘后展示，不授予研究、预测、模拟或交易许可。',
    );
    const distributions = page.getByRole('region', { name: '分红记录', exact: true });
    await distributions.getByText('展开分红日期、税务与覆盖说明', { exact: true }).click();
    await expect(distributions).toContainText('实施与支付状态未核验');
    await expect(distributions).not.toContainText('已实施');
    expect(new URL(page.url()).pathname).toBe('/');
    await expect(page.getByRole('dialog')).toHaveCount(0);
    const expanded = await geometry(page);
    expect(expanded.bad).toEqual([]);
    expect(expanded.scrollWidth).toBeLessThanOrEqual(expanded.width + 1);
    await chart.evaluate((element) =>
      element.scrollIntoView({ block: 'start', behavior: 'instant' }),
    );
    // Section highlighting is measured in requestAnimationFrame. Capture the
    // settled reading state rather than the previous section's transient mark.
    await expect(
      page.getByRole('navigation', { name: '股票本页内容', exact: true }).getByRole('link', {
        name: '日线走势',
        exact: true,
      }),
    ).toHaveAttribute('aria-current', 'location');
    await page.screenshot({ path: info.outputPath('details.png'), animations: 'disabled' });
    for (const endpoint of [
      'stock-daily',
      'stock-daily-refresh',
      'stock-profile',
      'stock-profile-refresh',
    ])
      expect(setup.calls.filter((call) => call.path === `${STOCK}/${endpoint}`)).toHaveLength(1);
    await save(info, 'stock-core-layout-proof.json', {
      contract: 'stock-core-layout-offline/v1',
      project: info.project.name,
      browser_version: browser.version(),
      started_at: started,
      finished_at: new Date().toISOString(),
      fixture: 'synthetic-stock-profile-v2-plus-independent-daily',
      viewport: page.viewportSize(),
      first_canvas: first,
      first_core: coreViewport,
      layout,
      expanded,
      flow,
      amount_lines: amountLines,
      daily_gets: 1,
      calls: setup.calls,
      assets: Object.fromEntries(setup.assets),
      rejected: setup.rejected,
      page_errors: setup.errors,
    });
  } finally {
    closed(setup);
  }
});

test('daily withdrawal removes the chart without substituting profile prices or granting research', async ({
  page,
}) => {
  const setup = await fixture(page);
  try {
    await page.goto(TARGET, { waitUntil: 'networkidle' });
    const chart = page.getByRole('region', { name: '股票日线走势', exact: true });
    await expect(chart.locator('canvas')).toHaveCount(1);
    setup.state.denied = true;
    await chart.getByRole('button', { name: '重新读取股票日线', exact: true }).click();
    await expect(chart.locator('canvas')).toHaveCount(0);
    await expect(chart).toContainText('日线展示能力已撤回，已撤下旧日线；资料展示独立。');
    const core = page.getByRole('region', { name: '当前股票', exact: true });
    await coreMetric(page, core, '市盈率 PE TTM', /^20\.34\s*倍$/);
    await expect(core).toContainText('2026-10-19 盘后收盘');
    await expect(core).toContainText('原资料报价，不作为历史曲线');
    expect(
      setup.calls.some((call) => call.path === STOCK + '/stock-daily' && call.status === 403),
    ).toBe(true);
  } finally {
    closed(setup);
  }
});
