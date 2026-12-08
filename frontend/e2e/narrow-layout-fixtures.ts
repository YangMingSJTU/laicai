import { readFile } from 'node:fs/promises';
import { extname, resolve, sep } from 'node:path';
import { fileURLToPath } from 'node:url';
import type { Page } from '@playwright/test';
import { parseAccount } from '../src/execution/accounts-api';
import { registeredAccountFixture } from '../src/execution/accounts.test-support';
import { comparisonService } from '../src/execution/comparison.test-support';
import { categoryFixture, jsonResponse } from '../src/market/api.test-support';
import { createPublishedTestService, publishedFixture } from '../src/market/published.test-support';
import {
  STOCK_TEST_INSTRUMENT,
  stockEmptyOverview,
  stockProfileFixture,
} from '../src/market/stock-profile.test-support';
import { stockProfileRefreshFixture } from '../src/market/stock-profile-refresh.test-support';
import { ALERT_COVERAGE } from '../src/platform/alerts-api';
import { testAttention } from '../src/platform/alerts.test-support';
import { monitorFixture } from '../src/platform/incident-monitor.test-support';
import { scanFixture } from './scan-fixtures';

// Synthetic layout contracts only. No captured PG artifacts, API, DB or source IO.
export const NARROW_ORIGIN = 'https://narrow-layout.invalid';
const DIST = fileURLToPath(new URL('../dist/', import.meta.url));
const ACCOUNT_ID = '31000000-0000-4000-8000-000000000305';
const ETF_ID = 'TEST:NARROW_LAYOUT_ETF';
const STOCK_PATH = '/api/v1/instruments/XSHG:600519';
const MIME: Record<string, string> = {
  '.html': 'text/html',
  '.js': 'text/javascript',
  '.css': 'text/css',
  '.svg': 'image/svg+xml',
  '.woff2': 'font/woff2',
  '.png': 'image/png',
};
export type NarrowSurface = 'stock' | 'etf' | 'account';
export const NARROW_VIEWPORTS = [
  { width: 320, height: 844, equivalent305: false },
  { width: 390, height: 844, equivalent305: false },
  { width: 1024, height: 768, equivalent305: false },
  { width: 1440, height: 900, equivalent305: false },
  // Explicit content-width engineering companion, NEVER called a 320px viewport.
  { width: 305, height: 844, equivalent305: true },
] as const;

function queryAllowed(url: URL, allowed: string[], required: Record<string, string> = {}) {
  return (
    [...url.searchParams.keys()].every(
      (key) => allowed.includes(key) && url.searchParams.getAll(key).length === 1,
    ) && Object.entries(required).every(([key, value]) => url.searchParams.get(key) === value)
  );
}

export async function narrowLayoutFixture(
  page: Page,
  surface: NarrowSurface,
  equivalent305: boolean,
  distRoot = DIST,
  provenanceInFlow = false,
) {
  const stock = stockProfileFixture();
  const etf = publishedFixture(ETF_ID, 'e'.repeat(64));
  const market = createPublishedTestService([etf]);
  const candidate = registeredAccountFixture(ACCOUNT_ID);
  // Legal TEST-only large-money stress, consistent with the existing -10010 fill
  // and 5000 reservation. All values remain decimal strings, not live balances.
  candidate.name = 'TEST · 窄屏大金额与长版本布局夹具';
  candidate.initial_cash = '1000000000000.00';
  candidate.cash = '999999989990.00';
  candidate.available_cash = '999999984990.00';
  // Match the full-length TEST holding identity that exposed the 305px overflow.
  const previousInstrument = candidate.instrument_id;
  candidate.instrument_id = 'TEST:WORKER_DIV_0123456789ABCDEF01234';
  for (const row of [...candidate.positions, ...candidate.orders, ...candidate.events])
    if (row.instrument_id === previousInstrument) row.instrument_id = candidate.instrument_id;
  const account = parseAccount(candidate, 'fixture', ACCOUNT_ID);
  const accounts = comparisonService([account]);
  const reportId = [...accounts.comparison.reports.keys()][0];
  const accountPath = `/api/v1/simulations/accounts/${ACCOUNT_ID}`;
  const calls: { method: string; path: string; query: [string, string][] }[] = [];
  const rejected: string[] = [],
    errors: string[] = [];
  page.on('pageerror', (error) => errors.push(error.message));
  await page.addInitScript(() => {
    sessionStorage.clear();
    localStorage.clear();
    sessionStorage.setItem('laicai.mode', '"real"');
  });
  const engineering = `<style data-narrow-layout-engineering>html{scrollbar-gutter:${equivalent305 ? 'auto' : 'stable'}!important}[data-narrow-layout-provenance]{position:${provenanceInFlow ? 'static' : 'fixed'};right:6px;bottom:6px;z-index:9999;max-width:calc(100% - 12px);padding:3px 6px;font:10px/1.5 sans-serif;color:#526079;background:#f2f5fa;border:1px solid #dfe6ef;pointer-events:none}</style>`;
  const provenance = `<div data-narrow-layout-provenance aria-hidden="true">离线合成布局夹具 · ${equivalent305 ? '305px内容宽等价工程，非320视口' : 'stable gutter工程条件，实际占宽另测'}</div>`;
  // Every request is fulfilled or rejected here; there is no route.continue().
  await page.route('**/*', async (route) => {
    const request = route.request(),
      url = new URL(request.url());
    const path = decodeURIComponent(url.pathname);
    if (url.origin !== NARROW_ORIGIN || request.method() !== 'GET' || path.startsWith('/api')) {
      rejected.push(`${request.method()} ${url.origin}${path}`);
      await route.abort('blockedbyclient');
      return;
    }
    if (path === '/favicon.ico') {
      await route.fulfill({ status: 204, body: '' });
      return;
    }
    const relative = path === '/' ? 'index.html' : path.slice(1);
    const asset = resolve(distRoot, relative);
    if (
      !(relative === 'index.html' || /^assets\/[A-Za-z0-9._-]+$/.test(relative)) ||
      !asset.startsWith(`${resolve(distRoot)}${sep}`) ||
      !MIME[extname(asset)]
    ) {
      rejected.push(`asset ${path}`);
      await route.abort('blockedbyclient');
      return;
    }
    const bytes = await readFile(asset);
    const body =
      relative === 'index.html'
        ? bytes
            .toString('utf8')
            .replace('</head>', `${engineering}</head>`)
            .replace('</body>', `${provenance}</body>`)
        : bytes;
    await route.fulfill({ status: 200, contentType: MIME[extname(asset)], body });
  });
  const systemPaths = new Set([
    '/api/v1/system/alerts',
    '/api/v1/system/scans',
    '/api/v1/system/incident-monitor',
  ]);
  const shellPaths = new Set([
    '/api/v1/market-categories',
    '/api/v1/instruments',
    '/api/v1/watchlist',
  ]);
  const stockPaths = new Set(
    ['overview', 'stock-profile', 'stock-profile-refresh'].map((name) => `${STOCK_PATH}/${name}`),
  );
  const etfPaths = new Set([
    ...['overview', 'bars', 'profile', 'distributions', 'observations'].map(
      (name) => `/api/v1/instruments/${ETF_ID}/${name}`,
    ),
    '/api/v1/research/collection-status',
    '/api/v1/research/runs',
  ]);
  const accountPaths = new Set([
    '/api/v1/simulations/accounts',
    accountPath,
    ...[
      'benchmark',
      'decisions',
      'corporate-actions',
      'valuation-reports',
      'comparison-reports',
      `comparison-reports/${reportId}`,
    ].map((name) => `${accountPath}/${name}`),
  ]);
  await page.route('**/api/**', async (route) => {
    const request = route.request(),
      url = new URL(request.url());
    const path = decodeURIComponent(url.pathname);
    const approved =
      systemPaths.has(path) ||
      shellPaths.has(path) ||
      (surface === 'stock' && stockPaths.has(path)) ||
      // App's read-only market hooks also mount while the account workspace
      // loads. Fulfil this exact synthetic set, never let it reach an API.
      ((surface === 'etf' || surface === 'account') && etfPaths.has(path)) ||
      (surface === 'account' && accountPaths.has(path));
    const reject = async () => {
      rejected.push(`${request.method()} ${url.origin}${path}?${url.searchParams}`);
      await route.abort('blockedbyclient');
    };
    if (url.origin !== NARROW_ORIGIN || request.method() !== 'GET' || !approved) return reject();
    calls.push({ method: request.method(), path, query: [...url.searchParams] });
    const now = new Date().toISOString();
    let response: Response;
    if (systemPaths.has(path)) {
      const scope = url.searchParams.get('scope');
      if (
        !['real', 'fixture'].includes(scope ?? '') ||
        !queryAllowed(
          url,
          path.endsWith('/alerts') ? ['scope', 'status', 'limit'] : ['scope'],
          path.endsWith('/alerts') ? { status: 'active', limit: '20' } : {},
        )
      )
        return reject();
      const value = scope as 'real' | 'fixture';
      response = jsonResponse(
        path.endsWith('/alerts')
          ? {
              scope: value,
              checked_at: now,
              coverage: [...ALERT_COVERAGE],
              counts: { active: 0, waiting: 0, recovered: 0, closed: 0 },
              attention: testAttention([]),
              filtered_count: 0,
              items: [],
              next_cursor: null,
            }
          : path.endsWith('/scans')
            ? scanFixture(value, now)
            : monitorFixture(value, now),
      );
    } else if (shellPaths.has(path)) {
      if (!queryAllowed(url, path === '/api/v1/instruments' ? ['q'] : [])) return reject();
      const instrument =
        surface === 'stock' ? structuredClone(STOCK_TEST_INSTRUMENT) : etf.instrument;
      if (surface === 'stock') instrument.name = '工程夹具 · 股票资料布局（非当前实采）';
      response = jsonResponse(
        path.endsWith('/watchlist')
          ? { items: [], total: 0 }
          : path.endsWith('/market-categories')
            ? categoryFixture([instrument.id])
            : { items: [instrument], catalog_source: 'registered_catalog' },
      );
    } else if (stockPaths.has(path)) {
      if (!queryAllowed(url, [])) return reject();
      if (path.endsWith('/overview')) response = jsonResponse(stockEmptyOverview());
      else if (path.endsWith('/stock-profile')) response = jsonResponse(stock);
      else {
        const refresh = stockProfileRefreshFixture('not_recorded');
        refresh.checked_at = now;
        refresh.expires_at = new Date(Date.parse(now) + 60_000).toISOString();
        response = jsonResponse(refresh);
      }
    } else if (accountPaths.has(path)) {
      if (
        !queryAllowed(
          url,
          path === '/api/v1/simulations/accounts'
            ? ['scope', 'include_archived', 'limit', 'context', 'cursor']
            : ['scope', 'limit', 'cursor', 'start_at', 'end_at'],
          { scope: 'fixture' },
        )
      )
        return reject();
      response = await accounts.fetch(url.href, { method: 'GET' });
    } else {
      if (!queryAllowed(url, ['view_context', 'interval', 'limit', 'cursor'])) return reject();
      response = await market.fetch(url.href);
    }
    await route.fulfill({
      status: response.status,
      headers: Object.fromEntries(response.headers),
      body: Buffer.from(await response.arrayBuffer()),
    });
  });
  const url =
    surface === 'account'
      ? `${NARROW_ORIGIN}/?page=simulation&simulation_scope=fixture&account=${ACCOUNT_ID}`
      : `${NARROW_ORIGIN}/?page=market`;
  return { url, account, stock, etf, calls, rejected, errors };
}

export type NarrowFixture = Awaited<ReturnType<typeof narrowLayoutFixture>>;
