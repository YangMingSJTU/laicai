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
import {
  parseStockProfile,
  type StockProfileResponse,
  type StockNumber,
  type StockEvidence,
} from '../src/market/stock-profile-api';
import {
  parseStockProfileRefresh,
  type StockProfileRefresh,
} from '../src/market/stock-profile-refresh-api';
import { stockDailyChange } from '../src/market/stock-daily-format';
import {
  parseStockDailyRefresh,
  type StockDailyRefresh,
} from '../src/market/stock-daily-refresh-api';

const enabled =
  process.env.LAICAI_STOCK_MARKET_SOURCE_LIVE === '1' &&
  process.env.LAICAI_E2E_DATABASE_ISOLATED === '1';
test.skip(!enabled, 'Explicit owned seven-source profile and daily browser opt-ins required');
const origin = 'http://127.0.0.1:8045';
const repository = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '../..');
const hash = (value: Buffer | string) => createHash('sha256').update(value).digest('hex');
const stockPath = `/api/v1/instruments/${STOCK_DAILY_ID}`;
const dailyPath = `${stockPath}/stock-daily`;
const refreshPath = `${stockPath}/stock-daily-refresh`;
const profilePath = `${stockPath}/stock-profile`;
const profileRefreshPath = `${stockPath}/stock-profile-refresh`;
type ProfileReady = Extract<StockProfileResponse, { data_mode: 'real' }>;
const target =
  '/?page=market&market_experiment_scope=real&market_experiment_instrument=XSHG%3A600519';
type Manifest = {
  contract: 'stock-market-browser/v1';
  schema_revision: '0046_forward_simulation';
  api_origin: typeof origin;
  created_at: string;
  daily: StockDailyReady;
  daily_refresh: StockDailyRefresh;
  profile: ProfileReady;
  profile_refresh: StockProfileRefresh;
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
    'daily_refresh',
    'profile',
    'profile_refresh',
    'assets',
  ]);
  expect(wire.contract).toBe('stock-market-browser/v1');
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
  expect(parseStockDailyRefresh(wire.daily_refresh, STOCK_DAILY_ID)).toEqual(wire.daily_refresh);
  expect(wire.daily_refresh.state).toBe('scheduled');
  expect(wire.daily_refresh.collection_enabled).toBe(true);
  expect(wire.daily_refresh.snapshot_id).toBe(wire.daily.snapshot.id);
  expect(wire.daily_refresh.receipt_id).toBe(wire.daily.receipt.id);
  expect(micros(wire.daily_refresh.checked_at)).toBeLessThanOrEqual(micros(wire.created_at));
  expect(parseStockProfile(wire.profile, STOCK_DAILY_ID)).toEqual(wire.profile);
  expect(wire.profile.data_mode).toBe('real');
  const profile = wire.profile.profile;
  expect(profile.source_contract).toBe('stock-profile/v3');
  expect(profile.parser_version).toBe('600519-display-profile/v3');
  for (const value of [
    profile.quote.pe_ttm,
    profile.quote.pb_mrq,
    profile.financials.revenue,
    profile.financials.net_profit,
  ]) {
    expect(value.value).not.toBeNull();
    expect(value.unknown_reason).toBeNull();
  }
  expect(profile.quote.trade_date).not.toBeNull();
  expect(profile.financials.period_end).not.toBeNull();
  expect(profile.financials.published_on).not.toBeNull();
  expect(profile.distributions.records.length).toBeGreaterThan(0);
  expect(parseStockProfileRefresh(wire.profile_refresh, STOCK_DAILY_ID)).toEqual(
    wire.profile_refresh,
  );
  expect(wire.profile_refresh.state).toBe('scheduled');
  expect(wire.profile_refresh.outcome).toBe('published');
  expect(wire.profile_refresh.collection_enabled).toBe(true);
  expect(wire.profile_refresh.snapshot_id).toBe(profile.snapshot_id);
  expect(wire.profile_refresh.receipt_id).toBe(wire.profile.latest_receipt.receipt_id);
  expect(wire.daily_refresh.outcome).toBe('published');
  for (const stamp of [
    profile.received_at,
    wire.profile.latest_receipt.received_at,
    wire.profile_refresh.checked_at,
  ])
    expect(micros(stamp)).toBeLessThanOrEqual(micros(wire.created_at));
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
const escaped = (value: string) => value.replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
const profileNumber = (value: StockNumber, digits = 2) => {
  expect(value.value).not.toBeNull();
  const rounded = decimalText(value.value!, digits, true);
  return rounded === '0' && /[1-9]/.test(value.value!)
    ? decimalText(value.value!, 12, true)
    : rounded;
};
const received = (value: string) =>
  new Intl.DateTimeFormat('zh-CN', {
    timeZone: 'Asia/Shanghai',
    dateStyle: 'short',
    timeStyle: 'medium',
    hour12: false,
  }).format(new Date(value));
function field(page: Page, region: Locator, label: string, selector = 'dl.stock-facts > div') {
  return region
    .locator(selector)
    .filter({ has: page.locator('dt').filter({ hasText: new RegExp(`^${escaped(label)}$`) }) });
}
async function exactField(
  page: Page,
  region: Locator,
  label: string,
  value: string | RegExp,
  selector?: string,
) {
  const row = field(page, region, label, selector);
  await expect(row).toHaveCount(1);
  await expect(row.locator('dd')).toHaveText(value);
}
const sourceLabels = {
  'sse-stock-company/v1': '上交所 · 公司概况',
  'sse-stock-shares/v1': '上交所 · 股本结构',
  'sse-stock-distributions/v1': '上交所 · 分红记录',
  'baostock-stock-basic/v1': 'BaoStock · 股票身份',
  'baostock-stock-quote/v1': 'BaoStock · 盘后价格与估值',
  'baostock-stock-profit/v1': 'BaoStock · 指定季度财务',
  'baostock-stock-industry/v1': 'BaoStock · 行业分类',
};
async function savedEvidence(page: Page, region: Locator, evidence: StockEvidence[]) {
  await expect(region.locator('dl.stock-evidence-list > div')).toHaveCount(7);
  for (const item of evidence) {
    const entry = region.locator('dl.stock-evidence-list > div').filter({
      has: page
        .locator('dt')
        .filter({ hasText: new RegExp(`^${escaped(sourceLabels[item.source_id])}$`) }),
    });
    await expect(entry).toHaveCount(1);
    await expect(entry.locator('dd > p')).toHaveText(
      `${received(item.received_at)} · 北京时间收取`,
    );
    await expect(
      entry.locator('code').filter({ hasText: new RegExp(`^${escaped(item.evidence_url)}$`) }),
    ).toHaveCount(1);
    await expect(entry.getByText(`SHA-256 ${item.body_sha256}`, { exact: true })).toHaveCount(1);
    await expect(
      entry.getByText(`${item.source_id} · ${item.parser_version}`, { exact: true }),
    ).toHaveCount(1);
    await expect(entry.locator('a')).toHaveCount(0);
  }
}

test('actual current seven-source profile and independent daily facts stay on the same page', async ({
  page,
  browser,
}, info) => {
  const filename = process.env.LAICAI_STOCK_MARKET_BROWSER_MANIFEST!;
  expect(path.isAbsolute(filename)).toBe(true);
  expect(path.resolve(filename).startsWith(path.join(repository, 'artifacts') + path.sep)).toBe(
    true,
  );
  expect((await fs.stat(filename)).size).toBeLessThanOrEqual(256 * 1024);
  const raw = await fs.readFile(filename),
    manifestHash = hash(raw);
  expect(manifestHash).toBe(process.env.LAICAI_STOCK_MARKET_BROWSER_MANIFEST_SHA256);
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
  const profileResponse = page.waitForResponse(
    (response) => decodeURIComponent(new URL(response.url()).pathname) === profilePath,
  );
  const profileRefreshResponse = page.waitForResponse(
    (response) => decodeURIComponent(new URL(response.url()).pathname) === profileRefreshPath,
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
  for (const [key, value] of Object.entries(wire.daily_refresh)) {
    if (key !== 'checked_at' && key !== 'expires_at')
      expect(refresh[key as keyof StockDailyRefresh]).toEqual(value);
  }
  expect(micros(refresh.checked_at)).toBeGreaterThanOrEqual(micros(started));
  expect(micros(refresh.checked_at)).toBeGreaterThanOrEqual(micros(wire.daily_refresh.checked_at));
  // JavaScript's millisecond reading bounds the last microsecond of its observed millisecond.
  expect(micros(refresh.checked_at)).toBeLessThanOrEqual(micros(new Date().toISOString()) + 999n);
  const savedProfileResponse = await profileResponse;
  expect(savedProfileResponse.status()).toBe(200);
  expect(new URL(savedProfileResponse.url()).search).toBe('');
  expect(savedProfileResponse.headers()['cache-control']).toBe('no-store');
  const profileBody: unknown = await savedProfileResponse.json();
  expect(parseStockProfile(profileBody, STOCK_DAILY_ID)).toEqual(wire.profile);
  const savedProfileRefresh = await profileRefreshResponse;
  expect(savedProfileRefresh.status()).toBe(200);
  expect(new URL(savedProfileRefresh.url()).search).toBe('');
  expect(savedProfileRefresh.headers()['cache-control']).toBe('no-store');
  const profileRefreshBody: unknown = await savedProfileRefresh.json();
  const profileRefresh = parseStockProfileRefresh(profileRefreshBody, STOCK_DAILY_ID);
  for (const [key, value] of Object.entries(wire.profile_refresh)) {
    if (key !== 'checked_at' && key !== 'expires_at')
      expect(profileRefresh[key as keyof StockProfileRefresh]).toEqual(value);
  }
  expect(micros(profileRefresh.checked_at)).toBeGreaterThanOrEqual(micros(started));
  expect(micros(profileRefresh.checked_at)).toBeGreaterThanOrEqual(
    micros(wire.profile_refresh.checked_at),
  );
  expect(micros(profileRefresh.checked_at)).toBeLessThanOrEqual(
    micros(new Date().toISOString()) + 999n,
  );
  const core = page.getByRole('region', { name: '当前股票', exact: true }),
    chart = page.getByRole('region', { name: '股票日线走势', exact: true }),
    market = page.locator('.stock-market');
  await expect(core.getByRole('heading', { name: '贵州茅台', exact: true })).toBeVisible();
  await expect(core.getByText(`${latest.date} 独立日线收盘`, { exact: true })).toBeVisible();
  await expect(core.getByText(decimalText(latest.close, 10, true), { exact: true })).toBeVisible();
  const change = stockDailyChange(latest.close, latest.preclose);
  await expect(core.getByText(change.percent, { exact: true })).toBeVisible();
  await expect(core.getByText('较来源昨收 · 非收益', { exact: true })).toBeVisible();
  const profile = wire.profile.profile;
  for (const [label, value] of [
    ['市盈率 PE TTM', profile.quote.pe_ttm],
    ['市净率 PB MRQ', profile.quote.pb_mrq],
  ] as const) {
    const metric = field(page, core, label, 'dl.stock-core-metrics > div');
    await expect(metric).toHaveCount(1);
    await expect(metric.locator('dd')).toHaveText(
      new RegExp(`^${escaped(profileNumber(value))}\\s*倍$`),
    );
    await expect(metric.locator('p')).toHaveText(`资料日期 ${profile.quote.trade_date}`);
  }
  const latestDistribution = profile.distributions.records[0];
  const dividendMetric = field(page, core, '所列最近每股分红', 'dl.stock-core-metrics > div');
  await expect(dividendMetric).toHaveCount(1);
  await expect(dividendMetric.locator('dd')).toHaveText(
    new RegExp(
      `^${escaped(decimalText(latestDistribution.gross_cash_per_share, 12, true))}\\s*元 · 税前$`,
    ),
  );
  await expect(dividendMetric.locator('p')).toHaveText(`${latestDistribution.ex_date} 除息`);
  await exactField(page, core, 'TTM 股息率', '待核验', 'dl.stock-core-metrics > div');
  await expect(core).toContainText('日线与资料各自独立截止；估值不沿用日线日期。');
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
  if (page.viewportSize()!.width >= 1280) {
    expect(await page.evaluate(() => window.scrollY)).toBe(0);
    const readFirstViewport = () =>
      picture.locator('canvas').evaluate((element) => {
        const canvas = element as HTMLCanvasElement;
        const rect = canvas.getBoundingClientRect();
        const header = document.querySelector('.site-header')!.getBoundingClientRect();
        const pixels = canvas
          .getContext('2d')!
          .getImageData(0, 0, canvas.width, canvas.height).data;
        let blue = 0;
        for (let index = 0; index < pixels.length; index += 4)
          if (
            pixels[index + 3] > 100 &&
            pixels[index + 2] > 150 &&
            pixels[index + 2] > pixels[index] + 60 &&
            pixels[index + 1] < 180
          )
            blue++;
        return {
          top: rect.top,
          bottom: rect.bottom,
          width: rect.width,
          height: rect.height,
          headerBottom: header.bottom,
          viewportHeight: document.documentElement.clientHeight,
          blue,
        };
      });
    await expect.poll(async () => (await readFirstViewport()).blue).toBeGreaterThan(30);
    const firstViewport = await readFirstViewport();
    const primaryMetrics = core.locator('.stock-primary-price, .stock-core-metrics > div');
    await expect(primaryMetrics).toHaveCount(5);
    const primaryGeometry = await primaryMetrics.evaluateAll((elements) =>
      elements.map((element) => {
        const rect = element.getBoundingClientRect();
        const hit = document.elementFromPoint(
          rect.left + rect.width / 2,
          rect.top + rect.height / 2,
        );
        return {
          top: rect.top,
          bottom: rect.bottom,
          left: rect.left,
          right: rect.right,
          width: rect.width,
          height: rect.height,
          unobscured: hit !== null && element.contains(hit),
        };
      }),
    );
    const geometryPath = info.outputPath('stock-core-first-viewport.json');
    await fs.writeFile(
      geometryPath,
      JSON.stringify({ canvas: firstViewport, core: primaryGeometry }, null, 2) + '\n',
      { flag: 'wx' },
    );
    await info.attach('stock-core-first-viewport', {
      path: geometryPath,
      contentType: 'application/json',
    });
    expect(firstViewport.width).toBeGreaterThanOrEqual(480);
    expect(firstViewport.height).toBeGreaterThanOrEqual(240);
    expect(firstViewport.blue).toBeGreaterThan(30);
    expect(firstViewport.top).toBeGreaterThanOrEqual(firstViewport.headerBottom);
    expect(firstViewport.bottom).toBeLessThanOrEqual(firstViewport.viewportHeight);
    for (const metric of await primaryMetrics.all()) {
      await expect(metric).toBeInViewport({ ratio: 1 });
      expect(
        await metric.evaluate((element) => {
          const rect = element.getBoundingClientRect();
          const header = document.querySelector('.site-header')!.getBoundingClientRect();
          const hit = document.elementFromPoint(
            rect.left + rect.width / 2,
            rect.top + rect.height / 2,
          );
          return rect.top >= header.bottom && hit !== null && element.contains(hit);
        }),
      ).toBe(true);
    }
  }
  await expect(
    market.getByText('独立日线仅供本地盘后展示，不授予研究、预测、模拟或交易许可。', {
      exact: true,
    }),
  ).toBeVisible();
  await expect(page.getByText('本地服务', { exact: true })).toBeVisible();
  expect(await page.getByText('视觉预览 · 演示数据', { exact: true }).count()).toBe(0);
  const dailyGets = () => requests.filter((request) => request.path === dailyPath);
  const refreshGets = () => requests.filter((request) => request.path === refreshPath);
  const profileGets = () => requests.filter((request) => request.path === profilePath);
  const profileRefreshGets = () =>
    requests.filter((request) => request.path === profileRefreshPath);
  expect(dailyGets()).toEqual([{ method: 'GET', path: dailyPath, query: '', status: 200 }]);
  expect(refreshGets()).toEqual([{ method: 'GET', path: refreshPath, query: '', status: 200 }]);
  expect(profileGets()).toEqual([{ method: 'GET', path: profilePath, query: '', status: 200 }]);
  expect(profileRefreshGets()).toEqual([
    { method: 'GET', path: profileRefreshPath, query: '', status: 200 },
  ]);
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
  // The combined details viewport is captured below after all independent profile evidence is verified.
  const company = page.getByRole('region', { name: '公司与股本', exact: true });
  const financials = page.getByRole('region', { name: '报告期财务', exact: true });
  const distributions = page.getByRole('region', { name: '分红记录', exact: true });
  const sources = page.getByRole('region', { name: '股票资料来源', exact: true });
  await expect(company.locator('.stock-company-name')).toHaveText(profile.company.full_name);
  await exactField(page, company, '上市日期', profile.company.listing_date);
  await company.getByText('展开分类口径与股本说明', { exact: true }).click();
  await expect(company).toContainText('万股；不能作为精确股数');
  await expect(financials.getByText('2026 Q2', { exact: true })).toBeVisible();
  await expect(financials).toContainText('明确查询2026年第2季度；不声称是最新财报。');
  await exactField(page, financials, '报告期末', profile.financials.period_end!);
  await exactField(page, financials, '发布日期', profile.financials.published_on!);
  await financials.getByText('展开原值与财务口径', { exact: true }).click();
  await exactField(
    page,
    financials,
    '主营业务收入原值',
    `${profileNumber(profile.financials.revenue, 12)} 元人民币`,
  );
  await exactField(
    page,
    financials,
    '净利润原值',
    `${profileNumber(profile.financials.net_profit, 12)} 元人民币`,
  );
  await expect(financials).toContainText(
    '收入与净利润仅为来源报告值；不另行推导TTM、季度增量、归母口径或增长率。',
  );
  await expect(distributions).toContainText(
    '实施与支付状态未核验；仅列本次取得的第1页记录，不代表完整历史或TTM覆盖',
  );
  await expect(distributions.locator('.stock-distribution-list > article')).toHaveCount(
    profile.distributions.records.length,
  );
  for (const [index, record] of profile.distributions.records.entries()) {
    expect(record.status).toBe('reported');
    expect(record.implementation_status).toBe('unverified');
    expect(record.payment_status).toBe('unverified');
    const article = distributions.locator('.stock-distribution-list > article').nth(index);
    for (const [label, value] of [
      ['除息日', record.ex_date],
      ['登记日', record.record_date],
    ] as const) {
      const entry = article
        .locator(':scope > div')
        .filter({ has: page.locator('span').filter({ hasText: new RegExp(`^${label}$`) }) });
      await expect(entry).toHaveCount(1);
      await expect(entry.locator('strong')).toHaveText(value);
    }
    const cash = article
      .locator(':scope > div')
      .filter({ has: page.locator('span').filter({ hasText: /^每股税前现金$/ }) });
    await expect(cash).toHaveCount(1);
    await expect(cash.locator('strong')).toHaveText(
      new RegExp(`^${escaped(decimalText(record.gross_cash_per_share, 12, true))}\\s*元 / 股$`),
    );
  }
  await distributions.getByText('展开分红日期、税务与覆盖说明', { exact: true }).click();
  await expect(distributions).toContainText('登记日、除息日不作为到账日。');
  await expect(distributions).toContainText('TTM股息率保持未知；这些记录不触发模拟账户现金入账。');
  await expect(distributions).not.toContainText('已实施');
  await expect(distributions).not.toContainText('到账成功');
  const profileStatus = sources.locator('.stock-refresh-status');
  await expect(profileStatus).toHaveCount(1);
  await expect(profileStatus.getByText('按计划核查股票资料来源', { exact: true })).toBeVisible();
  await profileStatus.getByText('展开股票核查记录与计划', { exact: true }).click();
  for (const [label, value] of [
    ['最近尝试', profileRefresh.last_attempt_at],
    ['最近尝试结束', profileRefresh.last_finished_at],
    ['最近核查成功', profileRefresh.last_success_at],
  ] as const)
    await exactField(page, profileStatus, label, `${received(value!)} · 北京时间`);
  await exactField(
    page,
    profileStatus,
    '下次核查计划',
    `${received(profileRefresh.next_attempt_at!)} · 北京时间；仅是计划`,
  );
  await exactField(page, profileStatus, '最近成功快照', profile.snapshot_id);
  await exactField(page, profileStatus, '最近成功收据', wire.profile.latest_receipt.receipt_id);
  await exactField(
    page,
    sources,
    '原始资料快照收取',
    `${received(profile.received_at)} · 北京时间`,
    'dl.stock-receipts > div',
  );
  await exactField(
    page,
    sources,
    '最近来源收取',
    `${received(wire.profile.latest_receipt.received_at)} · 北京时间`,
    'dl.stock-receipts > div',
  );
  const recent = sources
    .locator('details')
    .filter({ has: page.getByText('展开最近收取依据与指纹', { exact: true }) });
  await expect(recent).toHaveCount(1);
  await recent.locator(':scope > summary').click();
  await savedEvidence(page, recent, wire.profile.latest_receipt.evidence);
  await exactField(page, recent, '最近收据', wire.profile.latest_receipt.receipt_id);
  await exactField(page, recent, '最近证据摘要', wire.profile.latest_receipt.evidence_digest);
  const original = sources
    .locator('details')
    .filter({ has: page.getByText('展开原始快照与原始依据', { exact: true }) });
  await expect(original).toHaveCount(1);
  await original.locator(':scope > summary').click();
  await savedEvidence(page, original, [
    profile.company.evidence,
    profile.company.identity_evidence,
    profile.shares.evidence,
    profile.quote.evidence,
    profile.financials.evidence,
    profile.industry.evidence,
    profile.distributions.evidence,
  ]);
  await exactField(page, original, '原始资料快照', profile.snapshot_id);
  await expect(sources).toContainText(
    '以下仅为首次保存此批事实时的依据，不与上方最近收据混为同一次收取。',
  );
  await geometry(page, market);
  // One real reported-distribution viewport; company/Q2/source evidence remains on this same long page.
  await distributions.evaluate((section) =>
    section.scrollIntoView({ block: 'start', behavior: 'instant' }),
  );
  await headingBelowHeader(distributions.getByRole('heading', { name: '分红记录', exact: true }));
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
  expect(profileGets()).toHaveLength(1);
  expect(profileRefreshGets()).toHaveLength(1);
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
    info.outputPath('stock-market-proof.json'),
    JSON.stringify({
      contract: 'stock-market-browser-proof/v1',
      project: info.project.name,
      manifest_sha256: manifestHash,
      started_at: started,
      finished_at: new Date().toISOString(),
      browser_version: browser.version(),
      viewport: page.viewportSize(),
      client_width: width,
      layout_checked: true,
      daily: body,
      daily_refresh: refreshBody,
      profile: profileBody,
      profile_refresh: profileRefreshBody,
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
