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
import { getStockDaily } from '../src/market/stock-daily-api';
import { stockDailyFixture } from '../src/market/stock-daily.test-support';
import { stockCoverageFixture } from '../src/market/market-coverage.test-support';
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
  process.env.LAICAI_STOCK_CHART_TRADE_STATUS_E2E !== '1',
  'Explicit closed trade-status opt-in required',
);
const DIST = new URL('../dist/', import.meta.url);
const CHECKED = '2026-10-20T12:00:00Z';
const STOCK = 'XSHG:600519';
const OTHER = 'TEST:TRADE_STATUS_OTHER';
const SUSPENDED = ['2026-05-04', '2026-08-05', '2026-09-18'];
const hash = (value: Buffer | string) => createHash('sha256').update(value).digest('hex');
type Input = { type: string; trusted: boolean };
type Witness = typeof window & { __tradeStatusInputs: Input[] };
const key = (path: string, params: Record<string, string> = {}) => {
  const query = new URLSearchParams(params);
  query.sort();
  return path + (query.size ? '?' + query : '');
};

function models() {
  const stock = stockDailyFixture(),
    days: string[] = [];
  for (
    let time = Date.parse('2026-01-05T00:00:00Z');
    time <= Date.parse('2026-10-20T00:00:00Z');
    time += 86_400_000
  ) {
    const day = new Date(time);
    if (![0, 6].includes(day.getUTCDay())) days.push(day.toISOString().slice(0, 10));
  }
  stock.snapshot.id = hash('trade-status-synthetic-snapshot');
  stock.receipt.id = hash('trade-status-synthetic-receipt');
  stock.receipt.snapshot_id = stock.snapshot.id;
  stock.snapshot.fact.rows = days.map((date, index) => {
    const preclose = 1330 - days.length + index;
    const close = SUSPENDED.includes(date) ? preclose : preclose + 1;
    return {
      date,
      open: String(SUSPENDED.includes(date) ? close : close - 2),
      high: String(SUSPENDED.includes(date) ? close : close + 1),
      low: String(SUSPENDED.includes(date) ? close : close - 3),
      close: String(close),
      preclose: String(preclose),
      volume: SUSPENDED.includes(date) ? '0' : String(100000 + index),
      amount: SUSPENDED.includes(date) ? '0' : String(close * (100000 + index)),
      trade_status: SUSPENDED.includes(date) ? ('suspended' as const) : ('trading' as const),
      raw_hash: hash('trade-status-raw-' + date),
    };
  });
  Object.assign(stock.snapshot.fact.rows.at(-1)!, {
    open: '1322',
    high: '1331',
    low: '1318',
    close: '1330',
    preclose: '1320',
    volume: '3972894',
    amount: '5200000000.12',
  });
  Object.assign(stock.snapshot.fact.range, {
    first_date: days[0],
    last_date: days.at(-1),
    count: days.length,
  });
  stock.coverage = stockCoverageFixture(stock, CHECKED);
  const overview = stockEmptyOverview();
  overview.instrument.capabilities.daily_bars = {
    status: 'available',
    reason_code: 'STOCK_DAILY_DISPLAY_VERIFIED',
    reason: '闭合合成股票日线，不证明真实采集、研究或交易许可。',
  };
  const other = publishedFixture(OTHER, hash('trade-status-other-snapshot'));
  other.instrument.capabilities.profile = {
    status: 'disabled',
    reason_code: 'FIXTURE_ONLY',
    reason: '身份切换合成ETF，不读取基金资料。',
  };
  return { stock, overview, other, profile: stockProfileFixture() };
}

async function admission(value: ReturnType<typeof models>) {
  const original = globalThis.fetch;
  let expected = '',
    body: unknown;
  globalThis.fetch = async (input) => {
    expect(String(input)).toBe(expected);
    return new Response(JSON.stringify(body), {
      headers: { 'Content-Type': 'application/json', 'Cache-Control': 'no-store' },
    });
  };
  try {
    expected = `/api/v1/instruments/${encodeURIComponent(STOCK)}/stock-daily`;
    body = value.stock;
    expect(await getStockDaily(STOCK)).toEqual(value.stock);
    const rows = value.stock.snapshot.fact.rows;
    expect(rows).toHaveLength(207);
    expect(rows.filter((row) => row.trade_status === 'suspended').map((row) => row.date)).toEqual(
      SUSPENDED,
    );
    expect(rows.at(-1)!.trade_status).toBe('trading');
    for (const row of rows.filter((row) => row.trade_status === 'suspended')) {
      expect([row.open, row.high, row.low, row.close]).toEqual(Array(4).fill(row.preclose));
      expect([row.volume, row.amount]).toEqual(['0', '0']);
      expect(Number(row.close)).toBeGreaterThan(0);
    }
    expected = `/api/v1/instruments/${encodeURIComponent(OTHER)}/overview`;
    body = value.other.overview;
    expect((await getOverview(OTHER)).data_mode).toBe('fixture');
    expected = `/api/v1/instruments/${encodeURIComponent(OTHER)}/bars?${new URLSearchParams({ view_context: value.other.context.id, interval: '3m' })}`;
    body = value.other.barResponse;
    expect((await getPublishedBars(OTHER, 'fixture', value.other.context.id, '3m')).items).toEqual(
      value.other.barResponse.items,
    );
    return {
      kind: 'production-getters-in-memory-no-network',
      rows: rows.length,
      suspended_dates: SUSPENDED,
      latest: rows.at(-1),
    };
  } finally {
    globalThis.fetch = original;
  }
}
if (process.env.LAICAI_STOCK_CHART_TRADE_STATUS_VALIDATE_FIXTURES === '1')
  await admission(models());

async function fixture(page: Page) {
  const value = models(),
    admitted = await admission(value),
    state = { phase: 'initial', withdrawn: false };
  const instruments = [value.overview.instrument, value.other.instrument];
  const apis = new Map<string, { body: unknown; status: number }>();
  const add = (path: string, body: unknown, params: Record<string, string> = {}, status = 200) =>
    apis.set(key(path, params), { body, status });
  add('/api/v1/instruments', { items: instruments, catalog_source: 'configured_candidate' });
  add('/api/v1/market-categories', categoryFixture(instruments.map((item) => item.id)));
  add('/api/v1/watchlist', {
    items: instruments.map((instrument) => ({ instrument, added_at: '2026-10-19T12:00:00Z' })),
    total: 2,
  });
  add(`/api/v1/instruments/${STOCK}/overview`, value.overview);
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
  add(`/api/v1/instruments/${OTHER}/overview`, value.other.overview);
  add(`/api/v1/instruments/${OTHER}/bars`, value.other.barResponse, {
    view_context: value.other.context.id,
    interval: '3m',
  });
  add(
    `/api/v1/instruments/${OTHER}/observations`,
    {
      instrument_id: OTHER,
      data_mode: 'fixture',
      items: value.other.observations,
      next_cursor: null,
      as_of: value.other.context.quote_cutoff,
      view_context: value.other.context,
    },
    { view_context: value.other.context.id, limit: '3' },
  );
  add(
    `/api/v1/instruments/${OTHER}/distributions`,
    { ...TEST_SECTION, instrument_id: OTHER },
    { limit: '20' },
  );
  add('/api/v1/research/collection-status', TEST_COLLECTION_STATUS);
  add('/api/v1/research/runs', { items: [] }, { instrument_id: OTHER, limit: '20' });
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
  const assets = new Map([['/', hash(await readFile(new URL('index.html', DIST)))]]);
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
    capture: string;
  }[] = [];
  const downloads: { path: string; size: number; sha256: string }[] = [];
  const rejected: string[] = [],
    errors: string[] = [],
    pending: Promise<void>[] = [];
  page.on('pageerror', () => errors.push('pageerror'));
  page.on('response', (response) => {
    const url = new URL(response.url()),
      path = decodeURIComponent(url.pathname);
    if (url.origin !== ORIGIN) return;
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
        construct(target, args, nt) {
          return Reflect.construct(target, args.length ? args : [fixed], nt);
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
    (window as Witness).__tradeStatusInputs = [];
    for (const type of ['wheel', 'input', 'touchstart', 'touchmove'])
      window.addEventListener(
        type,
        (event) => {
          if (
            event.target instanceof Element &&
            event.target.closest('.price-chart,.chart-window,.chart-suspensions')
          )
            (window as Witness).__tradeStatusInputs.push({ type, trusted: event.isTrusted });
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
        ![STOCK, OTHER].some((id) => {
          const scope = id === STOCK ? 'real' : 'fixture';
          const base = {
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
      return route.continue();
    }
    let entry = apis.get(key(path, params));
    if (!entry) return reject();
    if (state.withdrawn && path === `/api/v1/instruments/${STOCK}/stock-daily`)
      entry = { status: 403, body: { detail: { code: 'CAPABILITY_DISABLED' } } };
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

async function windowValue(tools: Locator) {
  const dates = await tools
    .locator('.chart-window-heading time')
    .evaluateAll((nodes) => nodes.map((node) => node.getAttribute('datetime')));
  const count = (await tools.locator('.chart-window-heading small').innerText()).match(
    /^(\d+)\s*\/\s*(\d+)\s*条$/,
  );
  expect(dates).toHaveLength(2);
  expect(count).not.toBeNull();
  return { start: dates[0]!, end: dates[1]!, count: Number(count![1]), total: Number(count![2]) };
}
async function painted(chart: Locator) {
  await expect(chart.locator('.price-chart canvas')).toHaveCount(1);
  await expect
    .poll(() =>
      chart.locator('canvas').evaluate((node) => {
        const c = node as HTMLCanvasElement,
          data = c.getContext('2d')!.getImageData(0, 0, c.width, c.height).data;
        let blue = 0;
        for (let i = 0; i < data.length; i += 4)
          if (
            data[i + 3] > 100 &&
            data[i + 2] > 150 &&
            data[i + 2] > data[i] + 60 &&
            data[i + 1] < 180
          )
            blue++;
        return blue;
      }),
    )
    .toBeGreaterThan(30);
}
async function statusSlice(
  chart: Locator,
  rows: ReturnType<typeof models>['stock']['snapshot']['fact']['rows'],
  touch = false,
) {
  const view = await windowValue(chart.getByRole('group', { name: '日线图局部视图', exact: true }));
  const visible = rows.filter((row) => row.date >= view.start && row.date <= view.end);
  expect(visible).toHaveLength(view.count);
  const dates = visible.filter((row) => row.trade_status === 'suspended').map((row) => row.date);
  const group = chart.getByRole('group', { name: '图中来源停牌状态', exact: true });
  await expect(group).toContainText(`本段来源标记停牌 ${dates.length} 条`);
  if (dates.length) {
    const details = group.locator('details'),
      summary = details.locator(':scope > summary');
    if (!(await details.evaluate((node) => (node as HTMLDetailsElement).open))) {
      if (touch) await summary.tap();
      else {
        await summary.focus();
        await summary.press('Enter');
      }
    }
    await expect(details).toHaveAttribute('open', '');
    expect(
      await details
        .locator('time')
        .evaluateAll((nodes) => nodes.map((node) => node.getAttribute('datetime'))),
    ).toEqual(dates);
    await expect(details).toContainText('非成交价格更新');
  } else await expect(group.locator('details')).toHaveCount(0);
  return { window: view, suspended_dates: dates };
}

async function marker(
  chart: Locator,
  rows: ReturnType<typeof models>['stock']['snapshot']['fact']['rows'],
  date: string,
) {
  await chart
    .locator('canvas')
    .evaluate((node) => node.scrollIntoView({ block: 'center', behavior: 'instant' }));
  const view = await windowValue(chart.getByRole('group', { name: '日线图局部视图', exact: true }));
  const selected = rows.filter((row) => row.date >= view.start && row.date <= view.end);
  const index = selected.findIndex((row) => row.date === date);
  expect(index).toBeGreaterThanOrEqual(0);
  const prices = selected.map((row) => Number(row.close)),
    low = Math.min(...prices),
    high = Math.max(...prices),
    padding = (high - low) * 0.22;
  const paddedMin = Math.floor((low - padding) * 10) / 10;
  const min = low >= 0 ? Math.max(0, paddedMin) : paddedMin,
    max = Math.ceil((high + padding) * 10) / 10;
  const box = (await chart.locator('canvas').boundingBox())!;
  const x = 54 + ((box.width - 54 - 38) * index) / (selected.length - 1);
  const y = 24 + ((box.height - 24 - 36) * (max - Number(selected[index].close))) / (max - min);
  const pixels = await chart.locator('canvas').evaluate(
    (node, point) => {
      const canvas = node as HTMLCanvasElement,
        rect = canvas.getBoundingClientRect(),
        scaleX = canvas.width / rect.width,
        scaleY = canvas.height / rect.height;
      const data = canvas
        .getContext('2d')!
        .getImageData(
          Math.round((point.x - 7) * scaleX),
          Math.round((point.y - 7) * scaleY),
          Math.ceil(14 * scaleX),
          Math.ceil(14 * scaleY),
        ).data;
      let gold = 0;
      for (let i = 0; i < data.length; i += 4)
        if (
          data[i + 3] > 100 &&
          data[i] > 110 &&
          data[i + 1] > 65 &&
          data[i] > data[i + 2] + 45 &&
          data[i + 1] > data[i + 2] + 25
        )
          gold++;
      return {
        gold,
        canvas_width: rect.width,
        canvas_height: rect.height,
        pixel_width: canvas.width,
        pixel_height: canvas.height,
      };
    },
    { x, y },
  );
  expect(pixels.canvas_height).toBeCloseTo(302, 3);
  expect(pixels.gold).toBeGreaterThan(5);
  return { date, close: selected[index].close, x: box.x + x, y: box.y + y, ...pixels };
}
async function geometry(group: Locator) {
  await group.evaluate((node) => node.scrollIntoView({ block: 'center', behavior: 'instant' }));
  const value = await group.evaluate((node) => ({
    client_width: document.documentElement.clientWidth,
    scroll_width: document.documentElement.scrollWidth,
    header_bottom: document.querySelector('.site-header')!.getBoundingClientRect().bottom,
    controls: [...node.querySelectorAll('button,input[type="range"],summary')]
      .filter((control) => control.getBoundingClientRect().height > 0)
      .map((control) => {
        const r = control.getBoundingClientRect(),
          text = document.createRange();
        text.selectNodeContents(control);
        return {
          label: control.getAttribute('aria-label') ?? control.textContent,
          left: r.left,
          right: r.right,
          top: r.top,
          bottom: r.bottom,
          width: r.width,
          height: r.height,
          disabled: (control as HTMLButtonElement).disabled === true,
          hit: [0.2, 0.5, 0.8].map((ratio) => {
            const hit = document.elementFromPoint(r.left + r.width * ratio, r.top + r.height / 2);
            return !!hit && (control === hit || control.contains(hit));
          }),
          text: [...text.getClientRects()].map((t) => ({ left: t.left, right: t.right })),
        };
      }),
  }));
  expect(value.scroll_width).toBeLessThanOrEqual(value.client_width + 1);
  for (const c of value.controls) {
    expect(c.width).toBeGreaterThanOrEqual(44);
    expect(c.height).toBeGreaterThanOrEqual(44);
    expect(c.left).toBeGreaterThanOrEqual(0);
    expect(c.right).toBeLessThanOrEqual(value.client_width + 1);
    expect(c.top).toBeGreaterThanOrEqual(value.header_bottom);
    if (!c.disabled) expect(c.hit).toEqual([true, true, true]);
    for (const t of c.text) {
      expect(t.left).toBeGreaterThanOrEqual(0);
      expect(t.right).toBeLessThanOrEqual(value.client_width + 1);
    }
  }
  return value;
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
async function screenshot(page: Page, info: TestInfo, name: string) {
  const bytes = await page.screenshot({ path: info.outputPath(name), animations: 'disabled' });
  return { name, sha256: hash(bytes), size: bytes.length };
}

test('source suspended days stay bound to the visible stock window without replacing prices', async ({
  page,
  browser,
}, info) => {
  const setup = await fixture(page),
    started = new Date().toISOString(),
    rows = setup.value.stock.snapshot.fact.rows;
  const chart = page.getByRole('region', { name: '股票日线走势', exact: true });
  const tools = chart.getByRole('group', { name: '日线图局部视图', exact: true });
  const parent = chart.getByRole('group', { name: '股票日线区间', exact: true });
  const quote = page.getByRole('region', { name: '当前股票', exact: true });
  const stages: unknown[] = [],
    screens: Awaited<ReturnType<typeof screenshot>>[] = [];
  let completed = false,
    guardError: unknown;
  const dailyReads = () => setup.planned.filter((item) => item.path.endsWith('/stock-daily'));
  try {
    await page.goto(
      '/?' +
        new URLSearchParams({
          page: 'market',
          market_experiment_scope: 'real',
          market_experiment_instrument: STOCK,
        }),
      { waitUntil: 'domcontentloaded' },
    );
    await painted(chart);
    await expect(quote.getByText('1,330', { exact: true })).toBeVisible();
    await expect(quote).toContainText('20.34');
    await expect(chart.locator('.stock-daily-tools')).toContainText('已完成盘后记录');
    const initial = await statusSlice(chart, rows, !!info.project.use.hasTouch);
    expect(initial.window.total).toBe(67);
    expect(initial.suspended_dates).toEqual(SUSPENDED.slice(1));
    const controlGeometry = await geometry(parent);
    const initialMarker = await marker(chart, rows, '2026-09-18');
    await page.mouse.move(initialMarker.x, initialMarker.y);
    const tooltip = chart.locator('.price-chart').getByText(/来源标记停牌，非成交价格更新/);
    await expect(tooltip).toBeVisible();
    await expect(tooltip).toContainText(
      Number(rows.find((row) => row.date === '2026-09-18')!.close).toFixed(2),
    );
    const hoverGeometry = await tooltipGeometry(
      tooltip,
      Number(rows.find((row) => row.date === '2026-09-18')!.close).toFixed(2),
    );
    screens.push(await screenshot(page, info, 'source-suspension-marker-hover.png'));
    await page.mouse.move(0, 0);
    stages.push({
      phase: 'default-3m-middle-suspension-latest-trading',
      ...initial,
      marker: initialMarker,
      tooltip_geometry: hoverGeometry,
      parent_geometry: controlGeometry,
    });
    const quoteText = await quote.innerText(),
      baseline = setup.planned.length;
    await parent.locator('[data-range="all"]').click();
    await expect.poll(async () => (await windowValue(tools)).count).toBe(207);
    const all = await statusSlice(chart, rows);
    expect(all.suspended_dates).toEqual(SUSPENDED);
    await tools.getByRole('button', { name: '放大日线图', exact: true }).click();
    const slider = tools.getByRole('slider', { name: '平移日线图日期区间', exact: true });
    await slider.focus();
    await slider.press('Home');
    const early = await statusSlice(chart, rows);
    expect(early.suspended_dates).toEqual([SUSPENDED[0]]);
    expect(early.window.count).toBeLessThan(207);
    await slider.press('End');
    const late = await statusSlice(chart, rows);
    expect(late.suspended_dates).toEqual(SUSPENDED);
    const localGeometry = await geometry(tools);
    await chart
      .locator('canvas')
      .evaluate((node) => node.scrollIntoView({ block: 'center', behavior: 'instant' }));
    const beforeWheel = await page.evaluate(() => scrollY),
      box = (await chart.locator('canvas').boundingBox())!;
    await page.mouse.move(box.x + box.width / 2, box.y + box.height / 2);
    await page.mouse.wheel(0, beforeWheel > 180 ? -160 : 160);
    await expect
      .poll(() => page.evaluate((before) => Math.abs(scrollY - before), beforeWheel))
      .toBeGreaterThan(20);
    const afterWheel = await page.evaluate(() => scrollY);
    expect(await windowValue(tools)).toEqual(late.window);
    const localInputs = await page.evaluate(() => (window as Witness).__tradeStatusInputs);
    expect(localInputs.some((event) => event.type === 'wheel' && event.trusted)).toBe(true);
    expect(localInputs.some((event) => event.type === 'input' && event.trusted)).toBe(true);
    if (info.project.use.hasTouch)
      expect(localInputs.some((event) => event.type === 'touchstart' && event.trusted)).toBe(true);
    const amount = chart
      .locator('.stock-daily-metrics > div')
      .filter({ has: page.getByText('成交额', { exact: true }) });
    await expect(amount).toContainText('5,200,000,000.12');
    const amountGeometry = await amount.locator('dd').evaluate((node) => {
      const text = [...node.childNodes].find((child) => child.nodeType === Node.TEXT_NODE)!;
      const range = document.createRange();
      range.selectNodeContents(text);
      return [...range.getClientRects()].map((r) => ({
        left: r.left,
        right: r.right,
        top: r.top,
        bottom: r.bottom,
      }));
    });
    expect(amountGeometry).toHaveLength(1);
    expect(await quote.innerText()).toBe(quoteText);
    expect(setup.planned).toHaveLength(baseline);
    stages.push({
      phase: 'all-local-pan-and-normal-wheel',
      all,
      early,
      late,
      local_geometry: localGeometry,
      amount_geometry: amountGeometry,
      before_wheel: beforeWheel,
      after_wheel: afterWheel,
      extra_GETs: setup.planned.length - baseline,
      trusted_inputs: localInputs,
    });
    await tools.getByRole('button', { name: '复位日线图到本区间', exact: true }).focus();
    await tools.getByRole('button', { name: '复位日线图到本区间', exact: true }).press('Enter');
    expect((await statusSlice(chart, rows)).window.count).toBe(207);
    await tools.getByRole('button', { name: '放大日线图', exact: true }).click();
    const beforeRefresh = await statusSlice(chart, rows),
      reads = dailyReads().length;
    setup.state.phase = 'same-content-GET';
    await chart.getByRole('button', { name: '重新读取股票日线', exact: true }).click();
    await expect(
      chart.getByRole('button', { name: '重新读取股票日线', exact: true }),
    ).toBeEnabled();
    expect(dailyReads()).toHaveLength(reads + 1);
    expect(await statusSlice(chart, rows)).toEqual(beforeRefresh);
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
    expect(await tools.evaluate((node, previous) => node === previous, handle)).toBe(true);
    expect(await statusSlice(chart, rows)).toEqual(beforeRefresh);
    stages.push({
      phase: 'same-content-and-Activity',
      before: beforeRefresh,
      after: await statusSlice(chart, rows),
      same_tools_DOM: true,
    });
    const directory = page.getByRole('region', { name: '品种目录与自选', exact: true });
    const select = async (id: string) => {
      const expand = directory.getByRole('button', { name: '展开品种与自选', exact: true });
      if (await expand.isVisible()) await expand.click();
      await directory
        .getByRole('button', {
          name: id === STOCK ? `查看 贵州茅台 ${STOCK}` : `查看 工程验收 ETF ${OTHER} ${OTHER}`,
          exact: true,
        })
        .click();
    };
    setup.state.phase = 'other-identity';
    await select(OTHER);
    await expect(chart).toHaveCount(0);
    const other = page.getByRole('region', { name: '日线走势', exact: true });
    await painted(other);
    await expect(other.getByRole('group', { name: '图中来源停牌状态', exact: true })).toHaveCount(
      0,
    );
    setup.state.phase = 'true-remount';
    await select(STOCK);
    await painted(chart);
    const remounted = await statusSlice(chart, rows);
    expect(remounted.window.count).toBe(207);
    expect(remounted.suspended_dates).toEqual(SUSPENDED);
    stages.push({ phase: 'true-remount-full-local-window', window: remounted });
    const raw = chart
      .locator('details')
      .filter({ has: page.getByText('展开原始日线与昨收口径', { exact: false }) });
    await raw.locator(':scope > summary').click();
    for (const date of SUSPENDED) {
      const row = chart
        .locator('.stock-daily-rows > li')
        .filter({ has: page.getByText(`${date} · 停牌`, { exact: true }) });
      await expect(row).toContainText('0 股 / 0 元人民币');
      await expect(row).toContainText(rows.find((item) => item.date === date)!.close + ' 元 / 股');
    }
    await raw.locator(':scope > summary').click();
    const finalMarker = await marker(chart, rows, '2026-09-18');
    await statusSlice(chart, rows);
    const statusGeometry = await geometry(
      chart.getByRole('group', { name: '图中来源停牌状态', exact: true }),
    );
    await page.mouse.move(0, 0);
    screens.push(await screenshot(page, info, 'all-source-suspension-dates.png'));
    stages.push({
      phase: 'final-source-list',
      marker: finalMarker,
      status_geometry: statusGeometry,
      window: await statusSlice(chart, rows),
    });
    setup.state.phase = 'withdrawal';
    setup.state.withdrawn = true;
    await chart.getByRole('button', { name: '重新读取股票日线', exact: true }).click();
    await expect(chart.locator('canvas')).toHaveCount(0);
    await expect(chart.getByRole('group', { name: '图中来源停牌状态', exact: true })).toHaveCount(
      0,
    );
    await expect(chart).toContainText('日线展示能力已撤回，已撤下旧日线；资料展示独立。');
    stages.push({ phase: '403-removes-old-plot-and-source-status' });
    completed = true;
  } finally {
    await Promise.all(setup.pending);
    try {
      expect(setup.rejected).toEqual([]);
      expect(setup.errors).toEqual([]);
      expect(
        setup.received.filter((item) => item.status === 200 && item.capture !== 'hashed'),
      ).toEqual([]);
      for (const suffix of ['/', '.js', '.css'])
        expect(
          setup.downloads.some((item) =>
            suffix === '/' ? item.path === '/' : item.path.endsWith(suffix),
          ),
        ).toBe(true);
      expect(setup.planned.map((r) => `${r.path}|${r.query}|${r.status}`).sort()).toEqual(
        setup.received.map((r) => `${r.path}|${r.query}|${r.status}`).sort(),
      );
    } catch (error) {
      guardError = error;
    }
    const sealed = completed && !guardError && info.status === 'passed' && info.errors.length === 0;
    const file = info.outputPath('stock-chart-trade-status-proof.json');
    await writeFile(
      file,
      JSON.stringify(
        {
          contract: 'stock-chart-trade-status-offline/v1',
          status: sealed ? 'passed' : 'failed',
          project: info.project.name,
          fixture: 'closed-synthetic-DTOs-not-live-source-API-or-research-permission',
          started_at: started,
          finished_at: new Date().toISOString(),
          browser_version: browser.version(),
          viewport: page.viewportSize(),
          engineering_305_not_real_320: info.project.name === 'engineering-305',
          touch_context: !!info.project.use.hasTouch,
          browser_clock: 'Date-Proxy-only-native-timers-performance-scroll-and-input',
          admission: setup.admitted,
          input_models_sha256: hash(JSON.stringify(setup.value)),
          stages,
          planned: setup.planned,
          received: setup.received,
          assets: Object.fromEntries(setup.assets),
          downloads: setup.downloads,
          screenshots: screens,
          trusted_inputs: await page.evaluate(() => (window as Witness).__tradeStatusInputs),
          rejected: setup.rejected,
          errors: setup.errors,
          seal: {
            test_status_at_seal: info.status,
            test_errors_at_seal: info.errors.length,
            evidence_guard_failed: guardError !== undefined,
          },
        },
        null,
        2,
      ) + '\n',
      { flag: 'wx' },
    );
    await info.attach('stock-chart-trade-status-proof.json', {
      path: file,
      contentType: 'application/json',
    });
  }
  if (guardError !== undefined) throw guardError;
});
