import { createHash } from 'node:crypto';
import { lstat, readFile, writeFile } from 'node:fs/promises';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import {
  expect,
  test,
  type CDPSession,
  type Page,
  type Request,
  type Response,
  type TestInfo,
} from '@playwright/test';
import {
  parseStockDaily,
  STOCK_DAILY_ID,
  type StockDailyReady,
} from '../src/market/stock-daily-api';
import { EXPECTED_API_SCHEMA, parseApiRuntime, type ApiRuntime } from '../src/platform/api-runtime';
import {
  cachedAssetRepresentationMatches,
  cachedAssetWithoutWire,
  type CachedAssetWitness,
} from './market-tcp-cache-witness';

const enabled =
  process.env.LAICAI_MARKET_TCP_BASELINE_E2E === '1' &&
  process.env.LAICAI_E2E_DATABASE_ISOLATED === '1';
test.skip(!enabled, 'Explicit owned normal market TCP opt-ins required');
const ORIGIN = 'http://127.0.0.1:8046';
const ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '../..');
const STOCK = `/api/v1/instruments/${STOCK_DAILY_ID}`;
const DAILY = `${STOCK}/stock-daily`;
const TARGET =
  ORIGIN + '/?page=market&market_experiment_scope=real&market_experiment_instrument=XSHG%3A600519';
const hash = (value: Buffer | string) => createHash('sha256').update(value).digest('hex');
const HEX = /^[a-f0-9]{64}$/;
const object = (value: unknown): value is Record<string, unknown> =>
  typeof value === 'object' && value !== null && !Array.isArray(value);
const exact = (value: unknown, keys: string[]) => {
  expect(object(value)).toBe(true);
  expect(Object.keys(value as object).sort()).toEqual([...keys].sort());
};
type Manifest = {
  contract: 'market-service-performance/v1';
  api_origin: typeof ORIGIN;
  created_at: string;
  runtime: ApiRuntime;
  assets: Record<string, string>;
  stock_daily: StockDailyReady;
  source_provenance: {
    kind: 'normal-stock-daily-cli-once';
    source_id: string;
    source_review_hash: string;
    evidence_digest: string;
  };
};
type Rect = {
  top: number;
  left: number;
  right: number;
  bottom: number;
  width: number;
  height: number;
};
type Metrics = {
  document_id: string;
  done: boolean;
  failure: string | null;
  time_origin: number;
  first_core_ms: number | null;
  first_curve_pixels_ms: number | null;
  chart_next_frame_ms: number | null;
  blue_pixels: number;
  raf_samples: number;
  reduced_motion: boolean;
  core_rectangle: Rect | null;
  chart_rectangle: Rect | null;
  chart_offscreen_at_ready: boolean | null;
  chart_partially_visible_at_ready: boolean | null;
  viewport: { width: number; client_width: number; height: number; scroll_y: number; dpr: number };
  navigation: Record<string, unknown> | null;
  resources: Record<string, unknown>[];
  paints: { name: string; startTime: number; duration: number }[];
  longtasks: { startTime: number; duration: number }[];
};
type Witness = typeof window & { __marketTcp: Metrics };
type NetworkRow = {
  request_id: string;
  url: string;
  method: string;
  request_timestamp: number | null;
  request_headers: Record<string, string>;
  response_status: number | null;
  wire_status: number | null;
  response_headers: Record<string, string>;
  wire_headers: Record<string, string>;
  served_from_cache: boolean;
  from_disk_cache: boolean;
  from_prefetch_cache: boolean;
  from_service_worker: boolean;
  has_extra_info: boolean;
  encoded_data_length: number | null;
  failed: boolean;
};
type Http = {
  id: number;
  path: string;
  query: string;
  method: string;
  requested_at: string;
  received_at: string | null;
  browser_status: number | null;
  wire_status: number | null;
  headers: Record<string, string>;
  capture: 'pending' | 'success_bytes' | 'cache_representation_bytes' | 'non_success_headers_only';
  sha256: string | null;
  raw_base64: string | null;
  bytes: number | null;
  cdp_request_id: string | null;
};
type DocumentEvidence = {
  contract: 'market-service-document/v1';
  cohort: 'cold' | 'primed_reload';
  number: number;
  status: 'passed' | 'failed';
  started_at: string;
  finished_at: string | null;
  href: string | null;
  metrics: Metrics | null;
  http: Http[];
  network: NetworkRow[];
  cache_observation: Record<string, number>;
  rejected: string[];
  page_errors: string[];
  request_failures: string[];
};
type Descriptor = { file: string; sha256: string };

async function ownedFile(filename: string, cap: number) {
  expect(path.isAbsolute(filename)).toBe(true);
  const resolved = path.resolve(filename);
  expect(resolved.startsWith(path.join(ROOT, 'artifacts') + path.sep)).toBe(true);
  for (let current = resolved; ; current = path.dirname(current)) {
    expect((await lstat(current)).isSymbolicLink()).toBe(false);
    if (path.dirname(current) === current) break;
  }
  const stat = await lstat(resolved);
  expect(stat.isFile()).toBe(true);
  expect(stat.size).toBeGreaterThan(0);
  expect(stat.size).toBeLessThanOrEqual(cap);
  const bytes = await readFile(resolved);
  expect(bytes.length).toBeGreaterThan(0);
  expect(bytes.length).toBeLessThanOrEqual(cap);
  return bytes;
}

async function manifest() {
  const bytes = await ownedFile(process.env.LAICAI_MARKET_TCP_BASELINE_MANIFEST!, 2 * 1024 * 1024);
  expect(hash(bytes)).toBe(process.env.LAICAI_MARKET_TCP_BASELINE_MANIFEST_SHA256);
  const value: unknown = JSON.parse(bytes.toString('utf8'));
  exact(value, [
    'contract',
    'api_origin',
    'created_at',
    'runtime',
    'assets',
    'stock_daily',
    'source_provenance',
  ]);
  const wire = value as Manifest;
  expect(wire.contract).toBe('market-service-performance/v1');
  expect(wire.api_origin).toBe(ORIGIN);
  expect(wire.created_at).toMatch(/^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(?:\.\d{1,6})?(?:Z|\+00:00)$/);
  expect(Date.parse(wire.created_at)).toBeLessThanOrEqual(Date.now());
  expect(parseApiRuntime(wire.runtime)).toEqual(wire.runtime);
  expect(wire.runtime.schema_revision).toBe(EXPECTED_API_SCHEMA);
  expect(Date.parse(wire.runtime.started_at)).toBeLessThanOrEqual(Date.parse(wire.created_at));
  expect(parseStockDaily(wire.stock_daily)).toEqual(wire.stock_daily);
  expect(wire.stock_daily.availability).toBe('ready');
  expect(wire.stock_daily.snapshot.fact.rows.length).toBeGreaterThan(1);
  exact(wire.source_provenance, ['kind', 'source_id', 'source_review_hash', 'evidence_digest']);
  expect(wire.source_provenance).toEqual({
    kind: 'normal-stock-daily-cli-once',
    source_id: wire.stock_daily.snapshot.fact.source_id,
    source_review_hash: wire.stock_daily.snapshot.fact.source_review_hash,
    evidence_digest: wire.stock_daily.receipt.evidence_digest,
  });
  expect(object(wire.assets)).toBe(true);
  expect(Object.keys(wire.assets).length).toBeGreaterThan(0);
  expect(Object.keys(wire.assets).length).toBeLessThanOrEqual(128);
  expect(wire.assets['index.html']).toMatch(HEX);
  for (const [name, digest] of Object.entries(wire.assets)) {
    expect(name).toMatch(/^(?:index\.html|assets\/[A-Za-z0-9_-][A-Za-z0-9._-]*)$/);
    expect(name).not.toContain('..');
    expect(digest).toMatch(HEX);
    const local = path.resolve(ROOT, 'frontend/dist', name);
    for (let current = local; ; current = path.dirname(current)) {
      expect((await lstat(current)).isSymbolicLink()).toBe(false);
      if (current === ROOT) break;
    }
    expect(hash(await readFile(local))).toBe(digest);
  }
  return { wire, digest: hash(bytes) };
}

const headers = (value: Record<string, unknown>) =>
  Object.fromEntries(
    Object.entries(value)
      .map(([key, val]) => [key.toLowerCase(), String(val)])
      .filter(([key]) =>
        [
          'cache-control',
          'content-type',
          'content-length',
          'content-encoding',
          'etag',
          'last-modified',
          'if-none-match',
          'if-modified-since',
          'pragma',
          'date',
          'age',
          'expires',
          'vary',
        ].includes(key),
      ),
  );

function marketLocation(url: URL) {
  const observation = [
    'market_observation_scope',
    'market_observation_instrument',
    'market_observation_kind',
  ];
  const legal = {
    page: 'market',
    market_experiment_scope: 'real',
    market_experiment_instrument: STOCK_DAILY_ID,
    market_observation_scope: 'real',
    market_observation_instrument: STOCK_DAILY_ID,
    market_observation_kind: 'fixed',
  };
  return (
    url.origin === ORIGIN &&
    url.pathname === '/' &&
    url.hash === '' &&
    [...url.searchParams].every(
      ([key, value]) =>
        Object.hasOwn(legal, key) &&
        legal[key as keyof typeof legal] === value &&
        url.searchParams.getAll(key).length === 1,
    ) &&
    url.searchParams.get('page') === 'market' &&
    url.searchParams.get('market_experiment_scope') === 'real' &&
    url.searchParams.get('market_experiment_instrument') === STOCK_DAILY_ID &&
    (!observation.some((key) => url.searchParams.has(key)) ||
      observation.every((key) => url.searchParams.has(key)))
  );
}

function allowed(url: URL, method: string, wire: Manifest) {
  if (url.origin !== ORIGIN || url.username || url.password || method !== 'GET') return false;
  if (url.pathname === '/') return marketLocation(url);
  if (Object.hasOwn(wire.assets, url.pathname.slice(1))) return url.search === '';
  const name = decodeURIComponent(url.pathname);
  if (
    [
      '/api/v1/instruments',
      '/api/v1/market-categories',
      '/api/v1/watchlist',
      '/api/v1/market-summaries',
      '/api/v1/market-analysis-markers',
      `${STOCK}/overview`,
      DAILY,
      `${STOCK}/stock-daily-refresh`,
      `${STOCK}/stock-profile`,
      `${STOCK}/stock-profile-refresh`,
    ].includes(name)
  )
    return url.search === '';
  if (['/api/v1/system/scans', '/api/v1/system/incident-monitor'].includes(name))
    return url.search === '?scope=real';
  return name === '/api/v1/system/alerts' && url.search === '?scope=real&status=active&limit=20';
}

async function installProbe(page: Page, wire: Manifest) {
  const last = wire.stock_daily.snapshot.fact.rows.at(-1)!;
  await page.addInitScript(
    ({ price, date }) => {
      // Presentation preference only; no fact, permission, cursor, cache or clock injection.
      localStorage.setItem('laicai.mode', '"real"');
      const value: Metrics = {
        document_id: crypto.randomUUID(),
        done: false,
        failure: null,
        time_origin: performance.timeOrigin,
        first_core_ms: null,
        first_curve_pixels_ms: null,
        chart_next_frame_ms: null,
        blue_pixels: 0,
        raf_samples: 0,
        reduced_motion: matchMedia('(prefers-reduced-motion: reduce)').matches,
        core_rectangle: null,
        chart_rectangle: null,
        chart_offscreen_at_ready: null,
        chart_partially_visible_at_ready: null,
        viewport: {
          width: innerWidth,
          client_width: document.documentElement?.clientWidth ?? 0,
          height: innerHeight,
          scroll_y: scrollY,
          dpr: devicePixelRatio,
        },
        navigation: null,
        resources: [],
        paints: [],
        longtasks: [],
      };
      (window as Witness).__marketTcp = value;
      const observers: PerformanceObserver[] = [];
      for (const type of ['paint', 'longtask']) {
        if (!PerformanceObserver.supportedEntryTypes.includes(type)) continue;
        const observer = new PerformanceObserver((list) => {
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
        });
        observer.observe({ type, buffered: true });
        observers.push(observer);
      }
      const rectangle = (node: Element): Rect => {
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
      const plain = (text: string) => {
        const [whole, fraction = ''] = text.replaceAll(',', '').split('.');
        const rest = fraction.replace(/0+$/, '');
        return whole + (rest ? '.' + rest : '');
      };
      const tick = () => {
        value.raf_samples++;
        value.viewport = {
          width: innerWidth,
          client_width: document.documentElement?.clientWidth ?? 0,
          height: innerHeight,
          scroll_y: scrollY,
          dpr: devicePixelRatio,
        };
        const root = document.querySelector(
          '.stock-market[data-market-reading-scope="real"][data-market-reading-instrument="XSHG:600519"]',
        );
        const quote = root?.querySelector('.real-quote') ?? null;
        const amount = quote?.querySelector('.stock-primary-price > strong');
        if (
          value.first_core_ms === null &&
          visible(root) &&
          visible(quote) &&
          visible(document.querySelector('.site-header')) &&
          amount &&
          plain(amount.textContent?.trim() ?? '') === plain(price) &&
          quote.textContent?.includes(date) &&
          quote.textContent.includes('元 / 股') &&
          quote.querySelector('h1')
        ) {
          value.first_core_ms = performance.now();
          value.core_rectangle = rectangle(quote);
        }
        const canvas = root?.querySelector('.price-chart canvas');
        if (value.first_curve_pixels_ms !== null && value.chart_next_frame_ms === null) {
          value.chart_next_frame_ms = performance.now();
        } else if (
          value.first_core_ms !== null &&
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
              const r = value.chart_rectangle;
              const intersects =
                r.top < innerHeight &&
                r.bottom > 0 &&
                r.left < value.viewport.client_width &&
                r.right > 0;
              value.chart_offscreen_at_ready = !intersects;
              value.chart_partially_visible_at_ready =
                intersects &&
                (r.top < 0 ||
                  r.bottom > innerHeight ||
                  r.left < 0 ||
                  r.right > value.viewport.client_width);
            }
          } catch {
            value.failure = 'CANVAS_READ_FAILED';
          }
        }
        if (value.chart_next_frame_ms !== null || value.failure || performance.now() >= 8000) {
          if (value.chart_next_frame_ms === null && !value.failure)
            value.failure = 'READINESS_DEADLINE_EXCEEDED';
          value.navigation = performance.getEntriesByType('navigation')[0]?.toJSON() ?? null;
          value.resources = performance.getEntriesByType('resource').map((entry) => entry.toJSON());
          value.done = true;
          observers.forEach((observer) => observer.disconnect());
          return;
        }
        requestAnimationFrame(tick);
      };
      requestAnimationFrame(tick);
    },
    { price: last.close, date: last.date },
  );
}

function observe(page: Page, session: CDPSession, wire: Manifest) {
  let current: DocumentEvidence | null = null;
  const byRequest = new WeakMap<Request, { row: Http; document: DocumentEvidence; url: string }>();
  const handles = new Map<Http, { row: Http; response: Response; url: string }>();
  const inflight = new Set<Request>();
  const network = new Map<string, NetworkRow>();
  const owners = new Map<string, DocumentEvidence>();
  const representations = new Map<string, { sha256: string; etag: string | null }>();
  const rowFor = (requestId: string) => {
    let row = network.get(requestId);
    if (!row) {
      row = {
        request_id: requestId,
        url: '',
        method: '',
        request_timestamp: null,
        request_headers: {},
        response_status: null,
        wire_status: null,
        response_headers: {},
        wire_headers: {},
        served_from_cache: false,
        from_disk_cache: false,
        from_prefetch_cache: false,
        from_service_worker: false,
        has_extra_info: false,
        encoded_data_length: null,
        failed: false,
      };
      network.set(requestId, row);
    }
    return row;
  };
  session.on('Network.requestWillBeSent', (event) => {
    if (!current) return;
    const row = rowFor(event.requestId);
    row.url = event.request.url;
    row.method = event.request.method;
    row.request_timestamp = event.timestamp;
    row.request_headers = { ...row.request_headers, ...headers(event.request.headers) };
    if (!owners.has(event.requestId)) {
      owners.set(event.requestId, current);
      current.network.push(row);
    }
    if (event.redirectResponse) current.rejected.push('REDIRECT_OBSERVED');
  });
  session.on('Network.requestWillBeSentExtraInfo', (event) => {
    if (current) Object.assign(rowFor(event.requestId).request_headers, headers(event.headers));
  });
  session.on('Network.responseReceived', (event) => {
    if (!current) return;
    Object.assign(rowFor(event.requestId), {
      response_status: event.response.status,
      response_headers: headers(event.response.headers),
      from_disk_cache: !!event.response.fromDiskCache,
      from_prefetch_cache: !!event.response.fromPrefetchCache,
      from_service_worker: !!event.response.fromServiceWorker,
      has_extra_info: event.hasExtraInfo,
    });
  });
  session.on('Network.responseReceivedExtraInfo', (event) => {
    if (current)
      Object.assign(rowFor(event.requestId), {
        wire_status: event.statusCode,
        wire_headers: headers(event.headers),
      });
  });
  session.on('Network.requestServedFromCache', (event) => {
    if (current) rowFor(event.requestId).served_from_cache = true;
  });
  session.on('Network.loadingFinished', (event) => {
    if (current) rowFor(event.requestId).encoded_data_length = event.encodedDataLength;
  });
  session.on('Network.loadingFailed', (event) => {
    if (current) rowFor(event.requestId).failed = true;
  });
  page.on('request', (request) => {
    if (!current) return;
    const url = new URL(request.url());
    const row: Http = {
      id: current.http.length + 1,
      path: decodeURIComponent(url.pathname),
      query: url.search,
      method: request.method(),
      requested_at: new Date().toISOString(),
      received_at: null,
      browser_status: null,
      wire_status: null,
      headers: {},
      capture: 'pending',
      sha256: null,
      raw_base64: null,
      bytes: null,
      cdp_request_id: null,
    };
    current.http.push(row);
    byRequest.set(request, { row, document: current, url: request.url() });
    inflight.add(request);
    if (!allowed(url, request.method(), wire))
      current.rejected.push('UNKNOWN_REQUEST:' + row.method + ':' + row.path.slice(0, 200));
    if (current.http.length > 128) current.rejected.push('REQUEST_CAP_EXCEEDED');
  });
  page.on('response', (response) => {
    if (!current) return;
    const entry = byRequest.get(response.request());
    if (!entry) {
      current.rejected.push('UNBOUND_RESPONSE');
      return;
    }
    entry.row.browser_status = response.status();
    entry.row.received_at = new Date().toISOString();
    entry.row.headers = headers(response.headers());
    handles.set(entry.row, { row: entry.row, response, url: entry.url });
  });
  page.on('requestfinished', (request) => inflight.delete(request));
  page.on('requestfailed', (request) => {
    inflight.delete(request);
    const entry = byRequest.get(request);
    if (entry)
      entry.document.request_failures.push(
        'REQUEST_FAILED:' + (byRequest.get(request)?.row.path ?? 'unbound'),
      );
  });
  page.on('pageerror', () => current?.page_errors.push('PAGE_SCRIPT_ERROR'));
  page.on('websocket', () => current?.rejected.push('WEBSOCKET_OBSERVED_NOT_INTERCEPTED'));
  const snapshot = (value: DocumentEvidence) => {
    value.cache_observation = {
      wire_304: value.network.filter((row) => row.wire_status === 304).length,
      served_from_cache: value.network.filter((row) => row.served_from_cache).length,
      from_disk_cache: value.network.filter((row) => row.from_disk_cache).length,
      from_service_worker: value.network.filter((row) => row.from_service_worker).length,
      cache_evidence_assets: value.network.filter(
        (row) =>
          row.url.includes('/assets/') &&
          (row.wire_status === 304 || row.served_from_cache || row.from_disk_cache),
      ).length,
    };
    value.finished_at = new Date().toISOString();
  };
  return {
    snapshot,
    start(cohort: DocumentEvidence['cohort'], number: number) {
      expect(inflight.size).toBe(0);
      current = {
        contract: 'market-service-document/v1',
        cohort,
        number,
        status: 'failed',
        started_at: new Date().toISOString(),
        finished_at: null,
        href: null,
        metrics: null,
        http: [],
        network: [],
        cache_observation: {},
        rejected: [],
        page_errors: [],
        request_failures: [],
      };
      return current;
    },
    async finish(value: DocumentEvidence) {
      await expect.poll(() => inflight.size).toBe(0);
      const used = new Set<string>();
      const matched = new Map<Http, NetworkRow>();
      const httpForNetwork = new Map<NetworkRow, Http>();
      const stagedCold = new Map<string, { sha256: string; etag: string | null }>();
      // Match repeated URLs by original request order, not response completion order.
      for (const row of value.http) {
        const handle = handles.get(row);
        expect(handle).toBeDefined();
        const matching = value.network.find(
          (row) =>
            row.url === handle!.url &&
            row.method === handle!.row.method &&
            !used.has(row.request_id),
        );
        expect(matching).toBeDefined();
        used.add(matching!.request_id);
        matched.set(row, matching!);
        httpForNetwork.set(matching!, row);
        row.cdp_request_id = matching!.request_id;
      }
      const cacheWitness = (matching: NetworkRow): CachedAssetWitness => {
        const name = new URL(matching.url).pathname.slice(1);
        return {
          ...matching,
          cohort: value.cohort,
          browser_status: httpForNetwork.get(matching)?.browser_status ?? null,
          manifest_assets: wire.assets,
          prior_cold_sha256: representations.get(name)?.sha256,
        };
      };
      // ExtraInfo may precede/follow responseReceived. Chromium cached assets can
      // erroneously advertise hasExtraInfo (also handled by Playwright's
      // ResponseExtraInfoTracker, Chromium issue 1340398). Only a completed,
      // explicitly cached manifest asset bound to this pair's real cold body
      // may lack it; preserve wire_status=null and verify its current body below.
      await expect
        .poll(() =>
          value.network.every(
            (row) =>
              !(row.has_extra_info || row.served_from_cache) ||
              row.wire_status !== null ||
              cachedAssetWithoutWire(cacheWitness(row)),
          ),
        )
        .toBe(true);
      value.href = page.url();
      const actual = new URL(value.href);
      expect(marketLocation(actual)).toBe(true);
      let totalBytes = 0;
      for (const row of value.http) {
        const handle = handles.get(row)!;
        const matching = matched.get(row)!;
        row.wire_status = matching!.wire_status;
        expect(matching!.from_service_worker).toBe(false);
        expect(allowed(new URL(handle!.url), row.method, wire)).toBe(true);
        if (row.path.startsWith('/api/')) {
          expect(row.headers['cache-control']).toBe('no-store');
          expect(row.wire_status).not.toBe(304);
          expect(
            matching!.served_from_cache ||
              matching!.from_disk_cache ||
              matching!.from_prefetch_cache,
          ).toBe(false);
        }
        if ((row.wire_status !== null && row.wire_status >= 300) || !handle!.response.ok()) {
          row.capture = 'non_success_headers_only';
          const status = row.wire_status ?? row.browser_status;
          if (status === 304) {
            expect(value.cohort).toBe('primed_reload');
            const name = row.path === '/' ? 'index.html' : row.path.slice(1);
            const previous = representations.get(name);
            expect(previous?.sha256).toBe(wire.assets[name]);
            expect(previous?.etag).toBeTruthy();
            expect(matching!.wire_headers.etag ?? row.headers.etag).toBe(previous!.etag);
            expect(matching!.request_headers['if-none-match']?.includes(previous!.etag!)).toBe(
              true,
            );
          } else {
            expect(
              [
                `${STOCK}/stock-profile`,
                `${STOCK}/stock-profile-refresh`,
                `${STOCK}/overview`,
                `${STOCK}/stock-daily-refresh`,
                '/api/v1/system/scans',
                '/api/v1/system/incident-monitor',
                '/api/v1/system/alerts',
              ].includes(row.path) && [403, 404, 503].includes(status!),
            ).toBe(true);
          }
          continue;
        }
        const bytes = await handle!.response.body();
        totalBytes += bytes.length;
        expect(bytes.length).toBeLessThanOrEqual(4 * 1024 * 1024);
        expect(totalBytes).toBeLessThanOrEqual(8 * 1024 * 1024);
        row.capture =
          matching!.served_from_cache || matching!.from_disk_cache || matching!.from_prefetch_cache
            ? 'cache_representation_bytes'
            : 'success_bytes';
        row.sha256 = hash(bytes);
        row.raw_base64 = bytes.toString('base64');
        row.bytes = bytes.length;
        if ((matching.has_extra_info || matching.served_from_cache) && row.wire_status === null)
          expect(cachedAssetRepresentationMatches(cacheWitness(matching), row.sha256)).toBe(true);
        if (row.path.startsWith('/api/')) {
          expect(row.browser_status).toBe(200);
          expect(row.headers['content-type']).toMatch(/^application\/json(?:\s*;|$)/i);
          expect(row.headers['cache-control']).toBe('no-store');
          expect(
            matching!.served_from_cache ||
              matching!.from_disk_cache ||
              matching!.from_prefetch_cache,
          ).toBe(false);
          if (row.path === DAILY) {
            const daily = parseStockDaily(JSON.parse(bytes.toString('utf8')));
            expect(daily.availability).toBe('ready');
            expect(daily.snapshot).toEqual(wire.stock_daily.snapshot);
            expect(daily.receipt).toEqual(wire.stock_daily.receipt);
          }
          if (row.path === '/api/v1/instruments') {
            const catalog = JSON.parse(bytes.toString('utf8'));
            expect(catalog.items.some((item: { id: string }) => item.id === STOCK_DAILY_ID)).toBe(
              true,
            );
          }
        } else {
          const name = row.path === '/' ? 'index.html' : row.path.slice(1);
          expect(row.sha256).toBe(wire.assets[name]);
          // A warm representation never replaces the prior real cold-byte witness.
          if (value.cohort === 'cold' && row.capture === 'success_bytes' && row.wire_status === 200)
            stagedCold.set(name, { sha256: row.sha256, etag: row.headers.etag ?? null });
        }
      }
      expect(value.http.filter((row) => row.path === DAILY)).toHaveLength(1);
      expect(value.http.find((row) => row.path === DAILY)?.sha256).toMatch(HEX);
      expect(value.http.filter((row) => row.path === '/api/v1/instruments')).toHaveLength(1);
      expect(value.http.find((row) => row.path === '/api/v1/instruments')?.sha256).toMatch(HEX);
      expect(value.http.every((row) => row.capture !== 'pending')).toBe(true);
      expect(value.network.length).toBeLessThanOrEqual(256);
      snapshot(value);
      expect(value.rejected).toEqual([]);
      expect(value.page_errors).toEqual([]);
      expect(value.request_failures).toEqual([]);
      // Only a completely admitted cold document can prime this pair's witness.
      for (const [name, representation] of stagedCold) representations.set(name, representation);
      value.status = 'passed';
    },
  };
}

async function save(info: TestInfo, file: string, value: unknown): Promise<Descriptor> {
  const bytes = Buffer.from(JSON.stringify(value, null, 2) + '\n');
  expect(bytes.length).toBeLessThanOrEqual(16 * 1024 * 1024);
  await writeFile(info.outputPath(file), bytes, { flag: 'wx' });
  return { file, sha256: hash(bytes) };
}

test('stock tcp', async ({ browser, request }, info) => {
  const started = new Date().toISOString();
  const { wire, digest } = await manifest();
  // Genuine bootstrap HTTP, before any timed document. No asset prefetch or synthetic response.
  const runtimeResponse = await request.get(ORIGIN + '/api/v1/runtime', { maxRedirects: 0 });
  expect(runtimeResponse.status()).toBe(200);
  expect(runtimeResponse.headers()['cache-control']).toBe('no-store');
  expect(runtimeResponse.headers()['content-type']).toMatch(/^application\/json(?:\s*;|$)/i);
  const runtimeBytes = await runtimeResponse.body();
  expect(runtimeBytes.length).toBeLessThanOrEqual(16 * 1024);
  expect(parseApiRuntime(JSON.parse(runtimeBytes.toString('utf8')))).toEqual(wire.runtime);
  const bootstrap = {
    path: '/api/v1/runtime',
    status: 200,
    headers: headers(runtimeResponse.headers()),
    sha256: hash(runtimeBytes),
    raw_base64: runtimeBytes.toString('base64'),
  };
  const samples: { number: number; cold: Descriptor | null; primed_reload: Descriptor | null }[] =
    [];
  const screenshots: {
    name: string;
    sha256: string;
    bytes: number;
    width: number;
    height: number;
  }[] = [];
  const documents: DocumentEvidence[] = [];
  const errors: string[] = [];
  let completed = false;
  try {
    for (let number = 1; number <= 5; number++) {
      const pair = {
        number,
        cold: null as Descriptor | null,
        primed_reload: null as Descriptor | null,
      };
      samples.push(pair);
      const context = await browser.newContext({
        viewport: info.project.use.viewport,
        hasTouch: !!info.project.use.hasTouch,
        locale: 'zh-CN',
        serviceWorkers: 'block',
      });
      try {
        const page = await context.newPage();
        const session = await context.newCDPSession(page);
        const observer = observe(page, session, wire);
        await session.send('Network.enable');
        await installProbe(page, wire);
        for (const cohort of ['cold', 'primed_reload'] as const) {
          const evidence = observer.start(cohort, number);
          documents.push(evidence);
          const file = `${cohort === 'cold' ? 'c' : 'w'}${number}.json`;
          try {
            if (cohort === 'cold') await page.goto(TARGET, { waitUntil: 'domcontentloaded' });
            else await page.reload({ waitUntil: 'domcontentloaded' });
            await page.waitForFunction(() => (window as Witness).__marketTcp?.done, undefined, {
              timeout: 10_000,
            });
            evidence.metrics = await page.evaluate(() => (window as Witness).__marketTcp);
            const metrics = evidence.metrics;
            expect(metrics.failure).toBeNull();
            expect(metrics.reduced_motion).toBe(false);
            expect(metrics.first_core_ms).toBeGreaterThan(0);
            expect(metrics.first_curve_pixels_ms).toBeGreaterThanOrEqual(metrics.first_core_ms!);
            expect(metrics.chart_next_frame_ms).toBeGreaterThanOrEqual(
              metrics.first_curve_pixels_ms!,
            );
            expect(metrics.chart_next_frame_ms).toBeLessThan(8000);
            expect(metrics.blue_pixels).toBeGreaterThan(30);
            expect(metrics.navigation?.type).toBe(cohort === 'cold' ? 'navigate' : 'reload');
            expect(metrics.viewport.client_width).toBeGreaterThan(0);
            // Natural reload may restore its existing entry; this flow never intentionally scrolls.
            expect(metrics.viewport.scroll_y).toBe(0);
            await observer.finish(evidence);
            if (number === 1) {
              // Visual-only grace after readiness AND body sealing. This neither
              // changes native metrics nor claims ECharts/compositor settlement.
              await page.evaluate(async () => {
                const first = (window as Witness).__marketTcp.first_curve_pixels_ms!;
                while (performance.now() < first + 180)
                  await new Promise<void>((resolve) => requestAnimationFrame(() => resolve()));
                for (let frame = 0; frame < 2; frame++)
                  await new Promise<void>((resolve) => requestAnimationFrame(() => resolve()));
              });
              const name = cohort === 'cold' ? 'c1.png' : 'w1.png';
              const png = await page.screenshot({ path: info.outputPath(name) });
              screenshots.push({
                name,
                sha256: hash(png),
                bytes: png.length,
                width: png.readUInt32BE(16),
                height: png.readUInt32BE(20),
              });
            }
          } finally {
            observer.snapshot(evidence);
            if (!evidence.metrics)
              try {
                evidence.metrics = await page.evaluate(
                  () => (window as Partial<Witness>).__marketTcp ?? null,
                );
              } catch {
                /* Missing probe remains null. */
              }
            pair[cohort] = await save(info, file, evidence);
          }
        }
      } finally {
        await context.close();
      }
    }
    expect(documents).toHaveLength(10);
    expect(new Set(documents.map((doc) => doc.metrics?.document_id)).size).toBe(10);
    expect(new Set(documents.map((doc) => doc.metrics?.time_origin)).size).toBe(10);
    expect(documents.every((doc) => doc.status === 'passed')).toBe(true);
    expect(screenshots).toHaveLength(2);
    completed = true;
  } catch (error) {
    errors.push('BASELINE_ASSERTION_FAILED');
    throw error;
  } finally {
    const valid = completed && info.status === 'passed' && info.errors.length === 0;
    const quantile = (
      cohort: DocumentEvidence['cohort'],
      key: 'first_core_ms' | 'first_curve_pixels_ms' | 'chart_next_frame_ms',
    ) => {
      if (!valid) return null;
      const values = documents
        .filter((doc) => doc.cohort === cohort)
        .map((doc) => doc.metrics![key]!)
        .sort((a, b) => a - b);
      return {
        count: 5,
        median_ms: values[2],
        p95_nearest_rank: 5,
        p95_ms: values[4],
        all_within_3s: values.every((value) => value <= 3000),
      };
    };
    await save(info, 'market-tcp-baseline-proof.json', {
      contract: 'market-service-browser-proof/v1',
      status: valid ? 'passed' : 'failed',
      project: info.project.name,
      manifest_sha256: digest,
      browser_version: browser.version(),
      viewport: info.project.use.viewport,
      started_at: started,
      finished_at: new Date().toISOString(),
      runtime: wire.runtime,
      bootstrap,
      assets: wire.assets,
      samples,
      screenshots,
      summary: Object.fromEntries(
        (['cold', 'primed_reload'] as const).map((cohort) => [
          cohort,
          {
            core: quantile(cohort, 'first_core_ms'),
            first_curve: quantile(cohort, 'first_curve_pixels_ms'),
            next_frame: quantile(cohort, 'chart_next_frame_ms'),
            documents_with_cache_witness: documents.filter(
              (doc) => doc.cohort === cohort && doc.cache_observation.cache_evidence_assets > 0,
            ).length,
          },
        ]),
      ),
      rejected: documents.flatMap((doc) => doc.rejected),
      page_errors: documents.flatMap((doc) => doc.page_errors),
      request_failures: [...errors, ...documents.flatMap((doc) => doc.request_failures)],
      limits:
        "Normal owned8046 TCP/actual saved stock only; passive observers, no routing/interception, no cache override, native clocks, default animation. Primed reload is not automatically a cache hit. Explicit cached static assets may have unavailable wire status: their current representation body SHA must equal this pair's real cold body and manifest; null is never relabeled as wire200/304. API no-store still rereads and rejects cache/304. First pixels/next rAF are not animation settlement, compositor presentation, OS/DB cold-start, reference-resource/scale or the full PRD cached-page SLA. Two representative PNGs follow timed end/body sealing and >=180ms plus two native-rAF visual grace, not a settlement assertion. Unknown IO is observed and fails, not claimed prevented. Natural viewport may leave chart offscreen.",
      seal: {
        runner_status_at_seal: info.status,
        error_count: info.errors.length,
        body_assertions_completed: completed,
      },
    });
  }
});
