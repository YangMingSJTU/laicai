import { openAdvancedTools } from './advanced-tools';
import { createHash } from 'node:crypto';
import { readFile, readdir, writeFile } from 'node:fs/promises';
import { expect, test, type Locator, type Page, type TestInfo } from '@playwright/test';
import {
  categoryFixture,
  TEST_COLLECTION_STATUS,
  TEST_SECTION,
} from '../src/market/api.test-support';
import { stockDailyFixture } from '../src/market/stock-daily.test-support';
import { stockDailyRefreshFixture } from '../src/market/stock-daily-refresh.test-support';
import { stockEmptyOverview, stockProfileFixture } from '../src/market/stock-profile.test-support';
import { stockProfileRefreshFixture } from '../src/market/stock-profile-refresh.test-support';
import { queryFixture } from '../src/market/stock-distribution-query.test-support';
import { parseStockQuery } from '../src/market/stock-distribution-query-api';
import { publishedFixture } from '../src/market/published.test-support';
import {
  MARKET_STRATEGY_NOW,
  marketStrategySummary,
  marketStrategyHistory,
} from '../src/market/market-strategy.test-support';
import {
  parseMarketStrategySummary,
  parseMarketStrategyHistory,
} from '../src/market/market-strategy-api';
import { getMarketExperimentDirectory } from '../src/market/market-experiment-api';
import { TEMPLATE_FIXTURES } from '../src/strategies/strategy.test-support';
import { overviewFixture } from '../src/strategies/overview.test-support';
import { ALERT_COVERAGE } from '../src/platform/alerts-api';
import { testAttention } from '../src/platform/alerts.test-support';
import { monitorFixture } from '../src/platform/incident-monitor.test-support';
import { scanFixture } from './scan-fixtures';

test.skip(
  process.env.LAICAI_MARKET_PASSIVE_DETAILS_E2E !== '1',
  'Explicit closed passive-disclosure opt-in required',
);
test.use({ serviceWorkers: 'block' });
const ORIGIN = 'http://127.0.0.1:4174',
  DIST = new URL('../dist/', import.meta.url);
const STOCK = 'XSHG:600519',
  ETF = 'TEST:PASSIVE_DETAILS',
  STOCK_NOW = '2026-10-20T12:00:00Z';
const RELEASES = ['12000000-0000-4000-8000-000000000001', '12000000-0000-4000-8000-000000000002'];
const DISCLOSURES = 'laicai.market-disclosures.v1',
  INTENTS = 'laicai.market-query-intents.v1';
const hash = (v: Buffer | string) => createHash('sha256').update(v).digest('hex');
function exact(url: URL, expected: Record<string, string>) {
  return (
    [...url.searchParams].length === Object.keys(expected).length &&
    Object.entries(expected).every(
      ([key, value]) =>
        url.searchParams.getAll(key).length === 1 && url.searchParams.get(key) === value,
    )
  );
}
function target(id = STOCK, release?: string, archived = false) {
  const scope = id === STOCK ? 'real' : 'fixture',
    url = new URL('/?page=market', ORIGIN);
  for (const family of ['market_experiment', 'market_observation']) {
    url.searchParams.set(`${family}_scope`, scope);
    url.searchParams.set(`${family}_instrument`, id);
  }
  url.searchParams.set('market_observation_kind', release ? 'release' : 'fixed');
  if (release) {
    url.searchParams.set('market_observation_release', release);
    url.searchParams.set('market_observation_archived', String(archived));
  }
  return url.href;
}
function documentAllowed(url: URL) {
  const id = url.searchParams.get('market_experiment_instrument'),
    release = url.searchParams.get('market_observation_release'),
    archived = url.searchParams.get('market_observation_archived');
  if (![STOCK, ETF].includes(id ?? '') || url.pathname !== '/') return false;
  if (
    release !== null &&
    (id !== ETF || !RELEASES.includes(release) || !['true', 'false'].includes(archived ?? ''))
  )
    return false;
  return exact(
    url,
    Object.fromEntries(
      new URL(target(id!, release ?? undefined, archived === 'true')).searchParams,
    ),
  );
}
function models() {
  const stock = stockEmptyOverview();
  stock.instrument.capabilities.daily_bars = {
    status: 'available',
    reason_code: 'STOCK_DAILY_DISPLAY_VERIFIED',
    reason: '仅闭合浏览器合成展示合同，不授来源、研究或模拟许可。',
  };
  const etf = publishedFixture(ETF, 'e'.repeat(64));
  etf.instrument.capabilities.profile = {
    status: 'disabled',
    reason_code: 'SYNTHETIC_BROWSER_ONLY',
    reason: '离线测试不收取基金资料。',
  };
  etf.instrument.capabilities.research = {
    status: 'available',
    reason_code: 'SYNTHETIC_BROWSER_ONLY',
    reason: '仅合成注册观察，不是实际研究许可。',
  };
  etf.observations.forEach((row, i) => {
    row.id = hash(`passive-fixed:${i}`);
  });
  etf.context.strategy_result_id = etf.observations[0].id;
  etf.overview.strategy = etf.observations[0];
  const summaries = RELEASES.map((id) => marketStrategySummary(id, ETF));
  const initial = {
    first: queryFixture({ sameDate: true }),
    next: queryFixture({ sameDate: true, offset: 5 }),
  };
  const later = {
    first: queryFixture({ sameDate: true, seconds: 60 }),
    next: queryFixture({ sameDate: true, seconds: 60, offset: 5 }),
  };
  for (const item of [later.first, later.next]) {
    item.snapshot = structuredClone(initial.first.snapshot);
    item.receipt.ordinal = 2;
  }
  const changed = {
    first: queryFixture({ sameDate: true, seconds: 120, cash: '2.34570' }),
    next: queryFixture({ sameDate: true, seconds: 120, cash: '2.34570', offset: 5 }),
  };
  for (const item of [changed.first, changed.next]) item.receipt.ordinal = 3;
  return { stock, etf, summaries, batches: { initial, later, changed } };
}
function emptyDirectory(checked: string) {
  return {
    contract: 'market-experiment-directory/v1',
    scope: 'fixture',
    instrument_id: ETF,
    include_archived: false,
    checked_at: checked,
    simulation_enabled: false,
    context: 'passive-empty-directory-opaque-token',
    total_count: 0,
    items: [],
    next_cursor: null,
  };
}
function registeredHistory(summary: ReturnType<typeof marketStrategySummary>, archived: boolean) {
  return {
    ...marketStrategyHistory(summary),
    include_archived: archived,
    context: `passive-history-opaque-token-${summary.release.id}-${archived}`,
  };
}
async function validateFixtures(value: ReturnType<typeof models>) {
  for (const batch of Object.values(value.batches)) {
    parseStockQuery(batch.first, STOCK);
    parseStockQuery(batch.next, STOCK, 5, {
      cursor: batch.first.next_cursor!,
      previous: batch.first,
    });
  }
  expect(value.batches.initial.first.context.snapshot_id).toBe(
    value.batches.later.first.context.snapshot_id,
  );
  expect(value.batches.initial.first.context.receipt_id).not.toBe(
    value.batches.later.first.context.receipt_id,
  );
  expect(value.batches.changed.first.context.snapshot_id).not.toBe(
    value.batches.initial.first.context.snapshot_id,
  );
  for (const summary of value.summaries)
    for (const includeArchived of [false, true]) {
      const options = {
        scope: 'fixture' as const,
        instrumentId: ETF,
        includeArchived,
        releaseId: summary.release.id,
      };
      parseMarketStrategySummary({ ...summary, include_archived: includeArchived }, options);
      parseMarketStrategyHistory(
        registeredHistory(summary, includeArchived),
        { ...options, limit: 20 },
        summary.release,
      );
    }
  const native = globalThis.fetch;
  globalThis.fetch = async (input) => {
    const url = new URL(String(input), 'http://memory.invalid');
    expect(url.pathname).toBe('/api/v1/market-experiments');
    expect(
      exact(url, { instrument_id: ETF, scope: 'fixture', include_archived: 'false', limit: '20' }),
    ).toBe(true);
    return new Response(JSON.stringify(emptyDirectory(MARKET_STRATEGY_NOW)), {
      status: 200,
      headers: { 'Content-Type': 'application/json', 'Cache-Control': 'no-store' },
    });
  };
  try {
    expect(
      (await getMarketExperimentDirectory({ instrumentId: ETF, scope: 'fixture', limit: 20 }))
        .items,
    ).toHaveLength(0);
  } finally {
    globalThis.fetch = native;
  }
  return {
    admission: 'production-pure-parsers-and-in-memory-directory-getter-no-IO',
    batches: ['initial', 'same-snapshot-new-receipt', 'new-snapshot'],
    releases: RELEASES,
    include_archived: [false, true],
  };
}
// Explicit pure admission has no page fixture, artifact input, listener or source IO.
if (process.env.LAICAI_MARKET_PASSIVE_DETAILS_VALIDATE_ONLY === '1')
  await validateFixtures(models());
async function fixture(page: Page, family: 'stock' | 'registered') {
  const value = models(),
    checked = family === 'stock' ? STOCK_NOW : MARKET_STRATEGY_NOW,
    admission = await validateFixtures(value);
  const state = {
    head: 'initial' as 'initial' | 'later' | 'changed',
    experimentStatus: 200,
    phase: 'initial',
    stockDelayMs: 0,
  };
  const assets = new Map<string, string>([
    ['/', hash(await readFile(new URL('index.html', DIST)))],
  ]);
  for (const name of await readdir(new URL('assets/', DIST))) {
    expect(name).toMatch(/^[A-Za-z0-9_-][A-Za-z0-9._-]*$/);
    assets.set(`/assets/${name}`, hash(await readFile(new URL(`assets/${name}`, DIST))));
  }
  const plans: {
    method: string;
    path: string;
    query: string;
    status: number;
    phase: string;
    planned_body_sha256: string;
  }[] = [];
  const received: {
    path: string;
    query: string;
    status: number;
    headers: Record<string, string>;
    capture: string;
    body_sha256: string | null;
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
            expect(hash(bytes)).toBe(assets.get(url.pathname));
            downloads.push({ path: url.pathname, sha256: hash(bytes), size: bytes.length });
          } catch {
            errors.push(`asset:${url.pathname}`);
          }
        })(),
      );
    else if (url.pathname.startsWith('/api/')) {
      const item = {
        path: decodeURIComponent(url.pathname),
        query: url.search,
        status: response.status(),
        headers: response.headers(),
        capture: 'pending',
        body_sha256: null as string | null,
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
            item.body_sha256 = hash(await response.body());
            item.capture = 'hashed';
          } catch {
            item.capture = 'read_failed';
            errors.push(`body:${url.pathname}`);
          }
        })(),
      );
    }
  });
  await page.addInitScript((at) => {
    const NativeDate = Date,
      fixed = NativeDate.parse(at);
    Object.defineProperty(window, 'Date', {
      configurable: true,
      writable: true,
      value: new Proxy(NativeDate, {
        construct(t, args, nt) {
          return Reflect.construct(t, args.length ? args : [fixed], nt);
        },
        apply() {
          return new NativeDate(fixed).toString();
        },
        get(t, key, receiver) {
          return key === 'now' ? () => fixed : Reflect.get(t, key, receiver);
        },
      }),
    });
    if (sessionStorage.getItem('laicai.passive.fixture-initialized') !== '1') {
      sessionStorage.clear();
      localStorage.clear();
      sessionStorage.setItem('laicai.passive.fixture-initialized', '1');
      sessionStorage.setItem('laicai.mode', '"real"');
    }
    Object.defineProperty(window, '__passiveDocument', { value: crypto.randomUUID() });
  }, checked);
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
      if (!assets.has(path) || (path === '/' ? !documentAllowed(url) : url.search !== ''))
        return reject();
      await route.continue();
      return;
    }
    let body: unknown,
      status = 200;
    if (path === '/api/v1/instruments' && exact(url, {}))
      body = {
        items: [value.stock.instrument, value.etf.instrument],
        catalog_source: 'configured_candidate',
      };
    else if (path === '/api/v1/market-categories' && exact(url, {}))
      body = categoryFixture([STOCK, ETF]);
    else if (path === '/api/v1/watchlist' && exact(url, {})) body = { items: [], total: 0 };
    else if (path === `/api/v1/instruments/${STOCK}/overview` && exact(url, {})) body = value.stock;
    else if (path === `/api/v1/instruments/${STOCK}/stock-profile` && exact(url, {}))
      body = stockProfileFixture();
    else if (path === `/api/v1/instruments/${STOCK}/stock-daily` && exact(url, {}))
      body = stockDailyFixture();
    else if (path === `/api/v1/instruments/${STOCK}/stock-daily-refresh` && exact(url, {}))
      body = stockDailyRefreshFixture();
    else if (path === `/api/v1/instruments/${STOCK}/stock-profile-refresh` && exact(url, {}))
      body = {
        ...stockProfileRefreshFixture(),
        checked_at: checked,
        expires_at: '2026-10-20T12:01:00Z',
        last_attempt_at: '2026-10-20T11:00:00Z',
        last_finished_at: '2026-10-20T11:00:30Z',
        last_success_at: '2026-10-20T11:00:30Z',
        next_attempt_at: '2026-10-20T23:00:30Z',
      };
    else if (path === `/api/v1/instruments/${STOCK}/stock-distributions`) {
      const current = value.batches[state.head],
        cursor = url.searchParams.get('cursor');
      if (
        !exact(url, { limit: '5', ...(cursor ? { cursor } : {}) }) ||
        (cursor !== null && cursor !== current.first.next_cursor)
      )
        return reject();
      body = cursor ? current.next : current.first;
    } else if (path === `/api/v1/instruments/${ETF}/overview` && exact(url, {}))
      body = value.etf.overview;
    else if (
      path === `/api/v1/instruments/${ETF}/bars` &&
      ['1m', '3m', '6m', '1y'].some((interval) =>
        exact(url, { view_context: value.etf.context.id, interval }),
      )
    )
      body = value.etf.barResponse;
    else if (
      path === `/api/v1/instruments/${ETF}/observations` &&
      exact(url, { view_context: value.etf.context.id, limit: '3' })
    )
      body = {
        instrument_id: ETF,
        data_mode: 'fixture',
        items: value.etf.observations.slice(0, 3),
        next_cursor: null,
        as_of: value.etf.context.quote_cutoff,
        view_context: value.etf.context,
      };
    else if (path === `/api/v1/instruments/${ETF}/distributions` && exact(url, { limit: '20' }))
      body = { ...TEST_SECTION, instrument_id: ETF };
    else if (path === '/api/v1/research/collection-status' && exact(url, {}))
      body = TEST_COLLECTION_STATUS;
    else if (path === '/api/v1/strategies/templates' && exact(url, {}))
      body = { items: TEMPLATE_FIXTURES };
    else if (path === '/api/v1/strategies/drafts' && exact(url, {})) body = { items: [] };
    else if (
      path === '/api/v1/strategies/overview' &&
      exact(url, { scope: 'real', include_archived: 'false', sort: 'published' })
    )
      body = {
        ...overviewFixture(0),
        checked_at: checked,
        expires_at: new Date(Date.parse(checked) + 60_000).toISOString(),
      };
    else if (
      path === '/api/v1/system/alerts' &&
      exact(url, { scope: 'real', status: 'active', limit: '20' })
    )
      body = {
        scope: 'real',
        checked_at: checked,
        coverage: [...ALERT_COVERAGE],
        counts: { active: 0, waiting: 0, recovered: 0, closed: 0 },
        attention: testAttention([]),
        filtered_count: 0,
        items: [],
        next_cursor: null,
      };
    else if (path === '/api/v1/system/scans' && exact(url, { scope: 'real' }))
      body = scanFixture('real', checked);
    else if (path === '/api/v1/system/incident-monitor' && exact(url, { scope: 'real' }))
      body = monitorFixture('real', checked, 'disabled');
    else if (
      path === '/api/v1/market-experiments' &&
      exact(url, { instrument_id: ETF, scope: 'fixture', include_archived: 'false', limit: '20' })
    ) {
      status = state.experimentStatus;
      body =
        status === 200
          ? emptyDirectory(checked)
          : { detail: { code: 'MARKET_EXPERIMENT_ACCOUNT_UNAVAILABLE' } };
    } else {
      const match = /^\/api\/v1\/market-strategies\/([0-9a-f-]{36})(\/observations)?$/.exec(path),
        summary = value.summaries.find((item) => item.release.id === match?.[1]),
        archived = url.searchParams.get('include_archived');
      if (
        !summary ||
        !['true', 'false'].includes(archived ?? '') ||
        !exact(url, {
          instrument_id: ETF,
          scope: 'fixture',
          include_archived: archived!,
          ...(match?.[2] ? { limit: '20' } : {}),
        })
      )
        return reject();
      body = match?.[2]
        ? registeredHistory(summary, archived === 'true')
        : { ...summary, include_archived: archived === 'true' };
    }
    const json = JSON.stringify(body);
    plans.push({
      method: request.method(),
      path,
      query: url.search,
      status,
      phase: state.phase,
      planned_body_sha256: hash(json),
    });
    if (
      state.stockDelayMs &&
      path.startsWith(`/api/v1/instruments/${STOCK}/`) &&
      [
        'overview',
        'stock-profile',
        'stock-daily',
        'stock-daily-refresh',
        'stock-profile-refresh',
      ].includes(path.split('/').at(-1)!)
    )
      await new Promise((resolve) => setTimeout(resolve, state.stockDelayMs));
    await route.fulfill({
      status,
      contentType: 'application/json',
      headers: { 'Cache-Control': 'no-store' },
      body: json,
    });
  });
  return {
    value,
    state,
    admission,
    plans,
    received,
    assets,
    downloads,
    rejected,
    errors,
    pending,
    read: (path: string) => plans.filter((item) => item.path === path),
  };
}
type Fixture = Awaited<ReturnType<typeof fixture>>;
const dailyPlan = (page: Page) =>
  page.locator('.stock-daily-refresh-status > details.stock-refresh-details');
const profilePlan = (page: Page) =>
  page.locator(
    '.stock-refresh-status:not(.stock-daily-refresh-status) > details.stock-refresh-details',
  );
const queryOuter = (page: Page) => page.locator('details.stock-query-history');
const queryRows = (page: Page) => page.locator('.stock-query-row');
const queryBatch = (page: Page) => page.locator('details.stock-query-evidence');
const rowRaw = (page: Page) => queryRows(page).first().locator('details.stock-query-raw');
const pageProof = (page: Page, round = 0, pageNo = 0) =>
  page
    .locator('.stock-query-round')
    .nth(round)
    .locator('details.stock-query-page-proof')
    .nth(pageNo);
const context = (page: Page) => page.locator('details.msc-context');
const experiment = (page: Page) => page.getByRole('region', { name: '所选实验摘要', exact: true });
async function openDetails(detail: Locator) {
  if ((await detail.getAttribute('open')) === null)
    await detail.locator(':scope > summary').click();
  await expect(detail).toHaveAttribute('open', '');
}
async function frame(page: Page) {
  await page.evaluate(
    () =>
      new Promise<void>((resolve) =>
        requestAnimationFrame(() => requestAnimationFrame(() => resolve())),
      ),
  );
}
async function documentState(page: Page) {
  return page.evaluate(() => ({
    id: (window as Window & { __passiveDocument?: string }).__passiveDocument,
    href: location.href,
    history_length: history.length,
    navigation: (
      performance.getEntriesByType('navigation')[0] as PerformanceNavigationTiming | undefined
    )?.type,
    state: history.state,
    y: scrollY,
    native_now: performance.now(),
  }));
}
async function stockReading(page: Page) {
  return page.evaluate(() => {
    const section = document.querySelector('#stock-sources')!,
      plan = document.querySelector(
        '.stock-refresh-status:not(.stock-daily-refresh-status) > details',
      )!,
      header = document.querySelector('.site-header')!.getBoundingClientRect();
    const rect = section.getBoundingClientRect(),
      detail = plan.getBoundingClientRect();
    return {
      y: scrollY,
      native_now: performance.now(),
      header_bottom: header.bottom,
      section: { top: rect.top, bottom: rect.bottom, height: rect.height },
      detail: { top: detail.top, bottom: detail.bottom, height: detail.height },
      offset: header.bottom - rect.top,
      state: history.state,
      locator: JSON.parse(sessionStorage.getItem('laicai.market-reading-positions.v1') ?? 'null')
        ?.items?.['real:XSHG:600519'],
      focused: document.activeElement?.textContent?.trim(),
    };
  });
}
async function trustedWheel(page: Page, delta: number) {
  await page.evaluate(() => {
    const events: { trusted: boolean; delta: number; at: number }[] = [];
    Object.defineProperty(window, '__passiveWheel', { configurable: true, value: events });
    addEventListener(
      'wheel',
      (event) =>
        events.push({ trusted: event.isTrusted, delta: event.deltaY, at: performance.now() }),
      { once: true, capture: true, passive: true },
    );
  });
  const before = await page.evaluate(() => ({ y: scrollY, at: performance.now() }));
  await page.mouse.move(8, page.viewportSize()!.height / 2);
  await page.mouse.wheel(0, delta);
  await expect
    .poll(() =>
      page.evaluate(
        () => (window as Window & { __passiveWheel?: unknown[] }).__passiveWheel?.length,
      ),
    )
    .toBe(1);
  await expect
    .poll(() => page.evaluate((y) => Math.abs(scrollY - y), before.y))
    .toBeGreaterThanOrEqual(0.5);
  await expect
    .poll(() =>
      page.evaluate(async () => {
        const y = scrollY;
        await new Promise<void>((resolve) =>
          requestAnimationFrame(() => requestAnimationFrame(() => resolve())),
        );
        return y === scrollY;
      }),
    )
    .toBe(true);
  const events = await page.evaluate(
    () =>
      (window as Window & { __passiveWheel?: { trusted: boolean; delta: number; at: number }[] })
        .__passiveWheel,
  );
  expect(events).toHaveLength(1);
  expect(events![0]).toMatchObject({ trusted: true, delta });
  return {
    before,
    events,
    after: await page.evaluate(() => ({ y: scrollY, at: performance.now() })),
  };
}
async function saved(page: Page) {
  const value = await page.evaluate(
    ({ disclosure, intents }) => ({
      disclosures: JSON.parse(sessionStorage.getItem(disclosure) ?? 'null'),
      intents: JSON.parse(sessionStorage.getItem(intents) ?? 'null'),
    }),
    { disclosure: DISCLOSURES, intents: INTENTS },
  );
  for (const state of [value.disclosures, value.intents]) {
    if (state === null) continue;
    expect(Object.keys(state).sort()).toEqual(['items', 'version']);
    expect(state.version).toBe(1);
    for (const entries of Object.values(state.items) as Record<string, unknown>[])
      for (const item of Object.values(entries)) expect(typeof item).toBe('boolean');
  }
  return value;
}
async function screenshot(page: Page, info: TestInfo, name: string) {
  const geometry = await page.evaluate(() => ({
    client_width: document.documentElement.clientWidth,
    scroll_width: document.documentElement.scrollWidth,
  }));
  expect(geometry.scroll_width).toBeLessThanOrEqual(geometry.client_width + 1);
  const bytes = await page.screenshot({ path: info.outputPath(name), animations: 'disabled' });
  return {
    name,
    sha256: hash(bytes),
    width: bytes.readUInt32BE(16),
    height: bytes.readUInt32BE(20),
    geometry,
  };
}
type Evidence = { stages: unknown[]; screenshots: Awaited<ReturnType<typeof screenshot>>[] };
async function scenario(
  page: Page,
  info: TestInfo,
  family: 'stock' | 'registered',
  body: (setup: Fixture, evidence: Evidence) => Promise<void>,
) {
  const setup = await fixture(page, family),
    proof: Evidence = { stages: [], screenshots: [] },
    start = new Date().toISOString();
  let passed = false;
  try {
    await body(setup, proof);
    passed = true;
  } finally {
    await Promise.all(setup.pending);
    await writeFile(
      info.outputPath('market-passive-details-proof.json'),
      JSON.stringify(
        {
          contract: 'market-passive-details-offline/v1',
          fixture: 'closed-synthetic-public-DTOs-not-source-or-API',
          project: info.project.name,
          viewport: page.viewportSize(),
          engineering305_not_real320: info.project.name === 'engineering-305',
          started_at: start,
          finished_at: new Date().toISOString(),
          browser_version: page.context().browser()?.version(),
          clock: 'Date-only-native-performance-navigation-timers',
          ...proof,
          admission: setup.admission,
          seal_runner_status: info.status,
          seal_runner_error_count: info.errors.length,
          status:
            passed &&
            info.status === 'passed' &&
            !info.errors.length &&
            !setup.errors.length &&
            !setup.rejected.length
              ? 'passed'
              : 'incomplete',
          route_plans_not_received_HTTP: setup.plans,
          received_HTTP: setup.received,
          expected_assets: Object.fromEntries(setup.assets),
          asset_downloads: setup.downloads,
          rejected: setup.rejected,
          page_errors: setup.errors,
        },
        null,
        2,
      ) + '\n',
      { flag: 'wx' },
    );
    expect(setup.errors).toEqual([]);
    expect(setup.rejected).toEqual([]);
  }
}

test('stock refresh plans survive genuine reload and Activity without reading a query or changing facts', async ({
  page,
}, info) => {
  await scenario(page, info, 'stock', async (setup, proof) => {
    await page.goto(target(), { waitUntil: 'domcontentloaded' });
    await expect(page.locator('.stock-daily-chart .price-chart canvas')).toHaveCount(1);
    await expect(dailyPlan(page)).toHaveCount(1);
    await expect(profilePlan(page)).toHaveCount(1);
    const range = page
      .getByRole('group', { name: '股票日线区间', exact: true })
      .getByRole('button', { name: '3 月', exact: true });
    await range.click();
    await expect(range).toHaveAttribute('aria-pressed', 'true');
    await openDetails(dailyPlan(page));
    await openDetails(profilePlan(page));
    await profilePlan(page).evaluate((element) => {
      const header = document.querySelector('.site-header')!.getBoundingClientRect().bottom;
      scrollTo({
        top: scrollY + element.getBoundingClientRect().top + 32 - header,
        behavior: 'instant',
      });
    });
    const originalRead = await trustedWheel(page, -1);
    await expect
      .poll(async () => {
        const reading = await stockReading(page);
        return (
          reading.locator?.sectionId === 'stock-sources' &&
          Math.abs(reading.locator.offset - reading.offset) <= 2 &&
          reading.state.laicaiEntryScrollKey === reading.state.laicaiEntryId &&
          Math.abs(reading.state.laicaiEntryScroll - reading.y) <= 2
        );
      })
      .toBe(true);
    const before = await documentState(page),
      readingBefore = await stockReading(page),
      beforeReads = setup.plans.length;
    proof.screenshots.push(
      await screenshot(page, info, 'stock-two-plans-before-document-reload.png'),
    );
    setup.state.phase = 'document-reload-delayed-250ms';
    setup.state.stockDelayMs = 250;
    await page.reload({ waitUntil: 'domcontentloaded' });
    await expect(dailyPlan(page)).toHaveCount(1);
    await expect(profilePlan(page)).toHaveCount(1);
    await frame(page);
    const after = await documentState(page),
      states = {
        daily: await dailyPlan(page).getAttribute('open'),
        profile: await profilePlan(page).getAttribute('open'),
      };
    proof.stages.push({
      phase: 'real-reload-original-open-attributes',
      before,
      after,
      states,
      original_read: originalRead,
      original_position: readingBefore,
      injected_response_delay_ms: 250,
    });
    proof.screenshots.push(
      await screenshot(page, info, 'stock-two-plans-after-document-reload.png'),
    );
    await expect(dailyPlan(page)).toHaveAttribute('open', '');
    await expect(profilePlan(page)).toHaveAttribute('open', '');
    expect(after.id).not.toBe(before.id);
    expect(after.navigation).toBe('reload');
    await expect(range).toHaveAttribute('aria-pressed', 'true');
    expect(after.state.laicaiEntryId).toBe(before.state.laicaiEntryId);
    await expect
      .poll(async () => Math.abs((await stockReading(page)).y - readingBefore.y))
      .toBeLessThanOrEqual(2);
    const restored = await stockReading(page);
    expect(Math.abs(restored.offset - readingBefore.offset)).toBeLessThanOrEqual(2);
    const values = await saved(page);
    expect(values.disclosures.items[`real:${STOCK}`]['stock.daily-refresh-evidence']).toBe(true);
    expect(values.disclosures.items[`real:${STOCK}`]['stock.profile-refresh-evidence']).toBe(true);
    expect(setup.read(`/api/v1/instruments/${STOCK}/stock-distributions`)).toHaveLength(0);
    const original = await dailyPlan(page).elementHandle(),
      originalProfile = await profilePlan(page).elementHandle(),
      primary = page.getByRole('navigation', { name: '主导航', exact: true });
    const facts = ['stock-daily', 'stock-profile'].map(
      (suffix) => setup.read(`/api/v1/instruments/${STOCK}/${suffix}`).length,
    );
    setup.state.phase = 'Activity-return-delayed-250ms';
    await openAdvancedTools(page);
    await primary.getByRole('button', { name: '策略', exact: true }).click();
    await expect(page.getByTestId('strategy-overview')).toBeVisible();
    const hiddenReads = setup.plans.length,
      marketButton = primary.getByRole('button', { name: '市场', exact: true });
    await frame(page);
    expect(setup.plans.length).toBe(hiddenReads);
    const returnedAt = await page.evaluate(() => performance.now());
    await marketButton.click();
    await expect(dailyPlan(page)).toHaveAttribute('open', '');
    await expect(profilePlan(page)).toHaveAttribute('open', '');
    expect(await original!.evaluate((node) => node.isConnected)).toBe(true);
    expect(await originalProfile!.evaluate((node) => node.isConnected)).toBe(true);
    await expect(range).toHaveAttribute('aria-pressed', 'true');
    await expect(marketButton).toBeFocused();
    await expect
      .poll(async () => Math.abs((await stockReading(page)).y - restored.y))
      .toBeLessThanOrEqual(2);
    expect(
      ['stock-daily', 'stock-profile'].map(
        (suffix) => setup.read(`/api/v1/instruments/${STOCK}/${suffix}`).length,
      ),
    ).toEqual(facts);
    const beforeUser = await stockReading(page),
      away = await trustedWheel(page, -480);
    expect(away.events![0].at - returnedAt).toBeLessThan(5000);
    expect(away.after.y).toBeLessThan(beforeUser.y - 400);
    await page.waitForTimeout(5250);
    const stayed = await stockReading(page);
    expect(stayed.native_now - returnedAt).toBeGreaterThanOrEqual(5250);
    expect(Math.abs(stayed.y - away.after.y)).toBeLessThanOrEqual(2);
    await expect(dailyPlan(page)).toHaveAttribute('open', '');
    await expect(profilePlan(page)).toHaveAttribute('open', '');
    await expect(marketButton).toBeFocused();
    expect(setup.read(`/api/v1/instruments/${STOCK}/stock-distributions`)).toHaveLength(0);
    proof.stages.push({
      phase: 'Activity-existing-DOM-passive-only-user-scroll-cancels',
      original_DOM_retained: true,
      focus_not_stolen_from_market_button: true,
      restored,
      before_user: beforeUser,
      returned_at: returnedAt,
      trusted_away: away,
      after_original_deadline: stayed,
      calls_after_original_reload_start: setup.plans.slice(beforeReads),
      saved: await saved(page),
    });
  });
});
test('query row snapshot identity and receipt-bound batch and page preferences cannot leak across new evidence', async ({
  page,
}, info) => {
  await scenario(page, info, 'stock', async (setup, proof) => {
    await page.goto(target(), { waitUntil: 'domcontentloaded' });
    await openDetails(queryOuter(page));
    await expect(queryRows(page)).toHaveCount(5);
    await openDetails(rowRaw(page));
    await openDetails(queryBatch(page));
    await openDetails(pageProof(page));
    await expect(pageProof(page, 1)).not.toHaveAttribute('open', '');
    const queryPath = `/api/v1/instruments/${STOCK}/stock-distributions`,
      before = await documentState(page);
    expect(setup.read(queryPath)).toHaveLength(1);
    await page.reload({ waitUntil: 'domcontentloaded' });
    await expect(queryRows(page)).toHaveCount(5);
    await expect(rowRaw(page)).toHaveAttribute('open', '');
    await expect(queryBatch(page)).toHaveAttribute('open', '');
    await expect(pageProof(page)).toHaveAttribute('open', '');
    expect(setup.read(queryPath)).toHaveLength(2);
    expect((await documentState(page)).id).not.toBe(before.id);
    await pageProof(page).scrollIntoViewIfNeeded();
    proof.screenshots.push(
      await screenshot(page, info, 'query-fresh-five-and-original-passive-evidence.png'),
    );
    setup.state.head = 'later';
    await page.getByRole('button', { name: '重新读取查询', exact: true }).click();
    await expect(queryRows(page)).toHaveCount(5);
    await expect(queryBatch(page).locator('.stock-query-identifiers')).toContainText(
      setup.value.batches.later.first.context.receipt_id,
    );
    await expect(rowRaw(page)).toHaveAttribute('open', '');
    await expect(queryBatch(page)).not.toHaveAttribute('open', '');
    await expect(pageProof(page)).not.toHaveAttribute('open', '');
    await openDetails(queryBatch(page));
    await openDetails(pageProof(page));
    setup.state.head = 'changed';
    await page.getByRole('button', { name: '重新读取查询', exact: true }).click();
    await expect(queryRows(page)).toHaveCount(5);
    await expect(queryRows(page).first()).toContainText('2.3457');
    await expect(rowRaw(page)).not.toHaveAttribute('open', '');
    await expect(queryBatch(page)).not.toHaveAttribute('open', '');
    await expect(pageProof(page)).not.toHaveAttribute('open', '');
    expect(setup.read(queryPath)).toHaveLength(4);
    expect(
      setup.read(queryPath).every((read) => !new URLSearchParams(read.query).has('cursor')),
    ).toBe(true);
    const stored = await saved(page);
    expect(
      stored.disclosures.items[`real:${STOCK}`][
        `stock.query-row:${setup.value.batches.initial.first.context.snapshot_id}:1`
      ],
    ).toBe(true);
    proof.stages.push({
      phase: 'same-snapshot-receipt-then-new-snapshot',
      original: setup.value.batches.initial.first.context,
      later: setup.value.batches.later.first.context,
      changed: setup.value.batches.changed.first.context,
      fresh_prefix_only: 5,
      saved: stored,
    });
    await queryOuter(page).scrollIntoViewIfNeeded();
    proof.screenshots.push(
      await screenshot(page, info, 'query-new-snapshot-closed-passive-evidence.png'),
    );
  });
});
test('registered context preference follows release and archived filter while displaying only the current token', async ({
  page,
}, info) => {
  await scenario(page, info, 'registered', async (setup, proof) => {
    const visit = async (release: string, archived: boolean) => {
      await page.goto(target(ETF, release, archived), { waitUntil: 'domcontentloaded' });
      await expect(context(page)).toHaveCount(1);
      await expect(context(page).locator('code')).toHaveText(
        `passive-history-opaque-token-${release}-${archived}`,
      );
    };
    await visit(RELEASES[0], false);
    await openDetails(context(page));
    const before = await documentState(page);
    await page.reload({ waitUntil: 'domcontentloaded' });
    await expect(context(page)).toHaveAttribute('open', '');
    expect((await documentState(page)).id).not.toBe(before.id);
    await context(page).scrollIntoViewIfNeeded();
    proof.screenshots.push(
      await screenshot(page, info, 'registered-context-restored-after-reload.png'),
    );
    await visit(RELEASES[1], false);
    await expect(context(page)).not.toHaveAttribute('open', '');
    await openDetails(context(page));
    await visit(RELEASES[0], true);
    await expect(context(page)).not.toHaveAttribute('open', '');
    await openDetails(context(page));
    await page.reload({ waitUntil: 'domcontentloaded' });
    await expect(context(page)).toHaveAttribute('open', '');
    await visit(RELEASES[0], false);
    await expect(context(page)).toHaveAttribute('open', '');
    const stored = await saved(page),
      text = JSON.stringify(stored.disclosures);
    expect(text).not.toContain('passive-history-opaque-token');
    expect(text).not.toContain(MARKET_STRATEGY_NOW);
    for (const key of [
      `strategy.history-context:${RELEASES[0]}:0`,
      `strategy.history-context:${RELEASES[0]}:1`,
      `strategy.history-context:${RELEASES[1]}:0`,
    ])
      expect(stored.disclosures.items[`fixture:${ETF}`][key]).toBe(true);
    expect(setup.read('/api/v1/market-strategies')).toHaveLength(0);
    expect(setup.plans.every((read) => !new URLSearchParams(read.query).has('cursor'))).toBe(true);
    proof.stages.push({
      phase: 'release-and-archive-independent-bools',
      saved: stored,
      displayed_current_context: await context(page).locator('code').textContent(),
    });
    await context(page).scrollIntoViewIfNeeded();
    proof.screenshots.push(
      await screenshot(page, info, 'registered-release-and-archive-isolated-context.png'),
    );
  });
});
test('empty experiment gate explanation restores but never revives a withdrawn or failed directory', async ({
  page,
}, info) => {
  await scenario(page, info, 'registered', async (setup, proof) => {
    await page.goto(target(ETF), { waitUntil: 'domcontentloaded' });
    await expect(experiment(page)).toBeVisible();
    expect(setup.read('/api/v1/market-experiments')).toHaveLength(0);
    await experiment(page).getByRole('button', { name: '选择实验', exact: true }).click();
    const gates = experiment(page).locator('details.me-data-gates');
    await expect(gates).toHaveCount(1);
    await openDetails(gates);
    expect(setup.read('/api/v1/market-experiments')).toHaveLength(1);
    await page.reload({ waitUntil: 'domcontentloaded' });
    await expect(gates).toHaveAttribute('open', '');
    expect(setup.read('/api/v1/market-experiments')).toHaveLength(2);
    await gates.scrollIntoViewIfNeeded();
    proof.screenshots.push(
      await screenshot(page, info, 'empty-experiment-gates-restored-after-fresh-directory.png'),
    );
    setup.state.experimentStatus = 403;
    await experiment(page).getByRole('button', { name: '重读实验目录', exact: true }).click();
    await expect(experiment(page).getByRole('alert')).toBeVisible();
    await expect(gates).toHaveCount(0);
    setup.state.experimentStatus = 503;
    await experiment(page).getByRole('button', { name: '重读实验目录', exact: true }).click();
    await expect(experiment(page).getByRole('alert')).toBeVisible();
    await expect(gates).toHaveCount(0);
    await expect(
      experiment(page).getByRole('button', { name: '创建实验（未开放）', exact: true }),
    ).toHaveCount(0);
    const withdrawn = await saved(page);
    expect(withdrawn.disclosures.items[`fixture:${ETF}`]['experiment.data-gates']).toBe(true);
    proof.stages.push({
      phase: 'passive-bool-does-not-authorize-directory',
      saved: withdrawn,
      status_sequence: setup.read('/api/v1/market-experiments').map((read) => read.status),
      gates_after403_then503: 0,
    });
    await experiment(page).scrollIntoViewIfNeeded();
    proof.screenshots.push(
      await screenshot(page, info, 'empty-experiment-withdrawn-then-failed-no-gates.png'),
    );
    setup.state.experimentStatus = 200;
    await experiment(page).getByRole('button', { name: '重读实验目录', exact: true }).click();
    await expect(gates).toHaveAttribute('open', '');
    expect(setup.read('/api/v1/market-experiments').map((read) => read.status)).toEqual([
      200, 200, 403, 503, 200,
    ]);
    expect(
      setup
        .read('/api/v1/market-experiments')
        .every((read) => !new URLSearchParams(read.query).has('cursor')),
    ).toBe(true);
  });
});
