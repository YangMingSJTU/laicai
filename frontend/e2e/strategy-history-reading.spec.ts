import { openAdvancedTools } from './advanced-tools';
import { createHash } from 'node:crypto';
import { readFile, readdir, writeFile } from 'node:fs/promises';
import { expect, test, type Locator, type Page, type TestInfo } from '@playwright/test';
import {
  categoryFixture,
  TEST_COLLECTION_STATUS,
  TEST_SECTION,
} from '../src/market/api.test-support';
import { publishedFixture } from '../src/market/published.test-support';
import {
  MARKET_STRATEGY_NOW,
  marketStrategyChoice,
  marketStrategyDirectory,
  marketStrategyHistory,
  marketStrategySummary,
} from '../src/market/market-strategy.test-support';
import {
  observationFixture,
  observationIdentity,
} from '../src/strategies/observation.test-support';
import { configFixture, TEMPLATE_FIXTURES } from '../src/strategies/strategy.test-support';
import { overviewFixture } from '../src/strategies/overview.test-support';
import { ALERT_COVERAGE } from '../src/platform/alerts-api';
import { testAttention } from '../src/platform/alerts.test-support';
import { monitorFixture } from '../src/platform/incident-monitor.test-support';
import { scanFixture } from './scan-fixtures';

test.skip(
  process.env.LAICAI_STRATEGY_HISTORY_READING_E2E !== '1',
  'Explicit offline strategy history opt-in required',
);
test.use({ serviceWorkers: 'block' });

// Only built asset requests reach the strict owned preview. Every API body is a
// locally fulfilled synthetic contract, never an API/DB/Worker/source result.
const ORIGIN = 'http://127.0.0.1:4174',
  DIST = new URL('../dist/', import.meta.url);
const A = 'TEST:STRATEGY_READING_A',
  B = 'TEST:STRATEGY_READING_B';
const CHECKED = MARKET_STRATEGY_NOW,
  ROOT = '/api/v1/market-strategies';
const hash = (value: Buffer | string) => createHash('sha256').update(value).digest('hex');
type ReadKind = 'overview' | 'fixed' | 'directory' | 'summary' | 'history';
type Call = {
  id: number;
  kind: ReadKind | null;
  path: string;
  query: string;
  method: string;
  phase: string;
  status: number;
  body_sha256: string;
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
function target(id = A, releaseId?: string, hashValue = '') {
  const url = new URL('/?page=market', ORIGIN);
  for (const [key, value] of Object.entries({ scope: 'fixture', instrument: id })) {
    url.searchParams.set(`market_experiment_${key}`, value);
    url.searchParams.set(`market_observation_${key}`, value);
  }
  url.searchParams.set('market_observation_kind', releaseId ? 'release' : 'fixed');
  if (releaseId) {
    url.searchParams.set('market_observation_release', releaseId);
    url.searchParams.set('market_observation_archived', 'false');
  }
  url.hash = hashValue;
  return url.href;
}
function documentAllowed(url: URL) {
  const keys = new Set([
    'page',
    'market_experiment_scope',
    'market_experiment_instrument',
    'market_observation_scope',
    'market_observation_instrument',
    'market_observation_kind',
    'market_observation_release',
    'market_observation_archived',
  ]);
  const id = url.searchParams.get('market_experiment_instrument');
  const kind = url.searchParams.get('market_observation_kind');
  const observationKeys = [...url.searchParams.keys()].filter((key) =>
    key.startsWith('market_observation_'),
  );
  const observationAllowed =
    observationKeys.length === 0 ||
    (url.searchParams.get('market_observation_scope') === 'fixture' &&
      url.searchParams.get('market_observation_instrument') === id &&
      (kind === 'fixed'
        ? observationKeys.length === 3
        : kind === 'release' &&
          id !== null &&
          [A, B].includes(id) &&
          observationKeys.length === 5 &&
          ['true', 'false'].includes(url.searchParams.get('market_observation_archived') ?? '') &&
          releases(id!).some(
            (value) => value.release.id === url.searchParams.get('market_observation_release'),
          )));
  return (
    url.pathname === '/' &&
    [...url.searchParams.keys()].every(
      (key) => keys.has(key) && url.searchParams.getAll(key).length === 1,
    ) &&
    url.searchParams.get('page') === 'market' &&
    url.searchParams.get('market_experiment_scope') === 'fixture' &&
    [A, B].includes(id ?? '') &&
    observationAllowed
  );
}
function releases(id: string) {
  return Array.from({ length: 24 }, (_, index) => {
    const summary = marketStrategySummary(
      `12000000-0000-4000-8000-${String(index + 1 + (id === B ? 100 : 0)).padStart(12, '0')}`,
      id,
    );
    const algorithm = index === 0 ? 'price-momentum' : 'dual-ma';
    summary.release.config = {
      ...configFixture(algorithm),
      instrument_ids: [id],
      name: index === 0 ? '动量阅读 · 原冻结发布' : `双均线阅读 ${index + 1}`,
    };
    const row = summary.runtime.latest_observation!;
    Object.assign(row, observationIdentity(summary.release));
    row.metrics = observationFixture(summary.release).metrics;
    row.inputs.sample_count = summary.release.config.minimum_history;
    row.explanation = '合成固定观察依据；不是预测、账户收益或交易许可。';
    Object.assign(summary.runtime, observationIdentity(summary.release));
    if (index === 23) {
      summary.release.archived = summary.release.lifecycle.archived = true;
      summary.include_archived = true;
    }
    return summary;
  }).reverse();
}

async function fixture(page: Page, options: { quoteOnly?: boolean; emulated?: boolean } = {}) {
  const startedAt = new Date().toISOString();
  const markets = [A, B].map((id, index) => {
    const value = publishedFixture(id, String(index + 1).repeat(64));
    value.instrument.capabilities.profile = {
      status: 'disabled',
      reason_code: 'FIXTURE_ONLY',
      reason: '离线阅读不请求基金资料。',
    };
    value.instrument.capabilities.research = {
      status: options.quoteOnly ? 'disabled' : 'available',
      reason_code: 'FIXTURE_ONLY',
      reason: '仅合成观察合同，不授真实许可。',
    };
    value.observations.forEach((row, offset) => {
      row.id = hash(`${id}:fixed:${offset}`);
    });
    value.context.strategy_result_id = value.observations[0].id;
    value.overview.strategy = value.observations[0];
    value.overview.view_context = value.context;
    return value;
  });
  const models = new Map([A, B].map((id) => [id, releases(id)]));
  const chosen = models.get(A)!.at(-1)!;
  const history = new Map(
    [A, B].map((id) => {
      const model = models.get(id)!.at(-1)!;
      const rows = Array.from({ length: 23 }, (_, index) => {
        const row = structuredClone(model.runtime.latest_observation!);
        if (index) {
          const day = new Date(`${row.decision_date}T00:00:00Z`);
          day.setUTCDate(day.getUTCDate() - index);
          row.decision_date = day.toISOString().slice(0, 10);
          row.id = hash(`${id}:registered:${index}`);
          row.inputs.cutoff = `${row.decision_date}T07:00:00Z`;
          row.generated_at = `${row.decision_date}T10:31:00Z`;
          row.recorded_at = `${row.decision_date}T10:31:01Z`;
          day.setUTCDate(day.getUTCDate() + 1);
          row.valid_until = `${day.toISOString().slice(0, 10)}T07:00:00Z`;
        }
        return row;
      });
      return [id, rows];
    }),
  );
  const state = {
    phase: 'initial',
    checked: CHECKED,
    fixedCount: 24,
    fixedContext: 1,
    directoryCount: 24,
    historyCount: 23,
    quoteOnly: options.quoteOnly === true,
    failure: null as { kind: ReadKind; cursor: boolean; status: 403 | 409 | 503 } | null,
  };
  const calls: Call[] = [],
    rejected: string[] = [],
    errors: string[] = [],
    aborted: { path: string; query: string }[] = [];
  const received: {
    path: string;
    query: string;
    status: number;
    headers: Record<string, string>;
    body_sha256: string | null;
    body_capture: 'pending' | 'hashed' | 'not_requested_non_success' | 'read_failed';
    body_unavailable: boolean;
    received_at: string;
  }[] = [];
  const assets = new Map<string, string>([
    ['/', hash(await readFile(new URL('index.html', DIST)))],
  ]);
  for (const name of await readdir(new URL('assets/', DIST))) {
    expect(name).toMatch(/^[A-Za-z0-9_-][A-Za-z0-9._-]*$/);
    assets.set(`/assets/${name}`, hash(await readFile(new URL(`assets/${name}`, DIST))));
  }
  const downloads: { path: string; sha256: string; size: number }[] = [],
    pending: Promise<void>[] = [];
  const holds: {
    kind: ReadKind;
    cursor: boolean;
    taken: boolean;
    ready: () => void;
    wait: Promise<void>;
    release: () => void;
  }[] = [];
  const holdNext = (kind: ReadKind, cursor = false) => {
    let ready!: () => void, release!: () => void;
    const requested = new Promise<void>((resolve) => {
      ready = resolve;
    });
    const wait = new Promise<void>((resolve) => {
      release = resolve;
    });
    holds.push({ kind, cursor, taken: false, ready, wait, release });
    return { requested, release };
  };
  page.on('pageerror', () => errors.push('pageerror'));
  page.on('requestfailed', (request) => {
    const url = new URL(request.url());
    if (
      url.origin === ORIGIN &&
      (url.pathname.startsWith(ROOT) || url.pathname.endsWith('/observations'))
    )
      aborted.push({ path: decodeURIComponent(url.pathname), query: url.search });
  });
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
            errors.push(`asset_hash:${url.pathname}`);
          }
        })(),
      );
    else if (url.pathname.startsWith('/api/')) {
      const value = {
        path: decodeURIComponent(url.pathname),
        query: url.search,
        status: response.status(),
        headers: response.headers(),
        body_sha256: null as string | null,
        body_capture: 'pending' as
          | 'pending'
          | 'hashed'
          | 'not_requested_non_success'
          | 'read_failed',
        body_unavailable: false,
        received_at: new Date().toISOString(),
      };
      received.push(value);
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
            value.body_unavailable = true;
            errors.push(`api_body_hash:${url.pathname}`);
          }
        })(),
      );
    }
  });
  if (options.emulated) await page.clock.install({ time: new Date(CHECKED) });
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
    if (sessionStorage.getItem('laicai.strategy-history.fixture') !== '1') {
      sessionStorage.clear();
      localStorage.clear();
      sessionStorage.setItem('laicai.strategy-history.fixture', '1');
      sessionStorage.setItem('laicai.mode', '"real"');
    }
    Object.defineProperty(window, '__strategyReadingDocument', { value: crypto.randomUUID() });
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
      kind: ReadKind | null = null,
      status = 200;
    const market = markets.find((item) =>
      path.startsWith(`/api/v1/instruments/${item.instrument.id}/`),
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
        expires_at: new Date(Date.parse(state.checked) + 60_000).toISOString(),
      };
    else if (path === '/api/v1/research/collection-status' && exact(url, {}))
      body = TEST_COLLECTION_STATUS;
    else if (
      market &&
      path === `/api/v1/instruments/${market.instrument.id}/overview` &&
      exact(url, {})
    ) {
      body = market.overview;
      kind = 'overview';
    } else if (
      market &&
      path === `/api/v1/instruments/${market.instrument.id}/bars` &&
      ['1m', '3m', '6m', '1y'].some((interval) =>
        exact(url, { view_context: market.context.id, interval }),
      )
    )
      body = market.barResponse;
    else if (market && path === `/api/v1/instruments/${market.instrument.id}/observations`) {
      const cursor = url.searchParams.get('cursor');
      const limit = url.searchParams.get('limit');
      if (
        !['3', '20'].includes(limit ?? '') ||
        !exact(url, {
          view_context: market.context.id,
          limit: limit!,
          ...(cursor ? { cursor } : {}),
        })
      )
        return reject();
      const offset =
        cursor === null
          ? 0
          : cursor === 'fixed-after-3'
            ? 3
            : cursor === 'fixed-after-23'
              ? 23
              : -1;
      if (offset < 0 || (offset > 0 && limit !== '20')) return reject();
      kind = 'fixed';
      body = {
        instrument_id: market.instrument.id,
        data_mode: 'fixture',
        items: market.observations.slice(
          offset,
          Math.min(state.fixedCount, offset + Number(limit)),
        ),
        next_cursor:
          offset + Number(limit) >= state.fixedCount
            ? null
            : `fixed-after-${offset + Number(limit)}`,
        as_of: market.context.quote_cutoff,
        view_context: market.context,
      };
    } else if (
      market &&
      path === `/api/v1/instruments/${market.instrument.id}/distributions` &&
      exact(url, { limit: '20' })
    )
      body = { ...TEST_SECTION, instrument_id: market.instrument.id };
    else if (path === '/api/v1/market-experiments') {
      const id = url.searchParams.get('instrument_id');
      if (
        ![A, B].includes(id ?? '') ||
        !exact(url, {
          instrument_id: id!,
          scope: 'fixture',
          include_archived: 'false',
          limit: '20',
        })
      )
        return reject();
      body = {
        contract: 'market-experiment-directory/v1',
        scope: 'fixture',
        instrument_id: id,
        include_archived: false,
        checked_at: CHECKED,
        simulation_enabled: false,
        context: hash(`empty-experiments:${id}`),
        total_count: 0,
        items: [],
        next_cursor: null,
      };
    } else if (path === ROOT || path.startsWith(ROOT + '/')) {
      const id = url.searchParams.get('instrument_id'),
        archived = url.searchParams.get('include_archived');
      if (![A, B].includes(id ?? '') || !['true', 'false'].includes(archived ?? ''))
        return reject();
      const all = models.get(id!)!,
        selected = all.at(-1)!;
      const cursor = url.searchParams.get('cursor');
      const shared = { instrument_id: id!, scope: 'fixture', include_archived: archived! };
      if (path === ROOT) {
        kind = 'directory';
        if (
          !exact(url, {
            ...shared,
            limit: '20',
            ...(cursor ? { context: hash(`directory:${id}:${archived}`), cursor } : {}),
          }) ||
          (cursor !== null && cursor !== 'directory-after-20')
        )
          return reject();
        const members = all
          .filter((value) => archived === 'true' || !value.release.archived)
          .slice(0, state.directoryCount)
          .map(marketStrategyChoice);
        body = {
          ...marketStrategyDirectory(cursor ? members.slice(20) : members.slice(0, 20), selected),
          include_archived: archived === 'true',
          context: hash(`directory:${id}:${archived}`),
          total_count: members.length,
          next_cursor: cursor || members.length <= 20 ? null : 'directory-after-20',
        };
      } else {
        const match = /^\/api\/v1\/market-strategies\/([^/]+)(\/observations)?$/.exec(path),
          summary = all.find((value) => value.release.id === match?.[1]);
        if (!summary) return reject();
        if (match?.[2]) {
          kind = 'history';
          if (
            !exact(url, {
              ...shared,
              limit: '20',
              ...(cursor ? { context: hash(`history:${id}:${summary.release.id}`), cursor } : {}),
            }) ||
            (cursor !== null && cursor !== 'history-after-20')
          )
            return reject();
          const rows = history.get(id!)!.slice(0, state.historyCount);
          body = {
            ...marketStrategyHistory(summary, cursor ? rows.slice(20) : rows.slice(0, 20)),
            include_archived: archived === 'true',
            context: hash(`history:${id}:${summary.release.id}`),
            total_count: rows.length,
            next_cursor: cursor || rows.length <= 20 ? null : 'history-after-20',
          };
        } else {
          kind = 'summary';
          if (!exact(url, shared)) return reject();
          body = {
            ...summary,
            include_archived: archived === 'true',
            instrument_research_enabled: !state.quoteOnly,
          };
        }
      }
    } else return reject();
    if (
      kind &&
      state.failure?.kind === kind &&
      state.failure.cursor === url.searchParams.has('cursor')
    ) {
      status = state.failure.status;
      body = {
        detail: {
          code:
            status === 403
              ? 'STRATEGY_READING_FORBIDDEN'
              : status === 409
                ? 'VIEW_CONTEXT_MISMATCH'
                : 'STRATEGY_READING_UNAVAILABLE',
        },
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
      body_sha256: hash(json),
    });
    const hold = kind
      ? holds.find(
          (item) =>
            !item.taken && item.kind === kind && item.cursor === url.searchParams.has('cursor'),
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
    markets,
    models,
    chosen,
    calls,
    received,
    rejected,
    errors,
    aborted,
    assets,
    downloads,
    pending,
    holdNext,
    release: () => holds.forEach((hold) => hold.release()),
    read: (kind: ReadKind, id = A) =>
      calls.filter(
        (call) =>
          call.kind === kind &&
          (kind === 'fixed' || kind === 'overview'
            ? call.path.includes(`/instruments/${id}/`)
            : new URLSearchParams(call.query).get('instrument_id') === id),
      ),
  };
}
type Fixture = Awaited<ReturnType<typeof fixture>>;
const fixed = (page: Page) => page.getByRole('region', { name: '策略观察记录', exact: true });
const fixedRows = (page: Page) => fixed(page).locator('.published-observations > li');
const registered = (page: Page) =>
  page.getByRole('region', { name: '所选策略观察记录', exact: true });
const registeredRows = (page: Page) => registered(page).locator('.msc-records > li');
const card = (page: Page) =>
  page.getByRole('complementary', { name: '所选注册策略观察', exact: true });
const picker = (page: Page) => page.getByRole('combobox', { name: '选择市场策略', exact: true });
const append = (page: Page, kind: 'fixed' | 'directory' | 'history' | 'preview') =>
  page.locator(`button[data-market-strategy-append="${kind}"]`);
const directoryToggle = (page: Page) => page.getByRole('button', { name: /^(展开|收起)策略目录$/ });

async function openDirectory(page: Page) {
  if ((await directoryToggle(page).getAttribute('aria-expanded')) === 'false')
    await directoryToggle(page).click();
  const id = await directoryToggle(page).getAttribute('aria-controls');
  expect(id).toBeTruthy();
  expect(await page.locator('.msc-directory').getAttribute('id')).toBe(id);
  await expect(page.getByText('已载入 20 / 23 个注册发布', { exact: true })).toBeVisible();
}

async function visibleControl(page: Page, control: Locator) {
  const rect = await control.boundingBox();
  const header = await page.locator('.site-header').boundingBox();
  expect(rect).not.toBeNull();
  expect(header).not.toBeNull();
  expect(rect!.y).toBeGreaterThanOrEqual(header!.y + header!.height - 1);
  expect(rect!.y + rect!.height).toBeLessThanOrEqual(page.viewportSize()!.height + 1);
  return rect;
}

async function keyboardAppend(control: Locator) {
  await control.scrollIntoViewIfNeeded();
  await control.focus();
  await control.press('Enter');
}

async function geometry(page: Page) {
  return page.locator('#real-observations').evaluate((section) => {
    const box = section.getBoundingClientRect();
    const heading = section.querySelector('h2[data-market-strategy-reading-start]')!;
    const title = heading.getBoundingClientRect();
    const header = document.querySelector('.site-header')!.getBoundingClientRect();
    const margin = Number.parseFloat(getComputedStyle(heading).scrollMarginTop) || 0;
    const maximum = Math.max(0, document.documentElement.scrollHeight - innerHeight);
    const requested = title.top + scrollY - Math.max(header.bottom, margin);
    return {
      y: scrollY,
      section: { top: box.top, bottom: box.bottom, height: box.height },
      header_bottom: header.bottom,
      offset: header.bottom - box.top,
      h2: { top: title.top, margin, expected_y: Math.max(0, Math.min(requested, maximum)) },
    };
  });
}

async function trueRead(page: Page, row: Locator) {
  await expect(page.locator('.published-market .price-chart canvas').first()).toBeVisible();
  const before = await page.evaluate(() => {
    const data = { events: [] as { trusted: boolean; delta: number; at: number }[] };
    Object.defineProperty(window, '__strategyReadWheel', { configurable: true, value: data });
    addEventListener(
      'wheel',
      (event) =>
        data.events.push({ trusted: event.isTrusted, delta: event.deltaY, at: performance.now() }),
      { once: true, capture: true, passive: true },
    );
    return { y: scrollY, delta: scrollY > 0 ? -1 : 1 };
  });
  await page.mouse.move(8, page.viewportSize()!.height / 2);
  await page.mouse.wheel(0, before.delta);
  await expect
    .poll(() =>
      page.evaluate(
        () =>
          (window as Window & { __strategyReadWheel?: { events: unknown[] } }).__strategyReadWheel
            ?.events.length,
      ),
    )
    .toBe(1);
  await expect
    .poll(() => page.evaluate((y) => Math.abs(scrollY - y), before.y))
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
  const input = await page.evaluate(
    () =>
      (
        window as Window & {
          __strategyReadWheel?: { events: { trusted: boolean; delta: number; at: number }[] };
        }
      ).__strategyReadWheel,
  );
  expect(input?.events[0]).toMatchObject({ trusted: true, delta: before.delta });
  await row.evaluate((element) => {
    const header = document.querySelector('.site-header')!.getBoundingClientRect().bottom;
    window.scrollTo({
      top: scrollY + element.getBoundingClientRect().top + 32 - header,
      behavior: 'instant',
    });
  });
  await expect
    .poll(() =>
      page.evaluate((id) => {
        const value = JSON.parse(
          sessionStorage.getItem('laicai.market-reading-positions.v1') ?? 'null',
        )?.items?.[`fixture:${id}`];
        const section = document.querySelector('#real-observations')!.getBoundingClientRect();
        const line = document.querySelector('.site-header')!.getBoundingClientRect().bottom;
        return (
          value?.sectionId === 'real-observations' &&
          Math.abs(value.offset - (line - section.top)) <= 2
        );
      }, A),
    )
    .toBe(true);
  return {
    input,
    document: await documentState(page),
    geometry: await geometry(page),
    locator: await page.evaluate(
      (id) =>
        JSON.parse(sessionStorage.getItem('laicai.market-reading-positions.v1') ?? 'null')?.items?.[
          `fixture:${id}`
        ],
      A,
    ),
  };
}

type Evidence = { stages: unknown[]; screenshots: Awaited<ReturnType<typeof capture>>[] };
async function scenario(
  page: Page,
  info: TestInfo,
  name: string,
  body: (setup: Fixture, evidence: Evidence) => Promise<void>,
  options: Parameters<typeof fixture>[1] = {},
) {
  const setup = await fixture(page, options),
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
      browser_clock: options.emulated
        ? 'synthetic-Playwright-Clock-Activity-only'
        : 'Date-Proxy-only-native-performance-navigation-timers',
    });
  }
}
async function documentState(page: Page) {
  return page.evaluate(() => ({
    id: (window as Window & { __strategyReadingDocument?: string }).__strategyReadingDocument,
    href: location.href,
    length: history.length,
    entry: history.state?.laicaiEntryId,
    scroll_key: history.state?.laicaiEntryScrollKey,
    y: scrollY,
    navigation: (
      performance.getEntriesByType('navigation')[0] as PerformanceNavigationTiming | undefined
    )?.type,
  }));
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
async function choose(page: Page, id: string) {
  const catalog = page.getByRole('region', { name: '品种目录与自选', exact: true });
  const open = catalog.getByRole('button', { name: '展开品种与自选', exact: true });
  if (await open.isVisible()) await open.click();
  await catalog.getByRole('button', { name: `查看 工程验收 ETF ${id} ${id}`, exact: true }).click();
  await expect(
    page.locator(`.published-market[data-market-reading-instrument="${id}"]`),
  ).toBeVisible();
}
async function finish(page: Page, info: TestInfo, setup: Fixture, value: Record<string, unknown>) {
  setup.release();
  await Promise.all(setup.pending);
  const proof = {
    contract: 'strategy-history-reading-offline/v1',
    fixture: 'locally-fulfilled-synthetic-DTOs-not-API-Worker-or-source',
    project: info.project.name,
    viewport: page.viewportSize(),
    engineering305_not_real320: info.project.name === 'engineering-305',
    started_at: setup.startedAt,
    finished_at: new Date().toISOString(),
    browser_version: page.context().browser()?.version(),
    browser_clock:
      'Date-Proxy-only-native-performance-navigation-timers-unless-explicit-Activity-clock',
    ...value,
    seal_runner_status: info.status,
    seal_runner_error_count: info.errors.length,
    status:
      value.status === 'passed' &&
      info.status === 'passed' &&
      info.errors.length === 0 &&
      !setup.rejected.length &&
      !setup.errors.length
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
  const path = info.outputPath('strategy-history-reading-proof.json');
  await writeFile(path, JSON.stringify(proof, null, 2) + '\n', { flag: 'wx' });
  await info.attach('strategy-history-reading-proof', { path, contentType: 'application/json' });
  expect(setup.rejected).toEqual([]);
  expect(setup.errors).toEqual([]);
  expect(setup.calls.every((call) => call.method === 'GET')).toBe(true);
}

test('fixed fresh reader keeps first3 and next20 but never revives old pages after instrument return or reload', async ({
  page,
}, info) => {
  const setup = await fixture(page),
    stages: unknown[] = [],
    screenshots: Awaited<ReturnType<typeof capture>>[] = [];
  let passed = false;
  try {
    await page.goto(target(), { waitUntil: 'networkidle' });
    await expect(fixedRows(page)).toHaveCount(3);
    expect(setup.read('fixed').map((call) => new URLSearchParams(call.query).get('limit'))).toEqual(
      ['3'],
    );
    await fixed(page).getByRole('button', { name: '再加载 20 条观察', exact: true }).click();
    await expect(fixedRows(page)).toHaveCount(23);
    expect(
      setup
        .read('fixed')
        .map((call) => [
          new URLSearchParams(call.query).get('limit'),
          new URLSearchParams(call.query).get('cursor'),
        ]),
    ).toEqual([
      ['3', null],
      ['20', 'fixed-after-3'],
    ]);
    stages.push({
      stage: 'appended',
      document: await documentState(page),
      loaded: await fixedRows(page).count(),
    });
    await fixed(page).scrollIntoViewIfNeeded();
    screenshots.push(await capture(page, info, 'fixed-23-before-return.png'));
    await choose(page, B);
    await expect(fixedRows(page)).toHaveCount(3);
    const beforeReturn = setup.read('fixed').length;
    await choose(page, A);
    await expect(fixedRows(page)).toHaveCount(3);
    expect(
      setup
        .read('fixed')
        .slice(beforeReturn)
        .map((call) => new URLSearchParams(call.query).get('cursor')),
    ).toEqual([null]);
    const beforeReload = await documentState(page),
      beforeReads = setup.read('fixed').length;
    await page.reload({ waitUntil: 'load' });
    await expect(fixedRows(page)).toHaveCount(3);
    const after = await documentState(page);
    expect(after.id).not.toBe(beforeReload.id);
    expect(after.navigation).toBe('reload');
    expect(
      setup
        .read('fixed')
        .slice(beforeReads)
        .map((call) => [
          new URLSearchParams(call.query).get('limit'),
          new URLSearchParams(call.query).get('cursor'),
        ]),
    ).toEqual([['3', null]]);
    stages.push({
      stage: 'fresh-return-and-document-reload',
      before: beforeReload,
      after,
      loaded: 3,
    });
    await fixed(page).scrollIntoViewIfNeeded();
    screenshots.push(await capture(page, info, 'fixed-fresh3-after-reload.png'));
    passed = true;
  } finally {
    await finish(page, info, setup, {
      status: passed ? 'passed' : 'incomplete',
      stages,
      screenshots,
    });
  }
});

test('fixed keyboard retries the exact cursor through503 and completion then current403 withdraws all old rows', async ({
  page,
}, info) => {
  await scenario(
    page,
    info,
    'fixed-retry-completion-current-withdrawal',
    async (setup, evidence) => {
      await page.goto(target(), { waitUntil: 'networkidle' });
      await expect(fixedRows(page)).toHaveCount(3);
      const control = append(page, 'fixed'),
        original = await control.elementHandle();
      setup.state.failure = { kind: 'fixed', cursor: true, status: 503 };
      await keyboardAppend(control);
      await expect(control).toHaveText('重试此区块');
      await expect(fixedRows(page)).toHaveCount(3);
      await expect(control).toBeFocused();
      const failed = setup.read('fixed').at(-1)!;
      setup.state.failure = null;
      await control.press('Enter');
      await expect(fixedRows(page)).toHaveCount(23);
      expect(setup.read('fixed').at(-1)!.query).toBe(failed.query);
      await expect(control).toBeFocused();
      await control.press('Enter');
      await expect(fixedRows(page)).toHaveCount(24);
      await expect(control).toHaveText('已读完本批观察');
      await expect(control).toHaveAttribute('aria-disabled', 'true');
      await expect(control).toHaveAttribute('tabindex', '-1');
      expect(
        await original!.evaluate(
          (element) => element.isConnected && element === document.activeElement,
        ),
      ).toBe(true);
      await visibleControl(page, control);
      const count = setup.read('fixed').length;
      await control.press('Enter');
      expect(setup.read('fixed')).toHaveLength(count);
      evidence.screenshots.push(await capture(page, info, 'fixed-stable-completed-control.png'));
      setup.state.failure = { kind: 'fixed', cursor: false, status: 403 };
      await fixed(page).getByRole('button', { name: '重读观察记录', exact: true }).click();
      await expect(fixedRows(page)).toHaveCount(0);
      await expect(fixed(page).getByRole('alert')).toContainText('已撤下原观察记录');
      expect(
        await page.getByRole('complementary', { name: '当前策略观察', exact: true }).textContent(),
      ).toContain('MA5');
      setup.state.failure = { kind: 'fixed', cursor: false, status: 503 };
      await fixed(page).getByRole('button', { name: '重试此区块', exact: true }).click();
      await expect(fixed(page).getByRole('alert')).toBeVisible();
      await expect(fixedRows(page)).toHaveCount(0);
      evidence.stages.push({
        failed_cursor: failed.query,
        retry_same_cursor: true,
        loaded_terminal: 24,
        current403_then503_retained_rows: 0,
        quote_gets: setup.read('overview').length,
      });
      evidence.screenshots.push(
        await capture(page, info, 'fixed-withdrawal-not-empty-success.png'),
      );
    },
  );
});

test('fixed aborted old403 cannot withdraw the new reader and409 never continues the old context', async ({
  page,
}, info) => {
  await scenario(page, info, 'fixed-abort-late403-and-context409', async (setup, evidence) => {
    await page.goto(target(), { waitUntil: 'networkidle' });
    await expect(fixedRows(page)).toHaveCount(3);
    setup.state.failure = { kind: 'fixed', cursor: true, status: 403 };
    const hold = setup.holdNext('fixed', true);
    await keyboardAppend(append(page, 'fixed'));
    await hold.requested;
    await choose(page, B);
    await expect(fixedRows(page)).toHaveCount(3);
    await expect
      .poll(
        () =>
          setup.aborted.filter((item) => item.path.includes(`/instruments/${A}/observations`))
            .length,
      )
      .toBe(1);
    setup.state.failure = null;
    await choose(page, A);
    await expect(fixedRows(page)).toHaveCount(3);
    hold.release();
    await expect(fixed(page).getByRole('alert')).toHaveCount(0);
    const before = setup.read('fixed').length;
    setup.state.failure = { kind: 'fixed', cursor: true, status: 409 };
    await keyboardAppend(append(page, 'fixed'));
    await expect(fixed(page)).toContainText('固定读取上下文已变化');
    await expect(fixedRows(page)).toHaveCount(3);
    await expect(append(page, 'fixed')).toHaveText('本批观察不可继续');
    await expect(append(page, 'fixed')).toHaveAttribute('aria-disabled', 'true');
    await append(page, 'fixed').press('Enter');
    expect(setup.read('fixed')).toHaveLength(before + 1);
    evidence.screenshots.push(
      await capture(page, info, 'fixed409-preserves-only-admitted-prefix.png'),
    );
    setup.state.failure = null;
    const market = setup.markets[0];
    market.context.id = `opaque:${A}:refreshed-after409`;
    market.overview.view_context = market.context;
    market.barResponse.view_context = market.context;
    const priorReads = setup.read('fixed').length,
      overviews = setup.read('overview').length;
    await fixed(page).getByRole('button', { name: '重试此区块', exact: true }).click();
    await expect(fixedRows(page)).toHaveCount(3);
    await expect.poll(() => setup.read('overview').length).toBe(overviews + 1);
    await expect.poll(() => setup.read('fixed').length).toBe(priorReads + 1);
    expect(new URLSearchParams(setup.read('fixed').at(-1)!.query).get('view_context')).toBe(
      market.context.id,
    );
    expect(new URLSearchParams(setup.read('fixed').at(-1)!.query).get('cursor')).toBeNull();
    evidence.stages.push({
      old_aborted403: true,
      fixed409_manual_overview_then_fresh3: true,
      new_context: market.context,
    });
    evidence.screenshots.push(await capture(page, info, 'fixed-fresh-context-after409.png'));
  });
});

test('registered directory keeps first20 intent and stable same-cursor retry while archive and close own their reads', async ({
  page,
}, info) => {
  await scenario(
    page,
    info,
    'registered-directory-intent-cursor-archive-close',
    async (setup, evidence) => {
      await page.goto(target(), { waitUntil: 'networkidle' });
      await expect(fixedRows(page)).toHaveCount(3);
      expect(setup.read('directory')).toHaveLength(0);
      await openDirectory(page);
      const control = append(page, 'directory'),
        original = await control.elementHandle();
      setup.state.failure = { kind: 'directory', cursor: true, status: 503 };
      await keyboardAppend(control);
      await expect(control).toHaveText('重试本批策略下一页');
      await expect(control).toBeFocused();
      const failed = setup.read('directory').at(-1)!;
      setup.state.failure = null;
      await control.press('Enter');
      await expect(page.getByText('已载入 23 / 23 个注册发布', { exact: true })).toBeVisible();
      expect(setup.read('directory').at(-1)!.query).toBe(failed.query);
      await expect(control).toHaveText('已读完本批策略');
      expect(
        await original!.evaluate(
          (element) => element === document.activeElement && element.isConnected,
        ),
      ).toBe(true);
      evidence.screenshots.push(
        await capture(page, info, 'directory-stable-completed-control.png'),
      );
      const fixedReads = setup.read('fixed').length;
      await page.getByRole('checkbox', { name: '包含已归档策略', exact: true }).check();
      await expect(page.getByText('已载入 20 / 24 个注册发布', { exact: true })).toBeVisible();
      const archiveRead = setup.read('directory').at(-1)!;
      expect(new URLSearchParams(archiveRead.query).get('cursor')).toBeNull();
      expect(new URLSearchParams(archiveRead.query).get('include_archived')).toBe('true');
      const hold = setup.holdNext('directory', true);
      await keyboardAppend(append(page, 'directory'));
      await hold.requested;
      await directoryToggle(page).click();
      await expect.poll(() => setup.aborted.filter((item) => item.path === ROOT).length).toBe(1);
      const afterClose = setup.read('directory').length;
      hold.release();
      await directoryToggle(page).click();
      await expect(page.getByText('已载入 20 / 24 个注册发布', { exact: true })).toBeVisible();
      await expect.poll(() => setup.read('directory').length).toBe(afterClose + 1);
      const reopenedRead = setup.read('directory').at(-1)!;
      expect(Object.fromEntries(new URLSearchParams(reopenedRead.query))).toEqual({
        instrument_id: A,
        scope: 'fixture',
        include_archived: 'true',
        limit: '20',
      });
      expect(setup.read('fixed')).toHaveLength(fixedReads);
      await choose(page, B);
      await expect(directoryToggle(page)).toHaveAttribute('aria-expanded', 'false');
      const beforeReturn = setup.read('directory').length;
      await choose(page, A);
      await expect(directoryToggle(page)).toHaveAttribute('aria-expanded', 'true');
      await expect(page.getByText('已载入 20 / 23 个注册发布', { exact: true })).toBeVisible();
      expect(
        setup
          .read('directory')
          .slice(beforeReturn)
          .map((call) => new URLSearchParams(call.query).get('cursor')),
      ).toEqual([null]);
      evidence.stages.push({
        archive_first20: archiveRead,
        reopened_first20: reopenedRead,
        close_cancel_exact_only: true,
        fresh_return_first20: true,
        no_fixed_replay: true,
      });
      evidence.screenshots.push(
        await capture(page, info, 'directory-fresh-return-not-saved-pages.png'),
      );
    },
  );
});

test('registered preview and immutable row evidence restore without reviving old pages and409 gets a fresh first20', async ({
  page,
}, info) => {
  await scenario(
    page,
    info,
    'registered-preview-row-reference-first20',
    async (setup, evidence) => {
      await page.goto(target(A, setup.chosen.release.id), { waitUntil: 'networkidle' });
      await expect(card(page)).toContainText('动量阅读 · 原冻结发布');
      await expect(registeredRows(page)).toHaveCount(3);
      expect(
        setup.read('history').map((call) => new URLSearchParams(call.query).get('limit')),
      ).toEqual(['20']);
      const preview = append(page, 'preview'),
        original = await preview.elementHandle();
      await keyboardAppend(preview);
      await expect(registeredRows(page)).toHaveCount(20);
      await expect(preview).toBeFocused();
      expect(await original!.evaluate((element) => element === document.activeElement)).toBe(true);
      const first = registeredRows(page).first();
      await first.locator('summary').click();
      await expect(first.locator('details')).toHaveAttribute('open', '');
      const sourceRow = setup.chosen.runtime.latest_observation!;
      const immutableId = sourceRow.id;
      const assertEvidence = async (row: Locator) => {
        await expect
          .poll(() =>
            page.evaluate(
              ({ id, observationId }) =>
                JSON.parse(sessionStorage.getItem('laicai.market-disclosures.v1') ?? 'null')
                  ?.items?.[`fixture:${id}`]?.[`strategy.observation:${observationId}`],
              { id: A, observationId: immutableId },
            ),
          )
          .toBe(true);
        await expect(row.locator('.msc-record-heading > strong')).toHaveText(
          sourceRow.decision_date,
        );
        for (const [label, value] of [
          ['发布 / 策略版本', `${sourceRow.release_id} · ${sourceRow.strategy_version_id}`],
          ['输入 / 计算指纹', `${sourceRow.inputs.input_hash} · ${sourceRow.contract_hash}`],
          [
            '来源快照 / 原始观察',
            `${sourceRow.inputs.snapshot_id} · ${sourceRow.inputs.source_observation_id}`,
          ],
        ]) {
          await expect(
            row
              .locator('.msc-evidence > div')
              .filter({ has: page.getByText(label, { exact: true }) })
              .locator('dd'),
          ).toHaveText(value);
        }
      };
      await assertEvidence(first);
      setup.state.failure = { kind: 'history', cursor: true, status: 409 };
      await keyboardAppend(append(page, 'history'));
      await expect(registered(page)).toContainText('历史上下文已变化');
      await expect(registeredRows(page)).toHaveCount(20);
      await expect(append(page, 'history')).toHaveAttribute('aria-disabled', 'true');
      setup.state.failure = null;
      const beforeRefresh = setup.read('history').length;
      await registered(page)
        .getByRole('button', { name: '重新读取本版本历史', exact: true })
        .click();
      await expect.poll(() => setup.read('history').length).toBe(beforeRefresh + 1);
      expect(new URLSearchParams(setup.read('history').at(-1)!.query).get('cursor')).toBeNull();
      await expect(registeredRows(page)).toHaveCount(20);
      const control = append(page, 'history');
      setup.state.failure = { kind: 'history', cursor: true, status: 503 };
      await keyboardAppend(control);
      await expect(control).toHaveText('重试本批所选观察下一页');
      const failed = setup.read('history').at(-1)!;
      await expect(control).toBeFocused();
      setup.state.failure = null;
      await control.press('Enter');
      await expect(registeredRows(page)).toHaveCount(23);
      expect(setup.read('history').at(-1)!.query).toBe(failed.query);
      await expect(control).toHaveText('已读完本批所选观察');
      await expect(control).toBeFocused();
      evidence.screenshots.push(
        await capture(page, info, 'registered-same-cursor-terminal-focus.png'),
      );
      await choose(page, B);
      await expect(fixedRows(page)).toHaveCount(3);
      const beforeReturn = setup.read('history').length;
      await choose(page, A);
      await expect(picker(page)).toHaveValue(setup.chosen.release.id);
      await expect(registeredRows(page)).toHaveCount(20);
      await expect(append(page, 'preview')).toHaveAttribute('aria-expanded', 'true');
      await expect(registeredRows(page).first().locator('details')).toHaveAttribute('open', '');
      await assertEvidence(registeredRows(page).first());
      expect(
        setup
          .read('history')
          .slice(beforeReturn)
          .map((call) => new URLSearchParams(call.query).get('cursor')),
      ).toEqual([null]);
      const beforeDoc = await documentState(page),
        beforeReload = setup.read('history').length;
      await page.reload({ waitUntil: 'load' });
      await expect(registeredRows(page)).toHaveCount(20);
      await expect(registeredRows(page).first().locator('details')).toHaveAttribute('open', '');
      await assertEvidence(registeredRows(page).first());
      const afterDoc = await documentState(page);
      expect(afterDoc.id).not.toBe(beforeDoc.id);
      expect(afterDoc.navigation).toBe('reload');
      expect(
        setup
          .read('history')
          .slice(beforeReload)
          .map((call) => new URLSearchParams(call.query).get('cursor')),
      ).toEqual([null]);
      evidence.stages.push({
        immutable_observation: immutableId,
        passive_key: `strategy.observation:${immutableId}`,
        visible_references: {
          release_id: sourceRow.release_id,
          contract_hash: sourceRow.contract_hash,
          source_observation_id: sourceRow.inputs.source_observation_id,
        },
        beforeDoc,
        afterDoc,
        preview_bool_not_rows: true,
        loaded_after_fresh_mount: 20,
      });
      await registeredRows(page).first().scrollIntoViewIfNeeded();
      evidence.screenshots.push(
        await capture(page, info, 'registered-fresh-prefix-and-passive-original-evidence.png'),
      );
      setup.state.failure = { kind: 'summary', cursor: false, status: 403 };
      await card(page).getByRole('button', { name: '刷新所选观察', exact: true }).click();
      await expect(card(page).getByRole('alert')).toBeVisible();
      await expect(registeredRows(page)).toHaveCount(0);
      await expect(card(page)).not.toContainText('当前有效观察');
      setup.state.failure = { kind: 'summary', cursor: false, status: 503 };
      await card(page).getByRole('button', { name: '重新核对策略', exact: true }).click();
      await expect(card(page).getByRole('alert')).toBeVisible();
      await expect(registeredRows(page)).toHaveCount(0);
      evidence.stages.push({
        registered_current403_then503_rows: 0,
        passive_open_is_not_permission: true,
      });
    },
  );
});

test('Activity preserves the reader but rechecks current output and quote-only mounts still require explicit history permission', async ({
  page,
}, info) => {
  await scenario(
    page,
    info,
    'Activity-reader-versus-current-and-quote-only',
    async (setup, evidence) => {
      await page.goto(target(A, setup.chosen.release.id), { waitUntil: 'networkidle' });
      await expect(registeredRows(page)).toHaveCount(3);
      await append(page, 'preview').click();
      await expect(registeredRows(page)).toHaveCount(20);
      const historyNode = await registered(page).locator('.msc-records').elementHandle();
      const hold = setup.holdNext('history', true);
      await keyboardAppend(append(page, 'history'));
      await hold.requested;
      await openAdvancedTools(page);
      await page
        .getByRole('navigation', { name: '主导航', exact: true })
        .getByRole('button', { name: '策略', exact: true })
        .click();
      await expect(
        page.getByRole('heading', { name: '把想法，写成可验证的规则。', exact: true }),
      ).toBeVisible();
      await expect
        .poll(
          () =>
            setup.aborted.filter(
              (item) => item.path.startsWith(ROOT) && item.path.endsWith('/observations'),
            ).length,
        )
        .toBe(1);
      setup.state.phase = 'hidden';
      setup.state.checked = '2026-09-16T11:01:05Z';
      const beforeHidden = setup.calls.length;
      await page.clock.fastForward(65_000);
      await page.evaluate(() => {
        dispatchEvent(new Event('online'));
        dispatchEvent(new Event('visibilitychange'));
      });
      await expect
        .poll(
          () =>
            setup.calls.filter(
              (call) => call.phase === 'hidden' && call.path === '/api/v1/system/alerts',
            ).length,
        )
        .toBeGreaterThan(0);
      expect(setup.calls.slice(beforeHidden).filter((call) => call.kind !== null)).toEqual([]);
      const summaryGate = setup.holdNext('summary');
      setup.state.phase = 'restore-current-check';
      await page
        .getByRole('navigation', { name: '主导航', exact: true })
        .getByRole('button', { name: '市场', exact: true })
        .click();
      await summaryGate.requested;
      await expect(card(page)).not.toContainText('当前有效观察');
      await expect(card(page)).toContainText('正在重新核对');
      summaryGate.release();
      await expect(card(page)).toContainText('当前有效观察');
      await expect(registeredRows(page)).toHaveCount(20);
      expect(await historyNode!.evaluate((node) => node.isConnected)).toBe(true);
      hold.release();
      await keyboardAppend(append(page, 'history'));
      await expect(registeredRows(page)).toHaveCount(23);
      expect(
        setup
          .read('history')
          .slice(-2)
          .map((call) => new URLSearchParams(call.query).get('cursor')),
      ).toEqual(['history-after-20', 'history-after-20']);
      evidence.screenshots.push(
        await capture(page, info, 'Activity-same-reader-current-reverified.png'),
      );
      setup.state.quoteOnly = true;
      for (const market of setup.markets)
        market.instrument.capabilities.research.status = 'disabled';
      const beforeReadonly = setup.read('history').length,
        beforeSummary = setup.read('summary').length;
      await page.reload({ waitUntil: 'load' });
      const read = card(page).getByRole('button', { name: '查看所选策略只读历史', exact: true });
      await expect(read).toBeVisible();
      expect(setup.read('history')).toHaveLength(beforeReadonly);
      expect(setup.read('summary')).toHaveLength(beforeSummary);
      await expect(registeredRows(page)).toHaveCount(0);
      await read.click();
      await expect(registeredRows(page)).toHaveCount(20);
      await expect(card(page)).toContainText('仅行情能力');
      await expect(card(page)).not.toContainText('当前有效观察');
      const afterExplicit = setup.read('history').length;
      await page.reload({ waitUntil: 'load' });
      await expect(
        card(page).getByRole('button', { name: '查看所选策略只读历史', exact: true }),
      ).toBeVisible();
      expect(setup.read('history')).toHaveLength(afterExplicit);
      await expect(registeredRows(page)).toHaveCount(0);
      evidence.stages.push({
        hidden_clock_ms: 65000,
        shared_alert_positive: true,
        hidden_reader_reads: 0,
        same_history_node: true,
        resumed_cursor_requires_explicit_append: true,
        quote_only_each_mount_requires_explicit_read: true,
      });
      evidence.screenshots.push(
        await capture(page, info, 'quote-only-remembered-preview-is-not-permission.png'),
      );
    },
    { emulated: true },
  );
});

test('trusted wheel cancels append compensation while its still-focused terminal control is genuinely offscreen before5s', async ({
  page,
}, info) => {
  await scenario(page, info, 'nonvacuous-user-wheel-cancel', async (setup, evidence) => {
    setup.state.fixedCount = 23;
    await page.goto(target(), { waitUntil: 'networkidle' });
    await expect(fixedRows(page)).toHaveCount(3);
    // Expand real, already-admitted evidence rather than fabricating layout space.
    // This keeps the exact -480 user input inside the history before new rows arrive.
    for (let index = 0; index < 3; index++)
      await fixedRows(page)
        .nth(index)
        .getByRole('button', { name: '展开依据', exact: true })
        .click();
    await expect(fixed(page).locator('.published-evidence')).toHaveCount(3);
    const control = append(page, 'fixed'),
      hold = setup.holdNext('fixed', true);
    await control.scrollIntoViewIfNeeded();
    const preparation = await geometry(page),
      preparedControl = await visibleControl(page, control),
      viewportHeight = page.viewportSize()!.height;
    expect(preparation.offset - 480).toBeGreaterThan(0);
    expect(preparation.offset - 480 + viewportHeight - preparation.header_bottom).toBeLessThan(
      preparation.section.height,
    );
    expect(preparedControl!.y + 480).toBeGreaterThan(viewportHeight);
    await page.evaluate(() => {
      const value = {
        phases: [] as { phase: string; at: number }[],
        wheels: [] as { trusted: boolean; delta: number; at: number }[],
      };
      Object.defineProperty(window, '__strategyAppendInput', { value });
      addEventListener('laicai:market-query-reading-focus', (event) => {
        if (
          event instanceof CustomEvent &&
          event.detail?.control?.dataset.marketStrategyAppend === 'fixed'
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
    await hold.requested;
    const inputStartY = await page.evaluate(() => scrollY);
    await page.mouse.move(8, page.viewportSize()!.height / 2);
    await page.mouse.wheel(0, -480);
    await expect
      .poll(() =>
        page.evaluate(
          () =>
            (window as Window & { __strategyAppendInput?: { wheels: unknown[] } })
              .__strategyAppendInput?.wheels.length,
        ),
      )
      .toBe(1);
    await expect
      .poll(() => page.evaluate((y) => Math.abs(scrollY - y), inputStartY))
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
    expect(before.offset).toBeLessThan(before.section.height);
    expect(before.offset + viewportHeight - before.header_bottom).toBeLessThan(
      before.section.height,
    );
    expect(beforeControl!.y).toBeGreaterThan(viewportHeight);
    await expect(control).toBeFocused();
    hold.release();
    await expect(fixedRows(page)).toHaveCount(23);
    await expect(control).toHaveText('已读完本批观察');
    await expect(control).toBeFocused();
    const after = await geometry(page),
      offscreen = await control.boundingBox(),
      measuredAt = await page.evaluate(() => performance.now());
    expect(Math.abs(after.y - before.y)).toBeLessThanOrEqual(2);
    expect(offscreen!.y + offscreen!.height).toBeGreaterThan(page.viewportSize()!.height);
    expect(offscreen!.y).toBeGreaterThan(viewportHeight);
    const input = await page.evaluate(
      () =>
        (
          window as Window & {
            __strategyAppendInput?: {
              phases: { phase: string; at: number }[];
              wheels: { trusted: boolean; delta: number; at: number }[];
            };
          }
        ).__strategyAppendInput,
    );
    expect(input!.wheels).toHaveLength(1);
    expect(input!.wheels[0]).toMatchObject({ trusted: true, delta: -480 });
    expect(input!.phases.map((value) => value.phase)).toEqual(['start', 'settled']);
    const startedAt = input!.phases[0].at,
      settledAt = input!.phases[1].at;
    expect(input!.wheels[0].at).toBeGreaterThanOrEqual(startedAt);
    for (const at of [input!.wheels[0].at, releasedAt, settledAt, measuredAt])
      expect(at - startedAt).toBeLessThan(5000);
    expect(settledAt).toBeGreaterThanOrEqual(releasedAt);
    await page.waitForTimeout(
      await page.evaluate((start) => Math.max(0, start + 5250 - performance.now()), startedAt),
    );
    const deadlineAt = await page.evaluate(() => performance.now()),
      final = await geometry(page),
      afterLocation = await documentState(page);
    expect(deadlineAt - startedAt).toBeGreaterThanOrEqual(5250);
    expect(Math.abs(final.y - before.y)).toBeLessThanOrEqual(2);
    expect(afterLocation.href).toBe(location.href);
    expect(afterLocation.entry).toBe(location.entry);
    expect(afterLocation.length).toBe(location.length);
    await expect(control).toBeFocused();
    expect(setup.read('fixed')).toHaveLength(2);
    evidence.stages.push({
      input,
      preparation,
      preparedControl,
      beforeControl,
      releasedAt,
      measuredAt,
      deadlineAt,
      before,
      after,
      final,
      offscreen,
      location,
      afterLocation,
    });
    evidence.screenshots.push(
      await capture(page, info, 'trusted-user-reading-control-still-offscreen.png'),
    );
    await control.scrollIntoViewIfNeeded();
    await visibleControl(page, control);
    evidence.screenshots.push(
      await capture(page, info, 'programmatic-returned-terminal-control.png'),
    );
  });
});

test('deep fixed and registered fresh prefixes shrink to neutral history headings but cold sources keeps fragment priority', async ({
  page,
}, info) => {
  await scenario(
    page,
    info,
    'whole-history-shrink-cold-source-priority',
    async (setup, evidence) => {
      for (const kind of ['fixed', 'registered'] as const) {
        await page.goto(target(A, kind === 'registered' ? setup.chosen.release.id : undefined), {
          waitUntil: 'networkidle',
        });
        if (kind === 'fixed') {
          await expect(fixedRows(page)).toHaveCount(3);
          await append(page, 'fixed').click();
          await expect(fixedRows(page)).toHaveCount(23);
        } else {
          await expect(registeredRows(page)).toHaveCount(3);
          await append(page, 'history').click();
          await expect(registeredRows(page)).toHaveCount(23);
        }
        const row = kind === 'fixed' ? fixedRows(page).last() : registeredRows(page).last();
        if (kind === 'fixed')
          await row.getByRole('button', { name: '展开依据', exact: true }).click();
        else await row.locator('summary').click();
        const reading = await trueRead(page, row),
          before = await documentState(page),
          gate = setup.holdNext('overview');
        await page.reload({ waitUntil: 'load' });
        await gate.requested;
        await expect(
          page.locator(
            `.published-market[data-market-reading-instrument="${A}"] #real-observations`,
          ),
        ).toHaveCount(0);
        gate.release();
        await expect(kind === 'fixed' ? fixedRows(page) : registeredRows(page)).toHaveCount(
          kind === 'fixed' ? 3 : 20,
        );
        await page.waitForTimeout(5250);
        const after = await geometry(page),
          afterDoc = await documentState(page);
        expect(reading.geometry.offset).toBeGreaterThan(after.section.height);
        expect(Math.abs(after.y - after.h2.expected_y)).toBeLessThanOrEqual(2);
        expect(afterDoc.id).not.toBe(before.id);
        expect(afterDoc.navigation).toBe('reload');
        expect(afterDoc.entry).toBe(before.entry);
        expect(afterDoc.href).toBe(before.href);
        const last = setup.read(kind === 'fixed' ? 'fixed' : 'history').at(-1)!;
        expect(new URLSearchParams(last.query).get('cursor')).toBeNull();
        evidence.stages.push({ kind, reading, before, after, afterDoc, fresh_page: last });
      }
      evidence.screenshots.push(
        await capture(page, info, 'fresh-short-history-neutral-heading.png'),
      );
      // The prior shrink may legitimately have replaced the bookmark with H2.
      // Re-establish a real, outgrown registered-history read before the cold link.
      const freshFirst20Height = (await geometry(page)).section.height;
      await keyboardAppend(append(page, 'history'));
      await expect(registeredRows(page)).toHaveCount(23);
      const deepRow = registeredRows(page).last();
      if ((await deepRow.locator('details').getAttribute('open')) === null)
        await deepRow.locator('summary').click();
      const coldPriorReading = await trueRead(page, deepRow);
      expect(coldPriorReading.geometry.offset).toBeGreaterThan(freshFirst20Height);
      expect(coldPriorReading.locator).toMatchObject({ sectionId: 'real-observations' });
      expect(coldPriorReading.locator.offset).toBeGreaterThan(freshFirst20Height);
      const beforeCold = await documentState(page);
      const cold = new URL(page.url()),
        entries = [...cold.searchParams];
      cold.search = '';
      for (const [key, value] of [...entries].reverse()) cold.searchParams.append(key, value);
      cold.hash = 'real-sources';
      const sourceGate = setup.holdNext('overview');
      await page.goto(cold.href, { waitUntil: 'load' });
      await sourceGate.requested;
      await expect(
        page.locator(`.published-market[data-market-reading-instrument="${A}"] #real-sources`),
      ).toHaveCount(0);
      sourceGate.release();
      await expect(page.locator('#real-sources')).toBeVisible();
      await page.waitForTimeout(5250);
      const source = await page.locator('#real-sources').evaluate((element) => {
        const box = element.getBoundingClientRect(),
          header = document.querySelector('.site-header')!.getBoundingClientRect();
        const margin = Number.parseFloat(getComputedStyle(element).scrollMarginTop) || 0,
          maximum = Math.max(0, document.documentElement.scrollHeight - innerHeight),
          requested = scrollY + box.top - Math.max(header.bottom, margin);
        return {
          y: scrollY,
          top: box.top,
          header: header.bottom,
          margin,
          expected_y: Math.max(0, Math.min(requested, maximum)),
        };
      });
      expect(Math.abs(source.y - source.expected_y)).toBeLessThanOrEqual(2);
      expect(new URL(page.url()).hash).toBe('#real-sources');
      const coldDocument = await documentState(page);
      expect(coldDocument.id).not.toBe(beforeCold.id);
      expect(coldDocument.navigation).toBe('navigate');
      evidence.stages.push({
        source,
        cold_document: coldDocument,
        beforeCold,
        cold_prior_reading: coldPriorReading,
        fresh_first20_height: freshFirst20Height,
        explicit_fragment_not_old_locator: true,
      });
      evidence.screenshots.push(
        await capture(page, info, 'cold-source-priority-over-old-history-locator.png'),
      );
    },
  );
});
