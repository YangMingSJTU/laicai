import { openAdvancedTools } from './advanced-tools';
import { OFFLINE_ORIGIN as ORIGIN } from './offline-origin';
import { createHash } from 'node:crypto';
import { readFile, readdir, writeFile } from 'node:fs/promises';
import { expect, test, type Locator, type Page, type TestInfo } from '@playwright/test';
import {
  categoryFixture,
  TEST_COLLECTION_STATUS,
  TEST_SECTION,
} from '../src/market/api.test-support';
import { publishedFixture } from '../src/market/published.test-support';
import { stockDailyFixture } from '../src/market/stock-daily.test-support';
import { stockDailyRefreshFixture } from '../src/market/stock-daily-refresh.test-support';
import { stockProfileRefreshFixture } from '../src/market/stock-profile-refresh.test-support';
import { stockEmptyOverview, stockProfileFixture } from '../src/market/stock-profile.test-support';
import { ALERT_COVERAGE } from '../src/platform/alerts-api';
import { testAttention } from '../src/platform/alerts.test-support';
import { monitorFixture } from '../src/platform/incident-monitor.test-support';
import { overviewFixture } from '../src/strategies/overview.test-support';
import { TEMPLATE_FIXTURES } from '../src/strategies/strategy.test-support';
import { scanFixture } from './scan-fixtures';

const enabled = process.env.LAICAI_MARKET_ACTIVITY_E2E === '1';
test.skip(!enabled, 'Explicit offline built-market Activity opt-in required');
test.use({ serviceWorkers: 'block' });

const DIST = new URL('../dist/', import.meta.url);
const CHECKED = '2026-10-20T12:00:00Z';
const ETF = 'TEST:ACTIVITY_ETF';
const STOCK = 'XSHG:600519';
const hash = (value: Buffer | string) => createHash('sha256').update(value).digest('hex');
type Surface = 'etf' | 'stock';
type GatedRead = 'stock-profile' | 'etf-overview';
type Call = { path: string; query: string; method: string; phase: string; status: number };

function exactQuery(url: URL, expected: Record<string, string>) {
  return (
    [...url.searchParams].length === Object.keys(expected).length &&
    Object.entries(expected).every(
      ([key, value]) =>
        url.searchParams.getAll(key).length === 1 && url.searchParams.get(key) === value,
    )
  );
}

async function fixture(page: Page, surface: Surface, clock: 'emulated' | 'date-only' = 'emulated') {
  // Every API body below is synthetic and fulfilled locally. Only exact built
  // asset bytes reach the owned strict selected-port preview; no backend/source is used.
  const etf = publishedFixture(ETF, 'e'.repeat(64));
  etf.instrument.capabilities.profile = {
    status: 'disabled',
    reason_code: 'FIXTURE_ONLY',
    reason: '离线验收不读取基金资料。',
  };
  const stockOverview = stockEmptyOverview();
  stockOverview.instrument.capabilities.daily_bars = {
    status: 'available',
    reason_code: 'STOCK_DAILY_DISPLAY_VERIFIED',
    reason: '离线合成日线展示，不授予研究或模拟许可。',
  };
  const instruments = [etf.instrument, stockOverview.instrument];
  const daily = stockDailyFixture(),
    profile = stockProfileFixture();
  const state = { phase: 'market', checked: CHECKED };
  const heldReads: {
    read: GatedRead;
    status: 200 | 403;
    requested: boolean;
    signalRequested: () => void;
    wait: Promise<void>;
    release: () => void;
  }[] = [];
  const holdNext = (read: GatedRead, status: 200 | 403 = 200) => {
    // Only these existing closed fixture GETs can be deferred. This controls
    // arrival timing, not application scrolling, source data or permissions.
    if (status === 403 && read !== 'stock-profile') throw new Error('Invalid fixture gate');
    let signalRequested!: () => void, release!: () => void;
    const requested = new Promise<void>((resolve) => (signalRequested = resolve)),
      wait = new Promise<void>((resolve) => (release = resolve));
    heldReads.push({ read, status, requested: false, signalRequested, wait, release });
    return { requested, release };
  };
  const calls: Call[] = [],
    rejected: string[] = [],
    errors: string[] = [],
    expectedFailures: { path: string; query: string; status: 503; code: string }[] = [];
  const expectedAssets = new Map<string, string>([
    ['/', hash(await readFile(new URL('index.html', DIST)))],
  ]);
  for (const name of await readdir(new URL('assets/', DIST))) {
    expect(name).toMatch(/^[A-Za-z0-9_-][A-Za-z0-9._-]*$/);
    expectedAssets.set(`/assets/${name}`, hash(await readFile(new URL(`assets/${name}`, DIST))));
  }
  const downloads: { path: string; size: number; sha256: string }[] = [];
  const pending: Promise<void>[] = [];
  page.on('pageerror', () => errors.push('pageerror'));
  page.on('response', (response) => {
    const url = new URL(response.url());
    if (url.origin !== ORIGIN || !expectedAssets.has(url.pathname)) return;
    pending.push(
      (async () => {
        try {
          expect(response.status()).toBe(200);
          const bytes = await response.body();
          expect(hash(bytes)).toBe(expectedAssets.get(url.pathname));
          downloads.push({ path: url.pathname, size: bytes.length, sha256: hash(bytes) });
        } catch {
          errors.push(`asset_hash:${url.pathname}`);
        }
      })(),
    );
  });
  if (clock === 'date-only') {
    // Playwright Clock installs a performance shim even for setFixedTime.
    // These navigation tests need the real navigation entries and timers: only
    // zero-argument Date construction, Date() and Date.now() are fixed here.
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
  } else await page.clock.install({ time: new Date(CHECKED) });
  await page.addInitScript(() => {
    // Reload must exercise the application's saved preferences, not recreate
    // them after clearing browser storage on every new document.
    const initialized = 'laicai.market-activity.fixture-initialized';
    if (sessionStorage.getItem(initialized) !== '1') {
      sessionStorage.clear();
      localStorage.clear();
      sessionStorage.setItem(initialized, '1');
      sessionStorage.setItem('laicai.mode', '"real"');
    }
  });
  await page.routeWebSocket('**/*', (socket) => {
    rejected.push('WEBSOCKET');
    socket.close();
  });
  await page.route('**/*', async (route) => {
    const request = route.request(),
      url = new URL(request.url());
    const path = decodeURIComponent(url.pathname);
    const reject = async () => {
      rejected.push(`${request.method()} ${url.origin}${path}${url.search}`);
      await route.abort('blockedbyclient');
    };
    if (url.origin !== ORIGIN || request.method() !== 'GET') return reject();
    if (!path.startsWith('/api/')) {
      if (!expectedAssets.has(path) || (path !== '/' && url.search !== '')) return reject();
      if (path === '/') {
        const initial = exactQuery(url, {
          page: 'market',
          market_experiment_instrument: surface === 'etf' ? ETF : STOCK,
          market_experiment_scope: surface === 'etf' ? 'fixture' : 'real',
        });
        const selected = (
          [
            [ETF, 'fixture'],
            [STOCK, 'real'],
          ] as const
        ).some(([instrument, scope]) =>
          exactQuery(url, {
            page: 'market',
            market_experiment_instrument: instrument,
            market_experiment_scope: scope,
            market_observation_instrument: instrument,
            market_observation_scope: scope,
            market_observation_kind: 'fixed',
          }),
        );
        if (!initial && !selected) return reject();
      }
      await route.continue();
      return;
    }
    let body: unknown;
    let status = 200;
    if (path === '/api/v1/instruments' && exactQuery(url, {}))
      body = { items: instruments, catalog_source: 'configured_candidate' };
    else if (path === '/api/v1/market-categories' && exactQuery(url, {}))
      body = categoryFixture(instruments.map((item) => item.id));
    else if (path === '/api/v1/watchlist' && exactQuery(url, {}))
      body = {
        items: instruments.map((instrument) => ({ instrument, added_at: '2026-10-19T12:00:00Z' })),
        total: 2,
      };
    else if (
      ['/api/v1/market-summaries', '/api/v1/market-analysis-markers'].includes(path) &&
      exactQuery(url, {})
    ) {
      // This directory intentionally mixes a synthetic TEST ETF and a display
      // stock. Do not fabricate an A/B response claiming one configured real
      // scope; those independent optional reads fail honestly and statically.
      const code =
        path === '/api/v1/market-summaries'
          ? 'MARKET_SUMMARIES_UNAVAILABLE'
          : 'MARKET_ANALYSIS_MARKERS_UNAVAILABLE';
      status = 503;
      body = { detail: { code } };
      expectedFailures.push({ path, query: url.search, status: 503, code });
    } else if (path === '/api/v1/strategies/templates' && exactQuery(url, {}))
      body = { items: TEMPLATE_FIXTURES };
    else if (path === '/api/v1/strategies/drafts' && exactQuery(url, {})) body = { items: [] };
    else if (
      path === '/api/v1/strategies/overview' &&
      exactQuery(url, {
        scope: 'real',
        include_archived: 'false',
        sort: 'published',
      })
    ) {
      const value = overviewFixture(0);
      value.checked_at = state.checked;
      value.expires_at = new Date(Date.parse(state.checked) + 60_000).toISOString();
      body = value;
    } else if (
      path === '/api/v1/system/alerts' &&
      exactQuery(url, { scope: 'real', status: 'active', limit: '20' })
    )
      body = {
        scope: 'real',
        checked_at: state.checked,
        coverage: [...ALERT_COVERAGE],
        counts: { active: 0, waiting: 0, recovered: 0, closed: 0 },
        attention: testAttention([]),
        filtered_count: 0,
        items: [],
        next_cursor: null,
      };
    else if (path === '/api/v1/system/scans' && exactQuery(url, { scope: 'real' }))
      body = scanFixture('real', state.checked);
    else if (path === '/api/v1/system/incident-monitor' && exactQuery(url, { scope: 'real' }))
      body = monitorFixture('real', state.checked, 'disabled');
    else if (path === `/api/v1/instruments/${ETF}/overview` && exactQuery(url, {}))
      body = etf.overview;
    else if (
      path === `/api/v1/instruments/${ETF}/bars` &&
      ['1m', '3m', '6m', '1y'].some((interval) =>
        exactQuery(url, { view_context: etf.context.id, interval }),
      )
    )
      body = etf.barResponse;
    else if (
      path === `/api/v1/instruments/${ETF}/observations` &&
      exactQuery(url, { view_context: etf.context.id, limit: '3' })
    )
      body = {
        instrument_id: ETF,
        data_mode: 'fixture',
        items: etf.observations.slice(0, 3),
        next_cursor: null,
        as_of: etf.context.quote_cutoff,
        view_context: etf.context,
      };
    else if (
      path === `/api/v1/instruments/${ETF}/distributions` &&
      exactQuery(url, { limit: '20' })
    )
      body = { ...TEST_SECTION, instrument_id: ETF };
    else if (path === '/api/v1/research/collection-status' && exactQuery(url, {}))
      body = TEST_COLLECTION_STATUS;
    else if (
      path === '/api/v1/research/runs' &&
      exactQuery(url, { instrument_id: ETF, limit: '20' })
    )
      body = { items: [] };
    else if (path === `/api/v1/instruments/${STOCK}/overview` && exactQuery(url, {}))
      body = stockOverview;
    else if (path === `/api/v1/instruments/${STOCK}/stock-profile` && exactQuery(url, {}))
      body = profile;
    else if (path === `/api/v1/instruments/${STOCK}/stock-daily` && exactQuery(url, {}))
      body = daily;
    else if (path === `/api/v1/instruments/${STOCK}/stock-daily-refresh` && exactQuery(url, {})) {
      body = {
        ...stockDailyRefreshFixture(),
        checked_at: state.checked,
        expires_at: new Date(Date.parse(state.checked) + 60_000).toISOString(),
      };
    } else if (
      path === `/api/v1/instruments/${STOCK}/stock-profile-refresh` &&
      exactQuery(url, {})
    ) {
      body = {
        ...stockProfileRefreshFixture(),
        checked_at: state.checked,
        expires_at: new Date(Date.parse(state.checked) + 60_000).toISOString(),
        last_attempt_at: '2026-10-20T11:00:00Z',
        last_finished_at: '2026-10-20T11:00:30Z',
        last_success_at: '2026-10-20T11:00:30Z',
        next_attempt_at: '2026-10-20T23:00:30Z',
      };
    } else if (
      path === '/api/v1/market-strategies' &&
      exactQuery(url, {
        instrument_id: ETF,
        scope: 'fixture',
        include_archived: 'false',
        limit: '20',
      })
    )
      body = {
        contract: 'market-strategies/v1',
        scope: 'fixture',
        instrument_id: ETF,
        include_archived: false,
        as_of: state.checked,
        context: 'activity-directory-1',
        total_count: 0,
        items: [],
        next_cursor: null,
      };
    else if (
      path === '/api/v1/market-experiments' &&
      (
        [
          [ETF, 'fixture'],
          [STOCK, 'real'],
        ] as const
      ).some(([instrument_id, scope]) =>
        exactQuery(url, { instrument_id, scope, include_archived: 'false', limit: '20' }),
      )
    )
      body = {
        contract: 'market-experiment-directory/v1',
        scope: url.searchParams.get('scope'),
        instrument_id: url.searchParams.get('instrument_id'),
        include_archived: false,
        checked_at: state.checked,
        simulation_enabled: false,
        items: [],
        total_count: 0,
        context: 'activity-experiments-1',
        next_cursor: null,
      };
    if (body === undefined) return reject();
    const gatedRead: GatedRead | null =
      path === `/api/v1/instruments/${STOCK}/stock-profile`
        ? 'stock-profile'
        : path === `/api/v1/instruments/${ETF}/overview`
          ? 'etf-overview'
          : null;
    const held = heldReads.find((entry) => entry.read === gatedRead && !entry.requested);
    if (held) {
      held.requested = true;
      held.signalRequested();
      await held.wait;
      if (held.status === 403) {
        status = 403;
        body = { detail: { code: 'STOCK_PROFILE_DISABLED' } };
      }
    }
    calls.push({ path, query: url.search, method: 'GET', phase: state.phase, status });
    await route.fulfill({
      status,
      contentType: 'application/json',
      headers: { 'Cache-Control': 'no-store' },
      body: JSON.stringify(body),
    });
  });
  return {
    state,
    calls,
    rejected,
    errors,
    expectedFailures,
    expectedAssets,
    downloads,
    pending,
    holdNext,
    releaseHeld: () => heldReads.forEach((entry) => entry.release()),
  };
}

function marketSpecific(call: Call) {
  // /instruments is shared with the legitimate strategy editor and remains
  // allowed. All other market observers must be inactive while hidden.
  return (
    call.path === '/api/v1/market-categories' ||
    call.path === '/api/v1/watchlist' ||
    call.path.startsWith('/api/v1/instruments/') ||
    call.path.startsWith('/api/v1/market-strategies') ||
    call.path.startsWith('/api/v1/market-experiments') ||
    call.path.startsWith('/api/v1/research/')
  );
}

async function canvasReading(chart: Locator) {
  return chart
    .locator('canvas')
    .first()
    .evaluate((node) => {
      const canvas = node as HTMLCanvasElement,
        rect = canvas.getBoundingClientRect();
      const pixels = canvas.getContext('2d')!.getImageData(0, 0, canvas.width, canvas.height).data;
      let blue = 0;
      for (let i = 0; i < pixels.length; i += 4)
        if (
          pixels[i + 3] > 100 &&
          pixels[i + 2] > 150 &&
          pixels[i + 2] > pixels[i] + 60 &&
          pixels[i + 1] < 180
        )
          blue++;
      return { width: rect.width, height: rect.height, blue_pixels: blue };
    });
}
async function save(info: TestInfo, name: string, value: unknown) {
  const path = info.outputPath(name);
  await writeFile(path, JSON.stringify(value, null, 2) + '\n', { flag: 'wx' });
  await info.attach(name, { path, contentType: 'application/json' });
}

for (const surface of ['etf', 'stock'] as const) {
  test(`${surface}: hidden market does not read and returning preserves live DOM, range and details`, async ({
    page,
    browser,
  }, info) => {
    const setup = await fixture(page, surface),
      started = new Date().toISOString();
    const id = surface === 'etf' ? ETF : STOCK;
    const target = new URL('/?page=market', ORIGIN);
    target.searchParams.set('market_experiment_scope', surface === 'etf' ? 'fixture' : 'real');
    target.searchParams.set('market_experiment_instrument', id);
    try {
      await page.goto(target.toString(), { waitUntil: 'networkidle' });
      const market = page.locator('.real-market');
      const root = page.locator(surface === 'etf' ? '.published-market' : '.stock-market');
      const chart = page.getByRole('region', {
        name: surface === 'etf' ? '日线走势' : '股票日线走势',
        exact: true,
      });
      await expect(root).toBeVisible();
      await expect.poll(async () => (await canvasReading(chart)).blue_pixels).toBeGreaterThan(30);
      const activeWatchlistReads = setup.calls.filter(
        (call) => call.path === '/api/v1/watchlist',
      ).length;
      await page.evaluate(() => window.dispatchEvent(new Event('visibilitychange')));
      // Positive control: this is a real React Query focus notification while
      // the market observer is active, not an inert event used only when hidden.
      await expect
        .poll(() => setup.calls.filter((call) => call.path === '/api/v1/watchlist').length)
        .toBeGreaterThan(activeWatchlistReads);
      await chart.getByRole('button', { name: '1 年', exact: true }).click();
      const range = chart.getByRole('button', { name: '1 年', exact: true });
      await expect(range).toHaveAttribute('aria-pressed', 'true');
      const detail =
        surface === 'etf'
          ? page
              .getByRole('region', { name: '数据来源与版本', exact: true })
              .getByRole('button', { name: '展开来源', exact: true })
          : chart.locator('details.stock-daily-evidence > summary');
      await detail.click();
      if (surface === 'etf')
        await expect(page.getByRole('button', { name: '收起来源', exact: true })).toHaveAttribute(
          'aria-expanded',
          'true',
        );
      else await expect(chart.locator('details.stock-daily-evidence')).toHaveAttribute('open', '');
      const originalRoot = await root.elementHandle();
      expect(originalRoot).not.toBeNull();
      const originalMarket = await market.elementHandle();
      expect(originalMarket).not.toBeNull();
      const savedPreferences = await page.evaluate(() =>
        localStorage.getItem('laicai.market-browser.v1'),
      );
      expect(savedPreferences).toContain(id);
      expect(savedPreferences).toContain('a-shares');
      await page.evaluate(() =>
        window.scrollTo(0, Math.min(620, document.documentElement.scrollHeight - innerHeight)),
      );
      await expect.poll(() => page.evaluate(() => scrollY)).toBeGreaterThan(200);
      const savedScroll = await page.evaluate(() => scrollY),
        beforeCanvas = await canvasReading(chart);
      const screenshots: { name: string; sha256: string; size: number }[] = [];
      const capture = async (name: string) => {
        const path = info.outputPath(name),
          bytes = await page.screenshot({ path, animations: 'disabled' });
        screenshots.push({ name, sha256: hash(bytes), size: bytes.length });
      };
      await capture('normal.png');
      await openAdvancedTools(page);
      await page
        .getByRole('navigation', { name: '主导航', exact: true })
        .getByRole('button', { name: '策略', exact: true })
        .click();
      await expect(
        page.getByRole('heading', { name: '把想法，写成可验证的规则。', exact: true }),
      ).toBeVisible();
      await expect(root).toBeHidden();
      await expect
        .poll(() => setup.calls.some((call) => call.path === '/api/v1/strategies/overview'))
        .toBe(true);
      // Drain the navigation's existing requests before opening the hidden-only
      // window; a completed request is not evidence of a new hidden request.
      await page.waitForLoadState('networkidle');
      setup.state.phase = 'hidden';
      const hiddenBefore = setup.calls.filter(marketSpecific);
      setup.state.checked = '2026-10-20T12:01:05Z';
      await page.clock.fastForward(65_000);
      await page.evaluate(() => {
        window.dispatchEvent(new Event('visibilitychange'));
        window.dispatchEvent(new Event('online'));
      });
      await expect
        .poll(() =>
          setup.calls.some(
            (call) => call.phase === 'hidden' && call.path === '/api/v1/system/alerts',
          ),
        )
        .toBe(true);
      // networkidle may already have been reached before the synthetic events.
      // Give their queued request notifications a bounded observation window.
      await page.waitForTimeout(250);
      await page.waitForLoadState('networkidle');
      expect(setup.calls.filter(marketSpecific)).toEqual(hiddenBefore);
      expect(setup.calls.filter((call) => call.phase === 'hidden' && marketSpecific(call))).toEqual(
        [],
      );
      expect(await originalRoot!.evaluate((node) => node.isConnected)).toBe(true);
      setup.state.phase = 'returned';
      await page
        .getByRole('navigation', { name: '主导航', exact: true })
        .getByRole('button', { name: '市场', exact: true })
        .click();
      await expect(root).toBeVisible();
      expect(await root.evaluate((node, original) => node === original, originalRoot)).toBe(true);
      expect(await market.evaluate((node, original) => node === original, originalMarket)).toBe(
        true,
      );
      await expect(range).toHaveAttribute('aria-pressed', 'true');
      if (surface === 'etf')
        await expect(page.getByRole('button', { name: '收起来源', exact: true })).toHaveAttribute(
          'aria-expanded',
          'true',
        );
      else await expect(chart.locator('details.stock-daily-evidence')).toHaveAttribute('open', '');
      await expect
        .poll(() => page.evaluate((saved) => Math.abs(scrollY - saved), savedScroll))
        .toBeLessThanOrEqual(2);
      expect(await page.evaluate(() => localStorage.getItem('laicai.market-browser.v1'))).toBe(
        savedPreferences,
      );
      await expect(
        page
          .getByRole('navigation', { name: '市场分类', exact: true })
          .getByRole('button', { name: /^A股/ }),
      ).toHaveAttribute('aria-pressed', 'true');
      expect(new URL(page.url()).searchParams.get('market_experiment_instrument')).toBe(id);
      await expect.poll(async () => (await canvasReading(chart)).blue_pixels).toBeGreaterThan(30);
      const returnedCanvas = await canvasReading(chart);
      expect(returnedCanvas.width).toBeGreaterThan(150);
      expect(returnedCanvas.height).toBeGreaterThan(200);
      const geometry = await page.evaluate(() => ({
        client_width: document.documentElement.clientWidth,
        scroll_width: document.documentElement.scrollWidth,
        scroll_y: scrollY,
      }));
      expect(geometry.scroll_width).toBeLessThanOrEqual(geometry.client_width + 1);
      await capture('returned.png');
      await Promise.all(setup.pending);
      expect(setup.downloads.some((download) => download.path === '/')).toBe(true);
      expect(setup.downloads.some((download) => download.path.endsWith('.js'))).toBe(true);
      expect(setup.downloads.some((download) => download.path.endsWith('.css'))).toBe(true);
      await save(info, 'market-activity-proof.json', {
        contract: 'market-activity-offline/v1',
        fixture: 'synthetic-public-DTOs-not-live-source',
        project: info.project.name,
        surface,
        instrument_id: id,
        browser_version: browser.version(),
        viewport: page.viewportSize(),
        engineering_305_not_real_320: info.project.name === 'engineering-305',
        started_at: started,
        finished_at: new Date().toISOString(),
        browser_clock: 'test-only-65s-fast-forward',
        saved_scroll: savedScroll,
        geometry,
        before_canvas: beforeCanvas,
        returned_canvas: returnedCanvas,
        same_market_dom: true,
        same_surface_dom: true,
        active_focus_watchlist_reads_before: activeWatchlistReads,
        active_focus_watchlist_reads_after: hiddenBefore.filter(
          (call) => call.path === '/api/v1/watchlist',
        ).length,
        selected_range: '1y',
        details_open: true,
        preferences_before: savedPreferences,
        preferences_after: await page.evaluate(() =>
          localStorage.getItem('laicai.market-browser.v1'),
        ),
        hidden_market_gets: setup.calls.filter(
          (call) => call.phase === 'hidden' && marketSpecific(call),
        ),
        calls: setup.calls,
        expected_assets: Object.fromEntries(setup.expectedAssets),
        asset_downloads: setup.downloads,
        screenshots,
        rejected: setup.rejected,
        page_errors: setup.errors,
      });
    } finally {
      await Promise.all(setup.pending);
      expect(setup.rejected).toEqual([]);
      expect(setup.errors).toEqual([]);
      expect(setup.calls.every((call) => call.method === 'GET')).toBe(true);
    }
  });
}

async function historyReading(page: Page) {
  return page.evaluate(() => ({
    href: window.location.href,
    hash: window.location.hash,
    length: window.history.length,
    entry_key: window.history.state?.laicaiEntryId as string | undefined,
  }));
}

async function captureReading(info: TestInfo, page: Page, name: string) {
  const path = info.outputPath(name),
    bytes = await page.screenshot({ path, animations: 'disabled' });
  await info.attach(name, { path, contentType: 'image/png' });
  return { name, sha256: hash(bytes), size: bytes.length };
}

for (const surface of ['etf', 'stock'] as const) {
  test(`${surface}: scrolling tracks the current section without rewriting browser history`, async ({
    page,
    browser,
  }, info) => {
    const setup = await fixture(page, surface),
      started = new Date().toISOString(),
      id = surface === 'etf' ? ETF : STOCK,
      target = new URL('/?page=market', ORIGIN);
    target.searchParams.set('market_experiment_scope', surface === 'etf' ? 'fixture' : 'real');
    target.searchParams.set('market_experiment_instrument', id);
    try {
      await page.goto(target.toString(), { waitUntil: 'networkidle' });
      const root = page.locator(surface === 'etf' ? '.published-market' : '.stock-market'),
        chart = page.getByRole('region', {
          name: surface === 'etf' ? '日线走势' : '股票日线走势',
          exact: true,
        }),
        navigation = page.getByRole('navigation', {
          name: surface === 'etf' ? '真实品种本页内容' : '股票本页内容',
          exact: true,
        });
      await expect(root).toBeVisible();
      await expect.poll(async () => (await canvasReading(chart)).blue_pixels).toBeGreaterThan(30);
      const expectedIds =
        surface === 'stock'
          ? [
              'stock-daily',
              'stock-company',
              'stock-financials',
              'stock-distributions',
              'stock-sources',
            ]
          : [
              'real-bars',
              'market-experiment',
              ...((await page.locator('#real-profile').count()) ? ['real-profile'] : []),
              'real-distributions',
              'real-observations',
              'real-sources',
            ];
      await expect(navigation.locator('a')).toHaveCount(expectedIds.length);
      expect(
        await navigation
          .locator('a')
          .evaluateAll((links) => links.map((link) => link.getAttribute('href'))),
      ).toEqual(expectedIds.map((section) => `#${section}`));
      const navGeometry = await navigation.locator('a').evaluateAll((links) =>
        links.map((link) => ({
          href: link.getAttribute('href'),
          height: link.getBoundingClientRect().height,
        })),
      );
      expect(navGeometry.every((link) => link.height >= 44)).toBe(true);
      const baseline = await historyReading(page),
        originalRoot = await root.elementHandle();
      expect(baseline.entry_key).toMatch(/^[0-9a-f-]{36}$/);
      expect(baseline.hash).toBe('');
      expect(
        setup.calls.filter((call) =>
          ['/api/v1/market-summaries', '/api/v1/market-analysis-markers'].includes(call.path),
        ),
      ).toEqual([]);

      const middle = surface === 'stock' ? 'stock-company' : 'market-experiment';
      await page.locator(`#${middle}`).evaluate((element) => {
        const top = element.getBoundingClientRect().top + scrollY,
          margin = Number.parseFloat(getComputedStyle(element).scrollMarginTop) || 0;
        window.scrollTo({ top: top - margin, behavior: 'instant' });
      });
      await expect(navigation.locator('a[aria-current="location"]')).toHaveAttribute(
        'href',
        `#${middle}`,
      );
      const afterMiddle = await historyReading(page);
      expect(afterMiddle).toEqual(baseline);

      const sourceId = surface === 'stock' ? 'stock-sources' : 'real-sources';
      await page.evaluate(() =>
        window.scrollTo({ top: document.documentElement.scrollHeight, behavior: 'instant' }),
      );
      await expect(navigation.locator('a[aria-current="location"]')).toHaveAttribute(
        'href',
        `#${sourceId}`,
      );
      const bottom = await historyReading(page);
      expect(bottom).toEqual(baseline);
      const sourceScreenshot = await captureReading(info, page, 'navigation-sources.png');

      const keyboardId = surface === 'stock' ? 'stock-distributions' : 'real-observations',
        keyboardLink = navigation.locator(`a[href="#${keyboardId}"]`);
      await keyboardLink.focus();
      await expect(keyboardLink).toBeFocused();
      expect(await historyReading(page)).toEqual(baseline);
      await keyboardLink.press('Enter');
      await expect.poll(() => new URL(page.url()).hash).toBe(`#${keyboardId}`);
      await expect.poll(async () => (await historyReading(page)).length).toBe(baseline.length + 1);
      const heading = page.locator(`#${keyboardId}`).getByRole('heading').first();
      await expect
        .poll(() =>
          heading.evaluate((element) => {
            const header = document.querySelector('.site-header')!;
            return element.getBoundingClientRect().top - header.getBoundingClientRect().bottom;
          }),
        )
        .toBeGreaterThanOrEqual(-1);
      await expect
        .poll(() =>
          heading.evaluate(
            (element) =>
              element.getBoundingClientRect().bottom - document.documentElement.clientHeight,
          ),
        )
        .toBeLessThanOrEqual(1);
      const keyboardHistory = await historyReading(page),
        keyboardScreenshot = await captureReading(info, page, 'navigation-keyboard-target.png');
      expect(new URL(keyboardHistory.href).search).toBe(new URL(baseline.href).search);

      // A later reading position updates only aria-current, not the fragment
      // intentionally created by the keyboard's native anchor activation.
      await page.evaluate(() =>
        window.scrollTo({ top: document.documentElement.scrollHeight, behavior: 'instant' }),
      );
      await expect(navigation.locator('a[aria-current="location"]')).toHaveAttribute(
        'href',
        `#${sourceId}`,
      );
      expect(await historyReading(page)).toEqual(keyboardHistory);
      await page.goBack();
      await expect.poll(() => page.url()).toBe(baseline.href);
      await expect
        .poll(async () => (await historyReading(page)).entry_key)
        .toBe(baseline.entry_key);
      expect(await root.evaluate((node, original) => node === original, originalRoot)).toBe(true);
      const geometry = await page.evaluate(() => ({
        client_width: document.documentElement.clientWidth,
        scroll_width: document.documentElement.scrollWidth,
      }));
      expect(geometry.scroll_width).toBeLessThanOrEqual(geometry.client_width + 1);
      await Promise.all(setup.pending);
      await save(info, 'market-reading-navigation-proof.json', {
        contract: 'market-reading-navigation-offline/v1',
        fixture: 'synthetic-public-DTOs-not-live-source-or-service',
        project: info.project.name,
        surface,
        instrument_id: id,
        browser_version: browser.version(),
        viewport: page.viewportSize(),
        engineering_305_not_real_320: info.project.name === 'engineering-305',
        started_at: started,
        finished_at: new Date().toISOString(),
        browser_clock: 'fixed-synthetic-DTO-clock-no-fast-forward-for-scroll',
        sections: expectedIds,
        nav_geometry: navGeometry,
        baseline_history: baseline,
        middle_history: afterMiddle,
        bottom_history: bottom,
        keyboard_history: keyboardHistory,
        returned_history: await historyReading(page),
        same_surface_dom: true,
        source_highlight_at_page_bottom: true,
        keyboard_native_anchor: keyboardId,
        geometry,
        calls: setup.calls,
        expected_optional_failures: setup.expectedFailures,
        expected_assets: Object.fromEntries(setup.expectedAssets),
        asset_downloads: setup.downloads,
        screenshots: [sourceScreenshot, keyboardScreenshot],
        rejected: setup.rejected,
        page_errors: setup.errors,
      });
    } finally {
      await Promise.all(setup.pending);
      expect(setup.rejected).toEqual([]);
      expect(setup.errors).toEqual([]);
      expect(setup.calls.every((call) => call.method === 'GET')).toBe(true);
    }
  });
}

test('stock range and complete raw rows survive a real-stock to TEST-ETF to stock selection roundtrip', async ({
  page,
  browser,
}, info) => {
  const setup = await fixture(page, 'stock'),
    started = new Date().toISOString(),
    target = new URL('/?page=market', ORIGIN);
  target.searchParams.set('market_experiment_scope', 'real');
  target.searchParams.set('market_experiment_instrument', STOCK);
  try {
    await page.goto(target.toString(), { waitUntil: 'networkidle' });
    const stock = page.locator('.stock-market'),
      chart = page.getByRole('region', { name: '股票日线走势', exact: true }),
      directory = page.getByRole('region', { name: '品种目录与自选', exact: true });
    await expect(stock).toBeVisible();
    await expect.poll(async () => (await canvasReading(chart)).blue_pixels).toBeGreaterThan(30);
    expect(
      setup.calls.filter((call) =>
        ['/api/v1/market-summaries', '/api/v1/market-analysis-markers'].includes(call.path),
      ),
    ).toEqual([]);
    await chart.getByRole('button', { name: '1 月', exact: true }).click();
    const rows = chart.locator('.stock-daily-rows'),
      rawDetails = chart
        .locator('details.stock-inline-detail')
        .filter({ hasText: '展开原始日线与昨收口径' });
    await rawDetails.locator(':scope > summary').click();
    await expect(rawDetails).toHaveAttribute('open', '');
    await expect(rows.locator(':scope > li')).toHaveCount(3);
    const originalRows = await rows.locator(':scope > li').allTextContents(),
      originalEvidence = await chart.locator('details.stock-daily-evidence code').allTextContents(),
      preference = await page.evaluate(() =>
        localStorage.getItem('laicai.stock-daily-view.real.v1'),
      );
    expect(preference).toContain('"range":"1m"');
    expect(preference).toContain('"showRows":true');
    const selectedScreenshot = await captureReading(
      info,
      page,
      'stock-preferences-before-selection.png',
    );

    await directory.getByRole('button', { name: '展开品种与自选', exact: true }).click();
    await directory
      .getByRole('button', { name: `查看 工程验收 ETF ${ETF} ${ETF}`, exact: true })
      .click();
    await expect(page.locator('.published-market')).toBeVisible();
    await expect(stock).toHaveCount(0);
    expect(new URL(page.url()).searchParams.get('market_experiment_instrument')).toBe(ETF);
    expect(new URL(page.url()).searchParams.get('market_experiment_scope')).toBe('fixture');
    const etfChart = page.getByRole('region', { name: '日线走势', exact: true });
    await expect.poll(async () => (await canvasReading(etfChart)).blue_pixels).toBeGreaterThan(30);
    await expect(etfChart.getByRole('button', { name: '3 月', exact: true })).toHaveAttribute(
      'aria-pressed',
      'true',
    );
    expect(await page.evaluate(() => localStorage.getItem('laicai.stock-daily-view.real.v1'))).toBe(
      preference,
    );

    await directory.getByRole('button', { name: '展开品种与自选', exact: true }).click();
    await directory.getByRole('button', { name: `查看 贵州茅台 ${STOCK}`, exact: true }).click();
    await expect(stock).toBeVisible();
    await expect(page.locator('.published-market')).toHaveCount(0);
    await expect(chart.getByRole('button', { name: '1 月', exact: true })).toHaveAttribute(
      'aria-pressed',
      'true',
    );
    await expect(rawDetails).toHaveAttribute('open', '');
    await expect(rows.locator(':scope > li')).toHaveCount(3);
    expect(await rows.locator(':scope > li').allTextContents()).toEqual(originalRows);
    expect(await chart.locator('details.stock-daily-evidence code').allTextContents()).toEqual(
      originalEvidence,
    );
    expect(await page.evaluate(() => localStorage.getItem('laicai.stock-daily-view.real.v1'))).toBe(
      preference,
    );
    expect(new URL(page.url()).searchParams.get('market_experiment_instrument')).toBe(STOCK);
    expect(new URL(page.url()).searchParams.get('market_experiment_scope')).toBe('real');
    await expect.poll(async () => (await canvasReading(chart)).blue_pixels).toBeGreaterThan(0);
    const geometry = await page.evaluate(() => ({
      client_width: document.documentElement.clientWidth,
      scroll_width: document.documentElement.scrollWidth,
    }));
    expect(geometry.scroll_width).toBeLessThanOrEqual(geometry.client_width + 1);
    const returnedScreenshot = await captureReading(
      info,
      page,
      'stock-preferences-after-selection.png',
    );
    await Promise.all(setup.pending);
    expect(setup.expectedFailures.length).toBeGreaterThan(0);
    expect(new Set(setup.expectedFailures.map((failure) => failure.path))).toEqual(
      new Set(['/api/v1/market-summaries', '/api/v1/market-analysis-markers']),
    );
    await save(info, 'stock-reading-preferences-proof.json', {
      contract: 'stock-reading-preferences-offline/v1',
      fixture: 'synthetic-public-DTOs-not-live-source-or-service',
      project: info.project.name,
      browser_version: browser.version(),
      viewport: page.viewportSize(),
      engineering_305_not_real_320: info.project.name === 'engineering-305',
      started_at: started,
      finished_at: new Date().toISOString(),
      browser_clock: 'fixed-synthetic-DTO-clock-no-fast-forward-for-selection',
      selections: [STOCK, ETF, STOCK],
      selected_range: '1m',
      details_open: true,
      snapshot_id: stockDailyFixture().snapshot.id,
      receipt_id: stockDailyFixture().receipt.id,
      original_rows: originalRows,
      returned_rows: await rows.locator(':scope > li').allTextContents(),
      original_evidence: originalEvidence,
      returned_evidence: await chart.locator('details.stock-daily-evidence code').allTextContents(),
      preferences_before: preference,
      preferences_after: await page.evaluate(() =>
        localStorage.getItem('laicai.stock-daily-view.real.v1'),
      ),
      geometry,
      calls: setup.calls,
      expected_optional_failures: setup.expectedFailures,
      expected_assets: Object.fromEntries(setup.expectedAssets),
      asset_downloads: setup.downloads,
      screenshots: [selectedScreenshot, returnedScreenshot],
      rejected: setup.rejected,
      page_errors: setup.errors,
    });
  } finally {
    await Promise.all(setup.pending);
    expect(setup.rejected).toEqual([]);
    expect(setup.errors).toEqual([]);
    expect(setup.calls.every((call) => call.method === 'GET')).toBe(true);
  }
});

test('instrument reading positions and passive original evidence survive selection and document reload', async ({
  page,
  browser,
}, info) => {
  const setup = await fixture(page, 'stock'),
    started = new Date().toISOString(),
    target = new URL('/?page=market', ORIGIN),
    documents: string[] = [];
  target.searchParams.set('market_experiment_scope', 'real');
  target.searchParams.set('market_experiment_instrument', STOCK);
  target.hash = 'stock-company';
  page.on('request', (request) => {
    if (request.isNavigationRequest() && request.resourceType() === 'document')
      documents.push(request.url());
  });

  const readingPosition = (sectionId: string) =>
    page.locator(`#${sectionId}`).evaluate((section) => {
      const root = section.closest<HTMLElement>('[data-market-reading-instrument]'),
        header = document.querySelector('.site-header')!.getBoundingClientRect(),
        rect = section.getBoundingClientRect();
      return {
        instrument_id: root?.dataset.marketReadingInstrument,
        scope: root?.dataset.marketReadingScope,
        section_id: section.id,
        offset: header.bottom - rect.top,
        scroll_y: window.scrollY,
      };
    });
  const savedPosition = (identity: string) =>
    page.evaluate((name) => {
      const raw = sessionStorage.getItem('laicai.market-reading-positions.v1');
      const value = raw
        ? (JSON.parse(raw) as {
            version: number;
            items: Record<string, { sectionId: string; offset: number }>;
          })
        : null;
      return value?.items[name] ?? null;
    }, identity);
  const scrollReading = async (sectionId: string, offset: number, identity: string) => {
    // Selecting a published surface can still have a pending App restore. A
    // real reader's input cancels it before this precise position measurement;
    // a bare script scrollTo would not express that user intent.
    await page.evaluate(() => {
      const html = document.documentElement;
      html.dataset.readingUserWheel = 'pending';
      window.addEventListener(
        'wheel',
        (event) => {
          html.dataset.readingUserWheel = event.isTrusted ? 'trusted' : 'untrusted';
        },
        { once: true, passive: true },
      );
    });
    await page.mouse.move(8, page.viewportSize()!.height / 2);
    await page.mouse.wheel(0, 1);
    await expect(page.locator('html')).toHaveAttribute('data-reading-user-wheel', 'trusted');
    await page.locator(`#${sectionId}`).evaluate((section, distance) => {
      const header = document.querySelector('.site-header')!.getBoundingClientRect();
      window.scrollTo({
        top: section.getBoundingClientRect().top + window.scrollY - header.bottom + distance,
        behavior: 'instant',
      });
    }, offset);
    await expect
      .poll(async () => Math.abs((await readingPosition(sectionId)).offset - offset))
      .toBeLessThanOrEqual(2);
    await expect.poll(async () => (await savedPosition(identity))?.sectionId).toBe(sectionId);
    const position = await savedPosition(identity);
    expect(position).not.toBeNull();
    expect(Math.abs(position!.offset - offset)).toBeLessThanOrEqual(2);
    return { actual: await readingPosition(sectionId), saved: position! };
  };
  const disclosureStorage = () =>
    page.evaluate(() => sessionStorage.getItem('laicai.market-disclosures.v1'));

  try {
    await page.goto(target.toString(), { waitUntil: 'networkidle' });
    const stock = page.locator('.stock-market'),
      directory = page.getByRole('region', { name: '品种目录与自选', exact: true }),
      original = stock
        .locator('#stock-sources details.stock-inline-detail')
        .filter({ hasText: '展开原始快照与原始依据' });
    await expect(stock).toBeVisible();
    await expect(page.locator('#stock-company')).toBeVisible();
    await expect(original).not.toHaveAttribute('open', '');
    const originalHistory = await historyReading(page);
    expect(originalHistory.hash).toBe('#stock-company');
    expect(typeof originalHistory.entry_key).toBe('string');
    await page.locator('html').evaluate((node) => {
      node.dataset.readingTestOriginalDocument = 'true';
    });
    const beforeDisclosureCalls = setup.calls.length;
    await original.locator(':scope > summary').click();
    await expect(original).toHaveAttribute('open', '');
    const originalCodes = await original.locator('code').allTextContents();
    expect(originalCodes).toContain(stockProfileFixture().profile.snapshot_id);
    await expect.poll(disclosureStorage).toContain('"stock.original-evidence":true');
    const disclosureBefore = await disclosureStorage(),
      stockReading = await scrollReading('stock-company', 64, `real:${STOCK}`);
    expect(stockReading.actual.instrument_id).toBe(STOCK);
    expect(stockReading.actual.scope).toBe('real');
    expect(await historyReading(page)).toEqual(originalHistory);
    // A passive expansion reads only content already in the admitted profile.
    expect(setup.calls.slice(beforeDisclosureCalls)).toEqual([]);

    await directory.getByRole('button', { name: '展开品种与自选', exact: true }).click();
    await directory
      .getByRole('button', { name: `查看 工程验收 ETF ${ETF} ${ETF}`, exact: true })
      .click();
    await expect(page.locator('.published-market')).toBeVisible();
    await expect(stock).toHaveCount(0);
    const etfHistory = await historyReading(page);
    expect(etfHistory.hash).toBe('');
    expect(etfHistory.length).toBe(originalHistory.length + 1);
    expect(etfHistory.entry_key).not.toBe(originalHistory.entry_key);
    const etfReading = await scrollReading('market-experiment', 32, `fixture:${ETF}`);
    expect(etfReading.actual.instrument_id).toBe(ETF);
    expect(etfReading.actual.scope).toBe('fixture');
    expect(await disclosureStorage()).toBe(disclosureBefore);
    expect(await savedPosition(`real:${STOCK}`)).toEqual(stockReading.saved);

    await directory.getByRole('button', { name: '展开品种与自选', exact: true }).click();
    await directory.getByRole('button', { name: `查看 贵州茅台 ${STOCK}`, exact: true }).click();
    await expect(stock).toBeVisible();
    await expect(page.locator('.published-market')).toHaveCount(0);
    await expect
      .poll(async () =>
        Math.abs((await readingPosition('stock-company')).offset - stockReading.saved.offset),
      )
      .toBeLessThanOrEqual(2);
    await expect(original).toHaveAttribute('open', '');
    expect(await original.locator('code').allTextContents()).toEqual(originalCodes);
    expect(await savedPosition(`fixture:${ETF}`)).toEqual(etfReading.saved);
    const returnedReading = await readingPosition('stock-company'),
      returnedHistory = await historyReading(page);
    expect(returnedHistory.hash).toBe('');
    expect(returnedHistory.length).toBe(originalHistory.length + 2);
    const returnedScreenshot = await captureReading(
      info,
      page,
      'reading-position-returned-stock.png',
    );

    // Traversal has its own entry scroll. Do not conflate it with the explicit
    // instrument selection's section/offset restoration checked above.
    await page.goBack();
    await expect(page.locator('.published-market')).toBeVisible();
    await expect.poll(async () => (await historyReading(page)).href).toBe(etfHistory.href);
    expect((await historyReading(page)).entry_key).toBe(etfHistory.entry_key);
    await page.goBack();
    await expect(stock).toBeVisible();
    await expect.poll(async () => (await historyReading(page)).href).toBe(originalHistory.href);
    const traversedHistory = await historyReading(page);
    expect(traversedHistory.hash).toBe(originalHistory.hash);
    expect(traversedHistory.entry_key).toBe(originalHistory.entry_key);
    expect(traversedHistory.length).toBe(returnedHistory.length);
    await expect(original).toHaveAttribute('open', '');
    expect(await original.locator('code').allTextContents()).toEqual(originalCodes);
    expect(await disclosureStorage()).toBe(disclosureBefore);

    await expect(page.locator('html')).toHaveAttribute(
      'data-reading-test-original-document',
      'true',
    );
    await page.reload({ waitUntil: 'networkidle' });
    await expect(stock).toBeVisible();
    await expect(page.locator('html')).not.toHaveAttribute(
      'data-reading-test-original-document',
      'true',
    );
    await expect(original).toHaveAttribute('open', '');
    expect(await original.locator('code').allTextContents()).toEqual(originalCodes);
    expect(await disclosureStorage()).toBe(disclosureBefore);
    const reloadedHistory = await historyReading(page);
    expect(reloadedHistory).toEqual(traversedHistory);
    expect(documents).toHaveLength(2);
    const documentUrl = (value: string) => {
      const url = new URL(value);
      url.hash = '';
      return url.toString();
    };
    expect(documents.map(documentUrl)).toEqual([
      documentUrl(target.toString()),
      documentUrl(traversedHistory.href),
    ]);
    await original.locator(':scope > summary').scrollIntoViewIfNeeded();
    const reloadedScreenshot = await captureReading(
      info,
      page,
      'reading-disclosure-after-document-reload.png',
    );
    await Promise.all(setup.pending);
    const geometry = await page.evaluate(() => ({
      client_width: document.documentElement.clientWidth,
      scroll_width: document.documentElement.scrollWidth,
    }));
    expect(geometry.scroll_width).toBeLessThanOrEqual(geometry.client_width + 1);
    expect(
      setup.calls.filter(
        (call) =>
          call.path.endsWith('/stock-distributions') ||
          new URLSearchParams(call.query).has('cursor'),
      ),
    ).toEqual([]);
    await save(info, 'market-reading-position-disclosure-proof.json', {
      contract: 'market-reading-position-disclosure-offline/v1',
      fixture: 'synthetic-public-DTOs-not-live-source-or-service',
      project: info.project.name,
      browser_version: browser.version(),
      viewport: page.viewportSize(),
      engineering_305_not_real_320: info.project.name === 'engineering-305',
      started_at: started,
      finished_at: new Date().toISOString(),
      browser_clock: 'fixed-synthetic-DTO-clock-no-fast-forward-for-reading',
      selections: [STOCK, ETF, STOCK],
      stock_reading: stockReading,
      etf_reading: etfReading,
      returned_reading: returnedReading,
      original_history: originalHistory,
      returned_history: returnedHistory,
      traversed_history: traversedHistory,
      reloaded_history: reloadedHistory,
      document_requests: documents,
      original_evidence: originalCodes,
      reloaded_evidence: await original.locator('code').allTextContents(),
      disclosure_before: disclosureBefore,
      disclosure_after_reload: await disclosureStorage(),
      geometry,
      calls: setup.calls,
      expected_optional_failures: setup.expectedFailures,
      expected_assets: Object.fromEntries(setup.expectedAssets),
      asset_downloads: setup.downloads,
      screenshots: [returnedScreenshot, reloadedScreenshot],
      rejected: setup.rejected,
      page_errors: setup.errors,
    });
  } finally {
    await Promise.all(setup.pending);
    expect(setup.rejected).toEqual([]);
    expect(setup.errors).toEqual([]);
    expect(setup.calls.every((call) => call.method === 'GET')).toBe(true);
  }
});

async function fragmentBrowserState(page: Page) {
  const history = await historyReading(page),
    document = await page.evaluate(() => {
      const entries = performance.getEntriesByType('navigation');
      return {
        ready_state: window.document.readyState,
        navigation: {
          count: entries.length,
          type: (entries[0] as PerformanceNavigationTiming | undefined)?.type,
        },
        focus: {
          tag: window.document.activeElement?.tagName,
          id: window.document.activeElement?.id,
          label: window.document.activeElement?.getAttribute('aria-label'),
        },
      };
    });
  expect(document.navigation.count).toBeGreaterThan(0);
  expect(document.navigation.type).toMatch(/^(navigate|reload|back_forward)$/);
  return { ...history, ...document };
}

function expectFragmentStateUnchanged(
  before: Awaited<ReturnType<typeof fragmentBrowserState>>,
  after: Awaited<ReturnType<typeof fragmentBrowserState>>,
  surface: Surface,
) {
  expect(after.hash).toBe(before.hash);
  expect(after.length).toBe(before.length);
  expect(after.entry_key).toBe(before.entry_key);
  expect(after.focus).toEqual(before.focus);
  const from = new URL(before.href),
    to = new URL(after.href),
    metadata: Record<string, string> = {
      market_observation_instrument: surface === 'stock' ? STOCK : ETF,
      market_observation_scope: surface === 'stock' ? 'real' : 'fixture',
      market_observation_kind: 'fixed',
    };
  expect(to.origin).toBe(from.origin);
  expect(to.pathname).toBe(from.pathname);
  for (const [key, value] of from.searchParams)
    expect(to.searchParams.getAll(key)).toEqual([value]);
  // The existing initial fixed-choice effect may seal these three fields with
  // replaceState. It may not add arbitrary selections or a new history entry.
  for (const [key, value] of to.searchParams) {
    if (!from.searchParams.has(key)) {
      expect(Object.hasOwn(metadata, key)).toBe(true);
      expect(value).toBe(metadata[key]);
      expect(to.searchParams.getAll(key)).toHaveLength(1);
    }
  }
}

async function fragmentGeometry(page: Page, id: string) {
  return page.locator(`#${id}`).evaluate((element) => {
    const section = element as HTMLElement,
      rect = section.getBoundingClientRect(),
      header = document.querySelector('.site-header')!.getBoundingClientRect(),
      margin = Number.parseFloat(getComputedStyle(section).scrollMarginTop) || 0,
      maximum = Math.max(0, document.documentElement.scrollHeight - window.innerHeight),
      desired = rect.top + window.scrollY - margin,
      expected = Math.max(0, Math.min(desired, maximum)),
      root = section.closest<HTMLElement>('[data-market-reading-instrument]');
    return {
      instrument_id: root?.dataset.marketReadingInstrument,
      scope: root?.dataset.marketReadingScope,
      section_id: section.id,
      section_top: rect.top,
      heading_top: section.querySelector('h2')!.getBoundingClientRect().top,
      header_bottom: header.bottom,
      scroll_margin_top: margin,
      scroll_y: window.scrollY,
      maximum_scroll: maximum,
      desired_scroll: desired,
      expected_scroll: expected,
      error: Math.abs(window.scrollY - expected),
      native_end_clamp: desired > maximum,
    };
  });
}

for (const surface of ['stock', 'etf'] as const) {
  test(`${surface}: cold fragment waits for absent asynchronous content on initial load and document reload`, async ({
    page,
    browser,
  }, info) => {
    const setup = await fixture(page, surface, 'date-only'),
      target = new URL('/?page=market', ORIGIN),
      id = surface === 'stock' ? STOCK : ETF,
      scope = surface === 'stock' ? 'real' : 'fixture',
      section = surface === 'stock' ? 'stock-financials' : 'real-sources',
      read = surface === 'stock' ? 'stock-profile' : 'etf-overview',
      documents: string[] = [],
      stages: unknown[] = [],
      screenshots: Awaited<ReturnType<typeof captureReading>>[] = [],
      started = new Date().toISOString();
    target.searchParams.set('market_experiment_scope', scope);
    target.searchParams.set('market_experiment_instrument', id);
    target.hash = section;
    page.on('request', (request) => {
      if (request.isNavigationRequest() && request.resourceType() === 'document')
        documents.push(request.url());
    });
    let firstDocument: string | null = null;
    try {
      for (const stage of ['cold', 'reload'] as const) {
        const held = setup.holdNext(read);
        if (stage === 'cold') await page.goto(target.toString(), { waitUntil: 'domcontentloaded' });
        else await page.reload({ waitUntil: 'domcontentloaded' });
        await page.waitForLoadState('load');
        await held.requested;
        await expect(page.locator(`#${section}`)).toHaveCount(0);
        const before = await fragmentBrowserState(page);
        expect(before.ready_state).toBe('complete');
        expect(before.navigation.type).toBe(stage === 'cold' ? 'navigate' : 'reload');
        expect(before.hash).toBe(`#${section}`);
        expect(typeof before.entry_key).toBe('string');
        const documentId = await page.locator('html').evaluate((html) => {
          // A fresh document does not inherit this DOM-only witness, unlike
          // the intentionally retained session preferences and history key.
          if (html.dataset.fragmentTestDocument)
            throw new Error('Fixture document witness unexpectedly retained');
          const value = crypto.randomUUID();
          html.dataset.fragmentTestDocument = value;
          return value;
        });
        if (stage === 'cold') firstDocument = documentId;
        else expect(documentId).not.toBe(firstDocument);
        // Fetches do not block the document load event. The native initial
        // fragment lookup therefore completes while this anchor is absent.
        held.release();
        await expect(page.locator(`#${section}`)).toBeVisible();
        await page.waitForLoadState('networkidle');
        await expect
          .poll(async () => (await fragmentGeometry(page, section)).error)
          .toBeLessThanOrEqual(2);
        const geometry = await fragmentGeometry(page, section),
          after = await fragmentBrowserState(page);
        expect(geometry.instrument_id).toBe(id);
        expect(geometry.scope).toBe(scope);
        expect(geometry.scroll_margin_top).toBeGreaterThan(0);
        expect(geometry.heading_top).toBeGreaterThanOrEqual(geometry.header_bottom - 1);
        expect(geometry.expected_scroll).toBeGreaterThan(0);
        if (!geometry.native_end_clamp)
          expect(Math.abs(geometry.section_top - geometry.scroll_margin_top)).toBeLessThanOrEqual(
            2,
          );
        expectFragmentStateUnchanged(before, after, surface);
        screenshots.push(await captureReading(info, page, `cold-fragment-${stage}.png`));
        stages.push({
          stage,
          document_id: documentId,
          anchor_absent_after_load: true,
          before,
          after,
          geometry,
        });
      }
      expect(documents).toHaveLength(2);
      const documentUrl = (value: string) => {
        const url = new URL(value);
        url.hash = '';
        return url.toString();
      };
      expect(documentUrl(documents[0])).toBe(documentUrl(target.toString()));
      expect(documentUrl(documents[1])).toBe(documentUrl((await historyReading(page)).href));
      expect(setup.calls.filter((call) => new URLSearchParams(call.query).has('cursor'))).toEqual(
        [],
      );
      await Promise.all(setup.pending);
      await save(info, 'cold-fragment-proof.json', {
        contract: 'market-cold-fragment-offline/v1',
        fixture: 'synthetic-public-DTOs-not-live-source-or-service',
        surface,
        project: info.project.name,
        browser_version: browser.version(),
        viewport: page.viewportSize(),
        engineering_305_not_real_320: info.project.name === 'engineering-305',
        started_at: started,
        finished_at: new Date().toISOString(),
        browser_clock:
          'fixture-Date-Proxy-only-native-performance-and-timers-no-fast-forward-for-fragments',
        document_requests: documents,
        stages,
        calls: setup.calls,
        expected_assets: Object.fromEntries(setup.expectedAssets),
        asset_downloads: setup.downloads,
        screenshots,
        rejected: setup.rejected,
        page_errors: setup.errors,
      });
    } finally {
      setup.releaseHeld();
      await Promise.all(setup.pending);
      expect(setup.rejected).toEqual([]);
      expect(setup.errors).toEqual([]);
      expect(setup.calls.every((call) => call.method === 'GET')).toBe(true);
    }
  });
}

test('stock: cold fragment cancellation and withdrawn content never cause a delayed jump or forced top', async ({
  page,
  browser,
}, info) => {
  const setup = await fixture(page, 'stock', 'date-only'),
    target = new URL('/?page=market', ORIGIN),
    started = new Date().toISOString(),
    section = 'stock-financials',
    documents: string[] = [];
  target.searchParams.set('market_experiment_scope', 'real');
  target.searchParams.set('market_experiment_instrument', STOCK);
  target.hash = section;
  page.on('request', (request) => {
    if (request.isNavigationRequest() && request.resourceType() === 'document')
      documents.push(request.url());
  });
  try {
    const held = setup.holdNext('stock-profile');
    await page.goto(target.toString(), { waitUntil: 'domcontentloaded' });
    await page.waitForLoadState('load');
    await held.requested;
    await expect(page.locator(`#${section}`)).toHaveCount(0);
    const chart = page.getByRole('region', { name: '股票日线走势', exact: true });
    await expect.poll(async () => (await canvasReading(chart)).blue_pixels).toBeGreaterThan(0);
    const beforeCancel = await fragmentBrowserState(page);
    expect(beforeCancel.ready_state).toBe('complete');
    await page.mouse.move(8, page.viewportSize()!.height / 2);
    await page.mouse.wheel(0, 160);
    await expect.poll(() => page.evaluate(() => window.scrollY)).toBeGreaterThan(0);
    const inputScroll = await page.evaluate(() => window.scrollY);
    held.release();
    await expect(page.locator(`#${section}`)).toBeVisible();
    await page.waitForLoadState('networkidle');
    const afterArrival = await fragmentGeometry(page, section);
    // Normal browser scroll anchoring may adjust a viewport as data arrives;
    // it must not be mistaken for the deep pending fragment restoration.
    expect(afterArrival.expected_scroll - afterArrival.scroll_y).toBeGreaterThan(100);
    await page.waitForTimeout(5250); // Real time beyond App's fixed five-second owner.
    const afterDeadline = await fragmentGeometry(page, section),
      cancelledState = await fragmentBrowserState(page);
    expect(Math.abs(afterDeadline.scroll_y - afterArrival.scroll_y)).toBeLessThanOrEqual(2);
    expect(afterDeadline.error).toBeGreaterThan(100);
    expectFragmentStateUnchanged(beforeCancel, cancelledState, 'stock');
    const cancelledScreenshot = await captureReading(info, page, 'cold-fragment-cancelled.png');

    const withdrawn = setup.holdNext('stock-profile', 403);
    await page.reload({ waitUntil: 'domcontentloaded' });
    await page.waitForLoadState('load');
    await withdrawn.requested;
    await expect(page.locator(`#${section}`)).toHaveCount(0);
    await expect.poll(async () => (await canvasReading(chart)).blue_pixels).toBeGreaterThan(0);
    // Model a retained nonzero reading viewport without wheel/key/pointer,
    // leaving this separate missing-target intent uncancelled by user input.
    await page.evaluate(() => window.scrollTo({ top: 180, behavior: 'instant' }));
    await expect.poll(() => page.evaluate(() => window.scrollY)).toBeGreaterThan(0);
    const beforeWithdrawal = await fragmentBrowserState(page);
    expect(beforeWithdrawal.ready_state).toBe('complete');
    const deniedResponse = page.waitForResponse((response) => {
      const url = new URL(response.url());
      return (
        response.request().method() === 'GET' &&
        url.origin === ORIGIN &&
        decodeURIComponent(url.pathname) === `/api/v1/instruments/${STOCK}/stock-profile` &&
        exactQuery(url, {}) &&
        response.status() === 403
      );
    });
    withdrawn.release();
    await deniedResponse;
    await expect(
      page.getByText('股票资料展示权限已撤回；本页不再展示已收取的资料。', { exact: true }),
    ).toBeVisible();
    // The reader rejects 403 at the response headers without consuming the
    // error body. Chromium's fulfilled error response can consequently retain
    // a pending body in the trace: global networkidle is not this UI's signal.
    // Require the precise HTTP denial and rendered withdrawal instead; the
    // unchanged real five-second observation below still guards late jumps.
    await expect(page.locator(`#${section}`)).toHaveCount(0);
    const withdrawnScroll = await page.evaluate(() => window.scrollY);
    expect(withdrawnScroll).toBeGreaterThan(0);
    await page.waitForTimeout(5250);
    const finalScroll = await page.evaluate(() => window.scrollY),
      withdrawnState = await fragmentBrowserState(page);
    expect(finalScroll).toBeGreaterThan(0);
    expect(Math.abs(finalScroll - withdrawnScroll)).toBeLessThanOrEqual(2);
    await expect(page.locator('#stock-company, #stock-financials')).toHaveCount(0);
    await expect.poll(async () => (await canvasReading(chart)).blue_pixels).toBeGreaterThan(0);
    expectFragmentStateUnchanged(beforeWithdrawal, withdrawnState, 'stock');
    expect(documents).toHaveLength(2);
    expect(setup.calls.filter((call) => call.status === 403)).toEqual([
      {
        path: `/api/v1/instruments/${STOCK}/stock-profile`,
        query: '',
        method: 'GET',
        phase: 'market',
        status: 403,
      },
    ]);
    expect(
      setup.calls.filter(
        (call) =>
          call.path.endsWith('/stock-distributions') ||
          new URLSearchParams(call.query).has('cursor'),
      ),
    ).toEqual([]);
    const withdrawnScreenshot = await captureReading(info, page, 'cold-fragment-withdrawn.png');
    await Promise.all(setup.pending);
    await save(info, 'cold-fragment-cancellation-proof.json', {
      contract: 'market-cold-fragment-cancellation-offline/v1',
      fixture: 'synthetic-public-DTOs-not-live-source-or-service',
      project: info.project.name,
      browser_version: browser.version(),
      viewport: page.viewportSize(),
      engineering_305_not_real_320: info.project.name === 'engineering-305',
      started_at: started,
      finished_at: new Date().toISOString(),
      browser_clock:
        'fixture-Date-Proxy-only-native-performance-and-real-five-second-deadline-waits',
      cancellation: {
        input: 'actual-wheel',
        input_scroll: inputScroll,
        before: beforeCancel,
        after_arrival: afterArrival,
        after_deadline: afterDeadline,
        after: cancelledState,
      },
      withdrawal: {
        status: 403,
        synchronization: 'exact-403-response-and-rendered-withdrawal',
        viewport_setup: 'explicit-nonzero-scroll-without-cancelling-input',
        before: beforeWithdrawal,
        after: withdrawnState,
        initial_scroll: withdrawnScroll,
        final_scroll: finalScroll,
      },
      document_requests: documents,
      calls: setup.calls,
      expected_assets: Object.fromEntries(setup.expectedAssets),
      asset_downloads: setup.downloads,
      screenshots: [cancelledScreenshot, withdrawnScreenshot],
      rejected: setup.rejected,
      page_errors: setup.errors,
    });
  } finally {
    setup.releaseHeld();
    await Promise.all(setup.pending);
    expect(setup.rejected).toEqual([]);
    expect(setup.errors).toEqual([]);
    expect(setup.calls.every((call) => call.method === 'GET')).toBe(true);
  }
});

test('stock: cold fragment reload preserves a later read in the same bound history entry', async ({
  page,
  browser,
}, info) => {
  const setup = await fixture(page, 'stock', 'date-only'),
    target = new URL('/?page=market', ORIGIN),
    section = 'stock-financials',
    started = new Date().toISOString(),
    documents: string[] = [];
  target.searchParams.set('market_experiment_scope', 'real');
  target.searchParams.set('market_experiment_instrument', STOCK);
  target.hash = section;
  page.on('request', (request) => {
    if (request.isNavigationRequest() && request.resourceType() === 'document')
      documents.push(request.url());
  });
  const entryReading = () =>
    page.evaluate(() => ({
      entry_id: window.history.state?.laicaiEntryId as unknown,
      scroll_key: window.history.state?.laicaiEntryScrollKey as unknown,
      saved_scroll: window.history.state?.laicaiEntryScroll as unknown,
      actual_scroll: window.scrollY,
    }));
  try {
    const cold = setup.holdNext('stock-profile');
    await page.goto(target.toString(), { waitUntil: 'domcontentloaded' });
    await page.waitForLoadState('load');
    await cold.requested;
    await expect(page.locator(`#${section}`)).toHaveCount(0);
    const coldBefore = await fragmentBrowserState(page);
    expect(coldBefore.ready_state).toBe('complete');
    cold.release();
    await expect(page.locator(`#${section}`)).toBeVisible();
    await page.waitForLoadState('networkidle');
    await expect
      .poll(async () => (await fragmentGeometry(page, section)).error)
      .toBeLessThanOrEqual(2);
    const coldGeometry = await fragmentGeometry(page, section),
      coldAfter = await fragmentBrowserState(page);
    expect(coldGeometry.heading_top).toBeGreaterThanOrEqual(coldGeometry.header_bottom - 1);
    expectFragmentStateUnchanged(coldBefore, coldAfter, 'stock');

    // Keep the old fragment in this exact entry, but deliberately read farther
    // down. This is actual input, not an injected preference or history row.
    await page.mouse.move(8, page.viewportSize()!.height / 2);
    await page.mouse.wheel(0, 260);
    await expect
      .poll(async () => (await entryReading()).actual_scroll - coldGeometry.scroll_y)
      .toBeGreaterThanOrEqual(100);
    let lastScroll = -1,
      stableReadings = 0;
    await expect
      .poll(
        async () => {
          const entry = await entryReading();
          const bound =
            typeof entry.entry_id === 'string' &&
            entry.scroll_key === entry.entry_id &&
            typeof entry.saved_scroll === 'number' &&
            Number.isFinite(entry.saved_scroll) &&
            Math.abs(entry.saved_scroll - entry.actual_scroll) <= 2;
          stableReadings =
            bound && Math.abs(entry.actual_scroll - lastScroll) <= 0.5 ? stableReadings + 1 : 0;
          lastScroll = entry.actual_scroll;
          return stableReadings >= 2;
        },
        { intervals: [100] },
      )
      .toBe(true);
    const readEntry = await entryReading(),
      readHistory = await fragmentBrowserState(page),
      readGeometry = await fragmentGeometry(page, section);
    expect(readGeometry.error).toBeGreaterThanOrEqual(100);
    expectFragmentStateUnchanged(coldAfter, readHistory, 'stock');
    const beforeScreenshot = await captureReading(info, page, 'fragment-entry-before-reload.png'),
      originalDocument = await page.locator('html').evaluate((html) => {
        const value = crypto.randomUUID();
        html.dataset.fragmentEntryDocument = value;
        return value;
      });

    const reloading = setup.holdNext('stock-profile');
    await page.reload({ waitUntil: 'domcontentloaded' });
    await page.waitForLoadState('load');
    await reloading.requested;
    await expect(page.locator(`#${section}`)).toHaveCount(0);
    await expect(page.locator('html')).not.toHaveAttribute(
      'data-fragment-entry-document',
      originalDocument,
    );
    const reloadBefore = await fragmentBrowserState(page),
      pendingEntry = await entryReading(),
      navigationType = await page.evaluate(
        () => (performance.getEntriesByType('navigation')[0] as PerformanceNavigationTiming).type,
      );
    expect(reloadBefore.ready_state).toBe('complete');
    expect(navigationType).toBe('reload');
    expectFragmentStateUnchanged(readHistory, reloadBefore, 'stock');
    reloading.release();
    await expect(page.locator(`#${section}`)).toBeVisible();
    await page.waitForLoadState('networkidle');
    await expect
      .poll(async () => Math.abs((await entryReading()).actual_scroll - readEntry.actual_scroll))
      .toBeLessThanOrEqual(2);
    const finalEntry = await entryReading(),
      finalHistory = await fragmentBrowserState(page),
      finalGeometry = await fragmentGeometry(page, section);
    expect(finalEntry.entry_id).toBe(readEntry.entry_id);
    expect(finalEntry.scroll_key).toBe(readEntry.entry_id);
    expect(typeof finalEntry.saved_scroll).toBe('number');
    expect(
      Math.abs((finalEntry.saved_scroll as number) - readEntry.actual_scroll),
    ).toBeLessThanOrEqual(2);
    expect(finalGeometry.error).toBeGreaterThanOrEqual(100);
    expectFragmentStateUnchanged(reloadBefore, finalHistory, 'stock');
    expectFragmentStateUnchanged(readHistory, finalHistory, 'stock');
    expect(documents).toHaveLength(2);
    const withoutFragment = (value: string) => {
      const url = new URL(value);
      url.hash = '';
      return url.toString();
    };
    expect(documents.map(withoutFragment)).toEqual([
      withoutFragment(target.toString()),
      withoutFragment(readHistory.href),
    ]);
    expect(
      setup.calls.filter((call) => call.path.endsWith('/stock-profile')).map((call) => call.status),
    ).toEqual([200, 200]);
    expect(
      setup.calls.filter(
        (call) =>
          call.path.endsWith('/stock-distributions') ||
          new URLSearchParams(call.query).has('cursor'),
      ),
    ).toEqual([]);
    const afterScreenshot = await captureReading(info, page, 'fragment-entry-after-reload.png');
    await Promise.all(setup.pending);
    await save(info, 'cold-fragment-entry-reload-proof.json', {
      contract: 'market-cold-fragment-entry-reload-offline/v1',
      fixture: 'synthetic-public-DTOs-not-live-source-or-service',
      project: info.project.name,
      browser_version: browser.version(),
      viewport: page.viewportSize(),
      engineering_305_not_real_320: info.project.name === 'engineering-305',
      started_at: started,
      finished_at: new Date().toISOString(),
      browser_clock:
        'fixture-Date-Proxy-only-native-performance-and-timers-no-fast-forward-for-entry-reload',
      navigation_type: navigationType,
      document_requests: documents,
      cold: { before: coldBefore, after: coldAfter, geometry: coldGeometry },
      user_input: 'actual-wheel',
      read: { history: readHistory, entry: readEntry, geometry: readGeometry },
      pending_reload: { history: reloadBefore, entry: pendingEntry },
      final: { history: finalHistory, entry: finalEntry, geometry: finalGeometry },
      calls: setup.calls,
      expected_assets: Object.fromEntries(setup.expectedAssets),
      asset_downloads: setup.downloads,
      screenshots: [beforeScreenshot, afterScreenshot],
      rejected: setup.rejected,
      page_errors: setup.errors,
    });
  } finally {
    setup.releaseHeld();
    await Promise.all(setup.pending);
    expect(setup.rejected).toEqual([]);
    expect(setup.errors).toEqual([]);
    expect(setup.calls.every((call) => call.method === 'GET')).toBe(true);
  }
});

function unfragmentedSubject(surface: Surface) {
  return {
    id: surface === 'stock' ? STOCK : ETF,
    scope: surface === 'stock' ? 'real' : 'fixture',
    section: surface === 'stock' ? 'stock-company' : 'market-experiment',
    pendingSelector:
      surface === 'stock'
        ? '#stock-company'
        : `.published-market[data-market-reading-instrument="${ETF}"] #market-experiment`,
    read: (surface === 'stock' ? 'stock-profile' : 'etf-overview') as GatedRead,
    chart: surface === 'stock' ? '股票日线走势' : '日线走势',
  };
}

function unfragmentedUrl(surface: Surface, reverse = false, fragment = '') {
  const subject = unfragmentedSubject(surface),
    url = new URL('/', ORIGIN),
    entries: [string, string][] = [
      ['page', 'market'],
      ['market_experiment_scope', subject.scope],
      ['market_experiment_instrument', subject.id],
    ];
  // Reordering these same three allowed fields creates a real new navigation
  // without adding a test-only query parameter or borrowing a history entry.
  for (const [key, value] of reverse ? entries.toReversed() : entries)
    url.searchParams.set(key, value);
  url.hash = fragment;
  return url;
}

async function unfragmentedWheel(page: Page, delta: number) {
  await page.evaluate(() => {
    const html = document.documentElement;
    html.dataset.unfragmentedUserWheel = 'pending';
    window.addEventListener(
      'wheel',
      (event) => {
        html.dataset.unfragmentedUserWheel = event.isTrusted ? 'trusted' : 'untrusted';
      },
      { once: true, passive: true },
    );
  });
  await page.mouse.move(8, page.viewportSize()!.height / 2);
  await page.mouse.wheel(0, delta);
  await expect(page.locator('html')).toHaveAttribute('data-unfragmented-user-wheel', 'trusted');
}

async function unfragmentedPosition(page: Page, surface: Surface, offset = 48) {
  return page.locator(`#${unfragmentedSubject(surface).section}`).evaluate((section, distance) => {
    const rect = section.getBoundingClientRect(),
      header = document.querySelector('.site-header')!.getBoundingClientRect(),
      maximum = Math.max(0, document.documentElement.scrollHeight - window.innerHeight),
      desired = rect.top + window.scrollY + distance - header.bottom,
      expected = Math.max(0, Math.min(desired, maximum));
    return {
      section_id: section.id,
      section_top: rect.top,
      offset: header.bottom - rect.top,
      scroll_y: window.scrollY,
      expected_scroll: expected,
      maximum_scroll: maximum,
      desired_scroll: desired,
      error: Math.abs(window.scrollY - expected),
    };
  }, offset);
}

async function unfragmentedEntry(page: Page, surface: Surface) {
  const subject = unfragmentedSubject(surface);
  return page.evaluate((identity) => {
    const raw = sessionStorage.getItem('laicai.market-reading-positions.v1'),
      saved = raw
        ? (JSON.parse(raw) as {
            version: number;
            items: Record<string, { sectionId: string; offset: number }>;
          })
        : null;
    return {
      entry_id: window.history.state?.laicaiEntryId as unknown,
      scroll_key: window.history.state?.laicaiEntryScrollKey as unknown,
      saved_scroll: window.history.state?.laicaiEntryScroll as unknown,
      actual_scroll: window.scrollY,
      locator: saved?.items[identity] ?? null,
    };
  }, `${subject.scope}:${subject.id}`);
}

function unfragmentedEvidence(page: Page, surface: Surface) {
  return surface === 'stock'
    ? page.locator('#stock-sources details.stock-inline-detail').filter({
        hasText: '展开原始快照与原始依据',
      })
    : page.locator('#published-provenance');
}

async function expectUnfragmentedEvidence(page: Page, surface: Surface, codes?: string[]) {
  const evidence = unfragmentedEvidence(page, surface);
  if (surface === 'stock') await expect(evidence).toHaveAttribute('open', '');
  else
    await expect(page.getByRole('button', { name: '收起来源', exact: true })).toHaveAttribute(
      'aria-expanded',
      'true',
    );
  const current = await evidence.locator('code').allTextContents();
  expect(current.length).toBeGreaterThan(0);
  if (codes) expect(current).toEqual(codes);
  return current;
}

async function unfragmentedReady(page: Page, surface: Surface) {
  const subject = unfragmentedSubject(surface);
  await expect(page.locator(subject.pendingSelector)).toBeVisible();
  await expect(page.locator(`#${subject.section}`)).toBeVisible();
  await expect
    .poll(
      async () =>
        (await canvasReading(page.getByRole('region', { name: subject.chart, exact: true })))
          .blue_pixels,
    )
    .toBeGreaterThan(0);
  await page.waitForLoadState('networkidle');
}

async function readUnfragmented(page: Page, surface: Surface) {
  const subject = unfragmentedSubject(surface);
  await unfragmentedReady(page, surface);
  if (surface === 'stock')
    await unfragmentedEvidence(page, surface).locator(':scope > summary').click();
  else await page.getByRole('button', { name: '展开来源', exact: true }).click();
  const codes = await expectUnfragmentedEvidence(page, surface),
    geometry = await unfragmentedPosition(page, surface);
  expect(geometry.desired_scroll).toBeLessThanOrEqual(geometry.maximum_scroll);
  await unfragmentedWheel(page, geometry.expected_scroll - geometry.scroll_y);
  await expect
    .poll(async () => (await unfragmentedPosition(page, surface)).error)
    .toBeLessThanOrEqual(2);
  let previous = -1,
    stable = 0;
  await expect
    .poll(
      async () => {
        const entry = await unfragmentedEntry(page, surface),
          bound =
            typeof entry.entry_id === 'string' &&
            entry.scroll_key === entry.entry_id &&
            typeof entry.saved_scroll === 'number' &&
            Number.isFinite(entry.saved_scroll) &&
            Math.abs(entry.saved_scroll - entry.actual_scroll) <= 2 &&
            entry.locator?.sectionId === subject.section &&
            Math.abs(entry.locator.offset - 48) <= 2;
        stable = bound && Math.abs(previous - entry.actual_scroll) <= 0.5 ? stable + 1 : 0;
        previous = entry.actual_scroll;
        return stable >= 2;
      },
      { intervals: [100] },
    )
    .toBe(true);
  const history = await fragmentBrowserState(page);
  expect(history.hash).toBe('');
  return {
    codes,
    history,
    entry: await unfragmentedEntry(page, surface),
    geometry: await unfragmentedPosition(page, surface),
  };
}

for (const surface of ['stock', 'etf'] as const) {
  test(`${surface}: unfragmented reload keeps its read entry and a new navigation restores only the matching locator`, async ({
    page,
    browser,
  }, info) => {
    const setup = await fixture(page, surface, 'date-only'),
      subject = unfragmentedSubject(surface),
      documents: string[] = [],
      started = new Date().toISOString();
    page.on('request', (request) => {
      if (request.isNavigationRequest() && request.resourceType() === 'document')
        documents.push(request.url());
    });
    try {
      const first = setup.holdNext(subject.read);
      await page.goto(unfragmentedUrl(surface).toString(), { waitUntil: 'domcontentloaded' });
      await page.waitForLoadState('load');
      await first.requested;
      await expect(page.locator(subject.pendingSelector)).toHaveCount(0);
      const initial = await fragmentBrowserState(page);
      expect(initial.hash).toBe('');
      expect(initial.navigation.type).toBe('navigate');
      first.release();
      // A fresh document with no reading evidence is not expected to jump.
      const reading = await readUnfragmented(page, surface),
        originalDocument = await page.locator('html').evaluate((html) => {
          const value = crypto.randomUUID();
          html.dataset.unfragmentedDocument = value;
          return value;
        });
      const reloading = setup.holdNext(subject.read);
      await page.reload({ waitUntil: 'domcontentloaded' });
      await page.waitForLoadState('load');
      await reloading.requested;
      await expect(page.locator(subject.pendingSelector)).toHaveCount(0);
      await expect(page.locator('html')).not.toHaveAttribute(
        'data-unfragmented-document',
        originalDocument,
      );
      const reloadBefore = await fragmentBrowserState(page),
        pendingReload = await unfragmentedEntry(page, surface);
      expect(reloadBefore.ready_state).toBe('complete');
      expect(reloadBefore.navigation.type).toBe('reload');
      expect(pendingReload.entry_id).toBe(reading.entry.entry_id);
      expect(pendingReload.scroll_key).toBe(reading.entry.entry_id);
      // A real new document naturally resets DOM focus. Keep this entry's
      // location/identity here, then separately require restoration not to
      // steal that new document's focus below.
      expect(reloadBefore.href).toBe(reading.history.href);
      expect(reloadBefore.hash).toBe(reading.history.hash);
      expect(reloadBefore.length).toBe(reading.history.length);
      expect(reloadBefore.entry_key).toBe(reading.history.entry_key);
      reloading.release();
      await unfragmentedReady(page, surface);
      await expectUnfragmentedEvidence(page, surface, reading.codes);
      await expect
        .poll(async () =>
          Math.abs(
            (await unfragmentedEntry(page, surface)).actual_scroll - reading.entry.actual_scroll,
          ),
        )
        .toBeLessThanOrEqual(2);
      const reloaded = {
        history: await fragmentBrowserState(page),
        entry: await unfragmentedEntry(page, surface),
        geometry: await unfragmentedPosition(page, surface),
      };
      expect(reloaded.entry.entry_id).toBe(reading.entry.entry_id);
      expect(reloaded.entry.scroll_key).toBe(reading.entry.entry_id);
      expect(
        Math.abs((reloaded.entry.saved_scroll as number) - reading.entry.actual_scroll),
      ).toBeLessThanOrEqual(2);
      expectFragmentStateUnchanged(reloadBefore, reloaded.history, surface);
      const reloadScreenshot = await captureReading(
        info,
        page,
        'unfragmented-reloaded-reading.png',
      );

      const navigating = setup.holdNext(subject.read);
      await page.goto(unfragmentedUrl(surface, true).toString(), { waitUntil: 'domcontentloaded' });
      await page.waitForLoadState('load');
      await navigating.requested;
      await expect(page.locator(subject.pendingSelector)).toHaveCount(0);
      const navigateBefore = await fragmentBrowserState(page),
        pendingNavigate = await unfragmentedEntry(page, surface);
      expect(navigateBefore.ready_state).toBe('complete');
      expect(navigateBefore.navigation.type).toBe('navigate');
      expect(navigateBefore.hash).toBe('');
      expect(navigateBefore.entry_key).not.toBe(reading.entry.entry_id);
      expect(navigateBefore.length).toBe(reading.history.length + 1);
      expect(
        pendingNavigate.scroll_key === pendingNavigate.entry_id &&
          typeof pendingNavigate.saved_scroll === 'number' &&
          Number.isFinite(pendingNavigate.saved_scroll),
      ).toBe(false);
      expect(pendingNavigate.locator?.sectionId).toBe(subject.section);
      expect(
        Math.abs(pendingNavigate.locator!.offset - reading.entry.locator!.offset),
      ).toBeLessThanOrEqual(2);
      navigating.release();
      await unfragmentedReady(page, surface);
      await expectUnfragmentedEvidence(page, surface, reading.codes);
      await expect
        .poll(
          async () =>
            (await unfragmentedPosition(page, surface, reading.entry.locator!.offset)).error,
        )
        .toBeLessThanOrEqual(2);
      const navigated = {
        history: await fragmentBrowserState(page),
        entry: await unfragmentedEntry(page, surface),
        geometry: await unfragmentedPosition(page, surface, reading.entry.locator!.offset),
      };
      expectFragmentStateUnchanged(navigateBefore, navigated.history, surface);
      const navigateScreenshot = await captureReading(
        info,
        page,
        'unfragmented-new-entry-locator.png',
      );
      expect(documents).toHaveLength(3);
      expect(
        setup.calls.filter(
          (call) =>
            call.path.endsWith('/stock-distributions') ||
            new URLSearchParams(call.query).has('cursor'),
        ),
      ).toEqual([]);
      await Promise.all(setup.pending);
      await save(info, 'unfragmented-reading-proof.json', {
        contract: 'market-unfragmented-reading-offline/v1',
        fixture: 'synthetic-public-DTOs-not-live-source-or-service',
        surface,
        pending_selector: subject.pendingSelector,
        project: info.project.name,
        browser_version: browser.version(),
        viewport: page.viewportSize(),
        engineering_305_not_real_320: info.project.name === 'engineering-305',
        started_at: started,
        finished_at: new Date().toISOString(),
        browser_clock: 'fixture-Date-Proxy-only-native-performance-and-timers-no-fast-forward',
        initial,
        reading,
        pending_reload: { history: reloadBefore, entry: pendingReload },
        reloaded,
        pending_navigation: { history: navigateBefore, entry: pendingNavigate },
        navigated,
        document_requests: documents,
        original_codes: reading.codes,
        final_codes: await expectUnfragmentedEvidence(page, surface, reading.codes),
        calls: setup.calls,
        expected_assets: Object.fromEntries(setup.expectedAssets),
        asset_downloads: setup.downloads,
        screenshots: [reloadScreenshot, navigateScreenshot],
        rejected: setup.rejected,
        page_errors: setup.errors,
      });
    } finally {
      setup.releaseHeld();
      await Promise.all(setup.pending);
      expect(setup.rejected).toEqual([]);
      expect(setup.errors).toEqual([]);
      expect(setup.calls.every((call) => call.method === 'GET')).toBe(true);
    }
  });

  test(`${surface}: unfragmented pending restoration respects user cancellation and unknown hashes never borrow its bookmark`, async ({
    page,
    browser,
  }, info) => {
    const setup = await fixture(page, surface, 'date-only'),
      subject = unfragmentedSubject(surface),
      documents: string[] = [],
      started = new Date().toISOString();
    page.on('request', (request) => {
      if (request.isNavigationRequest() && request.resourceType() === 'document')
        documents.push(request.url());
    });
    try {
      const first = setup.holdNext(subject.read);
      await page.goto(unfragmentedUrl(surface).toString(), { waitUntil: 'domcontentloaded' });
      await page.waitForLoadState('load');
      await first.requested;
      await expect(page.locator(subject.pendingSelector)).toHaveCount(0);
      first.release();
      const reading = await readUnfragmented(page, surface),
        cancelling = setup.holdNext(subject.read);
      await page.goto(unfragmentedUrl(surface, true).toString(), { waitUntil: 'domcontentloaded' });
      await page.waitForLoadState('load');
      await cancelling.requested;
      await expect(page.locator(subject.pendingSelector)).toHaveCount(0);
      const cancelBefore = await fragmentBrowserState(page);
      expect(cancelBefore.ready_state).toBe('complete');
      expect(cancelBefore.hash).toBe('');
      expect(cancelBefore.navigation.type).toBe('navigate');
      await unfragmentedWheel(page, 1);
      const inputScroll = await page.evaluate(() => window.scrollY);
      cancelling.release();
      await unfragmentedReady(page, surface);
      await expectUnfragmentedEvidence(page, surface, reading.codes);
      const arrived = await unfragmentedPosition(page, surface);
      expect(arrived.expected_scroll - arrived.scroll_y).toBeGreaterThan(100);
      await page.waitForTimeout(5250);
      const cancelled = {
        history: await fragmentBrowserState(page),
        geometry: await unfragmentedPosition(page, surface),
      };
      expect(Math.abs(cancelled.geometry.scroll_y - arrived.scroll_y)).toBeLessThanOrEqual(2);
      expect(cancelled.geometry.error).toBeGreaterThan(100);
      expectFragmentStateUnchanged(cancelBefore, cancelled.history, surface);
      const cancelledScreenshot = await captureReading(info, page, 'unfragmented-cancelled.png'),
        unknown = setup.holdNext(subject.read);
      await page.goto(unfragmentedUrl(surface, false, 'unregistered-market-section').toString(), {
        waitUntil: 'domcontentloaded',
      });
      await page.waitForLoadState('load');
      await unknown.requested;
      await expect(page.locator(subject.pendingSelector)).toHaveCount(0);
      const unknownBefore = await fragmentBrowserState(page),
        unknownEntry = await unfragmentedEntry(page, surface);
      expect(unknownBefore.ready_state).toBe('complete');
      expect(unknownBefore.navigation.type).toBe('navigate');
      expect(unknownBefore.hash).toBe('#unregistered-market-section');
      expect(unknownEntry.locator?.sectionId).toBe(subject.section);
      expect(
        Math.abs(unknownEntry.locator!.offset - reading.entry.locator!.offset),
      ).toBeLessThanOrEqual(2);
      unknown.release();
      await unfragmentedReady(page, surface);
      await expectUnfragmentedEvidence(page, surface, reading.codes);
      const unknownArrived = await unfragmentedPosition(page, surface);
      expect(unknownArrived.expected_scroll - unknownArrived.scroll_y).toBeGreaterThan(100);
      await page.waitForTimeout(5250);
      const unknownFinal = {
        history: await fragmentBrowserState(page),
        geometry: await unfragmentedPosition(page, surface),
      };
      expect(
        Math.abs(unknownFinal.geometry.scroll_y - unknownArrived.scroll_y),
      ).toBeLessThanOrEqual(2);
      expect(unknownFinal.geometry.error).toBeGreaterThan(100);
      expectFragmentStateUnchanged(unknownBefore, unknownFinal.history, surface);
      const unknownScreenshot = await captureReading(info, page, 'unfragmented-unknown-hash.png');
      expect(documents).toHaveLength(3);
      expect(
        setup.calls.filter(
          (call) =>
            call.path.endsWith('/stock-distributions') ||
            new URLSearchParams(call.query).has('cursor'),
        ),
      ).toEqual([]);
      await Promise.all(setup.pending);
      await save(info, 'unfragmented-boundaries-proof.json', {
        contract: 'market-unfragmented-boundaries-offline/v1',
        fixture: 'synthetic-public-DTOs-not-live-source-or-service',
        surface,
        pending_selector: subject.pendingSelector,
        project: info.project.name,
        browser_version: browser.version(),
        viewport: page.viewportSize(),
        engineering_305_not_real_320: info.project.name === 'engineering-305',
        started_at: started,
        finished_at: new Date().toISOString(),
        browser_clock: 'fixture-Date-Proxy-only-native-performance-with-real-deadline-waits',
        reading,
        cancellation: {
          input: 'trusted-wheel',
          input_scroll: inputScroll,
          before: cancelBefore,
          arrived,
          final: cancelled,
        },
        unknown_hash: {
          before: unknownBefore,
          existing_locator: unknownEntry.locator,
          arrived: unknownArrived,
          final: unknownFinal,
        },
        document_requests: documents,
        original_codes: reading.codes,
        final_codes: await expectUnfragmentedEvidence(page, surface, reading.codes),
        calls: setup.calls,
        expected_assets: Object.fromEntries(setup.expectedAssets),
        asset_downloads: setup.downloads,
        screenshots: [cancelledScreenshot, unknownScreenshot],
        rejected: setup.rejected,
        page_errors: setup.errors,
      });
    } finally {
      setup.releaseHeld();
      await Promise.all(setup.pending);
      expect(setup.rejected).toEqual([]);
      expect(setup.errors).toEqual([]);
      expect(setup.calls.every((call) => call.method === 'GET')).toBe(true);
    }
  });
}
