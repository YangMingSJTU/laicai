import { createHash } from 'node:crypto';
import { readFile, readdir, writeFile } from 'node:fs/promises';
import {
  expect,
  test,
  type Browser,
  type BrowserContext,
  type Page,
  type Response,
  type TestInfo,
} from '@playwright/test';
import { OFFLINE_ORIGIN as ORIGIN } from './offline-origin';
import { getOverview, getPublishedBars } from '../src/market/api';
import {
  categoryFixture,
  TEST_COLLECTION_STATUS,
  TEST_SECTION,
} from '../src/market/api.test-support';
import { publishedFixture } from '../src/market/published.test-support';
import {
  etfCoverageFixture,
  stockCoverageFixture,
} from '../src/market/market-coverage.test-support';
import { getStockDaily } from '../src/market/stock-daily-api';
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

test.skip(
  process.env.LAICAI_MARKET_LOAD_PERFORMANCE_E2E !== '1',
  'Explicit cold-render opt-in required',
);
const ETF = 'TEST:LOAD_PERFORMANCE_ETF',
  STOCK = 'XSHG:600519';
const DIST = new URL('../dist/', import.meta.url),
  SAMPLE_COUNT = 5;
const hash = (value: Buffer | string) => createHash('sha256').update(value).digest('hex');
type Surface = 'etf' | 'stock';
type Entry = { path: string; query: string; status: number; body_sha256: string };
type Received = Omit<Entry, 'body_sha256'> & {
  body_sha256: string | null;
  capture: string;
  headers: Record<string, string>;
};
type Download = { path: string; bytes: number; sha256: string };
type Probe = {
  document_id: string;
  done: boolean;
  failure: string | null;
  time_origin: number;
  first_core_ms: number | null;
  first_curve_pixels_ms: number | null;
  chart_next_frame_ms: number | null;
  blue_pixels: number;
  raf_samples: number;
  core_rectangle: Record<string, number> | null;
  chart_rectangle: Record<string, number> | null;
  chart_offscreen_at_ready: boolean | null;
  chart_partially_visible_at_ready: boolean | null;
  navigation: Record<string, unknown> | null;
  resources: Record<string, unknown>[];
  paints: { name: string; startTime: number; duration: number }[];
  longtasks: { startTime: number; duration: number }[];
  viewport: { width: number; layout_width: number; height: number; scroll_y: number; dpr: number };
};
type Witness = typeof window & { __marketLoad: Probe };
const key = (path: string, values: Record<string, string> = {}) => {
  const query = new URLSearchParams(values);
  query.sort();
  return path + (query.size ? '?' + query : '');
};

function models(checked: string) {
  const etf = publishedFixture(ETF, hash('load-snapshot-1250'));
  const end = Date.parse('2026-10-20T00:00:00Z');
  const bars: typeof etf.barResponse.items = Array.from({ length: 1250 }, (_, index) => {
    const date = new Date(end - (1249 - index) * 86_400_000).toISOString().slice(0, 10);
    const cents = 200 + index;
    return {
      ...etf.barResponse.items[0],
      id: hash('load-bar-' + index),
      trading_date: date,
      open: (cents / 100).toFixed(2),
      close: (cents / 100).toFixed(2),
      high: ((cents + 1) / 100).toFixed(2),
      low: ((cents - 1) / 100).toFixed(2),
      completed_at: date + 'T07:00:00Z',
      received_at: date + 'T07:30:00Z',
      raw_hash: hash('load-raw-' + index),
      ma5: index < 4 ? null : ((cents - 2) / 100).toFixed(3),
      ma20: index < 19 ? null : ((cents - 9.5) / 100).toFixed(3),
    };
  });
  const last = bars.at(-1)!;
  etf.context.quote_cutoff = last.received_at;
  const observation = {
    ...etf.observations[0],
    id: hash('load-observation'),
    decision_date: last.trading_date,
    observed_at: last.trading_date + 'T08:00:00Z',
    ma5: last.ma5!,
    ma20: last.ma20!,
    snapshot_id: etf.context.snapshot_id,
    input_hash: hash('load-input'),
    inputs: {
      calendar_id: 'synthetic-calendar-v1',
      cutoff: last.received_at,
      sample_count: bars.length,
      bars: bars.slice(-20),
    },
  };
  etf.observations = [observation];
  etf.context.strategy_result_id = observation.id;
  etf.overview.strategy = observation;
  etf.overview.quote = {
    ...last,
    previous_close: bars.at(-2)!.close,
    change: '0.01',
    change_ratio: String(0.01 / Number(bars.at(-2)!.close)),
    as_of: last.completed_at,
  };
  Object.assign(etf.overview.provenance!, {
    calendar_covered_start: bars[0].trading_date,
    calendar_covered_end: last.trading_date,
    calendar_as_of: last.received_at,
    input_hash: observation.input_hash,
  });
  etf.instrument.capabilities.profile = {
    status: 'disabled',
    reason_code: 'FIXTURE_ONLY',
    reason: 'Closed synthetic load fixture; not source or permission evidence.',
  };
  Object.assign(etf.barResponse, { items: bars, as_of: last.trading_date });
  etf.barResponse.coverage = etfCoverageFixture(etf.barResponse, etf.overview.provenance, checked);
  // Natural-day sessions are explicitly synthetic, not 1250 real trading sessions.
  const selected = bars.filter((row) => row.trading_date >= '2026-07-20');
  const stock = stockDailyFixture();
  const stockRows: typeof stock.snapshot.fact.rows = [];
  for (let tick = Date.parse('2026-01-05T00:00:00Z'); tick <= end; tick += 86_400_000) {
    const day = new Date(tick);
    if (day.getUTCDay() === 0 || day.getUTCDay() === 6) continue;
    const date = day.toISOString().slice(0, 10),
      close = 1000 + stockRows.length;
    stockRows.push({
      ...stock.snapshot.fact.rows[2],
      date,
      open: String(close - 2),
      high: String(close + 1),
      low: String(close - 3),
      close: String(close),
      preclose: String(close - 1),
      raw_hash: hash('load-stock-' + date),
    });
  }
  stock.snapshot.fact.rows = stockRows;
  Object.assign(stock.snapshot.fact.range, {
    first_date: stockRows[0].date,
    last_date: stockRows.at(-1)!.date,
    count: stockRows.length,
  });
  stock.coverage = stockCoverageFixture(stock, checked);
  // This closed DTO has explicit later-session witnesses, not inferred missing bars.
  const later = ['2026-10-21', '2026-10-22', '2026-10-23'].filter(
    (day) => Date.parse(day + 'T09:30:00Z') <= Date.parse(checked),
  );
  if (later.length)
    Object.assign(stock.coverage, {
      status: 'later_completed_sessions',
      later_completed_count: later.length,
      latest_completed_date: later.at(-1)!,
    });
  const stockOverview = stockEmptyOverview();
  stockOverview.instrument.capabilities.daily_bars = {
    status: 'available',
    reason_code: 'STOCK_DAILY_DISPLAY_VERIFIED',
    reason: 'Closed synthetic display only.',
  };
  return {
    checked,
    etf,
    stock,
    stockOverview,
    profile: stockProfileFixture(),
    etfDefault: { ...etf.barResponse, items: selected },
  };
}

async function admission(value: ReturnType<typeof models>) {
  const original = globalThis.fetch;
  let expected = '',
    body: unknown;
  globalThis.fetch = async (input) => {
    expect(String(input)).toBe(expected);
    return new Response(JSON.stringify(body), {
      status: 200,
      headers: { 'Content-Type': 'application/json', 'Cache-Control': 'no-store' },
    });
  };
  try {
    expected = `/api/v1/instruments/${encodeURIComponent(ETF)}/overview`;
    body = value.etf.overview;
    expect((await getOverview(ETF)).quote!.close).toBe(value.etf.barResponse.items.at(-1)!.close);
    for (const range of ['all', '3m'] as const) {
      body = range === 'all' ? value.etf.barResponse : value.etfDefault;
      expected = `/api/v1/instruments/${encodeURIComponent(ETF)}/bars?${new URLSearchParams({ view_context: value.etf.context.id, interval: range })}`;
      const received = await getPublishedBars(ETF, 'fixture', value.etf.context.id, range);
      expect(received.items).toHaveLength(range === 'all' ? 1250 : value.etfDefault.items.length);
    }
    expected = `/api/v1/instruments/${encodeURIComponent(STOCK)}/stock-daily`;
    body = value.stock;
    expect((await getStockDaily(STOCK)).availability).toBe('ready');
    return {
      kind: 'production-getters-in-memory-no-network',
      etf_full: 1250,
      etf_default_3m: value.etfDefault.items.length,
      stock_full: value.stock.snapshot.fact.rows.length,
    };
  } finally {
    globalThis.fetch = original;
  }
}
if (process.env.LAICAI_MARKET_LOAD_PERFORMANCE_VALIDATE_FIXTURES === '1')
  await admission(models(new Date().toISOString()));

async function assets() {
  const result = new Map<string, string>([
    ['/', hash(await readFile(new URL('index.html', DIST)))],
  ]);
  for (const leaf of await readdir(new URL('assets/', DIST))) {
    expect(leaf).toMatch(/^[A-Za-z0-9_-][A-Za-z0-9._-]*$/);
    result.set('/assets/' + leaf, hash(await readFile(new URL('assets/' + leaf, DIST))));
  }
  return result;
}

async function fixture(
  page: Page,
  value: ReturnType<typeof models>,
  manifest: Map<string, string>,
) {
  const plans: Entry[] = [],
    received: Received[] = [],
    downloads: Download[] = [];
  const rejected: string[] = [],
    errors: string[] = [],
    responses: Response[] = [];
  const expected = new WeakMap<object, string>();
  const api = new Map<string, { status: number; body: unknown }>();
  const add = (path: string, body: unknown, query: Record<string, string> = {}, status = 200) =>
    api.set(key(path, query), { status, body });
  const instruments = [value.etf.instrument, value.stockOverview.instrument];
  const expires = new Date(Date.parse(value.checked) + 60_000).toISOString();
  add('/api/v1/instruments', { items: instruments, catalog_source: 'registered_catalog' });
  add('/api/v1/market-categories', categoryFixture(instruments.map((item) => item.id)));
  add('/api/v1/watchlist', {
    items: instruments.map((instrument) => ({ instrument, added_at: '2026-10-19T12:00:00Z' })),
    total: 2,
  });
  add(`/api/v1/instruments/${ETF}/overview`, value.etf.overview);
  add(`/api/v1/instruments/${ETF}/bars`, value.etfDefault, {
    view_context: value.etf.context.id,
    interval: '3m',
  });
  add(
    `/api/v1/instruments/${ETF}/observations`,
    {
      instrument_id: ETF,
      data_mode: 'fixture',
      items: value.etf.observations,
      next_cursor: null,
      as_of: value.etf.context.quote_cutoff,
      view_context: value.etf.context,
    },
    { view_context: value.etf.context.id, limit: '3' },
  );
  add(
    `/api/v1/instruments/${ETF}/distributions`,
    { ...TEST_SECTION, instrument_id: ETF },
    { limit: '20' },
  );
  add('/api/v1/research/collection-status', TEST_COLLECTION_STATUS);
  add('/api/v1/research/runs', { items: [] }, { instrument_id: ETF, limit: '20' });
  add(`/api/v1/instruments/${STOCK}/overview`, value.stockOverview);
  add(`/api/v1/instruments/${STOCK}/stock-profile`, value.profile);
  add(`/api/v1/instruments/${STOCK}/stock-daily`, value.stock);
  add(`/api/v1/instruments/${STOCK}/stock-daily-refresh`, {
    ...stockDailyRefreshFixture('disabled'),
    checked_at: value.checked,
    expires_at: expires,
    snapshot_id: value.stock.snapshot.id,
    receipt_id: value.stock.receipt.id,
  });
  add(`/api/v1/instruments/${STOCK}/stock-profile-refresh`, {
    ...stockProfileRefreshFixture('disabled'),
    checked_at: value.checked,
    expires_at: expires,
  });
  add('/api/v1/strategies/templates', { items: TEMPLATE_FIXTURES });
  add('/api/v1/strategies/drafts', { items: [] });
  add(
    '/api/v1/strategies/overview',
    { ...overviewFixture(0), checked_at: value.checked, expires_at: expires },
    { scope: 'real', include_archived: 'false', sort: 'published' },
  );
  add(
    '/api/v1/system/alerts',
    {
      scope: 'real',
      checked_at: value.checked,
      coverage: [...ALERT_COVERAGE],
      counts: { active: 0, waiting: 0, recovered: 0, closed: 0 },
      attention: testAttention([]),
      filtered_count: 0,
      items: [],
      next_cursor: null,
    },
    { scope: 'real', status: 'active', limit: '20' },
  );
  add('/api/v1/system/scans', scanFixture('real', value.checked), { scope: 'real' });
  add('/api/v1/system/incident-monitor', monitorFixture('real', value.checked, 'disabled'), {
    scope: 'real',
  });
  for (const [leaf, code] of [
    ['market-summaries', 'MARKET_SUMMARIES_UNAVAILABLE'],
    ['market-analysis-markers', 'MARKET_ANALYSIS_MARKERS_UNAVAILABLE'],
  ])
    add('/api/v1/' + leaf, { detail: { code } }, {}, 503);
  page.on('pageerror', (error) => {
    // Persist closed diagnostics only, never arbitrary source text or exception stacks.
    const code =
      error.name === 'TypeError' &&
      error.message === "Cannot read properties of null (reading 'clientWidth')"
        ? 'PROBE_ROOT_NOT_YET_AVAILABLE'
        : error.name === 'ReferenceError' && error.message === '__name is not defined'
          ? 'SCRIPT_SERIALIZATION_HELPER_UNDEFINED'
          : error.name === 'TypeError'
            ? 'PAGE_TYPE_ERROR'
            : error.name === 'ReferenceError'
              ? 'PAGE_REFERENCE_ERROR'
              : 'PAGE_SCRIPT_ERROR';
    errors.push(code);
  });
  // Retain handles only while timing; body IPC/hash work runs after native readiness.
  page.on('response', (response) => responses.push(response));
  await page.routeWebSocket('**/*', (socket) => {
    rejected.push('WEBSOCKET');
    socket.close();
  });
  await page.route('**/*', async (route) => {
    const request = route.request(),
      url = new URL(request.url());
    const query = Object.fromEntries(url.searchParams),
      pathname = decodeURIComponent(url.pathname);
    const reject = async () => {
      rejected.push(`${request.method()} ${url.origin}${pathname}${url.search}`);
      await route.abort('blockedbyclient');
    };
    if (
      url.origin !== ORIGIN ||
      url.username ||
      url.password ||
      request.method() !== 'GET' ||
      [...url.searchParams].length !== Object.keys(query).length
    )
      return reject();
    if (!pathname.startsWith('/api/')) {
      if (!manifest.has(pathname) || (pathname !== '/' && url.search)) return reject();
      if (
        pathname === '/' &&
        ![ETF, STOCK].some((id) => {
          const scope = id === ETF ? 'fixture' : 'real';
          return (
            key('/', query) ===
            key('/', {
              page: 'market',
              market_experiment_scope: scope,
              market_experiment_instrument: id,
            })
          );
        })
      )
        return reject();
      return route.continue();
    }
    const item = api.get(key(pathname, query));
    if (!item) return reject();
    const body = JSON.stringify(item.body),
      body_sha256 = hash(body);
    expected.set(request, body_sha256);
    plans.push({ path: pathname, query: url.search, status: item.status, body_sha256 });
    await route.fulfill({
      status: item.status,
      contentType: 'application/json',
      headers: { 'Cache-Control': 'no-store' },
      body,
    });
  });
  return {
    plans,
    received,
    downloads,
    rejected,
    errors,
    responses,
    async seal() {
      for (const response of responses) {
        const url = new URL(response.url());
        if (url.origin !== ORIGIN) {
          errors.push('external-response');
          continue;
        }
        const path = decodeURIComponent(url.pathname);
        if (manifest.has(path)) {
          try {
            expect(response.status()).toBe(200);
            const bytes = await response.body();
            expect(hash(bytes)).toBe(manifest.get(path));
            downloads.push({ path, bytes: bytes.length, sha256: hash(bytes) });
          } catch {
            errors.push('asset-body:' + path);
          }
        } else if (path.startsWith('/api/')) {
          const item: Received = {
            path,
            query: url.search,
            status: response.status(),
            headers: response.headers(),
            body_sha256: null,
            capture: 'pending',
          };
          received.push(item);
          if (!response.ok()) {
            item.capture = 'non_success_headers_only';
            continue;
          }
          try {
            item.body_sha256 = hash(await response.body());
            expect(item.body_sha256).toBe(expected.get(response.request()));
            item.capture = 'hashed';
          } catch {
            item.capture = 'read_failed';
            errors.push('api-body:' + path);
          }
        } else errors.push('unknown-response');
      }
      expect(rejected).toEqual([]);
      expect(errors).toEqual([]);
      const identity = (item: Pick<Entry, 'path' | 'query' | 'status'>) =>
        item.path + '|' + item.query + '|' + item.status;
      expect(plans.map(identity).sort()).toEqual(received.map(identity).sort());
      for (const suffix of ['/', '.js', '.css'])
        expect(
          downloads.some((item) =>
            suffix === '/' ? item.path === '/' : item.path.endsWith(suffix),
          ),
        ).toBe(true);
    },
  };
}

async function probe(page: Page, surface: Surface, value: ReturnType<typeof models>) {
  await page.addInitScript(
    ({ id, surface, price, date }) => {
      localStorage.clear();
      sessionStorage.clear();
      localStorage.setItem('laicai.mode', '"real"');
      const value: Probe = {
        document_id: crypto.randomUUID(),
        done: false,
        failure: null,
        time_origin: performance.timeOrigin,
        first_core_ms: null,
        first_curve_pixels_ms: null,
        chart_next_frame_ms: null,
        blue_pixels: 0,
        raf_samples: 0,
        core_rectangle: null,
        chart_rectangle: null,
        chart_offscreen_at_ready: null,
        chart_partially_visible_at_ready: null,
        navigation: null,
        resources: [],
        paints: [],
        longtasks: [],
        viewport: {
          width: innerWidth,
          layout_width: document.documentElement?.clientWidth ?? 0,
          height: innerHeight,
          scroll_y: scrollY,
          dpr: devicePixelRatio,
        },
      };
      (window as Witness).__marketLoad = value;
      for (const type of ['paint', 'longtask']) {
        if (!PerformanceObserver.supportedEntryTypes.includes(type)) continue;
        new PerformanceObserver((list) => {
          for (const item of list.getEntries()) {
            if (type === 'paint')
              value.paints.push({
                name: item.name,
                startTime: item.startTime,
                duration: item.duration,
              });
            else if (value.longtasks.length < 256)
              value.longtasks.push({ startTime: item.startTime, duration: item.duration });
          }
        }).observe({ type, buffered: true });
      }
      const rectangle = (node: Element) => {
        const r = node.getBoundingClientRect();
        return {
          top: r.top,
          left: r.left,
          right: r.right,
          bottom: r.bottom,
          width: r.width,
          height: r.height,
        };
      };
      const visible = (node: Element | null): node is Element => {
        if (!node || !node.getBoundingClientRect().width || !node.getBoundingClientRect().height)
          return false;
        for (let parent: Element | null = node; parent; parent = parent.parentElement) {
          const style = getComputedStyle(parent);
          if (
            style.display === 'none' ||
            style.visibility === 'hidden' ||
            parent.hasAttribute('hidden')
          )
            return false;
        }
        return true;
      };
      let observedFrame = false;
      const tick = () => {
        value.raf_samples++;
        value.viewport = {
          width: innerWidth,
          layout_width: document.documentElement?.clientWidth ?? 0,
          height: innerHeight,
          scroll_y: scrollY,
          dpr: devicePixelRatio,
        };
        const root = document.querySelector(
          `${surface === 'stock' ? '.stock-market' : '.published-market'}[data-market-reading-instrument="${id}"]`,
        );
        const quote = root?.querySelector('.real-quote') ?? null;
        const amount = quote?.querySelector(
          surface === 'stock'
            ? '.stock-primary-price > strong'
            : '.primary-price .price-line > strong',
        );
        const header = document.querySelector('.site-header');
        if (
          value.first_core_ms === null &&
          visible(root) &&
          visible(quote) &&
          visible(header) &&
          amount &&
          Number(amount.textContent?.replaceAll(',', '')) === Number(price) &&
          quote.textContent?.includes(date) &&
          quote.querySelector('h1')
        ) {
          value.first_core_ms = performance.now();
          value.core_rectangle = rectangle(quote);
        }
        const canvas = root?.querySelector('.price-chart canvas');
        if (
          value.first_core_ms !== null &&
          value.first_curve_pixels_ms === null &&
          canvas instanceof HTMLCanvasElement &&
          visible(canvas) &&
          canvas.width &&
          canvas.height
        ) {
          try {
            const bytes = canvas
              .getContext('2d')!
              .getImageData(0, 0, canvas.width, canvas.height).data;
            let blue = 0;
            for (let i = 0; i < bytes.length; i += 4)
              if (
                bytes[i + 3] > 100 &&
                bytes[i + 2] > 150 &&
                bytes[i + 2] > bytes[i] + 60 &&
                bytes[i + 1] < 180
              )
                blue++;
            if (blue > 30) {
              value.blue_pixels = blue;
              value.first_curve_pixels_ms = performance.now();
              value.chart_rectangle = rectangle(canvas);
              const bounds = value.chart_rectangle;
              const intersects =
                bounds.top < innerHeight &&
                bounds.bottom > 0 &&
                bounds.left < document.documentElement.clientWidth &&
                bounds.right > 0;
              value.chart_offscreen_at_ready = !intersects;
              value.chart_partially_visible_at_ready =
                intersects &&
                (bounds.top < 0 ||
                  bounds.bottom > innerHeight ||
                  bounds.left < 0 ||
                  bounds.right > document.documentElement.clientWidth);
            }
          } catch {
            value.failure = 'CANVAS_READ_FAILED';
          }
        } else if (value.first_curve_pixels_ms !== null && !observedFrame) {
          observedFrame = true;
          value.chart_next_frame_ms = performance.now();
        }
        if (observedFrame || value.failure || performance.now() >= 8000) {
          if (!observedFrame && !value.failure) value.failure = 'READINESS_DEADLINE_EXCEEDED';
          value.navigation = performance.getEntriesByType('navigation')[0]?.toJSON() ?? null;
          value.resources = performance.getEntriesByType('resource').map((entry) => entry.toJSON());
          value.viewport = {
            width: innerWidth,
            layout_width: document.documentElement.clientWidth,
            height: innerHeight,
            scroll_y: scrollY,
            dpr: devicePixelRatio,
          };
          value.done = true;
          return;
        }
        requestAnimationFrame(tick);
      };
      requestAnimationFrame(tick);
    },
    {
      id: surface === 'etf' ? ETF : STOCK,
      surface,
      price:
        surface === 'etf'
          ? value.etf.overview.quote!.close
          : value.stock.snapshot.fact.rows.at(-1)!.close,
      date: '2026-10-20',
    },
  );
}

async function sample(
  browser: Browser,
  info: TestInfo,
  surface: Surface,
  number: number,
  manifest: Map<string, string>,
) {
  const checked = new Date().toISOString();
  let context: BrowserContext | null = null;
  let page: Page | null = null;
  let value: ReturnType<typeof models> | null = null;
  let setup: Awaited<ReturnType<typeof fixture>> | null = null;
  const documents: string[] = [];
  let status = 'failed',
    metrics: Probe | null = null,
    failure: string | null = null,
    phase = 'context_setup',
    cleanupConfirmed = false;
  let screenshot: { name: string; sha256: string; bytes: number } | null = null;
  try {
    context = await browser.newContext({
      viewport: info.project.use.viewport,
      hasTouch: !!info.project.use.hasTouch,
      locale: 'zh-CN',
      reducedMotion: 'reduce',
      serviceWorkers: 'block',
    });
    page = await context.newPage();
    value = models(checked);
    setup = await fixture(page, value, manifest);
    await probe(page, surface, value);
    page.on('request', (request) => {
      if (request.isNavigationRequest() && request.frame() === page!.mainFrame())
        documents.push(request.url());
    });
    phase = 'navigation';
    await page.goto(
      ORIGIN +
        '/?' +
        new URLSearchParams({
          page: 'market',
          market_experiment_scope: surface === 'etf' ? 'fixture' : 'real',
          market_experiment_instrument: surface === 'etf' ? ETF : STOCK,
        }),
      { waitUntil: 'domcontentloaded' },
    );
    phase = 'native_readiness';
    await page.waitForFunction(() => (window as Witness).__marketLoad?.done, undefined, {
      timeout: 10_000,
    });
    metrics = await page.evaluate(() => (window as Witness).__marketLoad);
    expect(metrics.failure).toBeNull();
    expect(metrics.first_core_ms).toBeGreaterThan(0);
    expect(metrics.first_curve_pixels_ms).toBeGreaterThanOrEqual(metrics.first_core_ms!);
    expect(metrics.chart_next_frame_ms).toBeGreaterThanOrEqual(metrics.first_curve_pixels_ms!);
    expect(metrics.blue_pixels).toBeGreaterThan(30);
    expect(metrics.viewport.scroll_y).toBe(0);
    expect(metrics.viewport.layout_width).toBeGreaterThan(0);
    expect(metrics.navigation?.type).toBe('navigate');
    expect(documents).toHaveLength(1);
    const name = `sample-${number}-native-ready.png`,
      raw = await page.screenshot({ path: info.outputPath(name), animations: 'disabled' });
    screenshot = { name, sha256: hash(raw), bytes: raw.length };
    phase = 'actual_response_seal';
    await setup.seal();
    status = 'passed';
    phase = 'complete';
  } catch {
    failure = 'SAMPLE_FAILED_NO_PARTIAL_PERCENTILE';
    if (page)
      try {
        metrics = await page.evaluate(() => (window as Partial<Witness>).__marketLoad ?? null);
      } catch {
        // An inaccessible or absent probe stays null; do not synthesize measurement values.
      }
  } finally {
    if (context) {
      try {
        await context.close();
        cleanupConfirmed = true;
      } catch {
        status = 'failed';
        failure = 'CONTEXT_CLEANUP_UNCONFIRMED';
      }
    } else cleanupConfirmed = true;
  }
  return {
    number,
    status,
    failure,
    phase,
    context_cleanup_confirmed: cleanupConfirmed,
    checked_at: checked,
    fixture_sha256: value ? hash(JSON.stringify(value)) : null,
    documents,
    metrics,
    screenshot,
    planned: setup?.plans ?? [],
    received: setup?.received ?? [],
    downloads: setup?.downloads ?? [],
    rejected: setup?.rejected ?? [],
    errors: setup?.errors ?? [],
  };
}

for (const surface of ['etf', 'stock'] as const)
  test(`${surface}: five cache-disabled cold documents measure native core and chart readiness`, async ({
    browser,
  }, info) => {
    const manifest = await assets(),
      admitted = await admission(models(new Date().toISOString()));
    const samples: Awaited<ReturnType<typeof sample>>[] = [];
    let completed = false;
    try {
      for (let number = 1; number <= SAMPLE_COUNT; number++) {
        const result = await sample(browser, info, surface, number, manifest);
        samples.push(result);
        await writeFile(
          info.outputPath(`sample-${number}.json`),
          JSON.stringify(result, null, 2) + '\n',
          { flag: 'wx' },
        );
        // Preserve the failed sample and stop if its independent context exit is unknown.
        expect(result.context_cleanup_confirmed).toBe(true);
      }
      expect(samples.map((value) => value.status)).toEqual(Array(SAMPLE_COUNT).fill('passed'));
      expect(new Set(samples.map((value) => value.metrics!.document_id)).size).toBe(SAMPLE_COUNT);
      completed = true;
    } finally {
      const valid = completed && info.status === 'passed' && info.errors.length === 0;
      const quantile = (key: 'first_core_ms' | 'first_curve_pixels_ms' | 'chart_next_frame_ms') => {
        if (!valid) return null;
        const ordered = samples.map((value) => value.metrics![key]!).sort((a, b) => a - b);
        return {
          count: 5,
          median_ms: ordered[2],
          p95_nearest_rank: 5,
          p95_ms: ordered[4],
          minimum_ms: ordered[0],
          maximum_ms: ordered[4],
        };
      };
      const proof = {
        contract: 'market-load-performance-offline/v1',
        status: valid ? 'passed' : 'failed',
        surface,
        project: info.project.name,
        browser_version: browser.version(),
        fixture: 'closed-synthetic-admitted-DTOs-not-live-API-source-or-calendar-admission',
        cache: 'fresh-context-per-sample-route-interception-disables-HTTP-cache-not-cached-reload',
        clock: 'native-Date-performance-timers-rAF-no-clock-mocking',
        reduced_motion: 'reduce-chart-animation-disabled-not-default-animation-user-SLA',
        timing:
          'navigation-start-to-observed-DOM-and-nonempty-canvas-backing-store-plus-next-rAF-not-compositor-presentation',
        reference_3s_not_SLA: true,
        cpu_throttling: false,
        network_throttling: false,
        engineering305_not_real320: info.project.name === 'engineering-305',
        admission: admitted,
        assets: Object.fromEntries(manifest),
        samples,
        first_core: quantile('first_core_ms'),
        first_curve_pixels: quantile('first_curve_pixels_ms'),
        chart_next_frame: quantile('chart_next_frame_ms'),
        seal_runner_status: info.status,
        seal_runner_error_count: info.errors.length,
      };
      const file = info.outputPath('market-load-performance-proof.json');
      await writeFile(file, JSON.stringify(proof, null, 2) + '\n', { flag: 'wx' });
      await info.attach('market-load-performance-proof.json', {
        path: file,
        contentType: 'application/json',
      });
    }
  });
