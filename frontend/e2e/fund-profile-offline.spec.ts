import { readFile } from 'node:fs/promises';
import { extname, resolve, sep } from 'node:path';
import { fileURLToPath } from 'node:url';
import { expect, test, type Locator, type Page, type TestInfo } from '@playwright/test';
import {
  createTestService,
  TEST_INSTRUMENT,
  TEST_OVERVIEW,
  TEST_SECTION,
  categoryFixture,
} from '../src/market/api.test-support';
import {
  FUND_PROFILE_ID,
  parseFundProfile,
  type FundProfileBatch,
  type PublishedFundProfile,
} from '../src/market/fund-profile-api';
import { ALERT_COVERAGE } from '../src/platform/alerts-api';
import { testAttention } from '../src/platform/alerts.test-support';
import { monitorFixture } from '../src/platform/incident-monitor.test-support';
import { scanFixture } from './scan-fixtures';
import { publishedFixture } from '../src/market/published.test-support';
import { fundProfileRefreshFixture } from '../src/market/fund-profile-refresh.test-support';

const ORIGIN = 'https://laicai.invalid',
  DIST = fileURLToPath(new URL('../dist/', import.meta.url));
const PROFILE = `/api/v1/instruments/${FUND_PROFILE_ID}/profile`;
const NOW = '2026-10-19T14:00:00Z';
const mime: Record<string, string> = {
  '.html': 'text/html',
  '.js': 'text/javascript',
  '.css': 'text/css',
  '.svg': 'image/svg+xml',
  '.woff2': 'font/woff2',
  '.png': 'image/png',
};
function decode(value: string): string {
  return value.replace(/&(?:quot|apos|lt|gt|amp);|&#(?:\d+|x[0-9a-fA-F]+);/g, (entity) => {
    if (entity.startsWith('&#x'))
      return String.fromCodePoint(Number.parseInt(entity.slice(3, -1), 16));
    if (entity.startsWith('&#')) return String.fromCodePoint(Number(entity.slice(2, -1)));
    return (
      { '&quot;': '"', '&apos;': "'", '&lt;': '<', '&gt;': '>', '&amp;': '&' } as Record<
        string,
        string
      >
    )[entity];
  });
}
async function captures(file: string, property: string): Promise<unknown[]> {
  const xml = await readFile(
    fileURLToPath(new URL(`../../artifacts/${file}`, import.meta.url)),
    'utf8',
  );
  expect(xml).not.toMatch(/(?:failures|errors|skipped)="[1-9]/);
  return Array.from(
    xml.matchAll(new RegExp(`<property name="${property}" value="([^"]*)"\\s*\\/>`, 'g')),
  ).map((match) => JSON.parse(decode(match[1])));
}
async function actualProfiles() {
  const records = (await captures(
    'fund-profiles-owned-pg-20261019.xml',
    'fund_profile_public_dto',
  )) as { path: string; query: Record<string, string>; payload: unknown }[];
  const sources = (await captures(
    'fund-profile-source-live-v3-20261019.xml',
    'fund_profile_source_batch',
  )) as FundProfileBatch[];
  expect(records).toHaveLength(4);
  expect(sources).toHaveLength(1);
  for (const record of records) {
    expect(record.path).toBe(PROFILE);
    expect(record.query).toEqual({});
  }
  const pages = records.map((record) => parseFundProfile(record.payload, FUND_PROFILE_ID));
  const reported = pages.find(
    (value): value is PublishedFundProfile =>
      value.data_mode === 'real' &&
      value.summary.report.received_at === sources[0].report.received_at,
  )!;
  expect(reported).toBeDefined();
  const { snapshot_id: snapshot, ...batch } = reported.summary;
  expect(snapshot).toMatch(/^[a-f0-9]{64}$/);
  expect(batch).toEqual(sources[0]);
  return { reported, empty: pages.find((value) => value.data_mode === 'unavailable')! };
}
async function fixture(page: Page, syntheticQuote = false) {
  const actual = await actualProfiles();
  const source = createTestService();
  const instrument = structuredClone(TEST_INSTRUMENT);
  if (syntheticQuote) instrument.verification_status = 'verified';
  instrument.name = syntheticQuote
    ? '工程夹具 · 行情合成（报告资料为真实公开响应）'
    : '界面验收 ETF · 仅报告资料为真实公开响应';
  instrument.capabilities.profile = {
    status: 'available',
    reason_code: 'FUND_REPORTED_PROFILE',
    reason: '固定报告期资料，不代表当前规模或费率。',
  };
  instrument.capabilities.research = {
    status: 'disabled',
    reason_code: 'UI_FIXTURE_QUOTE_ONLY',
    reason: '界面验收夹具，未接通当前研究输出。',
  };
  const synthetic = publishedFixture(FUND_PROFILE_ID, 'synthetic-profile-quote');
  synthetic.overview.instrument = instrument;
  synthetic.overview.data_mode = 'real';
  synthetic.overview.strategy = null;
  Object.assign(synthetic.context, { strategy_result_id: null });
  synthetic.overview.quality.reason =
    '工程夹具 · 行情合成；仅核验布局，不代表当前或真实交易价格。报告资料保留实际公开响应。';
  const overview = syntheticQuote ? synthetic.overview : { ...TEST_OVERVIEW, instrument };
  const behavior = { failure: null as null | 403 | 404 | 503 | 'bad200' | 'empty' };
  const rejected: string[] = [],
    errors: string[] = [],
    calls: { path: string; params: [string, string][] }[] = [];
  const allowed = new Set([
    '/api/v1/market-categories',
    '/api/v1/instruments',
    '/api/v1/watchlist',
    '/api/v1/research/collection-status',
    '/api/v1/research/runs',
    '/api/v1/system/incident-monitor',
    '/api/v1/system/scans',
    '/api/v1/system/alerts',
    ...['overview', 'bars', 'profile', 'profile-refresh', 'distributions', 'observations'].map(
      (name) => `/api/v1/instruments/${FUND_PROFILE_ID}/${name}`,
    ),
  ]);
  page.on('pageerror', (error) => errors.push(error.message));
  await page.clock.install({ time: new Date(NOW) });
  await page.addInitScript(() => sessionStorage.setItem('laicai.mode', '"real"'));
  await page.route('**/*', async (route) => {
    const request = route.request(),
      url = new URL(request.url()),
      path = decodeURIComponent(url.pathname);
    if (url.origin !== ORIGIN || request.method() !== 'GET') {
      rejected.push(`${request.method()} ${url.origin}${path}`);
      await route.abort('blockedbyclient');
      return;
    }
    if (!path.startsWith('/api/')) {
      if (path === '/favicon.ico') {
        await route.fulfill({ status: 204, body: '' });
        return;
      }
      const relative = path === '/' ? 'index.html' : path.slice(1),
        asset = resolve(DIST, relative);
      if (
        !(relative === 'index.html' || /^assets\/[A-Za-z0-9._-]+$/.test(relative)) ||
        !asset.startsWith(`${resolve(DIST)}${sep}`) ||
        !mime[extname(asset)]
      ) {
        rejected.push(`asset ${path}`);
        await route.abort('blockedbyclient');
        return;
      }
      await route.fulfill({
        status: 200,
        contentType: mime[extname(asset)],
        body: await readFile(asset),
      });
      return;
    }
    if (!allowed.has(path)) {
      rejected.push(`API ${path}`);
      await route.abort('blockedbyclient');
      return;
    }
    calls.push({ path, params: [...url.searchParams] });
    let body: unknown;
    if (path === PROFILE) {
      expect([...url.searchParams]).toEqual([]);
      if (typeof behavior.failure === 'number') {
        await route.fulfill({
          status: behavior.failure,
          contentType: 'text/html',
          body: 'PRIVATE_PROFILE_REFUSAL',
        });
        return;
      }
      body =
        behavior.failure === 'empty'
          ? actual.empty
          : behavior.failure === 'bad200'
            ? { ...actual.reported, as_of: '2026-10-19' }
            : actual.reported;
    } else if (path.endsWith('/profile-refresh')) {
      expect([...url.searchParams]).toEqual([]);
      // Operational configuration is synthetic and disabled in this report-only harness.
      body = fundProfileRefreshFixture('disabled');
    } else if (path === '/api/v1/instruments') {
      expect(
        [...url.searchParams.keys()].every((key) =>
          ['q', 'category_id', 'asset_type', 'venue'].includes(key),
        ),
      ).toBe(true);
      for (const key of url.searchParams.keys())
        expect(url.searchParams.getAll(key)).toHaveLength(1);
      body = { items: [instrument], catalog_source: 'registered_catalog' };
    } else if (path === '/api/v1/market-categories') {
      expect([...url.searchParams]).toEqual([]);
      body = categoryFixture([FUND_PROFILE_ID]);
    } else if (path.endsWith('/overview')) {
      expect([...url.searchParams]).toEqual([]);
      body = overview;
    } else if (
      path.endsWith('/bars') ||
      path.endsWith('/observations') ||
      path.endsWith('/distributions')
    ) {
      expect(
        [...url.searchParams.keys()].every((key) =>
          ['view_context', 'interval', 'limit'].includes(key),
        ),
      ).toBe(true);
      body =
        syntheticQuote && path.endsWith('/bars')
          ? { ...synthetic.barResponse, data_mode: 'real' }
          : path.endsWith('/bars')
            ? { ...TEST_SECTION, session_projection: null }
            : TEST_SECTION;
    } else if (path === '/api/v1/system/incident-monitor') {
      expect([...url.searchParams]).toEqual([['scope', 'real']]);
      body = monitorFixture('real', NOW);
    } else if (path === '/api/v1/system/scans') {
      expect([...url.searchParams]).toEqual([['scope', 'real']]);
      body = scanFixture('real', NOW);
    } else if (path === '/api/v1/system/alerts') {
      expect([...url.searchParams]).toEqual([
        ['scope', 'real'],
        ['status', 'active'],
        ['limit', '20'],
      ]);
      body = {
        scope: 'real',
        checked_at: NOW,
        coverage: [...ALERT_COVERAGE],
        counts: { active: 0, waiting: 0, recovered: 0, closed: 0 },
        attention: testAttention([]),
        filtered_count: 0,
        items: [],
        next_cursor: null,
      };
    } else {
      expect([...url.searchParams]).toEqual([]);
      body = await (await source.fetch(url.href)).json();
    }
    await route.fulfill({
      status: 200,
      contentType: 'application/json',
      body: JSON.stringify(body),
    });
  });
  return { actual, behavior, rejected, errors, calls };
}
const profile = (page: Page) => page.getByRole('region', { name: '基金资料', exact: true });
async function open(page: Page) {
  await page.goto(
    `${ORIGIN}/?page=market&market_observation_scope=real&market_observation_instrument=XSHG%3A510300&market_observation_kind=fixed`,
  );
  await expect(profile(page).getByText('948.72亿元', { exact: true })).toBeVisible();
}
async function shot(page: Page, anchor: Locator, info: TestInfo, name: string) {
  await anchor.evaluate((element) => {
    const header = document.querySelector('.site-header')?.getBoundingClientRect().height ?? 104;
    window.scrollTo({
      top: scrollY + element.getBoundingClientRect().top - header - 14,
      behavior: 'instant',
    });
  });
  expect(
    await page.evaluate(
      () => document.documentElement.scrollWidth <= document.documentElement.clientWidth + 1,
    ),
  ).toBe(true);
  await page.screenshot({ path: info.outputPath(name), animations: 'disabled' });
}
function clean(state: Awaited<ReturnType<typeof fixture>>) {
  expect(state.rejected).toEqual([]);
  expect(state.errors).toEqual([]);
}
function unrelated(state: Awaited<ReturnType<typeof fixture>>) {
  return state.calls.filter(
    (call) => call.path !== PROFILE && !call.path.endsWith('/profile-refresh'),
  );
}
async function unchanged(
  page: Page,
  sourceUrl: string,
  calls: unknown[],
  state: Awaited<ReturnType<typeof fixture>>,
) {
  expect(page.url()).toBe(sourceUrl);
  expect(unrelated(state)).toEqual(calls);
  await expect(page.getByRole('combobox', { name: '选择市场策略', exact: true })).toHaveValue(
    'fixed',
  );
  await expect(page.getByRole('region', { name: '所选实验摘要', exact: true })).toContainText(
    '尚未选择实验',
  );
}

for (const viewport of [
  { width: 1440, height: 900 },
  { width: 1024, height: 768 },
  { width: 390, height: 844 },
])
  test(`offline actual public profile and same-page evidence ${viewport.width}`, async ({
    page,
  }, info) => {
    await page.setViewportSize(viewport);
    const state = await fixture(page);
    await open(page);
    const section = profile(page);
    await expect(section).toContainText('报告期 2026-01-01 — 2026-06-30');
    await expect(section).toContainText('0.15%');
    await expect(section).toContainText('托管费 0.05% / 年');
    await expect(section).not.toContainText('股息率');
    await shot(page, section, info, `fund-profile-${viewport.width}-core.png`);
    await section.getByRole('button', { name: '展开报告资料与来源', exact: true }).click();
    await expect(section.getByText('94,872,183,996.4 元人民币', { exact: true })).toBeVisible();
    await expect(
      section.getByText(state.actual.reported.summary.report.document_sha256, { exact: true }),
    ).toBeVisible();
    await expect(
      section.getByText('5.0157 元 / 份；不是实时交易价格', { exact: true }),
    ).toBeVisible();
    await expect(section.getByRole('link')).toHaveCount(1);
    await expect(
      section.getByRole('link', { name: '上海证券交易所', exact: true }),
    ).toHaveAttribute('href', 'https://www.sse.com.cn');
    await shot(
      page,
      section.getByText('报告实际获取', { exact: true }),
      info,
      `fund-profile-${viewport.width}-details.png`,
    );
    expect(state.calls.filter((call) => call.path === PROFILE)).toHaveLength(1);
    clean(state);
  });
for (const failure of [403, 404, 'bad200'] as const)
  test(`offline ${failure} withdraws the profile without touching observation or account context`, async ({
    page,
  }) => {
    const state = await fixture(page);
    await open(page);
    const url = page.url(),
      prior = structuredClone(unrelated(state));
    state.behavior.failure = failure;
    await profile(page).getByRole('button', { name: '刷新基金资料', exact: true }).click();
    await expect(profile(page).getByRole('alert')).toBeVisible();
    await expect(profile(page).getByText('948.72亿元', { exact: true })).toHaveCount(0);
    await expect(
      profile(page).getByRole('button', { name: '展开报告资料与来源', exact: true }),
    ).toHaveCount(0);
    await expect(profile(page)).not.toContainText('PRIVATE_PROFILE_REFUSAL');
    state.behavior.failure = 503;
    await profile(page).getByRole('button', { name: '重试此区块', exact: true }).click();
    await expect(profile(page).getByRole('alert')).toBeVisible();
    await expect(profile(page).getByText('948.72亿元', { exact: true })).toHaveCount(0);
    await unchanged(page, url, prior, state);
    clean(state);
  });
test('offline 503 preserves only the dated verified profile and retries its own GET', async ({
  page,
}) => {
  const state = await fixture(page);
  await open(page);
  const url = page.url(),
    prior = structuredClone(unrelated(state));
  await profile(page).getByRole('button', { name: '展开报告资料与来源', exact: true }).click();
  state.behavior.failure = 503;
  await profile(page).getByRole('button', { name: '刷新基金资料', exact: true }).click();
  await expect(profile(page).getByText('基金资料刷新未完成', { exact: true })).toBeVisible();
  await expect(profile(page).getByText('948.72亿元', { exact: true })).toBeVisible();
  await expect(profile(page)).toContainText('保留所列报告期的已核验快照');
  await expect(
    profile(page).getByRole('button', { name: '收起报告资料与来源', exact: true }),
  ).toBeVisible();
  state.behavior.failure = null;
  await profile(page).getByRole('button', { name: '重试此区块', exact: true }).click();
  await expect(profile(page).getByRole('alert')).toHaveCount(0);
  await unchanged(page, url, prior, state);
  clean(state);
});
test('offline captured empty profile never becomes zero assets or annual rates', async ({
  page,
}) => {
  const state = await fixture(page);
  state.behavior.failure = 'empty';
  await page.goto(`${ORIGIN}/?page=market`);
  await expect(profile(page).getByText('基金资料尚未接入', { exact: true })).toBeVisible();
  await expect(profile(page)).toContainText('尚未收取已核验的官方基金报告资料');
  await expect(profile(page)).not.toContainText('0.00%');
  await expect(profile(page).getByText('948.72亿元', { exact: true })).toHaveCount(0);
  clean(state);
});

for (const viewport of [
  { width: 1440, height: 900 },
  { width: 1024, height: 768 },
  { width: 390, height: 844 },
])
  test(`offline synthetic quote fixture shares real reported profile observer ${viewport.width}`, async ({
    page,
  }, info) => {
    await page.setViewportSize(viewport);
    const state = await fixture(page, true);
    await open(page);
    const quote = page.getByRole('region', { name: '当前品种', exact: true });
    await expect(quote.getByRole('heading', { level: 1 })).toContainText('工程夹具 · 行情合成');
    await expect(quote.locator('.fund-profile-quote-stat')).toContainText('948.72亿元');
    await expect(quote.locator('.fund-profile-quote-stat')).toContainText(
      '截至 2026-06-30 · 报告期末',
    );
    await expect(quote.locator('.core-metrics > div')).toHaveCount(4);
    await expect(quote.locator('.primary-price strong')).toHaveText('2.430');
    await expect(profile(page)).toContainText('948.72亿元');
    expect(state.calls.filter((call) => call.path === PROFILE)).toHaveLength(1);
    await expect(page.locator('.price-chart canvas')).toHaveCount(1);
    await shot(page, quote, info, `fund-profile-${viewport.width}-synthetic-quote.png`);
    const url = page.url(),
      prior = structuredClone(unrelated(state));
    state.behavior.failure = 503;
    await profile(page).getByRole('button', { name: '刷新基金资料', exact: true }).click();
    await expect(profile(page).getByRole('alert')).toBeVisible();
    await expect(quote.locator('.fund-profile-quote-stat')).toContainText('948.72亿元');
    await expect(quote.locator('.fund-profile-quote-stat')).toContainText('资料刷新未完成');
    state.behavior.failure = null;
    await profile(page).getByRole('button', { name: '重试此区块', exact: true }).click();
    await expect(profile(page).getByRole('alert')).toHaveCount(0);
    state.behavior.failure =
      viewport.width === 1440 ? 403 : viewport.width === 1024 ? 404 : 'bad200';
    await profile(page).getByRole('button', { name: '刷新基金资料', exact: true }).click();
    await expect(profile(page).getByRole('alert')).toBeVisible();
    await expect(quote.locator('.fund-profile-quote-stat')).toHaveCount(0);
    await expect(quote.getByText('开盘', { exact: true })).toBeVisible();
    await expect(quote.locator('.core-metrics > div')).toHaveCount(4);
    await expect(profile(page)).not.toContainText('948.72亿元');
    await unchanged(page, url, prior, state);
    clean(state);
  });
