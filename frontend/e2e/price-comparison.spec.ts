import { OFFLINE_ORIGIN as ORIGIN } from './offline-origin';
import { createHash } from 'node:crypto';
import { readFile, readdir, writeFile } from 'node:fs/promises';
import {
  expect,
  test,
  type Locator,
  type Page,
  type Request,
  type TestInfo,
} from '@playwright/test';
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
import { validateEtfCoverageContext } from '../src/market/market-coverage-api';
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
  process.env.LAICAI_PRICE_COMPARISON_E2E !== '1',
  'Explicit closed comparison opt-in required',
);
const DIST = new URL('../dist/', import.meta.url);
const CHECKED = '2026-10-20T12:00:00Z';
const ETF = 'XSHG:510300';
const STOCK = 'XSHG:600519';
const ranges = ['1m', '3m', '6m', '1y', 'all'] as const;
type Range = (typeof ranges)[number];
type Surface = 'etf' | 'stock';
const hash = (value: Buffer | string) => createHash('sha256').update(value).digest('hex');
const key = (path: string, params: Record<string, string> = {}) => {
  const query = new URLSearchParams(params);
  query.sort();
  return path + (query.size ? '?' + query : '');
};
function days() {
  const result: string[] = [];
  for (
    let day = Date.parse('2026-01-05T00:00:00Z');
    day <= Date.parse('2026-10-20T00:00:00Z');
    day += 86_400_000
  ) {
    const date = new Date(day);
    if (date.getUTCDay() !== 0 && date.getUTCDay() !== 6)
      result.push(date.toISOString().slice(0, 10));
  }
  return result;
}
function selected<T extends { date: string }>(rows: T[], range: Range) {
  if (range === 'all') return rows;
  const last = new Date(rows.at(-1)!.date + 'T00:00:00Z');
  const months = range === '1y' ? 12 : Number(range.slice(0, -1));
  const first = new Date(Date.UTC(last.getUTCFullYear(), last.getUTCMonth() - months, 1));
  first.setUTCDate(
    Math.min(
      last.getUTCDate(),
      new Date(Date.UTC(first.getUTCFullYear(), first.getUTCMonth() + 1, 0)).getUTCDate(),
    ),
  );
  return rows.filter((row) => row.date >= first.toISOString().slice(0, 10));
}
function models() {
  const etf = publishedFixture(ETF, hash('price-comparison-synthetic-etf-snapshot'));
  const dates = days();
  const bars = dates
    .filter((date) => date !== '2026-09-15')
    .map((date, index) => {
      const cents = 200 + index;
      return {
        ...etf.barResponse.items[0],
        id: hash(`price-comparison-etf-${date}`),
        trading_date: date,
        open: (cents / 100).toFixed(2),
        close: (cents / 100).toFixed(2),
        high: ((cents + 1) / 100).toFixed(2),
        low: ((cents - 1) / 100).toFixed(2),
        completed_at: `${date}T09:30:00Z`,
        received_at: `${date}T09:31:00Z`,
        raw_hash: hash(`price-comparison-etf-raw-${date}`),
        ma5: index < 4 ? null : ((cents - 2) / 100).toFixed(3),
        ma20: index < 19 ? null : ((cents - 9.5) / 100).toFixed(3),
      };
    });
  const last = bars.at(-1)!;
  etf.instrument.name = '合成沪深300 ETF（非真实行情）';
  etf.instrument.verification_status = 'verified';
  etf.instrument.capabilities.daily_bars = {
    status: 'available',
    reason_code: 'SYNTHETIC_CLOSED_DTO',
    reason: '合成浏览器合同，不证明真实采集或用途许可。',
  };
  etf.instrument.capabilities.profile = {
    status: 'disabled',
    reason_code: 'SYNTHETIC_CLOSED_DTO',
    reason: '合成合同不读取基金资料。',
  };
  Object.assign(etf.context, { quote_cutoff: last.received_at });
  const observation = {
    ...etf.observations[0],
    id: hash('price-comparison-observation'),
    decision_date: last.trading_date,
    observed_at: `${last.trading_date}T09:32:00Z`,
    ma5: last.ma5,
    ma20: last.ma20,
    snapshot_id: etf.context.snapshot_id,
    inputs: {
      calendar_id: 'synthetic-calendar-v1',
      cutoff: last.received_at,
      sample_count: bars.length,
      bars: bars.slice(-20),
    },
  };
  etf.observations = [observation];
  etf.context.strategy_result_id = observation.id;
  Object.assign(etf.overview, { data_mode: 'real', strategy: observation });
  etf.overview.quote = {
    ...last,
    previous_close: bars.at(-2)!.close,
    change: '0.01',
    change_ratio: String(0.01 / Number(bars.at(-2)!.close)),
    as_of: last.completed_at,
  };
  etf.overview.quality.reason = '明确合成的封闭浏览器响应，不是真实行情、研究或模拟许可。';
  Object.assign(etf.overview.provenance!, {
    calendar_covered_start: bars[0].trading_date,
    calendar_covered_end: last.trading_date,
    calendar_as_of: last.received_at,
  });
  Object.assign(etf.barResponse, { data_mode: 'real', items: bars, as_of: last.trading_date });
  etf.barResponse.coverage = etfCoverageFixture(etf.barResponse, etf.overview.provenance, CHECKED);
  etf.barResponse.session_projection = {
    contract: 'market-session-projection/v1',
    missing_completed_dates: [],
  };
  const stock = stockDailyFixture();
  stock.snapshot.id = hash('price-comparison-synthetic-stock-snapshot');
  stock.receipt.id = hash('price-comparison-synthetic-stock-receipt');
  stock.receipt.snapshot_id = stock.snapshot.id;
  const stockDates = dates.filter((date) => date !== '2026-09-16');
  stock.snapshot.fact.rows = stockDates.map((date, index) => {
    const close = 1330 - stockDates.length + 1 + index;
    return {
      date,
      open: String(close - 2),
      high: String(close + 1),
      low: String(close - 3),
      close: String(close),
      preclose: String(close - 1),
      volume: String(100000 + index),
      amount: String(close * (100000 + index)),
      trade_status: 'trading' as const,
      raw_hash: hash(`price-comparison-stock-${date}`),
    };
  });
  Object.assign(stock.snapshot.fact.range, {
    first_date: stockDates[0],
    last_date: stockDates.at(-1),
    count: stockDates.length,
  });
  stock.coverage = stockCoverageFixture(stock, CHECKED);
  stock.session_projection = {
    contract: 'market-session-projection/v1',
    missing_completed_dates: [],
  };
  const stockOverview = stockEmptyOverview();
  stockOverview.instrument.name = '贵州茅台（合成展示，非真实行情）';
  stockOverview.instrument.capabilities.daily_bars = {
    status: 'available',
    reason_code: 'STOCK_DAILY_DISPLAY_VERIFIED',
    reason: '合成日线展示合同，不授予研究、模拟或交易许可。',
  };
  const response = (range: Range) => ({
    ...etf.barResponse,
    items: selected(
      bars.map((bar) => ({ date: bar.trading_date, bar })),
      range,
    ).map((item) => item.bar),
  });
  return { etf, stock, stockOverview, profile: stockProfileFixture(), response };
}

// Independent date maps and arithmetic, not the production comparison helper.
function alignment(value: ReturnType<typeof models>, surface: Surface) {
  const etf = value.etf.barResponse.items.map((bar) => ({
    date: bar.trading_date,
    close: Number(bar.close),
  }));
  const stock = value.stock.snapshot.fact.rows.map((bar) => ({
    date: bar.date,
    close: Number(bar.close),
  }));
  const left = selected(surface === 'etf' ? etf : stock, '3m');
  const right = surface === 'etf' ? stock : etf;
  const leftMap = new Map(left.map((bar) => [bar.date, bar.close]));
  const rightMap = new Map(right.map((bar) => [bar.date, bar.close]));
  const common = left.map((bar) => bar.date).filter((date) => rightMap.has(date));
  const first = common[0],
    last = common.at(-1)!;
  const dates = [...new Set([...leftMap.keys(), ...rightMap.keys()])]
    .filter((date) => date >= first && date <= last)
    .sort();
  const basis = { date: first, left: leftMap.get(first)!, right: rightMap.get(first)! };
  return {
    basis,
    dates,
    common,
    left: dates.map((date) => (leftMap.has(date) ? (100 * leftMap.get(date)!) / basis.left : null)),
    right: dates.map((date) =>
      rightMap.has(date) ? (100 * rightMap.get(date)!) / basis.right : null,
    ),
    missingLeft: dates.filter((date) => !leftMap.has(date)),
    missingRight: dates.filter((date) => !rightMap.has(date)),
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
    expect((await getOverview(ETF)).data_mode).toBe('real');
    const counts: Record<string, number> = {};
    for (const range of ranges) {
      expected = `/api/v1/instruments/${encodeURIComponent(ETF)}/bars?${new URLSearchParams({ view_context: value.etf.context.id, interval: range })}`;
      body = value.response(range);
      const result = await getPublishedBars(ETF, 'real', value.etf.context.id, range);
      validateEtfCoverageContext(
        result.coverage,
        value.etf.context,
        'Asia/Shanghai',
        value.etf.overview.provenance,
      );
      counts[range] = result.items.length;
    }
    expected = `/api/v1/instruments/${encodeURIComponent(STOCK)}/stock-daily`;
    body = value.stock;
    expect((await getStockDaily(STOCK)).availability).toBe('ready');
    for (const surface of ['etf', 'stock'] as const) {
      const aligned = alignment(value, surface);
      expect(aligned.common.length).toBeGreaterThan(2);
      expect(aligned.missingLeft).toEqual([surface === 'etf' ? '2026-09-15' : '2026-09-16']);
      expect(aligned.missingRight).toEqual([surface === 'etf' ? '2026-09-16' : '2026-09-15']);
      expect(aligned.left[0]).toBe(100);
      expect(aligned.right[0]).toBe(100);
    }
    return {
      kind: 'production-getters-in-memory-no-network',
      etf_mode: 'real',
      etf_counts: counts,
      stock_rows: value.stock.snapshot.fact.rows.length,
      synthetic_not_live_source: true,
    };
  } finally {
    globalThis.fetch = original;
  }
}
if (process.env.LAICAI_PRICE_COMPARISON_VALIDATE_FIXTURES === '1') await admission(models());

async function fixture(page: Page, info: TestInfo, surface: Surface) {
  const value = models(),
    admitted = await admission(value);
  const state = { phase: 'initial', holdSecondary: false };
  const instruments = [value.etf.instrument, value.stockOverview.instrument];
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
      data_mode: 'real',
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
  const planned: {
    path: string;
    query: string;
    status: number;
    phase: string;
    body_sha256: string;
  }[] = [];
  const received: {
    path: string;
    query: string;
    status: number;
    headers: Record<string, string>;
    body_sha256: string | null;
    body_file: string | null;
    size: number | null;
    capture: string;
  }[] = [];
  const downloads: { path: string; size: number; sha256: string }[] = [];
  const rejected: string[] = [],
    errors: string[] = [],
    pending: Promise<void>[] = [];
  const expectedBodies = new Map<Request, string>();
  const expectedCancellation = new Set<Request>();
  const cancelled = new Set<Request>();
  const held: { request: Request; release: () => void }[] = [];
  page.on('pageerror', () => errors.push('pageerror'));
  page.on('requestfailed', (request) => {
    if (expectedCancellation.has(request)) cancelled.add(request);
    else errors.push('unexpected-request-failure');
  });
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
        headers: response.headers(),
        body_sha256: null as string | null,
        body_file: null as string | null,
        size: null as number | null,
        capture: 'pending',
      };
      received.push(item);
      const bodyName = `http-body-${String(received.length).padStart(4, '0')}.json`;
      pending.push(
        (async () => {
          let bodyRead = false;
          try {
            const bytes = await response.body();
            bodyRead = true;
            item.body_sha256 = hash(bytes);
            item.size = bytes.length;
            await writeFile(info.outputPath(bodyName), bytes, { flag: 'wx' });
            item.body_file = bodyName;
            expect(item.body_sha256).toBe(expectedBodies.get(response.request()));
            item.capture = 'actual_body_saved_and_hashed';
          } catch {
            item.capture = item.body_file
              ? 'actual_body_saved_verification_failed'
              : bodyRead
                ? 'actual_body_save_failed'
                : response.ok()
                  ? 'successful_body_read_failed'
                  : 'non_success_body_uncollected';
            if (response.ok() || bodyRead) errors.push('body:' + path);
          }
        })(),
      );
    }
  });
  await page.addInitScript((checked) => {
    const NativeDate = Date,
      fixed = NativeDate.parse(checked);
    Object.defineProperty(window, 'Date', {
      configurable: true,
      writable: true,
      value: new Proxy(NativeDate, {
        construct(target, args, newTarget) {
          return Reflect.construct(target, args.length ? args : [fixed], newTarget);
        },
        apply() {
          return new NativeDate(fixed).toString();
        },
        get(target, property, receiver) {
          return property === 'now' ? () => fixed : Reflect.get(target, property, receiver);
        },
      }),
    });
    localStorage.clear();
    sessionStorage.clear();
    sessionStorage.setItem('laicai.mode', '"real"');
  }, CHECKED);
  await page.routeWebSocket('**/*', (socket) => {
    rejected.push('WEBSOCKET');
    socket.close();
  });
  await page.route('**/*', async (route) => {
    const request = route.request(),
      url = new URL(request.url()),
      path = decodeURIComponent(url.pathname),
      params = Object.fromEntries(url.searchParams);
    const reject = async () => {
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
          const base = {
            page: 'market',
            market_experiment_scope: 'real',
            market_experiment_instrument: id,
          };
          return (
            key('/', params) === key('/', base) ||
            key('/', params) ===
              key('/', {
                ...base,
                market_observation_scope: 'real',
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
    const entry = apis.get(key(path, params));
    if (!entry) return reject();
    const bytes = JSON.stringify(entry.body);
    expectedBodies.set(request, hash(bytes));
    planned.push({
      path,
      query: url.search,
      status: entry.status,
      phase: state.phase,
      body_sha256: hash(bytes),
    });
    const secondaryPath =
      surface === 'etf'
        ? `/api/v1/instruments/${STOCK}/stock-daily`
        : `/api/v1/instruments/${ETF}/overview`;
    if (state.holdSecondary && path === secondaryPath) {
      state.holdSecondary = false;
      expectedCancellation.add(request);
      await new Promise<void>((release) => held.push({ request, release }));
    }
    try {
      await route.fulfill({
        status: entry.status,
        contentType: 'application/json',
        headers: { 'Cache-Control': 'no-store' },
        body: bytes,
      });
    } catch {
      if (!expectedCancellation.has(request)) errors.push('unexpected-fulfill-failure');
    }
  });
  return {
    value,
    admitted,
    state,
    assets,
    planned,
    received,
    downloads,
    rejected,
    errors,
    pending,
    held,
    cancelled,
  };
}

async function mainWindow(tools: Locator) {
  const dates = await tools
    .locator('.chart-window-heading time')
    .evaluateAll((nodes) => nodes.map((node) => node.getAttribute('datetime')));
  const counts = (await tools.locator('.chart-window-heading small').innerText()).match(
    /^(\d+)\s*\/\s*(\d+)\s*条$/,
  );
  expect(dates).toHaveLength(2);
  expect(counts).not.toBeNull();
  return { first: dates[0], last: dates[1], count: Number(counts![1]), total: Number(counts![2]) };
}
async function comparisonWindow(tools: Locator) {
  const dates = await tools
    .locator('time')
    .evaluateAll((nodes) => nodes.map((node) => node.getAttribute('datetime')));
  const counts = (await tools.locator(':scope > p > small').innerText()).match(
    /^(\d+)\s*\/\s*(\d+) 个实际记录日期/,
  );
  expect(dates).toHaveLength(2);
  expect(counts).not.toBeNull();
  return { first: dates[0], last: dates[1], count: Number(counts![1]), total: Number(counts![2]) };
}
async function painted(plot: Locator, comparison = false) {
  await expect(plot.locator('canvas')).toHaveCount(1);
  const pixels = () =>
    plot.locator('canvas').evaluate((node) => {
      const canvas = node as HTMLCanvasElement;
      const bytes = canvas.getContext('2d')!.getImageData(0, 0, canvas.width, canvas.height).data;
      let blue = 0,
        teal = 0;
      for (let index = 0; index < bytes.length; index += 4) {
        const red = bytes[index],
          green = bytes[index + 1],
          blueValue = bytes[index + 2],
          alpha = bytes[index + 3];
        if (alpha > 100 && blueValue > 150 && blueValue > red + 60 && green < 180) blue++;
        if (
          alpha > 100 &&
          red < 80 &&
          green > 90 &&
          green < 190 &&
          blueValue > 80 &&
          blueValue < 180 &&
          green > red + 35 &&
          blueValue > red + 35
        )
          teal++;
      }
      const rect = canvas.getBoundingClientRect();
      return { blue, teal, width: rect.width, height: rect.height };
    });
  await expect.poll(async () => (await pixels()).blue).toBeGreaterThan(20);
  if (comparison) await expect.poll(async () => (await pixels()).teal).toBeGreaterThan(20);
  return pixels();
}
async function belowHeader(locator: Locator) {
  await locator.evaluate((node) => {
    const header = document.querySelector('.site-header')!.getBoundingClientRect();
    scrollBy({ top: node.getBoundingClientRect().top - header.bottom - 16, behavior: 'instant' });
  });
}
async function controlsGeometry(panel: Locator) {
  const controls = panel.locator(
    '.pc-control, .pc-slider, .pc-heading select, .pc-read-status button, .pc-evidence > summary',
  );
  const rows = [];
  for (const control of await controls.all()) {
    await control.evaluate((node) => node.scrollIntoView({ block: 'center', behavior: 'instant' }));
    const row = await control.evaluate((node) => {
      const rect = node.getBoundingClientRect();
      const range = document.createRange();
      range.selectNodeContents(node);
      return {
        label: node.getAttribute('aria-label') ?? node.textContent,
        width: rect.width,
        height: rect.height,
        left: rect.left,
        right: rect.right,
        top: rect.top,
        client_width: document.documentElement.clientWidth,
        header_bottom: document.querySelector('.site-header')!.getBoundingClientRect().bottom,
        disabled: (node as HTMLButtonElement).disabled === true,
        hit: [0.2, 0.5, 0.8].map((ratio) => {
          const hit = document.elementFromPoint(
            rect.left + ratio * rect.width,
            rect.top + rect.height / 2,
          );
          return !!hit && (hit === node || node.contains(hit));
        }),
        // Native select options do not have rendered DOM text rectangles.
        text:
          node.tagName === 'SELECT'
            ? []
            : [...range.getClientRects()].map((text) => ({ left: text.left, right: text.right })),
      };
    });
    expect(row.width).toBeGreaterThanOrEqual(44);
    expect(row.height).toBeGreaterThanOrEqual(44);
    expect(row.left).toBeGreaterThanOrEqual(0);
    expect(row.right).toBeLessThanOrEqual(row.client_width + 1);
    expect(row.top).toBeGreaterThanOrEqual(row.header_bottom);
    if (!row.disabled) expect(row.hit).toEqual([true, true, true]);
    for (const text of row.text) {
      expect(text.left).toBeGreaterThanOrEqual(0);
      expect(text.right).toBeLessThanOrEqual(row.client_width + 1);
    }
    rows.push(row);
  }
  expect(rows.length).toBeGreaterThanOrEqual(6);
  return rows;
}
async function tooltipGeometry(tooltip: Locator, prices: string[]) {
  const geometry = await tooltip.evaluate((box, expected) => {
    const rect = (node: Element) => {
      const value = node.getBoundingClientRect();
      return {
        left: value.left,
        right: value.right,
        top: value.top,
        bottom: value.bottom,
        width: value.width,
        height: value.height,
      };
    };
    const text: ReturnType<typeof rect>[] = [];
    const priceRects = expected.map(() => [] as ReturnType<typeof rect>[]);
    const walker = document.createTreeWalker(box, NodeFilter.SHOW_TEXT);
    for (let node = walker.nextNode(); node; node = walker.nextNode()) {
      if (!node.textContent?.trim()) continue;
      const range = document.createRange();
      range.selectNodeContents(node);
      for (const value of range.getClientRects())
        text.push({
          left: value.left,
          right: value.right,
          top: value.top,
          bottom: value.bottom,
          width: value.width,
          height: value.height,
        });
      expected.forEach((price, index) => {
        const start = node.textContent!.indexOf(price);
        if (start < 0) return;
        range.setStart(node, start);
        range.setEnd(node, start + price.length);
        for (const value of range.getClientRects())
          priceRects[index].push({
            left: value.left,
            right: value.right,
            top: value.top,
            bottom: value.bottom,
            width: value.width,
            height: value.height,
          });
      });
    }
    return {
      tooltip: rect(box),
      chart: rect(box.closest('.pc-chart')!),
      text,
      price_rectangles: priceRects,
      actual_text: (box as HTMLElement).innerText,
      client_width: (box as HTMLElement).clientWidth,
      scroll_width: (box as HTMLElement).scrollWidth,
      client_height: (box as HTMLElement).clientHeight,
      scroll_height: (box as HTMLElement).scrollHeight,
      viewport: { width: document.documentElement.clientWidth, height: innerHeight },
      header_bottom: document.querySelector('.site-header')!.getBoundingClientRect().bottom,
    };
  }, prices);
  expect(geometry.tooltip.width).toBeGreaterThan(0);
  expect(geometry.tooltip.height).toBeGreaterThan(0);
  expect(geometry.scroll_width).toBeLessThanOrEqual(geometry.client_width + 1);
  expect(geometry.scroll_height).toBeLessThanOrEqual(geometry.client_height + 1);
  expect(geometry.tooltip.left).toBeGreaterThanOrEqual(Math.max(0, geometry.chart.left) - 1);
  expect(geometry.tooltip.right).toBeLessThanOrEqual(
    Math.min(geometry.viewport.width, geometry.chart.right) + 1,
  );
  expect(geometry.tooltip.top).toBeGreaterThanOrEqual(
    Math.max(geometry.header_bottom, geometry.chart.top) - 1,
  );
  expect(geometry.tooltip.bottom).toBeLessThanOrEqual(
    Math.min(geometry.viewport.height, geometry.chart.bottom) + 1,
  );
  for (const price of geometry.price_rectangles) expect(price.length).toBeGreaterThan(0);
  for (const row of [...geometry.text, ...geometry.price_rectangles.flat()]) {
    expect(row.left).toBeGreaterThanOrEqual(geometry.tooltip.left - 1);
    expect(row.right).toBeLessThanOrEqual(geometry.tooltip.right + 1);
    expect(row.top).toBeGreaterThanOrEqual(geometry.tooltip.top - 1);
    expect(row.bottom).toBeLessThanOrEqual(geometry.tooltip.bottom + 1);
  }
  return geometry;
}
async function screenshot(page: Page, info: TestInfo, name: string, fullPage = false) {
  await page.mouse.move(0, 0);
  const bytes = await page.screenshot({
    path: info.outputPath(name),
    fullPage,
    animations: 'disabled',
  });
  return { name, full_page: fullPage, size: bytes.length, sha256: hash(bytes) };
}

for (const surface of ['etf', 'stock'] as const)
  test(`${surface}: same-page independent comparison preserves original market reading`, async ({
    page,
    browser,
  }, info) => {
    const setup = await fixture(page, info, surface);
    const started = new Date().toISOString();
    const id = surface === 'etf' ? ETF : STOCK,
      secondary = surface === 'etf' ? STOCK : ETF;
    const expected = alignment(setup.value, surface);
    const primaryChart = page.getByRole('region', {
      name: surface === 'etf' ? '日线走势' : '股票日线走势',
      exact: true,
    });
    const primaryPlot = primaryChart.locator('.price-chart');
    const primaryTools = primaryChart.getByRole('group', { name: '日线图局部视图', exact: true });
    const panel = page.getByRole('region', { name: '跨品种价格比较', exact: true });
    const choice = panel.getByRole('combobox', { name: '对比品种', exact: true });
    const plot = panel.locator('.pc-chart');
    const tools = panel.getByRole('group', { name: '价格比较图局部视图', exact: true });
    const screens: Awaited<ReturnType<typeof screenshot>>[] = [];
    const stages: unknown[] = [];
    let completed = false,
      guardError: unknown;
    const primaryReadPath =
      surface === 'etf'
        ? `/api/v1/instruments/${ETF}/bars`
        : `/api/v1/instruments/${STOCK}/stock-daily`;
    const secondaryReadPath =
      surface === 'etf'
        ? `/api/v1/instruments/${STOCK}/stock-daily`
        : `/api/v1/instruments/${ETF}/bars`;
    const mainReads = () => setup.planned.filter((call) => call.path === primaryReadPath).length;
    try {
      await page.goto(
        '/?' +
          new URLSearchParams({
            page: 'market',
            market_experiment_scope: 'real',
            market_experiment_instrument: id,
          }),
        { waitUntil: 'domcontentloaded' },
      );
      await painted(primaryPlot);
      await expect(choice).toHaveValue('');
      await expect(plot).toHaveCount(0);
      expect(setup.planned.filter((call) => call.path === secondaryReadPath)).toEqual([]);
      const quote = page.locator(
        surface === 'etf' ? '.real-quote .primary-price' : '.stock-primary-price',
      );
      if (surface === 'stock')
        await expect(quote.getByText('1,330', { exact: true })).toBeVisible();
      const quoteText = await quote.innerText();
      const url = page.url();
      const mainCanvas = await primaryPlot.locator('canvas').elementHandle();
      const ma = surface === 'etf' ? await primaryChart.locator('.chart-footer').innerText() : null;
      if (surface === 'etf') {
        await expect(
          primaryChart.getByRole('checkbox', { name: '显示价格参考均线 MA5 / MA20' }),
        ).toBeChecked();
        expect(ma).toContain('MA5');
        expect(ma).toContain('MA20');
      }
      await primaryTools.getByRole('button', { name: '放大日线图', exact: true }).click();
      const originalWindow = await mainWindow(primaryTools);
      expect(originalWindow.count).toBeLessThan(originalWindow.total);
      const primaryReads = mainReads();
      const primaryHeight = (await primaryChart.boundingBox())!.height;
      stages.push({
        phase: 'disabled',
        secondary_price_gets: 0,
        main_window: originalWindow,
        quote: quoteText,
        url,
      });

      setup.state.phase = 'select-secondary';
      await choice.selectOption(secondary);
      const pixels = await painted(plot, true);
      if (surface === 'etf') {
        await expect(panel).toHaveClass(/pc-standalone/);
        expect(
          await primaryChart.evaluate((node) => node.querySelector('.pc-panel') === null),
        ).toBe(true);
        expect(
          Math.abs((await primaryChart.boundingBox())!.height - primaryHeight),
        ).toBeLessThanOrEqual(1);
      }
      expect(pixels.height).toBe(page.viewportSize()!.width > 639 ? 302 : 255);
      expect(
        setup.planned.filter((call) => call.path === secondaryReadPath).length,
      ).toBeGreaterThan(0);
      if (surface === 'stock')
        expect(
          setup.planned.some(
            (call) =>
              call.path === secondaryReadPath &&
              new URLSearchParams(call.query).get('interval') === 'all',
          ),
        ).toBe(true);
      await expect(panel.locator('.pc-range')).toContainText(expected.basis.date);
      await expect(panel.locator('.pc-range')).toContainText(
        `${expected.common.length} 个共同记录日`,
      );
      await expect(panel.locator('.pc-range')).toContainText('2 个单侧无记录日保留断点');
      await expect(panel.locator('.pc-basis')).toContainText(`起点=100`);
      await expect(panel.locator('.pc-basis')).toContainText(expected.basis.date);
      await expect(panel.locator('.pc-basis')).toContainText(String(expected.basis.left));
      await expect(panel.locator('.pc-basis')).toContainText(String(expected.basis.right));
      await expect(panel.locator('.pc-disclaimer')).toContainText('不是账户NAV或投资收益');
      expect(await mainWindow(primaryTools)).toEqual(originalWindow);
      expect(await quote.innerText()).toBe(quoteText);
      expect(mainReads()).toBe(primaryReads);
      expect(page.url()).toBe(url);
      expect(
        await primaryPlot
          .locator('canvas')
          .evaluate((node, original) => node === original, mainCanvas),
      ).toBe(true);
      await belowHeader(panel.locator('.pc-summary'));
      screens.push(await screenshot(page, info, 'normal.png'));
      stages.push({
        phase: 'enabled',
        pixels,
        basis: expected.basis,
        common_dates: expected.common,
        missing_left: expected.missingLeft,
        missing_right: expected.missingRight,
      });

      // Select a pixel-addressable actual endpoint before observing the tooltip.
      await plot.evaluate((node) => node.scrollIntoView({ block: 'center', behavior: 'instant' }));
      const box = (await plot.boundingBox())!;
      const lastDate = expected.dates.at(-1)!;
      const prices = [expected.left.at(-1)!, expected.right.at(-1)!].map((value) =>
        value!.toFixed(2),
      );
      await page.mouse.move(box.x + box.width - 38, box.y + box.height / 2);
      const tooltip = plot.locator(':scope > div').filter({ hasText: lastDate });
      await expect(tooltip).toHaveCount(1);
      await expect(tooltip).toBeVisible();
      await expect(tooltip).toContainText(
        surface === 'etf'
          ? setup.value.etf.instrument.name
          : setup.value.stockOverview.instrument.name,
      );
      await expect(tooltip).toContainText(
        surface === 'etf'
          ? setup.value.stockOverview.instrument.name
          : setup.value.etf.instrument.name,
      );
      for (const price of prices) await expect(tooltip).toContainText(price);
      const tooltipProof = await tooltipGeometry(tooltip, prices);
      stages.push({
        phase: 'endpoint-tooltip',
        expected_date: lastDate,
        expected_prices: prices,
        geometry: tooltipProof,
      });
      await page.mouse.move(0, 0);

      const localBaseline = setup.planned.length;
      setup.state.phase = 'local-comparison';
      await tools.getByRole('button', { name: '放大价格比较图', exact: true }).click();
      const slider = tools.getByRole('slider', { name: '平移价格比较图日期区间', exact: true });
      await slider.focus();
      await slider.press('Home');
      const zoomed = await comparisonWindow(tools);
      expect(zoomed.count).toBeLessThan(zoomed.total);
      expect(zoomed.total).toBe(expected.dates.length);
      expect(zoomed.first).toBe(expected.dates[0]);
      expect(zoomed.last).toBe(expected.dates[zoomed.count - 1]);
      await expect(panel.locator('.pc-basis')).toContainText(expected.basis.date);
      const geometry = await controlsGeometry(panel);
      expect(await mainWindow(primaryTools)).toEqual(originalWindow);
      expect(await quote.innerText()).toBe(quoteText);
      if (surface === 'etf')
        expect(await primaryChart.locator('.chart-footer').innerText()).toBe(ma);
      expect(setup.planned).toHaveLength(localBaseline);
      expect(page.url()).toBe(url);
      await tools.getByRole('button', { name: '复位价格比较图到本区间', exact: true }).click();
      const reset = await comparisonWindow(tools);
      expect(reset.count).toBe(expected.dates.length);
      expect(reset.first).toBe(expected.dates[0]);
      expect(reset.last).toBe(expected.dates.at(-1));
      stages.push({
        phase: 'local',
        zoomed,
        reset,
        controls: geometry,
        extra_gets: setup.planned.length - localBaseline,
      });

      const evidence = panel.locator('.pc-evidence');
      await evidence.locator(':scope > summary').click();
      await expect(evidence).toHaveAttribute('open', '');
      await expect(evidence).toContainText('两侧快照与读取时点独立');
      await expect(evidence).toContainText(setup.value.etf.context.snapshot_id);
      await expect(evidence).toContainText(setup.value.stock.receipt.id);
      const expanded = await evidence.evaluate((node) => {
        const width = document.documentElement.clientWidth;
        const walker = document.createTreeWalker(node, NodeFilter.SHOW_TEXT);
        const text: { left: number; right: number }[] = [];
        for (let child = walker.nextNode(); child; child = walker.nextNode()) {
          if (!child.textContent?.trim()) continue;
          const range = document.createRange();
          range.selectNodeContents(child);
          for (const rect of range.getClientRects())
            text.push({ left: rect.left, right: rect.right });
        }
        const innerScroll = [node, ...node.querySelectorAll('*')].filter(
          (element) =>
            /auto|scroll/.test(getComputedStyle(element).overflowY) &&
            element.scrollHeight > element.clientHeight + 1,
        ).length;
        return {
          client_width: width,
          scroll_width: document.documentElement.scrollWidth,
          text,
          inner_scroll_containers: innerScroll,
        };
      });
      expect(expanded.scroll_width).toBeLessThanOrEqual(expanded.client_width + 1);
      expect(expanded.inner_scroll_containers).toBe(0);
      for (const rect of expanded.text) {
        expect(rect.left).toBeGreaterThanOrEqual(0);
        expect(rect.right).toBeLessThanOrEqual(expanded.client_width + 1);
      }
      expect(setup.planned).toHaveLength(localBaseline);
      await belowHeader(evidence);
      screens.push(await screenshot(page, info, 'expanded.png', true));
      stages.push({ phase: 'same-page-evidence', geometry: expanded });

      setup.state.phase = 'close-own-reader';
      setup.state.holdSecondary = true;
      const beforeClose = setup.planned.length;
      await panel.getByRole('button', { name: '重新读取对比品种', exact: true }).click();
      await expect.poll(() => setup.held.length).toBe(1);
      await choice.selectOption('');
      await expect(plot).toHaveCount(0);
      setup.held[0].release();
      await expect.poll(() => setup.cancelled.has(setup.held[0].request)).toBe(true);
      expect(setup.planned.slice(beforeClose)).toHaveLength(1);
      expect(mainReads()).toBe(primaryReads);
      expect(await mainWindow(primaryTools)).toEqual(originalWindow);
      expect(await quote.innerText()).toBe(quoteText);
      expect(
        await primaryPlot
          .locator('canvas')
          .evaluate((node, original) => node === original, mainCanvas),
      ).toBe(true);
      await primaryTools.getByRole('button', { name: '复位日线图到本区间', exact: true }).click();
      expect((await mainWindow(primaryTools)).count).toBe(originalWindow.total);
      await painted(primaryPlot);
      expect(page.url()).toBe(url);
      stages.push({
        phase: 'closed',
        secondary_inflight_cancelled: true,
        primary_canvas_same: true,
        primary_price_gets_unchanged: true,
        primary_window_before_reset: originalWindow,
      });
      completed = true;
    } finally {
      for (const held of setup.held) held.release();
      for (let offset = 0; offset < setup.pending.length; ) {
        const batch = setup.pending.slice(offset);
        offset = setup.pending.length;
        await Promise.all(batch);
      }
      try {
        expect(setup.rejected).toEqual([]);
        expect(setup.errors).toEqual([]);
        expect(
          setup.received.filter(
            (item) => item.status === 200 && item.capture !== 'actual_body_saved_and_hashed',
          ),
        ).toEqual([]);
        expect(setup.downloads.some((item) => item.path === '/')).toBe(true);
        expect(setup.downloads.some((item) => item.path.endsWith('.js'))).toBe(true);
        expect(setup.downloads.some((item) => item.path.endsWith('.css'))).toBe(true);
      } catch (error) {
        guardError = error;
      }
      const sealed =
        completed && !guardError && info.status === 'passed' && info.errors.length === 0;
      const proof = {
        contract: 'price-comparison-offline/v1',
        status: sealed ? 'passed' : 'failed',
        project: info.project.name,
        surface,
        fixture: 'explicit-synthetic-closed-real-scope-DTOs-not-live-API-source-or-permission',
        browser_clock: 'Date-Proxy-only-native-timers-performance-and-controls',
        started_at: started,
        finished_at: new Date().toISOString(),
        browser_version: browser.version(),
        viewport: page.viewportSize(),
        engineering_305_not_real_320: info.project.name === 'engineering-305',
        admission: setup.admitted,
        input_models_sha256: hash(JSON.stringify(setup.value)),
        independent_alignment: expected,
        stages,
        planned: setup.planned,
        received: setup.received,
        assets: Object.fromEntries(setup.assets),
        downloads: setup.downloads,
        screenshots: screens,
        rejected: setup.rejected,
        errors: setup.errors,
        seal: {
          status: sealed ? 'passed' : 'failed',
          test_status_at_seal: info.status,
          test_errors_at_seal: info.errors.length,
          evidence_guard_failed: guardError !== undefined,
        },
      };
      await writeFile(
        info.outputPath('price-comparison-inputs.json'),
        JSON.stringify(setup.value, null, 2) + '\n',
        { flag: 'wx' },
      );
      const path = info.outputPath('price-comparison-proof.json');
      await writeFile(path, JSON.stringify(proof, null, 2) + '\n', { flag: 'wx' });
      await info.attach('price-comparison-proof.json', { path, contentType: 'application/json' });
    }
    if (guardError !== undefined) throw guardError;
  });
