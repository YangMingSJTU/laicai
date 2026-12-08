// Closed synthetic HTTP only: no ignored artifacts, source IO or Worker witness.
import { createHash } from 'node:crypto';
import { readFile, readdir, writeFile } from 'node:fs/promises';
import { expect, type Page, type Request, type TestInfo } from '@playwright/test';
import { getOverview } from '../src/market/api';
import { categoryFixture, TEST_COLLECTION_STATUS } from '../src/market/api.test-support';
import { distributionPage } from '../src/market/distributions.test-support';
import { fundCashRefreshFixture } from '../src/market/fund-cash-refresh.test-support';
import { parseFundCashRefresh } from '../src/market/fund-cash-refresh-api';
import { cashYieldFixture } from '../src/market/fund-cash-yield.test-support';
import { parseFundCashYield } from '../src/market/fund-cash-yield-api';
import { fundProfileFixture } from '../src/market/fund-profile.test-support';
import { parseFundProfile } from '../src/market/fund-profile-api';
import { ALERT_COVERAGE } from '../src/platform/alerts-api';
import { testAttention } from '../src/platform/alerts.test-support';
import { monitorFixture } from '../src/platform/incident-monitor.test-support';
import { overviewFixture } from '../src/strategies/overview.test-support';
import { TEMPLATE_FIXTURES } from '../src/strategies/strategy.test-support';
import { OFFLINE_ORIGIN as ORIGIN } from './offline-origin';
import { scanFixture } from './scan-fixtures';

export const ID = 'XSHG:510300';
export const TARGET =
  '/?page=market&market_experiment_scope=real&market_experiment_instrument=XSHG%3A510300&market_observation_scope=real&market_observation_instrument=XSHG%3A510300&market_observation_kind=fixed';
const DIST = new URL('../dist/', import.meta.url);
const hash = (bytes: Buffer | string) => createHash('sha256').update(bytes).digest('hex');
const exact = (url: URL, params: Record<string, string>) =>
  [...url.searchParams].length === Object.keys(params).length &&
  Object.entries(params).every(
    ([key, value]) =>
      url.searchParams.getAll(key).length === 1 && url.searchParams.get(key) === value,
  );

export type CashRefreshScenario =
  | 'scheduled'
  | 'unconfirmed'
  | 'recovery-scheduled'
  | 'recovery-due'
  | 'recovery-consumed';
type Recovery = {
  contract: 'fund-cash-recovery-status/v1';
  state: 'scheduled' | 'due' | 'consumed';
  request_id: string;
  original_attempt_id: string;
  original_attempt_at: string;
  approved_at: string;
  next_attempt_at: string;
  consumed_at: string | null;
  new_attempt_id: string | null;
};
type Refresh = Omit<
  ReturnType<typeof fundCashRefreshFixture>,
  'contract' | 'current_attempt_id' | 'recovery'
> & {
  contract: 'fund-cash-refresh/v2';
  current_attempt_id: string | null;
  recovery: Recovery | null;
};

export function cashRefreshBrowserData(state: CashRefreshScenario) {
  const { overview, response: cash } = cashYieldFixture();
  // The unit fixture intentionally omits HTTP overview admission. This browser
  // fixture closes that separate contract instead of borrowing a strategy seal.
  overview.strategy = null;
  overview.strategy_lagging = overview.strategy_inputs_changed = false;
  overview.quote.previous_close = '5';
  overview.quote.change = overview.quote.change_ratio = '0';
  overview.instrument.name = '闭合合成沪深300 ETF（非真实价格）';
  delete overview.provenance;
  for (const name of ['profile', 'distributions', 'daily_bars', 'research', 'simulation'])
    overview.instrument.capabilities[name] = {
      status: ['research', 'simulation'].includes(name) ? 'disabled' : 'available',
      reason_code: 'SYNTHETIC_BROWSER_ONLY',
      reason: '封闭合成界面验收，不证明来源、研究或交易许可。',
    };
  const recoveryState = state.startsWith('recovery-')
    ? (state.slice('recovery-'.length) as Recovery['state'])
    : null;
  const refresh: Refresh = {
    ...fundCashRefreshFixture(
      recoveryState === 'consumed'
        ? 'in_progress'
        : recoveryState
          ? 'unconfirmed'
          : (state as 'scheduled' | 'unconfirmed'),
    ),
    contract: 'fund-cash-refresh/v2',
    current_attempt_id: null,
    recovery: null,
  };
  if (recoveryState) {
    const consumed = recoveryState === 'consumed';
    refresh.current_attempt_id = consumed ? 'c'.repeat(32) : 'a'.repeat(32);
    refresh.last_attempt_at = consumed ? '2026-10-23T05:59:10Z' : '2026-10-22T05:40:00Z';
    refresh.last_finished_at = refresh.next_attempt_at = null;
    refresh.last_success_at = '2026-10-22T05:00:30Z';
    refresh.recovery = {
      contract: 'fund-cash-recovery-status/v1',
      state: recoveryState,
      request_id: 'b'.repeat(32),
      original_attempt_id: 'a'.repeat(32),
      original_attempt_at: '2026-10-22T05:40:00Z',
      approved_at: recoveryState === 'scheduled' ? '2026-10-23T05:50:00Z' : '2026-10-22T05:50:00Z',
      next_attempt_at:
        recoveryState === 'scheduled' ? '2026-10-23T16:05:00Z' : '2026-10-22T16:05:00Z',
      consumed_at: consumed ? refresh.last_attempt_at : null,
      new_attempt_id: consumed ? 'c'.repeat(32) : null,
    };
  }
  const profile = fundProfileFixture();
  // Operational last-success metadata is a synthetic prior receipt, not a
  // claim that it is the separately admitted cash-yield source receipt.
  parseFundCashRefresh(refresh, ID);
  parseFundCashYield(cash, overview);
  parseFundProfile(profile, ID);
  return { overview, cash, refresh, profile, distributions: distributionPage({ total: 1 }) };
}

type Planned = {
  id: number;
  path: string;
  query: string;
  status: number;
  phase: number;
  sha256: string;
};
type Actual = {
  id: number | null;
  path: string;
  status: number;
  headers: Record<string, string>;
  capture: string;
  size?: number;
  sha256?: string;
  body_file?: string;
};

export async function cashRefreshBrowserFixture(
  page: Page,
  initial: CashRefreshScenario,
  info: TestInfo,
) {
  const value = cashRefreshBrowserData(initial),
    state = { status: 200 },
    fixed = '2026-10-23T06:00:02Z';
  const originalFetch = globalThis.fetch;
  try {
    globalThis.fetch = async () => new Response(JSON.stringify(value.overview), { status: 200 });
    expect((await getOverview(ID)).data_mode).toBe('real');
  } finally {
    globalThis.fetch = originalFetch;
  }
  const assets = new Map<string, string>([
    ['/', hash(await readFile(new URL('index.html', DIST)))],
  ]);
  for (const file of await readdir(new URL('assets/', DIST))) {
    expect(file).toMatch(/^[A-Za-z0-9_-][A-Za-z0-9._-]*$/);
    assets.set(`/assets/${file}`, hash(await readFile(new URL(`assets/${file}`, DIST))));
  }
  const planned: Planned[] = [],
    actual: Actual[] = [],
    rejected: string[] = [],
    errors: string[] = [];
  const pending: Promise<void>[] = [];
  const requests = new Map<Request, Planned>();
  page.on('pageerror', () => errors.push('pageerror'));
  page.on('response', (response) => {
    const url = new URL(response.url());
    if (url.origin !== ORIGIN) return;
    const plan = requests.get(response.request()),
      expected = plan?.sha256 ?? assets.get(url.pathname);
    if (!expected) return;
    const row: Actual = {
      id: plan?.id ?? null,
      path: decodeURIComponent(url.pathname),
      status: response.status(),
      headers: response.headers(),
      capture: 'pending',
    };
    actual.push(row);
    if (!response.ok()) {
      row.capture = 'non_success_headers_only_not_collected';
      return;
    }
    pending.push(
      (async () => {
        try {
          const body = await response.body();
          row.size = body.length;
          row.sha256 = hash(body);
          row.capture = 'actual_body_hashed';
          expect(row.sha256).toBe(expected);
          expect(row.status).toBe(plan?.status ?? 200);
          if (plan) {
            row.body_file = `actual-response-${String(plan.id).padStart(3, '0')}.json`;
            await writeFile(info.outputPath(row.body_file), body, { flag: 'wx' });
          }
        } catch {
          row.capture = 'actual_body_failed';
          errors.push(`body:${row.path}`);
        }
      })(),
    );
  });
  await page.addInitScript((fixed) => {
    const NativeDate = Date,
      now = NativeDate.parse(fixed);
    window.Date = new Proxy(NativeDate, {
      construct: (target, args, newTarget) =>
        Reflect.construct(target, args.length ? args : [now], newTarget),
      apply: () => new NativeDate(now).toString(),
      get: (target, key, receiver) =>
        key === 'now' ? () => now : Reflect.get(target, key, receiver),
    });
    localStorage.clear();
    sessionStorage.clear();
    sessionStorage.setItem('laicai.mode', '"real"');
  }, fixed);
  await page.routeWebSocket('**/*', (socket) => {
    rejected.push('WEBSOCKET');
    socket.close();
  });
  await page.route('**/*', async (route) => {
    const request = route.request(),
      url = new URL(request.url()),
      pathname = decodeURIComponent(url.pathname);
    const reject = async () => {
      rejected.push(`${request.method()} ${url.origin}${pathname}${url.search}`);
      await route.abort('blockedbyclient');
    };
    if (request.method() !== 'GET' || url.origin !== ORIGIN) return reject();
    if (!pathname.startsWith('/api/')) {
      if (
        !assets.has(pathname) ||
        (pathname === '/' ? url.search !== new URL(TARGET, ORIGIN).search : url.search !== '')
      )
        return reject();
      return route.continue();
    }
    let body: unknown,
      status = 200;
    const instrumentPath = `/api/v1/instruments/${ID}`;
    if (pathname === '/api/v1/instruments' && exact(url, {}))
      body = { items: [value.overview.instrument], catalog_source: 'registered_catalog' };
    else if (pathname === '/api/v1/market-categories' && exact(url, {}))
      body = categoryFixture([ID]);
    else if (pathname === '/api/v1/watchlist' && exact(url, {})) body = { items: [], total: 0 };
    else if (pathname === `${instrumentPath}/overview` && exact(url, {})) body = value.overview;
    else if (
      pathname === `${instrumentPath}/cash-yield` &&
      exact(url, { view_context: value.cash.view_context.id })
    )
      body = value.cash;
    else if (pathname === `${instrumentPath}/fund-cash-refresh` && exact(url, {})) {
      status = state.status;
      if (status === 200) parseFundCashRefresh(value.refresh, ID);
      body =
        status === 200
          ? value.refresh
          : {
              detail: {
                code:
                  status === 403
                    ? 'FUND_CASH_SOURCE_DISABLED'
                    : 'FUND_CASH_REFRESH_STORAGE_UNAVAILABLE',
              },
            };
    } else if (pathname === `${instrumentPath}/profile` && exact(url, {})) body = value.profile;
    else if (pathname === `${instrumentPath}/distributions` && exact(url, { limit: '20' }))
      body = value.distributions;
    else if (
      (pathname === `${instrumentPath}/profile-refresh` && exact(url, {})) ||
      (pathname === `${instrumentPath}/bars` &&
        exact(url, { view_context: value.cash.view_context.id, interval: '3m' }))
    ) {
      status = 503;
      body = { detail: { code: 'CLOSED_INDEPENDENT_SERVICE_UNAVAILABLE' } };
    } else if (
      pathname === `${instrumentPath}/observations` &&
      ['3', '20'].some((limit) => exact(url, { view_context: value.cash.view_context.id, limit }))
    ) {
      status = 404;
      body = { detail: { code: 'CLOSED_HISTORY_NOT_REPLAYED' } };
    } else if (pathname === '/api/v1/research/collection-status' && exact(url, {}))
      body = TEST_COLLECTION_STATUS;
    else if (pathname === '/api/v1/strategies/templates' && exact(url, {}))
      body = { items: TEMPLATE_FIXTURES };
    else if (pathname === '/api/v1/strategies/drafts' && exact(url, {})) body = { items: [] };
    else if (
      pathname === '/api/v1/strategies/overview' &&
      exact(url, { scope: 'real', include_archived: 'false', sort: 'published' })
    )
      body = { ...overviewFixture(0), checked_at: fixed, expires_at: '2026-10-23T06:01:02Z' };
    else if (
      pathname === '/api/v1/system/alerts' &&
      exact(url, { scope: 'real', status: 'active', limit: '20' })
    )
      body = {
        scope: 'real',
        checked_at: fixed,
        coverage: [...ALERT_COVERAGE],
        counts: { active: 0, waiting: 0, recovered: 0, closed: 0 },
        attention: testAttention([]),
        filtered_count: 0,
        items: [],
        next_cursor: null,
      };
    else if (pathname === '/api/v1/system/scans' && exact(url, { scope: 'real' }))
      body = scanFixture('real', fixed);
    else if (pathname === '/api/v1/system/incident-monitor' && exact(url, { scope: 'real' }))
      body = monitorFixture('real', fixed, 'disabled');
    else return reject();
    const bytes = JSON.stringify(body),
      call = {
        id: planned.length + 1,
        path: pathname,
        query: url.search,
        status,
        phase: state.status,
        sha256: hash(bytes),
      };
    planned.push(call);
    requests.set(request, call);
    await route.fulfill({
      status,
      contentType: 'application/json',
      headers: { 'Cache-Control': 'no-store' },
      body: bytes,
    });
  });
  return {
    value,
    state,
    planned,
    actual,
    reads: (suffix: string) =>
      planned.filter((row) => row.path === `/api/v1/instruments/${ID}/${suffix}`),
    async finish(info: TestInfo, completed: boolean, observations: unknown[]) {
      for (let previous = -1; previous !== pending.length; ) {
        previous = pending.length;
        await Promise.all(pending);
      }
      await writeFile(
        info.outputPath('closed-replay-proof.json'),
        JSON.stringify(
          {
            evidence_kind: 'closed-synthetic-cash-refresh-browser-contract',
            normal_tcp_browser_chain: false,
            source_collection_or_worker_witness: false,
            accelerated_clock: false,
            browser_fixed_date: fixed,
            synthetic_scenario: initial,
            project: info.project.name,
            viewport: info.project.use.viewport,
            assertions_completed: completed,
            planned,
            actual,
            assets: Object.fromEntries(assets),
            rejected,
            errors,
            observations,
            verdict_authority: 'terminal Playwright runner result, not this proof',
          },
          null,
          2,
        ),
      );
      expect(rejected).toEqual([]);
      expect(errors).toEqual([]);
      for (const plan of planned) {
        const rows = actual.filter((row) => row.id === plan.id);
        expect(rows).toHaveLength(1);
        expect(rows[0].status).toBe(plan.status);
        expect(rows[0].headers['cache-control']).toBe('no-store');
        expect(rows[0].capture).toBe(
          plan.status === 200 ? 'actual_body_hashed' : 'non_success_headers_only_not_collected',
        );
        if (plan.status === 200) {
          expect(rows[0].sha256).toBe(plan.sha256);
          expect(rows[0].body_file).toMatch(/^actual-response-[0-9]+\.json$/);
          const raw = await readFile(info.outputPath(rows[0].body_file!));
          expect(raw.length).toBe(rows[0].size);
          expect(hash(raw)).toBe(rows[0].sha256);
        }
      }
      expect(actual.some((row) => row.path === '/' && row.capture === 'actual_body_hashed')).toBe(
        true,
      );
      expect(
        actual.some((row) => row.path.endsWith('.js') && row.capture === 'actual_body_hashed'),
      ).toBe(true);
    },
  };
}
