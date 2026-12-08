import { readFile } from 'node:fs/promises';
import { extname, resolve, sep } from 'node:path';
import { fileURLToPath } from 'node:url';
import type { Page } from '@playwright/test';
import { jsonResponse, TEST_INSTRUMENT } from '../src/market/api.test-support';
import { fundProfileRefreshFixture } from '../src/market/fund-profile-refresh.test-support';
import { ALERT_COVERAGE } from '../src/platform/alerts-api';
import { testAttention } from '../src/platform/alerts.test-support';
import { monitorFixture } from '../src/platform/incident-monitor.test-support';
import { INPUT_NOW, predictionInputFixture } from '../src/strategies/prediction-input.test-support';
import { createPredictionTestService } from '../src/strategies/prediction.test-support';
import { scanFixture } from './scan-fixtures';

// Every resource is fulfilled or rejected locally: no API, PG, Worker or source IO.
const ORIGIN = 'https://prediction-input.invalid';
const DIST = fileURLToPath(new URL('../dist/', import.meta.url));
const MIME: Record<string, string> = {
  '.html': 'text/html',
  '.js': 'text/javascript',
  '.css': 'text/css',
  '.svg': 'image/svg+xml',
  '.woff2': 'font/woff2',
  '.png': 'image/png',
};

function allowedQuery(url: URL, keys: string[], required: Record<string, string> = {}) {
  return (
    [...url.searchParams.keys()].every(
      (key) => keys.includes(key) && url.searchParams.getAll(key).length === 1,
    ) && Object.entries(required).every(([key, value]) => url.searchParams.get(key) === value)
  );
}

export async function inputPreviewBrowserFixture(
  page: Page,
  { engineering305 = false, target = true }: { engineering305?: boolean; target?: boolean } = {},
) {
  const service = createPredictionTestService();
  // Explicit browser-only synthetic clock, never OS/API/Worker time. Original
  // observation/source timestamps remain unchanged and coherent with this read.
  await page.clock.install({ time: new Date(INPUT_NOW) });
  if (!target) {
    for (const release of [...service.state.releases, ...service.strategies.state.releases])
      release.config.prediction_target = null;
    service.strategies.state.drafts[0].config.prediction_target = null;
  }
  const fixture = predictionInputFixture(service.release);
  const paths = {
    runtime: `/api/v1/strategies/releases/${fixture.release.id}/runtime`,
    observations: `/api/v1/strategies/releases/${fixture.release.id}/observations`,
    preview: `/api/v1/predictions/releases/${fixture.release.id}/input-preview`,
    predictions: `/api/v1/predictions/releases/${fixture.release.id}`,
    draft: `/api/v1/strategies/drafts/${fixture.release.draft_id}`,
  };
  const calls: { path: string; query: string }[] = [],
    rejected: string[] = [],
    errors: string[] = [];
  const state = { failPreview: false, selectionChanges: 0, noObservation: false };
  page.on('pageerror', (error) => errors.push(error.message));
  await page.addInitScript(() => {
    localStorage.clear();
    sessionStorage.clear();
    sessionStorage.setItem('laicai.mode', '"real"');
  });
  const plainPaths = new Set([
    '/api/v1/market-categories',
    '/api/v1/watchlist',
    '/api/v1/strategies/templates',
    '/api/v1/strategies/drafts',
    paths.draft,
    paths.runtime,
    '/api/v1/research/collection-status',
    '/api/v1/research/runs',
    ...['overview', 'profile', 'profile-refresh'].map(
      (name) => `/api/v1/instruments/${TEST_INSTRUMENT.id}/${name}`,
    ),
  ]);
  const staticCss = `<style>html{scrollbar-gutter:${engineering305 ? 'auto' : 'stable'}!important}[data-input-engineering]{position:fixed;bottom:4px;right:4px;z-index:9999;max-width:calc(100% - 8px);font:10px/1.4 sans-serif;color:#526079;background:#f2f5fa;padding:3px 6px;pointer-events:none}</style>`;
  await page.route('**/*', async (route) => {
    const request = route.request(),
      url = new URL(request.url()),
      path = decodeURIComponent(url.pathname);
    const reject = async () => {
      rejected.push(`${request.method()} ${url.origin}${path}?${url.searchParams}`);
      await route.abort('blockedbyclient');
    };
    if (url.origin !== ORIGIN || request.method() !== 'GET') return reject();
    if (!path.startsWith('/api/')) {
      if (path === '/favicon.ico') return route.fulfill({ status: 204, body: '' });
      const relative = path === '/' ? 'index.html' : path.slice(1);
      const file = resolve(DIST, relative);
      if (
        !(relative === 'index.html' || /^assets\/[A-Za-z0-9._-]+$/.test(relative)) ||
        !file.startsWith(`${resolve(DIST)}${sep}`) ||
        !MIME[extname(file)]
      )
        return reject();
      const bytes = await readFile(file);
      return route.fulfill({
        status: 200,
        contentType: MIME[extname(file)],
        body:
          relative === 'index.html'
            ? bytes
                .toString('utf8')
                .replace('</head>', `${staticCss}</head>`)
                .replace(
                  '</body>',
                  `<div data-input-engineering>离线合成输入核对 · ${engineering305 ? '305px内容宽工程，非320视口' : '非真实资料/预测'}</div></body>`,
                )
            : bytes,
      });
    }
    let response: Response;
    if (path === paths.preview) {
      if (
        !allowedQuery(url, ['strategy_observation_id'], {
          strategy_observation_id: fixture.observation.id,
        })
      )
        return reject();
      calls.push({ path, query: url.search });
      if (state.failPreview)
        response = jsonResponse({ detail: { code: 'INPUT_PREVIEW_UNAVAILABLE' } }, 503);
      else if (state.selectionChanges > 0) {
        state.selectionChanges--;
        response = jsonResponse({ detail: { code: 'INPUT_SELECTION_CHANGED' } }, 409);
      } else {
        const now = Date.parse(INPUT_NOW);
        response = jsonResponse({
          ...fixture.preview,
          checked_at: new Date(now).toISOString(),
          expires_at: new Date(now + 60_000).toISOString(),
        });
      }
    } else if (path === `/api/v1/instruments/${TEST_INSTRUMENT.id}/profile-refresh`) {
      if (!allowedQuery(url, [])) return reject();
      response = jsonResponse({
        ...fundProfileRefreshFixture('not_recorded'),
        checked_at: INPUT_NOW,
        expires_at: new Date(Date.parse(INPUT_NOW) + 60_000).toISOString(),
      });
    } else if (path === `/api/v1/instruments/${TEST_INSTRUMENT.id}/distributions`) {
      if (!allowedQuery(url, ['limit'], { limit: '20' })) return reject();
      // Explicit unrelated source-unavailable response, never fabricated distributions.
      response = jsonResponse({ detail: { code: 'FIXTURE_DISTRIBUTIONS_UNAVAILABLE' } }, 503);
    } else if (path === paths.runtime) {
      if (!allowedQuery(url, [])) return reject();
      calls.push({ path, query: url.search });
      response = jsonResponse({
        ...fixture.runtime,
        checked_at: INPUT_NOW,
        latest_observation: state.noObservation ? null : fixture.observation,
      });
    } else if (path.startsWith('/api/v1/system/')) {
      if (
        ![
          '/api/v1/system/alerts',
          '/api/v1/system/scans',
          '/api/v1/system/incident-monitor',
        ].includes(path) ||
        !allowedQuery(url, path.endsWith('/alerts') ? ['scope', 'status', 'limit'] : ['scope']) ||
        !['real', 'fixture'].includes(url.searchParams.get('scope') ?? '')
      )
        return reject();
      const scope = url.searchParams.get('scope') as 'real' | 'fixture',
        now = INPUT_NOW;
      response = jsonResponse(
        path.endsWith('/alerts')
          ? {
              scope,
              checked_at: now,
              coverage: [...ALERT_COVERAGE],
              counts: { active: 0, waiting: 0, recovered: 0, closed: 0 },
              attention: testAttention([]),
              filtered_count: 0,
              items: [],
              next_cursor: null,
            }
          : path.endsWith('/scans')
            ? scanFixture(scope, now)
            : monitorFixture(scope, now),
      );
    } else {
      const accepted = plainPaths.has(path)
        ? allowedQuery(url, [])
        : path === '/api/v1/instruments'
          ? allowedQuery(url, ['q'])
          : path === '/api/v1/strategies/releases'
            ? allowedQuery(url, ['draft_id', 'include_archived'], {
                draft_id: fixture.release.draft_id,
                include_archived: 'true',
              })
            : path === paths.observations
              ? allowedQuery(url, ['limit', 'context', 'cursor'])
              : path === paths.predictions
                ? allowedQuery(url, ['scope', 'limit', 'context', 'cursor'])
                : path === '/api/v1/backtests/datasets'
                  ? allowedQuery(url, ['instrument_id'])
                  : path === '/api/v1/backtests/runs'
                    ? allowedQuery(url, ['release_id', 'limit'])
                    : path === `/api/v1/instruments/${TEST_INSTRUMENT.id}/bars`
                      ? allowedQuery(url, ['interval', 'limit', 'view_context', 'cursor'])
                      : path === `/api/v1/instruments/${TEST_INSTRUMENT.id}/observations`
                        ? allowedQuery(url, ['limit', 'view_context', 'cursor'])
                        : false;
      if (!accepted) return reject();
      response = await service.fetch(url.href, { method: 'GET' });
    }
    await route.fulfill({
      status: response.status,
      headers: { 'cache-control': 'no-store', ...Object.fromEntries(response.headers) },
      body: await response.text(),
    });
  });
  return {
    ...fixture,
    paths,
    calls,
    rejected,
    errors,
    state,
    service,
    url: `${ORIGIN}/?page=strategies`,
  };
}
