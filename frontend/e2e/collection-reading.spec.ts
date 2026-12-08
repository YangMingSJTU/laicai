import { openAdvancedTools } from './advanced-tools';
import { createHash } from 'node:crypto';
import { readFile, readdir, writeFile } from 'node:fs/promises';
import { expect, test, type Page, type TestInfo } from '@playwright/test';
import {
  categoryFixture,
  TEST_COLLECTION_STATUS,
  TEST_SECTION,
} from '../src/market/api.test-support';
import type { ResearchRun } from '../src/market/api';
import { publishedFixture } from '../src/market/published.test-support';
import { stockDailyFixture } from '../src/market/stock-daily.test-support';
import { stockDailyRefreshFixture } from '../src/market/stock-daily-refresh.test-support';
import { stockEmptyOverview } from '../src/market/stock-profile.test-support';
import { ALERT_COVERAGE } from '../src/platform/alerts-api';
import { testAttention } from '../src/platform/alerts.test-support';
import { monitorFixture } from '../src/platform/incident-monitor.test-support';
import { overviewFixture } from '../src/strategies/overview.test-support';
import { TEMPLATE_FIXTURES } from '../src/strategies/strategy.test-support';
import { scanFixture } from './scan-fixtures';

test.skip(
  process.env.LAICAI_COLLECTION_READING_E2E !== '1',
  'Explicit offline collection reading opt-in required',
);
test.use({ serviceWorkers: 'block' });
const ORIGIN = 'http://127.0.0.1:4174',
  DIST = new URL('../dist/', import.meta.url);
const CHECKED = '2026-10-20T12:00:00Z';
const A = 'TEST:COLLECTION_READING_A',
  B = 'TEST:COLLECTION_READING_B',
  Q = 'TEST:COLLECTION_QUOTE_ONLY';
const STOCK = 'XSHG:600519';
const RUNS = '/api/v1/research/runs',
  STATUS = '/api/v1/research/collection-status';
const hash = (value: Buffer | string) => createHash('sha256').update(value).digest('hex');
const panel = (page: Page) => page.getByRole('region', { name: '自动观察运行状态', exact: true });
const toggle = (page: Page) => panel(page).getByRole('button', { name: /^(展开|收起)运行信息$/ });
const records = (page: Page) => panel(page).locator('.collection-runs > li');
const target = (id = A) =>
  `${ORIGIN}/?page=market&market_experiment_scope=${id.startsWith('TEST:') ? 'fixture' : 'real'}&market_experiment_instrument=${encodeURIComponent(id)}`;
function exact(url: URL, pairs: Record<string, string>) {
  return (
    [...url.searchParams].length === Object.keys(pairs).length &&
    Object.entries(pairs).every(
      ([key, value]) =>
        url.searchParams.getAll(key).length === 1 && url.searchParams.get(key) === value,
    )
  );
}
function runRows(id: string, epoch: number, count: number): ResearchRun[] {
  return Array.from({ length: count }, (_, index) => {
    const digest = hash(`${id}:${epoch}:${index}`),
      day = new Date(Date.UTC(2026, 9, 20 - index)).toISOString().slice(0, 10);
    const status = (['succeeded', 'failed', 'blocked', 'retry_wait'] as const)[index % 4];
    return {
      id: `${digest.slice(0, 8)}-${digest.slice(8, 12)}-4${digest.slice(13, 16)}-8${digest.slice(17, 20)}-${digest.slice(20, 32)}`,
      instrument_id: id,
      decision_date: day,
      kind: index === 0 ? 'formal' : 'backfill',
      data_mode: 'fixture',
      window_start: `${day}T07:30:00Z`,
      window_end: `${day}T13:00:00Z`,
      status,
      reason_code: status === 'succeeded' ? null : 'SOURCE_UNAVAILABLE',
      attempt: (index % 3) + 1,
      observation_id: status === 'succeeded' ? hash(`observation:${digest}`) : null,
      snapshot_id: status === 'succeeded' ? hash(`snapshot:${digest}`) : null,
    };
  });
}
type Call = {
  path: string;
  query: string;
  method: string;
  phase: string;
  status: number;
  body_sha256: string;
};
async function fixture(page: Page, emulated = false) {
  const startedAt = new Date().toISOString();
  const etfs = [A, B, Q].map((id, index) => {
    const value = publishedFixture(id, String(index + 1).repeat(64));
    value.instrument.capabilities.profile = {
      status: 'disabled',
      reason_code: 'FIXTURE_ONLY',
      reason: '离线验收不读取基金资料。',
    };
    value.instrument.capabilities.research = {
      status: 'available',
      reason_code: 'FIXTURE_ONLY',
      reason: '仅合成TEST观察合同，不授予真实研究用途。',
    };
    if (id === Q)
      value.instrument.capabilities.research = {
        status: 'disabled',
        reason_code: 'FIXTURE_QUOTE_ONLY',
        reason: '离线仅行情身份。',
      };
    return value;
  });
  const stock = stockEmptyOverview();
  stock.instrument.capabilities.profile = {
    status: 'disabled',
    reason_code: 'FIXTURE_ONLY',
    reason: '本验收不读取股票资料。',
  };
  stock.instrument.capabilities.daily_bars = {
    status: 'available',
    reason_code: 'STOCK_DAILY_DISPLAY_VERIFIED',
    reason: '合成日线仅用于已渲染的股票门禁对照。',
  };
  const instruments = [...etfs.map((item) => item.instrument), stock.instrument];
  const state = {
    phase: 'initial',
    checked: CHECKED,
    counts: { [A]: 20, [B]: 2, [Q]: 1 } as Record<string, number>,
    epochs: { [A]: 1, [B]: 1, [Q]: 1 } as Record<string, number>,
    failures: {} as Record<string, number | undefined>,
  };
  const calls: Call[] = [],
    reads: {
      instrument_id: string;
      phase: string;
      status: number;
      body: unknown;
      body_sha256: string;
    }[] = [];
  const rejected: string[] = [],
    errors: string[] = [],
    aborted: string[] = [];
  const assets = new Map<string, string>([
    ['/', hash(await readFile(new URL('index.html', DIST)))],
  ]);
  for (const name of await readdir(new URL('assets/', DIST))) {
    expect(name).toMatch(/^[A-Za-z0-9_-][A-Za-z0-9._-]*$/);
    assets.set(`/assets/${name}`, hash(await readFile(new URL(`assets/${name}`, DIST))));
  }
  const downloads: { path: string; size: number; sha256: string }[] = [],
    pending: Promise<void>[] = [];
  const holds: {
    id: string;
    requested: boolean;
    ready: () => void;
    wait: Promise<void>;
    release: () => void;
  }[] = [];
  const holdNext = (id = A) => {
    let ready!: () => void, release!: () => void;
    const requested = new Promise<void>((resolve) => (ready = resolve)),
      wait = new Promise<void>((resolve) => (release = resolve));
    holds.push({ id, requested: false, ready, wait, release });
    return { requested, release };
  };
  page.on('pageerror', () => errors.push('pageerror'));
  page.on('requestfailed', (request) => {
    const url = new URL(request.url());
    if (url.origin === ORIGIN && url.pathname === RUNS) aborted.push(url.search);
  });
  page.on('response', (response) => {
    const url = new URL(response.url());
    if (url.origin !== ORIGIN || !assets.has(url.pathname)) return;
    pending.push(
      (async () => {
        try {
          expect(response.status()).toBe(200);
          const body = await response.body();
          expect(hash(body)).toBe(assets.get(url.pathname));
          downloads.push({ path: url.pathname, size: body.length, sha256: hash(body) });
        } catch {
          errors.push(`asset_hash:${url.pathname}`);
        }
      })(),
    );
  });
  if (emulated) await page.clock.install({ time: new Date(CHECKED) });
  else
    await page.addInitScript(
      ({ checked }) => {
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
      },
      { checked: CHECKED },
    );
  await page.addInitScript(() => {
    if (sessionStorage.getItem('laicai.collection-reading.fixture') !== '1') {
      sessionStorage.clear();
      localStorage.clear();
      sessionStorage.setItem('laicai.collection-reading.fixture', '1');
      sessionStorage.setItem('laicai.mode', '"real"');
    }
    Object.defineProperty(window, '__collectionReadingDocument', {
      value: {
        id: crypto.randomUUID(),
        href: location.href,
        input_reading: sessionStorage.getItem('laicai.market-reading-positions.v1'),
      },
    });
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
      if (!assets.has(path) || (path !== '/' && url.search !== '')) return reject();
      if (
        path === '/' &&
        !instruments.some((item) => {
          const scope = item.id.startsWith('TEST:') ? 'fixture' : 'real';
          return (
            exact(url, {
              page: 'market',
              market_experiment_scope: scope,
              market_experiment_instrument: item.id,
            }) ||
            exact(url, {
              page: 'market',
              market_experiment_scope: scope,
              market_experiment_instrument: item.id,
              market_observation_scope: scope,
              market_observation_instrument: item.id,
              market_observation_kind: 'fixed',
            })
          );
        })
      )
        return reject();
      await route.continue();
      return;
    }
    let body: unknown,
      status = 200;
    const etf = etfs.find((item) => path.startsWith(`/api/v1/instruments/${item.instrument.id}/`));
    if (path === '/api/v1/instruments' && exact(url, {}))
      body = { items: instruments, catalog_source: 'configured_candidate' };
    else if (path === '/api/v1/market-categories' && exact(url, {}))
      body = categoryFixture(instruments.map((item) => item.id));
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
        expires_at: new Date(Date.parse(state.checked) + 60_000).toISOString(),
      };
    else if (path === STATUS && exact(url, {}))
      body = {
        ...TEST_COLLECTION_STATUS,
        status: 'configured',
        reason_code: null,
        metadata_as_of: '2026-10-20T08:00:00Z',
        worker_status: 'late',
        worker_last_scan: '2026-10-20T08:01:00Z',
        message: '离线合成运行信息；不代表后台实际运行或来源许可。',
      };
    else if (path === RUNS) {
      const id = url.searchParams.get('instrument_id');
      if (!id || ![A, B].includes(id) || !exact(url, { instrument_id: id, limit: '20' }))
        return reject();
      status = state.failures[id] ?? 200;
      body =
        status === 200
          ? { items: runRows(id, state.epochs[id], state.counts[id]) }
          : {
              detail: { code: status === 403 ? 'RESEARCH_READ_WITHDRAWN' : 'DATABASE_UNAVAILABLE' },
            };
      const json = JSON.stringify(body);
      calls.push({
        path,
        query: url.search,
        method: 'GET',
        phase: state.phase,
        status,
        body_sha256: hash(json),
      });
      reads.push({ instrument_id: id, phase: state.phase, status, body, body_sha256: hash(json) });
      const hold = holds.find((item) => item.id === id && !item.requested);
      if (hold) {
        hold.requested = true;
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
        if (!hold) errors.push('runs_fulfill_failed');
      }
      return;
    } else if (etf && path.endsWith('/overview') && exact(url, {})) body = etf.overview;
    else if (
      etf &&
      path.endsWith('/bars') &&
      ['1m', '3m', '6m', '1y'].some((interval) =>
        exact(url, { view_context: etf.context.id, interval }),
      )
    )
      body = etf.barResponse;
    else if (
      etf &&
      path.endsWith('/observations') &&
      etf.instrument.id !== Q &&
      exact(url, { view_context: etf.context.id, limit: '3' })
    )
      body = {
        instrument_id: etf.instrument.id,
        data_mode: 'fixture',
        items: etf.observations.slice(0, 3),
        next_cursor: null,
        as_of: etf.context.quote_cutoff,
        view_context: etf.context,
      };
    else if (etf && path.endsWith('/distributions') && exact(url, { limit: '20' }))
      body = { ...TEST_SECTION, instrument_id: etf.instrument.id };
    else if (path === `/api/v1/instruments/${STOCK}/overview` && exact(url, {})) body = stock;
    else if (path === `/api/v1/instruments/${STOCK}/stock-daily` && exact(url, {}))
      body = stockDailyFixture();
    else if (path === `/api/v1/instruments/${STOCK}/stock-daily-refresh` && exact(url, {}))
      body = {
        ...stockDailyRefreshFixture('not_recorded'),
        checked_at: state.checked,
        expires_at: new Date(Date.parse(state.checked) + 60_000).toISOString(),
      };
    else if (
      path === '/api/v1/market-experiments' &&
      instruments.some((item) =>
        exact(url, {
          instrument_id: item.id,
          scope: item.id.startsWith('TEST:') ? 'fixture' : 'real',
          include_archived: 'false',
          limit: '20',
        }),
      )
    )
      body = {
        contract: 'market-experiment-directory/v1',
        scope: url.searchParams.get('scope'),
        instrument_id: url.searchParams.get('instrument_id'),
        include_archived: false,
        checked_at: state.checked,
        simulation_enabled: false,
        items: [],
        total_count: 0,
        context: 'collection-reading-experiments',
        next_cursor: null,
      };
    if (body === undefined) return reject();
    const json = JSON.stringify(body);
    calls.push({
      path,
      query: url.search,
      method: 'GET',
      phase: state.phase,
      status,
      body_sha256: hash(json),
    });
    await route.fulfill({
      status,
      contentType: 'application/json',
      headers: { 'Cache-Control': 'no-store' },
      body: json,
    });
  });
  return {
    startedAt,
    state,
    calls,
    reads,
    rejected,
    errors,
    aborted,
    assets,
    downloads,
    pending,
    holdNext,
    release: () => holds.forEach((hold) => hold.release()),
    runs: (id = A) =>
      calls.filter(
        (call) => call.path === RUNS && new URLSearchParams(call.query).get('instrument_id') === id,
      ),
    statuses: () => calls.filter((call) => call.path === STATUS),
  };
}
type Fixture = Awaited<ReturnType<typeof fixture>>;
async function position(page: Page) {
  return page.evaluate(() => {
    const section = document.querySelector('#real-collection')!,
      rect = section.getBoundingClientRect(),
      header = document.querySelector('.site-header')!.getBoundingClientRect();
    const control = section.querySelector<HTMLElement>('button[aria-expanded]')!,
      box = control.getBoundingClientRect();
    const margin = Number.parseFloat(getComputedStyle(control).scrollMarginTop) || 0,
      maximum = Math.max(0, document.documentElement.scrollHeight - innerHeight),
      requested = box.top + scrollY - Math.max(header.bottom, margin);
    return {
      y: scrollY,
      client: document.documentElement.clientWidth,
      scroll: document.documentElement.scrollWidth,
      body_client: document.body.clientWidth,
      body_scroll: document.body.scrollWidth,
      viewport_height: innerHeight,
      maximum_scroll: maximum,
      header: header.bottom,
      section: { top: rect.top, bottom: rect.bottom, height: rect.height },
      offset: Math.max(0, header.bottom) - rect.top,
      toggle: {
        top: box.top,
        bottom: box.bottom,
        margin,
        requested_y: requested,
        expected_y: Math.max(0, Math.min(requested, maximum)),
        document_bottom_clamp: requested > maximum,
        marked: control.hasAttribute('data-market-collection-reading-start'),
      },
      href: location.href,
      history_length: history.length,
      entry: history.state?.laicaiEntryId as string | undefined,
      focus_toggle: document.activeElement === control,
    };
  });
}
async function documentState(page: Page) {
  return page.evaluate(() => ({
    ...(
      window as Window & {
        __collectionReadingDocument?: { id: string; href: string; input_reading: string | null };
      }
    ).__collectionReadingDocument,
    navigation: (
      performance.getEntriesByType('navigation')[0] as PerformanceNavigationTiming | undefined
    )?.type,
    entry: history.state?.laicaiEntryId as string | undefined,
  }));
}
async function capture(page: Page, info: TestInfo, name: string) {
  const bytes = await page.screenshot({ path: info.outputPath(name), animations: 'disabled' });
  return {
    name,
    sha256: hash(bytes),
    size: bytes.length,
    width: bytes.readUInt32BE(16),
    height: bytes.readUInt32BE(20),
  };
}
async function choose(page: Page, id: string) {
  const directory = page.getByRole('region', { name: '品种目录与自选', exact: true }),
    expand = directory.getByRole('button', { name: '展开品种与自选', exact: true });
  if (await expand.isVisible()) await expand.click();
  await directory
    .getByRole('button', {
      name: id === STOCK ? `查看 贵州茅台 ${STOCK}` : `查看 工程验收 ETF ${id} ${id}`,
      exact: true,
    })
    .click();
  await expect(page.locator(id === STOCK ? '.stock-market' : '.published-market')).toBeVisible();
}
async function core(page: Page) {
  return page
    .getByRole('region', { name: '日线走势', exact: true })
    .locator('canvas')
    .first()
    .evaluate((element) => {
      const canvas = element as HTMLCanvasElement,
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
    });
}
async function deepRead(page: Page) {
  await expect(
    page.locator(`.published-market[data-mode="fixture"][data-market-reading-instrument="${A}"]`),
  ).toBeVisible();
  // There is no held request in this helper. Finish the normal overview/query
  // transition before issuing a new user's read; do not race a provisional root.
  await page.waitForLoadState('networkidle');
  await page.evaluate(
    () =>
      new Promise<void>((resolve) =>
        requestAnimationFrame(() => requestAnimationFrame(() => resolve())),
      ),
  );
  await page.evaluate(() => {
    const probe = { events: [] as { trusted: boolean; delta: number; y: number; at: number }[] };
    Object.defineProperty(window, '__collectionReadingWheel', { configurable: true, value: probe });
    window.addEventListener(
      'wheel',
      (event) => {
        probe.events.push({
          trusted: event.isTrusted,
          delta: event.deltaY,
          y: scrollY,
          at: performance.now(),
        });
      },
      { capture: true, passive: true, once: true },
    );
  });
  const beforeWheel = await position(page);
  await page.mouse.move(8, page.viewportSize()!.height / 2);
  await page.mouse.wheel(0, 240);
  await expect.poll(() => page.evaluate(() => scrollY)).toBeGreaterThan(beforeWheel.y);
  await page.evaluate(
    () =>
      new Promise<void>((resolve) =>
        requestAnimationFrame(() => requestAnimationFrame(() => resolve())),
      ),
  );
  const afterWheel = await position(page);
  expect(afterWheel.y).toBeGreaterThan(beforeWheel.y);
  await records(page)
    .last()
    .evaluate((row) => {
      const header = document.querySelector('.site-header')!.getBoundingClientRect().bottom;
      window.scrollTo({
        top: row.getBoundingClientRect().top + scrollY + 32 - header,
        behavior: 'instant',
      });
    });
  await page.waitForTimeout(150);
  const actual = await position(page);
  expect(actual.offset).toBeGreaterThan(0);
  expect(actual.offset).toBeLessThan(actual.section.height);
  await expect
    .poll(() =>
      page.evaluate(() => {
        const saved = JSON.parse(
          sessionStorage.getItem('laicai.market-reading-positions.v1') ?? 'null',
        )?.items?.['fixture:TEST:COLLECTION_READING_A'];
        const section = document.querySelector('#real-collection')!.getBoundingClientRect();
        const line = Math.max(
          0,
          document.querySelector('.site-header')!.getBoundingClientRect().bottom,
        );
        return (
          saved?.sectionId === 'real-collection' &&
          Number.isFinite(saved.offset) &&
          Math.abs(saved.offset - (line - section.top)) <= 2
        );
      }),
    )
    .toBe(true);
  const input = await page.evaluate(
    () =>
      (
        window as Window & {
          __collectionReadingWheel?: {
            events: { trusted: boolean; delta: number; y: number; at: number }[];
          };
        }
      ).__collectionReadingWheel,
  );
  expect(input?.events).toHaveLength(1);
  expect(input!.events[0].trusted).toBe(true);
  expect(input!.events[0].delta).toBe(240);
  return {
    before_wheel: beforeWheel,
    after_wheel: afterWheel,
    reading: await position(page),
    input,
    saved_reading: await page.evaluate(() =>
      sessionStorage.getItem('laicai.market-reading-positions.v1'),
    ),
  };
}
async function finish(page: Page, info: TestInfo, setup: Fixture, proof: Record<string, unknown>) {
  setup.release();
  await Promise.all(setup.pending);
  const closed =
    !setup.rejected.length &&
    !setup.errors.length &&
    setup.calls.every((call) => call.method === 'GET');
  const value = {
    contract: 'collection-reading-offline/v1',
    fixture: 'locally-fulfilled-synthetic-DTOs-not-API-Worker-or-source',
    project: info.project.name,
    viewport: page.viewportSize(),
    engineering305_not_real320: info.project.name === 'engineering-305',
    started_at: setup.startedAt,
    finished_at: new Date().toISOString(),
    ...proof,
    status: proof.status === 'passed' && closed ? 'passed' : 'incomplete',
    calls: setup.calls,
    run_reads: setup.reads,
    aborted: setup.aborted,
    rejected: setup.rejected,
    page_errors: setup.errors,
    expected_assets: Object.fromEntries(setup.assets),
    asset_downloads: setup.downloads,
  };
  const filename = info.outputPath('collection-reading-proof.json');
  await writeFile(filename, JSON.stringify(value, null, 2) + '\n', { flag: 'wx' });
  await info.attach('collection-reading-proof', {
    path: filename,
    contentType: 'application/json',
  });
  expect(setup.rejected).toEqual([]);
  expect(setup.errors).toEqual([]);
  expect(setup.calls.every((call) => call.method === 'GET')).toBe(true);
}

test('fresh reader per identity and document rechecks current limit20 then clamps a shortened panel', async ({
  page,
}, info) => {
  const setup = await fixture(page),
    stages: unknown[] = [],
    screenshots: Awaited<ReturnType<typeof capture>>[] = [];
  let passed = false;
  try {
    await page.goto(target(), { waitUntil: 'networkidle' });
    await expect.poll(() => core(page)).toBeGreaterThan(30);
    await expect(toggle(page)).toHaveAttribute('aria-expanded', 'false');
    expect(setup.runs()).toHaveLength(0);
    await toggle(page).click();
    await expect(records(page)).toHaveCount(20);
    expect(setup.runs()).toHaveLength(1);
    await choose(page, B);
    await expect(toggle(page)).toHaveAttribute('aria-expanded', 'false');
    expect(setup.runs(B)).toHaveLength(0);
    await toggle(page).click();
    await expect(records(page)).toHaveCount(2);
    expect(setup.runs(B)).toHaveLength(1);
    setup.state.epochs[A] = 2;
    setup.state.phase = 'return_A_fresh';
    await choose(page, A);
    await expect(records(page)).toHaveCount(20);
    expect(setup.runs()).toHaveLength(2);
    await expect(records(page).first()).toContainText(runRows(A, 2, 20)[0].id);
    const deepInput = await deepRead(page);
    const deep = await position(page),
      oldDocument = await documentState(page);
    const saved = await page.evaluate(() =>
      sessionStorage.getItem('laicai.market-reading-positions.v1'),
    );
    screenshots.push(await capture(page, info, 'old-current-twenty-deep.png'));
    stages.push({
      phase: 'twenty_deep',
      geometry: deep,
      document: oldDocument,
      saved_reading: saved,
      deep_input: deepInput,
      reads: setup.reads,
    });
    setup.state.counts[A] = 1;
    setup.state.epochs[A] = 3;
    setup.state.phase = 'reload_new_current_one';
    await page.reload({ waitUntil: 'networkidle' });
    await expect(records(page)).toHaveCount(1);
    await expect(records(page).first()).toContainText(runRows(A, 3, 1)[0].id);
    expect(setup.runs()).toHaveLength(3);
    await page.waitForTimeout(5250);
    const fresh = await position(page),
      newDocument = await documentState(page);
    expect(newDocument.id).not.toBe(oldDocument.id);
    expect(newDocument.navigation).toBe('reload');
    expect(newDocument.entry).toBe(oldDocument.entry);
    expect(deep.offset).toBeGreaterThan(fresh.section.height);
    expect(fresh.toggle.marked).toBe(true);
    expect(Math.abs(fresh.y - fresh.toggle.expected_y)).toBeLessThanOrEqual(2);
    expect(fresh.toggle.top).toBeGreaterThanOrEqual(fresh.header - 1);
    expect(fresh.toggle.bottom).toBeLessThanOrEqual(fresh.viewport_height + 1);
    expect(setup.runs()).toHaveLength(3);
    screenshots.push(await capture(page, info, 'fresh-one-at-running-toggle.png'));
    stages.push({
      phase: 'current_one_not_frozen_history',
      geometry: fresh,
      document: newDocument,
      runs: setup.runs(),
    });
    await choose(page, Q);
    await expect(
      page.locator(`.published-market[data-mode="fixture"][data-market-reading-instrument="${Q}"]`),
    ).toBeVisible();
    await expect(panel(page)).toHaveCount(0);
    const stockDailyResponse = page.waitForResponse((response) => {
      const url = new URL(response.url());
      return (
        url.origin === ORIGIN &&
        decodeURIComponent(url.pathname) === `/api/v1/instruments/${STOCK}/stock-daily` &&
        response.request().method() === 'GET' &&
        exact(url, {}) &&
        response.status() === 200
      );
    });
    await choose(page, STOCK);
    await stockDailyResponse;
    await expect(
      page
        .getByRole('region', { name: '当前股票', exact: true })
        .getByText('1,330', { exact: true }),
    ).toBeVisible();
    await expect(panel(page)).toHaveCount(0);
    stages.push({
      phase: 'settled_nonresearch_surfaces',
      quote_only_mode: 'fixture',
      quote_only_identity: Q,
      stock_daily_status: 200,
      stock_rendered_close: '1,330',
      task_requests: setup.calls.filter((call) => call.path === RUNS),
    });
    expect(
      setup.calls
        .filter((call) => call.path === RUNS)
        .every((call) => [A, B].includes(new URLSearchParams(call.query).get('instrument_id')!)),
    ).toBe(true);
    expect(setup.runs()).toHaveLength(3);
    expect(setup.runs(B)).toHaveLength(1);
    passed = true;
  } finally {
    await finish(page, info, setup, {
      case: 'fresh-identity-reload-shrink-and-gates',
      status: passed ? 'passed' : 'incomplete',
      browser_clock: 'Date-only-native-navigation',
      stages,
      screenshots,
    });
  }
});

test('visible polling pauses while Activity is hidden and resumes one current polling loop', async ({
  page,
}, info) => {
  const setup = await fixture(page, true),
    stages: unknown[] = [],
    screenshots: Awaited<ReturnType<typeof capture>>[] = [];
  let passed = false;
  setup.state.counts[A] = 2;
  try {
    await page.goto(target(), { waitUntil: 'networkidle' });
    await toggle(page).click();
    await expect(records(page)).toHaveCount(2);
    const original = await panel(page).elementHandle();
    expect(setup.runs()).toHaveLength(1);
    expect(setup.statuses()).toHaveLength(1);
    setup.state.phase = 'active_poll';
    await page.clock.fastForward(60_001);
    await expect.poll(() => setup.runs().length).toBe(2);
    await expect.poll(() => setup.statuses().length).toBe(2);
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
    setup.state.checked = '2026-10-20T12:02:05Z';
    const before = { runs: setup.runs().length, status: setup.statuses().length };
    await page.clock.fastForward(65_000);
    await page.evaluate(() => {
      window.dispatchEvent(new Event('online'));
      window.dispatchEvent(new Event('visibilitychange'));
    });
    await expect
      .poll(
        () =>
          setup.calls.filter(
            (call) => call.phase === 'hidden' && call.path === '/api/v1/system/alerts',
          ).length,
      )
      .toBeGreaterThan(0);
    await page.waitForTimeout(200);
    expect(setup.runs()).toHaveLength(before.runs);
    expect(setup.statuses()).toHaveLength(before.status);
    screenshots.push(await capture(page, info, 'hidden-global-positive-market-quiet.png'));
    setup.state.phase = 'returned_current';
    setup.state.epochs[A] = 2;
    await page
      .getByRole('navigation', { name: '主导航', exact: true })
      .getByRole('button', { name: '市场', exact: true })
      .click();
    await expect(records(page).first()).toContainText(runRows(A, 2, 2)[0].id);
    expect(await panel(page).evaluate((node, old) => node === old, original)).toBe(true);
    await expect.poll(() => setup.runs().length).toBe(before.runs + 1);
    await expect.poll(() => setup.statuses().length).toBe(before.status + 1);
    setup.state.phase = 'next_visible_poll';
    await page.clock.fastForward(60_001);
    await expect.poll(() => setup.runs().length).toBe(before.runs + 2);
    await expect.poll(() => setup.statuses().length).toBe(before.status + 2);
    await expect(toggle(page)).toHaveAttribute('aria-expanded', 'true');
    screenshots.push(await capture(page, info, 'returned-one-current-poll-loop.png'));
    stages.push({
      phase: 'polling_windows',
      before_hidden: before,
      hidden_reads: setup.calls.filter(
        (call) => call.phase === 'hidden' && [RUNS, STATUS].includes(call.path),
      ),
      global_positive: setup.calls.filter(
        (call) => call.phase === 'hidden' && call.path === '/api/v1/system/alerts',
      ),
      runs: setup.runs(),
      statuses: setup.statuses(),
      same_panel_dom: true,
    });
    passed = true;
  } finally {
    await finish(page, info, setup, {
      case: 'Activity-single-current-poll-loop',
      status: passed ? 'passed' : 'incomplete',
      browser_clock: 'synthetic60s-plus-hidden65s-not-wall-clock-SLA',
      stages,
      screenshots,
    });
  }
});

test('closing pending records aborts only that read and reopening starts fresh without losing toggle focus', async ({
  page,
}, info) => {
  const setup = await fixture(page),
    stages: unknown[] = [],
    screenshots: Awaited<ReturnType<typeof capture>>[] = [];
  let passed = false;
  setup.state.counts[A] = 2;
  try {
    await page.goto(target(), { waitUntil: 'networkidle' });
    const hold = setup.holdNext();
    await toggle(page).focus();
    await toggle(page).press('Enter');
    await hold.requested;
    await expect(panel(page)).toContainText('正在读取任务记录');
    const pending = await position(page);
    await toggle(page).press('Enter');
    await expect(toggle(page)).toHaveAttribute('aria-expanded', 'false');
    await expect(toggle(page)).toBeFocused();
    await expect.poll(() => setup.aborted.length).toBe(1);
    hold.release();
    await page.waitForTimeout(200);
    await expect(records(page)).toHaveCount(0);
    expect(setup.runs()).toHaveLength(1);
    const closed = await position(page);
    expect(closed.href).toBe(pending.href);
    expect(closed.entry).toBe(pending.entry);
    expect(closed.history_length).toBe(pending.history_length);
    expect(closed.toggle.top).toBeGreaterThanOrEqual(closed.header - 1);
    expect(closed.toggle.bottom).toBeLessThanOrEqual(page.viewportSize()!.height + 1);
    screenshots.push(await capture(page, info, 'cancelled-pending-toggle-focused.png'));
    setup.state.epochs[A] = 2;
    setup.state.phase = 'reopened_fresh';
    await toggle(page).press('Enter');
    await expect(records(page)).toHaveCount(2);
    await expect(records(page).first()).toContainText(runRows(A, 2, 2)[0].id);
    expect(setup.runs()).toHaveLength(2);
    await expect(toggle(page)).toBeFocused();
    const fresh = await position(page);
    expect(fresh.href).toBe(closed.href);
    expect(fresh.entry).toBe(closed.entry);
    screenshots.push(await capture(page, info, 'fresh-records-same-toggle.png'));
    stages.push({
      phase: 'pending_cancel_reopen',
      pending,
      closed,
      fresh,
      aborted: setup.aborted,
      runs: setup.runs(),
    });
    passed = true;
  } finally {
    await finish(page, info, setup, {
      case: 'pending-close-cancel-and-fresh-reopen',
      status: passed ? 'passed' : 'incomplete',
      browser_clock: 'Date-only-native-timers',
      stages,
      screenshots,
    });
  }
});

test('503 keeps dated old records unconfirmed while withdrawal clears only this reader and rejects late data', async ({
  page,
}, info) => {
  const setup = await fixture(page),
    stages: unknown[] = [],
    screenshots: Awaited<ReturnType<typeof capture>>[] = [];
  let passed = false;
  setup.state.counts[A] = 2;
  setup.state.failures[A] = 503;
  try {
    await page.goto(target(), { waitUntil: 'networkidle' });
    await toggle(page).click();
    const retry = panel(page).getByRole('button', { name: '重试任务记录', exact: true });
    await expect(retry).toBeVisible();
    await expect(panel(page).getByText('尚无运行记录。', { exact: true })).toHaveCount(0);
    await expect(records(page)).toHaveCount(0);
    setup.state.failures[A] = undefined;
    await retry.click();
    await expect(records(page)).toHaveCount(2);
    const oldIds = runRows(A, 1, 2).map((row) => row.id);
    const old = await records(page).allTextContents();
    setup.state.failures[A] = 503;
    setup.state.phase = '503_old_unconfirmed';
    await panel(page).getByRole('button', { name: '重新读取任务记录', exact: true }).click();
    await expect(panel(page)).toContainText('任务记录更新失败，保留上次结果；尚未确认当前状态。');
    expect(await records(page).allTextContents()).toEqual(old);
    expect(setup.runs()).toHaveLength(3);
    screenshots.push(await capture(page, info, '503-old-results-explicitly-unconfirmed.png'));
    setup.state.failures[A] = undefined;
    const late = setup.holdNext();
    setup.state.phase = 'old_success_pending';
    await retry.click();
    await late.requested;
    await toggle(page).click();
    await expect.poll(() => setup.aborted.length).toBe(1);
    setup.state.failures[A] = 403;
    setup.state.phase = 'new_reader_withdrawn';
    await toggle(page).click();
    await expect(panel(page)).toContainText('当前服务不允许此操作');
    await expect(records(page)).toHaveCount(0);
    late.release();
    await page.waitForTimeout(200);
    await expect(records(page)).toHaveCount(0);
    for (const id of oldIds) await expect(panel(page)).not.toContainText(id);
    await expect(panel(page)).toContainText('来源与日历已就绪');
    expect(setup.runs()).toHaveLength(5);
    screenshots.push(await capture(page, info, '403-clears-records-not-global-status.png'));
    stages.push({
      phase: 'independent-errors',
      initial_503_not_empty: true,
      old_ids: oldIds,
      old_records: old,
      runs: setup.runs(),
      statuses: setup.statuses(),
      aborted: setup.aborted,
    });
    passed = true;
  } finally {
    await finish(page, info, setup, {
      case: '503-retain-unconfirmed-403-clear-late',
      status: passed ? 'passed' : 'incomplete',
      browser_clock: 'Date-only-native-timers',
      stages,
      screenshots,
    });
  }
});

test('explicit cold sources wins over an old deep runtime locator and real input cancels late restoration', async ({
  page,
}, info) => {
  const setup = await fixture(page),
    stages: unknown[] = [],
    screenshots: Awaited<ReturnType<typeof capture>>[] = [],
    documents: string[] = [];
  let passed = false;
  page.on('request', (request) => {
    if (request.isNavigationRequest() && request.resourceType() === 'document')
      documents.push(request.url());
  });
  try {
    await page.goto(target(), { waitUntil: 'networkidle' });
    await page
      .getByRole('region', { name: '数据来源与版本', exact: true })
      .getByRole('button', { name: '展开来源', exact: true })
      .click();
    await toggle(page).click();
    await expect(records(page)).toHaveCount(20);
    const deepInput = await deepRead(page);
    const deep = await position(page),
      oldDocument = await documentState(page),
      cold = new URL(page.url()),
      pairs = [...cold.searchParams];
    cold.search = '';
    for (const [key, value] of pairs.toReversed()) cold.searchParams.append(key, value);
    cold.hash = 'real-sources';
    expect(cold.search).not.toBe(new URL(page.url()).search);
    expect([...cold.searchParams].toSorted()).toEqual(pairs.toSorted());
    setup.state.counts[A] = 1;
    setup.state.epochs[A] = 2;
    setup.state.phase = 'cold_explicit_sources';
    await page.goto(cold.href, { waitUntil: 'networkidle' });
    await expect(records(page)).toHaveCount(1);
    await page.waitForTimeout(5250);
    const source = await page.locator('#real-sources').evaluate((element) => {
      const rect = element.getBoundingClientRect(),
        margin = Number.parseFloat(getComputedStyle(element).scrollMarginTop) || 0,
        maximum = Math.max(0, document.documentElement.scrollHeight - innerHeight),
        desired = rect.top + scrollY - margin;
      return {
        top: rect.top,
        margin,
        y: scrollY,
        desired,
        maximum,
        expected: Math.max(0, Math.min(desired, maximum)),
        error: Math.abs(scrollY - Math.max(0, Math.min(desired, maximum))),
      };
    });
    const coldDocument = await documentState(page);
    expect(coldDocument.navigation).toBe('navigate');
    expect(coldDocument.id).not.toBe(oldDocument.id);
    expect(coldDocument.entry).not.toBe(oldDocument.entry);
    expect(documents).toHaveLength(2);
    expect(source.error).toBeLessThanOrEqual(2);
    expect(new URL(page.url()).hash).toBe('#real-sources');
    expect(setup.runs()).toHaveLength(2);
    screenshots.push(await capture(page, info, 'cold-sources-not-old-runtime.png'));
    stages.push({
      phase: 'cold_sources_priority',
      deep,
      deep_input: deepInput,
      old_document: oldDocument,
      cold_document: coldDocument,
      source,
      documents: [...documents],
    });
    const held = setup.holdNext();
    setup.state.phase = 'reload_pending_then_user_cancel';
    await page.reload({ waitUntil: 'domcontentloaded' });
    await held.requested;
    await expect.poll(() => core(page)).toBeGreaterThan(30);
    await page.mouse.move(8, page.viewportSize()!.height / 2);
    await page.mouse.wheel(0, -160);
    await page.locator('#real-bars').scrollIntoViewIfNeeded();
    await page.waitForTimeout(150);
    const chosen = await page.evaluate(() => scrollY);
    const releasedAt = await page.evaluate(() => performance.now());
    expect(releasedAt).toBeLessThan(5000);
    held.release();
    await expect(records(page)).toHaveCount(1);
    const settledAt = await page.evaluate(() => performance.now());
    expect(settledAt).toBeLessThan(5000);
    await page.waitForTimeout(5250);
    const after = await page.evaluate(() => scrollY);
    expect(Math.abs(after - chosen)).toBeLessThanOrEqual(2);
    expect(new URL(page.url()).hash).toBe('#real-sources');
    expect(documents).toHaveLength(3);
    expect(setup.runs()).toHaveLength(3);
    screenshots.push(await capture(page, info, 'late-records-do-not-pull-from-user-chart.png'));
    stages.push({
      phase: 'user_cancelled_pending_restore',
      chosen_y: chosen,
      settled_y: after,
      released_at_document_monotonic_ms: releasedAt,
      settled_at_document_monotonic_ms: settledAt,
      document: await documentState(page),
      runs: setup.runs(),
    });
    passed = true;
  } finally {
    await finish(page, info, setup, {
      case: 'cold-fragment-priority-and-user-cancel',
      status: passed ? 'passed' : 'incomplete',
      browser_clock: 'Date-only-native-performance-and-timers',
      stages,
      screenshots,
      document_requests: documents,
    });
  }
});
