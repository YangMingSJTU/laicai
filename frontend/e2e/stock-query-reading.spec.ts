import { openAdvancedTools } from './advanced-tools';
import { createHash } from 'node:crypto';
import { readFile, readdir, writeFile } from 'node:fs/promises';
import { expect, test, type Page, type TestInfo } from '@playwright/test';
import {
  categoryFixture,
  TEST_COLLECTION_STATUS,
  TEST_SECTION,
} from '../src/market/api.test-support';
import { publishedFixture } from '../src/market/published.test-support';
import { stockDailyFixture } from '../src/market/stock-daily.test-support';
import { stockDailyRefreshFixture } from '../src/market/stock-daily-refresh.test-support';
import { queryFixture } from '../src/market/stock-distribution-query.test-support';
import { stockProfileRefreshFixture } from '../src/market/stock-profile-refresh.test-support';
import {
  stockEmptyOverview,
  stockProfileFixture,
  stockUnavailable,
} from '../src/market/stock-profile.test-support';
import { ALERT_COVERAGE } from '../src/platform/alerts-api';
import { testAttention } from '../src/platform/alerts.test-support';
import { monitorFixture } from '../src/platform/incident-monitor.test-support';
import { overviewFixture } from '../src/strategies/overview.test-support';
import { TEMPLATE_FIXTURES } from '../src/strategies/strategy.test-support';
import { scanFixture } from './scan-fixtures';

const enabled = process.env.LAICAI_STOCK_QUERY_READING_E2E === '1';
test.skip(!enabled, 'Explicit offline built stock query reading opt-in required');
test.use({ serviceWorkers: 'block' });

const ORIGIN = 'http://127.0.0.1:4174';
const DIST = new URL('../dist/', import.meta.url);
const CHECKED = '2026-10-20T12:00:00Z';
const STOCK = 'XSHG:600519';
const ETF = 'TEST:QUERY_READING_ETF';
const QUERY = `/api/v1/instruments/${STOCK}/stock-distributions`;
const hash = (value: Buffer | string) => createHash('sha256').update(value).digest('hex');
type Call = { path: string; query: string; method: string; phase: string; status: number };
const details = (page: Page) => page.locator('details.stock-query-history');
const summary = (page: Page) => details(page).locator(':scope > summary');
const history = (page: Page) => page.getByRole('region', { name: '独立分红查询历史', exact: true });
const rows = (page: Page) => history(page).locator('.stock-query-row');

function exactQuery(url: URL, expected: Record<string, string>) {
  return (
    [...url.searchParams].length === Object.keys(expected).length &&
    Object.entries(expected).every(
      ([key, value]) =>
        url.searchParams.getAll(key).length === 1 && url.searchParams.get(key) === value,
    )
  );
}

/** Reuse the existing synthetic query DTO builder, not the older .invalid shell.
 * This shell permits actual built asset GETs only; all APIs are local fixtures. */
async function fixture(page: Page, emulatedClock = false) {
  const startedAt = new Date().toISOString();
  const etf = publishedFixture(ETF, 'e'.repeat(64));
  etf.instrument.capabilities.profile = {
    status: 'disabled',
    reason_code: 'FIXTURE_ONLY',
    reason: '离线夹具。',
  };
  const stockOverview = stockEmptyOverview();
  stockOverview.instrument.capabilities.daily_bars = {
    status: 'available',
    reason_code: 'STOCK_DAILY_DISPLAY_VERIFIED',
    reason: '离线合成展示。',
  };
  const instruments = [stockOverview.instrument, etf.instrument];
  const batches = {
    initial: {
      first: queryFixture({ sameDate: true }),
      next: queryFixture({ sameDate: true, offset: 5 }),
    },
    fresh: {
      first: queryFixture({ sameDate: true, cash: '2.34570', seconds: 60 }),
      next: queryFixture({ sameDate: true, cash: '2.34570', seconds: 60, offset: 5 }),
    },
  };
  const state = {
    phase: 'initial',
    checked: CHECKED,
    profileReady: true,
    head: 'initial' as 'initial' | 'fresh',
    nextFailure: false,
  };
  const calls: Call[] = [],
    rejected: string[] = [],
    errors: string[] = [],
    aborted: string[] = [];
  const assets = new Map<string, string>([
    ['/', hash(await readFile(new URL('index.html', DIST)))],
  ]);
  for (const name of await readdir(new URL('assets/', DIST))) {
    expect(name).toMatch(/^[A-Za-z0-9_-][A-Za-z0-9._-]*$/);
    assets.set(`/assets/${name}`, hash(await readFile(new URL(`assets/${name}`, DIST))));
  }
  const downloads: { path: string; size: number; sha256: string }[] = [];
  const pending: Promise<void>[] = [];
  const holds: {
    cursor: string | null;
    requested: boolean;
    ready: () => void;
    wait: Promise<void>;
    release: () => void;
  }[] = [];
  const holdNext = (cursor: string | null) => {
    let ready!: () => void, release!: () => void;
    const requested = new Promise<void>((resolve) => (ready = resolve));
    const wait = new Promise<void>((resolve) => (release = resolve));
    holds.push({ cursor, requested: false, ready, wait, release });
    return { requested, release };
  };
  page.on('pageerror', () => errors.push('pageerror'));
  page.on('requestfailed', (request) => {
    const url = new URL(request.url());
    if (url.origin === ORIGIN && decodeURIComponent(url.pathname) === QUERY)
      aborted.push(url.search);
  });
  page.on('response', (response) => {
    const url = new URL(response.url());
    if (url.origin !== ORIGIN || !assets.has(url.pathname)) return;
    pending.push(
      (async () => {
        try {
          expect(response.status()).toBe(200);
          const bytes = await response.body();
          expect(hash(bytes)).toBe(assets.get(url.pathname));
          downloads.push({ path: url.pathname, size: bytes.length, sha256: hash(bytes) });
        } catch {
          errors.push(`asset_hash:${url.pathname}`);
        }
      })(),
    );
  });
  if (emulatedClock) await page.clock.install({ time: new Date(CHECKED) });
  else
    await page.addInitScript(
      ({ checked }) => {
        // Date-only fixture clock: preserve native performance/navigation/timers.
        const NativeDate = Date,
          fixed = NativeDate.parse(checked);
        const FixtureDate = new Proxy(NativeDate, {
          construct(target, values, newTarget) {
            return Reflect.construct(target, values.length ? values : [fixed], newTarget);
          },
          apply() {
            return new NativeDate(fixed).toString();
          },
          get(target, property, receiver) {
            return property === 'now' ? () => fixed : Reflect.get(target, property, receiver);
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
    const marker = 'laicai.stock-query-reading.fixture-initialized';
    if (sessionStorage.getItem(marker) !== '1') {
      sessionStorage.clear();
      localStorage.clear();
      sessionStorage.setItem(marker, '1');
      sessionStorage.setItem('laicai.mode', '"real"');
    }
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
      if (!assets.has(path) || (path !== '/' && url.search !== '')) return reject();
      if (path === '/') {
        const approved = [
          [STOCK, 'real'],
          [ETF, 'fixture'],
        ].some(
          ([id, scope]) =>
            exactQuery(url, {
              page: 'market',
              market_experiment_scope: scope,
              market_experiment_instrument: id,
            }) ||
            exactQuery(url, {
              page: 'market',
              market_experiment_scope: scope,
              market_experiment_instrument: id,
              market_observation_scope: scope,
              market_observation_instrument: id,
              market_observation_kind: 'fixed',
            }),
        );
        if (!approved) return reject();
      }
      await route.continue();
      return;
    }
    let body: unknown,
      status = 200;
    if (path === '/api/v1/instruments' && exactQuery(url, {}))
      body = { items: instruments, catalog_source: 'configured_candidate' };
    else if (path === '/api/v1/market-categories' && exactQuery(url, {}))
      body = categoryFixture(instruments.map((item) => item.id));
    else if (path === '/api/v1/watchlist' && exactQuery(url, {})) body = { items: [], total: 0 };
    else if (
      ['/api/v1/market-summaries', '/api/v1/market-analysis-markers'].includes(path) &&
      exactQuery(url, {})
    ) {
      status = 503;
      body = {
        detail: {
          code: path.endsWith('summaries')
            ? 'MARKET_SUMMARIES_UNAVAILABLE'
            : 'MARKET_ANALYSIS_MARKERS_UNAVAILABLE',
        },
      };
    } else if (path === '/api/v1/strategies/templates' && exactQuery(url, {}))
      body = { items: TEMPLATE_FIXTURES };
    else if (path === '/api/v1/strategies/drafts' && exactQuery(url, {})) body = { items: [] };
    else if (
      path === '/api/v1/strategies/overview' &&
      exactQuery(url, { scope: 'real', include_archived: 'false', sort: 'published' })
    ) {
      body = {
        ...overviewFixture(0),
        checked_at: state.checked,
        expires_at: new Date(Date.parse(state.checked) + 60_000).toISOString(),
      };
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
    else if (path === `/api/v1/instruments/${STOCK}/overview` && exactQuery(url, {}))
      body = stockOverview;
    else if (path === `/api/v1/instruments/${STOCK}/stock-profile` && exactQuery(url, {}))
      body = state.profileReady ? stockProfileFixture() : stockUnavailable();
    else if (path === `/api/v1/instruments/${STOCK}/stock-daily` && exactQuery(url, {}))
      body = stockDailyFixture();
    else if (
      [
        `/api/v1/instruments/${STOCK}/stock-profile-refresh`,
        `/api/v1/instruments/${STOCK}/stock-daily-refresh`,
      ].includes(path) &&
      exactQuery(url, {})
    )
      body = {
        ...(path.endsWith('stock-daily-refresh')
          ? stockDailyRefreshFixture('not_recorded')
          : stockProfileRefreshFixture('not_recorded')),
        checked_at: state.checked,
        expires_at: new Date(Date.parse(state.checked) + 60_000).toISOString(),
      };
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
    else if (
      path === '/api/v1/market-experiments' &&
      [
        [STOCK, 'real'],
        [ETF, 'fixture'],
      ].some(([instrument_id, scope]) =>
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
        context: 'query-reading-experiments-1',
        next_cursor: null,
      };
    else if (path === QUERY) {
      const cursor = url.searchParams.get('cursor'),
        pair = Object.values(batches).find((value) => value.first.next_cursor === cursor);
      if (
        !(cursor === null
          ? exactQuery(url, { limit: '5' })
          : pair && exactQuery(url, { limit: '5', cursor }))
      )
        return reject();
      body = cursor ? pair!.next : batches[state.head].first;
      if (cursor && state.nextFailure) {
        status = 503;
        body = { detail: { code: 'SYNTHETIC_QUERY_REJECTION' } };
      }
      calls.push({ path, query: url.search, method: 'GET', phase: state.phase, status });
      const hold = holds.find((value) => !value.requested && value.cursor === cursor);
      if (hold) {
        hold.requested = true;
        hold.ready();
        await hold.wait;
      }
      try {
        await route.fulfill({
          status,
          contentType: 'application/json',
          headers: { 'Cache-Control': 'no-store' },
          body: JSON.stringify(body),
        });
      } catch {
        if (!hold) errors.push('query_fulfill_failed');
      }
      return;
    }
    if (body === undefined) return reject();
    calls.push({ path, query: url.search, method: 'GET', phase: state.phase, status });
    await route.fulfill({
      status,
      contentType: 'application/json',
      headers: { 'Cache-Control': 'no-store' },
      body: JSON.stringify(body),
    });
  });
  return {
    startedAt,
    state,
    calls,
    rejected,
    errors,
    aborted,
    assets,
    downloads,
    pending,
    batches,
    holdNext,
    release: () => holds.forEach((value) => value.release()),
    queryCalls: () => calls.filter((call) => call.path === QUERY),
  };
}
type Fixture = Awaited<ReturnType<typeof fixture>>;

async function location(page: Page) {
  return page.evaluate(() => ({
    href: window.location.href,
    length: window.history.length,
    state: structuredClone(window.history.state),
  }));
}
async function geometry(page: Page) {
  return page.evaluate(() => {
    const root = document.documentElement,
      body = document.body;
    const section = document.querySelector('#stock-distributions')!.getBoundingClientRect();
    const header = document.querySelector('.site-header')!.getBoundingClientRect();
    const queryStart = document.querySelector('details.stock-query-history > summary')!;
    const queryRect = queryStart.getBoundingClientRect();
    const active = document.activeElement as HTMLElement | null;
    return {
      client: root.clientWidth,
      scroll: root.scrollWidth,
      body_client: body.clientWidth,
      body_scroll: body.scrollWidth,
      y: scrollY,
      section: { top: section.top, bottom: section.bottom, height: section.height },
      header_bottom: header.bottom,
      reading_offset: Math.max(0, header.bottom) - section.top,
      query_start: {
        top: queryRect.top,
        bottom: queryRect.bottom,
        scroll_margin: Number.parseFloat(getComputedStyle(queryStart).scrollMarginTop) || 0,
        marked: queryStart.hasAttribute('data-market-query-reading-start'),
      },
      focus: {
        tag: active?.tagName,
        text: active?.textContent,
        inside_history: !!active?.closest('.stock-query-history'),
      },
    };
  });
}
async function image(page: Page, info: TestInfo, name: string) {
  const bytes = await page.screenshot({ path: info.outputPath(name), animations: 'disabled' });
  return {
    name,
    size: bytes.length,
    sha256: hash(bytes),
    width: bytes.readUInt32BE(16),
    height: bytes.readUInt32BE(20),
  };
}
async function open(page: Page) {
  await summary(page).click();
  await expect(rows(page)).toHaveCount(5);
}
async function choose(page: Page, id: typeof STOCK | typeof ETF) {
  const directory = page.getByRole('region', { name: '品种目录与自选', exact: true });
  const expand = directory.getByRole('button', { name: '展开品种与自选', exact: true });
  if (await expand.isVisible()) await expand.click();
  await directory
    .getByRole('button', {
      name: id === STOCK ? `查看 贵州茅台 ${STOCK}` : `查看 工程验收 ETF ${ETF} ${ETF}`,
      exact: true,
    })
    .click();
  await expect(page.locator(id === STOCK ? '.stock-market' : '.published-market')).toBeVisible();
}
async function finish(page: Page, info: TestInfo, setup: Fixture, proof: Record<string, unknown>) {
  setup.release();
  await Promise.all(setup.pending);
  const closed =
    setup.rejected.length === 0 &&
    setup.errors.length === 0 &&
    setup.calls.every((call) => call.method === 'GET');
  const payload = {
    contract: 'stock-query-reading-offline/v1',
    fixture: 'synthetic-public-DTOs-not-source-or-API',
    project: info.project.name,
    viewport: page.viewportSize(),
    engineering_305_not_real_320: info.project.name === 'engineering-305',
    ...proof,
    status: proof.status === 'passed' && closed ? 'passed' : 'incomplete',
    started_at: setup.startedAt,
    finished_at: new Date().toISOString(),
    calls: setup.calls,
    rejected: setup.rejected,
    page_errors: setup.errors,
    aborted_query_reads: setup.aborted,
    expected_assets: Object.fromEntries(setup.assets),
    asset_downloads: setup.downloads,
  };
  const path = info.outputPath('stock-query-reading-proof.json');
  await writeFile(path, JSON.stringify(payload, null, 2) + '\n', { flag: 'wx' });
  await info.attach('stock-query-reading-proof', { path, contentType: 'application/json' });
  expect(setup.rejected).toEqual([]);
  expect(setup.errors).toEqual([]);
  expect(setup.calls.every((call) => call.method === 'GET')).toBe(true);
}
const initial = `${ORIGIN}/?page=market&market_experiment_scope=real&market_experiment_instrument=${encodeURIComponent(STOCK)}`;

test('fresh identity return and actual reload restore only first-page intent, not old pages', async ({
  page,
}, info) => {
  const setup = await fixture(page),
    screenshots: Awaited<ReturnType<typeof image>>[] = [],
    stages: unknown[] = [];
  let passed = false;
  setup.state.profileReady = false;
  try {
    await page.goto(initial, { waitUntil: 'networkidle' });
    await expect(details(page)).not.toHaveAttribute('open', '');
    expect(setup.queryCalls()).toHaveLength(0);
    stages.push({ phase: 'default_closed', query_calls: [...setup.queryCalls()] });
    await open(page);
    expect(setup.queryCalls()).toHaveLength(1);
    const original = await details(page).elementHandle();
    setup.state.profileReady = true;
    setup.state.phase = 'profile_ready';
    await page.getByRole('button', { name: '重新读取股票日线与资料', exact: true }).click();
    await expect(page.locator('#stock-company')).toContainText('贵州茅台酒股份有限公司');
    await expect(rows(page)).toHaveCount(5);
    expect(await details(page).evaluate((node, before) => node === before, original)).toBe(true);
    expect(setup.queryCalls()).toHaveLength(1);
    stages.push({ phase: 'profile_became_ready', query_calls: [...setup.queryCalls()] });
    screenshots.push(await image(page, info, 'first-page-profile-ready.png'));

    setup.state.phase = 'select_etf';
    await choose(page, ETF);
    expect(setup.queryCalls()).toHaveLength(1);
    setup.state.head = 'fresh';
    setup.state.phase = 'return_stock';
    await choose(page, STOCK);
    await expect(rows(page)).toHaveCount(5);
    await expect(rows(page).first()).toContainText('2.3457');
    expect(setup.queryCalls()).toHaveLength(2);
    expect(setup.queryCalls().map((call) => new URLSearchParams(call.query).get('cursor'))).toEqual(
      [null, null],
    );
    stages.push({ phase: 'fresh_return', query_calls: [...setup.queryCalls()] });
    const five = await geometry(page);
    await history(page).getByRole('button', { name: '继续读取本批记录', exact: true }).click();
    await expect(rows(page)).toHaveCount(9);
    await page.mouse.wheel(0, 1);
    // User input first cancels any selection restore. Put the header reading
    // line inside row9 using the actual DOM, rather than merely making it visible.
    await rows(page)
      .last()
      .evaluate((row) => {
        const header = document.querySelector('.site-header')!.getBoundingClientRect().bottom;
        window.scrollTo({
          top: row.getBoundingClientRect().top + scrollY + 32 - Math.max(0, header),
          behavior: 'instant',
        });
      });
    await page.waitForTimeout(150);
    const deep = await geometry(page),
      beforeReload = await location(page);
    expect(deep.reading_offset).toBeGreaterThan(five.section.height);
    const storage = await page.evaluate(() =>
      Object.fromEntries(
        Object.keys(sessionStorage)
          .filter((key) => key.includes('query') || key.includes('reading-position'))
          .map((key) => [key, sessionStorage.getItem(key)]),
      ),
    );
    stages.push({
      phase: 'nine_rows_before_reload',
      query_calls: [...setup.queryCalls()],
      geometry: deep,
      first_five_geometry: five,
      location: beforeReload,
      storage,
    });
    setup.state.phase = 'reload_first_page';
    await page.reload({ waitUntil: 'networkidle' });
    await expect(rows(page)).toHaveCount(5);
    expect(setup.queryCalls()).toHaveLength(4);
    expect(new URLSearchParams(setup.queryCalls().at(-1)!.query).get('cursor')).toBeNull();
    await page.waitForTimeout(5250); // Observe beyond the existing fixed 5s owner deadline.
    expect(setup.queryCalls()).toHaveLength(4);
    const restored = await geometry(page);
    expect(deep.reading_offset).toBeGreaterThan(restored.section.height);
    expect(restored.query_start.marked).toBe(true);
    expect(
      Math.abs(
        restored.query_start.top -
          Math.max(restored.header_bottom, restored.query_start.scroll_margin),
      ),
    ).toBeLessThanOrEqual(2);
    expect(restored.section.bottom).toBeGreaterThan(restored.header_bottom + 1);
    expect(restored.scroll).toBeLessThanOrEqual(restored.client + 1);
    expect(restored.body_scroll).toBeLessThanOrEqual(restored.body_client + 1);
    expect(new URL(page.url()).hash).toBe(new URL(beforeReload.href).hash);
    screenshots.push(await image(page, info, 'reload-only-five-rows.png'));
    stages.push({
      phase: 'reload_first_five_settled',
      query_calls: [...setup.queryCalls()],
      geometry: restored,
      location: await location(page),
    });
    passed = true;
  } finally {
    await finish(page, info, setup, {
      case: 'fresh-mount-and-reload',
      status: passed ? 'passed' : 'incomplete',
      browser_clock: 'Date-only-native-navigation-and-timers',
      stages,
      screenshots,
    });
  }
});

test('keyboard append retry retains one control through completion and collapse preserves focus and history', async ({
  page,
}, info) => {
  const setup = await fixture(page),
    screenshots: Awaited<ReturnType<typeof image>>[] = [],
    stages: unknown[] = [];
  const stableLocation = (value: Awaited<ReturnType<typeof location>>) => ({
    href: value.href,
    length: value.length,
    state: Object.fromEntries(
      Object.entries(value.state).filter(
        ([key]) => key !== 'laicaiEntryScroll' && key !== 'laicaiPageScroll',
      ),
    ),
    other_page_scrolls: Object.fromEntries(
      Object.entries(value.state.laicaiPageScroll ?? {}).filter(([key]) => key !== 'market'),
    ),
  });
  const scrollMetadataMatches = async () => {
    const current = await location(page),
      actual = await geometry(page);
    return (
      typeof current.state.laicaiEntryScroll === 'number' &&
      typeof current.state.laicaiPageScroll?.market === 'number' &&
      Math.abs(current.state.laicaiEntryScroll - actual.y) <= 2 &&
      Math.abs(current.state.laicaiPageScroll.market - actual.y) <= 2 &&
      current.state.laicaiEntryScrollKey === current.state.laicaiEntryId
    );
  };
  let passed = false;
  try {
    await page.goto(initial, { waitUntil: 'networkidle' });
    await open(page);
    const control = history(page).getByRole('button', { name: '继续读取本批记录', exact: true }),
      original = await control.elementHandle();
    setup.state.nextFailure = true;
    setup.state.phase = 'append_503';
    await control.focus();
    await control.press('Enter');
    const retry = history(page).getByRole('button', { name: '重试本批下一页', exact: true });
    await expect(retry).toBeVisible();
    await expect(retry).toBeFocused();
    await expect(rows(page)).toHaveCount(5);
    expect(await retry.evaluate((node, before) => node === before, original)).toBe(true);
    expect(setup.queryCalls()).toHaveLength(2);
    stages.push({
      phase: '503_retained_prefix',
      query_calls: [...setup.queryCalls()],
      geometry: await geometry(page),
    });
    setup.state.nextFailure = false;
    setup.state.phase = 'retry_same_cursor';
    await retry.press('Enter');
    await expect(rows(page)).toHaveCount(9);
    const complete = history(page).getByRole('button', { name: '已读完本批记录', exact: true });
    await expect(complete).toHaveAttribute('aria-disabled', 'true');
    await expect(complete).toBeFocused();
    expect(await complete.evaluate((node, before) => node === before, original)).toBe(true);
    expect(setup.queryCalls().map((call) => new URLSearchParams(call.query).get('cursor'))).toEqual(
      [null, setup.batches.initial.first.next_cursor, setup.batches.initial.first.next_cursor],
    );
    await complete.press('Enter');
    expect(setup.queryCalls()).toHaveLength(3);
    const completeRect = await complete.boundingBox(),
      completeGeometry = await geometry(page);
    expect(completeRect).not.toBeNull();
    expect(completeRect!.y).toBeGreaterThanOrEqual(completeGeometry.header_bottom - 1);
    expect(completeRect!.y + completeRect!.height).toBeLessThanOrEqual(
      page.viewportSize()!.height + 1,
    );
    screenshots.push(await image(page, info, 'complete-stable-keyboard-control.png'));
    await summary(page).focus();
    await expect(summary(page)).toBeFocused();
    const focusedRect = await summary(page).boundingBox(),
      beforeCollapse = await geometry(page);
    expect(focusedRect).not.toBeNull();
    expect(focusedRect!.y).toBeGreaterThanOrEqual(beforeCollapse.header_bottom - 1);
    expect(focusedRect!.y + focusedRect!.height).toBeLessThanOrEqual(
      page.viewportSize()!.height + 1,
    );
    await expect.poll(scrollMetadataMatches).toBe(true);
    const expandedLocation = await location(page);
    await summary(page).press('Enter');
    await expect(details(page)).not.toHaveAttribute('open', '');
    await expect(summary(page)).toBeFocused();
    await expect.poll(scrollMetadataMatches).toBe(true);
    const collapsedLocation = await location(page);
    expect(stableLocation(collapsedLocation)).toEqual(stableLocation(expandedLocation));
    const rect = await summary(page).boundingBox();
    expect(rect).not.toBeNull();
    const collapsed = await geometry(page);
    expect(rect!.y).toBeGreaterThanOrEqual(collapsed.header_bottom - 1);
    expect(rect!.y + rect!.height).toBeLessThanOrEqual(page.viewportSize()!.height + 1);
    expect(setup.queryCalls()).toHaveLength(3);
    await summary(page).press('Enter');
    await expect(rows(page)).toHaveCount(9);
    expect(setup.queryCalls()).toHaveLength(3); // Same live mount may retain its validated fixed pages.
    screenshots.push(await image(page, info, 'reopened-same-fixed-nine.png'));
    stages.push({
      phase: 'complete_and_collapse',
      query_calls: [...setup.queryCalls()],
      before_collapse: beforeCollapse,
      complete_control: { rect: completeRect, geometry: completeGeometry },
      focused_summary: focusedRect,
      collapsed,
      location: expandedLocation,
      collapsed_location: collapsedLocation,
    });
    passed = true;
  } finally {
    await finish(page, info, setup, {
      case: 'keyboard-retry-complete-collapse',
      status: passed ? 'passed' : 'incomplete',
      browser_clock: 'Date-only-native-timers',
      stages,
      screenshots,
    });
  }
});

test('closing a pending first read cancels it and hidden Activity never starts a query read', async ({
  page,
}, info) => {
  const setup = await fixture(page, true),
    screenshots: Awaited<ReturnType<typeof image>>[] = [],
    stages: unknown[] = [];
  let passed = false;
  try {
    await page.goto(initial, { waitUntil: 'networkidle' });
    expect(setup.queryCalls()).toHaveLength(0);
    const hold = setup.holdNext(null);
    setup.state.phase = 'pending_open';
    await summary(page).click();
    await hold.requested;
    await expect(history(page)).toContainText('正在读取已保存的查询记录');
    const before = await location(page);
    await summary(page).click();
    await expect(details(page)).not.toHaveAttribute('open', '');
    await expect(summary(page)).toBeFocused();
    await expect.poll(() => setup.aborted.length).toBe(1);
    hold.release();
    await page.waitForTimeout(200);
    await expect(history(page)).toHaveCount(0);
    expect(await location(page)).toEqual(before);
    expect(setup.queryCalls()).toHaveLength(1);
    stages.push({
      phase: 'cancelled_pending_read',
      query_calls: [...setup.queryCalls()],
      aborted: [...setup.aborted],
    });
    setup.state.phase = 'reopen_after_cancel';
    await open(page);
    expect(setup.queryCalls()).toHaveLength(2);
    const original = await details(page).elementHandle();
    await openAdvancedTools(page);
    await page
      .getByRole('navigation', { name: '主导航', exact: true })
      .getByRole('button', { name: '策略', exact: true })
      .click();
    await expect(
      page.getByRole('heading', { name: '把想法，写成可验证的规则。', exact: true }),
    ).toBeVisible();
    await page.waitForLoadState('networkidle');
    setup.state.phase = 'hidden';
    setup.state.checked = '2026-10-20T12:01:05Z';
    const hiddenBefore = setup.queryCalls().length;
    await page.clock.fastForward(65_000);
    await page.evaluate(() => {
      window.dispatchEvent(new Event('online'));
      window.dispatchEvent(new Event('visibilitychange'));
    });
    await expect
      .poll(() =>
        setup.calls.some(
          (call) => call.phase === 'hidden' && call.path === '/api/v1/system/alerts',
        ),
      )
      .toBe(true);
    await page.waitForTimeout(200);
    await page.waitForLoadState('networkidle');
    expect(setup.queryCalls()).toHaveLength(hiddenBefore);
    expect(setup.queryCalls().filter((call) => call.phase === 'hidden')).toEqual([]);
    screenshots.push(await image(page, info, 'hidden-strategy-positive-control.png'));
    setup.state.phase = 'returned';
    await page
      .getByRole('navigation', { name: '主导航', exact: true })
      .getByRole('button', { name: '市场', exact: true })
      .click();
    await expect(rows(page)).toHaveCount(5);
    expect(await details(page).evaluate((node, old) => node === old, original)).toBe(true);
    expect(setup.queryCalls()).toHaveLength(2);
    const final = await geometry(page);
    expect(final.scroll).toBeLessThanOrEqual(final.client + 1);
    expect(final.body_scroll).toBeLessThanOrEqual(final.body_client + 1);
    screenshots.push(await image(page, info, 'returned-open-first-five.png'));
    stages.push({
      phase: 'hidden_and_returned',
      hidden_before: hiddenBefore,
      hidden_query_calls: setup.queryCalls().filter((call) => call.phase === 'hidden'),
      global_alert_positive_control: setup.calls.filter(
        (call) => call.phase === 'hidden' && call.path === '/api/v1/system/alerts',
      ),
      query_calls: [...setup.queryCalls()],
      geometry: final,
    });
    passed = true;
  } finally {
    await finish(page, info, setup, {
      case: 'pending-cancel-and-hidden-Activity',
      status: passed ? 'passed' : 'incomplete',
      browser_clock: 'Playwright synthetic65s only for hidden-observer window; not elapsed SLA',
      stages,
      screenshots,
    });
  }
});

test('a new explicit sources fragment outranks the saved deep distribution locator', async ({
  page,
}, info) => {
  const setup = await fixture(page),
    screenshots: Awaited<ReturnType<typeof image>>[] = [],
    stages: unknown[] = [],
    documents: string[] = [];
  let passed = false;
  await page.addInitScript(() => {
    Object.defineProperty(window, '__stockQueryReadingDocument', {
      value: {
        id: crypto.randomUUID(),
        href: window.location.href,
        input_reading: sessionStorage.getItem('laicai.market-reading-positions.v1'),
      },
    });
  });
  page.on('request', (request) => {
    if (request.isNavigationRequest() && request.resourceType() === 'document')
      documents.push(request.url());
  });
  const documentState = () =>
    page.evaluate(() => {
      const document = (
        window as Window & {
          __stockQueryReadingDocument?: { id: string; href: string; input_reading: string | null };
        }
      ).__stockQueryReadingDocument;
      const navigation = performance.getEntriesByType('navigation')[0] as
        | PerformanceNavigationTiming
        | undefined;
      return {
        ...document,
        navigation_type: navigation?.type,
        entry_id: window.history.state?.laicaiEntryId as string | undefined,
      };
    });
  try {
    await page.goto(initial, { waitUntil: 'networkidle' });
    expect(setup.queryCalls()).toHaveLength(0);
    // Both are passive, remembered evidence controls. Their actual content
    // makes the final sources target tall enough for an unclamped native margin.
    const sources = page.locator('#stock-sources');
    await sources.getByText('展开最近收取依据与指纹', { exact: true }).click();
    await sources.getByText('展开原始快照与原始依据', { exact: true }).click();
    await open(page);
    const five = await geometry(page);
    await history(page).getByRole('button', { name: '继续读取本批记录', exact: true }).click();
    await expect(rows(page)).toHaveCount(9);
    await page.mouse.wheel(0, 1);
    await rows(page)
      .last()
      .evaluate((row) => {
        const header = document.querySelector('.site-header')!.getBoundingClientRect().bottom;
        window.scrollTo({
          top: row.getBoundingClientRect().top + scrollY + 32 - Math.max(0, header),
          behavior: 'instant',
        });
      });
    await expect
      .poll(() =>
        page.evaluate((minimum) => {
          const saved = JSON.parse(
            sessionStorage.getItem('laicai.market-reading-positions.v1') ?? 'null',
          ) as { items?: Record<string, { sectionId: string; offset: number }> } | null;
          const value = saved?.items?.['real:XSHG:600519'];
          return value?.sectionId === 'stock-distributions' && value.offset > minimum;
        }, five.section.height),
      )
      .toBe(true);
    const deep = await geometry(page),
      beforeLocation = await location(page),
      beforeDocument = await documentState(),
      beforeReading = await page.evaluate(() =>
        sessionStorage.getItem('laicai.market-reading-positions.v1'),
      );
    expect(deep.reading_offset).toBeGreaterThan(five.section.height);
    expect(beforeDocument.navigation_type).toBe('navigate');
    expect(beforeDocument.id).toMatch(/^[0-9a-f-]{36}$/);
    expect(beforeDocument.entry_id).toMatch(/^[0-9a-f-]{36}$/);
    expect(documents).toHaveLength(1);
    expect(setup.queryCalls().map((call) => new URLSearchParams(call.query).get('cursor'))).toEqual(
      [null, setup.batches.initial.first.next_cursor],
    );
    screenshots.push(await image(page, info, 'deep-nine-before-explicit-sources.png'));
    stages.push({
      phase: 'saved_deep_nine',
      first_five_geometry: five,
      geometry: deep,
      location: beforeLocation,
      document: beforeDocument,
      saved_reading: beforeReading,
      query_calls: [...setup.queryCalls()],
    });

    const cold = new URL(beforeLocation.href),
      originalPairs = [...cold.searchParams];
    // A hash-only goto can be same-document. Reverse the *existing* closed
    // parameters to make a distinct document URL without adding an API option,
    // changing identity or injecting a navigation type.
    cold.search = '';
    for (const [key, value] of originalPairs.toReversed()) cold.searchParams.append(key, value);
    cold.hash = 'stock-sources';
    expect(cold.search).not.toBe(new URL(beforeLocation.href).search);
    expect([...cold.searchParams].toSorted()).toEqual(originalPairs.toSorted());
    setup.state.phase = 'explicit_sources_cold_navigation';
    await page.goto(cold.href, { waitUntil: 'networkidle' });
    await expect(rows(page)).toHaveCount(5);
    expect(setup.queryCalls()).toHaveLength(3);
    expect(new URLSearchParams(setup.queryCalls().at(-1)!.query).get('cursor')).toBeNull();
    await page.waitForTimeout(5250);
    const afterDocument = await documentState(),
      target = await sources.evaluate((element) => {
        const rect = element.getBoundingClientRect(),
          header = document.querySelector('.site-header')!.getBoundingClientRect().bottom,
          margin = Number.parseFloat(getComputedStyle(element).scrollMarginTop) || 0;
        return {
          top: rect.top,
          height: rect.height,
          margin,
          header,
          error: Math.abs(rect.top - Math.max(header, margin)),
        };
      });
    expect(documents).toHaveLength(2);
    expect(new URL(documents[1]).search).toBe(cold.search);
    expect(afterDocument.navigation_type).toBe('navigate');
    expect(afterDocument.id).toMatch(/^[0-9a-f-]{36}$/);
    expect(afterDocument.id).not.toBe(beforeDocument.id);
    expect(afterDocument.entry_id).toMatch(/^[0-9a-f-]{36}$/);
    expect(afterDocument.entry_id).not.toBe(beforeDocument.entry_id);
    expect(afterDocument.input_reading).toBe(beforeReading);
    expect(new URL(page.url()).hash).toBe('#stock-sources');
    expect(target.error).toBeLessThanOrEqual(2);
    expect(setup.queryCalls()).toHaveLength(3);
    const after = await geometry(page);
    expect(deep.reading_offset).toBeGreaterThan(after.section.height);
    expect(after.query_start.top).toBeLessThan(after.header_bottom - 100);
    expect(after.scroll).toBeLessThanOrEqual(after.client + 1);
    expect(after.body_scroll).toBeLessThanOrEqual(after.body_client + 1);
    screenshots.push(await image(page, info, 'new-document-explicit-sources.png'));
    stages.push({
      phase: 'explicit_sources_wins',
      target_url: cold.href,
      document_requests: documents,
      document: afterDocument,
      location: await location(page),
      target,
      geometry: after,
      query_calls: [...setup.queryCalls()],
    });
    passed = true;
  } finally {
    await finish(page, info, setup, {
      case: 'explicit-fragment-before-saved-deep-locator',
      status: passed ? 'passed' : 'incomplete',
      browser_clock: 'Date-only-native-navigation-and-timers',
      document_requests: documents,
      stages,
      screenshots,
    });
  }
});

test('real user scrolling during a held append cancels settling scroll without stealing focus', async ({
  page,
}, info) => {
  const setup = await fixture(page),
    screenshots: Awaited<ReturnType<typeof image>>[] = [],
    stages: unknown[] = [];
  let passed = false;
  try {
    await page.goto(initial, { waitUntil: 'networkidle' });
    await open(page);
    expect(setup.queryCalls()).toHaveLength(1);
    const control = history(page).getByRole('button', { name: '继续读取本批记录', exact: true }),
      original = await control.elementHandle(),
      hold = setup.holdNext(setup.batches.initial.first.next_cursor);
    expect(original).not.toBeNull();
    await control.focus();
    await expect(control).toBeFocused();
    const appendStarted = await page.evaluate(() => performance.now());
    setup.state.phase = 'held_cursor_append';
    await control.press('Enter');
    await hold.requested;
    await expect(rows(page)).toHaveCount(5);
    const pendingLocation = await location(page),
      pendingGeometry = await geometry(page);
    expect(
      await original!.evaluate((node) => node.isConnected && document.activeElement === node),
    ).toBe(true);
    expect(setup.queryCalls().map((call) => new URLSearchParams(call.query).get('cursor'))).toEqual(
      [null, setup.batches.initial.first.next_cursor],
    );

    // This genuine input cancels the sole App scroll intent. Choosing another
    // existing section then scrolls only; there is no anchor click/hash mutation
    // and no focus call on that section or on the append control.
    await page.mouse.move(8, page.viewportSize()!.height / 2);
    await page.mouse.wheel(0, -240);
    await expect.poll(() => page.evaluate(() => scrollY)).not.toBe(pendingGeometry.y);
    await page.locator('#stock-company').scrollIntoViewIfNeeded();
    await page.waitForTimeout(150);
    const chosen = await geometry(page),
      chosenLocation = await location(page);
    expect(chosen.y).toBeLessThan(pendingGeometry.y - 100);
    expect(chosenLocation.href).toBe(pendingLocation.href);
    expect(chosenLocation.length).toBe(pendingLocation.length);
    expect(chosenLocation.state.laicaiEntryId).toBe(pendingLocation.state.laicaiEntryId);
    expect(
      await original!.evaluate((node) => node.isConnected && document.activeElement === node),
    ).toBe(true);
    screenshots.push(await image(page, info, 'user-company-position-while-append-held.png'));
    const releasedWithin = await page.evaluate(
      (started) => performance.now() - started,
      appendStarted,
    );
    expect(releasedWithin).toBeLessThan(5000);
    stages.push({
      phase: 'user_cancelled_within_original_intent',
      append_started_monotonic: appendStarted,
      released_within_ms: releasedWithin,
      pending_location: pendingLocation,
      pending_geometry: pendingGeometry,
      chosen_location: chosenLocation,
      chosen_geometry: chosen,
      query_calls: [...setup.queryCalls()],
    });

    setup.state.phase = 'append_arrives_after_user_scroll';
    hold.release();
    await expect(rows(page)).toHaveCount(9);
    const complete = history(page).getByRole('button', { name: '已读完本批记录', exact: true });
    await expect(complete).toHaveAttribute('aria-disabled', 'true');
    await expect(complete).toBeFocused();
    expect(await complete.evaluate((node, before) => node === before, original)).toBe(true);
    await page.waitForTimeout(250);
    const settled = await geometry(page),
      settledLocation = await location(page),
      settledWithin = await page.evaluate((started) => performance.now() - started, appendStarted);
    expect(settledWithin).toBeLessThan(5000);
    expect(Math.abs(settled.y - chosen.y)).toBeLessThanOrEqual(2);
    expect(settledLocation.href).toBe(chosenLocation.href);
    expect(settledLocation.length).toBe(chosenLocation.length);
    expect(settledLocation.state.laicaiEntryId).toBe(chosenLocation.state.laicaiEntryId);
    expect(settledLocation.state.laicaiEntryScrollKey).toBe(
      chosenLocation.state.laicaiEntryScrollKey,
    );
    expect(setup.queryCalls().map((call) => new URLSearchParams(call.query).get('cursor'))).toEqual(
      [null, setup.batches.initial.first.next_cursor],
    );
    expect(settled.scroll).toBeLessThanOrEqual(settled.client + 1);
    expect(settled.body_scroll).toBeLessThanOrEqual(settled.body_client + 1);
    screenshots.push(await image(page, info, 'page-nine-keeps-user-company-position.png'));
    stages.push({
      phase: 'normal_nine_rows_without_settling_scroll',
      settled_within_ms: settledWithin,
      geometry: settled,
      location: settledLocation,
      same_append_control_and_focus: await original!.evaluate(
        (node) => node.isConnected && document.activeElement === node,
      ),
      query_calls: [...setup.queryCalls()],
    });
    passed = true;
  } finally {
    await finish(page, info, setup, {
      case: 'held-append-real-user-cancels-settling-scroll',
      status: passed ? 'passed' : 'incomplete',
      browser_clock:
        'Date-only-native-performance-and-timers; release and settlement within original5s intent',
      stages,
      screenshots,
    });
  }
});
