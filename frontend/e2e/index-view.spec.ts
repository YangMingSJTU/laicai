import { openAdvancedTools } from './advanced-tools';
import { OFFLINE_ORIGIN as ORIGIN } from './offline-origin';
import { createHash } from 'node:crypto';
import { readFile, readdir, writeFile } from 'node:fs/promises';
import { expect, test, type Locator, type Page, type TestInfo } from '@playwright/test';
import { getOverview, getPublishedBars } from '../src/market/api';
import {
  categoryFixture,
  TEST_COLLECTION_STATUS,
  TEST_SECTION,
} from '../src/market/api.test-support';
import { publishedFixture } from '../src/market/published.test-support';
import { sessionProjectionFixture } from '../src/market/market-session-projection.test-support';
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
  process.env.LAICAI_INDEX_VIEW_E2E !== '1' && process.env.LAICAI_CHART_MISSING_TAIL_E2E !== '1',
  'Explicit closed index-view or chart-missing-tail opt-in required',
);
const DIST = new URL('../dist/', import.meta.url),
  CHECKED = '2026-10-20T12:00:00Z',
  ETF = 'TEST:INDEX_VIEW_ETF',
  STOCK = 'XSHG:600519';
const hash = (value: Buffer | string) => createHash('sha256').update(value).digest('hex');
const ranges = ['1m', '3m', '6m', '1y', 'all'] as const;
type Range = (typeof ranges)[number];
type WindowValue = { start: string; end: string; count: number; total: number };
type Input = { type: string; trusted: boolean };
type CanvasText = { text: string; x: number; y: number };
type CanvasGlyph = {
  rect: { left: number; right: number; top: number; bottom: number; width: number; height: number };
  canvas_rect: {
    left: number;
    right: number;
    top: number;
    bottom: number;
    width: number;
    height: number;
  };
  transform: { a: number; b: number; c: number; d: number; e: number; f: number };
  metrics: { left: number; right: number; ascent: number; descent: number; width: number };
  font: string;
  text_align: CanvasTextAlign;
  text_baseline: CanvasTextBaseline;
};
type ObservedCanvasText = CanvasText & { canvas: HTMLCanvasElement; glyph: CanvasGlyph | null };
type Witness = typeof window & {
  __indexViewDocument: string;
  __indexViewInputs: Input[];
  __indexViewCanvasText: ObservedCanvasText[];
  __indexViewCanvasTextProbe: ObservedCanvasText[];
  __indexViewRestoreCanvasProbe: () => void;
  __coverageClock?: number;
};
const key = (path: string, params: Record<string, string> = {}) => {
  const query = new URLSearchParams(params);
  query.sort();
  return path + (query.size ? '?' + query : '');
};
function days(start: string, end = '2026-10-20') {
  const result: string[] = [];
  for (
    let day = Date.parse(start + 'T00:00:00Z');
    day <= Date.parse(end + 'T00:00:00Z');
    day += 86_400_000
  ) {
    const value = new Date(day);
    if (value.getUTCDay() !== 0 && value.getUTCDay() !== 6)
      result.push(value.toISOString().slice(0, 10));
  }
  return result;
}
function selected<T extends { date: string }>(items: T[], range: Range) {
  if (range === 'all') return items;
  const last = new Date(items.at(-1)!.date + 'T00:00:00Z'),
    months = range === '1y' ? 12 : Number(range.slice(0, -1)),
    first = new Date(Date.UTC(last.getUTCFullYear(), last.getUTCMonth() - months, 1));
  first.setUTCDate(
    Math.min(
      last.getUTCDate(),
      new Date(Date.UTC(first.getUTCFullYear(), first.getUTCMonth() + 1, 0)).getUTCDate(),
    ),
  );
  return items.filter((item) => item.date >= first.toISOString().slice(0, 10));
}
function models(version = 0) {
  const versionHash = (text: string) => hash(`${text}-${version}`);
  const etf = publishedFixture(ETF, versionHash('index-view-etf-snapshot')),
    etfDays = days('2025-01-01').slice(-320),
    bars = etfDays.map((date, index) => {
      const cents = 200 + index + version * 100;
      return {
        ...etf.barResponse.items[0],
        id: versionHash(`index-view-bar-${index}`),
        trading_date: date,
        open: (cents / 100).toFixed(2),
        close: (cents / 100).toFixed(2),
        high: ((cents + 1) / 100).toFixed(2),
        low: ((cents - 1) / 100).toFixed(2),
        completed_at: `${date}T07:00:00Z`,
        received_at: `${date}T07:30:00Z`,
        raw_hash: versionHash(`index-view-raw-${index}`),
        ma5: index < 4 ? null : ((cents - 2) / 100).toFixed(3),
        ma20: index < 19 ? null : ((cents - 9.5) / 100).toFixed(3),
      };
    });
  const last = bars.at(-1)!;
  Object.assign(etf.context, { quote_cutoff: last.received_at });
  const observation = {
    ...etf.observations[0],
    id: versionHash('index-view-observation'),
    decision_date: last.trading_date,
    observed_at: `${last.trading_date}T08:00:00Z`,
    ma5: last.ma5,
    ma20: last.ma20,
    snapshot_id: etf.context.snapshot_id,
    input_hash: versionHash('index-view-inputs'),
    inputs: {
      calendar_id: 'synthetic-calendar-v1',
      cutoff: last.received_at,
      sample_count: bars.length,
      bars: bars.slice(-20),
    },
  };
  etf.observations = [observation];
  etf.context.strategy_result_id = observation.id;
  etf.overview.quote = {
    ...last,
    previous_close: bars.at(-2)!.close,
    change: '0.01',
    change_ratio: String(0.01 / Number(bars.at(-2)!.close)),
    as_of: last.completed_at,
  };
  etf.overview.strategy = observation;
  Object.assign(etf.overview.provenance!, {
    calendar_covered_start: etfDays[0],
    calendar_covered_end: last.trading_date,
    calendar_as_of: last.received_at,
    input_hash: observation.input_hash,
  });
  Object.assign(etf.barResponse, { items: bars, as_of: last.trading_date });
  etf.instrument.capabilities.profile = {
    status: 'disabled',
    reason_code: 'FIXTURE_ONLY',
    reason: '闭合合成ETF，不读取基金资料，不证明来源或金融许可。',
  };
  const stock = stockDailyFixture(),
    stockDays = days('2026-01-05');
  stock.snapshot.id = versionHash('index-view-stock-snapshot');
  stock.receipt.id = versionHash('index-view-stock-receipt');
  stock.receipt.snapshot_id = stock.snapshot.id;
  stock.snapshot.fact.rows = stockDays.map((date, index) => {
    const preclose = 1330 - stockDays.length + index + version * 100;
    const suspended = ['2026-05-04', '2026-08-05', '2026-09-18'].includes(date);
    const close = suspended ? preclose : preclose + 1;
    return {
      date,
      open: String(suspended ? close : close - 2),
      high: String(suspended ? close : close + 1),
      low: String(suspended ? close : close - 3),
      close: String(close),
      preclose: String(preclose),
      volume: suspended ? '0' : String(100000 + index),
      amount: suspended ? '0' : String(close * (100000 + index)),
      trade_status: suspended ? ('suspended' as const) : ('trading' as const),
      raw_hash: versionHash(`index-view-stock-row-${index}`),
    };
  });
  Object.assign(stock.snapshot.fact.rows.at(-1)!, {
    open: String(1322 + version * 100),
    high: String(1331 + version * 100),
    low: String(1318 + version * 100),
    preclose: String(1320 + version * 100),
    volume: '3972894',
    amount: '5200000000.12',
  });
  Object.assign(stock.snapshot.fact.range, {
    first_date: stockDays[0],
    last_date: stockDays.at(-1),
    count: stockDays.length,
  });
  // New read projection: bind the full changed model before any parent slicing.
  // These closed synthetic rows are not a source-calendar admission test.
  etf.barResponse.coverage = etfCoverageFixture(etf.barResponse, etf.overview.provenance, CHECKED);
  etf.barResponse.session_projection = sessionProjectionFixture(etf.barResponse.coverage);
  stock.coverage = stockCoverageFixture(stock, CHECKED);
  const stockOverview = stockEmptyOverview();
  stockOverview.instrument.capabilities.daily_bars = {
    status: 'available',
    reason_code: 'STOCK_DAILY_DISPLAY_VERIFIED',
    reason: '闭合合成日线展示，不授予研究或模拟许可。',
  };
  const response = (range: Range) => ({
    ...etf.barResponse,
    items: selected(
      bars.map((bar) => ({ date: bar.trading_date, bar })),
      range,
    ).map((item) => item.bar),
  });
  return {
    etf,
    stock,
    stockOverview,
    profile: stockProfileFixture(),
    response,
    dates: {
      etf: bars.map((bar) => ({ date: bar.trading_date })),
      stock: stockDays.map((date) => ({ date })),
    },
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
    expect((await getOverview(ETF)).data_mode).toBe('fixture');
    const rows: unknown[] = [];
    for (const range of ranges) {
      expected = `/api/v1/instruments/${encodeURIComponent(ETF)}/bars?${new URLSearchParams({ view_context: value.etf.context.id, interval: range })}`;
      body = value.response(range);
      const result = await getPublishedBars(ETF, 'fixture', value.etf.context.id, range);
      expect(result.items).toEqual(value.response(range).items);
      expect(result.items[0].ma20 === null).toBe(range === 'all');
      rows.push({
        range,
        count: result.items.length,
        first: result.items[0],
        last: result.items.at(-1),
      });
    }
    expected = `/api/v1/instruments/${encodeURIComponent(STOCK)}/stock-daily`;
    body = value.stock;
    const stock = await getStockDaily(STOCK);
    expect(stock.availability).toBe('ready');
    expect(value.dates.etf).toHaveLength(320);
    expect(selected(value.dates.etf, 'all').length).toBeGreaterThan(
      selected(value.dates.etf, '1y').length,
    );
    expect(selected(value.dates.stock, 'all')).toEqual(selected(value.dates.stock, '1y'));
    expect(selected(value.dates.stock, 'all').length).toBeGreaterThan(
      selected(value.dates.stock, '3m').length,
    );
    return {
      kind: 'production-getters-in-memory-no-network',
      etf_ranges: rows,
      stock_rows: value.stock.snapshot.fact.rows.length,
    };
  } finally {
    globalThis.fetch = original;
  }
}
if (process.env.LAICAI_INDEX_VIEW_VALIDATE_FIXTURES === '1') {
  // Admission temporarily owns the process-global fetch; never overlap versions.
  const original = globalThis.fetch;
  for (const version of [0, 1]) {
    await admission(models(version));
    expect(globalThis.fetch).toBe(original);
  }
}

async function fixture(page: Page, coverageMode = false) {
  const versions = [models(0), models(1)],
    value = versions[0],
    state = {
      phase: 'initial',
      version: 0,
      withdrawn: false,
      quoteOnly: false,
      coverageStep: 'initial' as 'initial' | 'later' | 'unknown' | 'mismatch',
      tailDays: undefined as string[] | undefined,
      tailShortExpiry: false,
    },
    instruments = [value.etf.instrument, value.stockOverview.instrument];
  if (coverageMode)
    for (const version of versions) {
      version.etf.overview.provenance!.calendar_covered_end = '2026-12-31';
      version.etf.barResponse.coverage = etfCoverageFixture(
        version.etf.barResponse,
        version.etf.overview.provenance,
        CHECKED,
      );
      version.etf.barResponse.session_projection = sessionProjectionFixture(
        version.etf.barResponse.coverage,
      );
    }
  const admitted = [await admission(versions[0]), await admission(versions[1])];
  const coverageResponse = <T extends typeof value.etf.barResponse | typeof value.stock>(
    body: T,
  ) => {
    if (!coverageMode) return body;
    const result = structuredClone(body),
      coverage = result.coverage;
    if (state.coverageStep === 'initial') {
      coverage.expires_at = '2026-10-20T12:00:05Z';
    } else if (state.coverageStep === 'later') {
      const tailDays = state.tailDays ?? ['2026-10-21'];
      expect([['2026-10-21'], ['2026-10-21', '2026-10-23', '2026-10-26']]).toContainEqual(tailDays);
      const latest = tailDays.at(-1)!,
        next = latest === '2026-10-21' ? '2026-10-22' : '2026-10-27';
      Object.assign(coverage, {
        status: 'later_completed_sessions',
        checked_at: latest + 'T12:00:00Z',
        expires_at: latest + (state.tailShortExpiry ? 'T12:00:05Z' : 'T12:01:00Z'),
        later_completed_count: tailDays.length,
        latest_completed_date: latest,
      });
      // Explicit closed test calendar mapping, not an inferred real weekday.
      coverage.completion.next_session_completed_at =
        coverage.completion.rule === 'baostock_1730' ? next + 'T09:30:00Z' : next + 'T07:30:00Z';
    } else {
      Object.assign(coverage, {
        status: 'calendar_unknown',
        checked_at: '2027-01-01T12:00:00Z',
        expires_at: '2027-01-01T12:01:00Z',
        later_completed_count: null,
        latest_completed_date: null,
      });
      coverage.completion.next_session_completed_at = null;
      if (state.coverageStep === 'mismatch') {
        if (coverage.anchor.kind === 'etf')
          coverage.anchor.view_context.snapshot_id = '0'.repeat(64);
        else coverage.anchor.receipt_id = '0'.repeat(64);
      }
    }
    result.session_projection = sessionProjectionFixture(
      coverage,
      state.coverageStep === 'later' ? (state.tailDays ?? ['2026-10-21']) : [],
    );
    return result;
  };
  const apis = new Map<string, { status: number; body: unknown }>();
  const add = (path: string, body: unknown, params: Record<string, string> = {}, status = 200) =>
    apis.set(key(path, params), { status, body });
  add('/api/v1/instruments', { items: instruments, catalog_source: 'configured_candidate' });
  add('/api/v1/market-categories', categoryFixture(instruments.map((item) => item.id)));
  add('/api/v1/watchlist', {
    items: instruments.map((instrument) => ({ instrument, added_at: '2026-10-19T12:00:00Z' })),
    total: 2,
  });
  add(`/api/v1/instruments/${ETF}/overview`, value.etf.overview);
  for (const range of ranges)
    add(`/api/v1/instruments/${ETF}/bars`, value.response(range), {
      view_context: value.etf.context.id,
      interval: range,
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
    ...stockDailyRefreshFixture(),
    snapshot_id: value.stock.snapshot.id,
    receipt_id: value.stock.receipt.id,
  });
  add(`/api/v1/instruments/${STOCK}/stock-profile-refresh`, {
    ...stockProfileRefreshFixture(),
    checked_at: CHECKED,
    expires_at: '2026-10-20T12:01:00Z',
    last_attempt_at: '2026-10-20T11:00:00Z',
    last_finished_at: '2026-10-20T11:00:30Z',
    last_success_at: '2026-10-20T11:00:30Z',
    next_attempt_at: '2026-10-20T23:00:30Z',
  });
  add('/api/v1/strategies/templates', { items: TEMPLATE_FIXTURES });
  add('/api/v1/strategies/drafts', { items: [] });
  add(
    '/api/v1/strategies/overview',
    { ...overviewFixture(0), checked_at: CHECKED, expires_at: '2026-10-20T12:01:00Z' },
    { scope: 'real', include_archived: 'false', sort: 'published' },
  );
  add(
    '/api/v1/system/alerts',
    {
      scope: 'real',
      checked_at: CHECKED,
      coverage: [...ALERT_COVERAGE],
      counts: { active: 0, waiting: 0, recovered: 0, closed: 0 },
      attention: testAttention([]),
      filtered_count: 0,
      items: [],
      next_cursor: null,
    },
    { scope: 'real', status: 'active', limit: '20' },
  );
  add('/api/v1/system/scans', scanFixture('real', CHECKED), { scope: 'real' });
  add('/api/v1/system/incident-monitor', monitorFixture('real', CHECKED, 'disabled'), {
    scope: 'real',
  });
  for (const [path, code] of [
    ['market-summaries', 'MARKET_SUMMARIES_UNAVAILABLE'],
    ['market-analysis-markers', 'MARKET_ANALYSIS_MARKERS_UNAVAILABLE'],
  ])
    add('/api/v1/' + path, { detail: { code } }, {}, 503);
  const assets = new Map<string, string>([
    ['/', hash(await readFile(new URL('index.html', DIST)))],
  ]);
  for (const name of await readdir(new URL('assets/', DIST))) {
    expect(name).toMatch(/^[A-Za-z0-9_-][A-Za-z0-9._-]*$/);
    assets.set('/assets/' + name, hash(await readFile(new URL('assets/' + name, DIST))));
  }
  const expectedBodies = new WeakMap<object, string>();
  const requestPhases = new WeakMap<object, string>();
  const planned: {
      path: string;
      query: string;
      status: number;
      phase: string;
      body_sha256: string;
    }[] = [],
    received: {
      path: string;
      query: string;
      status: number;
      phase: string | null;
      headers: Record<string, string>;
      body_sha256: string | null;
      capture: string;
    }[] = [],
    downloads: { path: string; size: number; sha256: string }[] = [],
    rejected: string[] = [],
    errors: string[] = [],
    pending: Promise<void>[] = [];
  page.on('pageerror', () => errors.push('pageerror'));
  page.on('response', (response) => {
    const url = new URL(response.url());
    if (url.origin !== ORIGIN) return;
    const path = decodeURIComponent(url.pathname);
    if (assets.has(url.pathname))
      pending.push(
        (async () => {
          try {
            expect(response.status()).toBe(200);
            const bytes = await response.body();
            expect(hash(bytes)).toBe(assets.get(url.pathname));
            downloads.push({ path: url.pathname, size: bytes.length, sha256: hash(bytes) });
          } catch {
            errors.push('asset:' + path);
          }
        })(),
      );
    else if (path.startsWith('/api/')) {
      const item = {
        path,
        query: url.search,
        status: response.status(),
        phase: requestPhases.get(response.request()) ?? null,
        headers: response.headers(),
        body_sha256: null as string | null,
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
            item.body_sha256 = hash(await response.body());
            expect(item.body_sha256).toBe(expectedBodies.get(response.request()));
            item.capture = 'hashed';
          } catch {
            item.capture = 'read_failed';
            errors.push('body:' + path);
          }
        })(),
      );
    }
  });
  await page.addInitScript((checked) => {
    const NativeDate = Date,
      fixed = NativeDate.parse(checked),
      clock = () => (window as Witness).__coverageClock ?? fixed;
    Object.defineProperty(window, 'Date', {
      configurable: true,
      writable: true,
      value: new Proxy(NativeDate, {
        construct(t, args, nt) {
          return Reflect.construct(t, args.length ? args : [clock()], nt);
        },
        apply() {
          return new NativeDate(clock()).toString();
        },
        get(t, property, receiver) {
          return property === 'now' ? clock : Reflect.get(t, property, receiver);
        },
      }),
    });
    if (sessionStorage.getItem('laicai.index-view-fixture') !== '1') {
      localStorage.clear();
      sessionStorage.clear();
      sessionStorage.setItem('laicai.mode', '"real"');
      sessionStorage.setItem('laicai.index-view-fixture', '1');
    }
    const evidence: Input[] = [],
      witness = window as Witness;
    witness.__indexViewDocument = crypto.randomUUID();
    witness.__indexViewInputs = evidence;
    witness.__indexViewCanvasText = [];
    witness.__indexViewCanvasTextProbe = [];
    const nativeFillText = CanvasRenderingContext2D.prototype.fillText,
      nativeMeasureText = CanvasRenderingContext2D.prototype.measureText,
      nativeGetTransform = CanvasRenderingContext2D.prototype.getTransform;
    const observedFillText: CanvasRenderingContext2D['fillText'] = function (
      this: CanvasRenderingContext2D,
      ...args: Parameters<CanvasRenderingContext2D['fillText']>
    ) {
      // Delegate exactly once with the original receiver/arguments/result. A
      // diagnostic must never change canvas drawing or rescue a native error.
      const result = Reflect.apply(nativeFillText, this, args);
      if (this.canvas.closest('.price-chart') && typeof args[0] === 'string') {
        let glyph: CanvasGlyph | null = null;
        // Full ISO dates identify the native axisPointer label independently
        // of the HTML tooltip. Other existing passive observations stay cheap.
        if (/^\d{4}-\d{2}-\d{2}$/.test(args[0])) {
          try {
            const measured = Reflect.apply(nativeMeasureText, this, [args[0]]) as TextMetrics,
              matrix = Reflect.apply(nativeGetTransform, this, []) as DOMMatrix,
              canvas = this.canvas.getBoundingClientRect(),
              metrics = {
                left: measured.actualBoundingBoxLeft,
                right: measured.actualBoundingBoxRight,
                ascent: measured.actualBoundingBoxAscent,
                descent: measured.actualBoundingBoxDescent,
                width: measured.width,
              },
              transform = {
                a: matrix.a,
                b: matrix.b,
                c: matrix.c,
                d: matrix.d,
                e: matrix.e,
                f: matrix.f,
              };
            // A compressed maxWidth may choose a different condensed face;
            // do not pretend measureText proves that unsupported drawing.
            if (
              Object.values(metrics).every(Number.isFinite) &&
              Object.values(transform).every(Number.isFinite) &&
              canvas.width > 0 &&
              canvas.height > 0 &&
              this.canvas.width > 0 &&
              this.canvas.height > 0 &&
              (args[3] === undefined || args[3] >= metrics.width)
            ) {
              const corners = [
                  [args[1] - metrics.left, args[2] - metrics.ascent],
                  [args[1] + metrics.right, args[2] - metrics.ascent],
                  [args[1] - metrics.left, args[2] + metrics.descent],
                  [args[1] + metrics.right, args[2] + metrics.descent],
                ].map(([x, y]) => ({
                  x:
                    canvas.left +
                    ((matrix.a * x + matrix.c * y + matrix.e) * canvas.width) / this.canvas.width,
                  y:
                    canvas.top +
                    ((matrix.b * x + matrix.d * y + matrix.f) * canvas.height) / this.canvas.height,
                })),
                left = Math.min(...corners.map((point) => point.x)),
                right = Math.max(...corners.map((point) => point.x)),
                top = Math.min(...corners.map((point) => point.y)),
                bottom = Math.max(...corners.map((point) => point.y));
              glyph = {
                rect: { left, right, top, bottom, width: right - left, height: bottom - top },
                canvas_rect: {
                  left: canvas.left,
                  right: canvas.right,
                  top: canvas.top,
                  bottom: canvas.bottom,
                  width: canvas.width,
                  height: canvas.height,
                },
                transform,
                metrics,
                font: this.font,
                text_align: this.textAlign,
                text_baseline: this.textBaseline,
              };
            }
          } catch {
            // Admission below requires an actual measured glyph. Keep native
            // behavior unchanged and fail evidence, never invent a rectangle.
          }
        }
        const observed = {
          canvas: this.canvas,
          text: args[0],
          x: args[1],
          y: args[2],
          glyph,
        };
        witness.__indexViewCanvasText.push(observed);
        witness.__indexViewCanvasTextProbe.push(observed);
        if (witness.__indexViewCanvasText.length > 3000) witness.__indexViewCanvasText.shift();
        if (witness.__indexViewCanvasTextProbe.length > 3000)
          witness.__indexViewCanvasTextProbe.shift();
      }
      return result;
    };
    CanvasRenderingContext2D.prototype.fillText = observedFillText;
    witness.__indexViewRestoreCanvasProbe = () => {
      if (CanvasRenderingContext2D.prototype.fillText === observedFillText)
        CanvasRenderingContext2D.prototype.fillText = nativeFillText;
      witness.__indexViewCanvasText = [];
      witness.__indexViewCanvasTextProbe = [];
    };
    for (const type of ['wheel', 'touchstart', 'touchmove', 'input'])
      window.addEventListener(
        type,
        (event) => {
          if (
            event.target instanceof Element &&
            event.target.closest('.price-chart, .chart-window')
          )
            evidence.push({ type, trusted: event.isTrusted });
        },
        { capture: true, passive: true },
      );
  }, CHECKED);
  await page.routeWebSocket('**/*', (socket) => {
    rejected.push('WEBSOCKET');
    socket.close();
  });
  await page.route('**/*', async (route) => {
    const request = route.request(),
      url = new URL(request.url()),
      path = decodeURIComponent(url.pathname),
      params = Object.fromEntries(url.searchParams),
      reject = async () => {
        rejected.push(`${request.method()} ${url.origin}${path}${url.search}`);
        await route.abort('blockedbyclient');
      };
    if (
      url.origin !== ORIGIN ||
      url.username ||
      url.password ||
      request.method() !== 'GET' ||
      [...url.searchParams].length !== Object.keys(params).length
    )
      return reject();
    if (!path.startsWith('/api/')) {
      if (!assets.has(path) || (path !== '/' && url.search !== '')) return reject();
      if (
        path === '/' &&
        ![ETF, STOCK].some((id) => {
          const scope = id === ETF ? 'fixture' : 'real',
            base = {
              page: 'market',
              market_experiment_scope: scope,
              market_experiment_instrument: id,
            };
          return (
            key('/', params) === key('/', base) ||
            key('/', params) ===
              key('/', {
                ...base,
                market_observation_scope: scope,
                market_observation_instrument: id,
                market_observation_kind: 'fixed',
              })
          );
        })
      )
        return reject();
      await route.continue();
      return;
    }
    let entry = apis.get(key(path, params));
    const current = versions[state.version];
    if (path === `/api/v1/instruments/${ETF}/overview` && url.search === '') {
      const overview = structuredClone(current.etf.overview);
      if (state.quoteOnly) {
        overview.instrument.capabilities.research = {
          status: 'disabled',
          reason_code: 'FIXTURE_ONLY',
          reason: 'Closed fixture research withdrawal; display only.',
        };
        overview.strategy = null;
        overview.strategy_lagging = false;
        overview.strategy_inputs_changed = false;
        overview.view_context.strategy_result_id = null;
        overview.view_context.id += ':quote-only';
      }
      entry = { status: 200, body: overview };
    }
    if (path === `/api/v1/instruments/${ETF}/bars`) {
      const adopted = versions.find(
        (item) =>
          item.etf.context.id + (state.quoteOnly ? ':quote-only' : '') === params.view_context,
      );
      if (
        adopted &&
        ranges.includes(params.interval as Range) &&
        key(path, params) ===
          key(path, {
            view_context: adopted.etf.context.id + (state.quoteOnly ? ':quote-only' : ''),
            interval: params.interval,
          })
      ) {
        const body = structuredClone(coverageResponse(adopted.response(params.interval as Range)));
        if (state.quoteOnly) {
          body.view_context.id += ':quote-only';
          body.view_context.strategy_result_id = null;
          if (body.coverage.anchor.kind === 'etf')
            body.coverage.anchor.view_context = { ...body.view_context };
          for (const bar of body.items) bar.ma5 = bar.ma20 = null;
        }
        entry = { status: 200, body };
      }
    }
    if (path === `/api/v1/instruments/${ETF}/observations`) {
      const adopted = versions.find((item) => item.etf.context.id === params.view_context);
      if (
        adopted &&
        key(path, params) === key(path, { view_context: adopted.etf.context.id, limit: '3' })
      )
        entry = {
          status: 200,
          body: {
            instrument_id: ETF,
            data_mode: 'fixture',
            items: adopted.etf.observations,
            next_cursor: null,
            as_of: adopted.etf.context.quote_cutoff,
            view_context: adopted.etf.context,
          },
        };
    }
    if (path === `/api/v1/instruments/${STOCK}/stock-daily` && url.search === '')
      entry = state.withdrawn
        ? { status: 403, body: { detail: { code: 'STOCK_DAILY_DISPLAY_DISABLED' } } }
        : { status: 200, body: coverageResponse(current.stock) };
    if (!entry) return reject();
    const bytes = JSON.stringify(entry.body);
    const requestPhase = state.phase;
    expectedBodies.set(request, hash(bytes));
    requestPhases.set(request, requestPhase);
    planned.push({
      path,
      query: url.search,
      status: entry.status,
      phase: requestPhase,
      body_sha256: hash(bytes),
    });
    if (
      path === `/api/v1/instruments/${STOCK}/stock-daily` &&
      url.search === '' &&
      entry.status === 403 &&
      requestPhase === 'display-withdrawal'
    ) {
      // The normal button also refetches operational status. Deliver that
      // exact round's real body before the fixture's 403 withdraws its reader;
      // never count an aborted successful response as captured evidence.
      try {
        await expect
          .poll(() => {
            const matches = (item: { path: string; query: string; phase: string | null }) =>
              item.path === `/api/v1/instruments/${STOCK}/stock-daily-refresh` &&
              item.query === '' &&
              item.phase === requestPhase;
            const expected = planned.filter(matches),
              actual = received.filter(matches);
            return (
              expected.length === 1 &&
              actual.length === 1 &&
              expected[0].status === 200 &&
              actual[0].status === 200 &&
              actual[0].capture === 'hashed' &&
              actual[0].body_sha256 === expected[0].body_sha256
            );
          })
          .toBe(true);
      } catch {
        errors.push('withdrawal-status-body-gate');
        try {
          await route.abort('failed');
        } catch {
          errors.push('withdrawal-status-gate-abort');
        }
        return;
      }
    }
    await route.fulfill({
      status: entry.status,
      contentType: 'application/json',
      headers: { 'Cache-Control': 'no-store' },
      body: bytes,
    });
  });
  return {
    value,
    versions,
    admitted,
    state,
    assets,
    planned,
    received,
    downloads,
    rejected,
    errors,
    pending,
  };
}
async function windowValue(tools: Locator): Promise<WindowValue> {
  const dates = await tools
      .locator('.chart-window-heading time')
      .evaluateAll((nodes) => nodes.map((node) => node.getAttribute('datetime'))),
    count = (await tools.locator('.chart-window-heading small').innerText()).match(
      /^(\d+)\s*\/\s*(\d+)\s*条$/,
    );
  expect(dates).toHaveLength(2);
  expect(count).not.toBeNull();
  return { start: dates[0]!, end: dates[1]!, count: Number(count![1]), total: Number(count![2]) };
}
async function full(tools: Locator, dates: string[]) {
  const expected = {
    start: dates[0],
    end: dates.at(-1)!,
    count: dates.length,
    total: dates.length,
  };
  // ETF parent/context replacements genuinely unmount the old reader while
  // its new response is pending. Read readiness and values in one DOM turn:
  // an empty pending reader is not an exception that aborts expect.poll.
  await expect
    .poll(() =>
      tools.evaluate((node) => {
        const times = [...node.querySelectorAll('.chart-window-heading time')],
          count = node
            .querySelector('.chart-window-heading small')
            ?.textContent?.match(/^(\d+)\s*\/\s*(\d+)\s*条$/);
        return times.length === 2 && count
          ? {
              start: times[0].getAttribute('datetime'),
              end: times[1].getAttribute('datetime'),
              count: Number(count[1]),
              total: Number(count[2]),
            }
          : null;
      }),
    )
    .toEqual(expected);
  expect(await windowValue(tools)).toEqual(expected);
  return expected;
}
async function painted(chart: Locator) {
  await expect(chart.locator('.price-chart canvas')).toHaveCount(1);
  await expect
    .poll(() =>
      chart.locator('canvas').evaluate((node) => {
        const canvas = node as HTMLCanvasElement,
          bytes = canvas.getContext('2d')!.getImageData(0, 0, canvas.width, canvas.height).data;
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
}
async function geometry(chart: Locator, controls: Locator) {
  await controls.evaluate((node) => node.scrollIntoView({ block: 'center', behavior: 'instant' }));
  return controls.evaluate((node) => {
    const width = document.documentElement.clientWidth,
      header = document.querySelector('.site-header')!.getBoundingClientRect(),
      canvas = node.closest('section')!.querySelector('canvas')!.getBoundingClientRect();
    return {
      client_width: width,
      scroll_width: document.documentElement.scrollWidth,
      header_bottom: header.bottom,
      canvas: { width: canvas.width, height: canvas.height },
      group: node.getAttribute('aria-label'),
      buttons: [...node.querySelectorAll('button, input[type="range"]')].map((button) => {
        const r = button.getBoundingClientRect(),
          range = document.createRange();
        range.selectNodeContents(button);
        return {
          label: button.getAttribute('aria-label') ?? button.textContent,
          parent_range: button.getAttribute('data-range'),
          disabled: (button as HTMLButtonElement).disabled,
          left: r.left,
          right: r.right,
          top: r.top,
          bottom: r.bottom,
          width: r.width,
          height: r.height,
          hit: [0.2, 0.5, 0.8].map((ratio) => {
            const hit = document.elementFromPoint(r.left + r.width * ratio, r.top + r.height / 2);
            return !!hit && (button === hit || button.contains(hit));
          }),
          text: [...range.getClientRects()].map((text) => ({ left: text.left, right: text.right })),
        };
      }),
    };
  });
}
async function screenshot(page: Page, info: TestInfo, name: string) {
  await page.mouse.move(0, 0);
  const bytes = await page.screenshot({ path: info.outputPath(name), animations: 'disabled' });
  return { name, sha256: hash(bytes), size: bytes.length };
}

async function tooltipGeometry(tooltip: Locator, price: string) {
  const value = await tooltip.evaluate((node, expectedPrice) => {
    const chart = node.closest('.price-chart')!;
    // Default ECharts HTML tooltips are direct children of the public chart DOM.
    // Do not read an ECharts instance or alter its positioning/styles.
    const box = [...chart.children].find((child) => child.contains(node)) as HTMLElement;
    const rect = (element: Element) => {
      const r = element.getBoundingClientRect();
      return {
        left: r.left,
        right: r.right,
        top: r.top,
        bottom: r.bottom,
        width: r.width,
        height: r.height,
      };
    };
    const textRectangles: ReturnType<typeof rect>[] = [];
    const priceRectangles: ReturnType<typeof rect>[] = [];
    const walker = document.createTreeWalker(box, NodeFilter.SHOW_TEXT);
    for (let text = walker.nextNode(); text; text = walker.nextNode()) {
      if (!text.textContent?.trim()) continue;
      const range = document.createRange();
      range.selectNodeContents(text);
      for (const r of range.getClientRects())
        textRectangles.push({
          left: r.left,
          right: r.right,
          top: r.top,
          bottom: r.bottom,
          width: r.width,
          height: r.height,
        });
      const index = text.textContent.indexOf(expectedPrice);
      if (index >= 0) {
        range.setStart(text, index);
        range.setEnd(text, index + expectedPrice.length);
        for (const r of range.getClientRects())
          priceRectangles.push({
            left: r.left,
            right: r.right,
            top: r.top,
            bottom: r.bottom,
            width: r.width,
            height: r.height,
          });
      }
    }
    return {
      tooltip: rect(box),
      chart: rect(chart),
      viewport: { width: document.documentElement.clientWidth, height: innerHeight },
      header_bottom: document.querySelector('.site-header')!.getBoundingClientRect().bottom,
      client_width: box.clientWidth,
      scroll_width: box.scrollWidth,
      client_height: box.clientHeight,
      scroll_height: box.scrollHeight,
      actual_text: box.innerText,
      price: expectedPrice,
      price_rectangles: priceRectangles,
      text_rectangles: textRectangles,
    };
  }, price);
  const bounds = {
    left: Math.max(0, value.chart.left),
    right: Math.min(value.viewport.width, value.chart.right),
    top: Math.max(value.header_bottom, value.chart.top),
    bottom: Math.min(value.viewport.height, value.chart.bottom),
  };
  expect(value.tooltip.width).toBeGreaterThan(0);
  expect(value.tooltip.height).toBeGreaterThan(0);
  expect(value.tooltip.left).toBeGreaterThanOrEqual(bounds.left - 1);
  expect(value.tooltip.right).toBeLessThanOrEqual(bounds.right + 1);
  expect(value.tooltip.top).toBeGreaterThanOrEqual(bounds.top - 1);
  expect(value.tooltip.bottom).toBeLessThanOrEqual(bounds.bottom + 1);
  expect(value.scroll_width).toBeLessThanOrEqual(value.client_width + 1);
  expect(value.scroll_height).toBeLessThanOrEqual(value.client_height + 1);
  expect(value.price_rectangles).toHaveLength(1);
  expect(value.text_rectangles.length).toBeGreaterThan(0);
  for (const r of [...value.price_rectangles, ...value.text_rectangles]) {
    expect(r.left).toBeGreaterThanOrEqual(value.tooltip.left - 1);
    expect(r.right).toBeLessThanOrEqual(value.tooltip.right + 1);
    expect(r.top).toBeGreaterThanOrEqual(value.tooltip.top - 1);
    expect(r.bottom).toBeLessThanOrEqual(value.tooltip.bottom + 1);
    expect(r.left).toBeGreaterThanOrEqual(bounds.left - 1);
    expect(r.right).toBeLessThanOrEqual(bounds.right + 1);
    expect(r.top).toBeGreaterThanOrEqual(bounds.top - 1);
    expect(r.bottom).toBeLessThanOrEqual(bounds.bottom + 1);
  }
  return value;
}

type Surface = 'etf' | 'stock';
type PlotRow = {
  date: string;
  close: string;
  ma5: string | null;
  ma20: string | null;
  suspended: boolean;
};
function plotRows(value: ReturnType<typeof models>, surface: Surface, range: Range): PlotRow[] {
  return surface === 'etf'
    ? value.response(range).items.map((row) => ({
        date: row.trading_date,
        close: row.close,
        ma5: row.ma5,
        ma20: row.ma20,
        suspended: false,
      }))
    : selected(value.stock.snapshot.fact.rows, range).map((row) => ({
        date: row.date,
        close: row.close,
        ma5: null,
        ma20: null,
        suspended: row.trade_status === 'suspended',
      }));
}
function decimal(value: string) {
  expect(value).toMatch(/^\d+(?:\.\d+)?$/);
  const [whole, fraction = ''] = value.split('.');
  return { integer: BigInt(whole + fraction), denominator: 10n ** BigInt(fraction.length) };
}
// Independent exact rational display oracle; never imports the production transform.
function indexText(value: string, base: string) {
  const v = decimal(value),
    b = decimal(base),
    numerator = v.integer * b.denominator * 10000n,
    denominator = v.denominator * b.integer;
  expect(denominator > 0n).toBe(true);
  const rounded =
    numerator / denominator + ((numerator % denominator) * 2n >= denominator ? 1n : 0n);
  return String(rounded / 100n) + '.' + String(rounded % 100n).padStart(2, '0');
}
function rawText(value: string, surface: Surface) {
  return Number(value).toFixed(surface === 'etf' ? 3 : 2);
}
function expectedSeries(rows: PlotRow[], basis: string, indexed: boolean, showMa: boolean) {
  const scale = (value: string) =>
    indexed ? (Number(value) * 100) / Number(basis) : Number(value);
  const prices = rows.map((row) => scale(row.close));
  const averages = showMa
    ? rows.flatMap((row) =>
        [row.ma5, row.ma20].filter((value): value is string => value !== null).map(scale),
      )
    : [];
  const extent = [...prices, ...averages],
    padding = (Math.max(...extent) - Math.min(...extent)) * 0.22;
  return {
    prices,
    min:
      Math.min(...extent) >= 0
        ? Math.max(0, Math.floor((Math.min(...extent) - padding) * 10) / 10)
        : Math.floor((Math.min(...extent) - padding) * 10) / 10,
    max: Math.ceil((Math.max(...extent) + padding) * 10) / 10,
  };
}
async function basis(chart: Locator, rows: PlotRow[], surface: Surface) {
  const caption = chart.locator('.chart-price-basis');
  await expect(caption).toContainText('起点=100');
  await expect(caption.locator('time')).toHaveAttribute('datetime', rows[0].date);
  await expect(caption).toContainText(
    '原价 ' + String(Number(rows[0].close)) + ' ' + (surface === 'etf' ? 'CNY' : '元 / 股'),
  );
  await expect(caption).toContainText('未复权价格相对变化，不含分红、费用及持仓');
  return await caption.innerText();
}
async function assertScale(
  chart: Locator,
  rows: PlotRow[],
  surface: Surface,
  indexed: boolean,
  showMa: boolean,
) {
  const controls = chart.getByRole('group', { name: '图表价格刻度', exact: true });
  await expect(
    controls.getByRole('button', { name: indexed ? '价格指数' : '原始价格', exact: true }),
  ).toHaveAttribute('aria-pressed', 'true');
  const view = await windowValue(chart.getByRole('group', { name: '日线图局部视图', exact: true }));
  const last = rows.find((row) => row.date === view.end)!;
  const label = await chart.locator('.price-chart').getAttribute('aria-label');
  if (indexed) {
    expect(label).toContain('日线价格指数走势图');
    expect(label).toContain('最后价格指数 ' + indexText(last.close, rows[0].close) + '，起点=100');
    expect(label).toContain('基准 ' + rows[0].date);
    await basis(chart, rows, surface);
    await expect(chart.locator('.chart-footer')).toContainText('价格指数');
    await expect(chart.locator('.chart-footer')).not.toContainText('收盘价');
    if (showMa) await expect(chart.locator('.chart-footer')).toContainText('MA20 指数');
  } else {
    expect(label).toContain('日线收盘价走势图');
    expect(label).toContain('最后收盘价 ' + rawText(last.close, surface));
    await expect(chart.locator('.chart-price-basis')).toHaveCount(0);
    await expect(chart.locator('.chart-footer')).toContainText('收盘价');
  }
  if (!showMa) expect(label).not.toContain('显示 MA');
  return { window: view, aria: label, footer: await chart.locator('.chart-footer').innerText() };
}
async function scaleGeometry(chart: Locator, surface: Surface, width: number) {
  const group = chart.getByRole('group', { name: '图表价格刻度', exact: true });
  const measured = await geometry(chart, group);
  expect(measured.buttons).toHaveLength(2);
  expect(measured.scroll_width).toBeLessThanOrEqual(measured.client_width + 1);
  expect(measured.canvas.height).toBeCloseTo(surface === 'stock' || width > 639 ? 302 : 255, 3);
  for (const button of measured.buttons) {
    expect(button.width).toBeGreaterThanOrEqual(44);
    expect(button.height).toBeGreaterThanOrEqual(44);
    expect(button.left).toBeGreaterThanOrEqual(0);
    expect(button.right).toBeLessThanOrEqual(measured.client_width + 1);
    expect(button.top).toBeGreaterThanOrEqual(measured.header_bottom);
    expect(button.hit).toEqual([true, true, true]);
    for (const text of button.text) {
      expect(text.left).toBeGreaterThanOrEqual(button.left - 1);
      expect(text.right).toBeLessThanOrEqual(button.right + 1);
    }
  }
  const caption = chart.locator('.chart-price-basis');
  const lines = await caption.evaluateAll((nodes) =>
    nodes.flatMap((node) => {
      const range = document.createRange();
      range.selectNodeContents(node);
      return [...range.getClientRects()].map((r) => ({ left: r.left, right: r.right }));
    }),
  );
  for (const line of lines) {
    expect(line.left).toBeGreaterThanOrEqual(0);
    expect(line.right).toBeLessThanOrEqual(measured.client_width + 1);
  }
  return { controls: measured, basis_lines: lines };
}
async function drawnPoint(
  page: Page,
  chart: Locator,
  allRows: PlotRow[],
  surface: Surface,
  indexed: boolean,
  showMa: boolean,
  date?: string,
) {
  await chart
    .locator('canvas')
    .evaluate((node) => node.scrollIntoView({ block: 'center', behavior: 'instant' }));
  const view = await windowValue(chart.getByRole('group', { name: '日线图局部视图', exact: true }));
  const start = allRows.findIndex((row) => row.date === view.start),
    rows = allRows.slice(start, start + view.count);
  const gridWidth = await chart
      .locator('canvas')
      .evaluate((node) => node.getBoundingClientRect().width - 54 - 38),
    cssPointPitch = gridWidth / (rows.length - 1),
    denseEndpoint = date === undefined && cssPointPitch < 1,
    chosen = date
      ? rows.findIndex((row) => row.date === date)
      : denseEndpoint
        ? rows.length - 1
        : Math.min(20, rows.length - 2);
  // Pick before observing a tooltip: sub-pixel categories need a reachable endpoint.
  // Explicit first=100 and source-suspension dates keep their exact original targets.
  expect(chosen).toBeGreaterThanOrEqual(0);
  const row = rows[chosen],
    expected = expectedSeries(rows, allRows[0].close, indexed, showMa);
  const measured = await chart.locator('canvas').evaluate(
    (node, args) => {
      const canvas = node as HTMLCanvasElement,
        rect = canvas.getBoundingClientRect(),
        x = 54 + ((rect.width - 54 - 38) * args.index) / (args.count - 1),
        y = 24 + ((args.max - args.value) / (args.max - args.min)) * (rect.height - 24 - 36),
        ratio = canvas.width / rect.width;
      const pixels = canvas
        .getContext('2d')!
        .getImageData(
          Math.round((x - 7) * ratio),
          Math.round((y - 7) * ratio),
          Math.max(1, Math.round(14 * ratio)),
          Math.max(1, Math.round(14 * ratio)),
        ).data;
      let blue = 0,
        gold = 0;
      for (let i = 0; i < pixels.length; i += 4) {
        if (
          pixels[i + 3] > 100 &&
          pixels[i + 2] > 150 &&
          pixels[i + 2] > pixels[i] + 60 &&
          pixels[i + 1] < 180
        )
          blue++;
        if (
          pixels[i + 3] > 100 &&
          Math.abs(pixels[i] - 155) < 25 &&
          Math.abs(pixels[i + 1] - 115) < 25 &&
          Math.abs(pixels[i + 2] - 49) < 25
        )
          gold++;
      }
      return {
        x: args.denseEndpoint ? Math.round(rect.left + x) : rect.left + x,
        unrounded_x: rect.left + x,
        y: rect.top + y,
        blue,
        gold,
        canvas: { left: rect.left, top: rect.top, width: rect.width, height: rect.height },
        client_width: document.documentElement.clientWidth,
        scroll_width: document.documentElement.scrollWidth,
      };
    },
    {
      index: chosen,
      count: rows.length,
      min: expected.min,
      max: expected.max,
      value: expected.prices[chosen],
      denseEndpoint,
    },
  );
  if (denseEndpoint) expect(measured.x).toBeCloseTo(measured.unrounded_x, 6);
  expect(measured.scroll_width).toBeLessThanOrEqual(measured.client_width + 1);
  if (row.suspended) expect(measured.gold).toBeGreaterThan(5);
  else expect(measured.blue).toBeGreaterThan(5);
  await page.mouse.move(measured.x, measured.y);
  const tooltip = chart.locator('.price-chart > div').filter({ hasText: row.date });
  await expect(tooltip).toBeVisible();
  const expectedPrice = indexed
    ? indexText(row.close, allRows[0].close)
    : rawText(row.close, surface);
  await expect(tooltip).toContainText(indexed ? '价格指数' : '收盘价');
  await expect(tooltip).toContainText(expectedPrice);
  if (indexed) {
    await expect(tooltip).not.toContainText('收盘价');
    await expect(tooltip).not.toContainText('CNY');
    await expect(tooltip).not.toContainText('元');
  }
  if (showMa)
    for (const [name, value] of [
      ['MA5', row.ma5],
      ['MA20', row.ma20],
    ] as const) {
      expect(value).not.toBeNull();
      await expect(tooltip).toContainText(name + (indexed ? ' 指数' : ''));
      await expect(tooltip).toContainText(
        indexed ? indexText(value!, allRows[0].close) : rawText(value!, surface),
      );
    }
  else {
    await expect(tooltip).not.toContainText('MA5');
    await expect(tooltip).not.toContainText('MA20');
  }
  if (row.suspended) await expect(tooltip).toContainText('来源标记停牌，非成交价格更新');
  const tooltipBounds = await tooltipGeometry(tooltip, expectedPrice);
  const actualCanvasText = await chart
    .locator('canvas')
    .evaluate((canvas) =>
      (window as Witness).__indexViewCanvasText
        .filter((item) => item.canvas === canvas)
        .map(({ text, x, y }) => ({ text, x, y })),
    );
  if (indexed) {
    expect(actualCanvasText.some((item) => item.text === '价格指数')).toBe(true);
    const labels = actualCanvasText.filter((item) => /^\d+\.\d{2}$/.test(item.text) && item.x < 54);
    expect(labels.length).toBeGreaterThanOrEqual(2);
    expect(
      labels.some(
        (item) =>
          Number(item.text) > 50 &&
          Number(item.text) >= expected.min - 1 &&
          Number(item.text) <= expected.max + 1,
      ),
    ).toBe(true);
  }
  return {
    selection: {
      reason: date
        ? 'explicit-immutable-date'
        : denseEndpoint
          ? 'css-pitch-below-one-last-category-endpoint'
          : 'interior-index-20',
      css_point_pitch: cssPointPitch,
      index: chosen,
      count: rows.length,
    },
    date: row.date,
    source_close: row.close,
    source_ma5: row.ma5,
    source_ma20: row.ma20,
    base: allRows[0],
    expected_price: expectedPrice,
    expected_axis: { min: expected.min, max: expected.max },
    measured,
    tooltip: await tooltip.innerText(),
    tooltip_geometry: tooltipBounds,
    actual_native_canvas_text: actualCanvasText,
  };
}
async function clearDrawText(page: Page) {
  await page.evaluate(() => {
    (window as Witness).__indexViewCanvasText = [];
  });
}

async function captureView(
  page: Page,
  chart: Locator,
  info: TestInfo,
  name: string,
  indexed: boolean,
) {
  await chart.locator('.price-chart').evaluate((node) => {
    const header = document.querySelector('.site-header')!.getBoundingClientRect();
    window.scrollTo({
      top: scrollY + node.getBoundingClientRect().top - header.bottom - 12,
      behavior: 'instant',
    });
  });
  const frame = await chart.evaluate((node, showBasis) => {
    const header = document.querySelector('.site-header')!.getBoundingClientRect();
    const elements = [
      node.querySelector('canvas')!,
      ...node.querySelectorAll('.chart-price-scale button'),
      ...(showBasis ? [node.querySelector('.chart-price-basis')!] : []),
    ];
    return {
      header_bottom: header.bottom,
      viewport_height: document.documentElement.clientHeight,
      elements: elements.map((element) => {
        const r = element.getBoundingClientRect();
        return {
          tag: element.tagName,
          text: element.textContent,
          top: r.top,
          bottom: r.bottom,
          left: r.left,
          right: r.right,
        };
      }),
    };
  }, indexed);
  for (const element of frame.elements) {
    expect(element.top).toBeGreaterThanOrEqual(frame.header_bottom);
    expect(element.bottom).toBeLessThanOrEqual(frame.viewport_height);
  }
  return { frame, screenshot: await screenshot(page, info, name) };
}

async function fullAmountGeometry(chart: Locator) {
  const amount = chart
    .locator('.stock-daily-metrics > div')
    .filter({ has: chart.page().getByText('成交额', { exact: true }) })
    .locator('dd');
  const value = await amount.evaluate((node) => {
    const text = node.firstChild!;
    const range = document.createRange();
    range.selectNodeContents(text);
    return {
      value: text.textContent,
      client_width: document.documentElement.clientWidth,
      lines: [...range.getClientRects()].map((r) => ({ left: r.left, right: r.right })),
    };
  });
  expect(value.value).toBe('5,200,000,000.12');
  expect(value.lines).toHaveLength(1);
  expect(value.lines[0].left).toBeGreaterThanOrEqual(0);
  expect(value.lines[0].right).toBeLessThanOrEqual(value.client_width + 1);
  return value;
}

for (const surface of ['etf', 'stock'] as const)
  test(
    surface +
      ': original prices and a fixed-basis index share the admitted window without changing quotes',
    async ({ page, context, browser }, info) => {
      const setup = await fixture(page),
        started = new Date().toISOString(),
        id = surface === 'etf' ? ETF : STOCK,
        other = surface === 'etf' ? STOCK : ETF,
        chart = page.getByRole('region', {
          name: surface === 'etf' ? '日线走势' : '股票日线走势',
          exact: true,
        }),
        tools = chart.getByRole('group', { name: '日线图局部视图', exact: true }),
        controls = chart.getByRole('group', { name: '图表价格刻度', exact: true }),
        parent = chart.getByRole('group', {
          name: surface === 'etf' ? '行情区间' : '股票日线区间',
          exact: true,
        }),
        quote = page.getByRole('region', {
          name: surface === 'etf' ? '当前品种' : '当前股票',
          exact: true,
        }),
        stages: unknown[] = [],
        screens: Awaited<ReturnType<typeof screenshot>>[] = [];
      let completed = false,
        guardError: unknown;
      const rows = (version = setup.state.version, range: Range = '3m') =>
        plotRows(setup.versions[version], surface, range);
      const reads = () =>
        setup.planned.filter(
          (call) => call.path.endsWith('/bars') || call.path.endsWith('/stock-daily'),
        );
      const refresh = () =>
        surface === 'etf'
          ? quote.getByRole('button', { name: '刷新品种', exact: true })
          : chart.getByRole('button', { name: '重新读取股票日线', exact: true });
      const chooseMode = async (indexed: boolean) => {
        await clearDrawText(page);
        const button = controls.getByRole('button', {
          name: indexed ? '价格指数' : '原始价格',
          exact: true,
        });
        await button.focus();
        await button.press('Enter');
        await painted(chart);
        await expect(button).toHaveAttribute('aria-pressed', 'true');
        if (indexed)
          await expect
            .poll(() =>
              chart
                .locator('canvas')
                .evaluate((canvas) =>
                  (window as Witness).__indexViewCanvasText.some(
                    (item) => item.text === '价格指数' && item.canvas === canvas,
                  ),
                ),
            )
            .toBe(true);
      };
      try {
        await page.goto(
          '/?' +
            new URLSearchParams({
              page: 'market',
              market_experiment_scope: surface === 'etf' ? 'fixture' : 'real',
              market_experiment_instrument: id,
            }),
          { waitUntil: 'domcontentloaded' },
        );
        await painted(chart);
        await full(
          tools,
          rows().map((row) => row.date),
        );
        await assertScale(chart, rows(), surface, false, surface === 'etf');
        const quoteText = await quote.innerText(),
          rawGeometry = await scaleGeometry(chart, surface, page.viewportSize()!.width);
        if (surface === 'stock') {
          await expect(quote.getByText('1,330', { exact: true })).toBeVisible();
          await expect(chart).toContainText('5,200,000,000.12');
        }
        const rawPoint = await drawnPoint(
          page,
          chart,
          rows(),
          surface,
          false,
          surface === 'etf',
          surface === 'stock' ? '2026-09-18' : undefined,
        );
        const rawCapture = await captureView(page, chart, info, 'original-price.png', false);
        screens.push(rawCapture.screenshot);
        stages.push({
          phase: 'original',
          geometry: rawGeometry,
          point: rawPoint,
          captured_viewport: rawCapture.frame,
          amount: surface === 'stock' ? await fullAmountGeometry(chart) : null,
        });
        const localStart = setup.planned.length;
        await tools.getByRole('button', { name: '放大日线图', exact: true }).click();
        const slider = tools.getByRole('slider', { name: '平移日线图日期区间', exact: true });
        await slider.focus();
        await slider.press('Home');
        const early = await windowValue(tools);
        expect(early.count).toBeLessThan(early.total);
        await chooseMode(true);
        expect(await windowValue(tools)).toEqual(early);
        await assertScale(chart, rows(), surface, true, surface === 'etf');
        const baseBefore = await basis(chart, rows(), surface),
          earlyPoint = await drawnPoint(
            page,
            chart,
            rows(),
            surface,
            true,
            surface === 'etf',
            rows()[0].date,
          );
        expect(earlyPoint.expected_price).toBe('100.00');
        await slider.focus();
        await slider.press('End');
        const late = await windowValue(tools);
        expect(late.start).not.toBe(early.start);
        expect(await basis(chart, rows(), surface)).toBe(baseBefore);
        await chooseMode(false);
        expect(await windowValue(tools)).toEqual(late);
        await chooseMode(true);
        expect(await windowValue(tools)).toEqual(late);
        if (surface === 'etf') {
          const ma = chart.getByRole('checkbox', {
            name: '显示价格参考均线 MA5 / MA20',
            exact: true,
          });
          await ma.uncheck();
          expect(await windowValue(tools)).toEqual(late);
          await assertScale(chart, rows(), surface, true, false);
          await ma.check();
          expect(await windowValue(tools)).toEqual(late);
          await assertScale(chart, rows(), surface, true, true);
        }
        if (info.project.use.hasTouch) {
          await slider.evaluate((node) =>
            node.scrollIntoView({ block: 'center', behavior: 'instant' }),
          );
          const box = (await slider.boundingBox())!,
            session = await context.newCDPSession(page);
          for (const [type, ratio] of [
            ['touchStart', 0.8],
            ['touchMove', 0.6],
            ['touchMove', 0.3],
            ['touchEnd', 0.3],
          ] as const)
            await session.send('Input.dispatchTouchEvent', {
              type,
              touchPoints:
                type === 'touchEnd'
                  ? []
                  : [{ x: box.x + box.width * ratio, y: box.y + box.height / 2, id: 0 }],
            });
          await session.detach();
          const inputs = await page.evaluate(() => (window as Witness).__indexViewInputs);
          expect(inputs.some((input) => input.type === 'touchstart' && input.trusted)).toBe(true);
          expect(inputs.some((input) => input.type === 'touchmove' && input.trusted)).toBe(true);
        }
        await slider.focus();
        await slider.press('End');
        const indexGeometry = await scaleGeometry(chart, surface, page.viewportSize()!.width),
          indexPoint = await drawnPoint(
            page,
            chart,
            rows(),
            surface,
            true,
            surface === 'etf',
            surface === 'stock' ? '2026-09-18' : undefined,
          );
        const indexCapture = await captureView(
          page,
          chart,
          info,
          'fixed-basis-price-index.png',
          true,
        );
        screens.push(indexCapture.screenshot);
        stages.push({
          phase: 'index-viewport',
          captured_viewport: indexCapture.frame,
          amount: surface === 'stock' ? await fullAmountGeometry(chart) : null,
        });
        const canvas = chart.locator('canvas');
        const box = (await canvas.boundingBox())!,
          wheelBefore = await page.evaluate(() => scrollY);
        await page.mouse.move(box.x + box.width / 2, box.y + box.height / 2);
        const beforeWheel = await windowValue(tools);
        await page.mouse.wheel(0, wheelBefore > 180 ? -160 : 160);
        await expect
          .poll(() => page.evaluate((old) => Math.abs(scrollY - old), wheelBefore))
          .toBeGreaterThan(20);
        expect(await windowValue(tools)).toEqual(beforeWheel);
        expect(await quote.innerText()).toBe(quoteText);
        expect(setup.planned).toHaveLength(localStart);
        stages.push({
          phase: 'local-mode-pan-no-rebase',
          early,
          late,
          basis: baseBefore,
          early_point: earlyPoint,
          index_point: indexPoint,
          geometry: indexGeometry,
          extra_gets: setup.planned.length - localStart,
          wheel_before: wheelBefore,
          wheel_after: await page.evaluate(() => scrollY),
        });
        setup.state.phase = 'parent-all';
        const beforeRange = setup.planned.length,
          priorRangeTools = await tools.elementHandle(),
          priorRangePlot = await chart.locator('.price-chart').elementHandle();
        await parent.locator('[data-range="all"]').click();
        await full(
          tools,
          rows(0, 'all').map((row) => row.date),
        );
        await painted(chart);
        if (surface === 'etf') {
          expect(await priorRangeTools!.evaluate((node) => node.isConnected)).toBe(false);
          expect(await priorRangePlot!.evaluate((node) => node.isConnected)).toBe(false);
          await assertScale(chart, rows(0, 'all'), surface, false, true);
          const localIndexBaseline = setup.planned.length;
          await chooseMode(true);
          expect(setup.planned).toHaveLength(localIndexBaseline);
          stages.push({
            phase: 'etf-parent-GET-true-unmount-defaults-raw',
            old_tools_detached: true,
            old_plot_detached: true,
            local_index_extra_gets: setup.planned.length - localIndexBaseline,
          });
        }
        await assertScale(chart, rows(0, 'all'), surface, true, surface === 'etf');
        expect(await basis(chart, rows(0, 'all'), surface)).not.toBe(baseBefore);
        if (surface === 'stock') expect(setup.planned).toHaveLength(beforeRange);
        else
          expect(
            reads().some(
              (call) =>
                call.phase === 'parent-all' &&
                new URLSearchParams(call.query).get('interval') === 'all',
            ),
          ).toBe(true);
        const allPoint = await drawnPoint(
          page,
          chart,
          rows(0, 'all'),
          surface,
          true,
          surface === 'etf',
          surface === 'stock' ? '2026-09-18' : undefined,
        );
        if (surface === 'etf') {
          expect(
            rows(0, 'all')
              .slice(0, 19)
              .every((row) => row.ma20 === null),
          ).toBe(true);
          expect(rows()[0].ma20).not.toBeNull();
        }
        await tools.getByRole('button', { name: '放大日线图', exact: true }).click();
        const beforeRead = await windowValue(tools),
          beforeReadTools = await tools.elementHandle();
        setup.state.phase = 'same-content';
        const sameReads = reads().length,
          overviewPath = '/api/v1/instruments/' + ETF + '/overview',
          overviewReads = () => setup.planned.filter((call) => call.path === overviewPath).length,
          sameOverviewReads = overviewReads();
        await refresh().click();
        if (surface === 'etf') {
          // Refreshing the overview with an unchanged context does not refetch bars.
          await expect.poll(overviewReads).toBe(sameOverviewReads + 1);
          await expect(refresh()).toBeEnabled();
          expect(reads()).toHaveLength(sameReads);
        } else await expect.poll(() => reads().length).toBeGreaterThan(sameReads);
        await painted(chart);
        expect(await tools.evaluate((node, old) => node === old, beforeReadTools)).toBe(true);
        expect(await windowValue(tools)).toEqual(beforeRead);
        await assertScale(chart, rows(0, 'all'), surface, true, surface === 'etf');
        stages.push({
          phase: 'adopted-range-new-basis-and-same-mounted-content-retains',
          all_point: allPoint,
          window: beforeRead,
          same_content_tools_dom: true,
          fact_reads_before: sameReads,
          fact_reads_after: reads().length,
          overview_reads_before: sameOverviewReads,
          overview_reads_after: overviewReads(),
        });
        const handle = await tools.elementHandle();
        setup.state.phase = 'hidden';
        await openAdvancedTools(page);
        await page
          .getByRole('navigation', { name: '主导航', exact: true })
          .getByRole('button', { name: '策略', exact: true })
          .click();
        await expect(
          page.getByRole('heading', { name: '把想法，写成可验证的规则。', exact: true }),
        ).toBeVisible();
        await expect(chart).toBeHidden();
        setup.state.phase = 'returned';
        await page
          .getByRole('navigation', { name: '主导航', exact: true })
          .getByRole('button', { name: '市场', exact: true })
          .click();
        await painted(chart);
        expect(await tools.evaluate((node, old) => node === old, handle)).toBe(true);
        expect(await windowValue(tools)).toEqual(beforeRead);
        await assertScale(chart, rows(0, 'all'), surface, true, surface === 'etf');
        stages.push({ phase: 'activity', same_tools_dom: true, window: await windowValue(tools) });
        const oldSnapshotBasis = await basis(chart, rows(0, 'all'), surface),
          priorSnapshotTools = await tools.elementHandle(),
          priorSnapshotPlot = await chart.locator('.price-chart').elementHandle();
        setup.state.phase = 'new-snapshot';
        setup.state.version = 1;
        const beforeNew = reads().length;
        await refresh().click();
        await expect.poll(() => reads().length).toBeGreaterThan(beforeNew);
        await full(
          tools,
          rows(1, 'all').map((row) => row.date),
        );
        await painted(chart);
        if (surface === 'etf') {
          expect(await priorSnapshotTools!.evaluate((node) => node.isConnected)).toBe(false);
          expect(await priorSnapshotPlot!.evaluate((node) => node.isConnected)).toBe(false);
          await assertScale(chart, rows(1, 'all'), surface, false, true);
          const localIndexBaseline = setup.planned.length;
          await chooseMode(true);
          expect(setup.planned).toHaveLength(localIndexBaseline);
          stages.push({
            phase: 'etf-new-context-GET-true-unmount-defaults-raw',
            old_tools_detached: true,
            old_plot_detached: true,
            local_index_extra_gets: setup.planned.length - localIndexBaseline,
          });
        }
        await assertScale(chart, rows(1, 'all'), surface, true, surface === 'etf');
        const newBasis = await basis(chart, rows(1, 'all'), surface);
        expect(newBasis).not.toBe(oldSnapshotBasis);
        stages.push({
          phase:
            surface === 'etf'
              ? 'new-snapshot-GET-remount-then-local-index'
              : 'mounted-stock-new-snapshot-resets-window-retains-index',
          basis: newBasis,
          point: await drawnPoint(
            page,
            chart,
            rows(1, 'all'),
            surface,
            true,
            surface === 'etf',
            surface === 'stock' ? '2026-09-18' : undefined,
          ),
        });
        const directory = page.getByRole('region', { name: '品种目录与自选', exact: true });
        const select = async (next: string) => {
          const open = directory.getByRole('button', { name: '展开品种与自选', exact: true });
          if (await open.isVisible()) await open.click();
          await directory
            .getByRole('button', {
              name:
                next === ETF ? '查看 工程验收 ETF ' + ETF + ' ' + ETF : '查看 贵州茅台 ' + STOCK,
              exact: true,
            })
            .click();
        };
        await tools.getByRole('button', { name: '放大日线图', exact: true }).click();
        setup.state.phase = 'other-identity';
        await select(other);
        await expect(chart).toHaveCount(0);
        await painted(
          page.getByRole('region', {
            name: surface === 'etf' ? '股票日线走势' : '日线走势',
            exact: true,
          }),
        );
        setup.state.phase = 'true-remount';
        await select(id);
        await painted(chart);
        await full(
          tools,
          rows(1, 'all').map((row) => row.date),
        );
        await assertScale(chart, rows(1, 'all'), surface, false, surface === 'etf');
        stages.push({ phase: 'true-unmount-defaults-original', window: await windowValue(tools) });
        if (surface === 'etf') {
          setup.state.phase = 'research-withdrawal';
          setup.state.quoteOnly = true;
          await refresh().click();
          await expect(
            chart.getByRole('checkbox', { name: '显示价格参考均线 MA5 / MA20', exact: true }),
          ).toHaveCount(0);
          await chooseMode(true);
          await assertScale(chart, rows(1, 'all'), surface, true, false);
          stages.push({
            phase: 'quote-only-no-MA',
            point: await drawnPoint(page, chart, rows(1, 'all'), surface, true, false),
          });
        } else {
          setup.state.phase = 'display-withdrawal';
          setup.state.withdrawn = true;
          await refresh().click();
          await expect(chart.locator('canvas')).toHaveCount(0);
          await expect(controls).toHaveCount(0);
          await expect(chart.locator('.chart-price-basis')).toHaveCount(0);
          await expect(chart).toContainText('日线展示能力已撤回，已撤下旧日线；资料展示独立。');
          stages.push({ phase: '403-withdraws-plot-index-and-source-state' });
        }
        completed = true;
      } finally {
        // A planned route is not yet a received response. Let actual headers
        // arrive within the original expect deadline before draining body reads;
        // the strict body/hash and multiset guards below still decide success.
        try {
          await expect
            .poll(
              () =>
                JSON.stringify(
                  setup.planned
                    .map((item) => item.path + '|' + item.query + '|' + item.status)
                    .sort(),
                ) ===
                JSON.stringify(
                  setup.received
                    .map((item) => item.path + '|' + item.query + '|' + item.status)
                    .sort(),
                ),
            )
            .toBe(true);
        } catch (error) {
          guardError = error;
        }
        await Promise.all(setup.pending);
        if (!page.isClosed()) {
          try {
            await page.evaluate(() => (window as Witness).__indexViewRestoreCanvasProbe());
          } catch {
            setup.errors.push('native-canvas-probe-cleanup');
          }
        }
        try {
          expect(setup.rejected).toEqual([]);
          expect(setup.errors).toEqual([]);
          expect(
            setup.received.filter((item) => item.status === 200 && item.capture !== 'hashed'),
          ).toEqual([]);
          expect(
            setup.planned.map((item) => item.path + '|' + item.query + '|' + item.status).sort(),
          ).toEqual(
            setup.received.map((item) => item.path + '|' + item.query + '|' + item.status).sort(),
          );
          for (const suffix of ['/', '.js', '.css'])
            expect(
              setup.downloads.some((item) =>
                suffix === '/' ? item.path === '/' : item.path.endsWith(suffix),
              ),
            ).toBe(true);
        } catch (error) {
          guardError = error;
        }
        const sealed =
          completed && !guardError && info.status === 'passed' && info.errors.length === 0;
        const proof = {
          contract: 'price-index-view-offline/v1',
          status: sealed ? 'passed' : 'failed',
          project: info.project.name,
          surface,
          fixture: 'closed-synthetic-admitted-DTOs-not-live-API-source-or-permission',
          started_at: started,
          finished_at: new Date().toISOString(),
          browser_version: browser.version(),
          viewport: page.viewportSize(),
          engineering_305_not_real_320: info.project.name === 'engineering-305',
          touch_context: !!info.project.use.hasTouch,
          browser_clock: 'Date-only-proxy-native-timers-performance-scroll-and-input',
          canvas_observation: 'transparent-native-fillText-delegation-no-ECharts-private-state',
          admission: setup.admitted,
          input_models_sha256: hash(JSON.stringify(setup.versions)),
          stages,
          planned: setup.planned,
          received: setup.received,
          assets: Object.fromEntries(setup.assets),
          downloads: setup.downloads,
          screenshots: screens,
          trusted_inputs: await page.evaluate(() => (window as Witness).__indexViewInputs),
          rejected: setup.rejected,
          errors: setup.errors,
          seal: {
            test_status_at_seal: info.status,
            test_errors_at_seal: info.errors.length,
            evidence_guard_failed: guardError !== undefined,
          },
        };
        const file = info.outputPath('price-index-view-proof.json');
        await writeFile(file, JSON.stringify(proof, null, 2) + '\n', { flag: 'wx' });
        await info.attach('price-index-view-proof.json', {
          path: file,
          contentType: 'application/json',
        });
      }
      if (guardError !== undefined) throw guardError;
    },
  );

// The coverage suite deliberately reuses the same closed-route/body/asset
// witnesses. Its engineered Date jumps do not replace native monotonic timers.
// Existing index cases above are selected separately and keep their assertions.
if (process.env.LAICAI_MARKET_COVERAGE_E2E === '1')
  for (const surface of ['etf', 'stock'] as const)
    test(`coverage: ${surface} keeps history while checking same-response coverage`, async ({
      page,
      browser,
    }, info) => {
      const setup = await fixture(page, true),
        id = surface === 'etf' ? ETF : STOCK,
        chart = page.getByRole('region', {
          name: surface === 'etf' ? '日线走势' : '股票日线走势',
          exact: true,
        }),
        coverage = chart.getByRole('group', { name: '行情覆盖状态', exact: true }),
        status = coverage.getByRole('status'),
        tools = chart.getByRole('group', { name: '日线图局部视图', exact: true }),
        scale = chart.getByRole('group', { name: '图表价格刻度', exact: true }),
        quote = page.getByRole('region', {
          name: surface === 'etf' ? '当前品种' : '当前股票',
          exact: true,
        }),
        details = coverage.locator('details'),
        stages: unknown[] = [],
        screens: Awaited<ReturnType<typeof screenshot>>[] = [];
      let completed = false,
        guardError: unknown;
      const recheck = () =>
        coverage.getByRole('button', {
          name: surface === 'etf' ? '重新核对覆盖状态' : '重新读取日线及覆盖状态',
          exact: true,
        });
      const clock = async (checked: string) =>
        page.evaluate(
          (value) => ((window as Witness).__coverageClock = Date.parse(value)),
          checked,
        );
      try {
        await page.goto(
          '/?' +
            new URLSearchParams({
              page: 'market',
              market_experiment_scope: surface === 'etf' ? 'fixture' : 'real',
              market_experiment_instrument: id,
            }),
          { waitUntil: 'domcontentloaded' },
        );
        await painted(chart);
        await expect(status).toContainText('所列封存区间完整');
        const quoteBefore = await quote.innerText(),
          localStart = setup.planned.length;
        await details.locator('summary').click();
        await expect(details).toHaveAttribute('open', '');
        await details.locator('summary').focus();
        await page.keyboard.press('Enter');
        await expect(details).not.toHaveAttribute('open', '');
        await page.keyboard.press('Enter');
        await expect(details).toHaveAttribute('open', '');
        stages.push({ phase: 'native-summary-keyboard-close-reopen-no-request' });
        const original =
          surface === 'etf' ? setup.value.etf.barResponse.coverage : setup.value.stock.coverage;
        await expect(details).toContainText(original.range.first_date);
        await expect(details).toContainText(original.range.last_date);
        await expect(details).toContainText(original.calendar.calendar_id);
        await scale.getByRole('button', { name: '价格指数', exact: true }).click();
        await tools.getByRole('button', { name: '放大日线图', exact: true }).click();
        const windowBefore = await windowValue(tools),
          plot = await chart.locator('.price-chart').elementHandle();
        await expect(status).toContainText('覆盖状态已过期，待重新核对');
        await painted(chart);
        expect(await windowValue(tools)).toEqual(windowBefore);
        expect(await quote.innerText()).toBe(quoteBefore);
        expect(setup.planned).toHaveLength(localStart);
        stages.push({ phase: 'monotonic-expiry-no-get-or-price-fallback', window: windowBefore });

        for (const [step, checked, text] of [
          ['later', '2026-10-21T12:00:00Z', '有更晚已完成交易日尚未收录'],
          ['unknown', '2027-01-01T12:00:00Z', '日历覆盖外日期未知'],
        ] as const) {
          setup.state.phase = 'coverage-' + step;
          setup.state.coverageStep = step;
          await clock(checked);
          const before = setup.planned.length;
          await recheck().click();
          await expect(status).toContainText(text);
          expect(setup.planned.slice(before)).toHaveLength(1);
          expect(setup.planned.at(-1)!.path).toBe(
            `/api/v1/instruments/${id}/${surface === 'etf' ? 'bars' : 'stock-daily'}`,
          );
          expect(await windowValue(tools)).toEqual(windowBefore);
          await expect(
            scale.getByRole('button', { name: '价格指数', exact: true }),
          ).toHaveAttribute('aria-pressed', 'true');
          expect(await quote.innerText()).toBe(quoteBefore);
          // New GET arrays legitimately redraw ECharts' owned canvas. The
          // React plot/window identity, selected scale and raw quote must stay.
          await painted(chart);
          expect(
            await chart.locator('.price-chart').evaluate((node, old) => node === old, plot),
          ).toBe(true);
          await expect(details).toHaveAttribute('open', '');
          const bounds = await coverage.evaluate((node) => {
            const width = document.documentElement.clientWidth;
            return {
              width,
              scroll: document.documentElement.scrollWidth,
              blocks: [...node.querySelectorAll('summary, button, code, time')].map((child) => {
                const r = child.getBoundingClientRect();
                return {
                  tag: child.tagName,
                  left: r.left,
                  right: r.right,
                  width: r.width,
                  height: r.height,
                };
              }),
            };
          });
          expect(bounds.scroll).toBeLessThanOrEqual(bounds.width + 1);
          for (const block of bounds.blocks) {
            expect(block.left).toBeGreaterThanOrEqual(-1);
            expect(block.right).toBeLessThanOrEqual(bounds.width + 1);
            if (block.tag === 'BUTTON')
              expect(block.height).toBeGreaterThanOrEqual(info.project.use.hasTouch ? 44 : 32);
          }
          if (step === 'later') {
            const dates = coverage.getByRole('list', {
              name: '本快照未收录的已完成交易日',
              exact: true,
            });
            await expect(dates.getByRole('listitem')).toHaveText(['2026-10-21']);
            await expect(coverage).toContainText('价格记录至');
            await expect(coverage).toContainText('本快照之后另有 1 个已完成交易日未收录');
            const dateBounds = await dates.locator('time').evaluate((node) => {
              const range = document.createRange();
              range.selectNodeContents(node);
              const text = range.getBoundingClientRect(),
                box = node.getBoundingClientRect();
              return {
                text: { left: text.left, right: text.right },
                box: { left: box.left, right: box.right },
                width: document.documentElement.clientWidth,
              };
            });
            expect(dateBounds.text.left).toBeGreaterThanOrEqual(dateBounds.box.left - 1);
            expect(dateBounds.text.right).toBeLessThanOrEqual(dateBounds.box.right + 1);
            expect(dateBounds.box.right).toBeLessThanOrEqual(dateBounds.width + 1);
            await dates.scrollIntoViewIfNeeded();
            screens.push(await screenshot(page, info, 'coverage-unrecorded-dates.png'));
            stages.push({
              phase: 'exact-original-calendar-date-visible-no-extra-request',
              dates: ['2026-10-21'],
              dateBounds,
            });
            await details.locator('summary').click();
            await status.evaluate((node) =>
              node.scrollIntoView({ block: 'end', behavior: 'instant' }),
            );
          } else {
            await coverage.evaluate((node) => {
              const top = node.getBoundingClientRect().top;
              const header = document.querySelector('.site-header')!.getBoundingClientRect();
              window.scrollBy({ top: top - header.bottom - 12, behavior: 'instant' });
            });
          }
          const statusBox = await status.boundingBox();
          expect(statusBox!.y).toBeGreaterThanOrEqual(0);
          expect(statusBox!.y + statusBox!.height).toBeLessThanOrEqual(
            page.viewportSize()!.height + 1,
          );
          screens.push(await screenshot(page, info, `coverage-${step}.png`));
          stages.push({
            phase: step,
            window: await windowValue(tools),
            bounds,
            screenshot_details_open: step === 'unknown',
            status_box: statusBox,
          });
          if (step === 'later') await details.locator('summary').click();
        }
        setup.state.phase = 'bad-coverage-anchor';
        setup.state.coverageStep = 'mismatch';
        await recheck().click();
        await expect(chart.locator('canvas')).toHaveCount(0);
        await expect(coverage.locator('dl')).toHaveCount(0);
        if (surface === 'etf') await expect(status).toContainText('覆盖状态未核对');
        else await expect(coverage).toHaveCount(0);
        stages.push({ phase: 'wrong-required-anchor-rejects-whole-chart-bundle' });
        completed = true;
      } finally {
        await Promise.all(setup.pending);
        if (!page.isClosed())
          await page.evaluate(() => (window as Witness).__indexViewRestoreCanvasProbe());
        try {
          expect(setup.rejected).toEqual([]);
          expect(setup.errors).toEqual([]);
          expect(
            setup.received.filter((item) => item.status === 200 && item.capture !== 'hashed'),
          ).toEqual([]);
          expect(
            setup.planned.map((item) => item.path + '|' + item.query + '|' + item.status).sort(),
          ).toEqual(
            setup.received.map((item) => item.path + '|' + item.query + '|' + item.status).sort(),
          );
          for (const suffix of ['/', '.js', '.css'])
            expect(
              setup.downloads.some((item) =>
                suffix === '/' ? item.path === '/' : item.path.endsWith(suffix),
              ),
            ).toBe(true);
        } catch (error) {
          guardError = error;
        }
        const proof = {
          contract: 'market-coverage-offline/v1',
          status:
            completed && !guardError && info.status === 'passed' && !info.errors.length
              ? 'passed'
              : 'failed',
          surface,
          project: info.project.name,
          viewport: page.viewportSize(),
          browser_version: browser.version(),
          fixture: 'closed-synthetic-DTOs-not-live-API-or-calendar-admission',
          clock: 'explicit-Date-only-boundary-jumps-native-performance-expiry',
          admission: setup.admitted,
          input_models_sha256: hash(JSON.stringify(setup.versions)),
          stages,
          screenshots: screens,
          planned: setup.planned,
          received: setup.received,
          assets: Object.fromEntries(setup.assets),
          downloads: setup.downloads,
          rejected: setup.rejected,
          errors: setup.errors,
        };
        const file = info.outputPath('market-coverage-proof.json');
        await writeFile(file, JSON.stringify(proof, null, 2) + '\n', { flag: 'wx' });
        await info.attach('market-coverage-proof.json', {
          path: file,
          contentType: 'application/json',
        });
      }
      if (guardError !== undefined) throw guardError;
    });

type TailWindowValue = WindowValue & { prices: number; missing: number };
async function tailWindowValue(tools: Locator): Promise<TailWindowValue> {
  const dates = await tools
      .locator('.chart-window-heading time')
      .evaluateAll((nodes) => nodes.map((node) => node.getAttribute('datetime'))),
    counts = (await tools.locator('.chart-window-heading small').innerText()).match(
      /^(\d+)\s*\/\s*(\d+)\s*个日期\s*·\s*(\d+)\s*条价格\s*·\s*(\d+)\s*个未收录$/,
    );
  expect(dates).toHaveLength(2);
  expect(counts).not.toBeNull();
  return {
    start: dates[0]!,
    end: dates[1]!,
    count: Number(counts![1]),
    total: Number(counts![2]),
    prices: Number(counts![3]),
    missing: Number(counts![4]),
  };
}

/** Public native pixels only; never asks ECharts for an option or private state. */
async function missingTailPixels(chart: Locator, firstMissing: number, count: number) {
  return chart.locator('.price-chart canvas').evaluate(
    (node, expected) => {
      const canvas = node as HTMLCanvasElement,
        rect = canvas.getBoundingClientRect(),
        ratioX = canvas.width / rect.width,
        ratioY = canvas.height / rect.height,
        grid = { left: 54, right: rect.width - 38, top: 24, bottom: rect.height - 36 },
        left = Math.ceil(grid.left * ratioX),
        top = Math.ceil(grid.top * ratioY),
        width = Math.floor(grid.right * ratioX) - left,
        height = Math.floor(grid.bottom * ratioY) - top,
        bytes = canvas.getContext('2d')!.getImageData(left, top, width, height).data;
      let gray = 0,
        blue = 0,
        ma5 = 0,
        ma20 = 0,
        firstGray = Infinity,
        lastGray = -Infinity;
      for (let index = 0; index < bytes.length; index += 4) {
        const r = bytes[index],
          g = bytes[index + 1],
          b = bytes[index + 2],
          a = bytes[index + 3];
        // rgba(112,128,151,.10) on the transparent native canvas, excluding
        // opaque grid lines, axes, labels, blue area fills and MA strokes.
        if (
          a >= 15 &&
          a <= 40 &&
          Math.abs(r - 112) <= 5 &&
          Math.abs(g - 128) <= 5 &&
          Math.abs(b - 151) <= 5
        ) {
          gray++;
          const x = (left + ((index / 4) % width)) / ratioX;
          firstGray = Math.min(firstGray, x);
          lastGray = Math.max(lastGray, x);
        }
        if (a > 100 && b > 150 && b > r + 60 && g < 180) blue++;
        if (a > 100 && Math.abs(r - 181) < 20 && Math.abs(g - 139) < 20 && Math.abs(b - 57) < 20)
          ma5++;
        if (a > 100 && Math.abs(r - 141) < 20 && Math.abs(g - 116) < 20 && Math.abs(b - 173) < 20)
          ma20++;
      }
      return {
        gray,
        blue,
        ma5,
        ma20,
        gray_left: Number.isFinite(firstGray) ? firstGray : null,
        gray_right: Number.isFinite(lastGray) ? lastGray : null,
        expected_left:
          grid.left +
          ((grid.right - grid.left) * Math.max(0, expected.firstMissing - 0.5)) /
            (expected.count - 1),
        grid,
        canvas: { width: rect.width, height: rect.height, ratioX, ratioY },
      };
    },
    { firstMissing, count },
  );
}

async function missingTailTooltip(page: Page, chart: Locator, date: string) {
  await chart
    .locator('canvas')
    .evaluate((node) => node.scrollIntoView({ block: 'center', behavior: 'instant' }));
  const box = (await chart.locator('canvas').boundingBox())!;
  // The chosen date is the last exact category, not a date inferred from a
  // tooltip. Native axis hover must work despite every series value being null.
  const point = { x: box.x + box.width - 38 - 0.1, y: box.y + 24 + (box.height - 60) / 2 };
  // A dedicated current-hover buffer leaves the original long-lived observer
  // intact for its existing axis assertions; old coordinates cannot pass here.
  await page.evaluate(() => {
    (window as Witness).__indexViewCanvasTextProbe = [];
  });
  await page.mouse.move(point.x, point.y);
  const tooltip = chart.locator('.price-chart > div').filter({ hasText: date });
  await expect(tooltip).toBeVisible();
  await expect(tooltip).toContainText('本快照未收录');
  await expect(tooltip).toContainText('价格与均线均未知，不表示停牌');
  await expect(tooltip).not.toContainText('收盘价：');
  await expect(tooltip).not.toContainText('价格指数：');
  await expect(tooltip).not.toContainText('0.00');
  const latestAxisLabel = () =>
    chart.locator('canvas').evaluate((canvas, expectedDate) => {
      const observed = (window as Witness).__indexViewCanvasTextProbe
        .filter((item) => item.canvas === canvas && item.text === expectedDate)
        .at(-1);
      return observed
        ? { text: observed.text, x: observed.x, y: observed.y, glyph: observed.glyph }
        : null;
    }, date);
  // Axis-pointer category movement has its own native animation. The first
  // repaint may still use the previous width; wait for the unchanged complete
  // geometry oracle, not merely for the first date label to be painted.
  await expect
    .poll(async () => {
      const label = await latestAxisLabel(),
        canvas = await chart.locator('canvas').boundingBox();
      if (!label?.glyph || !canvas) return false;
      const rect = label.glyph.rect,
        right = canvas.x + canvas.width - 38;
      return (
        label.text === date &&
        rect.width > 0 &&
        rect.height > 0 &&
        rect.left >= canvas.x &&
        rect.right <= canvas.x + canvas.width &&
        rect.top >= canvas.y &&
        rect.bottom <= canvas.y + canvas.height &&
        Math.abs((rect.left + rect.right) / 2 - right) <= 2
      );
    })
    .toBe(true);
  const axisLabel = (await latestAxisLabel())!;
  expect(axisLabel.text).toBe(date);
  expect(axisLabel.glyph).not.toBeNull();
  const glyph = axisLabel.glyph!,
    currentCanvas = (await chart.locator('canvas').boundingBox())!,
    gridRight = currentCanvas.x + currentCanvas.width - 38;
  expect(glyph.rect.width).toBeGreaterThan(0);
  expect(glyph.rect.height).toBeGreaterThan(0);
  expect(glyph.rect.left).toBeGreaterThanOrEqual(currentCanvas.x);
  expect(glyph.rect.right).toBeLessThanOrEqual(currentCanvas.x + currentCanvas.width);
  expect(glyph.rect.top).toBeGreaterThanOrEqual(currentCanvas.y);
  expect(glyph.rect.bottom).toBeLessThanOrEqual(currentCanvas.y + currentCanvas.height);
  expect(Math.abs((glyph.rect.left + glyph.rect.right) / 2 - gridRight)).toBeLessThanOrEqual(2);
  return {
    point,
    text: await tooltip.innerText(),
    geometry: await tooltipGeometry(tooltip, date),
    axis_pointer: {
      ...axisLabel,
      current_canvas: currentCanvas,
      grid_right: gridRight,
      observation: 'latest-native-fillText-glyph-after-current-hover-not-ECharts-private-state',
    },
  };
}

async function missingTailDomGeometry(chart: Locator) {
  const controls = chart.getByRole('group', { name: '图表日期范围', exact: true }),
    controlsGeometry = await geometry(chart, controls);
  expect(controlsGeometry.buttons).toHaveLength(2);
  expect(controlsGeometry.scroll_width).toBeLessThanOrEqual(controlsGeometry.client_width + 1);
  for (const button of controlsGeometry.buttons) {
    expect(button.width).toBeGreaterThanOrEqual(44);
    expect(button.height).toBeGreaterThanOrEqual(44);
    expect(button.hit).toEqual([true, true, true]);
    expect(button.left).toBeGreaterThanOrEqual(-1);
    expect(button.right).toBeLessThanOrEqual(controlsGeometry.client_width + 1);
    for (const text of button.text) {
      expect(text.left).toBeGreaterThanOrEqual(button.left - 1);
      expect(text.right).toBeLessThanOrEqual(button.right + 1);
    }
  }
  const text = await chart
    .locator('.chart-window-heading time, .chart-tail-note')
    .evaluateAll((nodes) =>
      nodes.map((node) => {
        const range = document.createRange();
        range.selectNodeContents(node);
        return {
          text: node.textContent,
          lines: [...range.getClientRects()].map((r) => ({ left: r.left, right: r.right })),
        };
      }),
    );
  expect(text.length).toBeGreaterThanOrEqual(3);
  for (const block of text)
    for (const line of block.lines) {
      expect(line.left).toBeGreaterThanOrEqual(-1);
      expect(line.right).toBeLessThanOrEqual(controlsGeometry.client_width + 1);
    }
  return { controls: controlsGeometry, text };
}

// Separate opt-in, output and proof contract. These are closed synthetic DTOs,
// not real calendar/source collection, a normal API listener or TTM permission.
if (process.env.LAICAI_CHART_MISSING_TAIL_E2E === '1')
  for (const surface of ['etf', 'stock'] as const)
    test(`missing-tail: ${surface} draws only explicit current null dates without changing prices`, async ({
      page,
      browser,
    }, info) => {
      const setup = await fixture(page, true),
        started = new Date().toISOString(),
        id = surface === 'etf' ? ETF : STOCK,
        chart = page.getByRole('region', {
          name: surface === 'etf' ? '日线走势' : '股票日线走势',
          exact: true,
        }),
        tools = chart.getByRole('group', { name: '日线图局部视图', exact: true }),
        scale = chart.getByRole('group', { name: '图表价格刻度', exact: true }),
        coverage = chart.getByRole('group', { name: '行情覆盖状态', exact: true }),
        quote = page.getByRole('region', {
          name: surface === 'etf' ? '当前品种' : '当前股票',
          exact: true,
        }),
        rows = plotRows(setup.value, surface, '3m'),
        single = ['2026-10-21'],
        multiple = ['2026-10-21', '2026-10-23', '2026-10-26'],
        stages: unknown[] = [],
        screens: Awaited<ReturnType<typeof screenshot>>[] = [];
      let completed = false,
        guardError: unknown;
      const select = (missing: boolean) =>
        tools
          .getByRole('button', {
            name: missing ? '含未收录日期' : '仅已有价格',
            exact: true,
          })
          .click();
      const toLastTwo = async () => {
        const zoom = tools.getByRole('button', { name: '放大日线图', exact: true });
        for (let count = 0; count < 12 && (await zoom.isEnabled()); count++) await zoom.click();
        await expect(zoom).toBeDisabled();
        expect((await tailWindowValue(tools)).count).toBe(2);
      };
      const recheck = async (dates: string[], shortExpiry = false) => {
        const details = coverage.locator('details');
        if ((await details.getAttribute('open')) === null) await details.locator('summary').click();
        setup.state.coverageStep = 'later';
        setup.state.tailDays = [...dates];
        setup.state.tailShortExpiry = shortExpiry;
        await page.evaluate(
          (checked) => {
            (window as Witness).__coverageClock = Date.parse(checked);
          },
          dates.at(-1)! + 'T12:00:00Z',
        );
        const before = setup.planned.length;
        await coverage
          .getByRole('button', {
            name: surface === 'etf' ? '重新核对覆盖状态' : '重新读取日线及覆盖状态',
            exact: true,
          })
          .click();
        await expect(coverage.getByRole('status')).toContainText('有更晚已完成交易日尚未收录');
        await expect(
          tools.getByRole('button', { name: '含未收录日期', exact: true }),
        ).toBeVisible();
        expect(setup.planned.slice(before)).toHaveLength(1);
        expect(setup.planned.at(-1)!.path).toBe(
          `/api/v1/instruments/${id}/${surface === 'etf' ? 'bars' : 'stock-daily'}`,
        );
        const list = coverage.getByRole('list', {
          name: '本快照未收录的已完成交易日',
          exact: true,
        });
        await expect(list.getByRole('listitem')).toHaveText(dates);
        await details.locator('summary').click();
        await expect(details).not.toHaveAttribute('open', '');
        return { before, after: setup.planned.length, dates: [...dates], shortExpiry };
      };
      const saveTooltip = async (name: string) => {
        // Unlike the ordinary screenshot helper, retain the native hover so
        // the collected screenshot actually contains the observed tooltip.
        const bytes = await page.screenshot({
          path: info.outputPath(name),
          animations: 'disabled',
        });
        const captured = { name, sha256: hash(bytes), size: bytes.length };
        screens.push(captured);
        return captured;
      };
      try {
        await page.goto(
          '/?' +
            new URLSearchParams({
              page: 'market',
              market_experiment_scope: surface === 'etf' ? 'fixture' : 'real',
              market_experiment_instrument: id,
            }),
          { waitUntil: 'domcontentloaded' },
        );
        await painted(chart);
        await full(
          tools,
          rows.map((row) => row.date),
        );
        await expect(tools.getByRole('button', { name: '含未收录日期', exact: true })).toHaveCount(
          0,
        );
        const quoteBefore = await quote.innerText(),
          localBefore = setup.planned.length;
        await tools.getByRole('button', { name: '放大日线图', exact: true }).click();
        const slider = tools.getByRole('slider', { name: '平移日线图日期区间', exact: true });
        await slider.focus();
        await slider.press('Home');
        const priceWindow = await windowValue(tools);
        await scale.getByRole('button', { name: '价格指数', exact: true }).click();
        await painted(chart);
        const originalBasis = await basis(chart, rows, surface);
        expect(setup.planned).toHaveLength(localBefore);

        setup.state.phase = 'single-missing-response';
        const singleRead = await recheck(single);
        expect(await windowValue(tools)).toEqual(priceWindow);
        const singleLocal = setup.planned.length;
        await select(true);
        await toLastTwo();
        await expect(chart.locator('.chart-tail-note')).toContainText(
          '未收录日期不是零价格，也不表示停牌',
        );
        const singleWindow = await tailWindowValue(tools);
        expect(singleWindow).toEqual({
          start: rows.at(-1)!.date,
          end: single[0],
          count: 2,
          total: rows.length + 1,
          prices: 1,
          missing: 1,
        });
        await expect
          .poll(async () => (await missingTailPixels(chart, 1, 2)).gray)
          .toBeGreaterThan(30);
        const singlePixels = await missingTailPixels(chart, 1, 2);
        expect(singlePixels.gray_left).toBeGreaterThanOrEqual(singlePixels.expected_left - 2);
        expect(singlePixels.gray_right).toBeGreaterThan(singlePixels.expected_left + 2);
        expect(singlePixels.gray_right).toBeLessThanOrEqual(singlePixels.grid.right + 1);
        const singleGeometry = await missingTailDomGeometry(chart),
          singleTooltip = await missingTailTooltip(page, chart, single[0]);
        await saveTooltip('missing-tail-single-tooltip.png');
        expect(setup.planned).toHaveLength(singleLocal);
        expect(await basis(chart, rows, surface)).toBe(originalBasis);
        expect(await quote.innerText()).toBe(quoteBefore);
        stages.push({
          phase: 'one-explicit-tail-day-nonzero-native-gray-area',
          read: singleRead,
          window: singleWindow,
          pixels: singlePixels,
          geometry: singleGeometry,
          tooltip: singleTooltip,
          extra_gets: setup.planned.length - singleLocal,
        });
        const originalViewport = page.viewportSize()!,
          resizedWidth = {
            desktop: 1280,
            tablet: 900,
            mobile: 360,
            'engineering-305': 320,
          }[info.project.name];
        expect(resizedWidth).toBeDefined();
        const mountedPlot = await chart.locator('.price-chart').elementHandle(),
          mountedCanvas = await chart.locator('.price-chart canvas').elementHandle();
        for (const [phase, width] of [
          ['resized', resizedWidth!],
          ['restored', originalViewport.width],
        ] as const) {
          setup.state.phase = 'single-tail-' + phase;
          await page.mouse.move(0, 0);
          await page.setViewportSize({ width, height: originalViewport.height });
          await expect
            .poll(async () => {
              const pixels = await missingTailPixels(chart, 1, 2);
              return (
                pixels.gray > 30 &&
                pixels.gray_left !== null &&
                pixels.gray_right !== null &&
                Math.abs(pixels.gray_left - pixels.expected_left) <= 2 &&
                Math.abs(pixels.gray_right - pixels.grid.right) <= 2
              );
            })
            .toBe(true);
          const resizedPixels = await missingTailPixels(chart, 1, 2);
          if (phase === 'resized')
            expect(resizedPixels.canvas.width).not.toBe(singlePixels.canvas.width);
          else expect(resizedPixels.canvas.width).toBeCloseTo(singlePixels.canvas.width, 3);
          expect(await tailWindowValue(tools)).toEqual(singleWindow);
          expect(await basis(chart, rows, surface)).toBe(originalBasis);
          expect(await quote.innerText()).toBe(quoteBefore);
          expect(
            await chart.locator('.price-chart').evaluate((node, old) => node === old, mountedPlot),
          ).toBe(true);
          expect(
            await chart
              .locator('.price-chart canvas')
              .evaluate((node, old) => node === old, mountedCanvas),
          ).toBe(true);
          const resizedGeometry = await missingTailDomGeometry(chart),
            resizedTooltip = await missingTailTooltip(page, chart, single[0]);
          await saveTooltip(`missing-tail-single-${phase}-tooltip.png`);
          expect(setup.planned).toHaveLength(singleLocal);
          stages.push({
            phase: 'single-tail-same-mount-' + phase,
            original_viewport: originalViewport,
            current_viewport: page.viewportSize(),
            window: await tailWindowValue(tools),
            pixels: resizedPixels,
            geometry: resizedGeometry,
            tooltip: resizedTooltip,
            same_plot_dom: true,
            same_canvas_dom: true,
            basis: originalBasis,
            quote_unchanged: true,
            extra_gets: setup.planned.length - singleLocal,
          });
        }
        await select(false);
        expect(await windowValue(tools)).toEqual(priceWindow);
        await painted(chart);
        expect(setup.planned).toHaveLength(singleLocal);

        setup.state.phase = 'multiple-missing-response';
        const multiRead = await recheck(multiple),
          multiLocal = setup.planned.length;
        expect(await windowValue(tools)).toEqual(priceWindow);
        await select(true);
        await tools.getByRole('button', { name: '复位日线图到本区间', exact: true }).click();
        await clearDrawText(page);
        await toLastTwo();
        const nullWindow = await tailWindowValue(tools);
        expect(nullWindow).toEqual({
          start: multiple[1],
          end: multiple[2],
          count: 2,
          total: rows.length + 3,
          prices: 0,
          missing: 2,
        });
        await expect(chart.locator('.price-chart')).toHaveAttribute('aria-label', /本段没有价格点/);
        await expect(chart.locator('.chart-tail-note')).toContainText(
          '本段没有价格点，纵轴仅沿用原区间价格刻度',
        );
        await expect
          .poll(async () => (await missingTailPixels(chart, 0, 2)).gray)
          .toBeGreaterThan(30);
        const nullPixels = await missingTailPixels(chart, 0, 2);
        expect({ blue: nullPixels.blue, ma5: nullPixels.ma5, ma20: nullPixels.ma20 }).toEqual({
          blue: 0,
          ma5: 0,
          ma20: 0,
        });
        const nullGeometry = await missingTailDomGeometry(chart),
          nullTooltip = await missingTailTooltip(page, chart, multiple[2]);
        await saveTooltip('missing-tail-null-window-tooltip.png');
        const axisText = await chart
          .locator('canvas')
          .evaluate((canvas) =>
            (window as Witness).__indexViewCanvasText
              .filter((item) => item.canvas === canvas)
              .map(({ text, x, y }) => ({ text, x, y })),
          );
        for (const date of multiple.slice(1))
          expect(axisText.some((item) => item.text === date.slice(5))).toBe(true);
        expect(setup.planned).toHaveLength(multiLocal);
        expect(await basis(chart, rows, surface)).toBe(originalBasis);
        expect(await quote.innerText()).toBe(quoteBefore);
        stages.push({
          phase: 'multiple-explicit-dates-null-only-window',
          read: multiRead,
          window: nullWindow,
          pixels: nullPixels,
          geometry: nullGeometry,
          tooltip: nullTooltip,
          actual_native_canvas_text: axisText,
          extra_gets: setup.planned.length - multiLocal,
        });
        await select(false);
        expect(await windowValue(tools)).toEqual(priceWindow);
        await painted(chart);
        expect(await basis(chart, rows, surface)).toBe(originalBasis);
        expect(await quote.innerText()).toBe(quoteBefore);
        screens.push(await screenshot(page, info, 'missing-tail-original-window-restored.png'));
        expect(setup.planned).toHaveLength(multiLocal);

        setup.state.phase = 'five-second-native-expiry-response';
        const beforeExpiry = await page.evaluate(() => ({
            native: performance.now(),
            date: Date.now(),
          })),
          expiryRead = await recheck(multiple, true),
          expiryLocal = setup.planned.length;
        await select(true);
        expect(await tailWindowValue(tools)).toEqual(nullWindow);
        await expect(coverage.getByRole('status')).toContainText('覆盖状态已过期，待重新核对');
        const afterExpiry = await page.evaluate(() => ({
          native: performance.now(),
          date: Date.now(),
        }));
        expect(afterExpiry.native - beforeExpiry.native).toBeGreaterThanOrEqual(4_900);
        expect(afterExpiry.date).toBe(beforeExpiry.date);
        await expect(tools.getByRole('button', { name: '含未收录日期', exact: true })).toHaveCount(
          0,
        );
        expect(await windowValue(tools)).toEqual(priceWindow);
        await painted(chart);
        expect(await basis(chart, rows, surface)).toBe(originalBasis);
        expect(await quote.innerText()).toBe(quoteBefore);
        expect(setup.planned).toHaveLength(expiryLocal);
        screens.push(await screenshot(page, info, 'missing-tail-expired-prices-preserved.png'));
        stages.push({
          phase: 'native-monotonic-expiry-withdraws-only-tail-drawing',
          read: expiryRead,
          clocks: { before: beforeExpiry, after: afterExpiry },
          price_window: priceWindow,
          basis: originalBasis,
          quote_unchanged: true,
          extra_gets: setup.planned.length - expiryLocal,
        });
        completed = true;
      } finally {
        await Promise.all(setup.pending);
        if (!page.isClosed()) {
          try {
            await page.evaluate(() => (window as Witness).__indexViewRestoreCanvasProbe());
          } catch {
            setup.errors.push('native-canvas-probe-cleanup');
          }
        }
        try {
          expect(setup.rejected).toEqual([]);
          expect(setup.errors).toEqual([]);
          expect(
            setup.received.filter((item) => item.status === 200 && item.capture !== 'hashed'),
          ).toEqual([]);
          expect(
            setup.planned.map((item) => item.path + '|' + item.query + '|' + item.status).sort(),
          ).toEqual(
            setup.received.map((item) => item.path + '|' + item.query + '|' + item.status).sort(),
          );
          for (const suffix of ['/', '.js', '.css'])
            expect(
              setup.downloads.some((item) =>
                suffix === '/' ? item.path === '/' : item.path.endsWith(suffix),
              ),
            ).toBe(true);
        } catch (error) {
          guardError = error;
        }
        const proof = {
          contract: 'chart-missing-tail-offline/v1',
          status:
            completed && !guardError && info.status === 'passed' && !info.errors.length
              ? 'passed'
              : 'failed',
          surface,
          project: info.project.name,
          viewport: page.viewportSize(),
          engineering_305_not_real_320: info.project.name === 'engineering-305',
          started_at: started,
          finished_at: new Date().toISOString(),
          browser_version: browser.version(),
          fixture: 'closed-synthetic-DTOs-not-live-API-calendar-source-or-financial-permission',
          clock: 'explicit-Date-only-jumps-and-real-five-second-native-monotonic-fixture-expiry',
          calendar_dates: {
            single,
            multiple,
            next_completion_mapping: {
              '2026-10-21': '2026-10-22',
              '2026-10-26': '2026-10-27',
            },
          },
          observation:
            'public-DOM-native-canvas-pixels-and-transparent-fillText-no-ECharts-private-state',
          admission: setup.admitted,
          input_models_sha256: hash(JSON.stringify(setup.versions)),
          stages,
          screenshots: screens,
          trusted_inputs: page.isClosed()
            ? null
            : await page.evaluate(() => (window as Witness).__indexViewInputs),
          planned: setup.planned,
          received: setup.received,
          assets: Object.fromEntries(setup.assets),
          downloads: setup.downloads,
          rejected: setup.rejected,
          errors: setup.errors,
          seal: {
            test_status_at_seal: info.status,
            test_errors_at_seal: info.errors.length,
            evidence_guard_failed: guardError !== undefined,
          },
        };
        const file = info.outputPath('chart-missing-tail-proof.json');
        await writeFile(file, JSON.stringify(proof, null, 2) + '\n', { flag: 'wx' });
        await info.attach('chart-missing-tail-proof.json', {
          path: file,
          contentType: 'application/json',
        });
      }
      if (guardError !== undefined) throw guardError;
    });
