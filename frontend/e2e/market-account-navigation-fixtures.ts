import { expect, type Page } from '@playwright/test';
import { parseAccount, type AccountDetail } from '../src/execution/accounts-api';
import { accountFixture } from '../src/execution/accounts.test-support';
import {
  comparisonHistory,
  comparisonRangeReport,
  comparisonReport,
  comparisonService,
} from '../src/execution/comparison.test-support';
import { jsonResponse } from '../src/market/api.test-support';
import { createPublishedTestService, publishedFixture } from '../src/market/published.test-support';
import type {
  MarketExperimentChoice,
  MarketExperimentDirectory,
  MarketExperimentReports,
  MarketExperimentSummary,
} from '../src/market/market-experiment-api';
import { ALERT_COVERAGE } from '../src/platform/alerts-api';
import { testAttention } from '../src/platform/alerts.test-support';
import { monitorFixture } from '../src/platform/incident-monitor.test-support';
import { scanFixture } from './scan-fixtures';
import { OFFLINE_ORIGIN } from './offline-origin';

// Closed synthetic HTTP contracts only: no backend, database, provider or writes.
export const NAV_ORIGIN =
  process.env.LAICAI_DEFERRED_WORKSPACE_REGRESSION_E2E === '1'
    ? OFFLINE_ORIGIN
    : 'http://127.0.0.1:5173';
export const NAV_INSTRUMENT = 'TEST:ACCOUNT_NAVIGATION';
export const NAV_ACCOUNT = '31000000-0000-4000-8000-000000000051';
export const NAV_OTHER = '31000000-0000-4000-8000-000000000001';
export const NAV_RELEASE = '11000000-0000-4000-8000-000000000001';
export const NAV_CURRENT = 'a'.repeat(64);
export const NAV_HISTORY = 'b'.repeat(64);
export const NAV_OTHER_CURRENT = 'c'.repeat(64);
const CHECKED = '2026-10-19T08:00:00.000001Z';

function account(id: string, currency: string, name: string): AccountDetail {
  const value = accountFixture(id);
  value.release_id = value.strategy_release.id = NAV_RELEASE;
  value.instrument_id = NAV_INSTRUMENT;
  value.currency = value.rules.currency = currency;
  value.name = name;
  for (const entry of [...value.positions, ...value.orders]) entry.instrument_id = NAV_INSTRUMENT;
  for (const entry of value.events) if (entry.instrument_id) entry.instrument_id = NAV_INSTRUMENT;
  if (id === NAV_ACCOUNT) {
    value.cash = '12345';
    value.available_cash = '7345';
  } else if (id === NAV_OTHER) {
    value.cash = '98765';
    value.available_cash = '93765';
  }
  // Fail in the fixture itself if production's complete account parser changes.
  return parseAccount(value, 'fixture', id);
}

export function navigationData() {
  const accounts = Array.from({ length: 51 }, (_, index) => {
    const id = `31000000-0000-4000-8000-${String(index + 1).padStart(12, '0')}`;
    return account(
      id,
      index === 0 ? 'USD' : 'CNY',
      id === NAV_ACCOUNT
        ? '账户 A · 精确人民币账本'
        : id === NAV_OTHER
          ? '账户 B · 同发布美元账本'
          : `未选账户 ${index + 1}`,
    );
  });
  const selected = accounts.find((entry) => entry.id === NAV_ACCOUNT)!;
  const other = accounts[0];
  const historical = comparisonReport(selected, { reportId: NAV_HISTORY });
  const current = comparisonReport(selected, { reportId: NAV_CURRENT });
  const otherCurrent = comparisonReport(other, {
    reportId: NAV_OTHER_CURRENT,
    pairId: 'e'.repeat(64),
  });
  return { accounts, selected, other, historical, current, otherCurrent };
}

export function marketAccountUrl(options: { archived?: boolean; history?: boolean } = {}) {
  const data = navigationData();
  const url = new URL('/?page=market', NAV_ORIGIN);
  for (const [key, value] of Object.entries({
    scope: 'fixture',
    instrument: NAV_INSTRUMENT,
    account: NAV_ACCOUNT,
    release: NAV_RELEASE,
    archived: String(options.archived ?? false),
  }))
    url.searchParams.set(`market_experiment_${key}`, value);
  if (options.history) {
    url.searchParams.set('market_experiment_report', NAV_HISTORY);
    url.searchParams.set('market_experiment_start', data.historical.points[1].as_of);
    url.searchParams.set('market_experiment_end', data.historical.end_at);
  }
  return url.pathname + url.search;
}

export function exactAccountUrl() {
  const url = new URL(marketAccountUrl({ history: true }), NAV_ORIGIN);
  url.searchParams.set('page', 'simulation');
  url.searchParams.set('account', NAV_ACCOUNT);
  url.searchParams.set('simulation_scope', 'fixture');
  url.searchParams.set('account_release', NAV_RELEASE);
  url.searchParams.set('account_instrument', NAV_INSTRUMENT);
  url.searchParams.set('account_from', 'market');
  return url.pathname + url.search;
}

type DetailFailure = null | 403 | 404 | 'invalid' | 'release' | 'instrument' | 'id' | 'mode';

export async function navigationRoutes(page: Page, origin = NAV_ORIGIN) {
  const data = navigationData();
  const accounts = comparisonService(data.accounts);
  const baseline = accounts.benchmark.reports.get(NAV_ACCOUNT)!;
  if (baseline.status === 'linked') baseline.pair.id = data.current.pair_id;
  const otherBaseline = accounts.benchmark.reports.get(NAV_OTHER)!;
  if (otherBaseline.status === 'linked') otherBaseline.pair.id = data.otherCurrent.pair_id;
  accounts.comparison.histories.set(
    NAV_ACCOUNT,
    comparisonHistory(data.selected, [data.historical, data.current], {
      currentReportId: NAV_CURRENT,
      latestReportId: NAV_HISTORY,
    }),
  );
  accounts.comparison.reports.set(NAV_CURRENT, data.current);
  accounts.comparison.reports.set(NAV_HISTORY, data.historical);
  accounts.comparison.histories.set(NAV_OTHER, comparisonHistory(data.other, [data.otherCurrent]));
  accounts.comparison.reports.set(NAV_OTHER_CURRENT, data.otherCurrent);
  const market = createPublishedTestService([publishedFixture(NAV_INSTRUMENT, 'd'.repeat(64))]);
  const behavior = {
    detailFailure: null as DetailFailure,
    listFailure: false,
    marketPending: false,
    summaryFailure: false,
  };
  const calls: { path: string; params: [string, string][]; method: string }[] = [];
  const rejected: string[] = [];
  const errors: string[] = [];
  const marketPaths = new Set([
    '/api/v1/market-categories',
    '/api/v1/instruments',
    '/api/v1/watchlist',
    '/api/v1/research/collection-status',
    '/api/v1/research/runs',
    ...['overview', 'bars', 'profile', 'distributions', 'observations'].map(
      (suffix) => `/api/v1/instruments/${NAV_INSTRUMENT}/${suffix}`,
    ),
  ]);
  const keys = (url: URL, allowed: string[], required: Record<string, string> = {}) => {
    expect([...url.searchParams.keys()].every((key) => allowed.includes(key))).toBe(true);
    for (const key of url.searchParams.keys()) expect(url.searchParams.getAll(key)).toHaveLength(1);
    for (const [key, value] of Object.entries(required))
      expect(url.searchParams.get(key)).toBe(value);
  };
  const choice = (value: AccountDetail): MarketExperimentChoice => ({
    account_id: value.id,
    name: value.name,
    instrument_id: value.instrument_id,
    scope: 'fixture',
    currency: value.currency,
    created_at: value.created_at,
    archived: value.archived,
    release_archived: false,
    release: value.strategy_release,
  });
  page.on('pageerror', (error) => errors.push(error.message));
  await page.addInitScript(() => sessionStorage.setItem('laicai.mode', JSON.stringify('real')));
  await page.route('**/*', async (route) => {
    const request = route.request();
    const url = new URL(request.url());
    const path = decodeURIComponent(url.pathname);
    const api = path === '/api' || path.startsWith('/api/');
    if (!api && url.origin === origin && request.method() === 'GET') {
      await route.continue();
      return;
    }
    if (url.origin !== origin || request.method() !== 'GET' || !api) {
      rejected.push(`${request.method()} ${path}`);
      await route.abort('blockedbyclient');
      return;
    }
    calls.push({ path, params: [...url.searchParams], method: request.method() });
    let response: Response;
    if (path === '/api/v1/system/incident-monitor' || path === '/api/v1/system/scans') {
      keys(url, ['scope']);
      const scope = url.searchParams.get('scope');
      expect(['real', 'fixture']).toContain(scope);
      response = jsonResponse(
        path.endsWith('/scans')
          ? scanFixture(scope as 'real' | 'fixture', CHECKED)
          : monitorFixture(scope as 'real' | 'fixture', CHECKED),
      );
    } else if (path === '/api/v1/system/alerts') {
      keys(url, ['scope', 'status', 'limit'], { status: 'active', limit: '20' });
      const scope = url.searchParams.get('scope');
      expect(['real', 'fixture']).toContain(scope);
      response = jsonResponse({
        scope,
        checked_at: CHECKED,
        coverage: [...ALERT_COVERAGE],
        counts: { active: 0, waiting: 0, recovered: 0, closed: 0 },
        attention: testAttention([]),
        filtered_count: 0,
        items: [],
        next_cursor: null,
      });
    } else if (path.startsWith('/api/v1/market-experiments')) {
      const suffix = path.slice('/api/v1/market-experiments'.length);
      keys(
        url,
        suffix === ''
          ? ['instrument_id', 'scope', 'include_archived', 'limit', 'context', 'cursor']
          : suffix.endsWith('/reports')
            ? [
                'instrument_id',
                'scope',
                'include_archived',
                'release_id',
                'limit',
                'context',
                'cursor',
              ]
            : [
                'instrument_id',
                'scope',
                'include_archived',
                'release_id',
                'report_id',
                'start_at',
                'end_at',
              ],
        { instrument_id: NAV_INSTRUMENT, scope: 'fixture' },
      );
      const archived = url.searchParams.get('include_archived') === 'true';
      expect(['true', 'false']).toContain(url.searchParams.get('include_archived'));
      if (suffix === '') {
        expect(url.searchParams.get('limit')).toBe('20');
        response = jsonResponse({
          contract: 'market-experiment-directory/v1',
          scope: 'fixture',
          instrument_id: NAV_INSTRUMENT,
          include_archived: archived,
          checked_at: CHECKED,
          simulation_enabled: false,
          items: [data.selected, data.other]
            .filter((entry) => archived || !entry.archived)
            .map(choice),
          total_count: data.selected.archived && !archived ? 1 : 2,
          context: `navigation-directory-${archived}`,
          next_cursor: null,
        } satisfies MarketExperimentDirectory);
      } else {
        expect([`/${NAV_ACCOUNT}`, `/${NAV_ACCOUNT}/reports`]).toContain(suffix);
        expect(url.searchParams.get('release_id')).toBe(NAV_RELEASE);
        if (data.selected.archived) expect(archived).toBe(true);
        if (suffix.endsWith('/reports')) {
          expect(url.searchParams.get('limit')).toBe('20');
          response = jsonResponse({
            contract: 'market-experiment-reports/v1',
            scope: 'fixture',
            instrument_id: NAV_INSTRUMENT,
            account_id: NAV_ACCOUNT,
            release_id: NAV_RELEASE,
            pair_id: data.current.pair_id,
            checked_at: CHECKED,
            items: [data.historical, data.current].map(
              ({ report_id, start_at, end_at, known_at, published_at, status }) => ({
                report_id,
                start_at,
                end_at,
                known_at,
                published_at,
                status,
              }),
            ),
            total_count: 2,
            context: 'navigation-reports',
            next_cursor: null,
          } satisfies MarketExperimentReports);
        } else {
          const fixed = url.searchParams.get('report_id');
          expect([null, NAV_CURRENT, NAV_HISTORY]).toContain(fixed);
          let report =
            behavior.marketPending && !fixed
              ? null
              : fixed === NAV_HISTORY
                ? data.historical
                : data.current;
          if (url.searchParams.has('start_at')) {
            expect(fixed).not.toBeNull();
            report = comparisonRangeReport(report!, {
              start_at: url.searchParams.get('start_at')!,
              end_at: url.searchParams.get('end_at')!,
            });
          }
          const summary: MarketExperimentSummary = {
            contract: 'market-experiment-summary/v1',
            scope: 'fixture',
            instrument_id: NAV_INSTRUMENT,
            checked_at: CHECKED,
            account: {
              ...choice(data.selected),
              initial_cash: data.selected.initial_cash,
              binding_hash: data.selected.binding_hash,
              revision: data.selected.revision!,
              state_hash: data.selected.state_hash,
            },
            pair_id: data.current.pair_id,
            current_status: behavior.marketPending ? 'pending' : 'ready',
            current_report_id: behavior.marketPending ? null : NAV_CURRENT,
            report_selection: fixed ? 'fixed' : 'current',
            report,
            max_drawdown: {
              basis: 'selected_report_points',
              strategy: report ? '0' : null,
              benchmark: report ? '0' : null,
              reasons: report ? [] : ['REPORT_UNAVAILABLE'],
            },
            missing_reason: report ? null : 'COMPARISON_PENDING',
          };
          response = behavior.summaryFailure
            ? jsonResponse({ detail: { code: 'PRIVATE_REFUSAL' } }, 403)
            : jsonResponse(summary);
        }
      }
    } else if (path === '/api/v1/simulations/accounts') {
      keys(url, ['scope', 'include_archived', 'limit', 'context', 'cursor'], {
        scope: 'fixture',
        limit: '50',
      });
      expect(url.searchParams.get('context')).not.toBe('old-account-context');
      response = behavior.listFailure
        ? jsonResponse({ detail: { code: 'DIRECTORY_UNAVAILABLE' } }, 503)
        : await accounts.fetch(request.url(), { method: 'GET' });
    } else if (path.startsWith('/api/v1/simulations/accounts/')) {
      const match = /^\/api\/v1\/simulations\/accounts\/([^/]+)(.*)$/.exec(path)!;
      const accountId = match[1];
      const suffix = match[2];
      expect([NAV_ACCOUNT, NAV_OTHER]).toContain(accountId);
      const allowed = [
        '',
        '/benchmark',
        '/comparison-reports',
        `/comparison-reports/${accountId === NAV_ACCOUNT ? NAV_CURRENT : NAV_OTHER_CURRENT}`,
        '/valuation-reports',
        '/corporate-actions',
        '/decisions',
      ];
      expect(allowed).toContain(suffix);
      keys(
        url,
        suffix === '/decisions'
          ? ['scope', 'limit', 'cursor']
          : suffix === '/valuation-reports'
            ? ['scope', 'limit', 'cursor']
            : suffix === '/comparison-reports'
              ? ['scope', 'limit', 'cursor']
              : ['scope'],
        { scope: 'fixture' },
      );
      if (accountId === NAV_ACCOUNT && suffix === '' && behavior.detailFailure) {
        const value = structuredClone(data.selected);
        if (behavior.detailFailure === 'release')
          value.release_id = value.strategy_release.id = '11000000-0000-4000-8000-000000000099';
        if (behavior.detailFailure === 'instrument') {
          value.instrument_id = 'TEST:WRONG_ACCOUNT_NAVIGATION';
          for (const entry of [...value.positions, ...value.orders])
            entry.instrument_id = value.instrument_id;
          for (const entry of value.events)
            if (entry.instrument_id) entry.instrument_id = value.instrument_id;
        }
        if (behavior.detailFailure === 'id') value.id = NAV_OTHER;
        if (behavior.detailFailure === 'mode') value.data_mode = 'real';
        response = jsonResponse(
          typeof behavior.detailFailure === 'number'
            ? { detail: { message: 'PRIVATE_ACCOUNT_NAVIGATION_BODY' } }
            : behavior.detailFailure === 'invalid'
              ? {}
              : value,
          typeof behavior.detailFailure === 'number' ? behavior.detailFailure : 200,
        );
      } else response = await accounts.fetch(request.url(), { method: 'GET' });
    } else if (marketPaths.has(path)) {
      keys(url, ['q', 'category_id', 'view_context', 'interval', 'limit']);
      response = await market.fetch(request.url());
    } else {
      rejected.push(`${request.method()} ${path}`);
      await route.abort('blockedbyclient');
      return;
    }
    await route.fulfill({
      status: response.status,
      headers: Object.fromEntries(response.headers),
      body: Buffer.from(await response.arrayBuffer()),
    });
  });
  return { data, behavior, calls, rejected, errors };
}

export function cleanNavigation(network: Awaited<ReturnType<typeof navigationRoutes>>) {
  expect(network.rejected).toEqual([]);
  expect(network.errors).toEqual([]);
  expect(network.calls.every((call) => call.method === 'GET')).toBe(true);
}
