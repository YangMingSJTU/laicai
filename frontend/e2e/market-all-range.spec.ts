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
  process.env.LAICAI_MARKET_ALL_RANGE_E2E !== '1',
  'Explicit closed all-range opt-in required',
);
const DIST = new URL('../dist/', import.meta.url),
  CHECKED = '2026-10-20T12:00:00Z',
  ETF = 'TEST:ALL_RANGE_ETF',
  STOCK = 'XSHG:600519';
const hash = (value: Buffer | string) => createHash('sha256').update(value).digest('hex');
const ranges = ['1m', '3m', '6m', '1y', 'all'] as const;
type Range = (typeof ranges)[number];
type WindowValue = { start: string; end: string; count: number; total: number };
type Input = { type: string; trusted: boolean };
type Witness = typeof window & { __allRangeDocument: string; __allRangeInputs: Input[] };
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
function models() {
  const etf = publishedFixture(ETF, hash('all-range-etf-snapshot')),
    etfDays = days('2025-01-01').slice(-320),
    bars = etfDays.map((date, index) => {
      const cents = 200 + index;
      return {
        ...etf.barResponse.items[0],
        id: hash(`all-range-bar-${index}`),
        trading_date: date,
        open: (cents / 100).toFixed(2),
        close: (cents / 100).toFixed(2),
        high: ((cents + 1) / 100).toFixed(2),
        low: ((cents - 1) / 100).toFixed(2),
        completed_at: `${date}T07:00:00Z`,
        received_at: `${date}T07:30:00Z`,
        raw_hash: hash(`all-range-raw-${index}`),
        ma5: index < 4 ? null : ((cents - 2) / 100).toFixed(3),
        ma20: index < 19 ? null : ((cents - 9.5) / 100).toFixed(3),
      };
    });
  const last = bars.at(-1)!;
  Object.assign(etf.context, { quote_cutoff: last.received_at });
  const observation = {
    ...etf.observations[0],
    id: hash('all-range-observation'),
    decision_date: last.trading_date,
    observed_at: `${last.trading_date}T08:00:00Z`,
    ma5: last.ma5,
    ma20: last.ma20,
    snapshot_id: etf.context.snapshot_id,
    input_hash: hash('all-range-inputs'),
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
  stock.snapshot.id = hash('all-range-stock-snapshot');
  stock.receipt.id = hash('all-range-stock-receipt');
  stock.receipt.snapshot_id = stock.snapshot.id;
  stock.snapshot.fact.rows = stockDays.map((date, index) => {
    const close = 1330 - stockDays.length + 1 + index;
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
      raw_hash: hash(`all-range-stock-row-${index}`),
    };
  });
  Object.assign(stock.snapshot.fact.rows.at(-1)!, {
    open: '1322',
    high: '1331',
    low: '1318',
    preclose: '1320',
    volume: '3972894',
    amount: '5200000000.12',
  });
  Object.assign(stock.snapshot.fact.range, {
    first_date: stockDays[0],
    last_date: stockDays.at(-1),
    count: stockDays.length,
  });
  // Coverage describes the full synthetic snapshot, not each sliced response.
  etf.barResponse.coverage = etfCoverageFixture(etf.barResponse, etf.overview.provenance, CHECKED);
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
if (process.env.LAICAI_MARKET_ALL_RANGE_VALIDATE_FIXTURES === '1') await admission(models());

async function fixture(page: Page) {
  const value = models(),
    admitted = await admission(value),
    state = { phase: 'initial' },
    instruments = [value.etf.instrument, value.stockOverview.instrument];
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
            expect(item.body_sha256).toBe(
              hash(JSON.stringify(apis.get(key(path, Object.fromEntries(url.searchParams)))!.body)),
            );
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
      fixed = NativeDate.parse(checked);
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
        get(t, property, receiver) {
          return property === 'now' ? () => fixed : Reflect.get(t, property, receiver);
        },
      }),
    });
    if (sessionStorage.getItem('laicai.all-range-fixture') !== '1') {
      localStorage.clear();
      sessionStorage.clear();
      sessionStorage.setItem('laicai.mode', '"real"');
      sessionStorage.setItem('laicai.all-range-fixture', '1');
    }
    const evidence: Input[] = [],
      witness = window as Witness;
    witness.__allRangeDocument = crypto.randomUUID();
    witness.__allRangeInputs = evidence;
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
    const entry = apis.get(key(path, params));
    if (!entry) return reject();
    const bytes = JSON.stringify(entry.body);
    planned.push({
      path,
      query: url.search,
      status: entry.status,
      phase: state.phase,
      body_sha256: hash(bytes),
    });
    await route.fulfill({
      status: entry.status,
      contentType: 'application/json',
      headers: { 'Cache-Control': 'no-store' },
      body: bytes,
    });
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
  await expect.poll(() => windowValue(tools)).toEqual(expected);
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
function validGeometry(
  value: Awaited<ReturnType<typeof geometry>>,
  surface: string,
  width: number,
  parent = true,
) {
  expect(value.scroll_width).toBeLessThanOrEqual(value.client_width + 1);
  expect(value.canvas.height).toBeCloseTo(surface === 'stock' || width > 639 ? 302 : 255, 3);
  expect(value.buttons.filter((button) => button.parent_range !== null)).toHaveLength(
    parent ? 5 : 0,
  );
  expect(value.buttons).toHaveLength(parent ? 5 : 6);
  if (!parent)
    expect(value.buttons.map((button) => button.label).sort()).toEqual(
      [
        '放大日线图',
        '缩小日线图',
        '复位日线图到本区间',
        '平移日线图日期区间',
        '原始价格',
        '价格指数',
      ].sort(),
    );
  for (const button of value.buttons) {
    expect(button.width).toBeGreaterThanOrEqual(44);
    expect(button.height).toBeGreaterThanOrEqual(44);
    expect(button.left).toBeGreaterThanOrEqual(0);
    expect(button.right).toBeLessThanOrEqual(value.client_width + 1);
    expect(button.top).toBeGreaterThanOrEqual(value.header_bottom);
    if (!button.disabled) expect(button.hit).toEqual([true, true, true]);
    for (const text of button.text) {
      expect(text.left).toBeGreaterThanOrEqual(0);
      expect(text.right).toBeLessThanOrEqual(value.client_width + 1);
    }
  }
}
async function screenshot(page: Page, info: TestInfo, name: string) {
  await page.mouse.move(0, 0);
  const bytes = await page.screenshot({ path: info.outputPath(name), animations: 'disabled' });
  return { name, sha256: hash(bytes), size: bytes.length };
}

for (const surface of ['etf', 'stock'] as const)
  test(`${surface}: all is the complete adopted snapshot, not one year or a new source read`, async ({
    page,
    context,
    browser,
  }, info) => {
    const setup = await fixture(page),
      started = new Date().toISOString(),
      id = surface === 'etf' ? ETF : STOCK,
      other = surface === 'etf' ? STOCK : ETF,
      chart = page.getByRole('region', {
        name: surface === 'etf' ? '日线走势' : '股票日线走势',
        exact: true,
      }),
      parent = chart.getByRole('group', {
        name: surface === 'etf' ? '行情区间' : '股票日线区间',
        exact: true,
      }),
      tools = chart.getByRole('group', { name: '日线图局部视图', exact: true }),
      allDates = setup.value.dates[surface].map((bar) => bar.date),
      expected = (range: Range) =>
        selected(setup.value.dates[surface], range).map((bar) => bar.date),
      stages: unknown[] = [],
      screens: Awaited<ReturnType<typeof screenshot>>[] = [];
    let completed = false,
      guardError: unknown;
    const barsReads = () => setup.planned.filter((call) => call.path.endsWith('/bars'));
    const dailyReads = () => setup.planned.filter((call) => call.path.endsWith('/stock-daily'));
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
      await expect(parent.locator('[data-range="3m"]')).toHaveAttribute('aria-pressed', 'true');
      const initial = await full(tools, expected('3m')),
        quote = page.getByRole('region', {
          name: surface === 'etf' ? '当前品种' : '当前股票',
          exact: true,
        });
      if (surface === 'stock') {
        await expect(quote).toContainText('20.34');
        await expect(quote.getByText('1,330', { exact: true })).toBeVisible();
      }
      const quoteText = await quote.innerText(),
        source =
          surface === 'etf'
            ? page.locator('#real-sources')
            : chart.locator('details.stock-daily-evidence');
      if (surface === 'etf')
        await source.getByRole('button', { name: '展开来源', exact: true }).click();
      else await source.locator(':scope > summary').click();
      const sourceText = await source.innerText(),
        baselineDaily = dailyReads().length;
      const initialGeometry = await geometry(chart, parent);
      validGeometry(initialGeometry, surface, page.viewportSize()!.width);
      screens.push(await screenshot(page, info, 'default-three-months.png'));
      const choose = async (range: Range) => {
        setup.state.phase = 'range-' + range;
        const before = setup.planned.length;
        await parent.locator(`[data-range="${range}"]`).click();
        await expect(parent.locator(`[data-range="${range}"]`)).toHaveAttribute(
          'aria-pressed',
          'true',
        );
        const result = await full(tools, expected(range));
        await painted(chart);
        expect(await quote.innerText()).toBe(quoteText);
        expect(await source.innerText()).toBe(sourceText);
        if (surface === 'stock') {
          expect(dailyReads()).toHaveLength(baselineDaily);
          expect(setup.planned).toHaveLength(before);
        } else
          expect(
            barsReads().some((call) => new URLSearchParams(call.query).get('interval') === range),
          ).toBe(true);
        stages.push({
          phase: 'range',
          range,
          window: result,
          stock_daily_reads: dailyReads().length,
          etf_bar_reads: barsReads().length,
          business_get_delta: setup.planned.length - before,
        });
        return result;
      };
      const year = await choose('1y'),
        yearBaseline = setup.planned.length;
      await tools.getByRole('button', { name: '放大日线图', exact: true }).click();
      const yearZoom = await windowValue(tools);
      expect(yearZoom.count).toBeLessThan(year.total);
      expect(setup.planned).toHaveLength(yearBaseline);
      stages.push({
        phase: 'year-before-all',
        window: yearZoom,
        local_extra_gets: setup.planned.length - yearBaseline,
      });
      const all = await choose('all');
      expect(year.total).toBeGreaterThan(initial.total);
      if (surface === 'etf') expect(all.total).toBeGreaterThan(year.total);
      else expect(all).toEqual(year);
      const coverage = chart.locator('.chart-range-coverage');
      await expect(coverage).toContainText(allDates[0]);
      await expect(coverage).toContainText(allDates.at(-1)!);
      await expect(coverage).toContainText(String(allDates.length));
      expect(
        await coverage
          .locator('time')
          .evaluateAll((nodes) => nodes.map((node) => node.getAttribute('datetime'))),
      ).toEqual([allDates[0], allDates.at(-1)]);
      await expect(coverage).toContainText('当前已核验快照');
      await expect(coverage).toContainText('不代表上市以来全历史');
      if (surface === 'etf') {
        await expect(chart.locator('.chart-footer')).toContainText('MA5');
        await expect(chart.locator('.chart-footer')).toContainText('MA20');
        const summary = page.getByRole('complementary', { name: '当前策略观察', exact: true });
        await expect(summary.locator('.strategy-comparison strong')).toHaveText(['5.170', '5.095']);
      }
      const localBefore = setup.planned.length;
      await tools.getByRole('button', { name: '放大日线图', exact: true }).click();
      const slider = tools.getByRole('slider', { name: '平移日线图日期区间', exact: true });
      await slider.focus();
      await slider.press('End');
      await slider.press('ArrowLeft');
      let zoomed = await windowValue(tools);
      expect(zoomed.count).toBeLessThan(allDates.length);
      expect(zoomed.total).toBe(allDates.length);
      expect(Number(await slider.inputValue())).toBe(Number(await slider.getAttribute('max')) - 1);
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
        zoomed = await windowValue(tools);
        const inputs = await page.evaluate(() => (window as Witness).__allRangeInputs);
        expect(inputs.some((entry) => entry.type === 'touchstart' && entry.trusted)).toBe(true);
        expect(inputs.some((entry) => entry.type === 'touchmove' && entry.trusted)).toBe(true);
      }
      const offset = Number(await slider.inputValue());
      expect(zoomed.start).toBe(allDates[offset]);
      expect(zoomed.end).toBe(allDates[offset + zoomed.count - 1]);
      const canvas = chart.locator('canvas');
      await canvas.evaluate((node) =>
        node.scrollIntoView({ block: 'center', behavior: 'instant' }),
      );
      const wheelBefore = await page.evaluate(() => scrollY),
        box = (await canvas.boundingBox())!;
      await page.mouse.move(box.x + box.width / 2, box.y + box.height / 2);
      await page.mouse.wheel(0, wheelBefore > 180 ? -160 : 160);
      await expect
        .poll(() => page.evaluate((old) => Math.abs(scrollY - old), wheelBefore))
        .toBeGreaterThan(20);
      const wheelAfter = await page.evaluate(() => scrollY);
      expect(await windowValue(tools)).toEqual(zoomed);
      expect(
        (await page.evaluate(() => (window as Witness).__allRangeInputs)).some(
          (entry) => entry.type === 'wheel' && entry.trusted,
        ),
      ).toBe(true);
      await tools.getByRole('button', { name: '复位日线图到本区间', exact: true }).focus();
      await tools.getByRole('button', { name: '复位日线图到本区间', exact: true }).press('Enter');
      await full(tools, allDates);
      expect(setup.planned).toHaveLength(localBefore);
      expect(await quote.innerText()).toBe(quoteText);
      expect(await source.innerText()).toBe(sourceText);
      stages.push({
        phase: 'local-all',
        zoomed,
        wheel_before: wheelBefore,
        wheel_after: wheelAfter,
        extra_gets: setup.planned.length - localBefore,
        trusted_inputs: await page.evaluate(() => (window as Witness).__allRangeInputs),
      });
      await tools.getByRole('button', { name: '放大日线图', exact: true }).click();
      expect((await windowValue(tools)).count).toBeLessThan(all.total);
      await choose('3m');
      await expect(coverage).toHaveCount(0);
      await choose('all');
      await tools.getByRole('button', { name: '放大日线图', exact: true }).click();
      const beforeActivity = await windowValue(tools),
        handle = await tools.elementHandle();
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
      await expect(parent.locator('[data-range="all"]')).toHaveAttribute('aria-pressed', 'true');
      expect(await tools.evaluate((node, original) => node === original, handle)).toBe(true);
      expect(await windowValue(tools)).toEqual(beforeActivity);
      stages.push({
        phase: 'activity',
        same_tools_dom: true,
        before: beforeActivity,
        after: await windowValue(tools),
      });
      const directory = page.getByRole('region', { name: '品种目录与自选', exact: true });
      const select = async (next: string) => {
        const expand = directory.getByRole('button', { name: '展开品种与自选', exact: true });
        if (await expand.isVisible()) await expand.click();
        await directory
          .getByRole('button', {
            name: next === ETF ? `查看 工程验收 ETF ${ETF} ${ETF}` : `查看 贵州茅台 ${STOCK}`,
            exact: true,
          })
          .click();
      };
      setup.state.phase = 'other-identity';
      await select(other);
      await expect(chart).toHaveCount(0);
      await painted(
        page.getByRole('region', {
          name: surface === 'etf' ? '股票日线走势' : '日线走势',
          exact: true,
        }),
      );
      setup.state.phase = 'remount';
      await select(id);
      await painted(chart);
      await expect(parent.locator('[data-range="all"]')).toHaveAttribute('aria-pressed', 'true');
      await full(tools, allDates);
      stages.push({
        phase: 'true-remount',
        preferred_range: 'all',
        window: await windowValue(tools),
      });
      await tools.getByRole('button', { name: '放大日线图', exact: true }).click();
      const oldDocument = await page.evaluate(() => (window as Witness).__allRangeDocument);
      setup.state.phase = 'reload';
      await page.reload({ waitUntil: 'domcontentloaded' });
      await painted(chart);
      const newDocument = await page.evaluate(() => ({
        nonce: (window as Witness).__allRangeDocument,
        type: (performance.getEntriesByType('navigation')[0] as PerformanceNavigationTiming).type,
      }));
      expect(newDocument.nonce).not.toBe(oldDocument);
      expect(newDocument.type).toBe('reload');
      await expect(parent.locator('[data-range="all"]')).toHaveAttribute('aria-pressed', 'true');
      await full(tools, allDates);
      await expect(coverage).toContainText('不代表上市以来全历史');
      const reloadBars = barsReads().filter((call) => call.phase === 'reload');
      if (surface === 'etf') {
        expect(reloadBars.length).toBeGreaterThan(0);
        expect(
          reloadBars.every((call) => new URLSearchParams(call.query).get('interval') === 'all'),
        ).toBe(true);
      }
      const localFinalBefore = setup.planned.length;
      await tools.getByRole('button', { name: '放大日线图', exact: true }).click();
      const finalWindow = await windowValue(tools);
      expect(finalWindow.count).toBeLessThan(finalWindow.total);
      await painted(chart);
      const allGeometry = await geometry(chart, parent);
      validGeometry(allGeometry, surface, page.viewportSize()!.width);
      const localGeometry = await geometry(chart, tools);
      validGeometry(localGeometry, surface, page.viewportSize()!.width, false);
      expect(setup.planned).toHaveLength(localFinalBefore);
      screens.push(await screenshot(page, info, 'all-snapshot-local-window.png'));
      stages.push({
        phase: 'reload',
        old_document: oldDocument,
        new_document: newDocument,
        preferred_range: 'all',
        reset_window: all,
        final_zoom: finalWindow,
        final_local_extra_gets: setup.planned.length - localFinalBefore,
        parent_geometry: allGeometry,
        local_geometry: localGeometry,
      });
      stages.unshift({ phase: 'default', window: initial, geometry: initialGeometry });
      completed = true;
    } finally {
      await Promise.all(setup.pending);
      try {
        expect(setup.rejected).toEqual([]);
        expect(setup.errors).toEqual([]);
        expect(
          setup.received.filter((item) => item.status === 200 && item.capture !== 'hashed'),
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
        contract: 'market-all-range-offline/v1',
        status: sealed ? 'passed' : 'failed',
        project: info.project.name,
        surface,
        fixture: 'closed-synthetic-DTOs-not-live-API-source-or-permission',
        started_at: started,
        finished_at: new Date().toISOString(),
        browser_version: browser.version(),
        viewport: page.viewportSize(),
        engineering_305_not_real_320: info.project.name === 'engineering-305',
        touch_context: !!info.project.use.hasTouch,
        browser_clock: 'Date-Proxy-only-native-timers-performance-scroll-and-touch',
        admission: setup.admitted,
        input_models_sha256: hash(JSON.stringify(setup.value)),
        stages,
        planned: setup.planned,
        received: setup.received,
        assets: Object.fromEntries(setup.assets),
        downloads: setup.downloads,
        screenshots: screens,
        trusted_inputs: await page.evaluate(() => (window as Witness).__allRangeInputs),
        rejected: setup.rejected,
        errors: setup.errors,
        seal: {
          status: sealed ? 'passed' : 'failed',
          test_status_at_seal: info.status,
          test_errors_at_seal: info.errors.length,
          evidence_guard_failed: guardError !== undefined,
        },
      };
      const file = info.outputPath('market-all-range-proof.json');
      await writeFile(file, JSON.stringify(proof, null, 2) + '\n', { flag: 'wx' });
      await info.attach('market-all-range-proof.json', {
        path: file,
        contentType: 'application/json',
      });
    }
    if (guardError !== undefined) throw guardError;
  });
