import { openAdvancedTools } from './advanced-tools';
import { createHash } from 'node:crypto';
import { readFile, readdir, writeFile } from 'node:fs/promises';
import { expect, test, type Locator, type Page, type TestInfo } from '@playwright/test';
import { getOverview, getPublishedBars } from '../src/market/api';
import { categoryFixture, TEST_COLLECTION_STATUS } from '../src/market/api.test-support';
import {
  getDistributions,
  type DistributionPageRequest,
  type PublishedDistributions,
} from '../src/market/distributions-api';
import { distributionPage } from '../src/market/distributions.test-support';
import { publishedFixture } from '../src/market/published.test-support';
import { TEMPLATE_FIXTURES } from '../src/strategies/strategy.test-support';
import { overviewFixture } from '../src/strategies/overview.test-support';
import { ALERT_COVERAGE } from '../src/platform/alerts-api';
import { testAttention } from '../src/platform/alerts.test-support';
import { monitorFixture } from '../src/platform/incident-monitor.test-support';
import { scanFixture } from './scan-fixtures';

test.skip(
  process.env.LAICAI_FUND_DISTRIBUTION_READING_E2E !== '1',
  'Explicit offline fund distribution opt-in required',
);
test.use({ serviceWorkers: 'block' });

// Real public identities are required by this getter. These are locally fulfilled
// synthetic contracts, not collected disclosures, permissions or API/DB results.
const ORIGIN = 'http://127.0.0.1:4174';
const DIST = new URL('../dist/', import.meta.url);
const A = 'XSHG:510300',
  B = 'XSHG:510050';
const CHECKED = '2026-10-12T22:00:30Z';
const hash = (value: Buffer | string) => createHash('sha256').update(value).digest('hex');
type Kind = 'overview' | 'distribution';
type Call = {
  id: number;
  kind: Kind | null;
  path: string;
  query: string;
  method: string;
  phase: string;
  status: number;
  planned_body_sha256: string;
};
function exact(url: URL, expected: Record<string, string>) {
  return (
    [...url.searchParams].length === Object.keys(expected).length &&
    Object.entries(expected).every(
      ([key, value]) =>
        url.searchParams.getAll(key).length === 1 && url.searchParams.get(key) === value,
    )
  );
}
function target(id = A) {
  const url = new URL('/?page=market', ORIGIN);
  for (const family of ['market_experiment', 'market_observation']) {
    url.searchParams.set(`${family}_scope`, 'real');
    url.searchParams.set(`${family}_instrument`, id);
  }
  url.searchParams.set('market_observation_kind', 'fixed');
  return url.href;
}
function documentAllowed(url: URL) {
  const id = url.searchParams.get('market_experiment_instrument');
  const keys = [
    'page',
    'market_experiment_scope',
    'market_experiment_instrument',
    'market_observation_scope',
    'market_observation_instrument',
    'market_observation_kind',
  ];
  return (
    url.pathname === '/' &&
    [A, B].includes(id ?? '') &&
    [...url.searchParams.keys()].every(
      (key) => keys.includes(key) && url.searchParams.getAll(key).length === 1,
    ) &&
    url.searchParams.get('page') === 'market' &&
    url.searchParams.get('market_experiment_scope') === 'real' &&
    (!url.searchParams.has('market_observation_scope') ||
      (url.searchParams.get('market_observation_scope') === 'real' &&
        url.searchParams.get('market_observation_instrument') === id &&
        url.searchParams.get('market_observation_kind') === 'fixed'))
  );
}
function batch(id: string, offset = 0): PublishedDistributions {
  const value = distributionPage({ id, total: 43, offset });
  value.snapshot_id = hash(`closed-synthetic-distributions:${id}:first-batch`);
  value.quality.reason = '闭合合成公告合同；非实际采集，不证明完整覆盖、支付或账户许可。';
  value.items.forEach((item, index) => {
    item.id = hash(`closed-synthetic:${id}:${offset + index}`);
    item.document_sha256 = hash(`synthetic-document:${id}:${offset + index}`);
    if (offset + index === 0) item.cash_per_unit = '999.12345678';
  });
  return value;
}
function market(id: string, index: number) {
  const value = publishedFixture(id, String(index + 1).repeat(64));
  value.instrument.verification_status = 'verified';
  value.overview.data_mode = 'real';
  value.barResponse.data_mode = 'real';
  for (const capability of ['profile', 'research', 'simulation'])
    value.instrument.capabilities[capability] = {
      status: 'disabled',
      reason_code: 'SYNTHETIC_BROWSER_ONLY',
      reason: '闭合浏览器合成合同，不授予来源、研究或模拟许可。',
    };
  value.instrument.capabilities.distributions = {
    status: 'available',
    reason_code: 'SYNTHETIC_BROWSER_ONLY',
    reason: '只验证合成公告读取，不是实际许可或收取证据。',
  };
  value.overview.quality.reason = '闭合合成市场DTO；不是实时行情或实际源采集。';
  return value;
}

// Exercise the production getters with an in-memory fetch only. Restore fetch in
// finally; no network/port/ignored artifact is needed to admit these fixtures.
async function validateFixtures(markets: ReturnType<typeof market>[]) {
  const native = globalThis.fetch;
  const validations: unknown[] = [];
  let expectedUrl = '',
    body: unknown;
  globalThis.fetch = async (input) => {
    expect(String(input)).toBe(expectedUrl);
    return new Response(JSON.stringify(body), {
      status: 200,
      headers: { 'Content-Type': 'application/json' },
    });
  };
  try {
    for (const item of markets) {
      const id = item.instrument.id;
      expectedUrl = `/api/v1/instruments/${encodeURIComponent(id)}/overview`;
      body = item.overview;
      expect((await getOverview(id)).data_mode).toBe('real');
      expectedUrl = `/api/v1/instruments/${encodeURIComponent(id)}/bars?${new URLSearchParams({ view_context: item.context.id, interval: '1y' })}`;
      body = item.barResponse;
      expect((await getPublishedBars(id, 'real', item.context.id, '1y')).items).toHaveLength(44);
      let page: DistributionPageRequest | undefined;
      let first: PublishedDistributions | undefined;
      const seen: string[] = [];
      for (const offset of [0, 20, 40]) {
        const params = new URLSearchParams({
          limit: '20',
          ...(page ? { cursor: page.cursor } : {}),
        });
        expectedUrl = `/api/v1/instruments/${encodeURIComponent(id)}/distributions?${params}`;
        body = batch(id, offset);
        const actual = await getDistributions(id, page);
        expect(actual.data_mode).toBe('real');
        if (actual.data_mode !== 'real') throw new Error('Synthetic fixture rejected');
        first ??= actual;
        seen.push(...actual.items.map((row) => row.id));
        if (actual.next_cursor)
          page = {
            cursor: actual.next_cursor,
            snapshot: first,
            seenIds: [...seen],
            lastItem: actual.items.at(-1)!,
          };
      }
      expect(seen).toHaveLength(43);
      expect(new Set(seen).size).toBe(43);
      validations.push({
        instrument_id: id,
        distribution_pages: [20, 20, 3],
        admitted_by: 'production-getters-memory-fetch-no-IO',
      });
    }
  } finally {
    globalThis.fetch = native;
  }
  return validations;
}

async function fixture(page: Page, emulated = false) {
  const startedAt = new Date().toISOString();
  const markets = [market(A, 0), market(B, 1)];
  const validations = await validateFixtures(markets);
  const state = {
    phase: 'initial',
    checked: CHECKED,
    failure: null as { id: string; cursor: boolean; status: 403 | 503 } | null,
    malformed: false,
  };
  const calls: Call[] = [],
    rejected: string[] = [],
    errors: string[] = [];
  const aborted: { path: string; query: string }[] = [];
  const received: {
    path: string;
    query: string;
    status: number;
    headers: Record<string, string>;
    body_sha256: string | null;
    body_capture: 'pending' | 'hashed' | 'not_requested_non_success' | 'read_failed';
    received_at: string;
  }[] = [];
  const assets = new Map<string, string>([
    ['/', hash(await readFile(new URL('index.html', DIST)))],
  ]);
  for (const name of await readdir(new URL('assets/', DIST))) {
    expect(name).toMatch(/^[A-Za-z0-9_-][A-Za-z0-9._-]*$/);
    assets.set(`/assets/${name}`, hash(await readFile(new URL(`assets/${name}`, DIST))));
  }
  const downloads: { path: string; sha256: string; size: number }[] = [];
  const pending: Promise<void>[] = [];
  const holds: {
    kind: Kind;
    cursor: boolean;
    id: string;
    taken: boolean;
    ready: () => void;
    wait: Promise<void>;
    release: () => void;
  }[] = [];
  const holdNext = (kind: Kind, cursor = false, id = A) => {
    let ready!: () => void, release!: () => void;
    const requested = new Promise<void>((resolve) => {
      ready = resolve;
    });
    const wait = new Promise<void>((resolve) => {
      release = resolve;
    });
    holds.push({ kind, cursor, id, taken: false, ready, wait, release });
    return { requested, release };
  };
  page.on('pageerror', () => errors.push('pageerror'));
  page.on('requestfailed', (request) => {
    const url = new URL(request.url());
    if (url.origin === ORIGIN && url.pathname.endsWith('/distributions'))
      aborted.push({ path: decodeURIComponent(url.pathname), query: url.search });
  });
  page.on('response', (response) => {
    const url = new URL(response.url());
    if (url.origin !== ORIGIN) return;
    if (assets.has(url.pathname)) {
      pending.push(
        (async () => {
          try {
            expect(response.status()).toBe(200);
            const bytes = await response.body();
            expect(hash(bytes)).toBe(assets.get(url.pathname));
            downloads.push({ path: url.pathname, size: bytes.length, sha256: hash(bytes) });
          } catch {
            errors.push(`asset_hash:${url.pathname}`);
          }
        })(),
      );
    } else if (url.pathname.startsWith('/api/')) {
      const value: (typeof received)[number] = {
        path: decodeURIComponent(url.pathname),
        query: url.search,
        status: response.status(),
        headers: response.headers(),
        body_sha256: null,
        body_capture: 'pending',
        received_at: new Date().toISOString(),
      };
      received.push(value);
      // A non-success body may not be consumed by the app. Header/status proof is
      // honest and bounded; awaiting response.body here previously stalled runs.
      if (!response.ok()) {
        value.body_capture = 'not_requested_non_success';
        return;
      }
      pending.push(
        (async () => {
          try {
            expect(response.status()).toBe(200);
            value.body_sha256 = hash(await response.body());
            value.body_capture = 'hashed';
          } catch {
            value.body_capture = 'read_failed';
            errors.push(`api_body_hash:${url.pathname}`);
          }
        })(),
      );
    }
  });
  if (emulated) await page.clock.install({ time: new Date(CHECKED) });
  else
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
    }, CHECKED);
  await page.addInitScript(() => {
    if (sessionStorage.getItem('laicai.fund-reading.fixture') !== '1') {
      sessionStorage.clear();
      localStorage.clear();
      sessionStorage.setItem('laicai.fund-reading.fixture', '1');
      sessionStorage.setItem('laicai.mode', '"real"');
    }
    Object.defineProperty(window, '__fundReadingDocument', { value: crypto.randomUUID() });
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
    if (url.origin !== ORIGIN || request.method() !== 'GET') return reject();
    if (!path.startsWith('/api/')) {
      if (!assets.has(path) || (path === '/' ? !documentAllowed(url) : url.search !== ''))
        return reject();
      await route.continue();
      return;
    }
    let body: unknown,
      kind: Kind | null = null,
      status = 200;
    const item = markets.find((value) =>
      path.startsWith(`/api/v1/instruments/${value.instrument.id}/`),
    );
    if (path === '/api/v1/instruments' && exact(url, {}))
      body = {
        items: markets.map((item) => item.instrument),
        catalog_source: 'configured_candidate',
      };
    else if (path === '/api/v1/market-categories' && exact(url, {})) body = categoryFixture([A, B]);
    else if (path === '/api/v1/watchlist' && exact(url, {})) body = { items: [], total: 0 };
    else if (
      ['/api/v1/market-summaries', '/api/v1/market-analysis-markers'].includes(path) &&
      exact(url, {})
    ) {
      status = 503;
      body = {
        detail: {
          code: path.endsWith('summaries')
            ? 'MARKET_SUMMARIES_UNAVAILABLE'
            : 'MARKET_ANALYSIS_MARKERS_UNAVAILABLE',
        },
      };
    } else if (
      path === '/api/v1/system/alerts' &&
      exact(url, { scope: 'real', status: 'active', limit: '20' })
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
    else if (path === '/api/v1/system/scans' && exact(url, { scope: 'real' }))
      body = scanFixture('real', state.checked);
    else if (path === '/api/v1/system/incident-monitor' && exact(url, { scope: 'real' }))
      body = monitorFixture('real', state.checked, 'disabled');
    else if (path === '/api/v1/strategies/templates' && exact(url, {}))
      body = { items: TEMPLATE_FIXTURES };
    else if (path === '/api/v1/strategies/drafts' && exact(url, {})) body = { items: [] };
    else if (
      path === '/api/v1/strategies/overview' &&
      exact(url, { scope: 'real', include_archived: 'false', sort: 'published' })
    )
      body = {
        ...overviewFixture(0),
        checked_at: state.checked,
        expires_at: new Date(Date.parse(state.checked) + 60000).toISOString(),
      };
    else if (path === '/api/v1/research/collection-status' && exact(url, {}))
      body = TEST_COLLECTION_STATUS;
    else if (item && path.endsWith('/overview') && exact(url, {})) {
      kind = 'overview';
      body = item.overview;
    } else if (
      item &&
      path.endsWith('/bars') &&
      ['1m', '3m', '6m', '1y'].some((interval) =>
        exact(url, { view_context: item.context.id, interval }),
      )
    )
      body = item.barResponse;
    else if (item && path.endsWith('/distributions')) {
      const cursor = url.searchParams.get('cursor');
      const offset =
        cursor === null ? 0 : cursor === 'page-20' ? 20 : cursor === 'page-40' ? 40 : -1;
      if (offset < 0 || !exact(url, { limit: '20', ...(cursor ? { cursor } : {}) }))
        return reject();
      kind = 'distribution';
      body = batch(item.instrument.id, offset);
      if (state.malformed && cursor)
        (body as PublishedDistributions).items[0].id = batch(item.instrument.id).items[0].id;
    } else if (path === '/api/v1/market-experiments') {
      const id = url.searchParams.get('instrument_id');
      if (
        ![A, B].includes(id ?? '') ||
        !exact(url, { instrument_id: id!, scope: 'real', include_archived: 'false', limit: '20' })
      )
        return reject();
      body = {
        contract: 'market-experiment-directory/v1',
        scope: 'real',
        instrument_id: id,
        include_archived: false,
        checked_at: state.checked,
        simulation_enabled: false,
        context: hash(`empty-experiments:${id}`),
        total_count: 0,
        items: [],
        next_cursor: null,
      };
    } else return reject();
    const failure = state.failure;
    if (
      kind === 'distribution' &&
      failure !== null &&
      failure.id === item?.instrument.id &&
      failure.cursor === url.searchParams.has('cursor')
    ) {
      status = failure.status;
      body = {
        detail: { code: status === 403 ? 'DISTRIBUTIONS_DISABLED' : 'DISTRIBUTIONS_UNAVAILABLE' },
      };
    }
    const json = JSON.stringify(body);
    calls.push({
      id: calls.length + 1,
      path,
      query: url.search,
      method: request.method(),
      phase: state.phase,
      kind,
      status,
      planned_body_sha256: hash(json),
    });
    const hold = kind
      ? holds.find(
          (value) =>
            !value.taken &&
            value.kind === kind &&
            value.id === item?.instrument.id &&
            value.cursor === url.searchParams.has('cursor'),
        )
      : undefined;
    if (hold) {
      hold.taken = true;
      hold.ready();
      await hold.wait;
    }
    try {
      await route.fulfill({
        status,
        contentType: 'application/json',
        headers: { 'Cache-Control': 'no-store' },
        body: json,
      });
    } catch {
      if (!hold) errors.push(`fulfill_failed:${path}`);
    }
  });
  return {
    startedAt,
    state,
    validations,
    markets,
    calls,
    rejected,
    errors,
    received,
    assets,
    downloads,
    pending,
    aborted,
    holdNext,
    release: () => holds.forEach((hold) => hold.release()),
    read: (id = A) =>
      calls.filter(
        (call) =>
          call.kind === 'distribution' && call.path === `/api/v1/instruments/${id}/distributions`,
      ),
  };
}
type Fixture = Awaited<ReturnType<typeof fixture>>;
const section = (page: Page) => page.getByRole('region', { name: '收益分配', exact: true });
const rows = (page: Page) => section(page).locator('.fund-distribution-records > li');
const append = (page: Page) =>
  section(page).locator('button[data-market-distribution-append="fund"]');
const refresh = (page: Page) =>
  section(page).getByRole('button', { name: '刷新分配资料', exact: true });
const coverage = (page: Page) =>
  section(page).getByRole('button', { name: /^(展开|收起)检索范围与来源$/ });
async function keyboardAppend(control: Locator) {
  await control.scrollIntoViewIfNeeded();
  await control.focus();
  await control.press('Enter');
}
async function visibleControl(page: Page, control: Locator) {
  const rect = await control.boundingBox(),
    header = await page.locator('.site-header').boundingBox();
  expect(rect).not.toBeNull();
  expect(header).not.toBeNull();
  expect(rect!.y).toBeGreaterThanOrEqual(header!.y + header!.height - 1);
  expect(rect!.y + rect!.height).toBeLessThanOrEqual(page.viewportSize()!.height + 1);
  return rect!;
}
async function choose(page: Page, id: string) {
  const catalog = page.getByRole('region', { name: '品种目录与自选', exact: true });
  const open = catalog.getByRole('button', { name: '展开品种与自选', exact: true });
  if (await open.isVisible()) await open.click();
  await catalog.getByRole('button', { name: `查看 工程验收 ETF ${id} ${id}`, exact: true }).click();
  await expect(
    page.locator(`.published-market[data-market-reading-instrument="${id}"]`),
  ).toBeVisible();
}
async function documentState(page: Page) {
  return page.evaluate(() => ({
    id: (window as Window & { __fundReadingDocument?: string }).__fundReadingDocument,
    href: location.href,
    length: history.length,
    entry: history.state?.laicaiEntryId,
    y: scrollY,
    navigation: (
      performance.getEntriesByType('navigation')[0] as PerformanceNavigationTiming | undefined
    )?.type,
  }));
}
async function geometry(page: Page) {
  return section(page).evaluate((element) => {
    const box = element.getBoundingClientRect(),
      heading = element.querySelector('h2')!;
    const title = heading.getBoundingClientRect(),
      header = document.querySelector('.site-header')!.getBoundingClientRect();
    const margin = Number.parseFloat(getComputedStyle(heading).scrollMarginTop) || 0;
    return {
      y: scrollY,
      section: { top: box.top, bottom: box.bottom, height: box.height },
      header_bottom: header.bottom,
      offset: header.bottom - box.top,
      h2: {
        top: title.top,
        expected_y: Math.max(
          0,
          Math.min(
            title.top + scrollY - Math.max(header.bottom, margin),
            document.documentElement.scrollHeight - innerHeight,
          ),
        ),
      },
    };
  });
}
async function capture(page: Page, info: TestInfo, name: string) {
  const layout = await page.evaluate(() => ({
    client: document.documentElement.clientWidth,
    scroll: document.documentElement.scrollWidth,
    body_client: document.body.clientWidth,
    body_scroll: document.body.scrollWidth,
  }));
  expect(layout.scroll).toBeLessThanOrEqual(layout.client + 1);
  expect(layout.body_scroll).toBeLessThanOrEqual(layout.body_client + 1);
  const bytes = await page.screenshot({ path: info.outputPath(name), animations: 'disabled' });
  return {
    name,
    size: bytes.length,
    sha256: hash(bytes),
    width: bytes.readUInt32BE(16),
    height: bytes.readUInt32BE(20),
    layout,
  };
}
type Evidence = { stages: unknown[]; screenshots: Awaited<ReturnType<typeof capture>>[] };
async function finish(page: Page, info: TestInfo, setup: Fixture, value: Record<string, unknown>) {
  setup.release();
  await Promise.all(setup.pending);
  const proof = {
    contract: 'fund-distribution-reading-offline/v1',
    fixture: 'closed-synthetic-real-identity-DTOs-not-source-API-or-permission',
    project: info.project.name,
    viewport: page.viewportSize(),
    engineering305_not_real320: info.project.name === 'engineering-305',
    started_at: setup.startedAt,
    finished_at: new Date().toISOString(),
    browser_version: page.context().browser()?.version(),
    ...value,
    fixture_admission: setup.validations,
    seal_runner_status: info.status,
    seal_runner_error_count: info.errors.length,
    status:
      value.status === 'passed' &&
      info.status === 'passed' &&
      !info.errors.length &&
      !setup.errors.length &&
      !setup.rejected.length
        ? 'passed'
        : 'incomplete',
    route_plans_not_received_HTTP: setup.calls,
    received_HTTP: setup.received,
    aborted: setup.aborted,
    rejected: setup.rejected,
    page_errors: setup.errors,
    expected_assets: Object.fromEntries(setup.assets),
    asset_downloads: setup.downloads,
  };
  const path = info.outputPath('fund-distribution-reading-proof.json');
  await writeFile(path, JSON.stringify(proof, null, 2) + '\n', { flag: 'wx' });
  await info.attach('fund-distribution-reading-proof', { path, contentType: 'application/json' });
  expect(setup.rejected).toEqual([]);
  expect(setup.errors).toEqual([]);
  expect(setup.calls.every((call) => call.method === 'GET')).toBe(true);
}
async function scenario(
  page: Page,
  info: TestInfo,
  name: string,
  body: (setup: Fixture, evidence: Evidence) => Promise<void>,
  emulated = false,
) {
  const setup = await fixture(page, emulated),
    evidence: Evidence = { stages: [], screenshots: [] };
  let passed = false;
  try {
    await body(setup, evidence);
    passed = true;
  } finally {
    await finish(page, info, setup, {
      case: name,
      status: passed ? 'passed' : 'incomplete',
      ...evidence,
      browser_clock: emulated
        ? 'synthetic-Playwright-Clock-Activity65s-only'
        : 'Date-fixture-only-native-performance-navigation-timers',
    });
  }
}

test('fund fresh reader admits20 then43 but instrument return and document reload never revive cached pages', async ({
  page,
}, info) => {
  await scenario(
    page,
    info,
    'fresh-prefix-return-reload-passive-evidence',
    async (setup, evidence) => {
      await page.goto(target(), { waitUntil: 'networkidle' });
      await expect(rows(page)).toHaveCount(20);
      await expect(rows(page).first()).toContainText('999.12345678 元 / 份');
      await rows(page).first().getByRole('button', { name: '展开公告依据', exact: true }).click();
      await coverage(page).click();
      // Deliberately use the old, public control here: this is also the old-dist
      // red control, so new selectors/copy cannot cause a false precondition red.
      await section(page)
        .getByRole('button', { name: '再加载 20 条分配公告', exact: true })
        .click();
      await expect(rows(page)).toHaveCount(40);
      await section(page)
        .getByRole('button', { name: '再加载 20 条分配公告', exact: true })
        .click();
      await expect(rows(page)).toHaveCount(43);
      expect(setup.read().map((call) => new URLSearchParams(call.query).get('cursor'))).toEqual([
        null,
        'page-20',
        'page-40',
      ]);
      await section(page).scrollIntoViewIfNeeded();
      evidence.screenshots.push(await capture(page, info, 'fund43-before-real-remount.png'));
      await choose(page, B);
      await expect(rows(page)).toHaveCount(20);
      expect(await coverage(page).getAttribute('aria-expanded')).toBe('false');
      const beforeReturn = setup.read().length;
      await choose(page, A);
      await expect(rows(page)).toHaveCount(20);
      expect(
        setup
          .read()
          .slice(beforeReturn)
          .map((call) => new URLSearchParams(call.query).get('cursor')),
      ).toEqual([null]);
      await expect(coverage(page)).toHaveAttribute('aria-expanded', 'true');
      await expect(
        rows(page).first().getByRole('button', { name: '收起公告依据', exact: true }),
      ).toBeVisible();
      const before = await documentState(page),
        reads = setup.read().length;
      await page.reload({ waitUntil: 'load' });
      await expect(rows(page)).toHaveCount(20);
      const after = await documentState(page);
      expect(after.id).not.toBe(before.id);
      expect(after.navigation).toBe('reload');
      expect(
        setup
          .read()
          .slice(reads)
          .map((call) => new URLSearchParams(call.query).get('cursor')),
      ).toEqual([null]);
      await expect(coverage(page)).toHaveAttribute('aria-expanded', 'true');
      await expect(
        rows(page).first().getByRole('button', { name: '收起公告依据', exact: true }),
      ).toBeVisible();
      evidence.stages.push({ before, after, returned_fresh: 20, passive_evidence_only: true });
      await section(page).scrollIntoViewIfNeeded();
      evidence.screenshots.push(
        await capture(page, info, 'fund-fresh20-and-restored-passive-evidence.png'),
      );
    },
  );
});

test('fund503 retries the identical cursor with one focused control through20-40-43 and terminal remains sameDOM', async ({
  page,
}, info) => {
  await scenario(page, info, 'same-cursor503-stable-terminal-control', async (setup, evidence) => {
    await page.goto(target(), { waitUntil: 'networkidle' });
    await expect(rows(page)).toHaveCount(20);
    const control = append(page),
      original = await control.elementHandle();
    setup.state.failure = { id: A, cursor: true, status: 503 };
    await keyboardAppend(control);
    await expect(section(page).getByRole('alert')).toBeVisible();
    await expect(rows(page)).toHaveCount(20);
    await expect(control).toBeFocused();
    const failed = setup.read().at(-1)!;
    setup.state.failure = null;
    await control.press('Enter');
    await expect(rows(page)).toHaveCount(40);
    expect(setup.read().at(-1)!.query).toBe(failed.query);
    await expect(control).toBeFocused();
    await visibleControl(page, control);
    evidence.screenshots.push(
      await capture(page, info, 'fund503-retry-admitted40-same-control.png'),
    );
    await control.press('Enter');
    await expect(rows(page)).toHaveCount(43);
    await expect(control).toHaveAttribute('aria-disabled', 'true');
    await expect(control).toHaveAttribute('tabindex', '-1');
    expect(
      await original!.evaluate((node) => node.isConnected && node === document.activeElement),
    ).toBe(true);
    await visibleControl(page, control);
    const count = setup.read().length;
    await control.press('Enter');
    expect(setup.read()).toHaveLength(count);
    evidence.stages.push({
      failed_query: failed.query,
      terminal_count: 43,
      same_focused_control: true,
    });
    evidence.screenshots.push(await capture(page, info, 'fund-completed-stable-control.png'));
  });
});

test('fund current403 withdraws admitted facts and later503 cannot revive them while explicit success starts first20', async ({
  page,
}, info) => {
  await scenario(page, info, 'current-withdrawal-family-clearing', async (setup, evidence) => {
    await page.goto(target(), { waitUntil: 'networkidle' });
    await expect(rows(page)).toHaveCount(20);
    setup.state.failure = { id: A, cursor: false, status: 403 };
    await refresh(page).click();
    await expect(rows(page)).toHaveCount(0);
    await expect(section(page).getByRole('alert')).toContainText('已撤回');
    evidence.screenshots.push(
      await capture(page, info, 'fund-current403-withdrawn-not-empty-success.png'),
    );
    setup.state.failure = { id: A, cursor: false, status: 503 };
    await section(page).getByRole('button', { name: '重试此区块', exact: true }).click();
    await expect(section(page).getByRole('alert')).toBeVisible();
    await expect(rows(page)).toHaveCount(0);
    setup.state.failure = null;
    const before = setup.read().length;
    await refresh(page).click();
    await expect(rows(page)).toHaveCount(20);
    expect(
      setup
        .read()
        .slice(before)
        .map((call) => new URLSearchParams(call.query).get('cursor')),
    ).toEqual([null]);
    await expect(page.getByRole('region', { name: '当前品种', exact: true })).toContainText(
      '2.430',
    );
    evidence.stages.push({
      current403: true,
      subsequent503_records: 0,
      explicit_recovery_fresh20: true,
      quote_independent: true,
    });
    await section(page).scrollIntoViewIfNeeded();
    evidence.screenshots.push(
      await capture(page, info, 'fund-explicit-new-first20-after-withdrawal.png'),
    );
  });
});

test('fund cancelled old403 cannot withdraw a replacement reader or cross instrument disclosures', async ({
  page,
}, info) => {
  await scenario(page, info, 'aborted-late403-new-reader-isolation', async (setup, evidence) => {
    await page.goto(target(), { waitUntil: 'networkidle' });
    await expect(rows(page)).toHaveCount(20);
    setup.state.failure = { id: A, cursor: true, status: 403 };
    const gate = setup.holdNext('distribution', true);
    await keyboardAppend(append(page));
    await gate.requested;
    await choose(page, B);
    await expect(rows(page)).toHaveCount(20);
    await expect
      .poll(
        () =>
          setup.aborted.filter((row) => row.path === `/api/v1/instruments/${A}/distributions`)
            .length,
      )
      .toBe(1);
    setup.state.failure = null;
    await choose(page, A);
    await expect(rows(page)).toHaveCount(20);
    gate.release();
    await expect(section(page).getByRole('alert')).toHaveCount(0);
    await expect(rows(page).first()).toContainText('999.12345678 元 / 份');
    evidence.stages.push({
      aborted: setup.aborted,
      new_reader_fresh20: true,
      released_old403_no_withdrawal: true,
    });
    await section(page).scrollIntoViewIfNeeded();
    evidence.screenshots.push(
      await capture(page, info, 'fund-new-reader-ignores-old-aborted403.png'),
    );
    await keyboardAppend(append(page));
    await expect(rows(page)).toHaveCount(40);
    await expect(section(page).getByRole('alert')).toHaveCount(0);
    evidence.screenshots.push(await capture(page, info, 'fund-replacement-reader-can-append.png'));
  });
});

test('fund malformed later page cannot splice its duplicate into the admitted prefix and manual reread starts first20', async ({
  page,
}, info) => {
  await scenario(page, info, 'invalid-later-page-admitted-prefix-only', async (setup, evidence) => {
    await page.goto(target(), { waitUntil: 'networkidle' });
    await expect(rows(page)).toHaveCount(20);
    setup.state.malformed = true;
    await keyboardAppend(append(page));
    await expect(section(page).getByRole('alert')).toBeVisible();
    await expect(rows(page)).toHaveCount(20);
    evidence.screenshots.push(
      await capture(page, info, 'fund-invalid-page-preserves-only-admitted20.png'),
    );
    setup.state.malformed = false;
    const before = setup.read().length;
    await refresh(page).click();
    await expect(rows(page)).toHaveCount(20);
    expect(
      setup
        .read()
        .slice(before)
        .map((call) => new URLSearchParams(call.query).get('cursor')),
    ).toEqual([null]);
    await expect(section(page).getByRole('alert')).toHaveCount(0);
    evidence.stages.push({ invalid_duplicate_rejected: true, manual_reread_first20_only: true });
    await section(page).scrollIntoViewIfNeeded();
    evidence.screenshots.push(await capture(page, info, 'fund-manual-fresh-first20.png'));
  });
});

test('fund Activity keeps its admitted reader but aborts unfinished append and rechecks36hour hint after synthetic65s', async ({
  page,
}, info) => {
  await scenario(
    page,
    info,
    'Activity-retained-reader-synthetic65s-expiry',
    async (setup, evidence) => {
      await page.goto(target(), { waitUntil: 'networkidle' });
      await expect(rows(page)).toHaveCount(20);
      await keyboardAppend(append(page));
      await expect(rows(page)).toHaveCount(40);
      const original = await rows(page).first().elementHandle(),
        gate = setup.holdNext('distribution', true);
      await expect(section(page)).not.toContainText('资料快照超过 36 小时');
      await keyboardAppend(append(page));
      await gate.requested;
      await openAdvancedTools(page);
      await page
        .getByRole('navigation', { name: '主导航', exact: true })
        .getByRole('button', { name: '策略', exact: true })
        .click();
      await expect(page.getByTestId('strategy-overview')).toBeVisible();
      const beforeHidden = setup.calls.length,
        beforeReads = setup.read().length;
      setup.state.phase = 'hidden';
      setup.state.checked = new Date(Date.parse(CHECKED) + 65000).toISOString();
      await page.clock.fastForward(65000);
      await expect
        .poll(
          () =>
            setup.calls.slice(beforeHidden).filter((call) => call.path === '/api/v1/system/alerts')
              .length,
        )
        .toBeGreaterThan(0);
      expect(setup.read()).toHaveLength(beforeReads);
      await expect
        .poll(
          () =>
            setup.aborted.filter((row) => row.path === `/api/v1/instruments/${A}/distributions`)
              .length,
        )
        .toBe(1);
      setup.state.phase = 'returned';
      await page
        .getByRole('navigation', { name: '主导航', exact: true })
        .getByRole('button', { name: '市场', exact: true })
        .click();
      await expect(rows(page)).toHaveCount(40);
      expect(await original!.evaluate((node) => node.isConnected)).toBe(true);
      await expect(section(page)).toContainText('资料快照超过 36 小时');
      gate.release();
      expect(setup.read()).toHaveLength(beforeReads);
      evidence.screenshots.push(
        await capture(page, info, 'fund-Activity-same-reader-stale-hint.png'),
      );
      await keyboardAppend(append(page));
      await expect(rows(page)).toHaveCount(43);
      expect(
        setup
          .read()
          .slice(-2)
          .map((call) => new URLSearchParams(call.query).get('cursor')),
      ).toEqual(['page-40', 'page-40']);
      evidence.stages.push({
        synthetic_hidden_ms: 65000,
        hidden_distribution_GETs: 0,
        shared_alert_positive: true,
        same_reader_DOM: true,
        retry_requires_explicit_append: true,
      });
      evidence.screenshots.push(
        await capture(page, info, 'fund-Activity-explicit-resumed-terminal.png'),
      );
    },
    true,
  );
});

test('fund trusted-480wheel inside whole history cancels still-focused append before5s and remains unchanged after5250ms', async ({
  page,
}, info) => {
  await scenario(
    page,
    info,
    'trusted-wheel-not-vacuous-and-original-deadline',
    async (setup, evidence) => {
      await page.goto(target(), { waitUntil: 'networkidle' });
      await expect(rows(page)).toHaveCount(20);
      const control = append(page),
        gate = setup.holdNext('distribution', true);
      await control.scrollIntoViewIfNeeded();
      const preparation = await geometry(page),
        prepared = await visibleControl(page, control),
        height = page.viewportSize()!.height;
      expect(preparation.offset - 480).toBeGreaterThan(0);
      expect(preparation.offset - 480 + height - preparation.header_bottom).toBeLessThan(
        preparation.section.height,
      );
      expect(prepared.y + 480).toBeGreaterThan(height);
      await page.evaluate(() => {
        const value = {
          phases: [] as { phase: string; at: number }[],
          wheels: [] as { trusted: boolean; delta: number; at: number }[],
        };
        Object.defineProperty(window, '__fundAppendInput', { value });
        addEventListener('laicai:market-query-reading-focus', (event) => {
          if (
            event instanceof CustomEvent &&
            event.detail?.control?.dataset.marketDistributionAppend === 'fund'
          )
            value.phases.push({ phase: event.detail.phase, at: performance.now() });
        });
        addEventListener(
          'wheel',
          (event) =>
            value.wheels.push({
              trusted: event.isTrusted,
              delta: event.deltaY,
              at: performance.now(),
            }),
          { once: true, capture: true, passive: true },
        );
      });
      await keyboardAppend(control);
      await gate.requested;
      const inputY = await page.evaluate(() => scrollY);
      await page.mouse.move(8, height / 2);
      await page.mouse.wheel(0, -480);
      await expect
        .poll(() =>
          page.evaluate(
            () =>
              (window as Window & { __fundAppendInput?: { wheels: unknown[] } }).__fundAppendInput
                ?.wheels.length,
          ),
        )
        .toBe(1);
      await expect
        .poll(() => page.evaluate((y) => Math.abs(scrollY - y), inputY))
        .toBeGreaterThanOrEqual(0.5);
      await expect
        .poll(() =>
          page.evaluate(async () => {
            const y = scrollY;
            await new Promise<void>((resolve) =>
              requestAnimationFrame(() => requestAnimationFrame(() => resolve())),
            );
            return y === scrollY;
          }),
        )
        .toBe(true);
      const before = await geometry(page),
        location = await documentState(page),
        beforeControl = await control.boundingBox(),
        releasedAt = await page.evaluate(() => performance.now());
      expect(before.offset).toBeGreaterThan(0);
      expect(before.offset + height - before.header_bottom).toBeLessThan(before.section.height);
      expect(beforeControl!.y).toBeGreaterThan(height);
      await expect(control).toBeFocused();
      gate.release();
      await expect(rows(page)).toHaveCount(40);
      await expect(control).toBeFocused();
      const after = await geometry(page),
        measuredAt = await page.evaluate(() => performance.now());
      expect(Math.abs(after.y - before.y)).toBeLessThanOrEqual(2);
      expect((await control.boundingBox())!.y).toBeGreaterThan(height);
      const input = await page.evaluate(
        () =>
          (
            window as Window & {
              __fundAppendInput?: {
                phases: { phase: string; at: number }[];
                wheels: { trusted: boolean; delta: number; at: number }[];
              };
            }
          ).__fundAppendInput!,
      );
      expect(input.wheels).toHaveLength(1);
      expect(input.wheels[0]).toMatchObject({ trusted: true, delta: -480 });
      expect(input.phases.map((value) => value.phase)).toEqual(['start', 'settled']);
      const started = input.phases[0].at;
      expect(input.wheels[0].at).toBeGreaterThanOrEqual(started);
      expect(input.phases[1].at).toBeGreaterThanOrEqual(releasedAt);
      for (const at of [input.wheels[0].at, releasedAt, input.phases[1].at, measuredAt])
        expect(at - started).toBeLessThan(5000);
      await page.waitForTimeout(
        await page.evaluate((start) => Math.max(0, start + 5250 - performance.now()), started),
      );
      const deadlineAt = await page.evaluate(() => performance.now()),
        final = await geometry(page),
        finalLocation = await documentState(page);
      expect(deadlineAt - started).toBeGreaterThanOrEqual(5250);
      expect(Math.abs(final.y - before.y)).toBeLessThanOrEqual(2);
      expect(finalLocation.href).toBe(location.href);
      expect(finalLocation.entry).toBe(location.entry);
      expect(finalLocation.length).toBe(location.length);
      await expect(control).toBeFocused();
      expect(setup.read()).toHaveLength(2);
      evidence.stages.push({
        preparation,
        prepared,
        beforeControl,
        input,
        releasedAt,
        measuredAt,
        deadlineAt,
        before,
        after,
        final,
        location,
        finalLocation,
      });
      evidence.screenshots.push(
        await capture(page, info, 'fund-trusted-wheel-offscreen-control.png'),
      );
      await control.scrollIntoViewIfNeeded();
      await visibleControl(page, control);
      evidence.screenshots.push(
        await capture(page, info, 'fund-programmatic-return-same-focused-control.png'),
      );
    },
  );
});

async function deepRead(page: Page) {
  const row = rows(page).last();
  const toggle = row.getByRole('button', { name: /^(展开|收起)公告依据$/ });
  const detailId = `fund-distribution-${batch(A, 40).items.at(-1)!.id}`;
  await expect(toggle).toHaveAttribute('aria-controls', detailId);
  if ((await toggle.getAttribute('aria-expanded')) === 'false') await toggle.click();
  await expect(toggle).toHaveAttribute('aria-expanded', 'true');
  await expect(row.locator(`[id="${detailId}"]`)).toBeVisible();
  await expect(page.locator('.published-market .price-chart canvas').first()).toBeVisible();
  await row.scrollIntoViewIfNeeded();
  const priorY = await page.evaluate(() => {
    const events: { trusted: boolean; delta: number }[] = [];
    Object.defineProperty(window, '__fundDeepWheel', { value: events, configurable: true });
    addEventListener(
      'wheel',
      (event) => events.push({ trusted: event.isTrusted, delta: event.deltaY }),
      { once: true, capture: true, passive: true },
    );
    return scrollY;
  });
  await page.mouse.move(8, page.viewportSize()!.height / 2);
  await page.mouse.wheel(0, -1);
  await expect
    .poll(() =>
      page.evaluate(
        () => (window as Window & { __fundDeepWheel?: unknown[] }).__fundDeepWheel?.length,
      ),
    )
    .toBe(1);
  await expect
    .poll(() => page.evaluate((y) => Math.abs(scrollY - y), priorY))
    .toBeGreaterThanOrEqual(0.5);
  await row.evaluate((element) => {
    const header = document.querySelector('.site-header')!.getBoundingClientRect().bottom;
    scrollTo({
      top: scrollY + element.getBoundingClientRect().top + 32 - header,
      behavior: 'instant',
    });
  });
  await expect
    .poll(() =>
      page.evaluate((id) => {
        const value = JSON.parse(
          sessionStorage.getItem('laicai.market-reading-positions.v1') ?? 'null',
        )?.items?.[`real:${id}`];
        const section = document.querySelector('#real-distributions')!.getBoundingClientRect();
        const line = document.querySelector('.site-header')!.getBoundingClientRect().bottom;
        return (
          value?.sectionId === 'real-distributions' &&
          Math.abs(value.offset - (line - section.top)) <= 2
        );
      }, A),
    )
    .toBe(true);
  return {
    geometry: await geometry(page),
    document: await documentState(page),
    locator: await page.evaluate(
      (id) =>
        JSON.parse(sessionStorage.getItem('laicai.market-reading-positions.v1') ?? 'null')?.items?.[
          `real:${id}`
        ],
      A,
    ),
  };
}

test('fund outgrown whole-history locator returns to neutralH2 but explicit cold source fragment wins', async ({
  page,
}, info) => {
  await scenario(
    page,
    info,
    'deep-whole-shrink-and-cold-fragment-priority',
    async (setup, evidence) => {
      await page.goto(target(), { waitUntil: 'networkidle' });
      await expect(rows(page)).toHaveCount(20);
      await keyboardAppend(append(page));
      await expect(rows(page)).toHaveCount(40);
      await keyboardAppend(append(page));
      await expect(rows(page)).toHaveCount(43);
      const reading = await deepRead(page),
        before = await documentState(page),
        gate = setup.holdNext('overview');
      await page.reload({ waitUntil: 'load' });
      await gate.requested;
      await expect(
        page.locator(
          `.published-market[data-market-reading-instrument="${A}"] #real-distributions`,
        ),
      ).toHaveCount(0);
      gate.release();
      await expect(rows(page)).toHaveCount(20);
      await page.waitForTimeout(5250);
      const after = await geometry(page),
        afterDocument = await documentState(page);
      expect(reading.geometry.offset).toBeGreaterThan(after.section.height);
      expect(Math.abs(after.y - after.h2.expected_y)).toBeLessThanOrEqual(2);
      expect(afterDocument.id).not.toBe(before.id);
      expect(afterDocument.navigation).toBe('reload');
      expect(afterDocument.entry).toBe(before.entry);
      expect(afterDocument.href).toBe(before.href);
      expect(new URLSearchParams(setup.read().at(-1)!.query).get('cursor')).toBeNull();
      evidence.screenshots.push(await capture(page, info, 'fund-new-first20-neutral-heading.png'));
      const first20Height = after.section.height;
      await keyboardAppend(append(page));
      await expect(rows(page)).toHaveCount(40);
      await keyboardAppend(append(page));
      await expect(rows(page)).toHaveCount(43);
      const coldReading = await deepRead(page),
        beforeCold = await documentState(page);
      expect(coldReading.locator.offset).toBeGreaterThan(first20Height);
      const cold = new URL(page.url()),
        entries = [...cold.searchParams];
      cold.search = '';
      for (const [key, value] of [...entries].reverse()) cold.searchParams.append(key, value);
      cold.hash = 'real-sources';
      const coldGate = setup.holdNext('overview');
      await page.goto(cold.href, { waitUntil: 'load' });
      await coldGate.requested;
      await expect(
        page.locator(`.published-market[data-market-reading-instrument="${A}"] #real-sources`),
      ).toHaveCount(0);
      coldGate.release();
      await expect(page.locator('#real-sources')).toBeVisible();
      await page.waitForTimeout(5250);
      const source = await page.locator('#real-sources').evaluate((element) => {
        const box = element.getBoundingClientRect(),
          header = document.querySelector('.site-header')!.getBoundingClientRect();
        const margin = Number.parseFloat(getComputedStyle(element).scrollMarginTop) || 0;
        return {
          y: scrollY,
          expected_y: Math.max(
            0,
            Math.min(
              scrollY + box.top - Math.max(header.bottom, margin),
              document.documentElement.scrollHeight - innerHeight,
            ),
          ),
        };
      });
      expect(Math.abs(source.y - source.expected_y)).toBeLessThanOrEqual(2);
      expect(new URL(page.url()).hash).toBe('#real-sources');
      const coldDocument = await documentState(page);
      expect(coldDocument.id).not.toBe(beforeCold.id);
      expect(coldDocument.navigation).toBe('navigate');
      evidence.stages.push({
        reading,
        before,
        after,
        afterDocument,
        first20Height,
        coldReading,
        beforeCold,
        coldDocument,
        source,
      });
      evidence.screenshots.push(
        await capture(page, info, 'fund-cold-sources-priority-over-deep-history.png'),
      );
    },
  );
});
