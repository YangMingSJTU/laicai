import { createHash } from 'node:crypto';
import { readFile, readdir, writeFile } from 'node:fs/promises';
import { expect, test, type Page, type Request, type TestInfo } from '@playwright/test';
import { categoryFixture, TEST_INSTRUMENT } from '../src/market/api.test-support';
import { ALERT_COVERAGE } from '../src/platform/alerts-api';
import { testAttention } from '../src/platform/alerts.test-support';
import { monitorFixture } from '../src/platform/incident-monitor.test-support';
import { createStrategyTestService, draftFixture } from '../src/strategies/strategy.test-support';
import { resolveOfflineOrigin } from './offline-origin';
import { openAdvancedTools } from './advanced-tools';
import { scanFixture } from './scan-fixtures';

test.skip(
  process.env.LAICAI_DRAFT_NAVIGATION_E2E !== '1',
  'Explicit isolated built draft-navigation opt-in required',
);
const ORIGIN = resolveOfflineOrigin(process.env.LAICAI_OFFLINE_E2E_PORT ?? '4186');
const DIST = new URL('../dist/', import.meta.url);
const DRAFT = draftFixture();
const SAVED_NAME = DRAFT.config.name;
const LOCAL_NAME = '尚未保存的本地研究假设：先核实依据，再作决定';
const hash = (value: Buffer | string) => createHash('sha256').update(value).digest('hex');
type Received = {
  id: number;
  url: string;
  method: string;
  requested_at: string;
  request_body: string | null;
  status: number | null;
  received_at: string | null;
  headers: { name: string; value: string }[];
  failure: string | null;
  body_capture: 'pending' | 'actual_bytes' | 'not_collected_non_success' | 'failed';
  byte_length: number | null;
  sha256: string | null;
  raw_base64: string | null;
};
type Screenshot = { name: string; sha256: string; width: number; height: number };
function exact(url: URL, values: Record<string, string>) {
  return (
    [...url.searchParams].length === Object.keys(values).length &&
    Object.entries(values).every(
      ([key, value]) =>
        url.searchParams.getAll(key).length === 1 && url.searchParams.get(key) === value,
    )
  );
}

async function setup(page: Page) {
  const assets: Record<string, string> = { '/': hash(await readFile(new URL('index.html', DIST))) };
  for (const name of (await readdir(new URL('assets/', DIST))).sort())
    assets[`/assets/${name}`] = hash(await readFile(new URL(`assets/${name}`, DIST)));
  const service = createStrategyTestService([DRAFT]);
  const requests: Received[] = [];
  const rejected: string[] = [];
  const errors: string[] = [];
  const pending: Promise<void>[] = [];
  const map = new Map<Request, Received>();
  const planned: { url: string; method: string; status: number; sha256: string }[] = [];
  const screenshots: Screenshot[] = [];
  const observations: Record<string, unknown> = {};
  page.on('pageerror', (error) => errors.push(`pageerror:${error.name}:${error.message}`));
  page.on('request', (request) => {
    const row: Received = {
      id: requests.length + 1,
      url: request.url(),
      method: request.method(),
      requested_at: new Date().toISOString(),
      request_body: request.postData(),
      status: null,
      received_at: null,
      headers: [],
      failure: null,
      body_capture: 'pending',
      byte_length: null,
      sha256: null,
      raw_base64: null,
    };
    requests.push(row);
    map.set(request, row);
  });
  page.on('requestfailed', (request) => {
    const row = map.get(request);
    if (row) row.failure = request.failure()?.errorText ?? 'request_failed';
  });
  page.on('response', (response) => {
    pending.push(
      (async () => {
        const row = map.get(response.request());
        if (!row) throw new Error('RESPONSE_WITHOUT_REQUEST');
        row.status = response.status();
        row.received_at = new Date().toISOString();
        row.headers = await response.headersArray();
        if (row.status < 200 || row.status >= 300) {
          row.body_capture = 'not_collected_non_success';
          return;
        }
        try {
          const bytes = await response.body();
          if (!bytes.length || bytes.length > 4 * 1024 * 1024) throw new Error('BODY_LIMIT');
          row.byte_length = bytes.length;
          row.sha256 = hash(bytes);
          row.raw_base64 = bytes.toString('base64');
          row.body_capture = 'actual_bytes';
          const url = new URL(row.url);
          if (!url.pathname.startsWith('/api/'))
            expect(row.sha256, `actual built asset ${url.pathname}`).toBe(assets[url.pathname]);
        } catch {
          row.body_capture = 'failed';
          errors.push(`successful_body_failed:${row.id}`);
        }
      })().catch(() => {
        errors.push('response_capture_failed');
      }),
    );
  });
  await page.routeWebSocket('**/*', (socket) => {
    rejected.push('websocket');
    socket.close();
  });
  await page.addInitScript(() => {
    sessionStorage.clear();
    localStorage.clear();
    sessionStorage.setItem('laicai.mode', '"real"');
    Reflect.set(window, '__draftNavigationDocument', crypto.randomUUID());
    Reflect.set(window, '__draftNavigationPops', []);
    window.addEventListener('popstate', (event) => {
      const events = Reflect.get(window, '__draftNavigationPops') as unknown[];
      events.push({
        href: location.href,
        state: structuredClone(history.state),
        trusted: event.isTrusted,
        at: performance.now(),
      });
    });
  });
  await page.route('**/*', async (route) => {
    const request = route.request();
    const url = new URL(request.url());
    const method = request.method();
    if (url.origin !== ORIGIN) {
      rejected.push(`external:${method}:${url.origin}`);
      await route.abort('blockedbyclient');
      return;
    }
    if (!url.pathname.startsWith('/api/')) {
      if (
        method !== 'GET' ||
        !(url.pathname in assets) ||
        (url.pathname === '/'
          ? !exact(url, { page: 'market' }) && !exact(url, { page: 'strategies' })
          : !!url.search)
      ) {
        rejected.push(`unknown_asset_or_document:${method}:${url.pathname}${url.search}`);
        await route.abort('blockedbyclient');
      } else await route.continue();
      return;
    }
    let response: Response | undefined;
    const json = (body: unknown) =>
      new Response(JSON.stringify(body), { headers: { 'Content-Type': 'application/json' } });
    if (method === 'GET') {
      if (url.pathname === '/api/v1/auth/session' && exact(url, {}))
        response = json({
          contract: 'single-user-session/v1',
          mode: 'password',
          state: 'authenticated',
          csrf_token: 'a'.repeat(64),
          expires_in_seconds: 3600,
        });
      else if (url.pathname === '/api/v1/market-categories' && exact(url, {}))
        response = json(categoryFixture([]));
      else if (url.pathname === '/api/v1/instruments' && exact(url, {}))
        response = json({ items: [TEST_INSTRUMENT], catalog_source: 'configured_candidate' });
      else if (url.pathname === '/api/v1/watchlist' && exact(url, {}))
        response = json({ items: [], total: 0 });
      else if (
        url.pathname === '/api/v1/system/alerts' &&
        exact(url, { scope: 'real', status: 'active', limit: '20' })
      )
        response = json({
          scope: 'real',
          checked_at: new Date().toISOString(),
          coverage: [...ALERT_COVERAGE],
          counts: { active: 0, waiting: 0, recovered: 0, closed: 0 },
          attention: testAttention([]),
          filtered_count: 0,
          items: [],
          next_cursor: null,
        });
      else if (url.pathname === '/api/v1/system/scans' && exact(url, { scope: 'real' }))
        response = json(scanFixture('real', new Date().toISOString()));
      else if (url.pathname === '/api/v1/system/incident-monitor' && exact(url, { scope: 'real' }))
        response = json(monitorFixture('real', new Date().toISOString(), 'disabled'));
      else if (
        [
          '/api/v1/strategies/templates',
          '/api/v1/strategies/drafts',
          `/api/v1/strategies/drafts/${DRAFT.id}`,
        ].includes(url.pathname) &&
        exact(url, {})
      )
        response = await service.fetch(url.href, { method });
      else if (
        url.pathname === '/api/v1/strategies/releases' &&
        exact(url, { draft_id: DRAFT.id, include_archived: 'true' })
      )
        response = await service.fetch(url.href, { method });
      else if (
        url.pathname === '/api/v1/strategies/overview' &&
        exact(url, { scope: 'real', include_archived: 'false', sort: 'published' })
      )
        response = await service.fetch(url.href, { method });
    } else if (
      method === 'PATCH' &&
      url.pathname === `/api/v1/strategies/drafts/${DRAFT.id}` &&
      exact(url, {})
    )
      response = await service.fetch(url.href, { method, body: request.postData() });
    if (!response) {
      rejected.push(`unknown_api:${method}:${url.pathname}${url.search}`);
      await route.abort('blockedbyclient');
      return;
    }
    const bytes = Buffer.from(await response.arrayBuffer());
    planned.push({ url: url.href, method, status: response.status, sha256: hash(bytes) });
    await route.fulfill({
      status: response.status,
      headers: { ...Object.fromEntries(response.headers), 'Cache-Control': 'no-store' },
      body: bytes,
    });
  });
  return {
    service,
    assets,
    requests,
    planned,
    rejected,
    errors,
    pending,
    screenshots,
    observations,
  };
}
type Network = Awaited<ReturnType<typeof setup>>;

async function settled(network: Network) {
  await expect
    .poll(() =>
      network.requests.every((row) => row.failure !== null || row.body_capture !== 'pending'),
    )
    .toBe(true);
  await Promise.all(network.pending);
  expect(network.errors).toEqual([]);
  expect(network.rejected).toEqual([]);
  expect(network.requests.filter((row) => row.failure !== null)).toEqual([]);
}
const nav = (page: Page, name: '市场' | '策略') =>
  page.getByRole('navigation', { name: '主导航' }).getByRole('button', { name, exact: true });
const editor = (page: Page) => page.getByLabel('策略名称', { exact: true });
const warning = (page: Page) => page.getByRole('dialog', { name: '离开前，保留这次修改？' });
async function strategy(page: Page, network: Network) {
  await openAdvancedTools(page);
  await nav(page, '策略').click();
  await expect(editor(page)).toHaveValue(network.service.state.drafts[0].config.name);
  await expect(page.getByRole('heading', { name: '还没有发布版本', exact: true })).toBeVisible();
  await settled(network);
}
async function market(page: Page) {
  await expect(nav(page, '市场')).toHaveAttribute('aria-current', 'page');
  await expect(page.getByRole('region', { name: '品种目录与自选', exact: true })).toBeVisible();
}
async function snapshot(page: Page) {
  return page.evaluate(() => ({
    href: location.href,
    state: structuredClone(history.state),
    length: history.length,
    top: scrollY,
    document: Reflect.get(window, '__draftNavigationDocument') as string,
  }));
}
async function stableSource(page: Page) {
  // The real editor must first publish its dirty controller and lose input focus.
  await expect(page.getByRole('button', { name: '保存草稿', exact: true })).toBeEnabled();
  await nav(page, '策略').focus();
  await expect(nav(page, '策略')).toBeFocused();
  // Wait for the production scroll recorder, rather than inventing history state.
  await page.evaluate(() =>
    scrollTo({
      top: Math.min(300, document.documentElement.scrollHeight - innerHeight),
      behavior: 'instant',
    }),
  );
  await expect
    .poll(() => page.evaluate(() => Math.abs((history.state.laicaiEntryScroll ?? -1) - scrollY)))
    .toBeLessThanOrEqual(1);
  return snapshot(page);
}
async function original(page: Page, expected: Awaited<ReturnType<typeof snapshot>>) {
  await expect.poll(() => page.evaluate(() => location.href)).toBe(expected.href);
  await expect
    .poll(() => page.evaluate(() => history.state.laicaiEntryId))
    .toBe(expected.state.laicaiEntryId);
  expect(await page.evaluate(() => structuredClone(history.state))).toEqual(expected.state);
  expect(await page.evaluate(() => history.length)).toBe(expected.length);
  await expect.poll(() => page.evaluate(() => scrollY)).toBeCloseTo(expected.top, 0);
  expect(await page.evaluate(() => Reflect.get(window, '__draftNavigationDocument'))).toBe(
    expected.document,
  );
}
async function dialogGeometry(page: Page, network: Network, info: TestInfo) {
  const dialog = warning(page);
  await expect(dialog).toBeVisible();
  await expect(dialog.getByRole('button', { name: '继续编辑', exact: true })).toBeFocused();
  const geometry = await dialog.evaluate((element) => {
    const rect = (r: DOMRect) => ({
      left: r.left,
      right: r.right,
      top: r.top,
      bottom: r.bottom,
      width: r.width,
      height: r.height,
    });
    const text: ReturnType<typeof rect>[] = [];
    const walker = document.createTreeWalker(element, NodeFilter.SHOW_TEXT);
    while (walker.nextNode()) {
      if (!walker.currentNode.textContent?.trim()) continue;
      const range = document.createRange();
      range.selectNodeContents(walker.currentNode);
      text.push(...Array.from(range.getClientRects(), rect));
    }
    return {
      client_width: document.documentElement.clientWidth,
      scroll_width: document.documentElement.scrollWidth,
      viewport_height: innerHeight,
      native_modal: element.matches(':modal'),
      dialog: rect(element.getBoundingClientRect()),
      buttons: Array.from(element.querySelectorAll('button'), (button) => ({
        text: button.textContent?.trim(),
        ...rect(button.getBoundingClientRect()),
      })),
      text,
    };
  });
  expect(geometry.native_modal).toBe(true);
  expect(geometry.client_width).toBeLessThanOrEqual(page.viewportSize()!.width);
  expect(geometry.scroll_width).toBeLessThanOrEqual(geometry.client_width);
  expect(geometry.buttons.map((button) => button.text)).toEqual([
    '继续编辑',
    '放弃修改并继续',
    '保存草稿并继续',
  ]);
  for (const button of geometry.buttons) {
    expect(button.height).toBeGreaterThanOrEqual(44);
    expect(button.width).toBeGreaterThanOrEqual(44);
  }
  for (const rect of [geometry.dialog, ...geometry.buttons, ...geometry.text]) {
    expect(rect.left).toBeGreaterThanOrEqual(0);
    expect(rect.right).toBeLessThanOrEqual(geometry.client_width + 0.5);
    expect(rect.top).toBeGreaterThanOrEqual(0);
    expect(rect.bottom).toBeLessThanOrEqual(geometry.viewport_height + 0.5);
  }
  network.observations.dialog_geometry = geometry;
  await page.keyboard.press('Shift+Tab');
  network.observations.focus_after_reverse_tab = await page.evaluate(() => ({
    document_has_focus: document.hasFocus(),
    tag: document.activeElement?.tagName ?? null,
    text: document.activeElement?.textContent?.trim() ?? null,
    inside_dialog: Boolean(document.activeElement?.closest('dialog')),
  }));
  await expect(dialog.getByRole('button', { name: '保存草稿并继续', exact: true })).toBeFocused();
  await page.keyboard.press('Tab');
  network.observations.focus_after_forward_tab = await page.evaluate(() => ({
    document_has_focus: document.hasFocus(),
    tag: document.activeElement?.tagName ?? null,
    text: document.activeElement?.textContent?.trim() ?? null,
    inside_dialog: Boolean(document.activeElement?.closest('dialog')),
  }));
  await expect(dialog.getByRole('button', { name: '继续编辑', exact: true })).toBeFocused();
  const name = 'native-leave-dialog.png';
  const bytes = await page.screenshot({
    path: info.outputPath(name),
    fullPage: false,
    animations: 'disabled',
  });
  expect(bytes.subarray(0, 8).toString('hex')).toBe('89504e470d0a1a0a');
  network.screenshots.push({
    name,
    sha256: hash(bytes),
    width: bytes.readUInt32BE(16),
    height: bytes.readUInt32BE(20),
  });
  await info.attach('native-leave-dialog', { body: bytes, contentType: 'image/png' });
}
async function run(page: Page, info: TestInfo, body: (network: Network) => Promise<void>) {
  const started = new Date().toISOString();
  const network = await setup(page);
  let passed = false;
  let primaryFailed = false;
  let primaryError: unknown;
  try {
    await page.goto('/?page=market');
    await market(page);
    await settled(network);
    await body(network);
    await settled(network);
    const unused = [...network.planned];
    for (const row of network.requests.filter(
      (row) => new URL(row.url).pathname.startsWith('/api/') && row.body_capture === 'actual_bytes',
    )) {
      const index = unused.findIndex(
        (plan) =>
          plan.url === row.url &&
          plan.method === row.method &&
          plan.status === row.status &&
          plan.sha256 === row.sha256,
      );
      expect(index, `actual API bytes bound to response ${row.id}`).toBeGreaterThanOrEqual(0);
      unused.splice(index, 1);
    }
    expect(unused).toEqual([]);
    expect(
      network.requests.some(
        (row) => new URL(row.url).pathname === '/' && row.body_capture === 'actual_bytes',
      ),
    ).toBe(true);
    expect(
      network.requests.some(
        (row) =>
          /\/assets\/.*\.js$/.test(new URL(row.url).pathname) &&
          row.body_capture === 'actual_bytes',
      ),
    ).toBe(true);
    const pops = await page.evaluate(
      () => Reflect.get(window, '__draftNavigationPops') as { trusted: boolean }[],
    );
    expect(pops.every((event) => event.trusted)).toBe(true);
    passed = true;
  } catch (error) {
    primaryFailed = true;
    primaryError = error;
  }
  // Seal after either body outcome, then rethrow the original body error. No
  // finally throw may replace the assertion or terminal test-timeout cause.
  try {
    await Promise.all(network.pending);
    let nativePops: unknown = null;
    let nativePopsCapture = page.isClosed() ? 'unavailable_page_closed' : 'pending';
    let nativePopsError: { name: string; message: string } | null = null;
    if (!page.isClosed()) {
      try {
        nativePops = await page.evaluate(() => Reflect.get(window, '__draftNavigationPops'));
        nativePopsCapture = 'actual';
      } catch (error) {
        nativePopsCapture = 'unavailable_read_failed';
        nativePopsError = {
          name: error instanceof Error ? error.name : 'NonError',
          message: error instanceof Error ? error.message : String(error),
        };
      }
    }
    const proof = {
      contract: 'draft-navigation-browser-proof/v1',
      project: info.project.name,
      title: info.title,
      started_at: started,
      finished_at: new Date().toISOString(),
      fixture_only: true,
      browser_version: page.context().browser()!.version(),
      viewport: page.viewportSize(),
      assets: network.assets,
      planned_responses: network.planned,
      received_http: network.requests,
      screenshots: network.screenshots,
      observations: network.observations,
      native_popstates: nativePops,
      native_popstates_capture: nativePopsCapture,
      native_popstates_error: nativePopsError,
      service_writes: network.service.calls.filter((call) => call.method !== 'GET'),
      rejected: network.rejected,
      page_errors: network.errors,
      body_assertions_completed: passed,
      runner_status_at_seal: info.status,
      runner_errors_at_seal: info.errors.map((error) => ({ message: error.message })),
      original_body_error: primaryFailed
        ? {
            name: primaryError instanceof Error ? primaryError.name : 'NonError',
            message: primaryError instanceof Error ? primaryError.message : String(primaryError),
            stack: primaryError instanceof Error ? primaryError.stack : null,
          }
        : null,
    };
    const bytes = Buffer.from(JSON.stringify(proof, null, 2));
    await writeFile(info.outputPath('draft-navigation-proof.json'), bytes, { flag: 'wx' });
    await info.attach('draft-navigation-proof', { body: bytes, contentType: 'application/json' });
    // The reporter's terminal result remains authoritative over this in-test receipt.
    if (passed && nativePopsCapture !== 'actual')
      throw new Error('FINAL_BROWSER_STATE_UNAVAILABLE');
  } catch (error) {
    if (!primaryFailed) throw error;
    // A secondary evidence failure must remain visible, but cannot replace the
    // original assertion/timeout. Never fill missing bytes or claim a pass.
    info.annotations.push({
      type: 'proof_capture_failed',
      description: error instanceof Error ? error.message : String(error),
    });
  }
  if (primaryFailed) throw primaryError;
}

test('native back rollback, cancel and discard preserve exact entry and saved draft', async ({
  page,
}, info) => {
  await run(page, info, async (network) => {
    const marketEntry = await snapshot(page);
    await strategy(page, network);
    await editor(page).fill(LOCAL_NAME);
    const node = await editor(page).elementHandle();
    const source = await stableSource(page);
    const reads = network.requests.filter((row) =>
      new URL(row.url).pathname.startsWith('/api/'),
    ).length;
    await page.evaluate(() => history.back());
    await expect(
      warning(page).getByRole('button', { name: '放弃修改并继续', exact: true }),
    ).toBeEnabled();
    await original(page, source);
    expect(await editor(page).evaluate((element, previous) => element === previous, node)).toBe(
      true,
    );
    await expect(editor(page)).toHaveValue(LOCAL_NAME);
    await dialogGeometry(page, network, info);
    await warning(page).getByRole('button', { name: '继续编辑', exact: true }).click();
    await expect(warning(page)).toHaveCount(0);
    await original(page, source);
    expect(await node!.evaluate((element) => element.isConnected)).toBe(true);
    await expect(editor(page)).toHaveValue(LOCAL_NAME);
    expect(
      network.requests.filter((row) => new URL(row.url).pathname.startsWith('/api/')),
    ).toHaveLength(reads);
    await page.evaluate(() => history.back());
    await expect(
      warning(page).getByRole('button', { name: '放弃修改并继续', exact: true }),
    ).toBeEnabled();
    await warning(page).getByRole('button', { name: '放弃修改并继续', exact: true }).click();
    await market(page);
    await expect
      .poll(() => page.evaluate(() => history.state.laicaiEntryId))
      .toBe(marketEntry.state.laicaiEntryId);
    expect(await node!.evaluate((element) => element.isConnected)).toBe(false);
    await page.evaluate(() => history.forward());
    await expect(editor(page)).toHaveValue(SAVED_NAME);
    expect(await node!.evaluate((element) => element.isConnected)).toBe(false);
    expect(network.service.state.writes).toBe(0);
    expect(network.service.calls.filter((call) => call.method !== 'GET')).toEqual([]);
    expect(network.service.state.releases).toEqual([]);
    expect(await page.evaluate(() => Reflect.get(window, '__draftNavigationDocument'))).toBe(
      source.document,
    );
    expect(
      (await page.evaluate(() => Reflect.get(window, '__draftNavigationPops') as unknown[])).length,
    ).toBeGreaterThanOrEqual(5);
    network.observations.source = source;
    network.observations.returned_market = marketEntry;
  });
});

test('save and continue issues one actual PATCH, never validate or publish', async ({
  page,
}, info) => {
  await run(page, info, async (network) => {
    await strategy(page, network);
    await editor(page).fill(LOCAL_NAME);
    const document = await page.evaluate(() => Reflect.get(window, '__draftNavigationDocument'));
    await nav(page, '市场').click();
    await expect(warning(page)).toBeVisible();
    await warning(page).getByRole('button', { name: '保存草稿并继续', exact: true }).click();
    await market(page);
    await settled(network);
    const writes = network.requests.filter((row) => row.method !== 'GET');
    expect(writes).toHaveLength(1);
    expect(writes[0].method).toBe('PATCH');
    expect(new URL(writes[0].url).pathname).toBe(`/api/v1/strategies/drafts/${DRAFT.id}`);
    expect(writes[0].body_capture).toBe('actual_bytes');
    expect(JSON.parse(writes[0].request_body!).expected_revision).toBe(1);
    expect(JSON.parse(writes[0].request_body!).config.name).toBe(LOCAL_NAME);
    expect(network.service.state.writes).toBe(1);
    expect(network.service.state.drafts[0].revision).toBe(2);
    expect(network.service.state.releases).toEqual([]);
    await strategy(page, network);
    await expect(editor(page)).toHaveValue(LOCAL_NAME);
    await expect(page.getByRole('button', { name: '保存草稿', exact: true })).toBeDisabled();
    expect(await page.evaluate(() => Reflect.get(window, '__draftNavigationDocument'))).toBe(
      document,
    );
  });
});

test('native forward is guarded; go(-2) distinguishes equal-URL entries without unmounting the editor', async ({
  page,
}, info) => {
  await run(page, info, async (network) => {
    await strategy(page, network);
    const first = await snapshot(page);
    await nav(page, '市场').click();
    await market(page);
    await strategy(page, network);
    const second = await snapshot(page);
    expect(first.href).toBe(second.href);
    expect(first.state.laicaiEntryId).not.toBe(second.state.laicaiEntryId);
    await nav(page, '市场').click();
    await market(page);
    await page.evaluate(() => history.back());
    await expect(editor(page)).toHaveValue(SAVED_NAME);
    await settled(network);
    await editor(page).fill(LOCAL_NAME);
    const node = await editor(page).elementHandle();
    const source = await stableSource(page);
    await page.evaluate(() => history.forward());
    await expect(
      warning(page).getByRole('button', { name: '放弃修改并继续', exact: true }),
    ).toBeEnabled();
    await original(page, source);
    await page.keyboard.press('Escape');
    await expect(warning(page)).toHaveCount(0);
    await original(page, source);
    expect(await node!.evaluate((element) => element.isConnected)).toBe(true);
    await page.evaluate(() => history.go(-2));
    await expect
      .poll(() => page.evaluate(() => history.state.laicaiEntryId))
      .toBe(first.state.laicaiEntryId);
    expect(page.url()).toBe(first.href);
    await expect(warning(page)).toHaveCount(0);
    await expect(editor(page)).toHaveValue(LOCAL_NAME);
    expect(await node!.evaluate((element) => element.isConnected)).toBe(true);
    expect(network.service.state.writes).toBe(0);
    expect(network.service.state.releases).toEqual([]);
    network.observations.equal_url_entries = {
      first,
      second,
      dirty_source: source,
      final: await snapshot(page),
    };
  });
});

test('native beforeunload cancels reload intact, then accepts a fresh saved-draft document', async ({
  page,
}, info) => {
  await run(page, info, async (network) => {
    await strategy(page, network);
    await editor(page).fill(LOCAL_NAME);
    const node = await editor(page).elementHandle();
    const source = await stableSource(page);
    await settled(network);
    const requestCount = network.requests.length;
    const cancelDialog = page.waitForEvent('dialog');
    // This is a real browser reload, not a synthetic beforeunload event. A
    // dismissed reload has no new load event, so do not wait for one.
    await page.evaluate(() => {
      window.setTimeout(() => window.location.reload(), 0);
    });
    const firstDialog = await cancelDialog;
    expect(firstDialog.type()).toBe('beforeunload');
    await firstDialog.dismiss();
    await original(page, source);
    expect(await editor(page).evaluate((element, previous) => element === previous, node)).toBe(
      true,
    );
    await expect(editor(page)).toHaveValue(LOCAL_NAME);
    await expect(warning(page)).toHaveCount(0);
    expect(network.requests).toHaveLength(requestCount);
    expect(network.service.state.writes).toBe(0);

    const acceptDialog = page.waitForEvent('dialog');
    const acceptedReload = page.reload();
    const secondDialog = await acceptDialog;
    expect(secondDialog.type()).toBe('beforeunload');
    await secondDialog.accept();
    const newDocumentResponse = await acceptedReload;
    expect(newDocumentResponse?.status()).toBe(200);
    expect(newDocumentResponse?.url()).toBe(source.href);
    await expect(editor(page)).toHaveValue(SAVED_NAME);
    await expect(page.getByRole('heading', { name: '还没有发布版本', exact: true })).toBeVisible();
    await settled(network);
    const reloaded = await snapshot(page);
    expect(reloaded.href).toBe(source.href);
    expect(reloaded.document).not.toBe(source.document);
    const newDocuments = network.requests.slice(requestCount).filter((row) => {
      const url = new URL(row.url);
      return url.pathname === '/' && exact(url, { page: 'strategies' });
    });
    expect(newDocuments).toHaveLength(1);
    expect(newDocuments[0].body_capture).toBe('actual_bytes');
    expect(newDocuments[0].sha256).toBe(network.assets['/']);
    expect(network.service.state.drafts[0]).toEqual(DRAFT);
    expect(network.service.calls.filter((call) => call.method !== 'GET')).toEqual([]);
    expect(network.service.state.writes).toBe(0);
    expect(network.service.state.releases).toEqual([]);
    network.observations.native_beforeunload = {
      source,
      cancelled_reload: {
        trigger: 'native_location_reload',
        decision: 'dismiss',
        navigation_wait: 'not_requested_cancelled_reload',
      },
      cancelled_request_count: requestCount,
      reloaded,
      document_response_id: newDocuments[0].id,
      dialog_types: [firstDialog.type(), secondDialog.type()],
    };
  });
});

test('native go(-2) leaving the editor rolls back two owned entries, and cancel preserves source', async ({
  page,
}, info) => {
  await run(page, info, async (network) => {
    const firstMarket = await snapshot(page);
    await nav(page, '市场').click();
    await market(page);
    const secondMarket = await snapshot(page);
    expect(secondMarket.href).toBe(firstMarket.href);
    expect(secondMarket.state.laicaiEntryId).not.toBe(firstMarket.state.laicaiEntryId);
    expect(secondMarket.state.laicaiEntryPosition.index).toBe(
      firstMarket.state.laicaiEntryPosition.index + 1,
    );
    await strategy(page, network);
    await editor(page).fill(LOCAL_NAME);
    const node = await editor(page).elementHandle();
    const source = await stableSource(page);
    expect(source.state.laicaiEntryPosition.index).toBe(
      firstMarket.state.laicaiEntryPosition.index + 2,
    );
    await settled(network);
    const requestCount = network.requests.length;
    await page.evaluate(() => history.go(-2));
    await expect(
      warning(page).getByRole('button', { name: '放弃修改并继续', exact: true }),
    ).toBeEnabled();
    await original(page, source);
    expect(await editor(page).evaluate((element, previous) => element === previous, node)).toBe(
      true,
    );
    await expect(editor(page)).toHaveValue(LOCAL_NAME);
    expect(network.requests).toHaveLength(requestCount);
    await warning(page).getByRole('button', { name: '继续编辑', exact: true }).click();
    await expect(warning(page)).toHaveCount(0);
    await original(page, source);
    expect(await editor(page).evaluate((element, previous) => element === previous, node)).toBe(
      true,
    );
    await expect(editor(page)).toHaveValue(LOCAL_NAME);
    expect(network.requests).toHaveLength(requestCount);
    expect(network.service.calls.filter((call) => call.method !== 'GET')).toEqual([]);
    expect(network.service.state.writes).toBe(0);
    expect(network.service.state.releases).toEqual([]);
    const pops = await page.evaluate(
      () => Reflect.get(window, '__draftNavigationPops') as { state: { laicaiEntryId: string } }[],
    );
    expect(
      pops.some((event) => event.state.laicaiEntryId === firstMarket.state.laicaiEntryId),
    ).toBe(true);
    expect(pops.at(-1)?.state.laicaiEntryId).toBe(source.state.laicaiEntryId);
    network.observations.two_entry_departure = { firstMarket, secondMarket, source, pops };
  });
});

test('native back to controlled unmarked history preserves unknown state until explicit discard', async ({
  page,
}, info) => {
  await run(page, info, async (network) => {
    const marketEntry = await snapshot(page);
    await strategy(page, network);
    const savedStrategyEntry = await snapshot(page);
    await page.evaluate(() => history.back());
    await market(page);
    await expect
      .poll(() => page.evaluate(() => history.state.laicaiEntryId))
      .toBe(marketEntry.state.laicaiEntryId);
    // Deliberately remove only this test's target locator. This is not a claim
    // about ordinary owned history, nor permission to guess an unknown distance.
    const unmarkedState = await page.evaluate(() => {
      history.replaceState({ host_unknown: 'keep' }, '', location.href);
      const state = structuredClone(history.state);
      history.forward();
      return state;
    });
    expect(unmarkedState).toEqual({ host_unknown: 'keep' });
    await expect(editor(page)).toHaveValue(SAVED_NAME);
    await expect
      .poll(() => page.evaluate(() => history.state.laicaiEntryId))
      .toBe(savedStrategyEntry.state.laicaiEntryId);
    await settled(network);
    await editor(page).fill(LOCAL_NAME);
    const node = await editor(page).elementHandle();
    const source = await stableSource(page);
    const requestCount = network.requests.length;
    await page.evaluate(() => history.back());
    await expect(warning(page)).toBeVisible();
    await expect(warning(page).getByRole('note')).toContainText(
      '当前浏览器历史条目尚未确认，无法安全自动返回',
    );
    expect(page.url()).toBe(marketEntry.href);
    expect(await page.evaluate(() => structuredClone(history.state))).toEqual(unmarkedState);
    expect(await editor(page).evaluate((element, previous) => element === previous, node)).toBe(
      true,
    );
    await expect(editor(page)).toHaveValue(LOCAL_NAME);
    // These are controlled persistence/cleanup stimuli, not a real page hide or
    // document shutdown. The history.back above is the actual native traversal.
    await page.evaluate(() => {
      dispatchEvent(new Event('scrollend'));
      dispatchEvent(new PageTransitionEvent('pagehide', { persisted: false }));
    });
    expect(await page.evaluate(() => structuredClone(history.state))).toEqual(unmarkedState);
    await warning(page).getByRole('button', { name: '继续编辑', exact: true }).click();
    await expect(warning(page)).toBeVisible();
    await expect(warning(page).getByRole('alert')).toContainText(
      '请使用浏览器前进或后退返回原编辑条目；本地输入仍保留',
    );
    expect(page.url()).toBe(marketEntry.href);
    expect(await page.evaluate(() => structuredClone(history.state))).toEqual(unmarkedState);
    expect(await editor(page).evaluate((element, previous) => element === previous, node)).toBe(
      true,
    );
    await expect(editor(page)).toHaveValue(LOCAL_NAME);
    expect(network.requests).toHaveLength(requestCount);
    expect(network.service.state.writes).toBe(0);
    const unknown = await snapshot(page);
    await warning(page).getByRole('button', { name: '放弃修改并继续', exact: true }).click();
    await market(page);
    await expect(warning(page)).toHaveCount(0);
    expect(await node!.evaluate((element) => element.isConnected)).toBe(false);
    const admitted = await snapshot(page);
    expect(admitted.href).toBe(marketEntry.href);
    expect(admitted.document).toBe(source.document);
    expect(admitted.state.host_unknown).toBe('keep');
    expect(admitted.state.laicaiEntryId).toMatch(
      /^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/,
    );
    expect(admitted.state.laicaiEntryPosition.scope).toMatch(
      /^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/,
    );
    expect(Number.isSafeInteger(admitted.state.laicaiEntryPosition.index)).toBe(true);
    expect(network.service.calls.filter((call) => call.method !== 'GET')).toEqual([]);
    expect(network.service.state.writes).toBe(0);
    expect(network.service.state.drafts[0]).toEqual(DRAFT);
    network.observations.controlled_unmarked_target = {
      controlled_removal_of_target_metadata: true,
      ordinary_owned_history_claim: false,
      cleanup_stimuli: ['synthetic_scrollend', 'synthetic_pagehide_not_document_close'],
      market_entry_before_removal: marketEntry,
      saved_strategy_entry: savedStrategyEntry,
      unmarked_state: unmarkedState,
      dirty_source: source,
      retained_unknown_after_cancel: unknown,
      admitted_after_explicit_discard: admitted,
    };
  });
});
