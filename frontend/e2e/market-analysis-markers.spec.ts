import { openAdvancedTools } from './advanced-tools';
import { createHash } from 'node:crypto';
import { readFile, readdir, writeFile } from 'node:fs/promises';
import { expect, test, type Page } from '@playwright/test';
import { categoryFixture, TEST_INSTRUMENT } from '../src/market/api.test-support';
import type { Instrument } from '../src/market/api';
import { analysisMarkersFixture } from '../src/market/analysis-markers.test-support';
import { parseMarketAnalysisMarkers } from '../src/market/analysis-markers-api';
import { marketSummariesFixture } from '../src/market/market-summaries.test-support';
import { parseMarketSummaries } from '../src/market/market-summaries-api';
import { summaryPrice } from '../src/market/market-summaries-format';
import { stockDailyFixture } from '../src/market/stock-daily.test-support';
import { stockDailyRefreshFixture } from '../src/market/stock-daily-refresh.test-support';
import { stockEmptyOverview } from '../src/market/stock-profile.test-support';
import { ALERT_COVERAGE } from '../src/platform/alerts-api';
import { testAttention } from '../src/platform/alerts.test-support';
import { monitorFixture } from '../src/platform/incident-monitor.test-support';
import { overviewFixture } from '../src/strategies/overview.test-support';
import { TEMPLATE_FIXTURES } from '../src/strategies/strategy.test-support';
import { scanFixture } from './scan-fixtures';

const enabled = process.env.LAICAI_MARKET_ANALYSIS_MARKERS_E2E === '1';
test.skip(!enabled, 'Explicit synthetic built analysis markers opt-in required');
test.use({ serviceWorkers: 'block' });
const ORIGIN = 'http://127.0.0.1:4174',
  CHECKED = '2026-10-20T12:00:00Z',
  STOCK = 'XSHG:600519';
const QUOTES = '/api/v1/market-summaries',
  ANALYSIS = '/api/v1/market-analysis-markers';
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
  // Synthetic closed DTOs only. Real built asset bytes use continue, never a
  // successful fixture; no source, API listener or business database is used.
  const quotes = marketSummariesFixture(),
    analysis = analysisMarkersFixture(),
    daily = stockDailyFixture();
  analysis.items.forEach((item, index) => {
    item.instrument = { ...quotes.items[index].instrument };
  });
  const last = daily.snapshot.fact.rows.at(-1)!;
  Object.assign(quotes.items[1].quote!, {
    trading_date: last.date,
    received_at: daily.receipt.completed_at,
    recorded_at: daily.receipt.recorded_at,
    anchors: {
      kind: 'stock_daily_receipt',
      snapshot_id: daily.snapshot.id,
      receipt_id: daily.receipt.id,
      receipt_ordinal: daily.receipt.ordinal,
      row_hash: last.raw_hash,
    },
  });
  quotes.items[1].quality = { status: 'latest_completed', reason_code: 'LATEST_COMPLETED_SESSION' };
  parseMarketSummaries(quotes);
  parseMarketAnalysisMarkers(analysis);
  const instruments: Instrument[] = quotes.items.map((entry) => ({
    ...structuredClone(TEST_INSTRUMENT),
    ...entry.instrument,
    capabilities: Object.fromEntries(
      Object.keys(TEST_INSTRUMENT.capabilities).map((key) => [
        key,
        {
          status:
            key === 'daily_bars' || (key === 'research' && entry.instrument.asset_type === 'etf')
              ? 'available'
              : 'disabled',
          reason_code:
            key === 'daily_bars'
              ? entry.instrument.asset_type === 'stock'
                ? 'STOCK_DAILY_DISPLAY_VERIFIED'
                : 'DISPLAY_ONLY_FIXTURE'
              : 'FIXTURE_ONLY',
          reason: '封闭合成验收，不授予研究、模拟或来源采集。',
        },
      ]),
    ),
  }));
  const overview = stockEmptyOverview();
  overview.instrument = instruments[1];
  const state = { checked: CHECKED, phase: 'cold', quotes: 200, analysis: 200 };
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
  const downloads: { path: string; size: number; sha256: string }[] = [];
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
          downloads.push({ path: url.pathname, size: bytes.length, sha256: hash(bytes) });
        } catch {
          errors.push(`asset_digest:${url.pathname}`);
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
    if ((path === QUOTES || path === ANALYSIS) && exactQuery(url, {})) {
      status = path === QUOTES ? state.quotes : state.analysis;
      body =
        status === 200
          ? {
              ...(path === QUOTES ? quotes : analysis),
              checked_at: state.checked,
              expires_at: new Date(Date.parse(state.checked) + 60_000).toISOString(),
            }
          : {
              detail: {
                code:
                  status === 422
                    ? 'MARKET_ANALYSIS_MARKERS_CAPACITY_EXCEEDED'
                    : status === 403
                      ? 'DISPLAY_WITHDRAWN'
                      : path === QUOTES
                        ? 'MARKET_SUMMARIES_UNAVAILABLE'
                        : 'MARKET_ANALYSIS_MARKERS_UNAVAILABLE',
              },
            };
    } else if (
      path === '/api/v1/instruments' &&
      (exactQuery(url, {}) || exactQuery(url, { q: '600519' }))
    )
      body = {
        items: url.searchParams.has('q') ? [instruments[1]] : instruments,
        catalog_source: 'configured_candidate',
      };
    else if (path === '/api/v1/market-categories' && exactQuery(url, {}))
      body = categoryFixture(instruments.map((entry) => entry.id));
    else if (path === '/api/v1/watchlist' && exactQuery(url, {}))
      body = {
        items: instruments.map((instrument) => ({ instrument, added_at: '2026-10-19T12:00:00Z' })),
        total: 2,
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
  return {
    state,
    quotes,
    analysis,
    instruments,
    calls,
    rejected,
    errors,
    pending,
    expectedAssets,
    downloads,
  };
}

test('independent quote and registered/fixed-MA facts remain honest through failures and hidden Activity', async ({
  page,
  browser,
}, info) => {
  const setup = await fixtures(page),
    started = new Date().toISOString();
  const reads = (path: string) => setup.calls.filter((entry) => entry.path === path);
  const screenshots: { name: string; sha256: string; size: number }[] = [];
  const capture = async (name: string) => {
    const bytes = await page.screenshot({ path: info.outputPath(name), animations: 'disabled' });
    screenshots.push({ name, sha256: hash(bytes), size: bytes.length });
  };
  try {
    await page.goto(
      `/?${new URLSearchParams({ page: 'market', market_experiment_scope: 'real', market_experiment_instrument: STOCK })}`,
      { waitUntil: 'networkidle' },
    );
    await expect(page.locator('.stock-market')).toBeVisible();
    expect(reads(QUOTES)).toEqual([]);
    expect(reads(ANALYSIS)).toEqual([]);
    const directory = page.getByRole('region', { name: '品种目录与自选', exact: true });
    await directory.getByRole('button', { name: '展开品种与自选', exact: true }).click();
    const rows = directory.locator('.catalog-results > li'),
      aStatus = directory.locator('.catalog-quote-status'),
      bStatus = directory.locator('.catalog-analysis-status');
    await expect(aStatus).toHaveAttribute('data-current', 'true');
    await expect(bStatus).toHaveAttribute('data-current', 'true');
    await expect(rows).toHaveCount(2);
    expect(reads(QUOTES)).toHaveLength(1);
    expect(reads(ANALYSIS)).toHaveLength(1);
    const counts = () => directory.locator('.catalog-release-count');
    await expect(counts()).toHaveText(['注册发布 2', '注册发布 0']);
    await expect(rows.nth(0).locator('.catalog-ma-marker')).toContainText('历史回补 / 样本不足');
    await expect(rows.nth(0).locator('.catalog-analysis-date')).toHaveText('2026-10-19');
    await expect(rows.nth(1).locator('.catalog-ma-marker')).toHaveText('固定 MA 不适用');
    for (const [index, entry] of setup.quotes.items.entries()) {
      await expect(rows.nth(index).locator('.catalog-quote-price')).toContainText(
        summaryPrice(entry.quote!.price),
      );
      await expect(rows.nth(index).locator('.catalog-quote-price small')).toHaveText(
        `CNY / ${index === 0 ? '份' : '股'}`,
      );
      await expect(rows.nth(index).locator('time')).toHaveAttribute(
        'datetime',
        entry.quote!.trading_date,
      );
    }
    const geometry = await directory.evaluate((element) => ({
      client_width: document.documentElement.clientWidth,
      scroll_width: document.documentElement.scrollWidth,
      stars: [...element.querySelectorAll('.watchlist-star')].map((node) => {
        const rect = node.getBoundingClientRect();
        return { width: rect.width, height: rect.height };
      }),
      nested_stars: element.querySelectorAll('.instrument-choice .watchlist-star').length,
      numbers: [...element.querySelectorAll('.catalog-quote-price,.catalog-release-count')].map(
        (node) => ({
          text: node.textContent,
          client_width: node.clientWidth,
          scroll_width: node.scrollWidth,
        }),
      ),
    }));
    expect(geometry.scroll_width).toBeLessThanOrEqual(geometry.client_width + 1);
    expect(geometry.stars.every((rect) => rect.width >= 44 && rect.height >= 44)).toBe(true);
    expect(geometry.nested_stars).toBe(0);
    expect(geometry.numbers.every((rect) => rect.scroll_width <= rect.client_width + 1)).toBe(true);
    await page.evaluate(() => scrollTo(0, 0));
    await capture('normal.png');
    const evidence = directory.locator('details.catalog-analysis-evidence'),
      unchangedUrl = page.url();
    await evidence.locator(':scope > summary').click();
    await expect(evidence).toHaveAttribute('open', '');
    await expect(evidence).toContainText('同一草稿的v1、v2分别计数');
    await expect(evidence).toContainText('未启用、暂停、停止仍是登记');
    await expect(evidence).toContainText('固定MA不计入发布数量');
    const observation = setup.analysis.items[0].fixed_ma.observation!;
    const etfEvidence = evidence.getByRole('region', {
      name: `${setup.analysis.items[0].instrument.name} 分析标记依据`,
      exact: true,
    });
    for (const [label, value] of [
      ['原判断日期', observation.decision_date],
      ['原观察生成', observation.observed_at],
      ['固定规则版本', observation.strategy_version_id],
      ['原观察', observation.id],
      ['封存快照', observation.snapshot_id],
      ['封存输入', observation.input_hash],
    ] as const) {
      const entry = etfEvidence
        .locator('dl > div')
        .filter({ has: page.locator('dt').filter({ hasText: new RegExp(`^${label}$`) }) });
      await expect(entry).toHaveCount(1);
      await expect(entry.locator('dd')).toContainText(value);
    }
    await expect(etfEvidence).toContainText('回补 / 样本不足');
    await expect(etfEvidence).toContainText('INSUFFICIENT_SAMPLES');
    await expect(etfEvidence).toContainText('所列为历史观察');
    expect(page.url()).toBe(unchangedUrl);
    await evidence.scrollIntoViewIfNeeded();
    await capture('evidence.png');
    await evidence.locator(':scope > summary').click();
    const search = directory.getByLabel('搜索代码或名称', { exact: true });
    await search.fill('600519');
    await expect(rows).toHaveCount(1);
    await search.fill('');
    await expect(rows).toHaveCount(2);
    await directory.getByRole('button', { name: /^我的自选/ }).click();
    await expect(rows).toHaveCount(2);
    expect(reads(QUOTES)).toHaveLength(1);
    expect(reads(ANALYSIS)).toHaveLength(1);
    const aRead = directory.getByRole('button', { name: '重新读取报价', exact: true }),
      bRead = directory.getByRole('button', { name: '核对分析标记', exact: true });
    setup.state.phase = 'analysis-503';
    setup.state.analysis = 503;
    await bRead.click();
    await expect(bStatus).toHaveAttribute('data-current', 'false');
    await expect(bStatus).toContainText('分析本次未核对');
    await expect(counts()).toHaveText(['注册发布 2', '注册发布 0']);
    await expect(aStatus).toHaveAttribute('data-current', 'true');
    await expect(directory.locator('.catalog-quote-price')).toHaveCount(2);
    await directory.scrollIntoViewIfNeeded();
    await capture('offline.png');
    setup.state.phase = 'analysis-403';
    setup.state.analysis = 403;
    await bRead.click();
    await expect(counts()).toHaveCount(0);
    await expect(bStatus).toContainText('分析标记暂不可用');
    await expect(aStatus).toHaveAttribute('data-current', 'true');
    await expect(directory.locator('.catalog-quote-price')).toHaveCount(2);
    await capture('withdrawn.png');
    setup.state.phase = 'analysis-after-withdrawal';
    setup.state.analysis = 503;
    await bRead.click();
    await expect(bRead).toBeEnabled();
    await expect(counts()).toHaveCount(0);
    expect(reads(ANALYSIS).map((entry) => entry.status)).toEqual([200, 503, 403, 503]);
    setup.state.phase = 'analysis-recovered';
    setup.state.analysis = 200;
    await bRead.click();
    await expect(bStatus).toHaveAttribute('data-current', 'true');
    await expect(counts()).toHaveCount(2);
    setup.state.phase = 'quotes-403';
    setup.state.quotes = 403;
    await aRead.click();
    await expect(directory.locator('.catalog-quote-price')).toHaveCount(0);
    await expect(bStatus).toHaveAttribute('data-current', 'true');
    await expect(counts()).toHaveText(['注册发布 2', '注册发布 0']);
    setup.state.phase = 'quotes-recovered';
    setup.state.quotes = 200;
    await aRead.click();
    await expect(aStatus).toHaveAttribute('data-current', 'true');
    await expect(directory.locator('.catalog-quote-price')).toHaveCount(2);
    expect(reads(ANALYSIS)).toHaveLength(5);
    setup.state.phase = 'capacity';
    setup.state.analysis = 422;
    await bRead.click();
    await expect(bStatus).toContainText('登记候选超过200，未返回截断数量');
    await expect(bStatus).toHaveAttribute('data-current', 'false');
    await expect(counts()).toHaveText(['注册发布 2', '注册发布 0']);
    for (const marker of await directory.locator('.catalog-analysis-markers').all())
      await expect(marker).toHaveAttribute('data-current', 'false');
    setup.state.phase = 'before-hidden';
    setup.state.analysis = 200;
    await bRead.click();
    await expect(bStatus).toHaveAttribute('data-current', 'true');
    await evidence.locator(':scope > summary').click();
    await expect(evidence).toHaveAttribute('open', '');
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
    const aBeforeHidden = reads(QUOTES).length,
      bBeforeHidden = reads(ANALYSIS).length;
    setup.state.checked = '2026-10-20T12:01:05Z';
    await page.clock.fastForward(65_000);
    await page.evaluate(() => {
      window.dispatchEvent(new Event('visibilitychange'));
      window.dispatchEvent(new Event('online'));
    });
    await page.waitForTimeout(250);
    await page.waitForLoadState('networkidle');
    expect(reads(QUOTES)).toHaveLength(aBeforeHidden);
    expect(reads(ANALYSIS)).toHaveLength(bBeforeHidden);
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
    await expect(aStatus).toHaveAttribute('data-current', 'true');
    await expect(bStatus).toHaveAttribute('data-current', 'true');
    for (const endpoint of [QUOTES, ANALYSIS]) {
      expect(reads(endpoint).filter((entry) => entry.phase === 'hidden')).toEqual([]);
      expect(reads(endpoint).filter((entry) => entry.phase === 'returned')).toHaveLength(1);
    }
    expect(reads(QUOTES)).toHaveLength(aBeforeHidden + 1);
    expect(reads(ANALYSIS)).toHaveLength(bBeforeHidden + 1);
    await Promise.all(setup.pending);
    expect(setup.rejected).toEqual([]);
    expect(setup.errors).toEqual([]);
    expect(setup.calls.every((entry) => entry.method === 'GET')).toBe(true);
    expect(setup.downloads.some((entry) => entry.path === '/')).toBe(true);
    expect(setup.downloads.some((entry) => entry.path.endsWith('.js'))).toBe(true);
    await writeFile(
      info.outputPath('market-analysis-markers-proof.json'),
      JSON.stringify(
        {
          contract: 'market-analysis-markers-offline/v1',
          fixture: 'synthetic-public-DTOs-not-live-source',
          project: info.project.name,
          engineering_305_not_real_320: info.project.name === 'engineering-305',
          browser_version: browser.version(),
          viewport: page.viewportSize(),
          started_at: started,
          finished_at: new Date().toISOString(),
          browser_clock: 'test-only-65s-fast-forward',
          quotes: setup.quotes,
          analysis: setup.analysis,
          geometry,
          screenshots,
          screenshot_scope: 'actual viewport, not full evidence document',
          calls: setup.calls,
          hidden_reads: setup.calls.filter(
            (entry) => [QUOTES, ANALYSIS].includes(entry.path) && entry.phase === 'hidden',
          ),
          returned_reads: setup.calls.filter(
            (entry) => [QUOTES, ANALYSIS].includes(entry.path) && entry.phase === 'returned',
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
