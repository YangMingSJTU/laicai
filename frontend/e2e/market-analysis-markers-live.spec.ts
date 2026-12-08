import { createHash } from 'node:crypto';
import fs from 'node:fs/promises';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { expect, test, type Request } from '@playwright/test';
import {
  parseMarketAnalysisMarkers,
  type MarketAnalysisMarkers,
} from '../src/market/analysis-markers-api';
import {
  parseMarketSummaries,
  summaryMicros,
  type MarketSummaries,
} from '../src/market/market-summaries-api';
import { parseApiRuntime, type ApiRuntime } from '../src/platform/api-runtime';

const enabled =
  process.env.LAICAI_MARKET_ANALYSIS_MARKERS_LIVE === '1' &&
  process.env.LAICAI_E2E_DATABASE_ISOLATED === '1';
test.skip(
  !enabled,
  'Explicit normal analysis-marker service and isolated database opt-ins required',
);
test.use({ serviceWorkers: 'block' });
const ORIGIN = 'http://127.0.0.1:8046';
const repository = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '../..');
const target =
  '/?page=market&market_experiment_scope=real&market_experiment_instrument=XSHG%3A600519';
const MARKERS = '/api/v1/market-analysis-markers',
  QUOTES = '/api/v1/market-summaries',
  RUNTIME = '/api/v1/runtime',
  CATALOG = '/api/v1/instruments';
const STOCK = '/api/v1/instruments/XSHG:600519';
const requiredPaths = [MARKERS, QUOTES, RUNTIME, CATALOG];
const hash = (value: Buffer | string) => createHash('sha256').update(value).digest('hex');
type Manifest = {
  contract: 'market-analysis-markers-live/v1';
  api_origin: typeof ORIGIN;
  created_at: string;
  runtime: ApiRuntime;
  assets: Record<string, string>;
  markers: MarketAnalysisMarkers;
  quotes: MarketSummaries;
};
type RequestEvidence = { method: string; path: string; query: string; status: number | null };
type HttpEvidence = {
  path: string;
  query: string;
  status: number;
  requested_at: string;
  received_at: string;
  sha256: string;
  raw_base64: string;
  body: unknown;
};
const object = (value: unknown): value is Record<string, unknown> =>
  typeof value === 'object' && value !== null && !Array.isArray(value);
function validate(value: unknown): Manifest {
  expect(object(value)).toBe(true);
  expect(Object.keys(value as object).sort()).toEqual(
    ['contract', 'api_origin', 'created_at', 'runtime', 'assets', 'markers', 'quotes'].sort(),
  );
  const wire = value as Manifest;
  expect(wire.contract).toBe('market-analysis-markers-live/v1');
  expect(wire.api_origin).toBe(ORIGIN);
  expect(summaryMicros(wire.created_at)).not.toBeNull();
  expect(parseApiRuntime(wire.runtime)).toEqual(wire.runtime);
  expect(wire.runtime.schema_revision).toBe('0046_forward_simulation');
  expect(parseMarketAnalysisMarkers(wire.markers)).toEqual(wire.markers);
  expect(parseMarketSummaries(wire.quotes)).toEqual(wire.quotes);
  expect(summaryMicros(wire.markers.checked_at)!).toBeLessThanOrEqual(
    summaryMicros(wire.created_at)!,
  );
  expect(summaryMicros(wire.quotes.checked_at)!).toBeLessThanOrEqual(
    summaryMicros(wire.created_at)!,
  );
  expect(wire.markers.items.map((entry) => entry.registered_release_count)).toEqual([2, 0]);
  expect(wire.markers.items[0].fixed_ma).toEqual({
    state: 'not_collected',
    observation: null,
    quality: null,
  });
  expect(wire.markers.items[1].fixed_ma).toEqual({
    state: 'not_applicable',
    observation: null,
    quality: null,
  });
  expect(wire.quotes.items.map((entry) => entry.availability)).toEqual([
    'not_collected',
    'not_collected',
  ]);
  expect(wire.quotes.items.map((entry) => entry.quote)).toEqual([null, null]);
  expect(wire.markers.items.map((entry) => entry.instrument)).toEqual(
    wire.quotes.items.map((entry) => entry.instrument),
  );
  expect(object(wire.assets)).toBe(true);
  expect(Object.keys(wire.assets).length).toBeGreaterThan(0);
  expect(Object.keys(wire.assets).length).toBeLessThanOrEqual(128);
  expect(wire.assets['index.html']).toMatch(/^[a-f0-9]{64}$/);
  for (const [name, digest] of Object.entries(wire.assets)) {
    expect(name).toMatch(/^(?:index\.html|assets\/[A-Za-z0-9_-][A-Za-z0-9._-]*)$/);
    expect(name).not.toContain('..');
    expect(digest).toHaveLength(64);
    expect(digest).toMatch(/^[a-f0-9]{64}$/);
  }
  return wire;
}
function allowedApi(url: URL) {
  const name = decodeURIComponent(url.pathname);
  if (name === CATALOG) return url.search === '' || url.search === '?q=600519';
  if (
    [
      MARKERS,
      QUOTES,
      RUNTIME,
      '/api/v1/market-categories',
      '/api/v1/watchlist',
      `${STOCK}/overview`,
      `${STOCK}/stock-profile`,
      `${STOCK}/stock-profile-refresh`,
      `${STOCK}/stock-daily`,
      `${STOCK}/stock-daily-refresh`,
    ].includes(name)
  )
    return url.search === '';
  if (['/api/v1/system/scans', '/api/v1/system/incident-monitor'].includes(name))
    return url.search === '?scope=real';
  return name === '/api/v1/system/alerts' && url.search === '?scope=real&status=active&limit=20';
}

test('normal release metadata reaches the list without invented prices or a fixed observation', async ({
  page,
  browser,
}, info) => {
  const filename = process.env.LAICAI_MARKET_ANALYSIS_MARKERS_LIVE_MANIFEST!;
  expect(path.isAbsolute(filename)).toBe(true);
  expect(path.resolve(filename).startsWith(path.join(repository, 'artifacts') + path.sep)).toBe(
    true,
  );
  expect((await fs.stat(filename)).size).toBeLessThanOrEqual(256 * 1024);
  const raw = await fs.readFile(filename),
    manifestHash = hash(raw);
  expect(manifestHash).toBe(process.env.LAICAI_MARKET_ANALYSIS_MARKERS_LIVE_SHA256);
  const wire = validate(JSON.parse(raw.toString('utf8'))),
    started = new Date().toISOString();
  expect(summaryMicros(wire.created_at)!).toBeLessThanOrEqual(summaryMicros(started)!);
  const requests: RequestEvidence[] = [],
    responses: HttpEvidence[] = [],
    assets: Record<string, string> = {};
  const rejected: string[] = [],
    errors: string[] = [],
    pending: Promise<void>[] = [];
  const byRequest = new WeakMap<Request, { evidence: RequestEvidence; requested_at: string }>();
  page.on('request', (request) => {
    const url = new URL(request.url()),
      entry = {
        method: request.method(),
        path: decodeURIComponent(url.pathname),
        query: url.search,
        status: null,
      };
    requests.push(entry);
    byRequest.set(request, { evidence: entry, requested_at: new Date().toISOString() });
  });
  page.on('response', (response) => {
    const request = byRequest.get(response.request()),
      url = new URL(response.url());
    if (request) request.evidence.status = response.status();
    if (url.origin !== ORIGIN) return;
    const name = url.pathname === '/' ? 'index.html' : url.pathname.slice(1),
      decoded = decodeURIComponent(url.pathname);
    if (Object.hasOwn(wire.assets, name))
      pending.push(
        (async () => {
          try {
            expect(response.status()).toBe(200);
            const bytes = await response.body();
            expect(hash(bytes)).toBe(wire.assets[name]);
            assets[name] = hash(bytes);
          } catch {
            errors.push(`asset_digest:${name}`);
          }
        })(),
      );
    else if (requiredPaths.includes(decoded))
      pending.push(
        (async () => {
          try {
            expect(request).toBeDefined();
            expect(response.status()).toBe(200);
            expect(response.headers()['content-type']).toMatch(/^application\/json(?:\s*;|$)/i);
            expect(response.headers()['cache-control']).toBe('no-store');
            const bytes = await response.body();
            expect(bytes.length).toBeLessThanOrEqual(1_048_576);
            responses.push({
              path: decoded,
              query: url.search,
              status: response.status(),
              requested_at: request!.requested_at,
              received_at: new Date().toISOString(),
              sha256: hash(bytes),
              raw_base64: bytes.toString('base64'),
              body: JSON.parse(bytes.toString('utf8')),
            });
          } catch {
            errors.push(`public_http:${decoded}`);
          }
        })(),
      );
  });
  page.on('pageerror', () => errors.push('pageerror'));
  await page.routeWebSocket('**/*', (socket) => {
    rejected.push('WEBSOCKET');
    socket.close();
  });
  await page.route('**/*', async (route) => {
    const request = route.request(),
      url = new URL(request.url()),
      name = url.pathname === '/' ? 'index.html' : url.pathname.slice(1);
    const allowed =
      url.origin === ORIGIN &&
      request.method() === 'GET' &&
      (url.pathname.startsWith('/api/')
        ? allowedApi(url)
        : Object.hasOwn(wire.assets, name) &&
          (url.pathname === '/'
            ? url.search === new URL(target, ORIGIN).search
            : url.search === ''));
    if (!allowed) {
      rejected.push(`${request.method()} ${decodeURIComponent(url.pathname)}`);
      await route.abort('blockedbyclient');
    } else await route.continue();
  });
  await page.addInitScript(() => {
    localStorage.clear();
    sessionStorage.clear();
    sessionStorage.setItem('laicai.mode', '"real"');
  });
  await page.goto(target, { waitUntil: 'networkidle' });
  await expect(page.locator('.stock-market')).toBeVisible();
  const markerReads = () => requests.filter((entry) => entry.path === MARKERS),
    quoteReads = () => requests.filter((entry) => entry.path === QUOTES);
  expect(markerReads()).toHaveLength(0);
  expect(quoteReads()).toHaveLength(0);
  expect(requests.filter((entry) => entry.path === RUNTIME)).toHaveLength(0);
  await page.getByRole('button', { name: '预览设置', exact: true }).click();
  const runtimeResponse = page.waitForResponse(
    (response) => decodeURIComponent(new URL(response.url()).pathname) === RUNTIME,
  );
  await page.getByRole('button', { name: '核对API版本', exact: true }).click();
  expect((await runtimeResponse).status()).toBe(200);
  await expect(page.getByText('API结构版本一致', { exact: true })).toBeVisible();
  await page.getByRole('button', { name: '预览设置', exact: true }).click();
  const directory = page.getByRole('region', { name: '品种目录与自选', exact: true });
  await directory.getByRole('button', { name: '展开品种与自选', exact: true }).click();
  await expect(directory.locator('.catalog-quote-status')).toHaveAttribute('data-current', 'true');
  await expect(directory.locator('.catalog-analysis-status')).toHaveAttribute(
    'data-current',
    'true',
  );
  await Promise.all(pending);
  const original = (apiPath: string, query = '') => {
    const entry = responses.find((item) => item.path === apiPath && item.query === query);
    expect(entry).toBeDefined();
    return entry!;
  };
  const markers = parseMarketAnalysisMarkers(original(MARKERS).body),
    quotes = parseMarketSummaries(original(QUOTES).body),
    runtime = parseApiRuntime(original(RUNTIME).body),
    catalog = original(CATALOG).body;
  expect(markers.items).toEqual(wire.markers.items);
  expect(quotes.items).toEqual(wire.quotes.items);
  expect(runtime).toEqual(wire.runtime);
  for (const [value, apiPath] of [
    [markers, MARKERS],
    [quotes, QUOTES],
  ] as const) {
    expect(summaryMicros(value.checked_at)!).toBeGreaterThanOrEqual(summaryMicros(started)!);
    expect(summaryMicros(value.checked_at)!).toBeLessThanOrEqual(
      summaryMicros(original(apiPath).received_at)! + 999n,
    );
  }
  expect(object(catalog) && Array.isArray(catalog.items)).toBe(true);
  for (const item of markers.items) {
    const identity = (catalog as { items: Record<string, unknown>[] }).items.find(
      (entry) => entry.id === item.instrument.id,
    );
    expect(identity).toBeDefined();
    for (const [key, value] of Object.entries(item.instrument))
      expect(identity![key]).toEqual(value);
  }
  const rows = directory.locator('.catalog-results > li');
  await expect(rows).toHaveCount(2);
  await expect(directory.locator('.catalog-release-count')).toHaveText([
    '注册发布 2',
    '注册发布 0',
  ]);
  await expect(rows.nth(0).locator('.catalog-ma-marker')).toHaveText('固定 MA 尚无记录');
  await expect(rows.nth(1).locator('.catalog-ma-marker')).toHaveText('固定 MA 不适用');
  await expect(directory.locator('.catalog-quote-price')).toHaveCount(0);
  await expect(directory.locator('.catalog-quote-empty')).toHaveText(['—', '—']);
  expect(markerReads()).toHaveLength(1);
  expect(quoteReads()).toHaveLength(1);
  const layout = await directory.evaluate((element) => ({
    client_width: document.documentElement.clientWidth,
    scroll_width: document.documentElement.scrollWidth,
    stars: [...element.querySelectorAll('.watchlist-star')].map((node) => {
      const rect = node.getBoundingClientRect();
      return { width: rect.width, height: rect.height };
    }),
  }));
  expect(layout.scroll_width).toBeLessThanOrEqual(layout.client_width + 1);
  expect(layout.stars).toHaveLength(2);
  expect(layout.stars.every((rect) => rect.width >= 44 && rect.height >= 44)).toBe(true);
  expect(await directory.locator('.instrument-choice .watchlist-star').count()).toBe(0);
  const screenshots: Record<string, string> = {};
  await page.evaluate(() => scrollTo(0, 0));
  screenshots['normal.png'] = hash(
    await page.screenshot({ path: info.outputPath('normal.png'), animations: 'disabled' }),
  );
  const evidence = directory.locator('details.catalog-analysis-evidence'),
    previousUrl = page.url();
  await evidence.locator(':scope > summary').click();
  await expect(evidence).toHaveAttribute('open', '');
  await expect(evidence).toContainText('同一草稿的v1、v2分别计数');
  await expect(evidence).toContainText('固定MA不计入发布数量');
  const checked = evidence
    .locator('dl.catalog-quote-read-clock > div')
    .filter({ has: page.locator('dt').filter({ hasText: /^分析摘要核对$/ }) });
  await expect(checked).toHaveCount(1);
  await expect(checked.locator('dd > code')).toHaveText(markers.checked_at);
  for (const [index, item] of markers.items.entries()) {
    const section = evidence.getByRole('region', {
      name: `${item.instrument.name} 分析标记依据`,
      exact: true,
    });
    const count = section
      .locator('dl > div')
      .filter({ has: page.locator('dt').filter({ hasText: /^注册发布版本数$/ }) });
    await expect(count.locator('dd')).toHaveText(String(item.registered_release_count));
    await expect(section).toContainText(index === 0 ? '固定 MA 尚无记录' : '固定 MA 不适用');
    await expect(section.locator('code')).toHaveCount(0);
  }
  expect(page.url()).toBe(previousUrl);
  await evidence.scrollIntoViewIfNeeded();
  expect(
    await page.evaluate(
      () => document.documentElement.scrollWidth <= document.documentElement.clientWidth + 1,
    ),
  ).toBe(true);
  screenshots['evidence.png'] = hash(
    await page.screenshot({ path: info.outputPath('evidence.png'), animations: 'disabled' }),
  );
  await evidence.locator(':scope > summary').click();
  const search = directory.getByLabel('搜索代码或名称', { exact: true });
  await search.fill('600519');
  await expect(rows).toHaveCount(1);
  await expect(rows).toContainText('XSHG:600519');
  await search.fill('');
  await expect(rows).toHaveCount(2);
  expect(markerReads()).toHaveLength(1);
  expect(quoteReads()).toHaveLength(1);
  expect(new URL(page.url()).searchParams.get('market_experiment_scope')).toBe('real');
  expect(new URL(page.url()).searchParams.get('market_experiment_instrument')).toBe('XSHG:600519');
  await page.waitForLoadState('networkidle');
  await Promise.all(pending);
  expect(requests.every((entry) => entry.method === 'GET')).toBe(true);
  expect(
    requests
      .filter((entry) => requiredPaths.includes(entry.path))
      .every((entry) => entry.status === 200),
  ).toBe(true);
  expect(rejected).toEqual([]);
  expect(errors).toEqual([]);
  expect(assets['index.html']).toBe(wire.assets['index.html']);
  expect(Object.keys(assets).some((name) => name.endsWith('.js'))).toBe(true);
  expect(Object.keys(assets).some((name) => name.endsWith('.css'))).toBe(true);
  const http = Buffer.from(
    JSON.stringify({ contract: 'market-analysis-markers-live-http/v1', responses }) + '\n',
  );
  expect(http.length).toBeLessThanOrEqual(4 * 1024 * 1024);
  await fs.writeFile(info.outputPath('http-proof.json'), http, { flag: 'wx' });
  await fs.writeFile(
    info.outputPath('market-analysis-markers-live-proof.json'),
    JSON.stringify({
      contract: 'market-analysis-markers-live-proof/v1',
      project: info.project.name,
      manifest_sha256: manifestHash,
      started_at: started,
      finished_at: new Date().toISOString(),
      browser_version: browser.version(),
      viewport: page.viewportSize(),
      client_width: layout.client_width,
      markers,
      quotes,
      runtime,
      catalog,
      marker_gets: { cold: 0, initial: 1, after_filter: markerReads().length },
      assets,
      requests,
      screenshots,
      http_sha256: hash(http),
      layout,
      rejected,
      page_errors: errors,
    }) + '\n',
    { flag: 'wx' },
  );
});
