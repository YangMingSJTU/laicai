import { createHash } from 'node:crypto';
import fs from 'node:fs/promises';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { expect, test, type Locator, type Page, type Request } from '@playwright/test';
import { decimalText } from '../src/execution/account-format';
import {
  parseStockDaily,
  STOCK_DAILY_ID,
  type StockDailyReady,
} from '../src/market/stock-daily-api';
import { stockDailyChange } from '../src/market/stock-daily-format';
import {
  parseStockDailyRefresh,
  type StockDailyRefresh,
} from '../src/market/stock-daily-refresh-api';

const enabled =
  process.env.LAICAI_STOCK_DAILY_SOURCE_LIVE === '1' &&
  process.env.LAICAI_E2E_DATABASE_ISOLATED === '1';
test.skip(!enabled, 'Explicit owned real-source stock daily browser opt-ins required');
const origin = 'http://127.0.0.1:8045';
const repository = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '../..');
const hash = (value: Buffer | string) => createHash('sha256').update(value).digest('hex');
const stockPath = `/api/v1/instruments/${STOCK_DAILY_ID}`;
const dailyPath = `${stockPath}/stock-daily`;
const refreshPath = `${stockPath}/stock-daily-refresh`;
const target =
  '/?page=market&market_experiment_scope=real&market_experiment_instrument=XSHG%3A600519';
type Manifest = {
  contract: 'stock-daily-browser/v2';
  schema_revision: '0046_forward_simulation';
  api_origin: typeof origin;
  created_at: string;
  daily: StockDailyReady;
  refresh: StockDailyRefresh;
  assets: Record<string, string>;
};
type RequestEvidence = { method: string; path: string; query: string; status: number | null };
const exact = (value: object, keys: string[]) =>
  expect(Object.keys(value).sort()).toEqual([...keys].sort());
const micros = (value: string) =>
  BigInt(Date.parse(value)) * 1000n +
  BigInt((value.match(/\.(\d+)/)?.[1] ?? '').padEnd(6, '0').slice(3));
function validate(value: unknown): Manifest {
  expect(value !== null && typeof value === 'object' && !Array.isArray(value)).toBe(true);
  const wire = value as Manifest;
  exact(wire, [
    'contract',
    'schema_revision',
    'api_origin',
    'created_at',
    'daily',
    'refresh',
    'assets',
  ]);
  expect(wire.contract).toBe('stock-daily-browser/v2');
  expect(wire.schema_revision).toBe('0046_forward_simulation');
  expect(wire.api_origin).toBe(origin);
  expect(wire.created_at).toMatch(
    /^\d{4}-\d\d-\d\dT(?:[01]\d|2[0-3]):[0-5]\d:[0-5]\d(?:\.\d{1,6})?(?:Z|\+00:00)$/,
  );
  expect(Number.isFinite(Date.parse(wire.created_at))).toBe(true);
  expect(new Date(`${wire.created_at.slice(0, 19)}Z`).toISOString().slice(0, 19)).toBe(
    wire.created_at.slice(0, 19),
  );
  expect(parseStockDaily(wire.daily)).toEqual(wire.daily);
  expect(wire.daily.availability).toBe('ready');
  expect(micros(wire.daily.receipt.recorded_at)).toBeLessThanOrEqual(micros(wire.created_at));
  expect(parseStockDailyRefresh(wire.refresh, STOCK_DAILY_ID)).toEqual(wire.refresh);
  expect(wire.refresh.state).toBe('scheduled');
  expect(wire.refresh.collection_enabled).toBe(true);
  expect(wire.refresh.snapshot_id).toBe(wire.daily.snapshot.id);
  expect(wire.refresh.receipt_id).toBe(wire.daily.receipt.id);
  expect(micros(wire.refresh.checked_at)).toBeLessThanOrEqual(micros(wire.created_at));
  expect(
    wire.assets !== null && typeof wire.assets === 'object' && !Array.isArray(wire.assets),
  ).toBe(true);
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
  const decoded = decodeURIComponent(url.pathname);
  if (
    [
      '/api/v1/market-categories',
      '/api/v1/instruments',
      '/api/v1/watchlist',
      `${stockPath}/overview`,
      `${stockPath}/stock-profile`,
      `${stockPath}/stock-profile-refresh`,
      dailyPath,
      refreshPath,
    ].includes(decoded)
  )
    return url.search === '';
  if (['/api/v1/system/scans', '/api/v1/system/incident-monitor'].includes(decoded))
    return url.search === '?scope=real';
  return decoded === '/api/v1/system/alerts' && url.search === '?scope=real&status=active&limit=20';
}
async function geometry(page: Page, subject: Locator) {
  const result = await subject.evaluate((root) => {
    const width = document.documentElement.clientWidth;
    const bad = [root, ...root.querySelectorAll('*')].filter((node) => {
      const element = node as HTMLElement;
      if (!element.getClientRects().length || getComputedStyle(element).visibility === 'hidden')
        return false;
      const rect = element.getBoundingClientRect();
      return (
        rect.left < -1 ||
        rect.right > width + 1 ||
        (element.clientWidth > 0 && element.scrollWidth > element.clientWidth + 1)
      );
    });
    return { width, bad: bad.length, overflow: document.documentElement.scrollWidth > width + 1 };
  });
  expect(result.bad).toBe(0);
  expect(result.overflow).toBe(false);
  return result.width;
}
async function headingBelowHeader(heading: Locator) {
  await expect(heading).toBeInViewport();
  const position = await heading.evaluate((element) => {
    const header = document.querySelector('.site-header')!;
    const rect = element.getBoundingClientRect();
    const headerRect = header.getBoundingClientRect();
    const hit = document.elementFromPoint(rect.left + rect.width / 2, rect.top + rect.height / 2);
    return {
      top: rect.top,
      bottom: rect.bottom,
      headerBottom: headerRect.bottom,
      viewportHeight: document.documentElement.clientHeight,
      uncovered: hit !== null && (element === hit || element.contains(hit)),
    };
  });
  expect(position.top).toBeGreaterThanOrEqual(position.headerBottom);
  expect(position.bottom).toBeLessThanOrEqual(position.viewportHeight);
  expect(position.uncovered).toBe(true);
}

test('actual saved stock daily price, curve, units and independent evidence stay on one page', async ({
  page,
  browser,
}, info) => {
  const filename = process.env.LAICAI_STOCK_DAILY_BROWSER_MANIFEST!;
  expect(path.isAbsolute(filename)).toBe(true);
  expect(path.resolve(filename).startsWith(path.join(repository, 'artifacts') + path.sep)).toBe(
    true,
  );
  expect((await fs.stat(filename)).size).toBeLessThanOrEqual(256 * 1024);
  const raw = await fs.readFile(filename),
    manifestHash = hash(raw);
  expect(manifestHash).toBe(process.env.LAICAI_STOCK_DAILY_BROWSER_MANIFEST_SHA256);
  const wire = validate(JSON.parse(raw.toString('utf8'))),
    latest = wire.daily.snapshot.fact.rows.at(-1)!;
  const started = new Date().toISOString();
  expect(micros(wire.created_at)).toBeLessThanOrEqual(micros(started));
  const requests: RequestEvidence[] = [],
    rejected: string[] = [],
    errors: string[] = [];
  const byRequest = new WeakMap<Request, RequestEvidence>();
  page.on('request', (request) => {
    const url = new URL(request.url());
    const entry = {
      method: request.method(),
      path: decodeURIComponent(url.pathname),
      query: url.search,
      status: null,
    };
    requests.push(entry);
    byRequest.set(request, entry);
  });
  page.on('response', (response) => {
    const entry = byRequest.get(response.request());
    if (entry) entry.status = response.status();
  });
  page.on('pageerror', () => errors.push('pageerror'));
  await page.routeWebSocket('**/*', (socket) => {
    rejected.push('WEBSOCKET');
    socket.close();
  });
  await page.route('**/*', async (route) => {
    const request = route.request(),
      url = new URL(request.url());
    const asset = url.pathname === '/' ? 'index.html' : url.pathname.slice(1);
    const allowed =
      url.origin === origin &&
      ['GET', 'HEAD'].includes(request.method()) &&
      (url.pathname.startsWith('/api/')
        ? allowedApi(url)
        : Object.hasOwn(wire.assets, asset) &&
          (url.pathname === '/'
            ? url.search === new URL(target, origin).search
            : url.search === ''));
    if (!allowed) {
      rejected.push(`${request.method()} ${decodeURIComponent(url.pathname)}`);
      await route.abort('blockedbyclient');
    } else await route.continue();
  });
  await page.addInitScript(() => sessionStorage.setItem('laicai.mode', '"real"'));
  const dailyResponse = page.waitForResponse(
    (response) => decodeURIComponent(new URL(response.url()).pathname) === dailyPath,
  );
  const refreshResponse = page.waitForResponse(
    (response) => decodeURIComponent(new URL(response.url()).pathname) === refreshPath,
  );
  await page.goto(target, { waitUntil: 'networkidle' });
  const response = await dailyResponse;
  expect(response.status()).toBe(200);
  expect(new URL(response.url()).search).toBe('');
  expect(response.headers()['cache-control']).toBe('no-store');
  const body: unknown = await response.json();
  expect(parseStockDaily(body)).toEqual(wire.daily);
  const statusResponse = await refreshResponse;
  expect(statusResponse.status()).toBe(200);
  expect(new URL(statusResponse.url()).search).toBe('');
  expect(statusResponse.headers()['cache-control']).toBe('no-store');
  const refreshBody: unknown = await statusResponse.json();
  const refresh = parseStockDailyRefresh(refreshBody, STOCK_DAILY_ID);
  for (const [key, value] of Object.entries(wire.refresh)) {
    if (key !== 'checked_at' && key !== 'expires_at')
      expect(refresh[key as keyof StockDailyRefresh]).toEqual(value);
  }
  expect(micros(refresh.checked_at)).toBeGreaterThanOrEqual(micros(started));
  expect(micros(refresh.checked_at)).toBeGreaterThanOrEqual(micros(wire.refresh.checked_at));
  // JavaScript's millisecond reading bounds the last microsecond of its observed millisecond.
  expect(micros(refresh.checked_at)).toBeLessThanOrEqual(micros(new Date().toISOString()) + 999n);
  const core = page.getByRole('region', { name: '当前股票', exact: true }),
    chart = page.getByRole('region', { name: '股票日线走势', exact: true }),
    market = page.locator('.stock-market');
  await expect(core.getByRole('heading', { name: '贵州茅台', exact: true })).toBeVisible();
  await expect(core.getByText(`${latest.date} 独立日线收盘`, { exact: true })).toBeVisible();
  await expect(core.getByText(decimalText(latest.close, 10, true), { exact: true })).toBeVisible();
  const change = stockDailyChange(latest.close, latest.preclose);
  await expect(core.getByText(change.percent, { exact: true })).toBeVisible();
  await expect(core.getByText('较来源昨收 · 非收益', { exact: true })).toBeVisible();
  await expect(
    chart
      .locator('.stock-daily-metrics dd')
      .filter({ hasText: decimalText(latest.volume, 0, true) }),
  ).toHaveCount(1);
  await expect(
    chart
      .locator('.stock-daily-metrics dd')
      .filter({ hasText: decimalText(latest.amount, 10, true) }),
  ).toHaveCount(1);
  const picture = chart.getByRole('img', { name: /^独立展示快照日线收盘价走势图/ });
  await expect(picture).toBeVisible();
  await expect(picture.locator('canvas')).toHaveCount(1);
  expect(
    await picture
      .locator('canvas')
      .evaluate(
        (canvas) =>
          (canvas as HTMLCanvasElement).width > 0 && (canvas as HTMLCanvasElement).height > 0,
      ),
  ).toBe(true);
  expect(await picture.getAttribute('aria-label')).toContain(
    `${latest.date}，最后收盘价 ${Number(latest.close).toFixed(2)} 元 / 股`,
  );
  expect(await picture.getAttribute('aria-label')).not.toContain('MA5');
  await expect(
    market.getByText('独立日线仅供本地盘后展示，不授予研究、预测、模拟或交易许可。', {
      exact: true,
    }),
  ).toBeVisible();
  await expect(page.getByText('本地服务', { exact: true })).toBeVisible();
  expect(await page.getByText('视觉预览 · 演示数据', { exact: true }).count()).toBe(0);
  const dailyGets = () => requests.filter((request) => request.path === dailyPath);
  const refreshGets = () => requests.filter((request) => request.path === refreshPath);
  expect(dailyGets()).toEqual([{ method: 'GET', path: dailyPath, query: '', status: 200 }]);
  expect(refreshGets()).toEqual([{ method: 'GET', path: refreshPath, query: '', status: 200 }]);
  for (const label of ['1 月', '6 月', '1 年', '3 月']) {
    await chart.getByRole('button', { name: label, exact: true }).click();
    await expect(chart.getByRole('button', { name: label, exact: true })).toHaveAttribute(
      'aria-pressed',
      'true',
    );
    await expect(picture).toBeVisible();
  }
  expect(dailyGets()).toHaveLength(1);
  const width = await geometry(page, market);
  const screenshots: Record<string, string> = {};
  await page.evaluate(() => window.scrollTo(0, 0));
  await expect.poll(() => page.evaluate(() => window.scrollY)).toBe(0);
  await headingBelowHeader(core.getByRole('heading', { name: '贵州茅台', exact: true }));
  screenshots['summary.png'] = hash(
    await page.screenshot({ path: info.outputPath('summary.png'), animations: 'disabled' }),
  );
  await chart.getByText('展开日线来源、时点与完整指纹', { exact: true }).click();
  const evidence = chart.locator('.stock-daily-evidence');
  for (const value of [
    wire.daily.snapshot.id,
    wire.daily.receipt.id,
    wire.daily.receipt.evidence_digest,
    wire.daily.snapshot.fact.source_review_hash,
  ])
    await expect(evidence.getByText(value, { exact: true })).toBeVisible();
  for (const [label, stamp] of [
    ['首次事实登记', wire.daily.snapshot.recorded_at],
    ['本收据登记', wire.daily.receipt.recorded_at],
  ] as const) {
    const entry = evidence.locator('dl.stock-facts > div').filter({
      has: page.locator('dt').filter({ hasText: new RegExp(`^${label}$`) }),
    });
    await expect(entry).toHaveCount(1);
    const clock = entry.locator('dd > time');
    await expect(clock).toHaveCount(1);
    await expect(clock).toHaveAttribute('datetime', stamp);
    await expect(clock).toHaveText(stamp);
  }
  await geometry(page, market);
  // Preserve the normal sticky header and scroll margin; this is one real viewport, not a long-page evidence capture.
  await chart.evaluate((section) =>
    section.scrollIntoView({ block: 'start', inline: 'nearest', behavior: 'instant' }),
  );
  await headingBelowHeader(chart.getByRole('heading', { name: '日线走势', exact: true }));
  const amountMetric = chart.locator('.stock-daily-metrics > div').filter({
    has: page.locator('dt').filter({ hasText: /^成交额$/ }),
  });
  await expect(amountMetric).toHaveCount(1);
  const amountText = decimalText(latest.amount, 10, true);
  const amountGeometry = await amountMetric.locator('dd').evaluate((element, value) => {
    const node = [...element.childNodes].find(
      (child) => child.nodeType === Node.TEXT_NODE && child.textContent?.trim() === value,
    );
    if (!node) return null;
    const range = document.createRange();
    range.selectNodeContents(node);
    return [...range.getClientRects()].map((rect) => ({
      left: rect.left,
      right: rect.right,
      width: rect.width,
    }));
  }, amountText);
  expect(amountGeometry).not.toBeNull();
  expect(amountGeometry).toHaveLength(1);
  for (const rect of amountGeometry!) {
    expect(rect.left).toBeGreaterThanOrEqual(0);
    expect(rect.right).toBeLessThanOrEqual(width);
    expect(rect.width).toBeGreaterThan(0);
  }
  const refreshStatus = chart.locator('.stock-daily-refresh-status');
  await expect(refreshStatus).toHaveCount(1);
  await expect(refreshStatus.getByText('日线来源按计划核查', { exact: true })).toBeVisible();
  await expect(refreshStatus.getByText(/^最近核查成功 /)).toBeVisible();
  await refreshStatus.getByText('展开日线核查记录与计划', { exact: true }).click();
  for (const [label, stamp] of [
    ['最近核查开始', refresh.last_attempt_at],
    ['最近核查结束', refresh.last_finished_at],
    ['最近核查成功', refresh.last_success_at],
    ['下次核查计划', refresh.next_attempt_at],
  ] as const) {
    expect(stamp).not.toBeNull();
    const entry = refreshStatus.locator('dl.stock-facts > div').filter({
      has: page.locator('dt').filter({ hasText: new RegExp(`^${label}$`) }),
    });
    await expect(entry).toHaveCount(1);
    await expect(entry.locator('dd > time')).toHaveAttribute('datetime', stamp!);
  }
  await expect(refreshStatus.getByText(wire.daily.snapshot.id, { exact: true })).toBeVisible();
  await expect(refreshStatus.getByText(wire.daily.receipt.id, { exact: true })).toBeVisible();
  await expect(refreshStatus).toContainText('这里只读取本机已有记录，不发起来源采集。');
  // This module's details.png is the real expanded check-status viewport, not a full-page proof.
  await refreshStatus.evaluate((section) =>
    section.scrollIntoView({ block: 'start', behavior: 'instant' }),
  );
  await headingBelowHeader(refreshStatus.getByText('日线来源按计划核查', { exact: true }));
  await geometry(page, market);
  screenshots['details.png'] = hash(
    await page.screenshot({ path: info.outputPath('details.png'), animations: 'disabled' }),
  );
  const assets: Record<string, string> = {};
  for (const [name, digest] of Object.entries(wire.assets)) {
    const assetPath = name === 'index.html' ? '/' : `/${name}`;
    const assetResponse = await page.request.get(`${origin}${assetPath}`, {
      maxRedirects: 0,
      timeout: 5_000,
    });
    requests.push({ method: 'GET', path: assetPath, query: '', status: assetResponse.status() });
    expect(assetResponse.status()).toBe(200);
    assets[name] = hash(await assetResponse.body());
    expect(assets[name]).toBe(digest);
  }
  expect(dailyGets()).toHaveLength(1);
  expect(refreshGets()).toHaveLength(1);
  expect(assets).toEqual(wire.assets);
  expect(
    requests.every((request) => ['GET', 'HEAD'].includes(request.method) && request.status === 200),
  ).toBe(true);
  expect(
    requests.some((request) =>
      /\/(?:bars|observations|market-experiment|market-strategies|predictions|accounts)(?:\/|$)/.test(
        request.path,
      ),
    ),
  ).toBe(false);
  expect(rejected).toEqual([]);
  expect(errors).toEqual([]);
  await fs.writeFile(
    info.outputPath('stock-daily-proof.json'),
    JSON.stringify({
      contract: 'stock-daily-browser-proof/v2',
      project: info.project.name,
      manifest_sha256: manifestHash,
      started_at: started,
      finished_at: new Date().toISOString(),
      browser_version: browser.version(),
      viewport: page.viewportSize(),
      client_width: width,
      layout_checked: true,
      daily: body,
      refresh: refreshBody,
      snapshot_id: wire.daily.snapshot.id,
      receipt_id: wire.daily.receipt.id,
      initial_daily_gets: 1,
      final_daily_gets: 1,
      range_switches: ['1m', '6m', '1y', '3m'],
      assets,
      requests,
      screenshots,
      rejected,
      page_errors: errors,
    }) + '\n',
    { flag: 'wx' },
  );
});
