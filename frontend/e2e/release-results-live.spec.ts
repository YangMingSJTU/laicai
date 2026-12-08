/** Normal owned API through an owned built preview; guard-only routes, no DTO fixtures. */
import { createHash } from 'node:crypto';
import { readFile, readdir, stat, writeFile } from 'node:fs/promises';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import {
  expect,
  test,
  type Locator,
  type Page,
  type Request,
  type TestInfo,
} from '@playwright/test';
import type { Release } from '../src/strategies/api';
import type { BacktestReport, BacktestRun } from '../src/strategies/backtest-api';
import { backtestNumeric } from '../src/strategies/backtest-report-format';
import { bindReleaseBacktestReport } from '../src/strategies/release-backtest-report';
import { isObservationRuntime } from '../src/strategies/observation-api';
import { parseFocusedRelease } from '../src/strategies/release-focus-api';
import {
  parseReleaseBacktestReference,
  type ReleaseBacktestReference,
} from '../src/strategies/release-report-target-api';
import {
  admitReleaseDirectoryPage,
  parseReleaseAccounts,
  parseReleaseBacktests,
  releaseDirectoryMicros,
  type ReleaseAccount,
  type ReleaseDirectoryPage,
  type ReleaseDirectoryRequest,
} from '../src/strategies/release-directory-api';
import { strategyTargetUrl } from '../src/strategies/strategy-links';
import { parseAccountTarget } from '../src/execution/account-links';

const enabled =
  process.env.LAICAI_RELEASE_RESULTS_LIVE_E2E === '1' &&
  process.env.LAICAI_E2E_DATABASE_ISOLATED === '1';
test.skip(!enabled, 'Explicit normal owned TEST release-results opt-ins required');
const ORIGIN = 'http://127.0.0.1:4187';
const API = 'http://127.0.0.1:8048';
const ARTIFACTS = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '../../artifacts');
const DIST = new URL('../dist/', import.meta.url);
const sha = (bytes: Buffer | string) => createHash('sha256').update(bytes).digest('hex');
type Manifest = {
  contract: 'release-results-live-browser/v1';
  schema_revision: '0046_forward_simulation';
  api_origin: typeof API;
  origin: typeof ORIGIN;
  created_at: string;
  release: Release;
  newer_draft_name: string;
  accounts: ReleaseAccount[];
  backtests: BacktestRun[];
  report: BacktestReport;
  normal_report_run_id: string;
};
type Scenario = 'core' | 'pagination' | 'report' | 'navigation';
type Http = {
  id: number;
  method: string;
  url: string;
  requested_at: string;
  received_at: string | null;
  finished_at: string | null;
  status: number | null;
  headers: { name: string; value: string }[];
  failure: string | null;
  capture: 'pending' | 'actual_bytes' | 'failed' | 'non_success_headers_only_not_collected';
  body_file: string | null;
  body_sha256: string | null;
  body_bytes: number | null;
};
type Shot = { file: string; sha256: string; width: number; height: number };
function ownedPath(value: string | undefined) {
  expect(typeof value).toBe('string');
  expect(path.isAbsolute(value!)).toBe(true);
  const resolved = path.resolve(value!);
  expect(resolved.startsWith(ARTIFACTS + path.sep)).toBe(true);
  return resolved;
}
function exact(value: object, keys: string[]) {
  expect(Object.keys(value).sort()).toEqual([...keys].sort());
}
function queryIs(url: URL, values: Record<string, string>) {
  return (
    [...url.searchParams].length === Object.keys(values).length &&
    Object.entries(values).every(
      ([key, value]) =>
        url.searchParams.getAll(key).length === 1 && url.searchParams.get(key) === value,
    )
  );
}
function utc(value: unknown) {
  expect(releaseDirectoryMicros(value)).not.toBeNull();
}
async function readManifest() {
  const filename = ownedPath(process.env.LAICAI_RELEASE_RESULTS_BROWSER_MANIFEST);
  expect((await stat(filename)).size).toBeLessThanOrEqual(4 * 1024 * 1024);
  const bytes = await readFile(filename);
  const value = JSON.parse(bytes.toString('utf8')) as Manifest;
  exact(value, [
    'contract',
    'schema_revision',
    'api_origin',
    'origin',
    'created_at',
    'release',
    'newer_draft_name',
    'accounts',
    'backtests',
    'report',
    'normal_report_run_id',
  ]);
  expect(value.contract).toBe('release-results-live-browser/v1');
  expect(value.schema_revision).toBe('0046_forward_simulation');
  expect(value.origin).toBe(ORIGIN);
  expect(value.api_origin).toBe(API);
  utc(value.created_at);
  const release = value.release;
  expect(release.config.instrument_ids[0]).toMatch(/^TEST:/);
  expect(
    parseFocusedRelease(release, {
      releaseId: release.id,
      scope: 'fixture',
      instrumentId: release.config.instrument_ids[0],
    }),
  ).toEqual(release);
  expect(release.archived).toBe(true);
  expect(release.config.prediction_target).toBeDefined();
  expect(release.config.prediction_target).not.toBeNull();
  expect(value.newer_draft_name.length).toBeGreaterThan(0);
  expect(value.newer_draft_name).not.toBe(release.config.name);
  expect(value.accounts).toHaveLength(21);
  expect(value.backtests).toHaveLength(111);
  expect(new Set(value.accounts.map((row) => row.account_id)).size).toBe(21);
  expect(new Set(value.backtests.map((row) => row.id)).size).toBe(111);
  expect(value.accounts.some((row) => row.archived)).toBe(true);
  expect(
    value.accounts.every(
      (row) =>
        row.release.id === release.id &&
        row.scope === 'fixture' &&
        row.instrument_id === release.config.instrument_ids[0],
    ),
  ).toBe(true);
  expect(
    value.backtests.every(
      (row) =>
        row.release_id === release.id &&
        row.data_mode === 'fixture' &&
        row.instrument_id === release.config.instrument_ids[0],
    ),
  ).toBe(true);
  for (const row of [...value.accounts, ...value.backtests]) {
    utc(row.created_at);
    expect(
      releaseDirectoryMicros(row.created_at)! <= releaseDirectoryMicros(value.created_at)!,
    ).toBe(true);
  }
  const run = value.backtests.find((row) => row.id === value.normal_report_run_id);
  expect(run).toBeDefined();
  expect(run!.status).toBe('succeeded');
  expect(bindReleaseBacktestReport(value.report, release, run!)).toEqual(value.report);
  expect(value.report.run_id).toBe(value.normal_report_run_id);
  expect(value.report.result.series.length).toBeGreaterThanOrEqual(2);
  expect(
    value.report.result.series.filter((point) => point.strategy.nav !== null).length,
  ).toBeGreaterThanOrEqual(2);
  expect(value.report.result.manifest.input.initial_cash).toBe('999999999999.99');
  const assets: Record<string, string> = { '/': sha(await readFile(new URL('index.html', DIST))) };
  for (const name of (await readdir(new URL('assets/', DIST))).sort()) {
    expect(name).toMatch(/^[A-Za-z0-9_-][A-Za-z0-9._-]*$/);
    assets[`/assets/${name}`] = sha(await readFile(new URL(`assets/${name}`, DIST)));
  }
  const pageUrl =
    ORIGIN +
    strategyTargetUrl(
      {
        kind: 'release',
        releaseId: release.id,
        scope: 'fixture',
        instrumentId: release.config.instrument_ids[0],
      },
      `${ORIGIN}/?page=strategies`,
    );
  return { value, filename, hash: sha(bytes), assets, pageUrl };
}
type Loaded = Awaited<ReturnType<typeof readManifest>>;

async function setup(page: Page, info: TestInfo, manifest: Loaded, scenario: Scenario) {
  const output = ownedPath(process.env.LAICAI_RELEASE_RESULTS_BROWSER_OUTPUT);
  const requests: Http[] = [],
    rejected: string[] = [],
    errors: string[] = [],
    screenshots: Shot[] = [];
  const observations: Record<string, unknown> = {};
  const references: { request_id: number; value: ReleaseBacktestReference }[] = [];
  const pending: Promise<void>[] = [];
  const byRequest = new Map<Request, Http>();
  const directoryPages: Record<'accounts' | 'backtests', ReleaseDirectoryPage[]> = {
    accounts: [],
    backtests: [],
  };
  const nextPages = new Set<string>();
  const prefix = `/api/v1/strategies/releases/${manifest.value.release.id}`;
  const target = manifest.value.release;
  const relative = (filename: string) => path.relative(output, filename).split(path.sep).join('/');
  const tokenKey = (kind: string, context: string, cursor: string) =>
    JSON.stringify([kind, context, cursor]);
  function allowed(url: URL) {
    const pathname = decodeURIComponent(url.pathname);
    if ([prefix, `${prefix}/runtime`].includes(pathname)) return queryIs(url, {});
    if (pathname === `${prefix}/observations`) return queryIs(url, { limit: '20' });
    if (pathname === `/api/v1/predictions/releases/${target.id}`)
      return ['formal', 'backfill'].some((scope) => queryIs(url, { scope, limit: '20' }));
    for (const kind of ['accounts', 'backtests'] as const) {
      if (pathname !== `${prefix}/${kind}`) continue;
      const base = {
        scope: 'fixture',
        instrument_id: target.config.instrument_ids[0],
        limit: '20',
        ...(kind === 'accounts' ? { include_archived: 'true' } : {}),
      };
      if (queryIs(url, base)) return true;
      const context = url.searchParams.get('context'),
        cursor = url.searchParams.get('cursor');
      return (
        !!context &&
        !!cursor &&
        queryIs(url, { ...base, context, cursor }) &&
        nextPages.has(tokenKey(kind, context, cursor))
      );
    }
    if (
      scenario === 'report' &&
      pathname === `${prefix}/backtests/${manifest.value.normal_report_run_id}`
    )
      return queryIs(url, {
        scope: 'fixture',
        instrument_id: target.config.instrument_ids[0],
        report_id: manifest.value.report.id,
      });
    if (
      scenario === 'report' &&
      pathname === `/api/v1/backtests/reports/${manifest.value.report.id}`
    )
      return queryIs(url, {});
    if (
      [
        '/api/v1/auth/session',
        '/api/v1/runtime',
        '/api/v1/market-categories',
        '/api/v1/instruments',
        '/api/v1/watchlist',
      ].includes(pathname)
    )
      return queryIs(url, {});
    if (['/api/v1/system/scans', '/api/v1/system/incident-monitor'].includes(pathname))
      return queryIs(url, { scope: 'real' });
    return (
      pathname === '/api/v1/system/alerts' &&
      queryIs(url, { scope: 'real', status: 'active', limit: '20' })
    );
  }
  page.on('pageerror', (error) => errors.push(`pageerror:${error.name}:${error.message}`));
  page.on('request', (request) => {
    const row: Http = {
      id: requests.length + 1,
      method: request.method(),
      url: request.url(),
      requested_at: new Date().toISOString(),
      received_at: null,
      finished_at: null,
      status: null,
      headers: [],
      failure: null,
      capture: 'pending',
      body_file: null,
      body_sha256: null,
      body_bytes: null,
    };
    requests.push(row);
    byRequest.set(request, row);
  });
  page.on('requestfailed', (request) => {
    const row = byRequest.get(request);
    if (row) row.failure = request.failure()?.errorText ?? 'request_failed';
  });
  page.on('response', (response) => {
    pending.push(
      (async () => {
        const row = byRequest.get(response.request());
        if (!row) throw new Error('RESPONSE_WITHOUT_REQUEST');
        row.status = response.status();
        row.received_at = new Date().toISOString();
        row.headers = await response.headersArray();
        if (!response.ok()) {
          row.capture = 'non_success_headers_only_not_collected';
          row.finished_at = new Date().toISOString();
          return;
        }
        try {
          const bytes = await response.body();
          expect(bytes.length).toBeGreaterThan(0);
          expect(bytes.length).toBeLessThanOrEqual(8 * 1024 * 1024);
          const filename = info.outputPath(`http-${String(row.id).padStart(4, '0')}.bin`);
          row.body_file = relative(filename);
          row.body_sha256 = sha(bytes);
          row.body_bytes = bytes.length;
          await writeFile(filename, bytes, { flag: 'wx' });
          const url = new URL(row.url),
            pathname = decodeURIComponent(url.pathname);
          if (!pathname.startsWith('/api/'))
            expect(row.body_sha256).toBe(manifest.assets[url.pathname]);
          else {
            expect(response.status()).toBe(200);
            expect(response.headers()['cache-control']).toBe('no-store');
            const value = JSON.parse(bytes.toString('utf8')) as Record<string, unknown>;
            if (pathname === prefix) expect(value).toEqual(target);
            else if (pathname === `${prefix}/runtime`) {
              expect(isObservationRuntime(value, target)).toBe(true);
              expect(value.latest_observation).toBeNull();
            } else if (pathname === `${prefix}/observations`) {
              expect(value.release_id).toBe(target.id);
              expect(value.instrument_id).toBe(target.config.instrument_ids[0]);
              expect(value.config_hash).toBe(target.config_hash);
              expect(value.code_hash).toBe(target.code_hash);
              expect(value.data_mode).toBe('fixture');
              utc(value.as_of);
              expect(value.items).toEqual([]);
              expect(value.next_cursor).toBeNull();
            } else if (pathname === `/api/v1/predictions/releases/${target.id}`) {
              expect(value.release_id).toBe(target.id);
              expect(value.instrument_id).toBe(target.config.instrument_ids[0]);
              expect(value.data_mode).toBe('fixture');
              expect(value.scope).toBe(url.searchParams.get('scope'));
              expect(value.target).toEqual(target.config.prediction_target);
              utc(value.as_of);
              expect(value.items).toEqual([]);
              expect(value.next_cursor).toBeNull();
              expect(value.reason_code).toBe('NO_PREDICTIONS');
              expect(value.summary).toMatchObject({
                total: 0,
                matured: 0,
                valid: 0,
                unassessable: 0,
                pending: 0,
                awaiting_evaluation: 0,
                missing: 0,
                anomalous: 0,
                hits: 0,
                hit_rate: null,
                small_sample: true,
                decision_date_groups: 0,
                overlapping_horizons: false,
              });
            } else if (pathname === `${prefix}/accounts` || pathname === `${prefix}/backtests`) {
              const kind = pathname.endsWith('/accounts') ? 'accounts' : 'backtests';
              const context = url.searchParams.get('context'),
                cursor = url.searchParams.get('cursor');
              const request: ReleaseDirectoryRequest | undefined =
                context && cursor ? { context, cursor } : undefined;
              const parsed =
                kind === 'accounts'
                  ? await parseReleaseAccounts(value, target, request)
                  : await parseReleaseBacktests(value, target, request);
              const previous = request ? directoryPages[kind] : [];
              admitReleaseDirectoryPage(previous, parsed, request);
              const start = previous.reduce((count, page) => count + page.items.length, 0);
              const expected =
                kind === 'accounts' ? manifest.value.accounts : manifest.value.backtests;
              expect(parsed.total_count).toBe(expected.length);
              expect(parsed.items).toEqual(expected.slice(start, start + 20));
              directoryPages[kind] = [...previous, parsed];
              if (parsed.next_cursor)
                nextPages.add(tokenKey(kind, parsed.context, parsed.next_cursor));
            } else if (pathname === `${prefix}/backtests/${manifest.value.normal_report_run_id}`) {
              const reference = parseReleaseBacktestReference(value, target, {
                runId: manifest.value.normal_report_run_id,
                reportId: manifest.value.report.id,
              });
              expect(reference.item).toEqual(
                manifest.value.backtests.find(
                  (run) => run.id === manifest.value.normal_report_run_id,
                ),
              );
              references.push({ request_id: row.id, value: reference });
            } else if (pathname === `/api/v1/backtests/reports/${manifest.value.report.id}`)
              expect(value).toEqual(manifest.value.report);
          }
          row.capture = 'actual_bytes';
        } catch (error) {
          row.capture = 'failed';
          errors.push(
            `successful_body_or_contract_failed:${row.id}:${error instanceof Error ? error.message : 'unknown'}`,
          );
        } finally {
          row.finished_at = new Date().toISOString();
        }
      })().catch((error: unknown) => {
        errors.push(
          `response_capture_failed:${error instanceof Error ? error.message : 'unknown'}`,
        );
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
    Reflect.set(window, '__releaseResultsDocument', crypto.randomUUID());
  });
  await page.route('**/*', async (route) => {
    const request = route.request(),
      url = new URL(request.url());
    const asset =
      url.pathname in manifest.assets &&
      (url.pathname === '/' ? url.search === new URL(manifest.pageUrl).search : !url.search);
    if (
      url.origin !== ORIGIN ||
      request.method() !== 'GET' ||
      (url.pathname.startsWith('/api/') ? !allowed(url) : !asset)
    ) {
      rejected.push(`${request.method()}:${url.pathname}${url.search}`);
      await route.abort('blockedbyclient');
      return;
    }
    await route.continue();
  });
  return {
    output,
    requests,
    rejected,
    errors,
    pending,
    screenshots,
    observations,
    references,
    directoryPages,
    relative,
  };
}
type State = Awaited<ReturnType<typeof setup>>;
async function settled(state: State) {
  await expect
    .poll(() => state.requests.every((row) => row.failure !== null || row.capture !== 'pending'))
    .toBe(true);
  await Promise.all(state.pending);
  expect(state.errors).toEqual([]);
  expect(state.rejected).toEqual([]);
  expect(state.requests.filter((row) => row.failure !== null)).toEqual([]);
  expect(state.requests.every((row) => row.status === 200 && row.capture === 'actual_bytes')).toBe(
    true,
  );
}
const backtests = (page: Page) => page.getByRole('region', { name: '本版本历史回测', exact: true });
const accounts = (page: Page) => page.getByRole('region', { name: '关联前瞻账户', exact: true });
async function show(subject: Locator) {
  await subject.evaluate((element) => {
    const header = document.querySelector('.site-header')!.getBoundingClientRect();
    scrollTo({
      top: scrollY + element.getBoundingClientRect().top - header.bottom - 16,
      behavior: 'instant',
    });
  });
}
async function control(subject: Locator) {
  await show(subject);
  await expect(subject).toBeVisible();
  const geometry = await subject.evaluate((element) => {
    const rect = element.getBoundingClientRect(),
      width = document.documentElement.clientWidth;
    const range = document.createRange();
    range.selectNodeContents(element);
    const text = [...range.getClientRects()].map((part) => ({
      left: part.left,
      right: part.right,
      top: part.top,
      bottom: part.bottom,
    }));
    const hit = document.elementFromPoint(rect.left + rect.width / 2, rect.top + rect.height / 2);
    return {
      left: rect.left,
      right: rect.right,
      top: rect.top,
      bottom: rect.bottom,
      width: rect.width,
      height: rect.height,
      client_width: width,
      viewport_height: innerHeight,
      header_bottom: document.querySelector('.site-header')!.getBoundingClientRect().bottom,
      hit: hit === element || element.contains(hit),
      text,
    };
  });
  expect(geometry.width).toBeGreaterThanOrEqual(44);
  expect(geometry.height).toBeGreaterThanOrEqual(44);
  expect(geometry.left).toBeGreaterThanOrEqual(0);
  expect(geometry.right).toBeLessThanOrEqual(geometry.client_width + 0.5);
  expect(geometry.top).toBeGreaterThanOrEqual(geometry.header_bottom);
  expect(geometry.bottom).toBeLessThanOrEqual(geometry.viewport_height);
  expect(geometry.hit).toBe(true);
  for (const rect of geometry.text) {
    expect(rect.left).toBeGreaterThanOrEqual(0);
    expect(rect.right).toBeLessThanOrEqual(geometry.client_width + 0.5);
  }
  return geometry;
}
async function textGeometry(subject: Locator) {
  const geometry = await subject.evaluate((element) => {
    const range = document.createRange();
    range.selectNodeContents(element);
    const width = document.documentElement.clientWidth;
    const rects = [...range.getClientRects()].map((rect) => ({
      left: rect.left,
      right: rect.right,
      top: rect.top,
      bottom: rect.bottom,
    }));
    const clips: { left: number; right: number }[] = [];
    for (let ancestor: Element | null = element; ancestor; ancestor = ancestor.parentElement) {
      if (['hidden', 'clip', 'auto', 'scroll'].includes(getComputedStyle(ancestor).overflowX)) {
        const rect = ancestor.getBoundingClientRect();
        clips.push({
          left: rect.left + ancestor.clientLeft,
          right: rect.left + ancestor.clientLeft + ancestor.clientWidth,
        });
      }
    }
    return {
      text: element.textContent,
      client_width: width,
      scroll_width: document.documentElement.scrollWidth,
      rects,
      overflow: getComputedStyle(element).textOverflow,
      clips,
    };
  });
  expect(geometry.rects.length).toBeGreaterThan(0);
  expect(geometry.scroll_width).toBeLessThanOrEqual(geometry.client_width);
  expect(geometry.overflow).not.toBe('ellipsis');
  for (const rect of geometry.rects) {
    expect(rect.left).toBeGreaterThanOrEqual(0);
    expect(rect.right).toBeLessThanOrEqual(geometry.client_width + 0.5);
    for (const clip of geometry.clips) {
      expect(rect.left).toBeGreaterThanOrEqual(clip.left - 0.5);
      expect(rect.right).toBeLessThanOrEqual(clip.right + 0.5);
    }
  }
  return geometry;
}
async function screenshot(page: Page, info: TestInfo, state: State, name: string) {
  const filename = info.outputPath(name);
  const bytes = await page.screenshot({ path: filename, fullPage: false, animations: 'disabled' });
  expect(bytes.subarray(0, 8).toString('hex')).toBe('89504e470d0a1a0a');
  state.screenshots.push({
    file: state.relative(filename),
    sha256: sha(bytes),
    width: bytes.readUInt32BE(16),
    height: bytes.readUInt32BE(20),
  });
  await info.attach(name, { body: bytes, contentType: 'image/png' });
}
async function run(
  page: Page,
  info: TestInfo,
  scenario: Scenario,
  body: (state: State, manifest: Loaded) => Promise<void>,
) {
  const started = new Date().toISOString(),
    manifest = await readManifest();
  const state = await setup(page, info, manifest, scenario);
  let primary: unknown,
    primaryFailed = false,
    passed = false;
  try {
    await page.goto(manifest.pageUrl);
    await expect(
      page.getByRole('heading', {
        name: manifest.value.release.config.name,
        exact: true,
        level: 1,
      }),
    ).toBeVisible();
    await expect(accounts(page).getByText('本发布登记账户 21 个', { exact: true })).toBeAttached();
    await expect(backtests(page).getByText(/已读取 20 \/ 111 个登记任务/)).toBeAttached();
    await expect(page.getByRole('heading', { name: '尚无本版本观察', exact: true })).toBeAttached();
    await expect(
      page.getByRole('heading', { name: '暂无此类预测记录', exact: true }),
    ).toBeAttached();
    await settled(state);
    await body(state, manifest);
    await settled(state);
    expect(state.requests.every((row) => row.method === 'GET')).toBe(true);
    expect(
      state.requests.some(
        (row) => new URL(row.url).pathname === '/' && row.capture === 'actual_bytes',
      ),
    ).toBe(true);
    expect(
      state.requests.some(
        (row) =>
          /\/assets\/.*\.js$/.test(new URL(row.url).pathname) && row.capture === 'actual_bytes',
      ),
    ).toBe(true);
    expect(
      state.requests.some(
        (row) =>
          /\/assets\/.*\.css$/.test(new URL(row.url).pathname) && row.capture === 'actual_bytes',
      ),
    ).toBe(true);
    for (const [url, digest] of Object.entries(manifest.assets))
      expect(sha(await readFile(new URL(url === '/' ? 'index.html' : url.slice(1), DIST)))).toBe(
        digest,
      );
    expect(sha(await readFile(manifest.filename))).toBe(manifest.hash);
    passed = true;
  } catch (error) {
    primary = error;
    primaryFailed = true;
  }
  try {
    await Promise.all(state.pending);
    let documentId: unknown = null,
      documentCapture = 'unavailable_page_closed';
    if (!page.isClosed()) {
      try {
        documentId = await page.evaluate(() => Reflect.get(window, '__releaseResultsDocument'));
        documentCapture = 'actual';
      } catch {
        documentCapture = 'unavailable_read_failed';
      }
    }
    const proof = {
      contract: 'release-results-live-browser-proof/v1',
      scenario,
      project: info.project.name,
      title: info.title,
      test_id: info.testId,
      started_at: started,
      finished_at: new Date().toISOString(),
      origin: ORIGIN,
      api_origin: API,
      manifest_sha256: manifest.hash,
      assets: manifest.assets,
      viewport: page.viewportSize(),
      browser_version: page.context().browser()!.version(),
      document_id: documentId,
      document_capture: documentCapture,
      received_http: state.requests,
      screenshots: state.screenshots,
      observations: state.observations,
      rejected: state.rejected,
      page_errors: state.errors,
      body_assertions_completed: passed,
      runner_status_at_seal: info.status,
      runner_errors_at_seal: info.errors.map((error) => ({ message: error.message })),
      original_body_error: primaryFailed
        ? {
            name: primary instanceof Error ? primary.name : 'NonError',
            message: primary instanceof Error ? primary.message : String(primary),
            stack: primary instanceof Error ? primary.stack : null,
          }
        : null,
      scope: 'normal-owned-test-api-built-ui_no-worker_no-source-collection_no-real-permission',
    };
    const bytes = Buffer.from(JSON.stringify(proof, null, 2));
    await writeFile(info.outputPath('release-results-live-proof.json'), bytes, { flag: 'wx' });
    await info.attach('release-results-live-proof', {
      body: bytes,
      contentType: 'application/json',
    });
    if (passed && documentCapture !== 'actual') throw new Error('FINAL_BROWSER_STATE_UNAVAILABLE');
  } catch (error) {
    if (!primaryFailed) throw error;
    info.annotations.push({
      type: 'proof_capture_failed',
      description: error instanceof Error ? error.message : String(error),
    });
  }
  if (primaryFailed) throw primary;
}
async function readAllBacktests(page: Page, state: State) {
  const region = backtests(page),
    geometry: unknown[] = [];
  for (const count of [40, 60, 80, 100, 111]) {
    const button = region.getByRole('button', { name: '继续读取20项回测任务', exact: true });
    geometry.push(await control(button));
    const original = await button.elementHandle();
    await button.click();
    await expect(region.locator('.rf-run-list > li')).toHaveCount(count);
    await settled(state);
    const completed =
      count === 111
        ? region.getByRole('button', { name: '已读取全部 111 项回测任务', exact: true })
        : button;
    await expect(completed).toBeFocused();
    expect(await completed.evaluate((element, previous) => element === previous, original)).toBe(
      true,
    );
  }
  expect(state.directoryPages.backtests).toHaveLength(6);
  state.observations.backtest_append_geometry = geometry;
}

test('normal fixed archived release keeps core identity and empty observation/prediction semantics', async ({
  page,
}, info) => {
  await run(page, info, 'core', async (state, manifest) => {
    await expect(page.getByText('已归档 · 只读', { exact: true })).toBeVisible();
    await expect(page.getByText(manifest.value.newer_draft_name, { exact: true })).toHaveCount(0);
    await expect(page.getByRole('textbox')).toHaveCount(0);
    await expect(page.getByRole('combobox')).toHaveCount(0);
    await expect(
      page.getByRole('button', { name: /^(保存|创建|发布|启用|暂停|停止|取消回测|检查预测输入)/ }),
    ).toHaveCount(0);
    const predictions = page.getByRole('region', { name: '本版本预测与评价', exact: true });
    await expect(predictions.locator('.pr-summary').getByText('—', { exact: true })).toHaveCount(1);
    await predictions.getByRole('tab', { name: '历史回填', exact: true }).click();
    await expect(
      predictions.getByRole('heading', { name: '暂无此类预测记录', exact: true }),
    ).toBeAttached();
    await expect(predictions.getByText(/历史回填研究/)).toBeAttached();
    await settled(state);
    expect(
      state.requests.filter(
        (row) =>
          new URL(row.url).pathname === `/api/v1/predictions/releases/${manifest.value.release.id}`,
      ),
    ).toHaveLength(2);
    await page.evaluate(() => scrollTo({ top: 0, behavior: 'instant' }));
    await screenshot(page, info, state, 'core-fixed-release.png');
    state.observations.core_geometry = await textGeometry(
      page.getByRole('region', { name: '精确发布概览', exact: true }),
    );
  });
});

test('normal directory prefixes append all 111 tasks and 21 exact strategy-side accounts', async ({
  page,
}, info) => {
  await run(page, info, 'pagination', async (state, manifest) => {
    await readAllBacktests(page, state);
    expect(await backtests(page).locator('.rf-run-list > li > code').allTextContents()).toEqual(
      manifest.value.backtests.map((row) => row.id),
    );
    const append = accounts(page).getByRole('button', { name: '再读取 20 个账户', exact: true });
    state.observations.account_append_geometry = await control(append);
    await append.click();
    await expect(accounts(page).getByRole('article', { name: /^关联账户 / })).toHaveCount(21);
    await expect(
      accounts(page).getByRole('button', { name: '已读取全部 21 个账户', exact: true }),
    ).toBeFocused();
    await settled(state);
    expect(state.directoryPages.accounts).toHaveLength(2);
    expect(
      await accounts(page)
        .getByRole('article', { name: /^关联账户 / })
        .evaluateAll((nodes) =>
          nodes.map((node) => node.getAttribute('aria-label')!.slice('关联账户 '.length)),
        ),
    ).toEqual(manifest.value.accounts.map((row) => row.account_id));
    const links = await accounts(page)
      .getByRole('link', { name: '查看账户', exact: true })
      .evaluateAll((nodes) => nodes.map((node) => node.getAttribute('href')!));
    expect(links.map((href) => parseAccountTarget(new URL(href, ORIGIN).search))).toEqual(
      manifest.value.accounts.map((row) => ({
        kind: 'account',
        accountId: row.account_id,
        releaseId: manifest.value.release.id,
        instrumentId: row.instrument_id,
        scope: 'fixture',
        includeArchived: true,
      })),
    );
    await show(accounts(page));
    await screenshot(page, info, state, 'accounts-complete-prefix.png');
    state.observations.complete_account_ids = manifest.value.accounts.map((row) => row.account_id);
    state.observations.complete_run_ids = manifest.value.backtests.map((row) => row.id);
  });
});

test('normal pipeline report stays same-page with frozen costs, full large cash and real canvas pixels', async ({
  page,
}, info) => {
  await run(page, info, 'report', async (state, manifest) => {
    const runId = manifest.value.normal_report_run_id;
    if (
      !(await backtests(page).locator('.rf-run-list > li > code').allTextContents()).includes(runId)
    )
      await readAllBacktests(page, state);
    const row = backtests(page)
      .locator('.rf-run-list > li')
      .filter({ has: page.locator('code', { hasText: runId }) });
    const button = row.getByRole('button', { name: '同页查看固定报告', exact: true });
    state.observations.report_control_geometry = await control(button);
    await button.click();
    const report = page.getByRole('region', { name: '历史回测报告', exact: true });
    await expect(report).toBeAttached();
    await settled(state);
    expect(state.references).toHaveLength(1);
    const reference = state.references[0];
    const reportRequest = state.requests.find(
      (request) =>
        new URL(request.url).pathname === `/api/v1/backtests/reports/${manifest.value.report.id}`,
    )!;
    expect(reference.request_id).toBeLessThan(reportRequest.id);
    expect(
      releaseDirectoryMicros(manifest.value.report.created_at)! <=
        releaseDirectoryMicros(reference.value.checked_at)!,
    ).toBe(true);
    state.observations.normal_report_reference = {
      request_id: reference.request_id,
      checked_at: reference.value.checked_at,
      run_id: reference.value.item.id,
      report_id: reference.value.item.report_id,
    };
    const canvas = report.locator('.bt-chart canvas').first();
    await expect(canvas).toBeVisible();
    let bluePixels = 0;
    await expect
      .poll(async () => {
        bluePixels = await canvas.evaluate((element) => {
          const context = (element as HTMLCanvasElement).getContext('2d')!;
          const pixels = context.getImageData(
            0,
            0,
            (element as HTMLCanvasElement).width,
            (element as HTMLCanvasElement).height,
          ).data;
          let blue = 0;
          for (let index = 0; index < pixels.length; index += 4)
            if (
              pixels[index] >= 30 &&
              pixels[index] <= 90 &&
              pixels[index + 1] >= 70 &&
              pixels[index + 1] <= 150 &&
              pixels[index + 2] >= 150 &&
              pixels[index + 2] <= 245 &&
              pixels[index + 2] - pixels[index] > 60 &&
              pixels[index + 3] > 0
            )
              blue++;
          return blue;
        });
        return bluePixels;
      })
      .toBeGreaterThan(20);
    state.observations.canvas_blue_pixels = bluePixels;
    await expect(
      report.getByText('策略费用合计', { exact: true }).locator('..').locator('dd'),
    ).toHaveText(backtestNumeric(manifest.value.report.result.strategy_metrics.fees));
    await show(report);
    await screenshot(page, info, state, 'normal-fixed-report.png');
    await show(canvas);
    const canvasBox = await canvas.boundingBox();
    expect(canvasBox).not.toBeNull();
    const canvasViewport = await page.evaluate(() => ({
      width: document.documentElement.clientWidth,
      height: innerHeight,
      header_bottom: document.querySelector('.site-header')!.getBoundingClientRect().bottom,
    }));
    expect(canvasBox!.x).toBeGreaterThanOrEqual(0);
    expect(canvasBox!.x + canvasBox!.width).toBeLessThanOrEqual(canvasViewport.width);
    expect(canvasBox!.y).toBeGreaterThanOrEqual(canvasViewport.header_bottom);
    expect(canvasBox!.y + canvasBox!.height).toBeLessThanOrEqual(canvasViewport.height);
    state.observations.canvas_geometry = { box: canvasBox, viewport: canvasViewport };
    await screenshot(page, info, state, 'normal-report-complete-canvas.png');
    await report.getByText('数据、成本与可复现清单', { exact: true }).click();
    const frozenInput = manifest.value.report.result.manifest.input;
    const cash = backtestNumeric(frozenInput.initial_cash);
    const amount = report.getByText('初始资金', { exact: true }).locator('..').locator('dd');
    await expect(amount).toBeVisible();
    expect(cash).toBe('999,999,999,999.99');
    await expect(amount).toHaveText(`${cash} ${frozenInput.currency}`);
    await show(amount.locator('..'));
    const cashField = await amount.locator('..').evaluate((element) => {
      const rect = element.getBoundingClientRect();
      return {
        top: rect.top,
        bottom: rect.bottom,
        header_bottom: document.querySelector('.site-header')!.getBoundingClientRect().bottom,
        viewport_height: innerHeight,
      };
    });
    expect(cashField.top).toBeGreaterThanOrEqual(cashField.header_bottom);
    expect(cashField.bottom).toBeLessThanOrEqual(cashField.viewport_height);
    state.observations.full_initial_cash_field_geometry = cashField;
    state.observations.full_initial_cash_geometry = await textGeometry(amount);
    expect(await amount.textContent()).toBe(`999,999,999,999.99 ${frozenInput.currency}`);
    await expect(report.getByText(manifest.value.report.id, { exact: true })).toBeVisible();
    await expect(report.getByText(/最低费用 \/ 滑点/)).toBeVisible();
    await expect(
      report.getByText('最低费用 / 滑点', { exact: true }).locator('..').locator('dd'),
    ).toHaveText(
      `${frozenInput.rules.minimum_fee} ${frozenInput.currency} / ${frozenInput.rules.slippage_bps} bps`,
    );
    state.observations.original_frozen_rules = frozenInput.rules;
    state.observations.original_frozen_strategy = frozenInput.strategy;
    expect(
      state.requests.filter(
        (row) =>
          new URL(row.url).pathname === `/api/v1/backtests/reports/${manifest.value.report.id}`,
      ),
    ).toHaveLength(1);
    await screenshot(page, info, state, 'normal-report-full-cash-and-evidence.png');
    const exports = report.getByRole('button', { name: /^导出/ });
    await expect(exports).toHaveCount(2);
    for (const button of await exports.all()) await expect(button).toBeDisabled();
    const configuration = page.getByRole('region', { name: '发布配置与依据', exact: true });
    await configuration.getByText('展开冻结配置与发布依据', { exact: true }).click();
    const fields =
      manifest.value.release.config.algorithm_id === 'dual-ma'
        ? [
            ['短均线周期', `${manifest.value.release.config.parameters.fast_period} 个交易日`],
            ['长均线周期', `${manifest.value.release.config.parameters.slow_period} 个交易日`],
          ]
        : [
            ['观察间隔', `${manifest.value.release.config.parameters.lookback} 个交易间隔`],
            ['动量阈值（比例）', String(manifest.value.release.config.parameters.threshold_ratio)],
          ];
    for (const [label, value] of fields)
      await expect(
        configuration.getByText(label, { exact: true }).locator('..').locator('dd'),
      ).toHaveText(value);
    state.observations.visible_release_parameters = fields;
  });
});

test('same-page section navigation and full frozen identifiers stay legible without extra business reads', async ({
  page,
}, info) => {
  await run(page, info, 'navigation', async (state, manifest) => {
    const documentId = await page.evaluate(() => Reflect.get(window, '__releaseResultsDocument'));
    const count = state.requests.length;
    const navigation = page.getByRole('navigation', { name: '本版本结果区块', exact: true });
    for (const name of ['运行与观察', '预测与评价', '历史回测', '关联账户', '冻结配置']) {
      const link = navigation.getByRole('link', { name, exact: true });
      await control(link);
      await link.click();
      const target = page.locator((await link.getAttribute('href'))!);
      await expect(target).toBeVisible();
    }
    const configuration = page.getByRole('region', { name: '发布配置与依据', exact: true });
    await configuration.getByText('展开冻结配置与发布依据', { exact: true }).click();
    await expect(configuration.getByText(manifest.value.release.id, { exact: true })).toBeVisible();
    await expect(
      configuration.getByText(manifest.value.release.config_hash, { exact: true }),
    ).toBeVisible();
    await show(configuration.getByText(manifest.value.release.id, { exact: true }));
    state.observations.full_release_id_geometry = await textGeometry(
      configuration.getByText(manifest.value.release.id, { exact: true }),
    );
    state.observations.full_config_hash_geometry = await textGeometry(
      configuration.getByText(manifest.value.release.config_hash, { exact: true }),
    );
    await screenshot(page, info, state, 'frozen-configuration-inline.png');
    const first = accounts(page).getByRole('article', {
      name: `关联账户 ${manifest.value.accounts[0].account_id}`,
      exact: true,
    });
    await first.getByText('查看账户与发布标识', { exact: true }).click();
    await show(first);
    state.observations.full_account_id_geometry = await textGeometry(
      first.getByText(manifest.value.accounts[0].account_id, { exact: true }),
    );
    await screenshot(page, info, state, 'account-identifiers-inline.png');
    await settled(state);
    expect(state.requests).toHaveLength(count);
    expect(await page.evaluate(() => Reflect.get(window, '__releaseResultsDocument'))).toBe(
      documentId,
    );
  });
});
