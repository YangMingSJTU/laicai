import { openAdvancedTools } from './advanced-tools';
import { createHash } from 'node:crypto';
import { readFile, readdir, writeFile } from 'node:fs/promises';
import { expect, test, type Page, type Request, type TestInfo } from '@playwright/test';
import { categoryFixture } from '../src/market/api.test-support';
import { createStrategyTestService } from '../src/strategies/strategy.test-support';
import { ALERT_COVERAGE } from '../src/platform/alerts-api';
import { testAttention } from '../src/platform/alerts.test-support';
import { monitorFixture } from '../src/platform/incident-monitor.test-support';
import { scanFixture } from './scan-fixtures';

test.skip(
  process.env.LAICAI_DEFERRED_WORKSPACE_LOADING_E2E !== '1',
  'Explicit built loading opt-in required',
);
const ORIGIN = 'http://127.0.0.1:4184';
const DIST = new URL('../dist/', import.meta.url);
const prefixes = [
  'StrategyWorkspace',
  'SimulationWorkspace',
  'ReleaseFocus',
  'PredictionFocus',
  'MarketRuleFocus',
] as const;
type Kind = (typeof prefixes)[number];
const hash = (value: Buffer | string) => createHash('sha256').update(value).digest('hex');
type Received = {
  id: number;
  path: string;
  query: string;
  method: string;
  requested_at: string;
  status: number | null;
  received_at: string | null;
  failed: boolean;
  body_capture: 'pending' | 'actual_bytes' | 'not_requested_non_success' | 'failed';
  sha256: string | null;
  raw_base64: string | null;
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
async function setup(page: Page, target: Kind, behavior: 'hold' | '404', documentUrl: string) {
  const assets: Record<string, string> = {};
  for (const name of (await readdir(new URL('assets/', DIST))).sort())
    assets[`/assets/${name}`] = hash(await readFile(new URL(`assets/${name}`, DIST)));
  assets['/'] = hash(await readFile(new URL('index.html', DIST)));
  const chunks = Object.fromEntries(
    prefixes.map((prefix) => {
      const matches = Object.keys(assets).filter((name) =>
        new RegExp(`^/assets/${prefix}-[A-Za-z0-9_-]+\\.js$`).test(name),
      );
      expect(matches, `one real emitted ${prefix} chunk required`).toHaveLength(1);
      return [prefix, matches[0]];
    }),
  ) as Record<Kind, string>;
  const manifest = { contract: 'deferred-workspace-bundle/v1', api_origin: ORIGIN, assets, chunks };
  const requests: Received[] = [],
    rejected: string[] = [],
    errors: string[] = [];
  const planned: { path: string; query: string; status: number; sha256: string }[] = [];
  const requestMap = new Map<Request, Received>();
  const pending: Promise<void>[] = [];
  const service = createStrategyTestService();
  let release!: () => void;
  const gate = new Promise<void>((resolve) => {
    release = resolve;
  });
  page.on('request', (request) => {
    const url = new URL(request.url());
    const row: Received = {
      id: requests.length + 1,
      path: url.pathname,
      query: url.search,
      method: request.method(),
      requested_at: new Date().toISOString(),
      status: null,
      received_at: null,
      failed: false,
      body_capture: 'pending',
      sha256: null,
      raw_base64: null,
    };
    requests.push(row);
    requestMap.set(request, row);
  });
  page.on('requestfailed', (request) => {
    const row = requestMap.get(request);
    if (row) row.failed = true;
  });
  page.on('pageerror', () => errors.push('pageerror'));
  page.on('response', (response) => {
    const work = (async () => {
      const row = requestMap.get(response.request());
      if (!row) {
        errors.push('response_without_request');
        return;
      }
      row.status = response.status();
      row.received_at = new Date().toISOString();
      if (row.status !== 200) {
        row.body_capture = 'not_requested_non_success';
        return;
      }
      try {
        const bytes = await response.body();
        if (!bytes.length || bytes.length > 4 * 1024 * 1024) throw new Error('BODY_LIMIT');
        row.sha256 = hash(bytes);
        row.raw_base64 = bytes.toString('base64');
        row.body_capture = 'actual_bytes';
        if (!row.path.startsWith('/api/')) expect(row.sha256).toBe(assets[row.path]);
      } catch {
        row.body_capture = 'failed';
        errors.push(`successful_body_failed:${row.id}`);
      }
    })();
    pending.push(work);
  });
  await page.routeWebSocket('**/*', (socket) => {
    rejected.push('websocket');
    socket.close();
  });
  await page.addInitScript(() => {
    sessionStorage.clear();
    localStorage.clear();
    sessionStorage.setItem('laicai.mode', '"real"');
    Reflect.set(window, '__deferredDocument', crypto.randomUUID());
  });
  await page.route('**/*', async (route) => {
    const request = route.request(),
      url = new URL(request.url());
    if (url.origin !== ORIGIN || request.method() !== 'GET') {
      rejected.push('external_or_non_get');
      await route.abort('blockedbyclient');
      return;
    }
    if (!url.pathname.startsWith('/api/')) {
      if (
        !(url.pathname in assets) ||
        (url.pathname === '/' ? url.search !== new URL(documentUrl, ORIGIN).search : !!url.search)
      ) {
        rejected.push('unknown_asset_or_document');
        await route.abort('blockedbyclient');
        return;
      }
      if (url.pathname === chunks[target]) {
        if (behavior === 'hold') await gate;
        else {
          await route.fulfill({
            status: 404,
            contentType: 'text/plain',
            body: 'Controlled unavailable workspace module',
            headers: { 'Cache-Control': 'no-store' },
          });
          return;
        }
      }
      await route.continue();
      return;
    }
    let body: unknown;
    if (url.pathname === '/api/v1/market-categories' && exact(url, {})) body = categoryFixture([]);
    else if (url.pathname === '/api/v1/instruments' && exact(url, {}))
      body = { items: [], catalog_source: 'configured_candidate' };
    else if (url.pathname === '/api/v1/watchlist' && exact(url, {})) body = { items: [], total: 0 };
    else if (
      url.pathname === '/api/v1/system/alerts' &&
      exact(url, { scope: 'real', status: 'active', limit: '20' })
    )
      body = {
        scope: 'real',
        checked_at: new Date().toISOString(),
        coverage: [...ALERT_COVERAGE],
        counts: { active: 0, waiting: 0, recovered: 0, closed: 0 },
        attention: testAttention([]),
        filtered_count: 0,
        items: [],
        next_cursor: null,
      };
    else if (url.pathname === '/api/v1/system/scans' && exact(url, { scope: 'real' }))
      body = scanFixture('real', new Date().toISOString());
    else if (url.pathname === '/api/v1/system/incident-monitor' && exact(url, { scope: 'real' }))
      body = monitorFixture('real', new Date().toISOString(), 'disabled');
    else if (
      ['/api/v1/strategies/templates', '/api/v1/strategies/drafts'].includes(url.pathname) &&
      exact(url, {})
    )
      body = await (await service.fetch(url.href)).json();
    else if (
      url.pathname === '/api/v1/strategies/overview' &&
      exact(url, { scope: 'real', include_archived: 'false', sort: 'published' })
    )
      body = await (await service.fetch(url.href)).json();
    else {
      rejected.push(`unknown_api:${url.pathname}${url.search}`);
      await route.abort('blockedbyclient');
      return;
    }
    const bytes = Buffer.from(JSON.stringify(body));
    planned.push({ path: url.pathname, query: url.search, status: 200, sha256: hash(bytes) });
    await route.fulfill({
      status: 200,
      body: bytes,
      contentType: 'application/json',
      headers: { 'Cache-Control': 'no-store' },
    });
  });
  return {
    manifest,
    requests,
    planned,
    rejected,
    errors,
    pending,
    release,
    chunks,
    business: () =>
      requests.filter(
        (row) =>
          row.path.startsWith('/api/v1/strategies/') ||
          row.path.startsWith('/api/v1/accounts') ||
          row.path.startsWith('/api/v1/predictions/'),
      ),
  };
}
type Setup = Awaited<ReturnType<typeof setup>>;
type Shot = { name: string; sha256: string; width: number; height: number };
async function shot(page: Page, info: TestInfo, name: string, shots: Shot[]) {
  const bytes = await page.screenshot({ path: info.outputPath(name), animations: 'disabled' });
  expect(bytes.subarray(0, 8).toString('hex')).toBe('89504e470d0a1a0a');
  shots.push({
    name,
    sha256: hash(bytes),
    width: bytes.readUInt32BE(16),
    height: bytes.readUInt32BE(20),
  });
}
async function seal(
  page: Page,
  info: TestInfo,
  state: Setup,
  started: string,
  shots: Shot[],
  bodyPassed: boolean,
) {
  state.release();
  try {
    await expect
      .poll(() =>
        state.requests.every(
          (row) => row.failed || (row.status !== null && row.body_capture !== 'pending'),
        ),
      )
      .toBe(true);
  } catch {
    state.errors.push('request_not_settled');
  }
  let timer: ReturnType<typeof setTimeout> | undefined;
  try {
    await Promise.race([
      Promise.all(state.pending),
      new Promise<never>((_resolve, reject) => {
        timer = setTimeout(() => reject(new Error('BODY_CAPTURE_NOT_SETTLED')), 2500);
      }),
    ]);
  } catch {
    state.errors.push('body_capture_not_settled');
  } finally {
    clearTimeout(timer);
  }
  const unused = [...state.planned];
  for (const row of state.requests.filter(
    (item) => item.path.startsWith('/api/') && item.status === 200,
  )) {
    const index = unused.findIndex(
      (item) => item.path === row.path && item.query === row.query && item.sha256 === row.sha256,
    );
    if (index < 0) state.errors.push(`actual_api_bytes_unbound:${row.id}`);
    else unused.splice(index, 1);
  }
  if (unused.length) state.errors.push('planned_api_not_received');
  const layout = await page.evaluate(() => ({
    client_width: document.documentElement.clientWidth,
    scroll_width: document.documentElement.scrollWidth,
  }));
  const complete =
    bodyPassed &&
    info.status === 'passed' &&
    info.errors.length === 0 &&
    state.errors.length === 0 &&
    state.rejected.length === 0;
  await writeFile(
    info.outputPath('bundle-manifest.json'),
    JSON.stringify(state.manifest, null, 2),
    { flag: 'wx' },
  );
  await writeFile(
    info.outputPath('deferred-workspace-loading-proof.json'),
    JSON.stringify(
      {
        contract: 'deferred-workspace-loading-proof/v1',
        project: info.project.name,
        started_at: started,
        finished_at: new Date().toISOString(),
        browser_version: page.context().browser()!.version(),
        viewport: page.viewportSize(),
        document_id: await page.evaluate(() => Reflect.get(window, '__deferredDocument')),
        manifest_sha256: hash(JSON.stringify(state.manifest)),
        planned_api_responses: state.planned,
        received_http: state.requests,
        screenshots: shots,
        layout,
        rejected: state.rejected,
        page_errors: state.errors,
        seal: {
          runner_status_at_seal: info.status,
          error_count: info.errors.length,
          body_assertions_completed: bodyPassed,
        },
        status: complete ? 'passed' : 'incomplete',
        limits:
          'Built local assets and closed synthetic GETs only; controlled module delay/404 is not performance, real API, source, database or permission evidence.',
      },
      null,
      2,
    ),
    { flag: 'wx' },
  );
  expect(state.errors).toEqual([]);
  expect(state.rejected).toEqual([]);
  expect(layout.scroll_width).toBeLessThanOrEqual(layout.client_width);
}
async function market(page: Page) {
  await page
    .getByRole('navigation', { name: '主导航', exact: true })
    .getByRole('button', { name: '市场', exact: true })
    .click();
  await expect(page.getByRole('navigation', { name: '市场分类', exact: true })).toBeVisible();
}

test('cold strategy code waits without business reads and a late module cannot mount after returning to market', async ({
  page,
}, info) => {
  const started = new Date().toISOString(),
    shots: Shot[] = [];
  const state = await setup(page, 'StrategyWorkspace', 'hold', '/?page=strategies');
  let passed = false;
  try {
    await page.goto('/?page=strategies', { waitUntil: 'domcontentloaded' });
    await expect(page.locator('[data-secondary-module-pending="true"]')).toBeVisible();
    await expect
      .poll(
        () => state.requests.filter((row) => row.path === state.chunks.StrategyWorkspace).length,
      )
      .toBe(1);
    expect(state.business()).toEqual([]);
    await shot(page, info, 'strategy-module-pending.png', shots);
    await market(page);
    state.release();
    await expect
      .poll(
        () =>
          state.requests.find((row) => row.path === state.chunks.StrategyWorkspace)?.body_capture,
      )
      .toBe('actual_bytes');
    await page.evaluate(
      () =>
        new Promise<void>((resolve) =>
          requestAnimationFrame(() => requestAnimationFrame(() => resolve())),
        ),
    );
    expect(state.business()).toEqual([]);
    await expect(page.locator('.strategy-workspace')).toHaveCount(0);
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
          state
            .business()
            .filter((row) => row.path.endsWith('/templates') && row.body_capture === 'actual_bytes')
            .length,
      )
      .toBe(1);
    await expect(page.getByRole('heading', { name: '我的策略', exact: true })).toBeVisible();
    expect(
      state.requests.filter((row) => row.path === state.chunks.StrategyWorkspace),
    ).toHaveLength(1);
    for (const kind of prefixes.filter((kind) => kind !== 'StrategyWorkspace'))
      expect(state.requests.filter((row) => row.path === state.chunks[kind])).toEqual([]);
    await shot(page, info, 'real-workspace-after-explicit-return.png', shots);
    passed = true;
  } finally {
    await seal(page, info, state, started, shots, passed);
  }
});

const release = '11111111-1111-4111-8111-111111111111';
const failures: { kind: Kind; url: string; auxiliary?: boolean }[] = [
  { kind: 'StrategyWorkspace', url: '/?page=strategies' },
  { kind: 'SimulationWorkspace', url: '/?page=simulation', auxiliary: true },
  {
    kind: 'ReleaseFocus',
    url: `/?page=strategies&release=${release}&release_scope=fixture&release_instrument=TEST:DEFERRED`,
    auxiliary: true,
  },
  {
    kind: 'PredictionFocus',
    url: `/?page=strategies&prediction_release=${release}&prediction_scope=backfill&prediction_mode=fixture`,
    auxiliary: true,
  },
  {
    kind: 'MarketRuleFocus',
    url: '/?page=strategies&market_strategy=ma-5-20&market_instrument=XSHG:510300&market_mode=real',
    auxiliary: true,
  },
];
for (const entry of failures)
  test(`${entry.kind} module 404 stays local and offers explicit document reload${entry.auxiliary ? ' @desktop-only' : ''}`, async ({
    page,
  }, info) => {
    const started = new Date().toISOString(),
      shots: Shot[] = [];
    const state = await setup(page, entry.kind, '404', entry.url);
    let passed = false;
    try {
      await page.goto(entry.url, { waitUntil: 'domcontentloaded' });
      const notice = page.locator('[data-secondary-module-unavailable="true"]');
      await expect(notice).toBeVisible();
      await expect(notice).toContainText('组件未能载入');
      await expect(notice).toContainText('未保存的编辑');
      await expect(
        notice.getByRole('button', { name: '刷新页面重新载入', exact: true }),
      ).toBeEnabled();
      expect(await notice.textContent()).not.toMatch(
        /\/assets\/|https?:|TypeError|Failed to fetch/i,
      );
      expect(state.business()).toEqual([]);
      expect(state.requests.filter((row) => row.path === state.chunks[entry.kind])).toHaveLength(1);
      expect(state.requests.find((row) => row.path === state.chunks[entry.kind])?.status).toBe(404);
      for (const kind of prefixes.filter((kind) => kind !== entry.kind))
        expect(state.requests.filter((row) => row.path === state.chunks[kind])).toEqual([]);
      await shot(page, info, 'module-unavailable-local-alert.png', shots);
      await market(page);
      await page.getByRole('button', { name: /^运行提醒 / }).click();
      await expect(page.getByRole('region', { name: '后台任务提醒', exact: true })).toBeVisible();
      expect(state.business()).toEqual([]);
      expect(state.requests.filter((row) => row.path === state.chunks[entry.kind])).toHaveLength(1);
      await shot(page, info, 'market-and-reminders-remain-usable.png', shots);
      passed = true;
    } finally {
      await seal(page, info, state, started, shots, passed);
    }
  });
