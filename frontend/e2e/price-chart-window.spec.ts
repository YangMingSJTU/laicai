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

const enabled = process.env.LAICAI_PRICE_CHART_WINDOW_E2E === '1';
test.skip(!enabled, 'Explicit isolated closed-fixture chart window opt-in required');
const DIST = new URL('../dist/', import.meta.url);
const CHECKED = '2026-10-20T12:00:00Z';
const ETF = 'TEST:CHART_WINDOW_ETF';
const STOCK = 'XSHG:600519';
const hash = (value: Buffer | string) => createHash('sha256').update(value).digest('hex');
type Call = {
  method: string;
  path: string;
  query: string;
  status: number;
  phase: string;
  planned_body_sha256: string;
};
type InputEvidence = { type: string; trusted: boolean; pointer: string | null };
type ChartWindow = { start: string; end: string; count: number; total: number };
type ObservedWindow = Window & { __chartWindowInputs: InputEvidence[] };

function exact(url: URL, expected: Record<string, string>) {
  return (
    [...url.searchParams].length === Object.keys(expected).length &&
    Object.entries(expected).every(
      ([key, value]) =>
        url.searchParams.getAll(key).length === 1 && url.searchParams.get(key) === value,
    )
  );
}
function target(id: string) {
  return (
    '/?' +
    new URLSearchParams({
      page: 'market',
      market_experiment_scope: id === ETF ? 'fixture' : 'real',
      market_experiment_instrument: id,
    })
  );
}
function models() {
  const etfs = [0, 1].map((version) => {
    const value = publishedFixture(ETF, hash(`chart-window-etf-snapshot-${version}`));
    value.instrument.capabilities.profile = {
      status: 'disabled',
      reason_code: 'FIXTURE_ONLY',
      reason: '闭合合成ETF日线，不读取基金资料，不证明来源或金融许可。',
    };
    return value;
  });
  const dates: string[] = [];
  for (let offset = 0; dates.length < 60; offset++) {
    const day = new Date(Date.UTC(2026, 9, 20 - offset));
    if (day.getUTCDay() !== 0 && day.getUTCDay() !== 6)
      dates.unshift(day.toISOString().slice(0, 10));
  }
  const stocks = [0, 1].map((version) => {
    const value = stockDailyFixture();
    value.snapshot.id = hash(`chart-window-stock-snapshot-${version}`);
    value.receipt.id = hash(`chart-window-stock-receipt-${version}`);
    value.receipt.snapshot_id = value.snapshot.id;
    value.receipt.evidence_digest = hash(`chart-window-stock-evidence-${version}`);
    value.snapshot.fact.rows = dates.map((date, index) => {
      const close = 1271 + index;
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
        raw_hash: hash(`chart-window-stock-row-${version}-${index}`),
      };
    });
    Object.assign(value.snapshot.fact.rows.at(-1)!, {
      open: '1322',
      high: '1331',
      low: '1318',
      volume: '3972894',
      amount: '5200000000.12',
    });
    Object.assign(value.snapshot.fact.range, {
      first_date: dates[0],
      last_date: dates.at(-1),
      count: dates.length,
    });
    value.coverage = stockCoverageFixture(value, CHECKED);
    return value;
  });
  const stockOverview = stockEmptyOverview();
  stockOverview.instrument.capabilities.daily_bars = {
    status: 'available',
    reason_code: 'STOCK_DAILY_DISPLAY_VERIFIED',
    reason: '闭合合成日线展示合同，不授予研究或模拟许可。',
  };
  return { etfs, stocks, stockOverview, profile: stockProfileFixture() };
}
async function validateFixtures(value: ReturnType<typeof models>) {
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
    for (const etf of value.etfs) {
      expected = `/api/v1/instruments/${encodeURIComponent(ETF)}/overview`;
      body = etf.overview;
      expect((await getOverview(ETF)).data_mode).toBe('fixture');
      for (const interval of ['1m', '3m', '6m', '1y'] as const) {
        expected = `/api/v1/instruments/${encodeURIComponent(ETF)}/bars?${new URLSearchParams({ view_context: etf.context.id, interval })}`;
        body = etf.barResponse;
        expect(
          (await getPublishedBars(ETF, 'fixture', etf.context.id, interval)).items,
        ).toHaveLength(44);
      }
    }
    for (const stock of value.stocks) {
      expected = `/api/v1/instruments/${encodeURIComponent(STOCK)}/stock-daily`;
      body = stock;
      const admitted = await getStockDaily(STOCK);
      expect(admitted.availability).toBe('ready');
      if (admitted.availability !== 'ready') throw new Error('Closed daily fixture rejected');
      expect(admitted.snapshot.fact.rows).toHaveLength(60);
    }
    return {
      contract: 'production-getter-in-memory-admission/v1',
      etf_points: 44,
      stock_points: 60,
    };
  } finally {
    globalThis.fetch = original;
  }
}
if (process.env.LAICAI_PRICE_CHART_WINDOW_VALIDATE_FIXTURES === '1')
  await validateFixtures(models());

async function fixture(page: Page) {
  const value = models(),
    admission = await validateFixtures(value),
    instruments = [value.etfs[0].instrument, value.stockOverview.instrument],
    state = { phase: 'initial', version: 0 };
  const assets = new Map<string, string>([
    ['/', hash(await readFile(new URL('index.html', DIST)))],
  ]);
  for (const name of await readdir(new URL('assets/', DIST))) {
    expect(name).toMatch(/^[A-Za-z0-9_-][A-Za-z0-9._-]*$/);
    assets.set(`/assets/${name}`, hash(await readFile(new URL(`assets/${name}`, DIST))));
  }
  const calls: Call[] = [],
    rejected: string[] = [],
    errors: string[] = [],
    downloads: { path: string; sha256: string; size: number }[] = [],
    received: {
      path: string;
      query: string;
      status: number;
      headers: Record<string, string>;
      body_sha256: string | null;
      capture: string;
    }[] = [],
    pending: Promise<void>[] = [];
  page.on('pageerror', () => errors.push('pageerror'));
  page.on('response', (response) => {
    const url = new URL(response.url());
    if (url.origin !== ORIGIN) return;
    if (assets.has(url.pathname)) {
      pending.push(
        (async () => {
          try {
            expect(response.status()).toBe(200);
            const bytes = await response.body();
            expect(hash(bytes)).toBe(assets.get(url.pathname));
            downloads.push({ path: url.pathname, size: bytes.length, sha256: hash(bytes) });
          } catch {
            errors.push(`asset:${url.pathname}`);
          }
        })(),
      );
    } else if (url.pathname.startsWith('/api/')) {
      const entry = {
        path: decodeURIComponent(url.pathname),
        query: url.search,
        status: response.status(),
        headers: response.headers(),
        body_sha256: null as string | null,
        capture: 'pending',
      };
      received.push(entry);
      if (!response.ok()) {
        entry.capture = 'non_success_headers_only';
        return;
      }
      pending.push(
        (async () => {
          try {
            expect(response.status()).toBe(200);
            entry.body_sha256 = hash(await response.body());
            expect(
              calls.some(
                (call) =>
                  call.path === entry.path &&
                  call.query === entry.query &&
                  call.status === entry.status &&
                  call.planned_body_sha256 === entry.body_sha256,
              ),
            ).toBe(true);
            entry.capture = 'hashed';
          } catch {
            entry.capture = 'read_failed';
            errors.push(`body:${entry.path}`);
          }
        })(),
      );
    }
  });
  // Date-only synthetic DTO clocks; retain native timers, scrolling and performance.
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
        get(t, key, receiver) {
          return key === 'now' ? () => fixed : Reflect.get(t, key, receiver);
        },
      }),
    });
    sessionStorage.clear();
    localStorage.clear();
    sessionStorage.setItem('laicai.mode', '"real"');
    const evidence: InputEvidence[] = [];
    (window as unknown as ObservedWindow).__chartWindowInputs = evidence;
    for (const type of ['wheel', 'pointerdown', 'touchstart', 'touchmove', 'input']) {
      window.addEventListener(
        type,
        (event) => {
          const target = event.target;
          if (
            !(target instanceof Element) ||
            !target.closest('.price-chart, [aria-label="日线图局部视图"]')
          )
            return;
          evidence.push({
            type: event.type,
            trusted: event.isTrusted,
            pointer: event instanceof PointerEvent ? event.pointerType : null,
          });
        },
        { capture: true, passive: true },
      );
    }
  }, CHECKED);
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
      if (
        path === '/' &&
        ![ETF, STOCK].some((id) => {
          const base = {
            page: 'market',
            market_experiment_scope: id === ETF ? 'fixture' : 'real',
            market_experiment_instrument: id,
          };
          return (
            exact(url, base) ||
            exact(url, {
              ...base,
              market_observation_scope: base.market_experiment_scope,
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
    const etf = value.etfs[state.version],
      stock = value.stocks[state.version];
    let body: unknown,
      status = 200;
    if (path === '/api/v1/instruments' && exact(url, {}))
      body = { items: instruments, catalog_source: 'configured_candidate' };
    else if (path === '/api/v1/market-categories' && exact(url, {}))
      body = categoryFixture(instruments.map((item) => item.id));
    else if (path === '/api/v1/watchlist' && exact(url, {}))
      body = {
        items: instruments.map((instrument) => ({ instrument, added_at: '2026-10-19T12:00:00Z' })),
        total: 2,
      };
    else if (
      ['/api/v1/market-summaries', '/api/v1/market-analysis-markers'].includes(path) &&
      exact(url, {})
    ) {
      status = 503;
      body = {
        detail: {
          code: path.endsWith('summaries')
            ? 'MARKET_SUMMARIES_UNAVAILABLE'
            : 'MARKET_ANALYSIS_MARKERS_UNAVAILABLE',
        },
      };
    } else if (path === `/api/v1/instruments/${ETF}/overview` && exact(url, {}))
      body = etf.overview;
    else if (
      path === `/api/v1/instruments/${ETF}/bars` &&
      ['1m', '3m', '6m', '1y'].some((interval) =>
        exact(url, { view_context: etf.context.id, interval }),
      )
    )
      body = etf.barResponse;
    else if (
      path === `/api/v1/instruments/${ETF}/observations` &&
      exact(url, { view_context: etf.context.id, limit: '3' })
    )
      body = {
        instrument_id: ETF,
        data_mode: 'fixture',
        items: etf.observations.slice(0, 3),
        next_cursor: null,
        as_of: etf.context.quote_cutoff,
        view_context: etf.context,
      };
    else if (path === `/api/v1/instruments/${ETF}/distributions` && exact(url, { limit: '20' }))
      body = { ...TEST_SECTION, instrument_id: ETF };
    else if (path === '/api/v1/research/collection-status' && exact(url, {}))
      body = TEST_COLLECTION_STATUS;
    else if (path === '/api/v1/research/runs' && exact(url, { instrument_id: ETF, limit: '20' }))
      body = { items: [] };
    else if (path === `/api/v1/instruments/${STOCK}/overview` && exact(url, {}))
      body = value.stockOverview;
    else if (path === `/api/v1/instruments/${STOCK}/stock-profile` && exact(url, {}))
      body = value.profile;
    else if (path === `/api/v1/instruments/${STOCK}/stock-daily` && exact(url, {})) body = stock;
    else if (path === `/api/v1/instruments/${STOCK}/stock-daily-refresh` && exact(url, {}))
      body = {
        ...stockDailyRefreshFixture(),
        snapshot_id: stock.snapshot.id,
        receipt_id: stock.receipt.id,
      };
    else if (path === `/api/v1/instruments/${STOCK}/stock-profile-refresh` && exact(url, {}))
      body = {
        ...stockProfileRefreshFixture(),
        checked_at: CHECKED,
        expires_at: '2026-10-20T12:01:00Z',
        last_attempt_at: '2026-10-20T11:00:00Z',
        last_finished_at: '2026-10-20T11:00:30Z',
        last_success_at: '2026-10-20T11:00:30Z',
        next_attempt_at: '2026-10-20T23:00:30Z',
      };
    else if (path === '/api/v1/strategies/templates' && exact(url, {}))
      body = { items: TEMPLATE_FIXTURES };
    else if (path === '/api/v1/strategies/drafts' && exact(url, {})) body = { items: [] };
    else if (
      path === '/api/v1/strategies/overview' &&
      exact(url, { scope: 'real', include_archived: 'false', sort: 'published' })
    ) {
      body = { ...overviewFixture(0), checked_at: CHECKED, expires_at: '2026-10-20T12:01:00Z' };
    } else if (
      path === '/api/v1/system/alerts' &&
      exact(url, { scope: 'real', status: 'active', limit: '20' })
    )
      body = {
        scope: 'real',
        checked_at: CHECKED,
        coverage: [...ALERT_COVERAGE],
        counts: { active: 0, waiting: 0, recovered: 0, closed: 0 },
        attention: testAttention([]),
        filtered_count: 0,
        items: [],
        next_cursor: null,
      };
    else if (path === '/api/v1/system/scans' && exact(url, { scope: 'real' }))
      body = scanFixture('real', CHECKED);
    else if (path === '/api/v1/system/incident-monitor' && exact(url, { scope: 'real' }))
      body = monitorFixture('real', CHECKED, 'disabled');
    if (body === undefined) return reject();
    const bytes = JSON.stringify(body);
    calls.push({
      method: 'GET',
      path,
      query: url.search,
      status,
      phase: state.phase,
      planned_body_sha256: hash(bytes),
    });
    await route.fulfill({
      status,
      contentType: 'application/json',
      headers: { 'Cache-Control': 'no-store' },
      body: bytes,
    });
  });
  return { value, admission, state, assets, calls, received, downloads, rejected, errors, pending };
}

async function windowValue(tools: Locator): Promise<ChartWindow> {
  const text = await tools.innerText(),
    dates = text.match(/2026-\d{2}-\d{2}/g),
    counts = text.match(/(\d+)\s*\/\s*(\d+)\s*条/);
  expect(text).toContain('图中日期段');
  expect(dates).toHaveLength(2);
  expect(counts).not.toBeNull();
  return { start: dates![0], end: dates![1], count: Number(counts![1]), total: Number(counts![2]) };
}
async function expectWindow(tools: Locator, dates: string[], partial: boolean) {
  const value = await windowValue(tools),
    first = dates.indexOf(value.start),
    last = dates.indexOf(value.end);
  expect(first).toBeGreaterThanOrEqual(0);
  expect(last).toBeGreaterThanOrEqual(first);
  expect(value.count).toBe(last - first + 1);
  expect(value.total).toBe(dates.length);
  if (partial) expect(value.count).toBeLessThan(value.total);
  else {
    expect(value.count).toBe(value.total);
    expect(value.start).toBe(dates[0]);
    expect(value.end).toBe(dates.at(-1));
  }
  return value;
}
async function chartGeometry(chart: Locator, tools: Locator) {
  return tools.evaluate(
    (element, selector) => {
      const region = element.closest('section')!,
        canvas = region.querySelector('canvas')!,
        rect = canvas.getBoundingClientRect(),
        clientWidth = document.documentElement.clientWidth,
        header = document.querySelector('.site-header')!.getBoundingClientRect(),
        pixels = canvas.getContext('2d')!.getImageData(0, 0, canvas.width, canvas.height).data;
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
      const controls = [...element.querySelectorAll('button, input[type="range"]')].map((node) => {
        const box = node.getBoundingClientRect(),
          range = document.createRange();
        range.selectNodeContents(node);
        return {
          label: node.getAttribute('aria-label'),
          disabled: (node as HTMLButtonElement).disabled,
          left: box.left,
          right: box.right,
          top: box.top,
          bottom: box.bottom,
          width: box.width,
          height: box.height,
          hit: [0.2, 0.5, 0.8].map((ratio) => {
            const hit = document.elementFromPoint(
              box.left + box.width * ratio,
              box.top + box.height / 2,
            );
            return !!hit && (hit === node || node.contains(hit));
          }),
          text: [...range.getClientRects()].map((r) => ({ left: r.left, right: r.right })),
        };
      });
      return {
        client_width: clientWidth,
        scroll_width: document.documentElement.scrollWidth,
        header_bottom: header.bottom,
        surface: selector,
        canvas: {
          width: rect.width,
          height: rect.height,
          blue_pixels: blue,
          opaque_pixels: opaque,
        },
        controls,
      };
    },
    (await chart.getAttribute('aria-label')) ?? '',
  );
}
async function painted(chart: Locator) {
  await expect(chart.locator('.price-chart canvas')).toHaveCount(1);
  await expect
    .poll(() =>
      chart.locator('.price-chart canvas').evaluate((node) => {
        const canvas = node as HTMLCanvasElement,
          pixels = canvas.getContext('2d')!.getImageData(0, 0, canvas.width, canvas.height).data;
        let count = 0;
        for (let i = 0; i < pixels.length; i += 4)
          if (
            pixels[i + 3] > 100 &&
            pixels[i + 2] > 150 &&
            pixels[i + 2] > pixels[i] + 60 &&
            pixels[i + 1] < 180
          )
            count++;
        return count;
      }),
    )
    .toBeGreaterThan(30);
}
async function capture(page: Page, info: TestInfo, name: string) {
  const bytes = await page.screenshot({ path: info.outputPath(name), animations: 'disabled' });
  return { name, sha256: hash(bytes), size: bytes.length };
}
function factReads(calls: Call[]) {
  return calls.filter((call) => /\/(?:bars|stock-daily|stock-profile)$/.test(call.path));
}

for (const surface of ['etf', 'stock'] as const) {
  test(`${surface}: local date window, native controls and identity reset preserve the current samples`, async ({
    page,
    context,
    browser,
  }, info) => {
    const setup = await fixture(page),
      started = new Date().toISOString(),
      stages: unknown[] = [],
      screenshots: Awaited<ReturnType<typeof capture>>[] = [];
    const id = surface === 'etf' ? ETF : STOCK,
      other = surface === 'etf' ? STOCK : ETF,
      chart = page.getByRole('region', {
        name: surface === 'etf' ? '日线走势' : '股票日线走势',
        exact: true,
      }),
      tools = chart.getByRole('group', { name: '日线图局部视图', exact: true }),
      zoom = tools.getByRole('button', { name: '放大日线图', exact: true }),
      out = tools.getByRole('button', { name: '缩小日线图', exact: true }),
      reset = tools.getByRole('button', { name: '复位日线图到本区间', exact: true }),
      slider = tools.getByRole('slider', { name: '平移日线图日期区间', exact: true }),
      dates =
        surface === 'etf'
          ? setup.value.etfs[0].barResponse.items.map((bar) => bar.trading_date)
          : setup.value.stocks[0].snapshot.fact.rows.map((bar) => bar.date);
    let completed = false,
      evidenceError: unknown;
    try {
      await page.goto(target(id), { waitUntil: 'domcontentloaded' });
      await painted(chart);
      await expectWindow(tools, dates, false);
      await expect(reset).toBeEnabled();
      await expect(out).toBeDisabled();
      const quote = page.getByRole('region', {
        name: surface === 'etf' ? '当前品种' : '当前股票',
        exact: true,
      });
      if (surface === 'stock') {
        await expect(quote.getByText('1,330', { exact: true })).toBeVisible();
        await expect(quote).toContainText('20.34');
      }
      const originalQuote = await quote.innerText(),
        localBaseline = setup.calls.length;
      setup.state.phase = 'local';
      await zoom.click();
      await expect(slider).toBeVisible();
      const zoomed = await expectWindow(tools, dates, true);
      await expect(reset).toBeEnabled();
      await slider.focus();
      await slider.press('End');
      await expect(slider).toHaveValue((await slider.getAttribute('max')) ?? '');
      await slider.press('ArrowLeft');
      const keyboard = await expectWindow(tools, dates, true),
        position = Number(await slider.inputValue());
      expect(position).toBe(Number(await slider.getAttribute('max')) - 1);
      expect(keyboard.start).toBe(dates[position]);
      expect(keyboard.count).toBe(zoomed.count);
      expect(keyboard.end).toBe(dates[position + keyboard.count - 1]);
      let touch: ChartWindow | null = null;
      if (info.project.use.hasTouch) {
        await slider.evaluate((node) =>
          node.scrollIntoView({ block: 'center', behavior: 'instant' }),
        );
        await slider.press('End');
        const box = (await slider.boundingBox())!,
          y = box.y + box.height / 2,
          session = await context.newCDPSession(page);
        const send = (type: 'touchStart' | 'touchMove' | 'touchEnd', x: number) =>
          session.send('Input.dispatchTouchEvent', {
            type,
            touchPoints: type === 'touchEnd' ? [] : [{ x, y, id: 0 }],
          });
        await send('touchStart', box.x + box.width * 0.8);
        for (const ratio of [0.65, 0.5, 0.3]) await send('touchMove', box.x + box.width * ratio);
        await send('touchEnd', box.x + box.width * 0.3);
        await session.detach();
        touch = await expectWindow(tools, dates, true);
        expect(Number(await slider.inputValue())).toBeLessThan(
          Number(await slider.getAttribute('max')),
        );
        const inputs = await page.evaluate(
          () => (window as unknown as ObservedWindow).__chartWindowInputs,
        );
        expect(inputs.some((input) => input.type === 'touchstart' && input.trusted)).toBe(true);
        expect(inputs.some((input) => input.type === 'touchmove' && input.trusted)).toBe(true);
      }
      if (surface === 'etf') {
        const before = await windowValue(tools),
          ma = chart.getByRole('checkbox', { name: '显示价格参考均线 MA5 / MA20', exact: true });
        await ma.uncheck();
        await painted(chart);
        expect(await windowValue(tools)).toEqual(before);
        await ma.check();
        await painted(chart);
        expect(await windowValue(tools)).toEqual(before);
      }
      const beforeResize = await windowValue(tools),
        originalViewport = page.viewportSize()!,
        resizedViewport = { ...originalViewport, width: originalViewport.width + 8 };
      await page.setViewportSize(resizedViewport);
      await painted(chart);
      expect(await windowValue(tools)).toEqual(beforeResize);
      await page.setViewportSize(originalViewport);
      await painted(chart);
      expect(await windowValue(tools)).toEqual(beforeResize);
      const beforeWheel = await windowValue(tools),
        canvas = chart.locator('.price-chart canvas');
      await canvas.evaluate((node) =>
        node.scrollIntoView({ block: 'center', behavior: 'instant' }),
      );
      const wheelY = await page.evaluate(() => scrollY),
        box = (await canvas.boundingBox())!;
      await page.mouse.move(box.x + box.width / 2, box.y + box.height / 2);
      await page.mouse.wheel(0, wheelY > 180 ? -160 : 160);
      await expect
        .poll(() => page.evaluate((before) => Math.abs(scrollY - before), wheelY))
        .toBeGreaterThan(20);
      const wheelAfterY = await page.evaluate(() => scrollY);
      expect(await windowValue(tools)).toEqual(beforeWheel);
      expect(
        (await page.evaluate(() => (window as unknown as ObservedWindow).__chartWindowInputs)).some(
          (entry) => entry.type === 'wheel' && entry.trusted,
        ),
      ).toBe(true);
      expect(setup.calls).toHaveLength(localBaseline);
      expect(await quote.innerText()).toBe(originalQuote);
      await page.mouse.move(0, 0);
      await tools.evaluate((node) => node.scrollIntoView({ block: 'center', behavior: 'instant' }));
      const geometry = await chartGeometry(chart, tools),
        expectedHeight = surface === 'stock' || page.viewportSize()!.width > 639 ? 302 : 255;
      expect(geometry.canvas.height).toBeCloseTo(expectedHeight, 3);
      expect(geometry.canvas.blue_pixels).toBeGreaterThan(30);
      expect(geometry.canvas.opaque_pixels).toBeGreaterThan(0);
      expect(geometry.scroll_width).toBeLessThanOrEqual(geometry.client_width + 1);
      for (const control of geometry.controls) {
        expect(control.width).toBeGreaterThanOrEqual(44);
        expect(control.height).toBeGreaterThanOrEqual(44);
        expect(control.left).toBeGreaterThanOrEqual(0);
        expect(control.right).toBeLessThanOrEqual(geometry.client_width + 1);
        expect(control.top).toBeGreaterThanOrEqual(geometry.header_bottom);
        if (!control.disabled) expect(control.hit).toEqual([true, true, true]);
        for (const rect of control.text) {
          expect(rect.left).toBeGreaterThanOrEqual(0);
          expect(rect.right).toBeLessThanOrEqual(geometry.client_width + 1);
        }
      }
      stages.push({
        phase: 'local',
        zoomed,
        keyboard,
        touch,
        resize: {
          before: originalViewport,
          changed: resizedViewport,
          returned: page.viewportSize(),
          window: beforeResize,
        },
        wheel_before_y: wheelY,
        wheel_after_y: wheelAfterY,
        current_window: beforeWheel,
        zero_extra_gets: setup.calls.length - localBaseline,
        geometry,
      });
      screenshots.push(await capture(page, info, 'zoomed-window.png'));

      await out.click();
      const expanded = await windowValue(tools);
      expect(expanded.count).toBeGreaterThan(beforeWheel.count);
      await reset.focus();
      await reset.press('Enter');
      await expectWindow(tools, dates, false);
      await expect(reset).toBeFocused();
      expect(setup.calls).toHaveLength(localBaseline);
      await zoom.click();
      const beforeActivity = await windowValue(tools),
        originalTools = await tools.elementHandle(),
        beforeFacts = factReads(setup.calls);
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
      expect(factReads(setup.calls)).toEqual(beforeFacts);
      setup.state.phase = 'returned';
      await page
        .getByRole('navigation', { name: '主导航', exact: true })
        .getByRole('button', { name: '市场', exact: true })
        .click();
      await painted(chart);
      expect(await tools.evaluate((node, original) => node === original, originalTools)).toBe(true);
      expect(await windowValue(tools)).toEqual(beforeActivity);
      const returnedFacts = factReads(setup.calls);
      // Activity may legitimately revalidate stale observers. Such reads must
      // still be exactly the current admitted facts, not a local-zoom request.
      for (const call of returnedFacts.slice(beforeFacts.length))
        expect(
          beforeFacts.some(
            (before) =>
              before.path === call.path &&
              before.query === call.query &&
              before.planned_body_sha256 === call.planned_body_sha256,
          ),
        ).toBe(true);
      stages.push({
        phase: 'activity',
        same_tools_dom: true,
        before: beforeActivity,
        returned: await windowValue(tools),
        fact_reads_before: beforeFacts.length,
        fact_reads_returned: returnedFacts.length,
      });

      setup.state.phase = 'parent-range';
      await chart.getByRole('button', { name: '1 年', exact: true }).click();
      await painted(chart);
      await expectWindow(tools, dates, false);
      await zoom.click();
      await expectWindow(tools, dates, true);
      setup.state.phase = 'new-snapshot';
      setup.state.version = 1;
      if (surface === 'etf')
        await quote.getByRole('button', { name: '刷新品种', exact: true }).click();
      else await chart.getByRole('button', { name: '重新读取股票日线', exact: true }).click();
      const newPath = `/api/v1/instruments/${id}/${surface === 'etf' ? 'bars' : 'stock-daily'}`;
      await expect
        .poll(() =>
          setup.calls.some((call) => call.phase === 'new-snapshot' && call.path === newPath),
        )
        .toBe(true);
      await painted(chart);
      await expect.poll(async () => (await windowValue(tools)).count).toBe(dates.length);
      await expectWindow(tools, dates, false);
      stages.push({
        phase: 'snapshot-reset',
        new_snapshot_id:
          surface === 'etf'
            ? setup.value.etfs[1].context.snapshot_id
            : setup.value.stocks[1].snapshot.id,
        window: await windowValue(tools),
      });

      await zoom.click();
      await expectWindow(tools, dates, true);
      const directory = page.getByRole('region', { name: '品种目录与自选', exact: true });
      const select = async (next: string) => {
        const toggle = directory.getByRole('button', { name: '展开品种与自选', exact: true });
        if (await toggle.isVisible()) await toggle.click();
        await directory
          .getByRole('button', {
            name: next === ETF ? `查看 工程验收 ETF ${ETF} ${ETF}` : `查看 贵州茅台 ${STOCK}`,
            exact: true,
          })
          .click();
      };
      setup.state.phase = 'other-identity';
      await select(other);
      const otherChart = page.getByRole('region', {
        name: surface === 'etf' ? '股票日线走势' : '日线走势',
        exact: true,
      });
      await painted(otherChart);
      await expect(chart).toHaveCount(0);
      setup.state.phase = 'same-identity-remount';
      await select(id);
      await painted(chart);
      await expectWindow(tools, dates, false);
      await expect(reset).toBeEnabled();
      expect(new URL(page.url()).searchParams.get('market_experiment_instrument')).toBe(id);
      await expectWindow(tools, dates, false);
      stages.push({
        phase: 'identity-reset',
        selected: id,
        window: await windowValue(tools),
      });
      await tools.evaluate((node) => node.scrollIntoView({ block: 'center', behavior: 'instant' }));
      screenshots.push(await capture(page, info, 'reset-after-identity.png'));
      completed = true;
    } finally {
      await Promise.all(setup.pending);
      const captureErrors = setup.received.filter(
        (entry) => entry.status === 200 && entry.capture !== 'hashed',
      );
      try {
        expect(setup.rejected).toEqual([]);
        expect(setup.errors).toEqual([]);
        expect(captureErrors).toEqual([]);
        expect(setup.downloads.some((item) => item.path === '/')).toBe(true);
        expect(setup.downloads.some((item) => item.path.endsWith('.js'))).toBe(true);
        expect(setup.downloads.some((item) => item.path.endsWith('.css'))).toBe(true);
      } catch (error) {
        evidenceError = error;
      }
      const sealed =
        completed &&
        !evidenceError &&
        info.status === 'passed' &&
        info.errors.length === 0 &&
        setup.errors.length === 0 &&
        setup.rejected.length === 0 &&
        captureErrors.length === 0;
      const proof = {
        contract: 'price-chart-window-offline/v1',
        status: sealed ? 'passed' : 'failed',
        fixture: 'closed-synthetic-ETF-and-stock-DTOs-not-real-source-or-API',
        project: info.project.name,
        surface,
        started_at: started,
        finished_at: new Date().toISOString(),
        browser_version: browser.version(),
        viewport: page.viewportSize(),
        engineering_305_not_real_320: info.project.name === 'engineering-305',
        touch_context: !!info.project.use.hasTouch,
        browser_clock: 'Date-Proxy-only-native-performance-timers-wheel-and-touch',
        admission: setup.admission,
        input_models_sha256: hash(JSON.stringify(setup.value)),
        stages,
        planned: setup.calls,
        received: setup.received,
        assets: Object.fromEntries(setup.assets),
        downloads: setup.downloads,
        screenshots,
        trusted_inputs: await page.evaluate(
          () => (window as unknown as ObservedWindow).__chartWindowInputs,
        ),
        rejected: setup.rejected,
        errors: setup.errors,
        seal: {
          status: sealed ? 'passed' : 'failed',
          capture_errors: captureErrors.length,
          test_status_at_seal: info.status,
          test_errors_at_seal: info.errors.length,
          evidence_guard_failed: evidenceError !== undefined,
        },
      };
      const file = info.outputPath('price-chart-window-proof.json');
      await writeFile(file, JSON.stringify(proof, null, 2) + '\n', { flag: 'wx' });
      await info.attach('price-chart-window-proof.json', {
        path: file,
        contentType: 'application/json',
      });
    }
    // An earlier body failure already propagates out of try/finally. A normal
    // body must still fail for incomplete evidence; runner exit is authoritative.
    if (evidenceError !== undefined) throw evidenceError;
  });
}
