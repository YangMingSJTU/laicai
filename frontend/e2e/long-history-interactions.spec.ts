import { createHash } from 'node:crypto';
import { readFile, readdir, writeFile } from 'node:fs/promises';
import { expect, test, type Locator, type Page, type TestInfo } from '@playwright/test';
import { OFFLINE_ORIGIN as ORIGIN } from './offline-origin';
import {
  createLongHistoryFixture,
  LONG_HISTORY_ID as ID,
  LONG_HISTORY_RANGES as RANGES,
  type LongHistoryFixture,
} from './long-history-fixture';
import {
  installLongHistoryProbe,
  LONG_HISTORY_STROKE_COLORS,
  summarizeFive,
  verifiedPaint,
  type PaintExpectation,
  type ProbeResult,
  type ProbeWindow,
  type ReadingWindow,
} from './long-history-probe';
import { getOverview, getPublishedBars } from '../src/market/api';
import {
  categoryFixture,
  TEST_COLLECTION_STATUS,
  TEST_SECTION,
} from '../src/market/api.test-support';
import { ALERT_COVERAGE } from '../src/platform/alerts-api';
import { testAttention } from '../src/platform/alerts.test-support';
import { monitorFixture } from '../src/platform/incident-monitor.test-support';
import { scanFixture } from './scan-fixtures';
import { installAxisTextProbe, type AxisTextWindow } from './axis-text-probe';

test.skip(
  process.env.LAICAI_LONG_HISTORY_INTERACTIONS_E2E !== '1' &&
    process.env.LAICAI_CHART_AXIS_READABILITY_E2E !== '1',
  'Explicit closed long-history opt-in required',
);
const DIST = new URL('../dist/', import.meta.url);
const hash = (value: Buffer | string) => createHash('sha256').update(value).digest('hex');
const routeKey = (pathname: string, query: URLSearchParams | Record<string, string> = {}) => {
  const params = new URLSearchParams(query);
  params.sort();
  return pathname + (params.size ? '?' + params.toString() : '');
};
const target =
  ORIGIN +
  '/?' +
  new URLSearchParams({
    page: 'market',
    market_experiment_scope: 'fixture',
    market_experiment_instrument: ID,
  });
type Selection = { start: number; end: number; mode: 'price' | 'index' };
type Sample = { kind: string; ordinal: number; status: string; [key: string]: unknown };
type Receipt = {
  path: string;
  query: string;
  status: number;
  headers: Record<string, string>;
  capture: string;
  sha256: string | null;
  raw_base64: string | null;
  bytes: number | null;
};

async function admitFixture(fixture: LongHistoryFixture) {
  const original = globalThis.fetch;
  let value: unknown = fixture.overview;
  try {
    globalThis.fetch = async () =>
      new Response(JSON.stringify(value), {
        status: 200,
        headers: { 'Content-Type': 'application/json', 'Cache-Control': 'no-store' },
      });
    expect(await getOverview(ID)).toEqual(fixture.overview);
    for (const range of RANGES) {
      value = fixture.response(range, new Date().toISOString());
      expect(await getPublishedBars(ID, 'fixture', fixture.context.id, range)).toEqual(value);
    }
  } finally {
    globalThis.fetch = original;
  }
}

async function setup(page: Page, options: { interactionProbe?: boolean } = {}) {
  const fixture = createLongHistoryFixture(new Date().toISOString());
  await admitFixture(fixture);
  expect(fixture.dates.length).toBeGreaterThan(1250);
  expect(fixture.dates).toContain('2024-02-29');
  const assets = new Map<string, string>([
    ['/', hash(await readFile(new URL('index.html', DIST)))],
  ]);
  for (const name of await readdir(new URL('assets/', DIST))) {
    expect(name).toMatch(/^[A-Za-z0-9_-][A-Za-z0-9._-]*$/);
    assets.set('/assets/' + name, hash(await readFile(new URL('assets/' + name, DIST))));
  }
  const rejected: string[] = [],
    errors: string[] = [],
    plans: { path: string; query: string; status: number; sha256: string }[] = [],
    received: Receipt[] = [],
    downloads: { path: string; sha256: string; bytes: number }[] = [];
  const tasks: Promise<void>[] = [];
  const bindings = new WeakMap<object, string>();
  page.on('pageerror', () => errors.push('PAGE_ERROR'));
  page.on('console', (message) => {
    if (message.type() === 'error') errors.push('CONSOLE_ERROR');
  });
  page.on('response', (response) => {
    const url = new URL(response.url()),
      pathname = decodeURIComponent(url.pathname);
    if (url.origin !== ORIGIN) return;
    if (assets.has(url.pathname)) {
      tasks.push(
        (async () => {
          try {
            expect(response.status()).toBe(200);
            const raw = await response.body();
            expect(hash(raw)).toBe(assets.get(url.pathname));
            downloads.push({ path: url.pathname, sha256: hash(raw), bytes: raw.length });
          } catch {
            errors.push('ASSET_BODY_FAILED:' + url.pathname);
          }
        })(),
      );
    } else if (pathname.startsWith('/api/')) {
      const row: Receipt = {
        path: pathname,
        query: url.search,
        status: response.status(),
        headers: response.headers(),
        capture: 'pending',
        sha256: null,
        raw_base64: null,
        bytes: null,
      };
      received.push(row);
      if (response.status() !== 200) {
        row.capture = 'non_success_headers_only';
        return;
      }
      tasks.push(
        (async () => {
          try {
            const raw = await response.body();
            expect(raw.length).toBeLessThanOrEqual(4 * 1024 * 1024);
            row.sha256 = hash(raw);
            expect(row.sha256).toBe(bindings.get(response.request()));
            row.raw_base64 = raw.toString('base64');
            row.bytes = raw.length;
            row.capture = 'success_bytes';
          } catch {
            row.capture = 'read_failed';
            errors.push('API_BODY_FAILED:' + pathname);
          }
        })(),
      );
    }
  });
  await page.addInitScript(() => {
    localStorage.clear();
    sessionStorage.clear();
    sessionStorage.setItem('laicai.mode', '"real"');
  });
  if (options.interactionProbe !== false)
    await page.addInitScript(installLongHistoryProbe, LONG_HISTORY_STROKE_COLORS);
  await page.routeWebSocket('**/*', (socket) => {
    rejected.push('WEBSOCKET');
    socket.close();
  });
  await page.route('**/*', async (route) => {
    const request = route.request(),
      url = new URL(request.url()),
      pathname = decodeURIComponent(url.pathname);
    const reject = async () => {
      rejected.push(request.method() + ' ' + pathname + url.search);
      await route.abort('blockedbyclient');
    };
    if (url.origin !== ORIGIN || request.method() !== 'GET') return reject();
    if (!pathname.startsWith('/api/')) {
      if (!assets.has(url.pathname)) return reject();
      if (pathname === '/') {
        const allowed = {
          page: 'market',
          market_experiment_scope: 'fixture',
          market_experiment_instrument: ID,
          market_observation_scope: 'fixture',
          market_observation_instrument: ID,
          market_observation_kind: 'fixed',
        };
        const pairs = [...url.searchParams];
        if (
          pairs.length !== new Set(pairs.map(([key]) => key)).size ||
          pairs.some(([key, value]) => allowed[key as keyof typeof allowed] !== value) ||
          !['page', 'market_experiment_scope', 'market_experiment_instrument'].every(
            (key) => url.searchParams.get(key) === allowed[key as keyof typeof allowed],
          )
        )
          return reject();
      } else if (url.search) return reject();
      return route.continue();
    }
    const now = new Date().toISOString(),
      apis = new Map<string, { body: unknown; status: number }>();
    const add = (path: string, body: unknown, query: Record<string, string> = {}, status = 200) =>
      apis.set(routeKey(path, query), { body, status });
    add('/api/v1/instruments', {
      items: [fixture.instrument],
      catalog_source: 'configured_candidate',
    });
    add('/api/v1/market-categories', categoryFixture([ID]));
    add('/api/v1/watchlist', {
      items: [{ instrument: fixture.instrument, added_at: fixture.context.quote_cutoff }],
      total: 1,
    });
    add(`/api/v1/instruments/${ID}/overview`, fixture.overview);
    for (const range of RANGES)
      add(`/api/v1/instruments/${ID}/bars`, fixture.response(range, now), {
        view_context: fixture.context.id,
        interval: range,
      });
    add(
      `/api/v1/instruments/${ID}/observations`,
      {
        instrument_id: ID,
        data_mode: 'fixture',
        items: fixture.observations,
        next_cursor: null,
        as_of: fixture.context.quote_cutoff,
        view_context: fixture.context,
      },
      { view_context: fixture.context.id, limit: '3' },
    );
    add(
      `/api/v1/instruments/${ID}/distributions`,
      { ...TEST_SECTION, instrument_id: ID },
      { limit: '20' },
    );
    add('/api/v1/research/collection-status', TEST_COLLECTION_STATUS);
    add('/api/v1/research/runs', { items: [] }, { instrument_id: ID, limit: '20' });
    add(
      '/api/v1/system/alerts',
      {
        scope: 'real',
        checked_at: now,
        coverage: [...ALERT_COVERAGE],
        counts: { active: 0, waiting: 0, recovered: 0, closed: 0 },
        attention: testAttention([]),
        filtered_count: 0,
        items: [],
        next_cursor: null,
      },
      { scope: 'real', status: 'active', limit: '20' },
    );
    add('/api/v1/system/scans', scanFixture('real', now), { scope: 'real' });
    add('/api/v1/system/incident-monitor', monitorFixture('real', now, 'disabled'), {
      scope: 'real',
    });
    for (const name of ['market-summaries', 'market-analysis-markers'])
      add(
        '/api/v1/' + name,
        {
          detail: {
            code:
              name === 'market-summaries'
                ? 'MARKET_SUMMARIES_UNAVAILABLE'
                : 'MARKET_ANALYSIS_MARKERS_UNAVAILABLE',
          },
        },
        {},
        503,
      );
    const response = apis.get(routeKey(pathname, url.searchParams));
    if (!response) return reject();
    const raw = JSON.stringify(response.body);
    bindings.set(request, hash(raw));
    plans.push({ path: pathname, query: url.search, status: response.status, sha256: hash(raw) });
    await route.fulfill({
      status: response.status,
      body: raw,
      headers: { 'Content-Type': 'application/json', 'Cache-Control': 'no-store' },
    });
  });
  return {
    fixture,
    assets,
    plans,
    received,
    downloads,
    rejected,
    errors,
    async seal() {
      await Promise.all(tasks);
      expect(
        received.every((row) => row.capture !== 'pending' && row.capture !== 'read_failed'),
      ).toBe(true);
      expect(rejected).toEqual([]);
      expect(errors).toEqual([]);
    },
  };
}

function reading(fixture: LongHistoryFixture, selection: Selection): ReadingWindow {
  return {
    start: fixture.dates[selection.start],
    end: fixture.dates[selection.end],
    count: selection.end - selection.start + 1,
    total: fixture.dates.length,
    mode: selection.mode,
  };
}
// Independent browser oracle: the current window, never the parent range, selects the format.
function axisStart(window: ReadingWindow) {
  return window.start.slice(0, 4) !== window.end.slice(0, 4) ? window.start : window.start.slice(5);
}
function zoom(selection: Selection, total: number, direction: 'in' | 'out'): Selection {
  const count = Math.min(
    total,
    Math.max(
      2,
      Math.ceil((selection.end - selection.start + 1) * (direction === 'in' ? 0.6 : 1 / 0.6)),
    ),
  );
  const start = Math.max(0, selection.end - count + 1);
  return { ...selection, start, end: start + count - 1 };
}
function plotPoint(
  fixture: LongHistoryFixture,
  selection: Selection,
  box: { x: number; y: number; width: number; height: number },
  ordinal: number,
  nearStart = false,
) {
  const count = selection.end - selection.start + 1,
    width = box.width - 92;
  // Select the native device-addressable category BEFORE seeing any tooltip.
  const globalX = Math.round(
    box.x +
      54 +
      (nearStart
        ? Math.min(width - 2, ((ordinal - 1) * width) / (count - 1))
        : width - 12 - ordinal * 17),
  );
  const local = Math.min(
    count - 1,
    Math.max(0, Math.round(((globalX - box.x - 54) / width) * (count - 1))),
  );
  const fullIndex = selection.start + local,
    expected = fixture.expected(fullIndex);
  const values: number[] = [];
  for (let i = selection.start; i <= selection.end; i++) {
    const row = fixture.expected(i);
    values.push(selection.mode === 'index' ? row.index : row.close);
    for (const v of selection.mode === 'index'
      ? [row.ma5Index, row.ma20Index]
      : [row.ma5, row.ma20])
      if (v !== null) values.push(v);
  }
  const padding = (Math.max(...values) - Math.min(...values)) * 0.22;
  const paddedMinimum = Math.floor((Math.min(...values) - padding) * 10) / 10;
  const minimum = Math.min(...values) >= 0 ? Math.max(0, paddedMinimum) : paddedMinimum,
    maximum = Math.ceil((Math.max(...values) + padding) * 10) / 10;
  const value = selection.mode === 'index' ? expected.index : expected.close;
  return {
    fullIndex,
    local,
    count,
    date: expected.date,
    expected,
    hover_x: globalX,
    x: 54 + (width * local) / (count - 1),
    y: 24 + ((maximum - value) / (maximum - minimum)) * (box.height - 60),
    minimum,
    maximum,
    reason: nearStart
      ? 'preselected-visible-first-five-global-warmup'
      : 'preselected-native-integer-pixel-category',
  };
}

async function tooltipGeometry(
  node: Locator,
  witness: { date: string; price: string; mode: 'price' | 'index'; parts: string[] },
) {
  const evidence = await node.evaluate(async (element, expected) => {
    const box = element as HTMLElement,
      chart = box.closest('.price-chart')!;
    const rect = (r: DOMRect) => ({
      left: r.left,
      right: r.right,
      top: r.top,
      bottom: r.bottom,
      width: r.width,
      height: r.height,
    });
    const texts: ReturnType<typeof rect>[] = [],
      amounts: ReturnType<typeof rect>[] = [];
    const walker = document.createTreeWalker(box, NodeFilter.SHOW_TEXT);
    for (let text = walker.nextNode(); text; text = walker.nextNode()) {
      if (!text.textContent?.trim()) continue;
      const range = document.createRange();
      range.selectNodeContents(text);
      for (const r of range.getClientRects()) texts.push(rect(r));
      const index = text.textContent.indexOf(expected.price);
      if (index >= 0) {
        range.setStart(text, index);
        range.setEnd(text, index + expected.price.length);
        for (const r of range.getClientRects()) amounts.push(rect(r));
      }
    }
    const geometry = {
      box: rect(box.getBoundingClientRect()),
      chart: rect(chart.getBoundingClientRect()),
      texts,
      amounts,
      client_width: document.documentElement.clientWidth,
      viewport_height: innerHeight,
      scroll_width: document.documentElement.scrollWidth,
      own_scroll_width: box.scrollWidth,
      own_client_width: box.clientWidth,
      header_bottom: document.querySelector('.site-header')!.getBoundingClientRect().bottom,
      text: box.innerText,
    };
    const bounds = {
      left: Math.max(0, geometry.chart.left),
      right: Math.min(geometry.client_width, geometry.chart.right),
      top: Math.max(geometry.header_bottom, geometry.chart.top),
      bottom: Math.min(geometry.viewport_height, geometry.chart.bottom),
    };
    const compactText = geometry.text.replace(/\s/g, '');
    const correctData =
      compactText.includes(expected.date) &&
      expected.parts.every((part) => compactText.includes(part)) &&
      document.querySelector('.chart-price-scale [aria-pressed="true"]')?.textContent ===
        (expected.mode === 'index' ? '价格指数' : '原始价格');
    const contained = (r: ReturnType<typeof rect>, outer = bounds) =>
      Object.values(r).every(Number.isFinite) &&
      r.width > 0 &&
      r.height > 0 &&
      r.left >= outer.left - 1 &&
      r.right <= outer.right + 1 &&
      r.top >= outer.top - 1 &&
      r.bottom <= outer.bottom + 1;
    const correctGeometry =
      amounts.length === 1 &&
      texts.length > 0 &&
      geometry.scroll_width <= geometry.client_width + 1 &&
      geometry.own_scroll_width <= geometry.own_client_width + 1 &&
      contained(geometry.box) &&
      [...texts, ...amounts].every((r) => contained(r) && contained(r, geometry.box));
    // Only this contemporaneous correct-data/geometry read certifies later draws.
    // It never certifies a frame that preceded this timestamp.
    const verifiedAt = correctData && correctGeometry ? performance.now() : null;
    if (verifiedAt !== null) (window as ProbeWindow).__longHistory.certify(verifiedAt);
    const nextRaf =
      verifiedAt === null
        ? null
        : await new Promise<number>((resolve) =>
            requestAnimationFrame(() => resolve(performance.now())),
          );
    return {
      ...geometry,
      correct_data: correctData,
      correct_geometry: correctGeometry,
      data_verified_at: verifiedAt,
      next_raf: nextRaf,
    };
  }, witness);
  expect(evidence.correct_data).toBe(true);
  expect(evidence.correct_geometry).toBe(true);
  expect(evidence.data_verified_at).not.toBeNull();
  expect(evidence.next_raf).not.toBeNull();
  const bounds = {
    left: Math.max(0, evidence.chart.left),
    right: Math.min(evidence.client_width, evidence.chart.right),
    top: Math.max(evidence.header_bottom, evidence.chart.top),
    bottom: Math.min(evidence.viewport_height, evidence.chart.bottom),
  };
  expect(evidence.amounts).toHaveLength(1);
  expect(evidence.texts.length).toBeGreaterThan(0);
  expect(evidence.scroll_width).toBeLessThanOrEqual(evidence.client_width + 1);
  expect(evidence.own_scroll_width).toBeLessThanOrEqual(evidence.own_client_width + 1);
  for (const r of [evidence.box, ...evidence.texts, ...evidence.amounts]) {
    expect(r.width).toBeGreaterThan(0);
    expect(r.height).toBeGreaterThan(0);
    expect(r.left).toBeGreaterThanOrEqual(bounds.left - 1);
    expect(r.right).toBeLessThanOrEqual(bounds.right + 1);
    expect(r.top).toBeGreaterThanOrEqual(bounds.top - 1);
    expect(r.bottom).toBeLessThanOrEqual(bounds.bottom + 1);
    if (r !== evidence.box) {
      expect(r.left).toBeGreaterThanOrEqual(evidence.box.left - 1);
      expect(r.right).toBeLessThanOrEqual(evidence.box.right + 1);
      expect(r.top).toBeGreaterThanOrEqual(evidence.box.top - 1);
      expect(r.bottom).toBeLessThanOrEqual(evidence.box.bottom + 1);
    }
  }
  return evidence;
}

async function activate(
  control: Locator,
  page: Page,
  ordinal: number,
  touch: boolean,
  key?: string,
) {
  if (key) {
    await control.focus();
    await page.keyboard.press(key);
  } else if (ordinal % 2 === 0) {
    await control.focus();
    await page.keyboard.press('Enter');
  } else if (touch) await control.tap();
  else await control.click();
}
async function measure(
  page: Page,
  chart: Locator,
  fixture: LongHistoryFixture,
  control: Locator,
  selection: Selection,
  kind: string,
  ordinal: number,
  samples: Sample[],
  touch: boolean,
  key?: string,
  replaceCanvas = false,
  nearStart = false,
) {
  await page.mouse.move(0, 0);
  await control.scrollIntoViewIfNeeded();
  const canvas = chart.locator('canvas');
  const oldCanvas = await canvas.elementHandle();
  const plot = await chart.locator('.price-chart').elementHandle();
  const quiet = await canvas.evaluate((node) =>
    (window as ProbeWindow).__longHistory.quiet(node as HTMLCanvasElement),
  );
  const box = await canvas.boundingBox();
  expect(box).not.toBeNull();
  const point = plotPoint(fixture, selection, box!, ordinal, nearStart),
    expected = reading(fixture, selection),
    token = kind + '-' + ordinal + '-' + samples.length;
  const sample: Sample = { kind, ordinal, status: 'started', quiet, selection, point };
  samples.push(sample);
  await control.evaluate(
    (node, args) =>
      (window as ProbeWindow).__longHistory.arm(
        args.token,
        node as HTMLElement,
        args.expected,
        args.point,
        args.replaceCanvas,
      ),
    { token, expected, point: { x: point.x, y: point.y }, replaceCanvas },
  );
  try {
    await activate(control, page, ordinal, touch, key);
    await page.waitForFunction(
      (expected) => {
        const group = document.querySelector('.chart-window');
        const times = group?.querySelectorAll('.chart-window-heading p time');
        const counts = group
          ?.querySelector('.chart-window-heading p small')
          ?.textContent?.match(/(\d+)\s*\/\s*(\d+)/);
        return (
          times?.[0]?.getAttribute('datetime') === expected.start &&
          times?.[1]?.getAttribute('datetime') === expected.end &&
          Number(counts?.[1]) === expected.count &&
          Number(counts?.[2]) === expected.total &&
          group?.querySelector('.chart-price-scale [aria-pressed="true"]')?.textContent ===
            (expected.mode === 'index' ? '价格指数' : '原始价格') &&
          document.querySelectorAll('.price-chart canvas').length === 1
        );
      },
      expected,
      { polling: 'raf', timeout: 6_000 },
    );
    await canvas.evaluate((node) => node.scrollIntoView({ block: 'center', behavior: 'instant' }));
    const hoverBox = await canvas.boundingBox();
    const planned = plotPoint(fixture, selection, hoverBox!, ordinal, nearStart);
    expect(planned.fullIndex).toBe(point.fullIndex);
    const prices =
      selection.mode === 'index'
        ? [point.expected.index, point.expected.ma5Index, point.expected.ma20Index]
        : [point.expected.close, point.expected.ma5, point.expected.ma20];
    const labels =
      selection.mode === 'index'
        ? ['价格指数', 'MA5 指数', 'MA20 指数']
        : ['收盘价', 'MA5', 'MA20'];
    const parts = prices.map(
      (price, index) =>
        labels[index].replace(/\s/g, '') +
        (price === null ? '样本不足' : price.toFixed(selection.mode === 'index' ? 2 : 3)),
    );
    await page.mouse.move(planned.hover_x, hoverBox!.y + planned.y);
    await page.waitForFunction(
      ({ date, parts }) =>
        [...document.querySelectorAll('.price-chart > div')].some((node) => {
          if (!(node instanceof HTMLElement) || node.getBoundingClientRect().height === 0)
            return false;
          const text = node.innerText.replace(/\s/g, '');
          return text.includes(date) && parts.every((part) => text.includes(part));
        }),
      { date: point.date, parts },
      { polling: 'raf', timeout: 6_000 },
    );
    const tooltip = chart.locator('.price-chart > div').filter({ hasText: point.date });
    const tooltipProof = await tooltipGeometry(tooltip, {
      date: point.date,
      price: prices[0]!.toFixed(selection.mode === 'index' ? 2 : 3),
      mode: selection.mode,
      parts,
    });
    sample.tooltip = tooltipProof;
    // A real same-category pointer move repaints the crosshair/layer after the
    // data witness. It does not reset the original control-input t0.
    await page.mouse.move(planned.hover_x, hoverBox!.y + planned.y + 2);
    let verified: ReturnType<typeof findFrame> = null;
    function findFrame(result: ProbeResult) {
      if (
        !result.input ||
        result.verified_data_at === null ||
        !result.repaint_input?.trusted ||
        result.repaint_input.canvas_id !== result.canvas_id
      )
        return null;
      const expectation: PaintExpectation = {
        token,
        canvas_id: result.canvas_id,
        input_at: result.input.at,
        input_trusted: result.input.trusted,
        verified_data_at: result.verified_data_at,
        repaint_input_at: result.repaint_input.at,
        baseline_seq: result.baseline_seq,
        before: result.before,
        expected,
        axis_text:
          selection.mode === 'index' ? [axisStart(expected), '价格指数'] : [axisStart(expected)],
      };
      const at = result.frames.findIndex((frame) => verifiedPaint(expectation, frame));
      return at >= 0 && result.frames[at + 1]
        ? { result, expectation, paint: result.frames[at], next: result.frames[at + 1] }
        : null;
    }
    await expect
      .poll(async () => {
        const result = await page.evaluate(() => (window as ProbeWindow).__longHistory.snapshot());
        verified = findFrame(result);
        return verified !== null;
      })
      .toBe(true);
    const proof = verified! as NonNullable<ReturnType<typeof findFrame>>;
    sample.paint = proof.paint;
    sample.next_raf = proof.next.at;
    sample.input = proof.result.input;
    sample.expected = proof.expectation;
    sample.input_to_dom_ms = proof.paint.dom_at! - proof.result.input!.at;
    sample.data_verified_at = proof.result.verified_data_at;
    sample.hover_input = proof.result.hover;
    sample.repaint_input = proof.result.repaint_input;
    sample.control_to_hover_transport_ms = proof.result.hover!.at - proof.result.input!.at;
    sample.hover_to_verified_next_raf_ms = tooltipProof.next_raf! - proof.result.hover!.at;
    sample.input_to_verified_next_raf_ms = proof.next.at - proof.result.input!.at;
    sample.previous_canvas_id = proof.result.previous_canvas_id;
    sample.canvas_id = proof.result.canvas_id;
    sample.replacement_observed = proof.result.replacement_observed;
    sample.frame_count_observed = proof.result.frames.length;
    sample.path_observations = await canvas.evaluate((node) =>
      (window as ProbeWindow).__longHistory.observations(node as HTMLCanvasElement),
    );
    expect(sample.input_to_verified_next_raf_ms as number).toBeLessThanOrEqual(500);
    expect(sample.hover_to_verified_next_raf_ms as number).toBeLessThanOrEqual(500);
    expect(await plot!.evaluate((node) => node.isConnected)).toBe(true);
    if (replaceCanvas) {
      expect(await oldCanvas!.evaluate((node) => node.isConnected)).toBe(false);
      expect(proof.result.replacement_observed).toBe(true);
      expect(proof.result.canvas_id).not.toBe(proof.result.previous_canvas_id);
    } else {
      expect(await oldCanvas!.evaluate((node) => node.isConnected)).toBe(true);
      expect(proof.result.replacement_observed).toBe(false);
      expect(proof.result.canvas_id).toBe(proof.result.previous_canvas_id);
    }
    await page.evaluate(() => (window as ProbeWindow).__longHistory.stop());
    if (selection.mode === 'index') {
      await expect(chart.locator('.chart-price-basis time')).toHaveAttribute(
        'datetime',
        fixture.dates[0],
      );
      await expect(chart.locator('.chart-price-basis')).toContainText(
        '原价 ' + String(Number(fixture.fullBars[0].close)) + ' CNY',
      );
    }
    if (nearStart) {
      expect(point.local).toBeLessThanOrEqual(4);
      expect(point.fullIndex).toBeGreaterThan(20);
      expect(point.expected.ma5).not.toBeNull();
      expect(point.expected.ma20).not.toBeNull();
    }
    sample.status = 'passed';
    return selection;
  } catch (error) {
    sample.status = 'failed';
    try {
      const partial = await page.evaluate(() => (window as ProbeWindow).__longHistory.stop());
      sample.failure_input = partial.input;
      sample.failure_last_frames = partial.frames.slice(-2);
      sample.failure_path_observations = await canvas.evaluate((node) =>
        (window as ProbeWindow).__longHistory.observations(node as HTMLCanvasElement),
      );
    } catch {
      /* Original failure remains authoritative. */
    }
    throw error;
  }
}

async function shot(page: Page, info: TestInfo, name: string) {
  await page.mouse.move(0, 0);
  const raw = await page.screenshot({ path: info.outputPath(name) });
  return {
    name,
    sha256: hash(raw),
    bytes: raw.length,
    width: raw.readUInt32BE(16),
    height: raw.readUInt32BE(20),
  };
}

for (const flow of ['window', 'scale'] as const)
  test('long ' + flow, async ({ page }, info) => {
    test.skip(process.env.LAICAI_LONG_HISTORY_INTERACTIONS_E2E !== '1');
    const started = new Date().toISOString(),
      samples: Sample[] = [],
      screenshots: Awaited<ReturnType<typeof shot>>[] = [];
    const service = await setup(page);
    const { fixture } = service;
    let completed = false;
    let evidenceError: unknown;
    try {
      await page.goto(target, { waitUntil: 'domcontentloaded' });
      const chart = page.getByRole('region', { name: '日线走势', exact: true });
      await expect(chart.locator('canvas')).toHaveCount(1);
      expect(
        await page.evaluate(() => matchMedia('(prefers-reduced-motion: reduce)').matches),
      ).toBe(false);
      const navigation = await page.evaluate(() =>
        performance.getEntriesByType('navigation')[0]?.toJSON(),
      );
      expect(navigation.type).toBe('navigate');
      await chart.getByRole('button', { name: '全部已接入', exact: true }).click();
      await expect(chart.getByRole('group', { name: '日线图局部视图', exact: true })).toContainText(
        fixture.dates[0],
      );
      await expect(chart.locator('canvas')).toHaveCount(1);
      await chart
        .locator('canvas')
        .evaluate((node) => node.scrollIntoView({ block: 'center', behavior: 'instant' }));
      const canvasGeometry = await chart.locator('canvas').evaluate((node) => {
        const r = node.getBoundingClientRect();
        return {
          width: r.width,
          height: r.height,
          client_width: document.documentElement.clientWidth,
          scroll_width: document.documentElement.scrollWidth,
        };
      });
      expect(canvasGeometry.height).toBe(info.project.use.viewport!.width <= 639 ? 255 : 302);
      expect(canvasGeometry.scroll_width).toBeLessThanOrEqual(canvasGeometry.client_width + 1);
      await expect(page.locator('.primary-price .price-line > strong')).toContainText(
        Number(fixture.fullBars.at(-1)!.close).toFixed(3),
      );
      screenshots.push(await shot(page, info, 'initial.png'));
      const baseline = service.plans.length,
        touch = !!info.project.use.hasTouch,
        N = fixture.dates.length;
      let selection: Selection = { start: 0, end: N - 1, mode: 'price' };
      const plus = chart.getByRole('button', { name: '放大日线图', exact: true }),
        minus = chart.getByRole('button', { name: '缩小日线图', exact: true }),
        reset = chart.getByRole('button', { name: '复位日线图到本区间', exact: true });
      if (flow === 'window')
        for (let i = 1; i <= 5; i++) {
          selection = await measure(
            page,
            chart,
            fixture,
            plus,
            zoom(selection, N, 'in'),
            'zoom-in-before-pan',
            i,
            samples,
            touch,
          );
          const delta = Math.min(1, selection.start);
          expect(delta).toBe(1);
          selection = await measure(
            page,
            chart,
            fixture,
            chart.getByRole('slider', { name: '平移日线图日期区间' }),
            { ...selection, start: selection.start - 1, end: selection.end - 1 },
            'pan',
            i,
            samples,
            touch,
            'ArrowLeft',
          );
          selection = await measure(
            page,
            chart,
            fixture,
            reset,
            { start: 0, end: N - 1, mode: 'price' },
            'reset',
            i,
            samples,
            touch,
          );
          selection = await measure(
            page,
            chart,
            fixture,
            plus,
            zoom(selection, N, 'in'),
            'zoom-in-before-out',
            i,
            samples,
            touch,
          );
          selection = await measure(
            page,
            chart,
            fixture,
            minus,
            zoom(selection, N, 'out'),
            'zoom-out',
            i,
            samples,
            touch,
          );
        }
      if (flow === 'scale') {
        for (let i = 1; i <= 5; i++)
          selection = await measure(
            page,
            chart,
            fixture,
            plus,
            zoom(selection, N, 'in'),
            'deep-zoom',
            i,
            samples,
            touch,
          );
        for (let i = 1; i <= 5; i++) {
          selection = await measure(
            page,
            chart,
            fixture,
            chart.getByRole('button', { name: '价格指数', exact: true }),
            { ...selection, mode: 'index' },
            'index',
            i,
            samples,
            touch,
            undefined,
            true,
            true,
          );
          selection = await measure(
            page,
            chart,
            fixture,
            chart.getByRole('button', { name: '原始价格', exact: true }),
            { ...selection, mode: 'price' },
            'price',
            i,
            samples,
            touch,
            undefined,
            true,
            true,
          );
        }
      }
      expect(service.plans.length - baseline).toBe(0);
      const geometry = await chart.evaluate((node) => {
        const rects = [...node.querySelectorAll('.chart-window button, .chart-window input')].map(
          (control) => {
            const r = control.getBoundingClientRect();
            return {
              width: r.width,
              height: r.height,
              label: control.getAttribute('aria-label') ?? control.textContent,
            };
          },
        );
        return {
          rects,
          client_width: document.documentElement.clientWidth,
          scroll_width: document.documentElement.scrollWidth,
        };
      });
      for (const rect of geometry.rects) {
        expect(rect.width).toBeGreaterThanOrEqual(44);
        expect(rect.height).toBeGreaterThanOrEqual(44);
      }
      expect(geometry.scroll_width).toBeLessThanOrEqual(geometry.client_width + 1);
      const beforeWheel = await page.evaluate(() => scrollY);
      const box = await chart.locator('canvas').boundingBox();
      await page.mouse.move(box!.x + box!.width / 2, box!.y + box!.height / 2);
      await page.mouse.wheel(0, 240);
      await expect.poll(() => page.evaluate(() => scrollY)).toBeGreaterThan(beforeWheel);
      expect(service.plans.length - baseline).toBe(0);
      const groups = [...new Set(samples.map((sample) => sample.kind))];
      for (const kind of groups) {
        const group = samples.filter((sample) => sample.kind === kind);
        expect(group).toHaveLength(5);
        expect(new Set(group.map((sample) => (sample.point as { date: string }).date)).size).toBe(
          5,
        );
      }
      screenshots.push(await shot(page, info, 'final.png'));
      completed = true;
    } finally {
      const longtasks = await page
        .evaluate(() => (window as Partial<ProbeWindow>).__longHistory?.longtasks() ?? null)
        .catch(() => null);
      await page
        .evaluate(() => (window as Partial<ProbeWindow>).__longHistory?.restore())
        .catch(() => undefined);
      try {
        await service.seal();
      } catch (error) {
        evidenceError = error;
      }
      const valid =
        completed && !evidenceError && info.status === 'passed' && info.errors.length === 0;
      const summaries = Object.fromEntries(
        [...new Set(samples.map((sample) => sample.kind))].map((kind) => [
          kind,
          valid
            ? {
                control_to_data_certified_repaint_next_raf: summarizeFive(
                  samples
                    .filter((sample) => sample.kind === kind)
                    .map((sample) => sample.input_to_verified_next_raf_ms as number),
                ),
                hover_to_correct_tooltip_next_raf: summarizeFive(
                  samples
                    .filter((sample) => sample.kind === kind)
                    .map((sample) => sample.hover_to_verified_next_raf_ms as number),
                ),
              }
            : null,
        ]),
      );
      const proof = {
        contract: 'long-history-interactions/v1',
        status: valid ? 'passed' : 'failed',
        flow,
        project: info.project.name,
        started_at: started,
        finished_at: new Date().toISOString(),
        browser_version: page.context().browser()?.version(),
        viewport: info.project.use.viewport,
        fixture: {
          note: fixture.note,
          instrument_id: ID,
          context: fixture.context,
          rows: fixture.fullBars.length,
          first: fixture.dates[0],
          last: fixture.dates.at(-1),
        },
        samples,
        summaries,
        longtasks,
        screenshots,
        assets: Object.fromEntries(service.assets),
        plans: service.plans,
        received: service.received,
        downloads: service.downloads,
        rejected: service.rejected,
        errors: service.errors,
        seal: { runner_status_at_seal: info.status, error_count: info.errors.length, completed },
        limits:
          'Closed synthetic five-year TEST ETF; route fixtures disable HTTP caching. Native Date/performance/rAF/default animation; transparent Canvas2D observation and automation add overhead. Each predeclared input is retained; quiet preparation is timed separately. Original control t0 includes DOM wait, native hover transport, exact date/price/MA/mode and full tooltip geometry certification, a second same-category native pointermove, subsequent price/MA/axes paint and next RAF. Later correct data never certifies earlier paint. This upper-bound joint witness is not earliest setOption paint, compositor presentation, animation settlement or INP. Five-sample nearest-rank P95 equals max; 500ms is only this local gross-stall guard, not reference-resource/scale/full PRD SLA. Window actions retain one canvas; price/index preserve outer/window/basis but explicitly replace the renderer canvas.',
      };
      const raw = Buffer.from(JSON.stringify(proof, null, 2) + '\n');
      expect(raw.length).toBeLessThanOrEqual(16 * 1024 * 1024);
      await writeFile(info.outputPath('proof.json'), raw, { flag: 'wx' });
    }
    if (evidenceError) throw evidenceError;
  });

async function axisGeometry(
  chart: Locator,
  fixture: LongHistoryFixture,
  selection: Selection,
  afterSeq = 0,
) {
  const expected = reading(fixture, selection);
  await chart
    .locator('canvas')
    .evaluate((node) => node.scrollIntoView({ block: 'center', behavior: 'instant' }));
  const quiet = await chart
    .locator('canvas')
    .evaluate((node) => (window as AxisTextWindow).__axisText.quiet(node as HTMLCanvasElement));
  const evidence = await chart.locator('canvas').evaluate(
    (node, { expected, afterSeq }) => {
      const canvas = node as HTMLCanvasElement;
      const snapshot = (window as AxisTextWindow).__axisText.snapshot(canvas);
      const box = canvas.getBoundingClientRect();
      const ratioX = canvas.width / box.width;
      const ratioY = canvas.height / box.height;
      const current = snapshot.draws.filter(
        (draw) =>
          draw.epoch === snapshot.epoch &&
          draw.seq > (snapshot.frame?.seq ?? Infinity) &&
          draw.seq > afterSeq &&
          JSON.stringify(draw.reading) === JSON.stringify(expected),
      );
      // Only the latest native clear epoch: no cross-frame label compaction.
      const candidates = current.filter((draw) =>
        /^(?:\d{4}-\d{2}-\d{2}|\d{2}-\d{2}|-?\d+(?:\.\d+)?|价格指数)$/.test(draw.text),
      );
      const axes = candidates.map((draw) => {
        const r = draw.backing_bounds;
        const inkColor = draw.text === '价格指数' ? [84, 85, 90] : [102, 116, 138];
        const rect = r
          ? {
              left: box.left + r.left / ratioX,
              right: box.left + r.right / ratioX,
              top: box.top + r.top / ratioY,
              bottom: box.top + r.bottom / ratioY,
              width: r.width / ratioX,
              height: r.height / ratioY,
            }
          : null;
        let nativeInk = 0;
        let firstInkX = Infinity;
        let lastInkX = -Infinity;
        if (r) {
          const x = Math.max(0, Math.floor(r.left - 1));
          const y = Math.max(0, Math.floor(r.top - 1));
          const width = Math.min(canvas.width - x, Math.ceil(r.right + 1) - x);
          const height = Math.min(canvas.height - y, Math.ceil(r.bottom + 1) - y);
          if (width > 0 && height > 0) {
            const pixels = canvas.getContext('2d')!.getImageData(x, y, width, height).data;
            for (let i = 0; i < pixels.length; i += 4)
              if (
                pixels[i + 3] >= 120 &&
                Math.abs(pixels[i] - inkColor[0]) <= 18 &&
                Math.abs(pixels[i + 1] - inkColor[1]) <= 18 &&
                Math.abs(pixels[i + 2] - inkColor[2]) <= 18
              ) {
                nativeInk++;
                const px = x + ((i / 4) % width);
                firstInkX = Math.min(firstInkX, px);
                lastInkX = Math.max(lastInkX, px);
              }
          }
        }
        return {
          draw,
          rect,
          native_ink_pixels: nativeInk,
          native_ink_span_x: nativeInk ? lastInkX - firstInkX + 1 : 0,
        };
      });
      let blue = 0;
      const pixels = canvas.getContext('2d')!.getImageData(0, 0, canvas.width, canvas.height).data;
      for (let i = 0; i < pixels.length; i += 4)
        if (
          pixels[i + 3] > 100 &&
          pixels[i + 2] > 150 &&
          pixels[i + 2] > pixels[i] + 60 &&
          pixels[i + 1] < 180
        )
          blue++;
      const ancestors: {
        tag: string;
        transform: string;
        translate: string;
        rotate: string;
        scale: string;
      }[] = [];
      for (let element: Element | null = canvas; element; element = element.parentElement) {
        const style = getComputedStyle(element);
        ancestors.push({
          tag: element.tagName,
          transform: style.transform,
          translate: style.translate,
          rotate: style.rotate,
          scale: style.scale,
        });
      }
      const hoverTexts = [...canvas.closest('.price-chart')!.querySelectorAll('div')]
        .filter(
          (element) =>
            element instanceof HTMLElement &&
            element.innerText.trim() &&
            element.getBoundingClientRect().height > 0 &&
            getComputedStyle(element).visibility !== 'hidden' &&
            Number(getComputedStyle(element).opacity) > 0,
        )
        .map((element) => (element as HTMLElement).innerText);
      return {
        expected,
        after_seq: afterSeq,
        ancestors,
        hover_texts: hoverTexts,
        snapshot,
        axes,
        canvas: {
          left: box.left,
          right: box.right,
          top: box.top,
          bottom: box.bottom,
          width: box.width,
          height: box.height,
          backing_width: canvas.width,
          backing_height: canvas.height,
          ratio_x: ratioX,
          ratio_y: ratioY,
          blue_pixels: blue,
        },
        client_width: document.documentElement.clientWidth,
        scroll_width: document.documentElement.scrollWidth,
        viewport_height: innerHeight,
        header_bottom: document.querySelector('.site-header')!.getBoundingClientRect().bottom,
      };
    },
    { expected, afterSeq },
  );
  expect(evidence.snapshot.overflow).toBe(0);
  expect(evidence.snapshot.observation_errors).toBe(0);
  expect(evidence.snapshot.frame).not.toBeNull();
  const frame = evidence.snapshot.frame!;
  expect(frame.complete).toBe(true);
  expect(frame.alpha_nonzero).toBe(0);
  expect(frame.cleared_pixels).toBe(evidence.canvas.backing_width * evidence.canvas.backing_height);
  expect(frame.epoch).toBe(evidence.snapshot.epoch);
  expect(frame.seq).toBeGreaterThan(afterSeq);
  expect(frame.reading).toEqual(expected);
  expect(frame.width).toBe(evidence.canvas.backing_width);
  expect(frame.height).toBe(evidence.canvas.backing_height);
  expect(frame.css_width).toBe(evidence.canvas.width);
  expect(frame.css_height).toBe(evidence.canvas.height);
  expect(evidence.hover_texts).toEqual([]);
  expect(evidence.ancestors.length).toBeGreaterThan(1);
  for (const ancestor of evidence.ancestors)
    for (const value of [ancestor.transform, ancestor.translate, ancestor.rotate, ancestor.scale])
      expect(value).toBe('none');
  expect(
    evidence.snapshot.draws.every(
      (draw) =>
        draw.epoch === frame.epoch &&
        draw.seq > frame.seq &&
        draw.seq > afterSeq &&
        JSON.stringify(draw.reading) === JSON.stringify(expected),
    ),
  ).toBe(true);
  expect(evidence.scroll_width).toBeLessThanOrEqual(evidence.client_width + 1);
  expect(evidence.canvas.blue_pixels).toBeGreaterThan(30);
  expect(evidence.canvas.top).toBeGreaterThanOrEqual(evidence.header_bottom);
  expect(evidence.canvas.bottom).toBeLessThanOrEqual(evidence.viewport_height + 1);
  const crossYear = expected.start.slice(0, 4) !== expected.end.slice(0, 4);
  const selectedDates = fixture.dates.slice(selection.start, selection.end + 1);
  const dates = evidence.axes.filter((item) => /^\d{2,4}-\d{2}(?:-\d{2})?$/.test(item.draw.text));
  const values = evidence.axes.filter((item) => /^-?\d+(?:\.\d+)?$/.test(item.draw.text));
  const names = evidence.axes.filter((item) => item.draw.text === '价格指数');
  expect(dates.length).toBeGreaterThanOrEqual(2);
  expect(values.length).toBeGreaterThanOrEqual(2);
  expect(names).toHaveLength(selection.mode === 'index' ? 1 : 0);
  const years = new Set<string>();
  for (const item of dates) {
    expect(item.draw.text).toMatch(crossYear ? /^\d{4}-\d{2}-\d{2}$/ : /^\d{2}-\d{2}$/);
    const fullDate = crossYear ? item.draw.text : expected.start.slice(0, 5) + item.draw.text;
    expect(selectedDates).toContain(fullDate);
    years.add(fullDate.slice(0, 4));
    expect(item.rect!.top).toBeGreaterThan(evidence.canvas.top + evidence.canvas.height - 36);
  }
  if (crossYear) expect(years.size).toBeGreaterThanOrEqual(2);
  const independent = plotPoint(fixture, selection, { x: 0, y: 0, ...evidence.canvas }, 1);
  for (const item of values) {
    expect(Number(item.draw.text)).toBeGreaterThanOrEqual(0);
    expect(Number(item.draw.text)).toBeGreaterThanOrEqual(independent.minimum - 0.01);
    expect(Number(item.draw.text)).toBeLessThanOrEqual(independent.maximum + 0.01);
    expect(item.rect!.right).toBeLessThan(evidence.canvas.left + 54);
  }
  if (independent.minimum === 0)
    expect(values.some((item) => Number(item.draw.text) === 0)).toBe(true);
  for (const item of [...dates, ...values, ...names]) {
    expect(item.draw.rejection).toBeNull();
    expect(item.draw.global_alpha).toBe(1);
    const name = item.draw.text === '价格指数';
    expect(item.draw.fill_style.replace(/\s/g, '').toLowerCase()).toBe(
      name ? '#54555a' : '#66748a',
    );
    expect(item.draw.font).toMatch(name ? /(?:^|\s)12px(?:\s|\/|$)/ : /(?:^|\s)11px(?:\s|\/|$)/);
    expect(item.draw.canvas_width).toBe(evidence.canvas.backing_width);
    expect(item.draw.canvas_height).toBe(evidence.canvas.backing_height);
    expect(item.draw.css_width).toBe(evidence.canvas.width);
    expect(item.draw.css_height).toBe(evidence.canvas.height);
    expect(item.native_ink_pixels).toBeGreaterThan(3);
    expect(item.native_ink_span_x).toBeGreaterThan(item.draw.backing_bounds!.width * 0.7);
    expect(item.rect).not.toBeNull();
    const r = item.rect!;
    for (const value of Object.values(r)) expect(Number.isFinite(value)).toBe(true);
    expect(r.width).toBeGreaterThan(0);
    expect(r.height).toBeGreaterThan(0);
    expect(r.left).toBeGreaterThanOrEqual(Math.max(0, evidence.canvas.left) - 1);
    expect(r.right).toBeLessThanOrEqual(Math.min(evidence.client_width, evidence.canvas.right) + 1);
    expect(r.top).toBeGreaterThanOrEqual(Math.max(evidence.header_bottom, evidence.canvas.top) - 1);
    expect(r.bottom).toBeLessThanOrEqual(
      Math.min(evidence.viewport_height, evidence.canvas.bottom) + 1,
    );
  }
  for (const group of [[...dates, ...values, ...names]])
    for (let i = 0; i < group.length; i++)
      for (let j = i + 1; j < group.length; j++) {
        const a = group[i].rect!;
        const b = group[j].rect!;
        const overlaps =
          Math.min(a.right, b.right) - Math.max(a.left, b.left) > 0.5 &&
          Math.min(a.bottom, b.bottom) - Math.max(a.top, b.top) > 0.5;
        expect(overlaps).toBe(false);
      }
  await expect(chart.locator('.chart-window-heading time').nth(0)).toHaveAttribute(
    'datetime',
    expected.start,
  );
  await expect(chart.locator('.chart-window-heading time').nth(1)).toHaveAttribute(
    'datetime',
    expected.end,
  );
  await expect(chart.locator('.chart-window-heading small')).toHaveText(
    `${expected.count} / ${expected.total} 条`,
  );
  return {
    ...evidence,
    quiet,
    cross_year: crossYear,
    date_labels: dates.map((item) => item.draw.text),
    value_labels: values.map((item) => item.draw.text),
    independent_axis: { min: independent.minimum, max: independent.maximum },
  };
}

test('chart axis readability', async ({ page }, info) => {
  test.skip(process.env.LAICAI_CHART_AXIS_READABILITY_E2E !== '1');
  const started = new Date().toISOString();
  const service = await setup(page, { interactionProbe: false });
  await page.addInitScript(installAxisTextProbe);
  const fixture = service.fixture;
  const stages: { name: string; status: string; [key: string]: unknown }[] = [];
  const screenshots: Awaited<ReturnType<typeof shot>>[] = [];
  let completed = false;
  let evidenceError: unknown;
  let baseline: number | null = null;
  try {
    await page.goto(target, { waitUntil: 'domcontentloaded' });
    const chart = page.getByRole('region', { name: '日线走势', exact: true });
    await expect(chart.locator('canvas')).toHaveCount(1);
    expect(await page.evaluate(() => '__longHistory' in window)).toBe(false);
    expect(await page.evaluate(() => matchMedia('(prefers-reduced-motion: reduce)').matches)).toBe(
      false,
    );
    await chart.getByRole('button', { name: '全部已接入', exact: true }).click();
    await expect(chart.locator('.chart-window-heading time').nth(0)).toHaveAttribute(
      'datetime',
      fixture.dates[0],
    );
    baseline = service.plans.length;
    const originalQuote = await page.locator('.primary-price').innerText();
    await expect(page.locator('.primary-price .price-line > strong')).toContainText(
      Number(fixture.fullBars.at(-1)!.close).toFixed(3),
    );
    const plot = await chart.locator('.price-chart').elementHandle();
    const rawCanvas = await chart.locator('canvas').elementHandle();
    const N = fixture.dates.length;
    let selection: Selection = { start: 0, end: N - 1, mode: 'price' };
    const stage = async (name: string, afterSeq = 0) => {
      const row: (typeof stages)[number] = { name, status: 'started', selection: { ...selection } };
      stages.push(row);
      await page.mouse.move(0, 0);
      const geometry = await axisGeometry(chart, fixture, selection, afterSeq);
      row.geometry = geometry;
      expect(geometry.canvas.height).toBe(info.project.use.viewport!.width <= 639 ? 255 : 302);
      row.lifecycle = {
        original_plot_connected: await plot!.evaluate((node) => node.isConnected),
        original_raw_canvas_connected: await rawCanvas!.evaluate((node) => node.isConnected),
        current_canvas_id: geometry.snapshot.canvas_id,
      };
      expect((row.lifecycle as { original_plot_connected: boolean }).original_plot_connected).toBe(
        true,
      );
      expect(
        (row.lifecycle as { original_raw_canvas_connected: boolean }).original_raw_canvas_connected,
      ).toBe(selection.mode === 'price');
      row.full_window_caption = await chart.locator('.chart-window-heading').innerText();
      row.original_quote = originalQuote;
      row.current_quote = await page.locator('.primary-price').innerText();
      expect(row.current_quote).toBe(originalQuote);
      expect(service.plans.length - baseline!).toBe(0);
      if (selection.mode === 'index') {
        await expect(chart.locator('.chart-price-basis time')).toHaveAttribute(
          'datetime',
          fixture.dates[0],
        );
        await expect(chart.locator('.chart-price-basis')).toContainText('原价 2 CNY');
        await expect(chart.locator('.chart-price-basis')).toContainText(
          '未复权价格相对变化，不含分红、费用及持仓',
        );
        row.index_basis = await chart.locator('.chart-price-basis').innerText();
      } else await expect(chart.locator('.chart-price-basis')).toHaveCount(0);
      screenshots.push(await shot(page, info, name + '.png'));
      row.status = 'passed';
    };
    await stage('full-raw');
    await chart.getByRole('button', { name: '价格指数', exact: true }).click();
    selection = { ...selection, mode: 'index' };
    await expect(chart.getByRole('button', { name: '价格指数', exact: true })).toHaveAttribute(
      'aria-pressed',
      'true',
    );
    await expect.poll(() => rawCanvas!.evaluate((node) => node.isConnected)).toBe(false);
    const indexCanvas = await chart.locator('canvas').elementHandle();
    await stage('full-index');
    const beforeZoom = await chart
      .locator('canvas')
      .evaluate(
        (node) => (window as AxisTextWindow).__axisText.snapshot(node as HTMLCanvasElement).seq,
      );
    for (let i = 0; i < 5; i++) {
      await chart.getByRole('button', { name: '放大日线图', exact: true }).click();
      selection = zoom(selection, N, 'in');
      await expect(chart.locator('.chart-window-heading time').nth(0)).toHaveAttribute(
        'datetime',
        fixture.dates[selection.start],
      );
    }
    expect(fixture.dates[selection.start].slice(0, 4)).toBe(
      fixture.dates[selection.end].slice(0, 4),
    );
    expect(await indexCanvas!.evaluate((node) => node.isConnected)).toBe(true);
    await stage('same-year-index', beforeZoom);
    const beforeReset = await chart
      .locator('canvas')
      .evaluate(
        (node) => (window as AxisTextWindow).__axisText.snapshot(node as HTMLCanvasElement).seq,
      );
    await chart.getByRole('button', { name: '复位日线图到本区间', exact: true }).click();
    selection = { start: 0, end: N - 1, mode: 'index' };
    await expect(chart.locator('.chart-window-heading time').nth(0)).toHaveAttribute(
      'datetime',
      fixture.dates[0],
    );
    expect(await indexCanvas!.evaluate((node) => node.isConnected)).toBe(true);
    await stage('reset-full-index', beforeReset);
    const snapshot = await chart
      .locator('canvas')
      .evaluate((node) =>
        (window as AxisTextWindow).__axisText.snapshot(node as HTMLCanvasElement),
      );
    const clicks = snapshot.inputs.filter((input) => input.type === 'click');
    expect(clicks).toHaveLength(7);
    expect(clicks.every((input) => input.trusted)).toBe(true);
    expect(clicks.filter((input) => input.label === '放大日线图')).toHaveLength(5);
    expect(clicks.filter((input) => input.label === '价格指数')).toHaveLength(1);
    expect(clicks.filter((input) => input.label === '复位日线图到本区间')).toHaveLength(1);
    expect(service.plans.length - baseline).toBe(0);
    completed = true;
  } finally {
    await page
      .evaluate(() => (window as Partial<AxisTextWindow>).__axisText?.restore())
      .catch(() => undefined);
    try {
      await service.seal();
    } catch (error) {
      evidenceError = error;
    }
    const valid =
      completed && !evidenceError && info.status === 'passed' && info.errors.length === 0;
    const proof = {
      contract: 'chart-axis-readability/v1',
      status: valid ? 'passed' : 'failed',
      project: info.project.name,
      started_at: started,
      finished_at: new Date().toISOString(),
      browser_version: page.context().browser()?.version(),
      viewport: info.project.use.viewport,
      fixture: {
        note: fixture.note,
        instrument_id: ID,
        context: fixture.context,
        rows: fixture.fullBars.length,
        first: fixture.dates[0],
        last: fixture.dates.at(-1),
      },
      stages,
      screenshots,
      local_get_delta: baseline === null ? null : service.plans.length - baseline,
      assets: Object.fromEntries(service.assets),
      plans: service.plans,
      received: service.received,
      downloads: service.downloads,
      rejected: service.rejected,
      errors: service.errors,
      seal: { runner_status_at_seal: info.status, error_count: info.errors.length, completed },
      limits:
        'Closed synthetic five-year TEST ETF, not real source coverage. Geometry-only native fillText delegates before observing original TextMetrics and all four transformed glyph corners; maxWidth is rejected. Current-window date members, nonnegative axis labels, full glyph bounds, nonoverlap, native ink and canvas pixels are joined after a separately recorded quiet wait. These 16 stages and native controls are not part of the separate 160 interaction latency samples, compositor proof, HTTP cache performance or full PRD acceptance. One scale switch replaces only its renderer; five zooms/reset preserve that new canvas, original quote and parent-range index basis. No database, source IO or permission changes.',
    };
    const raw = Buffer.from(JSON.stringify(proof, null, 2) + '\n');
    expect(raw.length).toBeLessThanOrEqual(16 * 1024 * 1024);
    await writeFile(info.outputPath('proof.json'), raw, { flag: 'wx' });
  }
  if (evidenceError) throw evidenceError;
});
