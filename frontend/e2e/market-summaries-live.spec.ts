import { createHash } from 'node:crypto';
import fs from 'node:fs/promises';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { expect, test, type Request } from '@playwright/test';
import {
  parseMarketSummaries,
  summaryMicros,
  type MarketSummaries,
} from '../src/market/market-summaries-api';
import { summaryComparison, summaryPrice } from '../src/market/market-summaries-format';
import { parseStockDaily, type StockDailyReady } from '../src/market/stock-daily-api';
import { parseApiRuntime, type ApiRuntime } from '../src/platform/api-runtime';

const enabled =
  process.env.LAICAI_MARKET_SUMMARIES_LIVE === '1' &&
  process.env.LAICAI_E2E_DATABASE_ISOLATED === '1' &&
  process.env.LAICAI_STOCK_DAILY_SOURCE_LIVE === '1';
test.skip(
  !enabled,
  'Explicit owned source, isolated database and summary browser opt-ins required',
);
test.use({ serviceWorkers: 'block' });
const ORIGIN = 'http://127.0.0.1:8045';
const repository = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '../..');
const target =
  '/?page=market&market_experiment_scope=real&market_experiment_instrument=XSHG%3A600519';
const stockPath = '/api/v1/instruments/XSHG:600519';
const summaryPath = '/api/v1/market-summaries';
const dailyPath = `${stockPath}/stock-daily`;
const runtimePath = '/api/v1/runtime';
const catalogPath = '/api/v1/instruments';
const requiredPaths = [summaryPath, dailyPath, runtimePath, catalogPath];
const hash = (value: Buffer | string) => createHash('sha256').update(value).digest('hex');
type Manifest = {
  contract: 'market-summaries-live/v1';
  api_origin: typeof ORIGIN;
  created_at: string;
  runtime: ApiRuntime;
  assets: Record<string, string>;
  daily: StockDailyReady;
  summary: MarketSummaries;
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
function exact(value: unknown, keys: string[]) {
  expect(object(value)).toBe(true);
  expect(Object.keys(value as object).sort()).toEqual([...keys].sort());
}
function validate(value: unknown): Manifest {
  exact(value, ['contract', 'api_origin', 'created_at', 'runtime', 'assets', 'daily', 'summary']);
  const wire = value as Manifest;
  expect(wire.contract).toBe('market-summaries-live/v1');
  expect(wire.api_origin).toBe(ORIGIN);
  expect(summaryMicros(wire.created_at)).not.toBeNull();
  expect(parseApiRuntime(wire.runtime)).toEqual(wire.runtime);
  expect(wire.runtime.schema_revision).toBe('0046_forward_simulation');
  expect(parseStockDaily(wire.daily)).toEqual(wire.daily);
  expect(wire.daily.availability).toBe('ready');
  expect(parseMarketSummaries(wire.summary)).toEqual(wire.summary);
  expect(summaryMicros(wire.summary.checked_at)!).toBeLessThanOrEqual(
    summaryMicros(wire.created_at)!,
  );
  expect(summaryMicros(wire.daily.receipt.recorded_at)!).toBeLessThanOrEqual(
    summaryMicros(wire.created_at)!,
  );
  expect(object(wire.assets)).toBe(true);
  expect(Object.keys(wire.assets).length).toBeGreaterThan(0);
  expect(Object.keys(wire.assets).length).toBeLessThanOrEqual(128);
  expect(wire.assets['index.html']).toMatch(/^[a-f0-9]{64}$/);
  for (const [name, digest] of Object.entries(wire.assets)) {
    expect(name).toMatch(/^(?:index\.html|assets\/[A-Za-z0-9_-][A-Za-z0-9._-]*)$/);
    expect(name).not.toContain('..');
    expect(digest).toMatch(/^[a-f0-9]{64}$/);
  }
  const etf = wire.summary.items[0],
    stock = wire.summary.items[1],
    latest = wire.daily.snapshot.fact.rows.at(-1)!;
  expect(etf.instrument.id).toBe('XSHG:510300');
  expect(etf.availability).toBe('not_collected');
  expect(etf.quote).toBeNull();
  expect(stock.instrument.id).toBe('XSHG:600519');
  expect(stock.availability).toBe('ready');
  expect(stock.quote!.price).toBe(latest.close);
  expect(stock.quote!.trading_date).toBe(latest.date);
  expect(stock.quote!.received_at).toBe(wire.daily.receipt.completed_at);
  expect(stock.quote!.recorded_at).toBe(wire.daily.receipt.recorded_at);
  expect(stock.quote!.source_published_at).toBeNull();
  expect(stock.quote!.completed_at).toBeNull();
  expect(stock.quote!.comparison!.reference_price).toBe(latest.preclose);
  expect(stock.quote!.anchors).toEqual({
    kind: 'stock_daily_receipt',
    snapshot_id: wire.daily.snapshot.id,
    receipt_id: wire.daily.receipt.id,
    receipt_ordinal: wire.daily.receipt.ordinal,
    row_hash: latest.raw_hash,
  });
  return wire;
}
function allowedApi(url: URL) {
  const name = decodeURIComponent(url.pathname);
  if (name === catalogPath) return url.search === '' || url.search === '?q=600519';
  if (
    [
      summaryPath,
      runtimePath,
      '/api/v1/market-categories',
      '/api/v1/watchlist',
      `${stockPath}/overview`,
      `${stockPath}/stock-profile`,
      `${stockPath}/stock-profile-refresh`,
      dailyPath,
      `${stockPath}/stock-daily-refresh`,
    ].includes(name)
  )
    return url.search === '';
  if (['/api/v1/system/scans', '/api/v1/system/incident-monitor'].includes(name))
    return url.search === '?scope=real';
  return name === '/api/v1/system/alerts' && url.search === '?scope=real&status=active&limit=20';
}

test('normal source-derived stock summary stays bound to saved daily facts on one page', async ({
  page,
  browser,
}, info) => {
  const filename = process.env.LAICAI_MARKET_SUMMARIES_LIVE_MANIFEST!;
  expect(path.isAbsolute(filename)).toBe(true);
  expect(path.resolve(filename).startsWith(path.join(repository, 'artifacts') + path.sep)).toBe(
    true,
  );
  expect((await fs.stat(filename)).size).toBeLessThanOrEqual(256 * 1024);
  const raw = await fs.readFile(filename),
    manifestHash = hash(raw);
  expect(manifestHash).toBe(process.env.LAICAI_MARKET_SUMMARIES_LIVE_MANIFEST_SHA256);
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
    const name = url.pathname === '/' ? 'index.html' : url.pathname.slice(1),
      decoded = decodeURIComponent(url.pathname);
    if (url.origin !== ORIGIN) return;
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
  const dailyResponse = page.waitForResponse(
    (response) => decodeURIComponent(new URL(response.url()).pathname) === dailyPath,
  );
  await page.goto(target, { waitUntil: 'networkidle' });
  expect((await dailyResponse).status()).toBe(200);
  await expect(page.locator('.stock-market')).toBeVisible();
  const summaryReads = () => requests.filter((entry) => entry.path === summaryPath);
  expect(summaryReads()).toHaveLength(0);
  expect(requests.filter((entry) => entry.path === runtimePath)).toHaveLength(0);
  await page.getByRole('button', { name: '预览设置', exact: true }).click();
  const runtimeResponse = page.waitForResponse(
    (response) => decodeURIComponent(new URL(response.url()).pathname) === runtimePath,
  );
  await page.getByRole('button', { name: '核对API版本', exact: true }).click();
  expect((await runtimeResponse).status()).toBe(200);
  await expect(page.getByText('API结构版本一致', { exact: true })).toBeVisible();
  await page.getByRole('button', { name: '预览设置', exact: true }).click();
  const directory = page.getByRole('region', { name: '品种目录与自选', exact: true });
  const summaryResponse = page.waitForResponse(
    (response) => decodeURIComponent(new URL(response.url()).pathname) === summaryPath,
  );
  await directory.getByRole('button', { name: '展开品种与自选', exact: true }).click();
  expect((await summaryResponse).status()).toBe(200);
  await expect(directory.locator('.catalog-quote-status')).toHaveAttribute('data-current', 'true');
  await Promise.all(pending);
  const original = (apiPath: string, query = '') => {
    const found = responses.find((entry) => entry.path === apiPath && entry.query === query);
    expect(found).toBeDefined();
    return found!;
  };
  const actualSummary = parseMarketSummaries(original(summaryPath).body),
    actualDaily = parseStockDaily(original(dailyPath).body),
    actualRuntime = parseApiRuntime(original(runtimePath).body),
    catalog = original(catalogPath).body;
  expect(actualDaily).toEqual(wire.daily);
  expect(actualRuntime).toEqual(wire.runtime);
  expect(actualSummary.items).toEqual(wire.summary.items);
  expect(summaryMicros(actualSummary.checked_at)!).toBeGreaterThanOrEqual(summaryMicros(started)!);
  expect(summaryMicros(actualSummary.checked_at)!).toBeLessThanOrEqual(
    summaryMicros(original(summaryPath).received_at)! + 999n,
  );
  expect(object(catalog) && Array.isArray(catalog.items)).toBe(true);
  const catalogItems = (catalog as { items: Record<string, unknown>[] }).items;
  for (const item of actualSummary.items) {
    const identity = catalogItems.find((entry) => entry.id === item.instrument.id);
    expect(identity).toBeDefined();
    for (const [key, value] of Object.entries(item.instrument))
      expect(identity![key]).toEqual(value);
  }
  const stock = actualSummary.items[1],
    quote = stock.quote!,
    comparison = summaryComparison(quote.comparison!);
  const stockRow = directory.locator('.catalog-results > li').filter({
    has: page.getByRole('button', {
      name: `查看 ${stock.instrument.name} ${stock.instrument.id}`,
      exact: true,
    }),
  });
  const etf = actualSummary.items[0],
    etfRow = directory.locator('.catalog-results > li').filter({
      has: page.getByRole('button', {
        name: `查看 ${etf.instrument.name} ${etf.instrument.id}`,
        exact: true,
      }),
    });
  await expect(stockRow).toHaveCount(1);
  await expect(etfRow).toHaveCount(1);
  await expect(stockRow.locator('.catalog-quote-price')).toContainText(summaryPrice(quote.price));
  await expect(stockRow.locator('.catalog-quote-price small')).toHaveText('CNY / 股');
  await expect(stockRow.locator('time')).toHaveAttribute('datetime', quote.trading_date);
  await expect(stockRow.locator('.catalog-quote-change')).toContainText(comparison.delta);
  await expect(stockRow.locator('.catalog-quote-change')).toContainText(comparison.percent);
  await expect(etfRow.locator('.catalog-quote-price')).toHaveCount(0);
  await expect(etfRow.locator('.catalog-quote-empty')).toHaveText('—');
  await expect(etfRow).toContainText('尚未采集日线');
  expect(summaryReads()).toHaveLength(1);
  const layout = await directory.evaluate((element) => ({
    client_width: document.documentElement.clientWidth,
    scroll_width: document.documentElement.scrollWidth,
    stars: [...element.querySelectorAll('.watchlist-star')].map((node) => {
      const rect = node.getBoundingClientRect();
      return { width: rect.width, height: rect.height };
    }),
    price_rects: [...element.querySelectorAll('.catalog-quote-price')].map((node) => {
      const rect = node.getBoundingClientRect();
      return {
        left: rect.left,
        right: rect.right,
        client_width: node.clientWidth,
        scroll_width: node.scrollWidth,
      };
    }),
  }));
  expect(layout.scroll_width).toBeLessThanOrEqual(layout.client_width + 1);
  expect(layout.stars.length).toBe(2);
  expect(layout.stars.every((rect) => rect.width >= 44 && rect.height >= 44)).toBe(true);
  expect(layout.price_rects).toHaveLength(1);
  expect(
    layout.price_rects.every(
      (rect) =>
        rect.left >= 0 &&
        rect.right <= layout.client_width + 1 &&
        rect.scroll_width <= rect.client_width + 1,
    ),
  ).toBe(true);
  const screenshots: Record<string, string> = {};
  await page.evaluate(() => scrollTo(0, 0));
  screenshots['normal.png'] = hash(
    await page.screenshot({ path: info.outputPath('normal.png'), animations: 'disabled' }),
  );
  const evidence = directory.locator('details.catalog-quote-evidence');
  await evidence.locator(':scope > summary').click();
  const section = evidence.getByRole('region', {
    name: `${stock.instrument.name} 报价依据`,
    exact: true,
  });
  for (const [label, value] of [
    ['本次整批收取完成', quote.received_at],
    ['本次事实登记', quote.recorded_at],
    ['事实快照', wire.daily.snapshot.id],
    ['本次读取收据', wire.daily.receipt.id],
    ['原日线摘要', wire.daily.snapshot.fact.rows.at(-1)!.raw_hash],
  ] as const) {
    const entry = section
      .locator('dl > div')
      .filter({ has: page.locator('dt').filter({ hasText: new RegExp(`^${label}$`) }) });
    await expect(entry).toHaveCount(1);
    await expect(entry.locator('dd > code')).toHaveText(value!);
  }
  await expect(section).toContainText('来源未提供基准日期，不按前一行推定');
  await expect(
    section
      .locator('dl > div')
      .filter({ has: page.getByText('来源发布时间', { exact: true }) })
      .locator('dd'),
  ).toHaveText('来源未提供');
  await expect(
    section
      .locator('dl > div')
      .filter({ has: page.getByText('规则完成时点', { exact: true }) })
      .locator('dd'),
  ).toHaveText('未单列该行完成时点，不以整批完成替代');
  await section.scrollIntoViewIfNeeded();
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
  await expect(directory.locator('.catalog-results > li')).toHaveCount(1);
  await expect(stockRow).toHaveCount(1);
  await search.fill('');
  await expect(directory.locator('.catalog-results > li')).toHaveCount(2);
  expect(summaryReads()).toHaveLength(1);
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
    JSON.stringify({ contract: 'market-summaries-live-http/v1', responses }) + '\n',
  );
  expect(http.length).toBeLessThanOrEqual(4 * 1024 * 1024);
  await fs.writeFile(info.outputPath('http-proof.json'), http, { flag: 'wx' });
  await fs.writeFile(
    info.outputPath('market-summaries-live-proof.json'),
    JSON.stringify({
      contract: 'market-summaries-live-proof/v1',
      project: info.project.name,
      manifest_sha256: manifestHash,
      started_at: started,
      finished_at: new Date().toISOString(),
      browser_version: browser.version(),
      viewport: page.viewportSize(),
      client_width: layout.client_width,
      summary: actualSummary,
      daily: actualDaily,
      runtime: actualRuntime,
      catalog,
      summary_gets: { cold: 0, initial: 1, after_filter: summaryReads().length },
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
