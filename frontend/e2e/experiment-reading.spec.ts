import { openAdvancedTools } from './advanced-tools';
import { createHash } from 'node:crypto';
import { readFile, readdir, writeFile } from 'node:fs/promises';
import { expect, test, type Locator, type Page, type TestInfo } from '@playwright/test';
import { accountFixture } from '../src/execution/accounts.test-support';
import {
  comparisonRangeReport,
  comparisonReport,
  comparisonSummary,
} from '../src/execution/comparison.test-support';
import type { ComparisonPoint, ComparisonReport } from '../src/execution/comparison-api';
import {
  categoryFixture,
  TEST_COLLECTION_STATUS,
  TEST_SECTION,
} from '../src/market/api.test-support';
import type {
  MarketExperimentChoice,
  MarketExperimentDirectory,
  MarketExperimentReports,
  MarketExperimentSummary,
} from '../src/market/market-experiment-api';
import { publishedFixture } from '../src/market/published.test-support';
import { ALERT_COVERAGE } from '../src/platform/alerts-api';
import { testAttention } from '../src/platform/alerts.test-support';
import { monitorFixture } from '../src/platform/incident-monitor.test-support';
import { overviewFixture } from '../src/strategies/overview.test-support';
import { TEMPLATE_FIXTURES } from '../src/strategies/strategy.test-support';
import { scanFixture } from './scan-fixtures';

test.skip(
  process.env.LAICAI_EXPERIMENT_READING_E2E !== '1',
  'Explicit offline experiment reading opt-in required',
);
test.use({ serviceWorkers: 'block' });

// The built application parses closed synthetic HTTP DTOs. This is not a normal
// API listener, database, Worker, source, account execution or financial return.
const ORIGIN = 'http://127.0.0.1:4174',
  DIST = new URL('../dist/', import.meta.url);
const CHECKED = '2026-10-20T12:00:00Z';
const A = 'TEST:EXPERIMENT_READING_A',
  B = 'TEST:EXPERIMENT_READING_B';
const ACCOUNT = '30000000-0000-4000-8000-000000000001';
const RELEASE = '10000000-0000-4000-8000-000000000001';
const CURRENT = 'a'.repeat(64),
  LATEST = 'b'.repeat(64);
const EXPERIMENTS = '/api/v1/market-experiments';
const hash = (value: Buffer | string) => createHash('sha256').update(value).digest('hex');
const panel = (page: Page) => page.getByRole('region', { name: '所选实验摘要', exact: true });
const directoryToggle = (page: Page) =>
  panel(page).getByRole('button', { name: /^(选择实验|更换实验|收起选择)$/ });
const detailsToggle = (page: Page) =>
  panel(page).getByRole('button', { name: /^(展开|收起)实验详情$/ });
const choices = (page: Page) => panel(page).locator('.me-choices > button');
const reportChoices = (page: Page) => panel(page).locator('.me-report-choices > button');
const append = (page: Page, kind: 'directory' | 'reports' | 'points') =>
  panel(page).locator(`button[data-market-experiment-append="${kind}"]`);
const target = (id = A, selected = false) => {
  const url = new URL('/?page=market', ORIGIN);
  url.searchParams.set('market_experiment_scope', 'fixture');
  url.searchParams.set('market_experiment_instrument', id);
  if (selected) {
    url.searchParams.set('market_experiment_account', ACCOUNT);
    url.searchParams.set('market_experiment_release', RELEASE);
    url.searchParams.set('market_experiment_archived', 'false');
  }
  return url.toString();
};
function exact(url: URL, values: Record<string, string>) {
  return (
    [...url.searchParams].length === Object.keys(values).length &&
    Object.entries(values).every(
      ([key, value]) =>
        url.searchParams.getAll(key).length === 1 && url.searchParams.get(key) === value,
    )
  );
}
function documentAllowed(url: URL) {
  const allowed = new Set([
    'page',
    'market_experiment_scope',
    'market_experiment_instrument',
    'market_experiment_account',
    'market_experiment_release',
    'market_experiment_archived',
    'market_experiment_report',
    'market_experiment_start',
    'market_experiment_end',
    'market_observation_scope',
    'market_observation_instrument',
    'market_observation_kind',
  ]);
  if (
    [...url.searchParams.keys()].some(
      (key) => !allowed.has(key) || url.searchParams.getAll(key).length !== 1,
    )
  )
    return false;
  const id = url.searchParams.get('market_experiment_instrument');
  if (
    url.searchParams.get('page') !== 'market' ||
    url.searchParams.get('market_experiment_scope') !== 'fixture' ||
    ![A, B].includes(id ?? '')
  )
    return false;
  const account = url.searchParams.get('market_experiment_account');
  if (
    account !== null &&
    (account !== ACCOUNT ||
      url.searchParams.get('market_experiment_release') !== RELEASE ||
      url.searchParams.get('market_experiment_archived') !== 'false')
  )
    return false;
  const report = url.searchParams.get('market_experiment_report');
  if (report !== null && (account === null || !/^[a-f0-9]{64}$/.test(report))) return false;
  if (
    url.searchParams.has('market_observation_instrument') &&
    !exact(
      new URL(
        `/?${new URLSearchParams([...url.searchParams].filter(([key]) => key.startsWith('market_observation_')))}`,
        ORIGIN,
      ),
      {
        market_observation_scope: 'fixture',
        market_observation_instrument: id!,
        market_observation_kind: 'fixed',
      },
    )
  )
    return false;
  return true;
}
function accounts(id: string): MarketExperimentChoice[] {
  return Array.from({ length: 22 }, (_, offset) => {
    const index = 22 - offset;
    return {
      account_id: `30000000-0000-4000-8000-${String(index).padStart(12, '0')}`,
      name:
        index === 1
          ? '原发布 A · 所选组合实验'
          : index === 22
            ? '原发布 A · 已归档实验'
            : `原发布 A · 独立实验 ${index}`,
      instrument_id: id,
      scope: 'fixture',
      currency: 'CNY',
      created_at: '2026-08-01T08:00:00Z',
      archived: index === 22,
      release_archived: false,
      release: {
        id:
          index === 1
            ? RELEASE
            : `10000000-0000-4000-8000-${String(index + 100).padStart(12, '0')}`,
        version: 1,
        algorithm_id: 'dual-ma',
        published_at: '2026-07-31T08:00:00Z',
        config_hash: '1'.repeat(64),
        code_hash: '2'.repeat(64),
      },
    };
  });
}
function fullReport(id: string, reportId = CURRENT): ComparisonReport {
  const account = accountFixture(ACCOUNT);
  account.instrument_id = id;
  account.created_at = '2026-08-01T08:00:00Z';
  const base = comparisonReport(account, { reportId });
  const points: ComparisonPoint[] = Array.from({ length: 45 }, (_, index) => {
    const point = structuredClone(base.points[index === 0 ? 0 : 3]);
    point.kind = index === 0 ? 'inception' : 'valuation';
    point.as_of = new Date(Date.UTC(2026, 7, 1 + index, 8)).toISOString();
    for (const role of ['strategy', 'benchmark'] as const) {
      const n = role === 'strategy' ? 6 : 8;
      const gain = index === 44 ? n / 100 : Number(((index * n) / 4400).toFixed(12));
      point[role] = {
        status: 'complete',
        valuation_report_id: index ? hash(`${id}:${role}:${index}`) : null,
        account_revision: index ? 3 : 0,
        equity: String(Number((100000 * (1 + gain)).toFixed(8))),
        nav: String(Number((1 + gain).toFixed(12))),
        cumulative_return: String(gain),
        fees: index ? '20' : '0',
        dividend_net_paid: index ? '180' : '0',
        dividend_tax_paid: index ? '20' : '0',
        reasons: [],
      };
    }
    return point;
  });
  if (reportId === LATEST) {
    const last = points.at(-1)!;
    last.comparable = false;
    last.reasons = ['COMPARISON_BENCHMARK_MISSING', 'VALUATION_MISSING'];
    last.strategy.nav = last.strategy.cumulative_return = null;
    last.benchmark = {
      status: 'missing',
      valuation_report_id: null,
      account_revision: null,
      equity: null,
      nav: null,
      cumulative_return: null,
      fees: null,
      dividend_net_paid: null,
      dividend_tax_paid: null,
      reasons: ['VALUATION_MISSING'],
    };
  }
  const summary = comparisonSummary(points);
  return {
    ...base,
    start_at: points[0].as_of,
    end_at: points.at(-1)!.as_of,
    known_at: '2026-09-15T08:00:00Z',
    published_at: '2026-09-15T08:00:01Z',
    points,
    summary,
    status: summary.status,
    reasons: summary.reasons,
  };
}
type Call = {
  path: string;
  query: string;
  method: string;
  phase: string;
  status: number;
  body_sha256: string;
};
type ReadKind = 'directory' | 'reports' | 'summary' | 'overview';
async function fixture(page: Page, emulated = false) {
  const startedAt = new Date().toISOString();
  const markets = [A, B].map((id, index) => {
    const value = publishedFixture(id, String(index + 1).repeat(64));
    value.instrument.capabilities.profile = {
      status: 'disabled',
      reason_code: 'FIXTURE_ONLY',
      reason: '本验收不读取基金资料。',
    };
    return value;
  });
  const instruments = markets.map((item) => item.instrument);
  const state = {
    phase: 'initial',
    checked: CHECKED,
    directoryCount: 21,
    reportsCount: 21,
    failure: null as { kind: ReadKind; cursor: boolean; status: 403 | 503 } | null,
  };
  const calls: Call[] = [],
    rejected: string[] = [],
    errors: string[] = [],
    aborted: { path: string; query: string }[] = [];
  const reads: {
    kind: ReadKind;
    path: string;
    query: string;
    phase: string;
    status: number;
    body: unknown;
    body_sha256: string;
  }[] = [];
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
      }),
      wait = new Promise<void>((resolve) => {
        release = resolve;
      });
    holds.push({ kind, cursor, taken: false, ready, wait, release });
    return { requested, release };
  };
  page.on('pageerror', () => errors.push('pageerror'));
  page.on('requestfailed', (request) => {
    const url = new URL(request.url());
    if (url.origin === ORIGIN && decodeURIComponent(url.pathname).startsWith(EXPERIMENTS))
      aborted.push({ path: decodeURIComponent(url.pathname), query: url.search });
  });
  page.on('response', (response) => {
    const url = new URL(response.url());
    if (url.origin !== ORIGIN || !assets.has(url.pathname)) return;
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
    if (sessionStorage.getItem('laicai.experiment-reading.fixture') !== '1') {
      sessionStorage.clear();
      localStorage.clear();
      sessionStorage.setItem('laicai.experiment-reading.fixture', '1');
      sessionStorage.setItem('laicai.mode', '"real"');
    }
    Object.defineProperty(window, '__experimentReadingDocument', { value: crypto.randomUUID() });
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
      status = 200,
      kind: ReadKind | null = null;
    const market = markets.find((item) =>
      path.startsWith(`/api/v1/instruments/${item.instrument.id}/`),
    );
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
        expires_at: new Date(Date.parse(state.checked) + 60000).toISOString(),
      };
    else if (path === '/api/v1/research/collection-status' && exact(url, {}))
      body = TEST_COLLECTION_STATUS;
    else if (market && path.endsWith('/overview') && exact(url, {})) {
      body = market.overview;
      kind = 'overview';
    } else if (
      market &&
      path.endsWith('/bars') &&
      ['1m', '3m', '6m', '1y'].some((interval) =>
        exact(url, { view_context: market.context.id, interval }),
      )
    )
      body = market.barResponse;
    else if (
      market &&
      path.endsWith('/observations') &&
      exact(url, { view_context: market.context.id, limit: '3' })
    )
      body = {
        instrument_id: market.instrument.id,
        data_mode: 'fixture',
        items: market.observations.slice(0, 3),
        next_cursor: null,
        as_of: market.context.quote_cutoff,
        view_context: market.context,
      };
    else if (market && path.endsWith('/distributions') && exact(url, { limit: '20' }))
      body = { ...TEST_SECTION, instrument_id: market.instrument.id };
    else if (
      path === EXPERIMENTS ||
      path === `${EXPERIMENTS}/${ACCOUNT}` ||
      path === `${EXPERIMENTS}/${ACCOUNT}/reports`
    ) {
      const id = url.searchParams.get('instrument_id');
      if (!id || ![A, B].includes(id)) return reject();
      const archived = url.searchParams.get('include_archived');
      if (!['true', 'false'].includes(archived ?? '')) return reject();
      const suffix = path.slice(EXPERIMENTS.length),
        context = `${suffix.endsWith('/reports') ? 'reports' : 'directory'}-${id.endsWith('_A') ? 'A' : 'B'}-${archived}`;
      const base = { instrument_id: id, scope: 'fixture', include_archived: archived! };
      const cursor = url.searchParams.get('cursor');
      const pageParams = {
        ...base,
        ...(suffix ? { release_id: RELEASE } : {}),
        limit: '20',
        ...(cursor ? { context, cursor: 'next-page' } : {}),
      };
      if (!suffix || suffix.endsWith('/reports')) {
        if (!exact(url, pageParams)) return reject();
        const offset = cursor ? 20 : 0;
        if (!suffix) {
          kind = 'directory';
          const all = accounts(id)
            .filter((item) => archived === 'true' || !item.archived)
            .slice(0, state.directoryCount + (archived === 'true' ? 1 : 0));
          body = {
            contract: 'market-experiment-directory/v1',
            scope: 'fixture',
            instrument_id: id,
            include_archived: archived === 'true',
            checked_at: CHECKED,
            simulation_enabled: false,
            items: all.slice(offset, offset + 20),
            total_count: all.length,
            context,
            next_cursor: offset + 20 < all.length ? 'next-page' : null,
          } satisfies MarketExperimentDirectory;
        } else {
          kind = 'reports';
          const ids = [
            LATEST,
            ...Array.from({ length: 19 }, (_, index) => hash(`history:${id}:${index}`)),
            CURRENT,
          ].slice(0, state.reportsCount);
          body = {
            contract: 'market-experiment-reports/v1',
            scope: 'fixture',
            instrument_id: id,
            account_id: ACCOUNT,
            release_id: RELEASE,
            pair_id: fullReport(id).pair_id,
            checked_at: CHECKED,
            items: ids.slice(offset, offset + 20).map((reportId) => {
              const { report_id, start_at, end_at, known_at, published_at, status } = fullReport(
                id,
                reportId,
              );
              return { report_id, start_at, end_at, known_at, published_at, status };
            }),
            total_count: ids.length,
            context,
            next_cursor: offset + 20 < ids.length ? 'next-page' : null,
          } satisfies MarketExperimentReports;
        }
      } else {
        kind = 'summary';
        const reportId = url.searchParams.get('report_id'),
          start = url.searchParams.get('start_at'),
          end = url.searchParams.get('end_at');
        if (
          reportId !== null &&
          ![
            CURRENT,
            LATEST,
            ...Array.from({ length: 19 }, (_, index) => hash(`history:${id}:${index}`)),
          ].includes(reportId)
        )
          return reject();
        if (
          (start === null) !== (end === null) ||
          (start !== null && reportId === null) ||
          !exact(url, {
            ...base,
            release_id: RELEASE,
            ...(reportId ? { report_id: reportId } : {}),
            ...(start && end ? { start_at: start, end_at: end } : {}),
          })
        )
          return reject();
        let report = fullReport(id, reportId ?? CURRENT);
        if (start && end) report = comparisonRangeReport(report, { start_at: start, end_at: end });
        const account = accountFixture(ACCOUNT),
          choice = accounts(id).find((item) => item.account_id === ACCOUNT)!;
        body = {
          contract: 'market-experiment-summary/v1',
          scope: 'fixture',
          instrument_id: id,
          checked_at: CHECKED,
          account: {
            ...choice,
            initial_cash: account.initial_cash,
            binding_hash: account.binding_hash,
            revision: 3,
            state_hash: account.state_hash,
          },
          pair_id: report.pair_id,
          current_status: 'ready',
          current_report_id: CURRENT,
          report_selection: reportId ? 'fixed' : 'current',
          report,
          max_drawdown: {
            basis: 'selected_report_points',
            strategy: report.status === 'complete' ? '0' : null,
            benchmark: report.status === 'complete' ? '0' : null,
            reasons: report.status === 'complete' ? [] : ['REPORT_POINTS_INCOMPLETE'],
          },
          missing_reason: null,
        } satisfies MarketExperimentSummary;
      }
    }
    if (body === undefined) return reject();
    if (
      kind &&
      state.failure?.kind === kind &&
      state.failure.cursor === url.searchParams.has('cursor')
    ) {
      status = state.failure.status;
      body = {
        detail: {
          code:
            status === 403 ? 'MARKET_EXPERIMENT_READ_WITHDRAWN' : 'MARKET_EXPERIMENT_UNAVAILABLE',
        },
      };
    }
    const json = JSON.stringify(body),
      phase = state.phase;
    calls.push({
      path,
      query: url.search,
      method: request.method(),
      phase,
      status,
      body_sha256: hash(json),
    });
    if (kind)
      reads.push({ kind, path, query: url.search, phase, status, body, body_sha256: hash(json) });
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
    calls,
    reads,
    rejected,
    errors,
    aborted,
    assets,
    downloads,
    pending,
    holdNext,
    release: () => holds.forEach((item) => item.release()),
    read: (kind: ReadKind, id = A) =>
      reads.filter(
        (item) => item.kind === kind && new URLSearchParams(item.query).get('instrument_id') === id,
      ),
    markets,
  };
}
type Fixture = Awaited<ReturnType<typeof fixture>>;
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
    sha256: hash(bytes),
    size: bytes.length,
    width: bytes.readUInt32BE(16),
    height: bytes.readUInt32BE(20),
    layout,
  };
}
async function documentState(page: Page) {
  return page.evaluate(() => ({
    id: (window as Window & { __experimentReadingDocument?: string }).__experimentReadingDocument,
    navigation: (
      performance.getEntriesByType('navigation')[0] as PerformanceNavigationTiming | undefined
    )?.type,
    href: location.href,
    length: history.length,
    entry: history.state?.laicaiEntryId,
    scroll_key: history.state?.laicaiEntryScrollKey,
    y: scrollY,
  }));
}
async function geometry(page: Page) {
  return page.evaluate(() => {
    const section = document.querySelector('#market-experiment')!,
      box = section.getBoundingClientRect(),
      header = document.querySelector('.site-header')!.getBoundingClientRect();
    const h2 = section.querySelector('h2')!,
      heading = h2.getBoundingClientRect(),
      margin = Number.parseFloat(getComputedStyle(h2).scrollMarginTop) || 0;
    const maximum = Math.max(0, document.documentElement.scrollHeight - innerHeight),
      requested = heading.top + scrollY - Math.max(header.bottom, margin);
    return {
      y: scrollY,
      section: { top: box.top, bottom: box.bottom, height: box.height },
      header_bottom: header.bottom,
      h2: { top: heading.top, margin, expected_y: Math.max(0, Math.min(requested, maximum)) },
      client: document.documentElement.clientWidth,
      scroll: document.documentElement.scrollWidth,
      offset: header.bottom - box.top,
      focus: document.activeElement?.tagName,
    };
  });
}
async function visibleControl(page: Page, control: Locator) {
  const box = await control.boundingBox(),
    header = await page.locator('.site-header').boundingBox();
  expect(box).not.toBeNull();
  expect(header).not.toBeNull();
  expect(box!.y).toBeGreaterThanOrEqual(header!.y + header!.height - 1);
  expect(box!.y + box!.height).toBeLessThanOrEqual(page.viewportSize()!.height + 1);
  return box;
}
async function choose(page: Page, id: string) {
  const directory = page.getByRole('region', { name: '品种目录与自选', exact: true }),
    open = directory.getByRole('button', { name: '展开品种与自选', exact: true });
  if (await open.isVisible()) await open.click();
  await directory
    .getByRole('button', { name: `查看 工程验收 ETF ${id} ${id}`, exact: true })
    .click();
  await expect(
    page.locator(`.published-market[data-market-reading-instrument="${id}"]`),
  ).toBeVisible();
}
async function openDirectory(page: Page) {
  if ((await directoryToggle(page).getAttribute('aria-expanded')) === 'false')
    await directoryToggle(page).click();
  await expect(choices(page)).toHaveCount(20);
}
async function selected(page: Page) {
  await expect(panel(page).locator('.me-selected')).toHaveAttribute('data-account-id', ACCOUNT);
  await expect(panel(page).locator('.me-selected')).toHaveAttribute('data-report-id', CURRENT);
  await expect(panel(page).getByText('1.0600', { exact: true })).toBeVisible();
}
async function finish(page: Page, info: TestInfo, setup: Fixture, value: Record<string, unknown>) {
  setup.release();
  await Promise.all(setup.pending);
  const proof = {
    contract: 'experiment-reading-offline/v1',
    fixture: 'locally-fulfilled-synthetic-DTOs-not-API-Worker-or-source',
    project: info.project.name,
    viewport: page.viewportSize(),
    engineering305_not_real320: info.project.name === 'engineering-305',
    started_at: setup.startedAt,
    finished_at: new Date().toISOString(),
    ...value,
    status:
      value.status === 'passed' && !setup.rejected.length && !setup.errors.length
        ? 'passed'
        : 'incomplete',
    calls: setup.calls,
    reads: setup.reads,
    aborted: setup.aborted,
    rejected: setup.rejected,
    page_errors: setup.errors,
    expected_assets: Object.fromEntries(setup.assets),
    asset_downloads: setup.downloads,
  };
  const file = info.outputPath('experiment-reading-proof.json');
  await writeFile(file, JSON.stringify(proof, null, 2) + '\n', { flag: 'wx' });
  await info.attach('experiment-reading-proof', { path: file, contentType: 'application/json' });
  expect(setup.rejected).toEqual([]);
  expect(setup.errors).toEqual([]);
  expect(setup.calls.every((item) => item.method === 'GET')).toBe(true);
}

test('directory intent fresh return and document reload read only first20 without saved cursor', async ({
  page,
}, info) => {
  const setup = await fixture(page),
    stages: unknown[] = [],
    screenshots: Awaited<ReturnType<typeof capture>>[] = [];
  let passed = false;
  try {
    await page.goto(target(), { waitUntil: 'networkidle' });
    await expect(panel(page).getByText('尚未选择实验', { exact: true })).toBeVisible();
    expect(setup.read('directory')).toHaveLength(0);
    await openDirectory(page);
    await panel(page).getByRole('button', { name: '加载更多实验', exact: true }).click();
    await expect(choices(page)).toHaveCount(21);
    expect(
      setup.read('directory').map((item) => new URLSearchParams(item.query).get('cursor')),
    ).toEqual([null, 'next-page']);
    stages.push({
      phase: 'original_21',
      document: await documentState(page),
      geometry: await geometry(page),
    });
    screenshots.push(await capture(page, info, 'directory-original-21.png'));
    await choose(page, B);
    await expect(directoryToggle(page)).toHaveAttribute('aria-expanded', 'false');
    expect(setup.read('directory', B)).toHaveLength(0);
    setup.state.phase = 'fresh_return';
    await choose(page, A);
    await expect(directoryToggle(page)).toHaveAttribute('aria-expanded', 'true');
    await expect(choices(page)).toHaveCount(20);
    expect(setup.read('directory')).toHaveLength(3);
    expect(new URLSearchParams(setup.read('directory').at(-1)!.query).get('cursor')).toBeNull();
    const before = await documentState(page);
    setup.state.phase = 'document_reload';
    await page.reload({ waitUntil: 'networkidle' });
    await expect(directoryToggle(page)).toHaveAttribute('aria-expanded', 'true');
    await expect(choices(page)).toHaveCount(20);
    const after = await documentState(page);
    expect(after.id).not.toBe(before.id);
    expect(after.navigation).toBe('reload');
    expect(after.entry).toBe(before.entry);
    expect(after.length).toBe(before.length);
    expect(setup.read('directory')).toHaveLength(4);
    expect(new URLSearchParams(setup.read('directory').at(-1)!.query).get('cursor')).toBeNull();
    expect(await panel(page).locator('.me-selected').count()).toBe(0);
    const intent = await page.evaluate(() =>
      sessionStorage.getItem('laicai.market-query-intents.v1'),
    );
    expect(intent).toContain('"experiment.directory":true');
    expect(intent).not.toContain('next-page');
    expect(intent).not.toContain(ACCOUNT);
    const layout = await geometry(page);
    expect(layout.scroll).toBeLessThanOrEqual(layout.client + 1);
    stages.push({ phase: 'fresh_20_after_reload', before, after, intent, geometry: layout });
    screenshots.push(await capture(page, info, 'directory-fresh-20-after-reload.png'));
    passed = true;
  } finally {
    await finish(page, info, setup, {
      case: 'directory-fresh-return-reload',
      status: passed ? 'passed' : 'incomplete',
      browser_clock: 'Date-only-Proxy-native-performance-navigation-and-timers',
      stages,
      screenshots,
    });
  }
});

type Evidence = {
  stages: unknown[];
  screenshots: Awaited<ReturnType<typeof capture>>[];
};
async function scenario(
  page: Page,
  info: TestInfo,
  name: string,
  run: (setup: Fixture, evidence: Evidence) => Promise<void>,
  emulated = false,
) {
  const setup = await fixture(page, emulated),
    evidence: Evidence = { stages: [], screenshots: [] };
  let passed = false;
  try {
    await run(setup, evidence);
    passed = true;
  } finally {
    await finish(page, info, setup, {
      case: name,
      status: passed ? 'passed' : 'incomplete',
      browser_clock: emulated
        ? 'synthetic-hidden65s-not-wall-clock-SLA'
        : 'Date-only-Proxy-native-performance-navigation-and-timers',
      ...evidence,
    });
  }
}
async function openDetails(page: Page) {
  await selected(page);
  if ((await detailsToggle(page).getAttribute('aria-expanded')) === 'false')
    await detailsToggle(page).click();
  await expect(reportChoices(page)).toHaveCount(20);
  const id = await detailsToggle(page).getAttribute('aria-controls');
  expect(id).toBeTruthy();
  expect(
    await panel(page)
      .locator('.me-details')
      .evaluate((element) => element.parentElement?.id),
  ).toBe(id);
  await expect(panel(page).locator('.comparison-chart canvas').first()).toBeVisible();
}
async function coreValues(page: Page) {
  await selected(page);
  await expect(
    panel(page).locator('.me-metrics').getByText('1.0800', { exact: true }),
  ).toBeVisible();
  await expect(panel(page).locator('.me-primary-metric strong')).toHaveText('+6.00%');
  await expect(panel(page).locator('.me-metrics')).toContainText('20.00 CNY');
}
async function trueRead(page: Page, row: Locator) {
  const beforeWheel = await page.evaluate(() => {
    const value = { events: [] as { trusted: boolean; delta: number; y: number; at: number }[] };
    Object.defineProperty(window, '__experimentReadWheel', { configurable: true, value });
    addEventListener(
      'wheel',
      (event) =>
        value.events.push({
          trusted: event.isTrusted,
          delta: event.deltaY,
          y: scrollY,
          at: performance.now(),
        }),
      { once: true, capture: true, passive: true },
    );
    return { y: scrollY, delta: scrollY > 0 ? -1 : 1 };
  });
  await page.mouse.move(8, page.viewportSize()!.height / 2);
  await page.mouse.wheel(0, beforeWheel.delta);
  await expect
    .poll(() =>
      page.evaluate(
        () =>
          (window as Window & { __experimentReadWheel?: { events: unknown[] } })
            .__experimentReadWheel?.events.length,
      ),
    )
    .toBe(1);
  await expect
    .poll(() => page.evaluate((y) => Math.abs(scrollY - y), beforeWheel.y))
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
          __experimentReadWheel?: {
            events: { trusted: boolean; delta: number; y: number; at: number }[];
          };
        }
      ).__experimentReadWheel,
  );
  expect(input?.events).toHaveLength(1);
  expect(input!.events[0].trusted).toBe(true);
  expect(input!.events[0].delta).toBe(beforeWheel.delta);
  const afterWheel = await geometry(page);
  await row.evaluate((element) => {
    const line = document.querySelector('.site-header')!.getBoundingClientRect().bottom;
    window.scrollTo({
      top: element.getBoundingClientRect().top + scrollY + 32 - line,
      behavior: 'instant',
    });
  });
  await expect
    .poll(() =>
      page.evaluate(() => {
        const value = JSON.parse(
          sessionStorage.getItem('laicai.market-reading-positions.v1') ?? 'null',
        )?.items?.['fixture:TEST:EXPERIMENT_READING_A'];
        const section = document.querySelector('#market-experiment')!.getBoundingClientRect(),
          line = document.querySelector('.site-header')!.getBoundingClientRect().bottom;
        return (
          value?.sectionId === 'market-experiment' &&
          Math.abs(value.offset - (line - section.top)) <= 2
        );
      }),
    )
    .toBe(true);
  return {
    input,
    before_wheel: beforeWheel,
    after_wheel: afterWheel,
    geometry: await geometry(page),
    document: await documentState(page),
    locator: await page.evaluate(
      () =>
        JSON.parse(sessionStorage.getItem('laicai.market-reading-positions.v1') ?? 'null')?.items?.[
          'fixture:TEST:EXPERIMENT_READING_A'
        ],
    ),
  };
}

test('directory keyboard 503 retry keeps the same cursor and focused terminal control then archive is fresh', async ({
  page,
}, info) => {
  await scenario(page, info, 'directory-retry-completion-archive', async (setup, evidence) => {
    await page.goto(target(A, true), { waitUntil: 'networkidle' });
    await selected(page);
    await openDirectory(page);
    const control = append(page, 'directory'),
      original = await control.elementHandle();
    const originalSummary = await panel(page).locator('.me-selected').elementHandle();
    setup.state.failure = { kind: 'directory', cursor: true, status: 503 };
    setup.state.phase = 'directory_append_503';
    await control.focus();
    await control.press('Enter');
    await expect(control).toHaveText('重试本批实验下一页');
    await expect(control).toBeFocused();
    await expect(choices(page)).toHaveCount(20);
    expect(await control.evaluate((node, old) => node === old, original)).toBe(true);
    await visibleControl(page, control);
    evidence.screenshots.push(await capture(page, info, 'directory-503-focused-prefix.png'));
    setup.state.failure = null;
    setup.state.phase = 'directory_retry';
    await control.press('Enter');
    await expect(choices(page)).toHaveCount(21);
    await expect(control).toHaveText('已读完本批实验');
    await expect(control).toBeFocused();
    await expect(control).toHaveAttribute('aria-disabled', 'true');
    expect(await control.evaluate((node, old) => node === old, original)).toBe(true);
    expect(
      setup.read('directory').map((item) => new URLSearchParams(item.query).get('cursor')),
    ).toEqual([null, 'next-page', 'next-page']);
    await visibleControl(page, control);
    await control.press('Enter');
    expect(setup.read('directory')).toHaveLength(3);
    expect(
      await panel(page)
        .locator('.me-selected')
        .evaluate((node, old) => node === old, originalSummary),
    ).toBe(true);
    await coreValues(page);
    evidence.screenshots.push(await capture(page, info, 'directory-completed-stable-control.png'));
    setup.state.phase = 'archive_fresh_first20';
    await panel(page).getByRole('checkbox', { name: '包含已归档实验' }).check();
    await expect(choices(page)).toHaveCount(20);
    await expect(panel(page).getByText('已载入 20 / 22 个可见实验', { exact: true })).toBeVisible();
    const latest = setup.read('directory').at(-1)!;
    expect(new URLSearchParams(latest.query).get('cursor')).toBeNull();
    expect(new URLSearchParams(latest.query).get('include_archived')).toBe('true');
    expect(setup.read('summary')).toHaveLength(1);
    const id = await directoryToggle(page).getAttribute('aria-controls');
    expect(await panel(page).locator('.me-directory').getAttribute('id')).toBe(id);
    evidence.stages.push({
      directory_reads: setup.read('directory'),
      summary_not_replaced: true,
      same_terminal_button: true,
      layout: await geometry(page),
    });
    await directoryToggle(page).focus();
    await directoryToggle(page).press('Enter');
    await expect(directoryToggle(page)).toBeFocused();
    await expect(choices(page)).toHaveCount(0);
    await coreValues(page);
  });
});

test('fixed report history retry points and provenance restore intent but reload only the fresh first20', async ({
  page,
}, info) => {
  await scenario(page, info, 'reports-points-and-passive-reload', async (setup, evidence) => {
    await page.goto(target(A, true), { waitUntil: 'networkidle' });
    await openDetails(page);
    await coreValues(page);
    await expect(reportChoices(page).first()).toContainText(LATEST.slice(0, 12));
    expect(new URL(page.url()).searchParams.has('market_experiment_report')).toBe(false);
    const control = append(page, 'reports'),
      original = await control.elementHandle();
    setup.state.failure = { kind: 'reports', cursor: true, status: 503 };
    setup.state.phase = 'reports_append_503';
    await control.focus();
    await control.press('Enter');
    await expect(control).toHaveText('重试本批报告下一页');
    await expect(control).toBeFocused();
    await expect(reportChoices(page)).toHaveCount(20);
    await visibleControl(page, control);
    setup.state.failure = null;
    setup.state.phase = 'reports_retry';
    await control.press('Enter');
    await expect(reportChoices(page)).toHaveCount(21);
    await expect(control).toHaveText('已读完本批报告');
    await expect(control).toBeFocused();
    expect(await control.evaluate((node, old) => node === old, original)).toBe(true);
    expect(
      setup.read('reports').map((item) => new URLSearchParams(item.query).get('cursor')),
    ).toEqual([null, 'next-page', 'next-page']);
    await visibleControl(page, control);
    await reportChoices(page).last().click();
    await expect(panel(page).locator('.me-selected')).toHaveAttribute('data-report-id', CURRENT);
    expect(new URL(page.url()).searchParams.get('market_experiment_report')).toBe(CURRENT);
    await expect(reportChoices(page)).toHaveCount(20);
    expect(new URLSearchParams(setup.read('reports').at(-1)!.query).get('cursor')).toBeNull();
    const full = fullReport(A),
      start = full.points[1].as_of,
      end = full.end_at;
    await panel(page).getByLabel('实验区间起点', { exact: true }).selectOption(start);
    await panel(page).getByLabel('实验区间终点', { exact: true }).selectOption(end);
    await panel(page).getByRole('button', { name: '应用已有时点', exact: true }).click();
    await expect(panel(page).locator('.me-range')).toHaveAttribute('data-range-start', start);
    await expect(panel(page).locator('.me-range')).toHaveAttribute('data-range-end', end);
    const rangeRead = setup.read('summary').at(-1)!;
    expect(new URLSearchParams(rangeRead.query).get('report_id')).toBe(CURRENT);
    expect(new URLSearchParams(rangeRead.query).get('release_id')).toBe(RELEASE);
    expect(new URLSearchParams(rangeRead.query).get('start_at')).toBe(start);
    expect(new URLSearchParams(rangeRead.query).get('end_at')).toBe(end);
    await panel(page).getByRole('button', { name: '完整区间', exact: true }).click();
    await coreValues(page);
    const points = panel(page).locator('.me-point-details'),
      pointRows = points.locator('ol > li');
    await points.locator(':scope > summary').click();
    await expect(pointRows).toHaveCount(20);
    const pointAppend = append(page, 'points'),
      pointOriginal = await pointAppend.elementHandle();
    await pointAppend.focus();
    await pointAppend.press('Enter');
    await expect(pointRows).toHaveCount(40);
    await pointAppend.press('Enter');
    await expect(pointRows).toHaveCount(45);
    await expect(pointAppend).toHaveText('已显示全部报告时点');
    await expect(pointAppend).toBeFocused();
    expect(await pointAppend.evaluate((node, old) => node === old, pointOriginal)).toBe(true);
    await visibleControl(page, pointAppend);
    const beforeMetadata = setup.read('summary').length;
    const provenance = panel(page).locator('.me-provenance');
    await provenance.locator(':scope > summary').click();
    await expect(provenance).toHaveAttribute('open', '');
    await expect(provenance).toContainText(CURRENT);
    expect(setup.read('summary')).toHaveLength(beforeMetadata);
    const before = await documentState(page);
    evidence.screenshots.push(
      await capture(page, info, 'fixed-report-original-points-and-provenance.png'),
    );
    setup.state.phase = 'details_document_reload';
    await page.reload({ waitUntil: 'networkidle' });
    await expect(detailsToggle(page)).toHaveAttribute('aria-expanded', 'true');
    await expect(reportChoices(page)).toHaveCount(20);
    await expect(points).toHaveAttribute('open', '');
    await expect(pointRows).toHaveCount(20);
    await expect(provenance).toHaveAttribute('open', '');
    expect(new URLSearchParams(setup.read('reports').at(-1)!.query).get('cursor')).toBeNull();
    const after = await documentState(page);
    expect(after.id).not.toBe(before.id);
    expect(after.navigation).toBe('reload');
    expect(after.entry).toBe(before.entry);
    expect(after.href).toBe(before.href);
    await coreValues(page);
    evidence.stages.push({
      current_report: CURRENT,
      newest_history: LATEST,
      range_read: rangeRead,
      full_report: full,
      before,
      after,
      rows_before: 45,
      rows_after: 20,
      reports_after: 20,
      same_terminal_point_button: true,
    });
    evidence.screenshots.push(
      await capture(page, info, 'fresh-report-first20-no-persisted-rows.png'),
    );
  });
});

test('Activity retains directory and report readers while core revalidates and unfinished pages stay cancelled', async ({
  page,
}, info) => {
  await scenario(
    page,
    info,
    'Activity-readers-core-reverify',
    async (setup, evidence) => {
      await page.goto(target(A, true), { waitUntil: 'networkidle' });
      await openDetails(page);
      await openDirectory(page);
      await append(page, 'directory').click();
      await expect(choices(page)).toHaveCount(21);
      const directory = await panel(page).locator('.me-directory').elementHandle(),
        history = await panel(page).locator('.me-history').elementHandle();
      const oldPage = setup.holdNext('reports', true);
      await append(page, 'reports').focus();
      await append(page, 'reports').press('Enter');
      await oldPage.requested;
      await openAdvancedTools(page);
      await page
        .getByRole('navigation', { name: '主导航', exact: true })
        .getByRole('button', { name: '策略', exact: true })
        .click();
      await expect(
        page.getByRole('heading', { name: '把想法，写成可验证的规则。', exact: true }),
      ).toBeVisible();
      await expect
        .poll(() => setup.aborted.filter((item) => item.path.endsWith('/reports')).length)
        .toBe(1);
      setup.state.phase = 'hidden';
      setup.state.checked = '2026-10-20T12:02:05Z';
      const before = setup.calls.length;
      await page.clock.fastForward(65_000);
      await page.evaluate(() => {
        dispatchEvent(new Event('online'));
        dispatchEvent(new Event('visibilitychange'));
      });
      await expect
        .poll(
          () =>
            setup.calls.filter(
              (item) => item.phase === 'hidden' && item.path === '/api/v1/system/alerts',
            ).length,
        )
        .toBeGreaterThan(0);
      expect(
        setup.calls
          .slice(before)
          .filter(
            (item) =>
              item.path.startsWith(EXPERIMENTS) || item.path.startsWith('/api/v1/instruments/'),
          ),
      ).toEqual([]);
      evidence.screenshots.push(
        await capture(page, info, 'hidden-market-quiet-shared-alert-positive.png'),
      );
      const core = setup.holdNext('summary');
      setup.state.phase = 'core_reverify';
      await page
        .getByRole('navigation', { name: '主导航', exact: true })
        .getByRole('button', { name: '市场', exact: true })
        .click();
      await core.requested;
      await expect(panel(page).getByText('1.0600', { exact: true })).not.toBeVisible();
      await expect(panel(page).getByText(/正在核验所选实验及同份固定报告/)).toBeVisible();
      core.release();
      await coreValues(page);
      await expect(choices(page)).toHaveCount(21);
      await expect(reportChoices(page)).toHaveCount(20);
      expect(
        await panel(page)
          .locator('.me-directory')
          .evaluate((node, old) => node === old, directory),
      ).toBe(true);
      expect(
        await panel(page)
          .locator('.me-history')
          .evaluate((node, old) => node === old, history),
      ).toBe(true);
      oldPage.release();
      await page.waitForTimeout(150);
      await expect(reportChoices(page)).toHaveCount(20);
      setup.state.phase = 'explicit_cancelled_page_retry';
      await append(page, 'reports').click();
      await expect(reportChoices(page)).toHaveCount(21);
      expect(
        setup.read('reports').map((item) => new URLSearchParams(item.query).get('cursor')),
      ).toEqual([null, 'next-page', 'next-page']);
      expect(setup.read('directory')).toHaveLength(2);
      expect(setup.read('summary').length).toBeGreaterThanOrEqual(2);
      evidence.stages.push({
        hidden_reads: setup.calls.filter((item) => item.phase === 'hidden'),
        same_directory_dom: true,
        same_history_dom: true,
        core_reverified: true,
        cancelled_prefix_not_completed: true,
        directory_pages: 21,
        reports_pages: 21,
      });
      evidence.screenshots.push(
        await capture(page, info, 'returned-fixed-reader-prefix-and-verified-core.png'),
      );
    },
    true,
  );
});

test('close aborts only its reader and late old 403 cannot withdraw replacement or selected summary', async ({
  page,
}, info) => {
  await scenario(page, info, 'exact-close-and-late-withdrawal', async (setup, evidence) => {
    const core = setup.holdNext('summary');
    await page.goto(target(A, true), { waitUntil: 'load' });
    await core.requested;
    setup.state.failure = { kind: 'directory', cursor: false, status: 403 };
    const directory = setup.holdNext('directory');
    await directoryToggle(page).click();
    await directory.requested;
    await directoryToggle(page).click();
    await expect
      .poll(() => setup.aborted.filter((item) => item.path === EXPERIMENTS).length)
      .toBe(1);
    expect(setup.aborted.some((item) => item.path === `${EXPERIMENTS}/${ACCOUNT}`)).toBe(false);
    core.release();
    await coreValues(page);
    setup.state.failure = null;
    setup.state.phase = 'directory_replacement';
    await directoryToggle(page).click();
    await expect(choices(page)).toHaveCount(20);
    directory.release();
    await page.waitForTimeout(150);
    await expect(choices(page)).toHaveCount(20);
    await coreValues(page);
    await directoryToggle(page).click();
    setup.state.failure = { kind: 'reports', cursor: false, status: 403 };
    const reports = setup.holdNext('reports');
    await detailsToggle(page).click();
    await reports.requested;
    await detailsToggle(page).click();
    await expect
      .poll(() => setup.aborted.filter((item) => item.path.endsWith('/reports')).length)
      .toBe(1);
    await expect(detailsToggle(page)).toBeFocused();
    setup.state.failure = null;
    setup.state.phase = 'reports_replacement';
    await detailsToggle(page).click();
    await expect(reportChoices(page)).toHaveCount(20);
    reports.release();
    await page.waitForTimeout(150);
    await expect(reportChoices(page)).toHaveCount(20);
    await coreValues(page);
    const original = await panel(page).locator('.me-selected').elementHandle();
    evidence.screenshots.push(
      await capture(page, info, 'replacement-reader-survives-late-old403.png'),
    );
    setup.state.failure = { kind: 'directory', cursor: false, status: 403 };
    setup.state.phase = 'current_permission_withdrawal';
    await directoryToggle(page).click();
    await expect(
      panel(page).getByText('此范围或实验能力尚未开放，已撤下原实验信息。').first(),
    ).toBeVisible();
    await expect(panel(page).locator('.me-selected')).toHaveCount(0);
    await expect(choices(page)).toHaveCount(0);
    await expect(reportChoices(page)).toHaveCount(0);
    expect(await original!.evaluate((node) => node.isConnected)).toBe(false);
    expect(new URL(page.url()).searchParams.get('market_experiment_account')).toBe(ACCOUNT);
    evidence.stages.push({
      exact_directory_abort: 1,
      exact_reports_abort: 1,
      selected_core_abort: 0,
      late403_ignored: true,
      actual_current403_withdraws: true,
      aborted: setup.aborted,
    });
    evidence.screenshots.push(
      await capture(page, info, 'current403-withdrawn-no-account-replacement.png'),
    );
  });
});

test('real user wheel cancels focused append visibility authority without moving focus or fetching again', async ({
  page,
}, info) => {
  await scenario(page, info, 'user-cancels-append-compensation', async (setup, evidence) => {
    await page.goto(target(), { waitUntil: 'networkidle' });
    await openDirectory(page);
    const hold = setup.holdNext('directory', true),
      control = append(page, 'directory');
    await page.evaluate(() => {
      const phases = { events: [] as { phase: string; at: number }[] };
      Object.defineProperty(window, '__experimentAppendPhases', { value: phases });
      addEventListener('laicai:market-query-reading-focus', (event) => {
        if (
          !(event instanceof CustomEvent) ||
          event.detail?.control?.dataset.marketExperimentAppend !== 'directory'
        )
          return;
        phases.events.push({ phase: event.detail.phase, at: performance.now() });
      });
    });
    await control.focus();
    await control.press('Enter');
    await hold.requested;
    await page.evaluate(() => {
      const value = { events: [] as { trusted: boolean; delta: number; y: number; at: number }[] };
      Object.defineProperty(window, '__experimentWheel', { value });
      addEventListener(
        'wheel',
        (event) =>
          value.events.push({
            trusted: event.isTrusted,
            delta: event.deltaY,
            y: scrollY,
            at: performance.now(),
          }),
        { once: true, capture: true, passive: true },
      );
    });
    await page.mouse.move(8, page.viewportSize()!.height / 2);
    await page.mouse.wheel(0, -480);
    await expect
      .poll(() =>
        page.evaluate(
          () =>
            (window as Window & { __experimentWheel?: { events: unknown[] } }).__experimentWheel
              ?.events.length,
        ),
      )
      .toBe(1);
    await page.waitForTimeout(150);
    const afterWheel = await geometry(page),
      locationBefore = await documentState(page);
    const input = await page.evaluate(
      () =>
        (
          window as Window & {
            __experimentWheel?: {
              events: { trusted: boolean; delta: number; y: number; at: number }[];
            };
          }
        ).__experimentWheel,
    );
    expect(input?.events).toHaveLength(1);
    expect(input!.events[0].trusted).toBe(true);
    expect(input!.events[0].delta).toBe(-480);
    expect(afterWheel.offset).toBeGreaterThan(0);
    expect(afterWheel.offset).toBeLessThan(afterWheel.section.height);
    const releasedAt = await page.evaluate(() => performance.now());
    hold.release();
    await expect(choices(page)).toHaveCount(21);
    await expect(control).toHaveText('已读完本批实验');
    await page.waitForTimeout(250);
    const after = await geometry(page),
      locationAfter = await documentState(page);
    expect(Math.abs(after.y - afterWheel.y)).toBeLessThanOrEqual(2);
    expect(locationAfter.href).toBe(locationBefore.href);
    expect(locationAfter.entry).toBe(locationBefore.entry);
    expect(locationAfter.length).toBe(locationBefore.length);
    await expect(control).toBeFocused();
    expect(setup.read('directory')).toHaveLength(2);
    const offscreenControl = await control.boundingBox();
    expect(offscreenControl).not.toBeNull();
    expect(offscreenControl!.y + offscreenControl!.height).toBeGreaterThan(
      page.viewportSize()!.height,
    );
    const phases = await page.evaluate(
      () =>
        (
          window as Window & {
            __experimentAppendPhases?: { events: { phase: string; at: number }[] };
          }
        ).__experimentAppendPhases,
    );
    expect(phases?.events.map((event) => event.phase)).toEqual(['start', 'settled']);
    const startedAt = phases!.events[0].at,
      settledAt = phases!.events[1].at;
    expect(input!.events[0].at).toBeGreaterThanOrEqual(startedAt);
    expect(input!.events[0].at - startedAt).toBeLessThan(5000);
    expect(releasedAt).toBeGreaterThanOrEqual(input!.events[0].at);
    expect(releasedAt - startedAt).toBeLessThan(5000);
    expect(settledAt).toBeGreaterThanOrEqual(releasedAt);
    expect(settledAt - startedAt).toBeLessThan(5000);
    const offscreenMeasuredAt = await page.evaluate(() => performance.now());
    expect(offscreenMeasuredAt - startedAt).toBeLessThan(5000);
    const remaining = await page.evaluate(
      (start) => Math.max(0, start + 5250 - performance.now()),
      startedAt,
    );
    await page.waitForTimeout(remaining);
    await expect
      .poll(() => page.evaluate((start) => performance.now() - start, startedAt))
      .toBeGreaterThanOrEqual(5250);
    const afterDeadlineAt = await page.evaluate(() => performance.now()),
      afterDeadline = await geometry(page);
    expect(afterDeadlineAt - startedAt).toBeGreaterThanOrEqual(5250);
    expect(Math.abs(afterDeadline.y - afterWheel.y)).toBeLessThanOrEqual(2);
    await expect(control).toBeFocused();
    expect(setup.read('directory')).toHaveLength(2);
    evidence.stages.push({
      input,
      phases,
      started_at_monotonic: startedAt,
      released_at_monotonic: releasedAt,
      settled_at_monotonic: settledAt,
      offscreen_control: offscreenControl,
      offscreen_measured_at_monotonic: offscreenMeasuredAt,
      deadline_observed_at_monotonic: afterDeadlineAt,
      before_release: afterWheel,
      after,
      after_deadline: afterDeadline,
      locationBefore,
      locationAfter,
      no_extra_fetch: true,
    });
    evidence.screenshots.push(
      await capture(page, info, 'user-reading-not-pulled-to-appended-control.png'),
    );
    await control.scrollIntoViewIfNeeded();
    await visibleControl(page, control);
    evidence.screenshots.push(
      await capture(page, info, 'programmatic-returned-terminal-control.png'),
    );
  });
});

test('deep fresh directory shrinks only to neutral section heading and explicit cold sources keeps priority', async ({
  page,
}, info) => {
  await scenario(page, info, 'whole-section-shrink-and-cold-fragment', async (setup, evidence) => {
    await page.goto(target(), { waitUntil: 'networkidle' });
    await openDirectory(page);
    await append(page, 'directory').click();
    await expect(choices(page)).toHaveCount(21);
    const reading = await trueRead(page, choices(page).last()),
      before = await documentState(page);
    const originalDirectory = await panel(page).locator('.me-directory').elementHandle();
    setup.state.directoryCount = 1;
    setup.state.phase = 'shortened_document';
    const pending = setup.holdNext('overview');
    await page.reload({ waitUntil: 'load' });
    await pending.requested;
    await expect(
      page.locator(`.published-market[data-market-reading-instrument="${A}"] #market-experiment`),
    ).toHaveCount(0);
    pending.release();
    await expect(choices(page)).toHaveCount(1);
    await page.waitForTimeout(5250);
    const after = await geometry(page),
      documentAfter = await documentState(page);
    expect(reading.geometry.offset).toBeGreaterThan(after.section.height);
    expect(Math.abs(after.y - after.h2.expected_y)).toBeLessThanOrEqual(2);
    expect(documentAfter.navigation).toBe('reload');
    expect(documentAfter.id).not.toBe(before.id);
    expect(documentAfter.entry).toBe(before.entry);
    expect(documentAfter.href).toBe(before.href);
    expect(await originalDirectory!.evaluate((node) => node.isConnected).catch(() => false)).toBe(
      false,
    );
    expect(setup.read('directory')).toHaveLength(3);
    expect(new URLSearchParams(setup.read('directory').at(-1)!.query).get('cursor')).toBeNull();
    evidence.screenshots.push(
      await capture(page, info, 'fresh-short-directory-neutral-heading.png'),
    );
    // Create a new native document/entry with a different raw URL and an
    // explicit sources fragment, never inject a locator or navigation type.
    const cold = new URL(page.url()),
      entries = [...cold.searchParams];
    cold.search = '';
    for (const [key, value] of entries.toReversed()) cold.searchParams.append(key, value);
    cold.hash = 'real-sources';
    const sourceGate = setup.holdNext('overview');
    setup.state.phase = 'explicit_cold_sources';
    await page.goto(cold.toString(), { waitUntil: 'load' });
    await sourceGate.requested;
    await expect(
      page.locator(`.published-market[data-market-reading-instrument="${A}"] #real-sources`),
    ).toHaveCount(0);
    sourceGate.release();
    await expect(page.locator('#real-sources')).toBeVisible();
    await page.waitForTimeout(5250);
    const source = await page.locator('#real-sources').evaluate((element) => {
      const box = element.getBoundingClientRect(),
        header = document.querySelector('.site-header')!.getBoundingClientRect(),
        margin = Number.parseFloat(getComputedStyle(element).scrollMarginTop) || 0,
        max = Math.max(0, document.documentElement.scrollHeight - innerHeight),
        requested = box.top + scrollY - Math.max(header.bottom, margin);
      return {
        y: scrollY,
        top: box.top,
        header: header.bottom,
        margin,
        expected_y: Math.max(0, Math.min(requested, max)),
      };
    });
    expect(Math.abs(source.y - source.expected_y)).toBeLessThanOrEqual(2);
    expect(new URL(page.url()).hash).toBe('#real-sources');
    await expect(choices(page)).toHaveCount(1);
    evidence.stages.push({
      old_reading: reading,
      before,
      after,
      documentAfter,
      source,
      cold_document: await documentState(page),
      directory_first_page_only: true,
    });
    evidence.screenshots.push(
      await capture(page, info, 'cold-sources-not-replaced-by-old-query-locator.png'),
    );
  });
});
