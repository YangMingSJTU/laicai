import { openAdvancedTools } from './advanced-tools';
import { createHash } from 'node:crypto';
import { readFile, readdir, writeFile } from 'node:fs/promises';
import { expect, test, type Page, type TestInfo } from '@playwright/test';
import { categoryFixture } from '../src/market/api.test-support';
import { stockDailyFixture } from '../src/market/stock-daily.test-support';
import { stockDailyRefreshFixture } from '../src/market/stock-daily-refresh.test-support';
import { stockProfileRefreshFixture } from '../src/market/stock-profile-refresh.test-support';
import { stockEmptyOverview, stockProfileFixture } from '../src/market/stock-profile.test-support';
import { TEMPLATE_FIXTURES } from '../src/strategies/strategy.test-support';
import { overviewFixture } from '../src/strategies/overview.test-support';
import { ALERT_COVERAGE } from '../src/platform/alerts-api';
import { testAttention } from '../src/platform/alerts.test-support';
import { monitorFixture } from '../src/platform/incident-monitor.test-support';
import { scanFixture } from './scan-fixtures';

test.skip(
  process.env.LAICAI_STOCK_NAVIGATION_VISIBILITY_E2E !== '1',
  'Explicit closed-fixture stock navigation opt-in required',
);
test.use({ serviceWorkers: 'block' });
const ORIGIN = 'http://127.0.0.1:4174',
  DIST = new URL('../dist/', import.meta.url);
const ID = 'XSHG:600519',
  STOCK = `/api/v1/instruments/${ID}`,
  CHECKED = '2026-10-20T12:00:00Z';
const TARGET =
  '/?page=market&market_experiment_scope=real&market_experiment_instrument=XSHG%3A600519';
const digest = (value: Buffer | string) => createHash('sha256').update(value).digest('hex');
const BUSINESS = ['stock-daily', 'stock-daily-refresh', 'stock-profile', 'stock-profile-refresh'];
function exact(url: URL, expected: Record<string, string>) {
  return (
    [...url.searchParams].length === Object.keys(expected).length &&
    Object.entries(expected).every(
      ([key, value]) =>
        url.searchParams.getAll(key).length === 1 && url.searchParams.get(key) === value,
    )
  );
}
async function fixture(page: Page, { headerFailure = false } = {}) {
  const daily = stockDailyFixture(),
    profile = stockProfileFixture(),
    overview = stockEmptyOverview(),
    dailyRefresh = stockDailyRefreshFixture(),
    profileRefresh = stockProfileRefreshFixture();
  overview.instrument.capabilities.daily_bars = {
    status: 'available',
    reason_code: 'STOCK_DAILY_DISPLAY_VERIFIED',
    reason: '闭合合成展示DTO，不是来源、研究或模拟许可。',
  };
  Object.assign(profileRefresh, {
    checked_at: CHECKED,
    expires_at: '2026-10-20T12:01:00Z',
    last_attempt_at: '2026-10-20T11:00:00Z',
    last_finished_at: '2026-10-20T11:00:30Z',
    last_success_at: '2026-10-20T11:00:30Z',
    next_attempt_at: '2026-10-20T23:00:30Z',
  });
  const assets = new Map<string, string>([
    ['/', digest(await readFile(new URL('index.html', DIST)))],
  ]);
  for (const name of await readdir(new URL('assets/', DIST))) {
    expect(name).toMatch(/^[A-Za-z0-9_-][A-Za-z0-9._-]*$/);
    assets.set(`/assets/${name}`, digest(await readFile(new URL(`assets/${name}`, DIST))));
  }
  const calls: {
    path: string;
    query: string;
    status: number;
    method: string;
    planned_body_sha256: string;
  }[] = [];
  const received: {
    path: string;
    query: string;
    status: number;
    headers: Record<string, string>;
    body_sha256: string | null;
    capture: 'pending' | 'hashed' | 'non_success_headers_only' | 'read_failed';
  }[] = [];
  const downloads: { path: string; sha256: string; size: number }[] = [],
    rejected: string[] = [],
    errors: string[] = [],
    pending: Promise<void>[] = [];
  page.on('pageerror', () => errors.push('pageerror'));
  page.on('response', (response) => {
    const url = new URL(response.url());
    if (url.origin !== ORIGIN) return;
    if (assets.has(url.pathname))
      pending.push(
        (async () => {
          try {
            expect(response.status()).toBe(200);
            const bytes = await response.body();
            expect(digest(bytes)).toBe(assets.get(url.pathname));
            downloads.push({ path: url.pathname, sha256: digest(bytes), size: bytes.length });
          } catch {
            errors.push(`asset:${url.pathname}`);
          }
        })(),
      );
    else if (url.pathname.startsWith('/api/')) {
      const item: (typeof received)[number] = {
        path: decodeURIComponent(url.pathname),
        query: url.search,
        status: response.status(),
        headers: response.headers(),
        body_sha256: null,
        capture: 'pending',
      };
      received.push(item);
      if (!response.ok()) {
        item.capture = 'non_success_headers_only';
        return;
      }
      pending.push(
        (async () => {
          try {
            expect(response.status()).toBe(200);
            item.body_sha256 = digest(await response.body());
            item.capture = 'hashed';
          } catch {
            item.capture = 'read_failed';
            errors.push(`api:${url.pathname}`);
          }
        })(),
      );
    }
  });
  // Playwright Clock also replaces performance. These document-entry tests
  // instead fix only Date(), zero-argument new Date() and Date.now().
  await page.addInitScript(
    ({ checked }) => {
      const NativeDate = Date,
        fixed = NativeDate.parse(checked),
        now = () => fixed;
      const FixtureDate = new Proxy(NativeDate, {
        construct(target, values, newTarget) {
          return Reflect.construct(target, values.length ? values : [fixed], newTarget);
        },
        apply() {
          return new NativeDate(fixed).toString();
        },
        get(target, property, receiver) {
          return property === 'now' ? now : Reflect.get(target, property, receiver);
        },
      });
      Object.defineProperty(window, 'Date', {
        configurable: true,
        writable: true,
        value: FixtureDate,
      });
    },
    { checked: CHECKED },
  );
  await page.addInitScript(() => {
    sessionStorage.clear();
    localStorage.clear();
    sessionStorage.setItem('laicai.mode', '"real"');
    Object.defineProperty(window, '__stockNavDocument', { value: crypto.randomUUID() });
  });
  await page.routeWebSocket('**/*', (socket) => {
    rejected.push('WEBSOCKET');
    socket.close();
  });
  await page.route('**/*', async (route) => {
    const request = route.request(),
      url = new URL(request.url()),
      path = decodeURIComponent(url.pathname);
    const reject = async () => {
      rejected.push(`${request.method()} ${url.origin}${path}${url.search}`);
      await route.abort('blockedbyclient');
    };
    if (url.origin !== ORIGIN || request.method() !== 'GET') return reject();
    if (!path.startsWith('/api/')) {
      if (
        !assets.has(path) ||
        (path === '/' ? url.search !== new URL(TARGET, ORIGIN).search : url.search !== '')
      )
        return reject();
      await route.continue();
      return;
    }
    let body: unknown,
      status = 200;
    if (exact(url, {})) {
      if (path === '/api/v1/instruments')
        body = { items: [overview.instrument], catalog_source: 'configured_candidate' };
      else if (path === '/api/v1/market-categories') body = categoryFixture([ID]);
      else if (path === '/api/v1/watchlist') body = { items: [], total: 0 };
      else if (path === `${STOCK}/overview`) body = overview;
      else if (path === `${STOCK}/stock-daily`) body = daily;
      else if (path === `${STOCK}/stock-daily-refresh`) body = dailyRefresh;
      else if (path === `${STOCK}/stock-profile`) body = profile;
      else if (path === `${STOCK}/stock-profile-refresh`) body = profileRefresh;
      else if (path === '/api/v1/strategies/templates') body = { items: TEMPLATE_FIXTURES };
      else if (path === '/api/v1/strategies/drafts') body = { items: [] };
    } else if (
      path === '/api/v1/system/alerts' &&
      exact(url, { scope: 'real', status: 'active', limit: '20' })
    ) {
      status = headerFailure ? 503 : 200;
      body = headerFailure
        ? { detail: { code: 'ALERTS_UNAVAILABLE' } }
        : {
            scope: 'real',
            checked_at: CHECKED,
            coverage: [...ALERT_COVERAGE],
            counts: { active: 0, waiting: 0, recovered: 0, closed: 0 },
            attention: testAttention([]),
            filtered_count: 0,
            items: [],
            next_cursor: null,
          };
    } else if (path === '/api/v1/system/scans' && exact(url, { scope: 'real' })) {
      status = headerFailure ? 503 : 200;
      body = headerFailure
        ? { detail: { code: 'SCANS_UNAVAILABLE' } }
        : scanFixture('real', CHECKED);
    } else if (path === '/api/v1/system/incident-monitor' && exact(url, { scope: 'real' }))
      body = monitorFixture('real', CHECKED, 'disabled');
    else if (
      path === '/api/v1/strategies/overview' &&
      exact(url, { scope: 'real', include_archived: 'false', sort: 'published' })
    )
      body = { ...overviewFixture(0), checked_at: CHECKED, expires_at: '2026-10-20T12:01:00Z' };
    if (body === undefined) return reject();
    const json = JSON.stringify(body);
    calls.push({
      path,
      query: url.search,
      method: request.method(),
      status,
      planned_body_sha256: digest(json),
    });
    await route.fulfill({
      status,
      contentType: 'application/json',
      headers: { 'Cache-Control': 'no-store' },
      body: json,
    });
  });
  return { assets, calls, received, downloads, rejected, errors, pending };
}
type Fixture = Awaited<ReturnType<typeof fixture>>;
const chart = (page: Page) => page.getByRole('region', { name: '股票日线走势', exact: true });
const nav = (page: Page) => page.getByRole('navigation', { name: '股票本页内容', exact: true });
const canvas = (page: Page) =>
  chart(page)
    .getByRole('img', { name: /^独立展示快照日线收盘价走势图/ })
    .locator('canvas');
const counts = (setup: Fixture) =>
  Object.fromEntries(
    BUSINESS.map((name) => [
      name,
      setup.calls.filter((call) => call.path === `${STOCK}/${name}`).length,
    ]),
  );
async function frame(page: Page) {
  await page.evaluate(
    () =>
      new Promise<void>((resolve) =>
        requestAnimationFrame(() => requestAnimationFrame(() => resolve())),
      ),
  );
}
async function painted(page: Page) {
  await expect(canvas(page)).toHaveCount(1);
  await expect
    .poll(() =>
      canvas(page).evaluate((element) => {
        const image = element as HTMLCanvasElement,
          bytes = image.getContext('2d')!.getImageData(0, 0, image.width, image.height).data;
        let blue = 0;
        for (let i = 0; i < bytes.length; i += 4)
          if (
            bytes[i + 3] > 100 &&
            bytes[i + 2] > 150 &&
            bytes[i + 2] > bytes[i] + 60 &&
            bytes[i + 1] < 180
          )
            blue++;
        return blue;
      }),
    )
    .toBeGreaterThan(30);
  await expect(nav(page).getByRole('link')).toHaveCount(5);
}
async function readingGeometry(page: Page) {
  const navigation = await nav(page).evaluate((element) => {
    const box = (node: Element) => {
      const r = node.getBoundingClientRect();
      return {
        top: r.top,
        bottom: r.bottom,
        left: r.left,
        right: r.right,
        width: r.width,
        height: r.height,
      };
    };
    return {
      y: scrollY,
      client_width: document.documentElement.clientWidth,
      client_height: document.documentElement.clientHeight,
      scroll_width: document.documentElement.scrollWidth,
      header: box(document.querySelector('.site-header')!),
      nav: box(element),
      header_buttons: [...document.querySelectorAll('.header-inner button')]
        .filter((button) => {
          const rect = button.getBoundingClientRect(),
            style = getComputedStyle(button);
          return (
            rect.width > 0 &&
            rect.height > 0 &&
            style.visibility !== 'hidden' &&
            style.display !== 'none'
          );
        })
        .map((button) => {
          const rect = button.getBoundingClientRect(),
            walker = document.createTreeWalker(button, NodeFilter.SHOW_TEXT),
            textRects = [];
          let node: Node | null;
          while ((node = walker.nextNode())) {
            if (!node.textContent?.trim()) continue;
            const text = document.createRange(),
              content = node.textContent;
            text.selectNodeContents(node);
            textRects.push(
              ...[...text.getClientRects()].map((r) => ({
                text: content,
                top: r.top,
                bottom: r.bottom,
                left: r.left,
                right: r.right,
                width: r.width,
                height: r.height,
              })),
            );
          }
          return {
            aria_label: button.getAttribute('aria-label'),
            text: button.textContent,
            rect: box(button),
            text_rects: textRects,
            hits: [rect.left + 3, rect.left + rect.width / 2, rect.right - 3].map((x) => {
              const hit = document.elementFromPoint(x, rect.top + rect.height / 2);
              return hit !== null && (hit === button || button.contains(hit));
            }),
          };
        }),
      links: [...element.querySelectorAll('a')].map((link) => {
        const rect = link.getBoundingClientRect(),
          text = document.createRange();
        text.selectNodeContents(link);
        return {
          href: link.getAttribute('href'),
          text: link.textContent,
          rect: box(link),
          current: link.getAttribute('aria-current'),
          text_rects: [...text.getClientRects()].map((r) => ({
            top: r.top,
            bottom: r.bottom,
            left: r.left,
            right: r.right,
            width: r.width,
            height: r.height,
          })),
          hits: [rect.left + 3, rect.left + rect.width / 2, rect.right - 3].map((x) => {
            const hit = document.elementFromPoint(x, rect.top + rect.height / 2);
            return hit !== null && (hit === link || link.contains(hit));
          }),
        };
      }),
    };
  });
  const picture = await canvas(page).evaluate((element) => {
    const image = element as HTMLCanvasElement,
      rect = image.getBoundingClientRect(),
      pixels = image.getContext('2d')!.getImageData(0, 0, image.width, image.height).data;
    let blue = 0,
      opaque = 0;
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
      top: rect.top,
      bottom: rect.bottom,
      left: rect.left,
      right: rect.right,
      width: rect.width,
      height: rect.height,
      blue,
      opaque,
    };
  });
  const amount = await chart(page)
    .locator('.stock-daily-metrics > div')
    .filter({ has: page.locator('dt').filter({ hasText: /^成交额$/ }) })
    .locator('dd')
    .evaluate((element) => {
      const text = [...element.childNodes].find(
        (node) =>
          node.nodeType === Node.TEXT_NODE && node.textContent?.includes('5,200,000,000.12'),
      );
      const range = document.createRange();
      if (text) range.selectNodeContents(text);
      return {
        text: text?.textContent?.trim(),
        lines: text
          ? [...range.getClientRects()].map((r) => ({
              left: r.left,
              right: r.right,
              width: r.width,
            }))
          : [],
        full_text: element.textContent,
      };
    });
  return { ...navigation, canvas: picture, amount };
}
type Geometry = Awaited<ReturnType<typeof readingGeometry>>;
function assertReading(value: Geometry) {
  expect(value.links).toHaveLength(5);
  expect(value.scroll_width).toBeLessThanOrEqual(value.client_width + 1);
  for (const link of value.links) {
    expect(link.rect.top, `${link.text} starts below fixed header`).toBeGreaterThanOrEqual(
      value.header.bottom,
    );
    expect(link.rect.bottom, `${link.text} fully visible`).toBeLessThanOrEqual(value.client_height);
    expect(link.rect.left).toBeGreaterThanOrEqual(0);
    expect(link.rect.right).toBeLessThanOrEqual(value.client_width);
    expect(link.rect.height).toBeGreaterThanOrEqual(44);
    expect(link.rect.width).toBeGreaterThanOrEqual(44);
    expect(link.hits, `${link.text} actual left/centre/right hits`).toEqual([true, true, true]);
    expect(link.text_rects.length, `${link.text} drawn text`).toBeGreaterThan(0);
    for (const text of link.text_rects) {
      expect(text.width).toBeGreaterThan(0);
      expect(text.height).toBeGreaterThan(0);
      expect(text.top).toBeGreaterThanOrEqual(value.header.bottom);
      expect(text.bottom).toBeLessThanOrEqual(value.client_height);
      expect(text.top).toBeGreaterThanOrEqual(link.rect.top);
      expect(text.bottom).toBeLessThanOrEqual(link.rect.bottom);
      expect(text.left).toBeGreaterThanOrEqual(link.rect.left);
      expect(text.right).toBeLessThanOrEqual(link.rect.right);
    }
  }
  expect(value.canvas.height).toBeCloseTo(302, 1);
  expect(value.canvas.width).toBeGreaterThanOrEqual(160);
  expect(value.canvas.blue).toBeGreaterThan(30);
  expect(value.canvas.opaque).toBeGreaterThan(1000);
  expect(value.amount.text).toBe('5,200,000,000.12');
  expect(value.amount.lines).toHaveLength(1);
  expect(value.amount.lines[0].left).toBeGreaterThanOrEqual(0);
  expect(value.amount.lines[0].right).toBeLessThanOrEqual(value.client_width);
  expect(value.header_buttons.length).toBeGreaterThan(0);
  for (const button of value.header_buttons) {
    expect(
      button.rect.left,
      `${button.aria_label ?? button.text} header left`,
    ).toBeGreaterThanOrEqual(0);
    expect(
      button.rect.right,
      `${button.aria_label ?? button.text} header right`,
    ).toBeLessThanOrEqual(value.client_width);
    expect(button.rect.top).toBeGreaterThanOrEqual(value.header.top);
    expect(button.rect.bottom).toBeLessThanOrEqual(value.header.bottom);
    expect(button.hits, `${button.aria_label ?? button.text} actual header hits`).toEqual([
      true,
      true,
      true,
    ]);
    for (const text of button.text_rects) {
      expect(text.width).toBeGreaterThan(0);
      expect(text.height).toBeGreaterThan(0);
      expect(text.left).toBeGreaterThanOrEqual(0);
      expect(text.right).toBeLessThanOrEqual(value.client_width);
      expect(text.top).toBeGreaterThanOrEqual(value.header.top);
      expect(text.bottom).toBeLessThanOrEqual(value.header.bottom);
    }
  }
}
async function locateChart(page: Page) {
  await chart(page).evaluate((element) =>
    element.scrollIntoView({ block: 'start', behavior: 'instant' }),
  );
  await expect(nav(page).getByRole('link', { name: '日线走势', exact: true })).toHaveAttribute(
    'aria-current',
    'location',
  );
  await frame(page);
}
async function documentState(page: Page) {
  return page.evaluate(() => ({
    document: (window as Window & { __stockNavDocument?: string }).__stockNavDocument,
    href: location.href,
    length: history.length,
    entry: history.state?.laicaiEntryId,
    y: scrollY,
    navigation: (
      performance.getEntriesByType('navigation')[0] as PerformanceNavigationTiming | undefined
    )?.type,
  }));
}
async function capture(page: Page, info: TestInfo, name: string) {
  const bytes = await page.screenshot({ path: info.outputPath(name), animations: 'disabled' });
  return {
    name,
    sha256: digest(bytes),
    width: bytes.readUInt32BE(16),
    height: bytes.readUInt32BE(20),
  };
}
type Evidence = { stages: unknown[]; screenshots: Awaited<ReturnType<typeof capture>>[] };
async function scenario(
  page: Page,
  info: TestInfo,
  body: (setup: Fixture, evidence: Evidence) => Promise<void>,
  options: { headerFailure?: boolean } = {},
) {
  const setup = await fixture(page, options),
    evidence: Evidence = { stages: [], screenshots: [] },
    started = new Date().toISOString();
  let passed = false;
  try {
    await body(setup, evidence);
    passed = true;
  } finally {
    await Promise.all(setup.pending);
    const proof = {
      contract: 'stock-navigation-visibility-offline/v1',
      fixture: 'closed-synthetic-profile-v2-and-independent-daily-not-source-or-API',
      project: info.project.name,
      viewport: page.viewportSize(),
      engineering305_not_real320: info.project.name === 'engineering-305',
      browser_version: page.context().browser()?.version(),
      started_at: started,
      finished_at: new Date().toISOString(),
      clock: 'fixed-Date-only-native-performance-scroll-timers',
      header_failure_fixture: options.headerFailure === true,
      ...evidence,
      seal_runner_status: info.status,
      seal_runner_error_count: info.errors.length,
      status:
        passed &&
        info.status === 'passed' &&
        !info.errors.length &&
        !setup.rejected.length &&
        !setup.errors.length
          ? 'passed'
          : 'incomplete',
      business_GET_counts: counts(setup),
      route_plans_not_received_HTTP: setup.calls,
      received_HTTP: setup.received,
      expected_assets: Object.fromEntries(setup.assets),
      asset_downloads: setup.downloads,
      rejected: setup.rejected,
      page_errors: setup.errors,
    };
    await writeFile(
      info.outputPath('stock-navigation-visibility-proof.json'),
      JSON.stringify(proof, null, 2) + '\n',
      { flag: 'wx' },
    );
    expect(setup.rejected).toEqual([]);
    expect(setup.errors).toEqual([]);
    expect(setup.calls.every((call) => call.method === 'GET')).toBe(true);
    expect(
      setup.calls.some((call) =>
        /\/(?:bars|observations|accounts|predictions|market-strategies)(?:\/|$)/.test(call.path),
      ),
    ).toBe(false);
  }
}

test('programmatic chart positioning exposes all five navigation links including narrow wrap boundaries', async ({
  page,
}, info) => {
  await scenario(page, info, async (setup, evidence) => {
    await page.goto(TARGET, { waitUntil: 'networkidle' });
    await painted(page);
    const before = await documentState(page),
      reads = counts(setup);
    await locateChart(page);
    const geometry = await readingGeometry(page);
    evidence.stages.push({
      phase: 'original-programmatic-position',
      before,
      after: await documentState(page),
      geometry,
    });
    evidence.screenshots.push(await capture(page, info, 'programmatic-chart-and-entire-nav.png'));
    // Save the original 305 failure geometry before asserting; do not weaken it
    // or let a later breakpoint replace this first required reading position.
    assertReading(geometry);
    if (info.project.name === 'engineering-305') {
      for (const width of [375, 389, 390, 639, 640, 760, 761]) {
        await page.setViewportSize({ width, height: 844 });
        await painted(page);
        await locateChart(page);
        const boundary = await readingGeometry(page);
        evidence.stages.push({
          phase: 'width-boundary',
          requested_width: width,
          geometry: boundary,
        });
        assertReading(boundary);
      }
      await page.setViewportSize({ width: 305, height: 844 });
      await painted(page);
      await locateChart(page);
    }
    for (const name of ['1 月', '3 月', '6 月', '1 年']) {
      await chart(page).getByRole('button', { name, exact: true }).click();
      await painted(page);
    }
    await locateChart(page);
    const after = await readingGeometry(page);
    assertReading(after);
    expect(counts(setup)).toEqual(reads);
    const location = await documentState(page);
    expect(location.href).toBe(before.href);
    expect(location.length).toBe(before.length);
    expect(location.entry).toBe(before.entry);
    evidence.stages.push({
      phase: 'ranges-remain-local',
      geometry: after,
      before_GETs: reads,
      after_GETs: counts(setup),
    });
    evidence.screenshots.push(
      await capture(page, info, 'local-ranges-and-restored-programmatic-nav.png'),
    );
  });
});

test('native Enter activates the chart fragment without hidden navigation links or extra business GETs', async ({
  page,
}, info) => {
  await scenario(page, info, async (setup, evidence) => {
    await page.goto(TARGET, { waitUntil: 'networkidle' });
    await painted(page);
    const before = await documentState(page),
      reads = counts(setup),
      link = nav(page).getByRole('link', { name: '日线走势', exact: true });
    await link.focus();
    await link.press('Enter');
    await expect.poll(() => new URL(page.url()).hash).toBe('#stock-daily');
    await expect(link).toHaveAttribute('aria-current', 'location');
    await frame(page);
    const first = await readingGeometry(page);
    evidence.stages.push({ phase: 'native-Enter', geometry: first });
    evidence.screenshots.push(await capture(page, info, 'native-Enter-chart-navigation.png'));
    assertReading(first);
    const activated = await documentState(page);
    expect(activated.document).toBe(before.document);
    expect(activated.length).toBe(before.length + 1);
    await chart(page).getByRole('button', { name: '3 月', exact: true }).click();
    await painted(page);
    await locateChart(page);
    const after = await documentState(page),
      geometry = await readingGeometry(page);
    assertReading(geometry);
    expect(after.length).toBe(activated.length);
    expect(after.href).toBe(activated.href);
    expect(counts(setup)).toEqual(reads);
    evidence.stages.push({
      phase: 'scrollspy-does-not-write-history',
      before,
      activated,
      after,
      geometry,
    });
    evidence.screenshots.push(
      await capture(page, info, 'native-fragment-local-range-and-navigation.png'),
    );
  });
});

test('explicit cold stock-daily fragment preserves the existing App owner and exposes the complete navigation', async ({
  page,
}, info) => {
  await scenario(page, info, async (setup, evidence) => {
    await page.goto(TARGET + '#stock-daily', { waitUntil: 'networkidle' });
    await painted(page);
    await expect(nav(page).getByRole('link', { name: '日线走势', exact: true })).toHaveAttribute(
      'aria-current',
      'location',
    );
    // Do not call scrollIntoView/scrollTo here: only the UA and original App
    // may resolve this genuine document-entry fragment.
    await expect
      .poll(async () => {
        const value = await readingGeometry(page);
        return value.links.every(
          (link) => link.rect.top >= value.header.bottom && link.rect.bottom <= value.client_height,
        );
      })
      .toBe(true);
    await frame(page);
    const location = await documentState(page),
      first = await readingGeometry(page);
    evidence.stages.push({ phase: 'cold-fragment-existing-owner', location, geometry: first });
    evidence.screenshots.push(await capture(page, info, 'cold-fragment-complete-stock-nav.png'));
    assertReading(first);
    expect(new URL(location.href).hash).toBe('#stock-daily');
    expect(location.navigation).toBe('navigate');
    expect(counts(setup)).toEqual(Object.fromEntries(BUSINESS.map((name) => [name, 1])));
    await chart(page).getByText('展开日线来源、时点与完整指纹', { exact: true }).click();
    await chart(page).getByRole('button', { name: '6 月', exact: true }).click();
    await painted(page);
    // Re-activate the real anchor rather than invent a second scroll owner.
    await nav(page).getByRole('link', { name: '日线走势', exact: true }).focus();
    await nav(page).getByRole('link', { name: '日线走势', exact: true }).press('Enter');
    await frame(page);
    const after = await readingGeometry(page);
    assertReading(after);
    expect(counts(setup)).toEqual(Object.fromEntries(BUSINESS.map((name) => [name, 1])));
    evidence.stages.push({ phase: 'same-page-evidence-and-local-range', geometry: after });
    evidence.screenshots.push(
      await capture(page, info, 'cold-fragment-native-anchor-after-evidence.png'),
    );
  });
});

test('Activity return and real viewport resize retain chart DOM and preferences without new reading ownership', async ({
  page,
}, info) => {
  await scenario(page, info, async (setup, evidence) => {
    await page.goto(TARGET, { waitUntil: 'networkidle' });
    await painted(page);
    await chart(page).getByRole('button', { name: '3 月', exact: true }).click();
    await chart(page).getByText('展开日线来源、时点与完整指纹', { exact: true }).click();
    const original = await chart(page).elementHandle(),
      reads = counts(setup),
      primary = page.getByRole('navigation', { name: '主导航', exact: true });
    expect(reads).toEqual(Object.fromEntries(BUSINESS.map((name) => [name, 1])));
    await locateChart(page);
    const first = await readingGeometry(page);
    assertReading(first);
    evidence.screenshots.push(await capture(page, info, 'before-Activity-chart-navigation.png'));
    await openAdvancedTools(page);
    await primary.getByRole('button', { name: '策略', exact: true }).click();
    await expect(page.getByTestId('strategy-overview')).toBeVisible();
    const hiddenReads = counts(setup),
      width = info.project.name === 'engineering-305' ? 390 : 305;
    expect(hiddenReads).toEqual(reads);
    await page.setViewportSize({ width, height: 844 });
    await frame(page);
    expect(counts(setup)).toEqual(hiddenReads);
    await primary.getByRole('button', { name: '市场', exact: true }).click();
    await painted(page);
    // Existing status hooks have staleTime: 0 and legitimately recheck on
    // Activity reveal. Immutable daily/profile facts must not be fetched again.
    const returnedReads = {
      ...reads,
      'stock-daily-refresh': reads['stock-daily-refresh'] + 1,
      'stock-profile-refresh': reads['stock-profile-refresh'] + 1,
    };
    await expect.poll(() => counts(setup)).toEqual(returnedReads);
    expect(await original!.evaluate((element) => element.isConnected)).toBe(true);
    await expect(chart(page).getByRole('button', { name: '3 月', exact: true })).toHaveAttribute(
      'aria-pressed',
      'true',
    );
    await expect(chart(page).locator('details.stock-daily-evidence')).toHaveAttribute('open', '');
    // Natural return is not an always-sticky-nav promise. Apply the same explicit
    // chart reading intent after resize, then demand every link is accessible.
    await locateChart(page);
    const resized = await readingGeometry(page);
    assertReading(resized);
    await page.setViewportSize(info.project.use.viewport!);
    await painted(page);
    await locateChart(page);
    const restored = await readingGeometry(page);
    assertReading(restored);
    expect(counts(setup)).toEqual(returnedReads);
    evidence.stages.push({
      phase: 'Activity-retained-and-resized',
      same_chart_DOM: true,
      original: first,
      resized,
      restored,
      before_GETs: reads,
      hidden_GETs: hiddenReads,
      returned_GETs: returnedReads,
      after_GETs: counts(setup),
    });
    evidence.screenshots.push(
      await capture(page, info, 'after-Activity-resize-restored-stock-nav.png'),
    );
  });
});

test('unverified alert and scan labels remain fully usable without hiding independent stock navigation', async ({
  page,
}, info) => {
  await scenario(
    page,
    info,
    async (setup, evidence) => {
      await page.goto(TARGET, { waitUntil: 'domcontentloaded' });
      await painted(page);
      const trigger = page.locator('.header-inner .sys-alerts-trigger');
      await expect(trigger.locator('.sys-alerts-trigger-label')).toContainText('运行待核对');
      await expect(trigger).toHaveAttribute('aria-label', /扫描待核对/);
      await expect(trigger.locator('.sys-alerts-scan-attention')).toHaveText('!');
      const reads = counts(setup);
      expect(reads).toEqual(Object.fromEntries(BUSINESS.map((name) => [name, 1])));
      await locateChart(page);
      const initial = await readingGeometry(page);
      evidence.stages.push({ phase: 'header-unverified-original-viewport', geometry: initial });
      evidence.screenshots.push(
        await capture(page, info, 'unverified-header-and-stock-navigation.png'),
      );
      assertReading(initial);
      if (info.project.name === 'engineering-305') {
        await page.setViewportSize({ width: 640, height: 844 });
        await painted(page);
        await locateChart(page);
      } else {
        const link = nav(page).getByRole('link', { name: '日线走势', exact: true });
        await link.focus();
        await link.press('Enter');
        await frame(page);
      }
      const after = await readingGeometry(page);
      evidence.stages.push({
        phase:
          info.project.name === 'engineering-305'
            ? 'header-unverified-explicit-640-boundary'
            : 'header-unverified-native-chart-anchor',
        geometry: after,
      });
      evidence.screenshots.push(
        await capture(page, info, 'unverified-header-after-chart-intent.png'),
      );
      assertReading(after);
      expect(counts(setup)).toEqual(reads);
      expect(
        setup.calls
          .filter((call) => call.status === 503)
          .map((call) => call.path)
          .sort(),
      ).toEqual(['/api/v1/system/alerts', '/api/v1/system/scans']);
      expect(
        setup.calls.every(
          (call) =>
            call.status === 200 ||
            (call.status === 503 &&
              ['/api/v1/system/alerts', '/api/v1/system/scans'].includes(call.path)),
        ),
      ).toBe(true);
    },
    { headerFailure: true },
  );
});
