import { openAdvancedTools } from './advanced-tools';
import { OFFLINE_ORIGIN as ORIGIN } from './offline-origin';
import { createHash } from 'node:crypto';
import { readFile, readdir, writeFile } from 'node:fs/promises';
import { expect, test, type Page, type TestInfo } from '@playwright/test';
import { getOverview, getPublishedBars } from '../src/market/api';
import {
  categoryFixture,
  TEST_COLLECTION_STATUS,
  TEST_OVERVIEW,
  TEST_SECTION,
} from '../src/market/api.test-support';
import { getDistributions, type DistributionPageRequest } from '../src/market/distributions-api';
import { distributionPage } from '../src/market/distributions.test-support';
import { getFundProfile } from '../src/market/fund-profile-api';
import { fundProfileFixture } from '../src/market/fund-profile.test-support';
import { parseFundProfileRefresh } from '../src/market/fund-profile-refresh-api';
import { fundProfileRefreshFixture } from '../src/market/fund-profile-refresh.test-support';
import { publishedFixture } from '../src/market/published.test-support';
import { etfCoverageFixture } from '../src/market/market-coverage.test-support';
import { sessionProjectionFixture } from '../src/market/market-session-projection.test-support';
import { TEMPLATE_FIXTURES } from '../src/strategies/strategy.test-support';
import { overviewFixture } from '../src/strategies/overview.test-support';
import { ALERT_COVERAGE } from '../src/platform/alerts-api';
import { testAttention } from '../src/platform/alerts.test-support';
import { monitorFixture } from '../src/platform/incident-monitor.test-support';
import { scanFixture } from './scan-fixtures';

test.skip(
  process.env.LAICAI_FUND_INFORMATION_LAYOUT_E2E !== '1',
  'Explicit closed fund layout opt-in required',
);
test.use({ serviceWorkers: 'block' });
const ID = 'XSHG:510300',
  CHECKED = '2026-10-19T14:00:00Z';
const DIST = new URL('../dist/', import.meta.url);
const TARGET =
  '/?page=market&market_experiment_scope=real&market_experiment_instrument=XSHG%3A510300&market_observation_scope=real&market_observation_instrument=XSHG%3A510300&market_observation_kind=fixed';
const hash = (value: Buffer | string) => createHash('sha256').update(value).digest('hex');
type Mode = 'published' | 'unavailable' | 'error';
function exact(url: URL, expected: Record<string, string>) {
  return (
    [...url.searchParams].length === Object.keys(expected).length &&
    Object.entries(expected).every(
      ([key, value]) =>
        url.searchParams.getAll(key).length === 1 && url.searchParams.get(key) === value,
    )
  );
}
function market() {
  const value = publishedFixture(ID, '1'.repeat(64));
  value.instrument.verification_status = 'verified';
  value.overview.data_mode = 'real';
  value.barResponse.data_mode = 'real';
  // This remains an explicitly closed synthetic real-shaped DTO. Its completion
  // clocks must satisfy the current real read contract, not the fixture rule.
  // Prices and the pre-existing layout/value assertions remain unchanged.
  for (const bar of value.barResponse.items) {
    bar.completed_at = `${bar.trading_date}T09:30:00Z`;
    bar.received_at = `${bar.trading_date}T10:00:00Z`;
  }
  const last = value.barResponse.items.at(-1)!;
  Object.assign(value.overview.quote, {
    completed_at: last.completed_at,
    received_at: last.received_at,
    as_of: last.completed_at,
  });
  value.context.quote_cutoff = last.received_at;
  value.context.id += ':quote-only';
  value.context.strategy_result_id = null;
  value.overview.strategy = null;
  value.overview.strategy_lagging = false;
  value.overview.strategy_inputs_changed = false;
  for (const bar of value.barResponse.items) bar.ma5 = bar.ma20 = null;
  value.overview.provenance!.calendar_as_of = last.received_at;
  value.barResponse.coverage = etfCoverageFixture(
    value.barResponse,
    value.overview.provenance,
    CHECKED,
  );
  value.barResponse.session_projection = sessionProjectionFixture(value.barResponse.coverage);
  for (const key of ['research', 'simulation'])
    value.instrument.capabilities[key] = {
      status: 'disabled',
      reason_code: 'SYNTHETIC_BROWSER_ONLY',
      reason: '闭合合成布局合同，不授予来源、研究或模拟许可。',
    };
  for (const key of ['profile', 'distributions'])
    value.instrument.capabilities[key] = {
      status: 'available',
      reason_code: 'SYNTHETIC_BROWSER_ONLY',
      reason: '仅读取合成报告与公告合同；不是实际许可或收取证据。',
    };
  return value;
}
function batch(offset = 0) {
  const value = distributionPage({ id: ID, total: 43, offset });
  value.snapshot_id = hash('closed-fund-information-layout-snapshot');
  value.quality.reason = '闭合合成官方公告DTO；未证明真实收取、完整行动覆盖或支付。';
  value.items.forEach((item, i) => {
    item.id = hash(`fund-information:${offset + i}`);
    item.document_sha256 = hash(`fund-information-document:${offset + i}`);
    if (offset + i === 0) item.cash_per_unit = '999.12345678';
  });
  return value;
}
function unavailableOverview(value: ReturnType<typeof market>) {
  return { ...structuredClone(TEST_OVERVIEW), instrument: value.instrument };
}
async function validateFixtures(value: ReturnType<typeof market>) {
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
    expected = `/api/v1/instruments/${encodeURIComponent(ID)}/overview`;
    body = value.overview;
    expect((await getOverview(ID)).data_mode).toBe('real');
    body = unavailableOverview(value);
    const uncollected = await getOverview(ID);
    expect(uncollected.data_mode).toBe('unavailable');
    expect(uncollected.instrument.id).toBe(ID);
    expect(uncollected.view_context.instrument_id).toBe(ID);
    expected = `/api/v1/instruments/${encodeURIComponent(ID)}/bars?${new URLSearchParams({ view_context: value.context.id, interval: '1y' })}`;
    body = value.barResponse;
    expect((await getPublishedBars(ID, 'real', value.context.id, '1y')).items).toHaveLength(44);
    expected = `/api/v1/instruments/${encodeURIComponent(ID)}/profile`;
    body = fundProfileFixture();
    expect((await getFundProfile(ID)).data_mode).toBe('real');
    expect(parseFundProfileRefresh(fundProfileRefreshFixture(), ID).state).toBe('scheduled');
    let request: DistributionPageRequest | undefined,
      first: Awaited<ReturnType<typeof getDistributions>> | undefined;
    const seen: string[] = [];
    for (const offset of [0, 20, 40]) {
      expected = `/api/v1/instruments/${encodeURIComponent(ID)}/distributions?${new URLSearchParams({ limit: '20', ...(request ? { cursor: request.cursor } : {}) })}`;
      body = batch(offset);
      const current = await getDistributions(ID, request);
      if (current.data_mode !== 'real') throw new Error('Closed fixture rejected');
      first ??= current;
      if (first.data_mode !== 'real') throw new Error('Closed first page rejected');
      seen.push(...current.items.map((item) => item.id));
      if (current.next_cursor)
        request = {
          cursor: current.next_cursor,
          snapshot: first,
          seenIds: [...seen],
          lastItem: current.items.at(-1)!,
        };
    }
    expect(new Set(seen).size).toBe(43);
    return {
      admitted_by: 'production-getters-in-memory-fetch-no-network',
      profile: 'fund-profile/v1',
      distribution_pages: [20, 20, 3],
    };
  } finally {
    globalThis.fetch = original;
  }
}
async function fixture(page: Page, mode: Mode) {
  const value = market(),
    admission = await validateFixtures(value),
    profile = fundProfileFixture();
  const unavailable = unavailableOverview(value);
  const assets = new Map<string, string>([
    ['/', hash(await readFile(new URL('index.html', DIST)))],
  ]);
  for (const name of await readdir(new URL('assets/', DIST))) {
    expect(name).toMatch(/^[A-Za-z0-9_-][A-Za-z0-9._-]*$/);
    assets.set(`/assets/${name}`, hash(await readFile(new URL(`assets/${name}`, DIST))));
  }
  const calls: {
      path: string;
      query: string;
      method: string;
      status: number;
      planned_body_sha256: string;
    }[] = [],
    received: {
      path: string;
      query: string;
      status: number;
      headers: Record<string, string>;
      body_sha256: string | null;
      capture: string;
    }[] = [];
  const downloads: { path: string; size: number; sha256: string }[] = [],
    rejected: string[] = [],
    errors: string[] = [],
    pending: Promise<void>[] = [];
  page.on('pageerror', () => errors.push('pageerror'));
  page.on('response', (response) => {
    const url = new URL(response.url());
    if (url.origin !== ORIGIN) return;
    if (assets.has(url.pathname))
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
    else if (url.pathname.startsWith('/api/')) {
      const item = {
        path: decodeURIComponent(url.pathname),
        query: url.search,
        status: response.status(),
        headers: response.headers(),
        body_sha256: null as string | null,
        capture: 'pending',
      };
      received.push(item);
      if (!response.ok()) {
        item.capture = 'non_success_headers_only';
        return;
      }
      pending.push(
        (async () => {
          try {
            expect(response.status()).toBe(200);
            item.body_sha256 = hash(await response.body());
            item.capture = 'hashed';
          } catch {
            item.capture = 'read_failed';
            errors.push(`body:${url.pathname}`);
          }
        })(),
      );
    }
  });
  // Fix Date only, preserving real navigation entries, timers and performance.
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
      if (
        !assets.has(path) ||
        (path === '/' ? url.search !== new URL(TARGET, ORIGIN).search : url.search !== '')
      )
        return reject();
      await route.continue();
      return;
    }
    let body: unknown,
      status = 200;
    if (path === '/api/v1/instruments' && exact(url, {}))
      body = { items: [value.instrument], catalog_source: 'configured_candidate' };
    else if (path === '/api/v1/market-categories' && exact(url, {})) body = categoryFixture([ID]);
    else if (path === '/api/v1/watchlist' && exact(url, {})) body = { items: [], total: 0 };
    else if (path === `/api/v1/instruments/${ID}/overview` && exact(url, {})) {
      status = mode === 'error' ? 503 : 200;
      body =
        mode === 'published'
          ? value.overview
          : mode === 'unavailable'
            ? unavailable
            : { detail: { code: 'MARKET_UNAVAILABLE' } };
    } else if (path === `/api/v1/instruments/${ID}/profile` && exact(url, {})) body = profile;
    else if (path === `/api/v1/instruments/${ID}/profile-refresh` && exact(url, {}))
      body = fundProfileRefreshFixture();
    else if (path === `/api/v1/instruments/${ID}/bars`) {
      const context = mode === 'published' ? value.context.id : unavailable.view_context.id;
      if (
        mode === 'published'
          ? !['1m', '3m', '6m', '1y'].some((interval) =>
              exact(url, { view_context: context, interval }),
            )
          : !exact(url, { view_context: context })
      )
        return reject();
      body =
        mode === 'published'
          ? value.barResponse
          : { ...TEST_SECTION, instrument_id: ID, session_projection: null };
    } else if (path === `/api/v1/instruments/${ID}/distributions`) {
      const cursor = url.searchParams.get('cursor'),
        offset = cursor === null ? 0 : cursor === 'page-20' ? 20 : cursor === 'page-40' ? 40 : -1;
      if (offset < 0 || !exact(url, { limit: '20', ...(cursor ? { cursor } : {}) }))
        return reject();
      body = batch(offset);
    } else if (path === '/api/v1/research/collection-status' && exact(url, {}))
      body = TEST_COLLECTION_STATUS;
    else if (path === '/api/v1/strategies/templates' && exact(url, {}))
      body = { items: TEMPLATE_FIXTURES };
    else if (path === '/api/v1/strategies/drafts' && exact(url, {})) body = { items: [] };
    else if (
      path === '/api/v1/strategies/overview' &&
      exact(url, { scope: 'real', include_archived: 'false', sort: 'published' })
    )
      body = { ...overviewFixture(0), checked_at: CHECKED, expires_at: '2026-10-19T14:01:00Z' };
    else if (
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
    else return reject();
    const json = JSON.stringify(body);
    calls.push({
      path,
      query: url.search,
      status,
      method: request.method(),
      planned_body_sha256: hash(json),
    });
    await route.fulfill({
      status,
      contentType: 'application/json',
      headers: { 'Cache-Control': 'no-store' },
      body: json,
    });
  });
  return {
    mode,
    value,
    profile,
    admission,
    calls,
    received,
    assets,
    downloads,
    rejected,
    errors,
    pending,
    reads: (suffix: string) =>
      calls.filter((call) => call.path === `/api/v1/instruments/${ID}/${suffix}`),
  };
}
type Fixture = Awaited<ReturnType<typeof fixture>>;
const fund = (page: Page) => page.getByRole('region', { name: '收益分配', exact: true });
const profile = (page: Page) => page.getByRole('region', { name: '基金资料', exact: true });
const rows = (page: Page) => fund(page).locator('.fund-distribution-records > li');
async function settled(page: Page) {
  await expect(rows(page)).toHaveCount(20);
  await expect(profile(page).locator('.fund-profile-summary')).toBeVisible();
}
async function all43(page: Page) {
  await fund(page).getByRole('button', { name: '再加载 20 条分配公告', exact: true }).click();
  await expect(rows(page)).toHaveCount(40);
  await fund(page).getByRole('button', { name: '再加载 20 条分配公告', exact: true }).click();
  await expect(rows(page)).toHaveCount(43);
}
async function frame(page: Page) {
  await page.evaluate(
    () =>
      new Promise<void>((resolve) =>
        requestAnimationFrame(() => requestAnimationFrame(() => resolve())),
      ),
  );
}
async function painted(page: Page) {
  await expect
    .poll(() =>
      page.locator('.published-market .price-chart canvas').evaluate((node) => {
        const canvas = node as HTMLCanvasElement,
          pixels = canvas.getContext('2d')!.getImageData(0, 0, canvas.width, canvas.height).data;
        let blue = 0;
        for (let i = 0; i < pixels.length; i += 4)
          if (
            pixels[i + 3] > 100 &&
            pixels[i + 2] > 150 &&
            pixels[i + 2] > pixels[i] + 60 &&
            pixels[i + 1] < 180
          )
            blue++;
        return blue;
      }),
    )
    .toBeGreaterThan(30);
}
async function layout(page: Page) {
  return fund(page).evaluate((element) => {
    const box = (node: Element) => {
      const r = node.getBoundingClientRect();
      return {
        top: r.top,
        bottom: r.bottom,
        left: r.left,
        right: r.right,
        width: r.width,
        height: r.height,
      };
    };
    const root = element.closest('.published-market, .unpublished-market')!,
      wrapper = element.parentElement!,
      report = root.querySelector('.fund-profile')!,
      records = element.querySelector('.fund-distribution-records')!;
    const core = root.querySelector('.primary-price'),
      canvas = root.querySelector('.price-chart canvas');
    return {
      y: scrollY,
      client_width: document.documentElement.clientWidth,
      scroll_width: document.documentElement.scrollWidth,
      viewport_height: document.documentElement.clientHeight,
      header: box(document.querySelector('.site-header')!),
      root: box(root),
      wrapper: box(wrapper),
      wrapper_class: wrapper.className,
      columns: getComputedStyle(wrapper).gridTemplateColumns,
      report: box(report),
      distribution: box(element),
      records: box(records),
      records_scroll_height: records.scrollHeight,
      records_client_height: records.clientHeight,
      core_price: core ? box(core) : null,
      canvas: canvas ? box(canvas) : null,
      first_cash: (() => {
        const strong = records.querySelector('strong')!,
          range = document.createRange();
        range.selectNodeContents(strong);
        return {
          text: strong.textContent,
          font_size: getComputedStyle(strong).fontSize,
          rects: [...range.getClientRects()].map((r) => ({
            left: r.left,
            right: r.right,
            top: r.top,
            bottom: r.bottom,
          })),
        };
      })(),
      profile_summary: box(report.querySelector('.fund-profile-summary')!),
    };
  });
}
type Layout = Awaited<ReturnType<typeof layout>>;
function assertFullWidth(value: Layout) {
  // This physical old-dist failure comes before any new class-name assertion.
  expect(
    Math.abs(value.distribution.left - value.root.left),
    'distribution left spans the market root',
  ).toBeLessThanOrEqual(1);
  expect(
    Math.abs(value.distribution.right - value.root.right),
    'distribution right spans the market root',
  ).toBeLessThanOrEqual(1);
  expect(Math.abs(value.report.left - value.root.left)).toBeLessThanOrEqual(1);
  expect(Math.abs(value.report.right - value.root.right)).toBeLessThanOrEqual(1);
  expect(value.wrapper_class.split(/\s+/)).toContain('fund-information-layout');
  expect(value.columns.split(' ')).toHaveLength(1);
  expect(value.distribution.top).toBeGreaterThanOrEqual(value.report.bottom);
  expect(value.records.width).toBeLessThanOrEqual(961);
  expect(value.records.width).toBeGreaterThanOrEqual(Math.min(900, value.distribution.width - 96));
  expect(value.records_scroll_height).toBeLessThanOrEqual(value.records_client_height + 1);
  expect(value.scroll_width).toBeLessThanOrEqual(value.client_width + 1);
  expect(value.first_cash.text).toBe('999.12345678 元 / 份');
  expect(Number.parseFloat(value.first_cash.font_size)).toBeGreaterThanOrEqual(15);
  expect(value.first_cash.rects.length).toBeGreaterThan(0);
  for (const text of value.first_cash.rects) {
    expect(text.left).toBeGreaterThanOrEqual(0);
    expect(text.right).toBeLessThanOrEqual(value.client_width);
  }
}
async function values(page: Page) {
  await expect(profile(page).locator('.fund-profile-period')).toContainText(
    '2026-01-01 — 2026-06-30',
  );
  await expect(profile(page).locator('.fund-profile-period')).toContainText('2026-08-29');
  await expect(profile(page).locator('.fund-profile-summary')).toContainText('1,643.21');
  await expect(profile(page).locator('.fund-profile-rates')).toHaveText('0.15%管理费');
  await expect(profile(page).locator('.fund-profile-summary')).toContainText('托管费 0.05% / 年');
  const records = [0, 20, 40].flatMap((offset) => batch(offset).items);
  for (let i = 0; i < records.length; i++) {
    const row = rows(page).nth(i),
      item = records[i];
    await expect(row).toContainText(`${item.cash_per_unit} 元 / 份`);
    for (const date of [item.announced_on, item.ex_date]) await expect(row).toContainText(date);
  }
}
async function evidence(page: Page) {
  const report = profile(page).getByRole('button', { name: /^(展开|收起)报告资料与来源$/ });
  if ((await report.getAttribute('aria-expanded')) === 'false') await report.click();
  await expect(profile(page).locator('.fund-profile-evidence')).toContainText(
    '164,321,050,123.45 元人民币',
  );
  await expect(profile(page).locator('.fund-profile-evidence')).toContainText('b'.repeat(64));
  const indices = (await rows(page).count()) === 43 ? [0, 42] : [0];
  for (const index of indices) {
    const row = rows(page).nth(index),
      item = index === 0 ? batch().items[0] : batch(40).items[2];
    const toggle = row.getByRole('button', { name: /^(展开|收起)公告依据$/ });
    if ((await toggle.getAttribute('aria-expanded')) === 'false') await toggle.click();
    for (const date of [item.announced_on, item.record_date, item.ex_date, item.payment_date])
      await expect(row).toContainText(date);
    await expect(row).toContainText(item.document_sha256);
    await expect(row).toContainText(new URL(item.document_url).pathname);
  }
}
async function screenshot(page: Page, info: TestInfo, name: string) {
  const bytes = await page.screenshot({ path: info.outputPath(name), animations: 'disabled' });
  return {
    name,
    sha256: hash(bytes),
    width: bytes.readUInt32BE(16),
    height: bytes.readUInt32BE(20),
  };
}
type Evidence = { stages: unknown[]; screenshots: Awaited<ReturnType<typeof screenshot>>[] };
async function scenario(
  page: Page,
  info: TestInfo,
  mode: Mode,
  body: (setup: Fixture, proof: Evidence) => Promise<void>,
) {
  const setup = await fixture(page, mode),
    proof: Evidence = { stages: [], screenshots: [] },
    started = new Date().toISOString();
  let passed = false;
  try {
    await body(setup, proof);
    passed = true;
  } finally {
    await Promise.all(setup.pending);
    await writeFile(
      info.outputPath('fund-information-layout-proof.json'),
      JSON.stringify(
        {
          contract: 'fund-information-layout-offline/v1',
          fixture: 'closed-synthetic-real-ID-public-DTOs-not-API-source-or-permission',
          project: info.project.name,
          viewport: page.viewportSize(),
          engineering305_not_real320: info.project.name === 'engineering-305',
          started_at: started,
          finished_at: new Date().toISOString(),
          browser_version: page.context().browser()?.version(),
          mode,
          clock: 'Date-only-native-performance-scroll-timers',
          ...proof,
          fixture_admission: setup.admission,
          seal_runner_status: info.status,
          seal_runner_error_count: info.errors.length,
          status:
            passed &&
            info.status === 'passed' &&
            !info.errors.length &&
            !setup.errors.length &&
            !setup.rejected.length
              ? 'passed'
              : 'incomplete',
          route_plans_not_received_HTTP: setup.calls,
          received_HTTP: setup.received,
          expected_assets: Object.fromEntries(setup.assets),
          asset_downloads: setup.downloads,
          rejected: setup.rejected,
          page_errors: setup.errors,
        },
        null,
        2,
      ) + '\n',
      { flag: 'wx' },
    );
    expect(setup.errors).toEqual([]);
    expect(setup.rejected).toEqual([]);
  }
}

test('published core and long43 announcement reading occupy full-width independent information cards', async ({
  page,
}, info) => {
  await scenario(page, info, 'published', async (setup, proof) => {
    await page.goto(TARGET, { waitUntil: 'domcontentloaded' });
    await settled(page);
    await expect(page.locator('.published-market .price-chart canvas')).toHaveCount(1);
    await painted(page);
    await page.evaluate(() => scrollTo({ top: 0, behavior: 'instant' }));
    await frame(page);
    const core = await layout(page);
    proof.stages.push({ phase: 'default-core', geometry: core });
    proof.screenshots.push(await screenshot(page, info, 'default-core-and-reported-assets.png'));
    await profile(page).evaluate((node) =>
      node.scrollIntoView({ block: 'start', behavior: 'instant' }),
    );
    await frame(page);
    proof.stages.push({
      phase: 'compact-profile-and-distribution-summary',
      geometry: await layout(page),
    });
    proof.screenshots.push(
      await screenshot(page, info, 'compact-profile-and-distribution-summary.png'),
    );
    await all43(page);
    await evidence(page);
    await fund(page).evaluate((node) =>
      node.scrollIntoView({ block: 'start', behavior: 'instant' }),
    );
    await frame(page);
    const long = await layout(page);
    proof.stages.push({ phase: 'full43-information-layout', geometry: long });
    proof.screenshots.push(
      await screenshot(page, info, 'long43-full-width-announcement-evidence.png'),
    );
    assertFullWidth(long);
    await values(page);
    expect(core.y).toBe(0);
    expect(core.core_price).not.toBeNull();
    // Preserve the pre-existing ETF <=639px canvas, not the stock-only override.
    expect(core.canvas?.height).toBeCloseTo(core.client_width <= 639 ? 255 : 302, 1);
    if (info.project.name === 'desktop') {
      expect(core.core_price!.top).toBeGreaterThanOrEqual(core.header.bottom);
      expect(core.core_price!.bottom).toBeLessThanOrEqual(core.viewport_height);
    }
    expect(
      setup.reads('distributions').map((call) => new URLSearchParams(call.query).get('cursor')),
    ).toEqual([null, 'page-20', 'page-40']);
    expect(setup.reads('profile')).toHaveLength(1);
  });
});
for (const mode of ['unavailable', 'error'] as const)
  test(`settled ${mode} overview still reads both full-width information components without inventing a price`, async ({
    page,
  }, info) => {
    await scenario(page, info, mode, async (setup, proof) => {
      await page.goto(TARGET, { waitUntil: 'domcontentloaded' });
      await settled(page);
      await expect(page.locator('.unpublished-market')).toHaveCount(1);
      await expect(page.locator('.published-market')).toHaveCount(0);
      await expect(page.locator('.unpublished-market .primary-price strong')).toHaveCount(0);
      await evidence(page);
      await profile(page).evaluate((node) =>
        node.scrollIntoView({ block: 'start', behavior: 'instant' }),
      );
      await frame(page);
      proof.screenshots.push(await screenshot(page, info, `${mode}-report-profile-evidence.png`));
      await all43(page);
      await evidence(page);
      await values(page);
      await rows(page).last().scrollIntoViewIfNeeded();
      await frame(page);
      const geometry = await layout(page);
      proof.stages.push({ phase: `settled-${mode}-both-components`, geometry });
      assertFullWidth(geometry);
      expect(setup.reads('profile')).toHaveLength(1);
      expect(setup.reads('distributions')).toHaveLength(3);
      expect(setup.reads('overview')[0].status).toBe(mode === 'error' ? 503 : 200);
      proof.screenshots.push(await screenshot(page, info, `${mode}-long43-complete-last-row.png`));
    });
  });
test('Activity retains one long announcement reader and passive report evidence without replaying pages', async ({
  page,
}, info) => {
  await scenario(page, info, 'published', async (setup, proof) => {
    await page.goto(TARGET, { waitUntil: 'domcontentloaded' });
    await settled(page);
    await all43(page);
    await evidence(page);
    const original = await rows(page).first().elementHandle(),
      before = {
        distributions: setup.reads('distributions').length,
        profile: setup.reads('profile').length,
      };
    await fund(page).evaluate((node) =>
      node.scrollIntoView({ block: 'start', behavior: 'instant' }),
    );
    await frame(page);
    proof.screenshots.push(await screenshot(page, info, 'before-Activity-long43-information.png'));
    const primary = page.getByRole('navigation', { name: '主导航', exact: true });
    await openAdvancedTools(page);
    await primary.getByRole('button', { name: '策略', exact: true }).click();
    await expect(page.getByTestId('strategy-overview')).toBeVisible();
    expect(setup.reads('distributions')).toHaveLength(before.distributions);
    await primary.getByRole('button', { name: '市场', exact: true }).click();
    await expect(rows(page)).toHaveCount(43);
    expect(await original!.evaluate((node) => node.isConnected)).toBe(true);
    await expect(
      profile(page).getByRole('button', { name: '收起报告资料与来源', exact: true }),
    ).toBeVisible();
    await expect(
      rows(page).first().getByRole('button', { name: '收起公告依据', exact: true }),
    ).toBeVisible();
    expect(setup.reads('distributions')).toHaveLength(before.distributions);
    expect(setup.reads('profile')).toHaveLength(before.profile);
    await expect(fund(page)).toHaveCount(1);
    await expect(profile(page)).toHaveCount(1);
    await fund(page).evaluate((node) =>
      node.scrollIntoView({ block: 'start', behavior: 'instant' }),
    );
    await frame(page);
    const geometry = await layout(page);
    assertFullWidth(geometry);
    await values(page);
    proof.stages.push({
      phase: 'Activity-retained-single-reader',
      geometry,
      same_first_row_DOM: true,
      before,
      after: {
        distributions: setup.reads('distributions').length,
        profile: setup.reads('profile').length,
      },
    });
    proof.screenshots.push(
      await screenshot(page, info, 'returned-same-reader-and-passive-evidence.png'),
    );
  });
});
