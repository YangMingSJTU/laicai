import { openAdvancedTools } from './advanced-tools';
import { createHash } from 'node:crypto';
import { readFile, readdir, writeFile } from 'node:fs/promises';
import { expect, test, type Page } from '@playwright/test';
import { categoryFixture, TEST_INSTRUMENT } from '../src/market/api.test-support';
import type { Instrument } from '../src/market/api';
import { parseMarketSummaries } from '../src/market/market-summaries-api';
import { marketSummaryChange, summaryPrice } from '../src/market/market-summaries-format';
import { marketSummariesFixture } from '../src/market/market-summaries.test-support';
import { stockDailyFixture } from '../src/market/stock-daily.test-support';
import { stockDailyRefreshFixture } from '../src/market/stock-daily-refresh.test-support';
import { stockEmptyOverview } from '../src/market/stock-profile.test-support';
import { ALERT_COVERAGE } from '../src/platform/alerts-api';
import { testAttention } from '../src/platform/alerts.test-support';
import { monitorFixture } from '../src/platform/incident-monitor.test-support';
import { overviewFixture } from '../src/strategies/overview.test-support';
import { TEMPLATE_FIXTURES } from '../src/strategies/strategy.test-support';
import { scanFixture } from './scan-fixtures';

const enabled = process.env.LAICAI_MARKET_SUMMARIES_E2E === '1';
test.skip(!enabled, 'Explicit synthetic built-market summaries opt-in required');
test.use({ serviceWorkers: 'block' });
const ORIGIN = 'http://127.0.0.1:4174';
const CHECKED = '2026-10-20T12:00:00Z';
const STOCK = 'XSHG:600519';
const DIST = new URL('../dist/', import.meta.url);
const hash = (value: Buffer | string) => createHash('sha256').update(value).digest('hex');
type Call = { path: string; query: string; method: string; phase: string; status: number };
function exactQuery(url: URL, expected: Record<string, string>) {
  return (
    [...url.searchParams].length === Object.keys(expected).length &&
    Object.entries(expected).every(
      ([key, value]) =>
        url.searchParams.getAll(key).length === 1 && url.searchParams.get(key) === value,
    )
  );
}
async function fixtures(page: Page) {
  // API bodies are explicit local synthetic contracts. Only built static assets
  // use route.continue; this is not a backend or upstream-source acceptance.
  const batch = marketSummariesFixture(),
    daily = stockDailyFixture();
  const edge = batch.items[0].quote!;
  edge.price = '123456789012345678.1234567891';
  Object.assign(edge.comparison!, {
    reference_price: '123456789012345677.123456789',
    ...marketSummaryChange(edge.price, '123456789012345677.123456789'),
  });
  const stock = batch.items[1].quote!,
    row = daily.snapshot.fact.rows.at(-1)!;
  Object.assign(stock, {
    trading_date: row.date,
    received_at: daily.receipt.completed_at,
    recorded_at: daily.receipt.recorded_at,
    anchors: {
      kind: 'stock_daily_receipt',
      snapshot_id: daily.snapshot.id,
      receipt_id: daily.receipt.id,
      receipt_ordinal: daily.receipt.ordinal,
      row_hash: row.raw_hash,
    },
  });
  batch.items[1].quality = { status: 'latest_completed', reason_code: 'LATEST_COMPLETED_SESSION' };
  parseMarketSummaries(batch);
  const overview = stockEmptyOverview();
  const instruments: Instrument[] = batch.items.map((entry) => ({
    ...structuredClone(TEST_INSTRUMENT),
    ...entry.instrument,
    capabilities: Object.fromEntries(
      Object.keys(TEST_INSTRUMENT.capabilities).map((key) => [
        key,
        {
          status: key === 'daily_bars' ? 'available' : 'disabled',
          reason_code:
            key === 'daily_bars'
              ? entry.instrument.asset_type === 'stock'
                ? 'STOCK_DAILY_DISPLAY_VERIFIED'
                : 'DISPLAY_ONLY_FIXTURE'
              : 'FIXTURE_ONLY',
          reason: '封闭合成显示合同，不授予研究、模拟或来源采集。',
        },
      ]),
    ),
  }));
  overview.instrument = instruments[1];
  const state = { checked: CHECKED, phase: 'cold', status: 200 };
  const calls: Call[] = [],
    rejected: string[] = [],
    errors: string[] = [],
    pending: Promise<void>[] = [];
  const expectedAssets = new Map<string, string>([
    ['/', hash(await readFile(new URL('index.html', DIST)))],
  ]);
  for (const name of await readdir(new URL('assets/', DIST))) {
    expect(name).toMatch(/^[A-Za-z0-9_-][A-Za-z0-9._-]*$/);
    expectedAssets.set(`/assets/${name}`, hash(await readFile(new URL(`assets/${name}`, DIST))));
  }
  const downloads: { path: string; sha256: string; size: number }[] = [];
  page.on('pageerror', () => errors.push('pageerror'));
  page.on('response', (response) => {
    const url = new URL(response.url());
    if (url.origin !== ORIGIN || !expectedAssets.has(url.pathname)) return;
    pending.push(
      (async () => {
        try {
          expect(response.status()).toBe(200);
          const bytes = await response.body();
          expect(hash(bytes)).toBe(expectedAssets.get(url.pathname));
          downloads.push({ path: url.pathname, sha256: hash(bytes), size: bytes.length });
        } catch {
          errors.push(`asset_hash:${url.pathname}`);
        }
      })(),
    );
  });
  await page.clock.install({ time: new Date(CHECKED) });
  await page.addInitScript(() => {
    localStorage.clear();
    sessionStorage.clear();
    sessionStorage.setItem('laicai.mode', '"real"');
  });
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
    if (request.method() !== 'GET' || url.origin !== ORIGIN) return reject();
    if (!path.startsWith('/api/')) {
      if (!expectedAssets.has(path) || (path !== '/' && url.search !== '')) return reject();
      if (
        path === '/' &&
        !exactQuery(url, {
          page: 'market',
          market_experiment_scope: 'real',
          market_experiment_instrument: STOCK,
        })
      )
        return reject();
      return route.continue();
    }
    let body: unknown,
      status = 200;
    if (path === '/api/v1/market-summaries' && exactQuery(url, {})) {
      status = state.status;
      body =
        status === 200
          ? {
              ...batch,
              checked_at: state.checked,
              expires_at: new Date(Date.parse(state.checked) + 60_000).toISOString(),
            }
          : {
              detail: {
                code: status === 403 ? 'DISPLAY_WITHDRAWN' : 'MARKET_SUMMARIES_UNAVAILABLE',
              },
            };
    } else if (
      path === '/api/v1/instruments' &&
      (exactQuery(url, {}) || exactQuery(url, { q: '600519' }))
    ) {
      body = {
        items: url.searchParams.has('q') ? [instruments[1]] : instruments,
        catalog_source: 'configured_candidate',
      };
    } else if (path === '/api/v1/market-categories' && exactQuery(url, {}))
      body = categoryFixture(instruments.map((entry) => entry.id));
    else if (path === '/api/v1/watchlist' && exactQuery(url, {}))
      body = {
        items: instruments.map((instrument) => ({ instrument, added_at: '2026-10-19T12:00:00Z' })),
        total: instruments.length,
      };
    else if (path === `/api/v1/instruments/${STOCK}/overview` && exactQuery(url, {}))
      body = overview;
    else if (path === `/api/v1/instruments/${STOCK}/stock-daily` && exactQuery(url, {}))
      body = daily;
    else if (path === `/api/v1/instruments/${STOCK}/stock-daily-refresh` && exactQuery(url, {}))
      body = {
        ...stockDailyRefreshFixture(),
        checked_at: state.checked,
        expires_at: new Date(Date.parse(state.checked) + 60_000).toISOString(),
      };
    else if (path === '/api/v1/strategies/templates' && exactQuery(url, {}))
      body = { items: TEMPLATE_FIXTURES };
    else if (path === '/api/v1/strategies/drafts' && exactQuery(url, {})) body = { items: [] };
    else if (
      path === '/api/v1/strategies/overview' &&
      exactQuery(url, { scope: 'real', include_archived: 'false', sort: 'published' })
    )
      body = {
        ...overviewFixture(0),
        checked_at: state.checked,
        expires_at: new Date(Date.parse(state.checked) + 60_000).toISOString(),
      };
    else if (
      path === '/api/v1/system/alerts' &&
      exactQuery(url, { scope: 'real', status: 'active', limit: '20' })
    )
      body = {
        scope: 'real',
        checked_at: state.checked,
        coverage: [...ALERT_COVERAGE],
        counts: { active: 0, waiting: 0, recovered: 0, closed: 0 },
        attention: testAttention([]),
        filtered_count: 0,
        items: [],
        next_cursor: null,
      };
    else if (path === '/api/v1/system/scans' && exactQuery(url, { scope: 'real' }))
      body = scanFixture('real', state.checked);
    else if (path === '/api/v1/system/incident-monitor' && exactQuery(url, { scope: 'real' }))
      body = monitorFixture('real', state.checked, 'disabled');
    if (body === undefined) return reject();
    calls.push({ path, query: url.search, method: 'GET', phase: state.phase, status });
    await route.fulfill({
      status,
      contentType: 'application/json',
      headers: { 'Cache-Control': 'no-store' },
      body: JSON.stringify(body),
    });
  });
  return { state, batch, instruments, calls, rejected, errors, expectedAssets, downloads, pending };
}

test('same-page list price facts, failure withdrawal and hidden Activity boundary', async ({
  page,
  browser,
}, info) => {
  const setup = await fixtures(page),
    started = new Date().toISOString();
  const summaryReads = () => setup.calls.filter((call) => call.path === '/api/v1/market-summaries');
  const url = new URL('/', ORIGIN);
  url.search = new URLSearchParams({
    page: 'market',
    market_experiment_scope: 'real',
    market_experiment_instrument: STOCK,
  }).toString();
  const screenshots: { name: string; sha256: string; size: number }[] = [];
  const geometry: Record<string, unknown> = {};
  const capture = async (name: string) => {
    const bytes = await page.screenshot({ path: info.outputPath(name), animations: 'disabled' });
    screenshots.push({ name, sha256: hash(bytes), size: bytes.length });
  };
  try {
    await page.goto(url.toString(), { waitUntil: 'networkidle' });
    await expect(page.locator('.stock-market')).toBeVisible();
    expect(summaryReads()).toEqual([]);
    const directory = page.getByRole('region', { name: '品种目录与自选', exact: true });
    await directory.getByRole('button', { name: '展开品种与自选', exact: true }).click();
    const rows = directory.locator('.catalog-results > li'),
      quoteStatus = directory.locator('.catalog-quote-status');
    await expect(quoteStatus).toHaveAttribute('data-current', 'true');
    await expect(rows).toHaveCount(2);
    expect(summaryReads()).toHaveLength(1);
    for (const [index, item] of setup.batch.items.entries()) {
      const row = rows.nth(index),
        quote = item.quote!;
      await expect(row.locator('.catalog-quote-price')).toContainText(summaryPrice(quote.price));
      await expect(row.locator('.catalog-quote-price small')).toHaveText(
        `CNY / ${index === 0 ? '份' : '股'}`,
      );
      await expect(row.locator('time')).toHaveAttribute('datetime', quote.trading_date);
      await expect(row.locator('.catalog-quote-change')).toContainText(
        index === 0 ? '+1.0000000001' : '+10',
      );
    }
    geometry.normal = await directory.evaluate((element) => {
      const rects = [...element.querySelectorAll('.watchlist-star')].map((node) => {
        const rect = node.getBoundingClientRect();
        return { width: rect.width, height: rect.height };
      });
      return {
        client_width: document.documentElement.clientWidth,
        scroll_width: document.documentElement.scrollWidth,
        stars: rects,
        nested_stars: element.querySelectorAll('.instrument-choice .watchlist-star').length,
        prices: [...element.querySelectorAll('.catalog-quote-price')].map((node) => ({
          text: node.textContent,
          client_width: node.clientWidth,
          scroll_width: node.scrollWidth,
        })),
      };
    });
    const initialGeometry = geometry.normal as {
      client_width: number;
      scroll_width: number;
      stars: { width: number; height: number }[];
      nested_stars: number;
      prices: { client_width: number; scroll_width: number }[];
    };
    expect(initialGeometry.scroll_width).toBeLessThanOrEqual(initialGeometry.client_width + 1);
    expect(initialGeometry.stars.every((rect) => rect.width >= 44 && rect.height >= 44)).toBe(true);
    expect(initialGeometry.nested_stars).toBe(0);
    expect(initialGeometry.prices.every((rect) => rect.scroll_width <= rect.client_width + 1)).toBe(
      true,
    );
    await page.evaluate(() => scrollTo(0, 0));
    await capture('normal.png');

    const evidence = directory.locator('details.catalog-quote-evidence');
    await evidence.locator(':scope > summary').click();
    await expect(evidence).toHaveAttribute('open', '');
    await expect(evidence).toContainText('同快照前一完成收盘');
    await expect(evidence).toContainText('来源未提供基准日期，不按前一行推定');
    for (const item of setup.batch.items) {
      const section = evidence.getByRole('region', {
        name: `${item.instrument.name} 报价依据`,
        exact: true,
      });
      await expect(section).toContainText(item.quote!.anchors.snapshot_id);
    }
    await evidence.scrollIntoViewIfNeeded();
    await capture('evidence.png');
    await evidence.locator(':scope > summary').click();
    const search = directory.getByLabel('搜索代码或名称', { exact: true });
    await search.fill('600519');
    await expect(rows).toHaveCount(1);
    await expect(rows).toContainText('XSHG:600519');
    await search.fill('');
    await expect(rows).toHaveCount(2);
    await directory.getByRole('button', { name: /^我的自选/ }).click();
    await expect(rows).toHaveCount(2);
    expect(summaryReads()).toHaveLength(1);

    const reread = directory.getByRole('button', { name: '重新读取报价', exact: true });
    setup.state.phase = 'offline';
    setup.state.status = 503;
    await reread.click();
    await expect(quoteStatus).toHaveAttribute('data-current', 'false');
    await expect(directory).toContainText('本次读取未完成');
    await expect(directory.locator('.catalog-quote-price')).toHaveCount(2);
    expect(summaryReads().at(-1)!.status).toBe(503);
    await directory.scrollIntoViewIfNeeded();
    await capture('offline.png');

    setup.state.phase = 'withdrawn';
    setup.state.status = 403;
    await reread.click();
    await expect(directory.locator('.catalog-quote-price')).toHaveCount(0);
    await expect(directory).toContainText('报价暂不可用，目录与自选仍可使用');
    expect(summaryReads().at(-1)!.status).toBe(403);
    for (const star of await directory.locator('.watchlist-star').all())
      await expect(star).toBeEnabled();
    await capture('withdrawn.png');
    setup.state.phase = 'after-withdrawal';
    setup.state.status = 503;
    await reread.click();
    await expect(reread).toBeEnabled();
    await expect(directory.locator('.catalog-quote-price')).toHaveCount(0);
    expect(summaryReads().map((call) => call.status)).toEqual([200, 503, 403, 503]);
    setup.state.phase = 'recovered';
    setup.state.status = 200;
    await reread.click();
    await expect(quoteStatus).toHaveAttribute('data-current', 'true');
    await expect(directory.locator('.catalog-quote-price')).toHaveCount(2);
    await evidence.locator(':scope > summary').click();
    const original = await directory.elementHandle();
    expect(original).not.toBeNull();
    await openAdvancedTools(page);
    await page
      .getByRole('navigation', { name: '主导航', exact: true })
      .getByRole('button', { name: '策略', exact: true })
      .click();
    await expect(
      page.getByRole('heading', { name: '把想法，写成可验证的规则。', exact: true }),
    ).toBeVisible();
    await page.waitForLoadState('networkidle');
    setup.state.phase = 'hidden';
    const hiddenBaseline = summaryReads().length;
    setup.state.checked = '2026-10-20T12:01:05Z';
    await page.clock.fastForward(65_000);
    await page.evaluate(() => {
      window.dispatchEvent(new Event('visibilitychange'));
      window.dispatchEvent(new Event('online'));
    });
    await page.waitForTimeout(250);
    await page.waitForLoadState('networkidle');
    expect(summaryReads()).toHaveLength(hiddenBaseline);
    expect(setup.calls.some((call) => call.path === '/api/v1/strategies/overview')).toBe(true);
    setup.state.phase = 'returned';
    await page
      .getByRole('navigation', { name: '主导航', exact: true })
      .getByRole('button', { name: '市场', exact: true })
      .click();
    await expect(directory).toBeVisible();
    expect(await directory.evaluate((node, before) => node === before, original)).toBe(true);
    await expect(directory.getByRole('button', { name: /^我的自选/ })).toHaveAttribute(
      'aria-pressed',
      'true',
    );
    await expect(search).toHaveValue('');
    await expect(evidence).toHaveAttribute('open', '');
    await expect(quoteStatus).toHaveAttribute('data-current', 'true');
    expect(summaryReads()).toHaveLength(hiddenBaseline + 1);
    expect(summaryReads().filter((call) => call.phase === 'hidden')).toEqual([]);
    expect(summaryReads().filter((call) => call.phase === 'returned')).toHaveLength(1);
    expect(setup.calls.every((call) => call.method === 'GET')).toBe(true);
    await Promise.all(setup.pending);
    expect(setup.rejected).toEqual([]);
    expect(setup.errors).toEqual([]);
    expect(setup.downloads.some((download) => download.path === '/')).toBe(true);
    expect(setup.downloads.some((download) => download.path.endsWith('.js'))).toBe(true);
    await writeFile(
      info.outputPath('market-summaries-proof.json'),
      JSON.stringify(
        {
          contract: 'market-summaries-offline/v1',
          fixture: 'synthetic-public-DTOs-not-live-source',
          project: info.project.name,
          engineering_305_not_real_320: info.project.name === 'engineering-305',
          browser_version: browser.version(),
          viewport: page.viewportSize(),
          started_at: started,
          finished_at: new Date().toISOString(),
          browser_clock: 'test-only-65s-fast-forward',
          batch: setup.batch,
          geometry,
          screenshots,
          screenshot_scope: 'actual viewport, not full evidence document',
          calls: setup.calls,
          hidden_summary_reads: setup.calls.filter(
            (call) => call.path === '/api/v1/market-summaries' && call.phase === 'hidden',
          ),
          same_directory_dom: true,
          expected_assets: Object.fromEntries(setup.expectedAssets),
          asset_downloads: setup.downloads,
          rejected: setup.rejected,
          page_errors: setup.errors,
        },
        null,
        2,
      ) + '\n',
      { flag: 'wx' },
    );
  } finally {
    await Promise.all(setup.pending);
    expect(setup.rejected).toEqual([]);
    expect(setup.errors).toEqual([]);
  }
});
