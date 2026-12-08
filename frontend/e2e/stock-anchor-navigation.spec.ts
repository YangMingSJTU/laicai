import { readFile } from 'node:fs/promises';
import { extname, resolve, sep } from 'node:path';
import { fileURLToPath } from 'node:url';
import { expect, test, type Page, type TestInfo } from '@playwright/test';
import { categoryFixture } from '../src/market/api.test-support';
import {
  STOCK_TEST_INSTRUMENT,
  stockEmptyOverview,
  stockProfileFixture,
} from '../src/market/stock-profile.test-support';
import { stockProfileRefreshFixture } from '../src/market/stock-profile-refresh.test-support';
import { ALERT_COVERAGE } from '../src/platform/alerts-api';
import { testAttention } from '../src/platform/alerts.test-support';
import { monitorFixture } from '../src/platform/incident-monitor.test-support';
import { scanFixture } from './scan-fixtures';

test.use({ serviceWorkers: 'block' });

// Entirely synthetic, GET-only browser regression. No source, API server,
// database or live collection is involved, including on the configured baseURL.
const ORIGIN = 'https://laicai.invalid';
const DIST = fileURLToPath(new URL('../dist/', import.meta.url));
const STOCK = '/api/v1/instruments/XSHG:600519';
const mime: Record<string, string> = {
  '.html': 'text/html',
  '.js': 'text/javascript',
  '.css': 'text/css',
  '.svg': 'image/svg+xml',
  '.woff2': 'font/woff2',
  '.png': 'image/png',
};
type EventRecord = { type: string; href: string; state: unknown; top: number; at: number };
type ObservedWindow = Window & {
  stockAnchorEvents: EventRecord[];
  stockAnchorScrollCalls: { args: unknown[]; at: number; stack: string }[];
};

test.afterEach(async ({ page }, info) => {
  await info.attach('fragment-final-diagnostics.json', {
    body: JSON.stringify(
      await page.evaluate(() => {
        const observed = window as unknown as ObservedWindow;
        const source = document.querySelector('#stock-sources');
        return {
          events: observed.stockAnchorEvents,
          scrollCalls: observed.stockAnchorScrollCalls,
          href: window.location.href,
          state: window.history.state,
          top: window.scrollY,
          sourceTop: source ? source.getBoundingClientRect().top + window.scrollY : null,
          sourceMargin: source ? getComputedStyle(source).scrollMarginTop : null,
          maximum: document.documentElement.scrollHeight - window.innerHeight,
        };
      }),
    ),
    contentType: 'application/json',
  });
});

async function fixture(page: Page) {
  const rejected: string[] = [];
  const errors: string[] = [];
  const calls: string[] = [];
  page.on('pageerror', (error) => errors.push(error.message));
  await page.addInitScript(() => {
    sessionStorage.clear();
    sessionStorage.setItem('laicai.mode', '"real"');
    const observed = window as unknown as ObservedWindow;
    observed.stockAnchorEvents = [];
    observed.stockAnchorScrollCalls = [];
    const nativeScroll = window.scrollTo;
    window.scrollTo = (...args: unknown[]) => {
      observed.stockAnchorScrollCalls.push({
        args,
        at: performance.now(),
        stack: new Error().stack?.slice(0, 600) ?? '',
      });
      Reflect.apply(nativeScroll, window, args);
    };
    for (const type of ['popstate', 'hashchange'])
      window.addEventListener(type, (event) => {
        observed.stockAnchorEvents.push({
          type,
          href: window.location.href,
          state: event instanceof PopStateEvent ? event.state : window.history.state,
          top: window.scrollY,
          at: performance.now(),
        });
      });
  });
  // Assets are also fulfilled locally. Unknown paths/origins never continue.
  await page.route('**/*', async (route) => {
    const request = route.request();
    const url = new URL(request.url());
    const path = decodeURIComponent(url.pathname);
    if (url.origin !== ORIGIN || request.method() !== 'GET' || path.startsWith('/api/')) {
      rejected.push(`${request.method()} ${url.origin}${path}`);
      await route.abort('blockedbyclient');
      return;
    }
    if (path === '/favicon.ico') {
      await route.fulfill({ status: 204, body: '' });
      return;
    }
    const relative = path === '/' ? 'index.html' : path.slice(1);
    const asset = resolve(DIST, relative);
    if (
      !(relative === 'index.html' || /^assets\/[A-Za-z0-9._-]+$/.test(relative)) ||
      !asset.startsWith(`${resolve(DIST)}${sep}`) ||
      !mime[extname(asset)]
    ) {
      rejected.push(`asset ${path}`);
      await route.abort('blockedbyclient');
      return;
    }
    await route.fulfill({
      status: 200,
      contentType: mime[extname(asset)],
      body: await readFile(asset),
    });
  });
  const allowed = new Set([
    '/api/v1/market-categories',
    '/api/v1/instruments',
    '/api/v1/watchlist',
    `${STOCK}/overview`,
    `${STOCK}/stock-profile`,
    `${STOCK}/stock-profile-refresh`,
    '/api/v1/system/alerts',
    '/api/v1/system/scans',
    '/api/v1/system/incident-monitor',
  ]);
  // Registered last: all API traffic is intercepted before the generic route.
  await page.route('**/api/**', async (route) => {
    const request = route.request();
    const url = new URL(request.url());
    const path = decodeURIComponent(url.pathname);
    if (url.origin !== ORIGIN || request.method() !== 'GET' || !allowed.has(path)) {
      rejected.push(`${request.method()} ${url.origin}${path}`);
      await route.abort('blockedbyclient');
      return;
    }
    calls.push(path);
    const now = new Date().toISOString();
    let body: unknown;
    if (path === '/api/v1/system/alerts') {
      expect([...url.searchParams]).toEqual([
        ['scope', 'real'],
        ['status', 'active'],
        ['limit', '20'],
      ]);
      body = {
        scope: 'real',
        checked_at: now,
        coverage: [...ALERT_COVERAGE],
        counts: { active: 0, waiting: 0, recovered: 0, closed: 0 },
        attention: testAttention([]),
        filtered_count: 0,
        items: [],
        next_cursor: null,
      };
    } else if (path.startsWith('/api/v1/system/')) {
      expect([...url.searchParams]).toEqual([['scope', 'real']]);
      body = path.endsWith('/scans') ? scanFixture('real', now) : monitorFixture('real', now);
    } else {
      expect([...url.searchParams]).toEqual([]);
      const instrument = structuredClone(STOCK_TEST_INSTRUMENT);
      instrument.name = '工程夹具 · 股票锚点（非实时资料）';
      if (path === '/api/v1/market-categories') body = categoryFixture([instrument.id]);
      else if (path === '/api/v1/instruments')
        body = { items: [instrument], catalog_source: 'registered_catalog' };
      else if (path === '/api/v1/watchlist') body = { items: [], total: 0 };
      else if (path.endsWith('/overview')) body = { ...stockEmptyOverview(), instrument };
      else if (path.endsWith('/stock-profile')) body = stockProfileFixture();
      else {
        const refresh = stockProfileRefreshFixture('not_recorded');
        refresh.checked_at = now;
        refresh.expires_at = new Date(Date.parse(now) + 60_000).toISOString();
        body = refresh;
      }
    }
    await route.fulfill({
      status: 200,
      contentType: 'application/json',
      body: JSON.stringify(body),
    });
  });
  await page.goto(`${ORIGIN}/?page=market`);
  await expect(page.getByRole('navigation', { name: '股票本页内容' })).toBeVisible();
  await expect(page.locator('#stock-sources')).toBeAttached();
  return { rejected, errors, calls };
}

async function expectFragmentPosition(page: Page, id: string) {
  await expect
    .poll(() =>
      page.locator(`#${id}`).evaluate((element) => {
        const top = element.getBoundingClientRect().top + window.scrollY;
        const margin = Number.parseFloat(getComputedStyle(element).scrollMarginTop) || 0;
        const maximum = document.documentElement.scrollHeight - window.innerHeight;
        return Math.abs(window.scrollY - Math.max(0, Math.min(maximum, top - margin)));
      }),
    )
    .toBeLessThan(3);
}

async function scroll(page: Page, top: number) {
  return page.evaluate(async (next) => {
    window.scrollTo({ top: next, behavior: 'instant' });
    await new Promise<void>((resolveFrame) =>
      requestAnimationFrame(() => requestAnimationFrame(() => resolveFrame())),
    );
    return window.scrollY;
  }, top);
}

async function finish(page: Page, info: TestInfo, state: Awaited<ReturnType<typeof fixture>>) {
  await info.attach('native-fragment-events.json', {
    body: JSON.stringify(
      await page.evaluate(() => (window as unknown as ObservedWindow).stockAnchorEvents),
    ),
    contentType: 'application/json',
  });
  expect(state.rejected).toEqual([]);
  expect(state.errors).toEqual([]);
  expect(state.calls).toContain(`${STOCK}/stock-profile`);
  expect(
    state.calls.every(
      (path) => !/\/(?:bars|observations|profile|profile-refresh|distributions)$/.test(path),
    ),
  ).toBe(true);
}

for (const viewport of [
  { width: 1440, height: 900 },
  { width: 390, height: 844 },
])
  test(`synthetic stock native anchor, repeat and Back/Forward ${viewport.width}`, async ({
    page,
  }, info) => {
    await page.setViewportSize(viewport);
    const state = await fixture(page);
    const nav = page.getByRole('navigation', { name: '股票本页内容' });
    await nav.getByRole('link', { name: '资料来源', exact: true }).click();
    await expect(page).toHaveURL(/#stock-sources$/);
    await expectFragmentPosition(page, 'stock-sources');
    const sourceKey = await page.evaluate(() => window.history.state.laicaiEntryId);
    await scroll(page, 0);
    await nav.getByRole('link', { name: '资料来源', exact: true }).click();
    await expectFragmentPosition(page, 'stock-sources');
    expect(await page.evaluate(() => window.history.state.laicaiEntryId)).toBe(sourceKey);
    const sourceTop = await page.evaluate(() => window.scrollY);
    // Native DOM click avoids Playwright first moving an offscreen nav into
    // view, which would intentionally alter the history position under test.
    await nav
      .getByRole('link', { name: '公司与股本' })
      .evaluate((element) => (element as HTMLAnchorElement).click());
    await expect(page).toHaveURL(/#stock-company$/);
    await expectFragmentPosition(page, 'stock-company');
    const companyTop = await page.evaluate(() => window.scrollY);
    const companyKey = await page.evaluate(() => window.history.state.laicaiEntryId);
    expect(companyKey).not.toBe(sourceKey);
    await page.goBack();
    await expect(page).toHaveURL(/#stock-sources$/);
    await expect.poll(() => page.evaluate(() => window.scrollY)).toBeCloseTo(sourceTop, 0);
    expect(await page.evaluate(() => window.history.state.laicaiEntryId)).toBe(sourceKey);
    await page.goForward();
    await expect(page).toHaveURL(/#stock-company$/);
    await expect.poll(() => page.evaluate(() => window.scrollY)).toBeCloseTo(companyTop, 0);
    expect(await page.evaluate(() => window.history.state.laicaiEntryId)).toBe(companyKey);
    await finish(page, info, state);
  });

test('engineering distinct entries with equal stock URLs retain separate native traversal positions', async ({
  page,
}, info) => {
  const state = await fixture(page);
  const maximum = await page.evaluate(
    () => document.documentElement.scrollHeight - window.innerHeight,
  );
  expect(maximum).toBeGreaterThan(500);
  const firstTop = await scroll(page, Math.floor(maximum / 3));
  const firstKey = await page.evaluate(() => window.history.state.laicaiEntryId);
  // Explicit engineering setup for an application-created entry. The following
  // Back/Forward operations are actual browser traversal, not dispatched events.
  const secondKey = await page.evaluate(
    (next) => {
      const key = crypto.randomUUID();
      window.history.pushState(
        { ...window.history.state, laicaiEntryId: key, laicaiEntryScroll: next },
        '',
        window.location.href,
      );
      window.dispatchEvent(new PopStateEvent('popstate', { state: window.history.state }));
      return key;
    },
    Math.floor((maximum * 2) / 3),
  );
  const secondTop = Math.floor((maximum * 2) / 3);
  await expect.poll(() => page.evaluate(() => window.scrollY)).toBe(secondTop);
  await page.goBack();
  await expect.poll(() => page.evaluate(() => window.history.state.laicaiEntryId)).toBe(firstKey);
  await expect.poll(() => page.evaluate(() => window.scrollY)).toBe(firstTop);
  await page.goForward();
  await expect.poll(() => page.evaluate(() => window.history.state.laicaiEntryId)).toBe(secondKey);
  await expect.poll(() => page.evaluate(() => window.scrollY)).toBe(secondTop);
  await finish(page, info, state);
});

test('engineering inherited fragment state cannot replay an old entry position', async ({
  page,
}, info) => {
  const state = await fixture(page);
  await scroll(page, 250);
  const previousKey = await page.evaluate(() => window.history.state.laicaiEntryId);
  // This deliberately models the inherited-state condition. It does NOT claim
  // that a normal Chromium anchor produced this state or caused the CUA report.
  await page.evaluate(() => {
    const oldURL = window.location.href;
    window.history.pushState(
      { ...window.history.state, laicaiEntryScroll: 250 },
      '',
      '#stock-sources',
    );
    window.dispatchEvent(new PopStateEvent('popstate', { state: window.history.state }));
    document
      .querySelector('#stock-sources')!
      .scrollIntoView({ behavior: 'instant', block: 'start' });
    window.dispatchEvent(
      new HashChangeEvent('hashchange', { oldURL, newURL: window.location.href }),
    );
  });
  await expectFragmentPosition(page, 'stock-sources');
  expect(await page.evaluate(() => window.history.state.laicaiEntryId)).not.toBe(previousKey);
  await finish(page, info, state);
});
