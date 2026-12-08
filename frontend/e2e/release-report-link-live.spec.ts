/** Normal owned TEST API and existing built UI; allow-only routes never replace a response. */
import { createHash } from 'node:crypto';
import { readFile, readdir, stat, writeFile } from 'node:fs/promises';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import {
  expect,
  test,
  type BrowserContext,
  type Locator,
  type Page,
  type Request,
  type TestInfo,
} from '@playwright/test';
import type { Release } from '../src/strategies/api';
import { parseBacktestReport, type BacktestReport } from '../src/strategies/backtest-api';
import { bindReleaseBacktestReport } from '../src/strategies/release-backtest-report';
import { backtestNumeric } from '../src/strategies/backtest-report-format';
import { parseFocusedRelease } from '../src/strategies/release-focus-api';
import { isObservationRuntime } from '../src/strategies/observation-api';
import {
  parseReleaseAccounts,
  parseReleaseBacktests,
  releaseDirectoryMicros,
  type ReleaseAccountsPage,
  type ReleaseBacktestsPage,
} from '../src/strategies/release-directory-api';
import {
  parseReleaseBacktestReference,
  validReleaseReportTarget,
  type ReleaseBacktestReference,
} from '../src/strategies/release-report-target-api';
import {
  parseStrategyTarget,
  strategyTargetUrl,
  type ReleaseReportTarget,
} from '../src/strategies/strategy-links';
import { historyEntryKey, historyEntryPosition } from '../src/navigation-history';

const enabled =
  process.env.LAICAI_RELEASE_REPORT_LINK_LIVE_E2E === '1' &&
  process.env.LAICAI_E2E_DATABASE_ISOLATED === '1';
test.skip(!enabled, 'Explicit normal owned TEST release-report-link opt-ins required');
const ORIGIN = 'http://127.0.0.1:4187';
const API = 'http://127.0.0.1:8048';
const ARTIFACTS = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '../../artifacts');
const DIST = new URL('../dist/', import.meta.url);
const sha = (bytes: Buffer | string) => createHash('sha256').update(bytes).digest('hex');
type Target = {
  target: ReleaseReportTarget;
  reference: ReleaseBacktestReference;
  report: BacktestReport;
};
type Manifest = {
  contract: 'release-report-link-live-browser/v1';
  schema_revision: '0046_forward_simulation';
  api_origin: typeof API;
  origin: typeof ORIGIN;
  created_at: string;
  release: Release;
  newer_draft_name: string;
  accounts: ReleaseAccountsPage;
  backtests: ReleaseBacktestsPage;
  targets: [Target, Target];
};
type Scenario = 'cold' | 'history' | 'reload' | 'collapse';
type Http = {
  id: number;
  page: string;
  document_epoch: number;
  phase: string;
  resource_type: string;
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
function exact(value: object, fields: string[]) {
  expect(Object.keys(value).sort()).toEqual([...fields].sort());
}
function owned(value: string | undefined) {
  expect(typeof value).toBe('string');
  expect(path.isAbsolute(value!)).toBe(true);
  const result = path.resolve(value!);
  expect(result.startsWith(ARTIFACTS + path.sep)).toBe(true);
  return result;
}
function queryIs(url: URL, fields: Record<string, string>) {
  return (
    [...url.searchParams].length === Object.keys(fields).length &&
    Object.entries(fields).every(
      ([key, value]) =>
        url.searchParams.getAll(key).length === 1 && url.searchParams.get(key) === value,
    )
  );
}
function micros(value: unknown) {
  const parsed = releaseDirectoryMicros(value);
  expect(parsed).not.toBeNull();
  return parsed!;
}
function withoutChecked<T extends { checked_at: string }>(value: T) {
  const { checked_at, ...fixed } = value;
  micros(checked_at);
  return fixed;
}
async function loadManifest() {
  const filename = owned(process.env.LAICAI_RELEASE_REPORT_LINK_BROWSER_MANIFEST);
  expect((await stat(filename)).size).toBeLessThanOrEqual(8 * 1024 * 1024);
  const bytes = await readFile(filename),
    value = JSON.parse(bytes.toString('utf8')) as Manifest;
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
    'targets',
  ]);
  expect(value.contract).toBe('release-report-link-live-browser/v1');
  expect(value.schema_revision).toBe('0046_forward_simulation');
  expect(value.api_origin).toBe(API);
  expect(value.origin).toBe(ORIGIN);
  micros(value.created_at);
  const release = value.release,
    instrument = release.config.instrument_ids[0];
  expect(instrument).toMatch(/^TEST:/);
  expect(
    parseFocusedRelease(release, {
      releaseId: release.id,
      instrumentId: instrument,
      scope: 'fixture',
    }),
  ).toEqual(release);
  expect(release.archived).toBe(true);
  expect(value.newer_draft_name).not.toBe(release.config.name);
  expect(value.newer_draft_name.length).toBeGreaterThan(0);
  expect(await parseReleaseAccounts(value.accounts, release)).toEqual(value.accounts);
  expect(await parseReleaseBacktests(value.backtests, release)).toEqual(value.backtests);
  expect(value.accounts.items).toHaveLength(20);
  expect(value.accounts.total_count).toBe(21);
  expect(value.backtests.items).toHaveLength(20);
  expect(value.backtests.total_count).toBe(111);
  expect(value.targets).toHaveLength(2);
  for (const selected of value.targets) {
    exact(selected, ['target', 'reference', 'report']);
    expect(validReleaseReportTarget(selected.target)).toBe(true);
    expect(parseReleaseBacktestReference(selected.reference, release, selected.target)).toEqual(
      selected.reference,
    );
    expect(
      bindReleaseBacktestReport(
        parseBacktestReport(selected.report, selected.reference.item),
        release,
        selected.reference.item,
      ),
    ).toEqual(selected.report);
    expect(micros(selected.report.created_at) <= micros(selected.reference.checked_at)).toBe(true);
    expect(
      selected.report.result.series.filter((point) => point.strategy.nav !== null).length,
    ).toBeGreaterThanOrEqual(2);
  }
  expect(value.targets[0].target.runId).not.toBe(value.targets[1].target.runId);
  expect(value.backtests.items.some((run) => run.id === value.targets[0].target.runId)).toBe(false);
  expect(value.backtests.items.some((run) => run.id === value.targets[1].target.runId)).toBe(true);
  expect(value.targets[1].report.result.manifest.input.initial_cash).toBe('999999999999.99');
  const assets: Record<string, string> = { '/': sha(await readFile(new URL('index.html', DIST))) };
  for (const name of (await readdir(new URL('assets/', DIST))).sort()) {
    expect(name).toMatch(/^[A-Za-z0-9_-][A-Za-z0-9._-]*$/);
    assets['/assets/' + name] = sha(await readFile(new URL('assets/' + name, DIST)));
  }
  // Only preserve these latent account return parameters; do not claim an account-list admission.
  const base = new URL('/?page=simulation', ORIGIN);
  base.searchParams.set('simulation_scope', 'fixture');
  base.searchParams.set('account', value.accounts.items[0].account_id);
  base.searchParams.set('include_archived', '1');
  base.searchParams.set('accounts_context', value.accounts.context);
  const urls = value.targets.map(
    (selected) =>
      ORIGIN +
      strategyTargetUrl(
        {
          kind: 'release',
          releaseId: release.id,
          instrumentId: instrument,
          scope: 'fixture',
          report: selected.target,
        },
        base.href,
      ),
  );
  const closedUrl =
    ORIGIN +
    strategyTargetUrl(
      { kind: 'release', releaseId: release.id, instrumentId: instrument, scope: 'fixture' },
      base.href,
    );
  return { value, filename, hash: sha(bytes), assets, urls, closedUrl };
}
type Loaded = Awaited<ReturnType<typeof loadManifest>>;
function createState(info: TestInfo) {
  const output = owned(process.env.LAICAI_RELEASE_REPORT_LINK_BROWSER_OUTPUT);
  return {
    output,
    info,
    phase: 'initial',
    requests: [] as Http[],
    pending: [] as Promise<void>[],
    rejected: [] as string[],
    errors: [] as string[],
    screenshots: [] as { file: string; sha256: string; width: number; height: number }[],
    documents: [] as {
      phase: string;
      page: string;
      document_epoch: number;
      id: string;
      url: string;
      state: unknown;
      scroll_y: number;
      client_width: number;
    }[],
    observations: {} as Record<string, unknown>,
    channels: new Map<Page, { name: string; epoch: number }>(),
    contexts: [] as BrowserContext[],
    references: [] as {
      id: number;
      page: string;
      epoch: number;
      target: ReleaseReportTarget;
      checked_at: string;
    }[],
    reports: [] as {
      id: number;
      page: string;
      epoch: number;
      target: ReleaseReportTarget;
      created_at: string;
    }[],
    relative: (filename: string) => path.relative(output, filename).split(path.sep).join('/'),
  };
}
type State = ReturnType<typeof createState>;
async function attach(
  page: Page,
  state: State,
  loaded: Loaded,
  label: string,
  mode: 'real' | 'demo',
) {
  const manifest = loaded.value,
    release = manifest.release,
    prefix = `/api/v1/strategies/releases/${release.id}`;
  const channel = { name: label, epoch: 0 };
  state.channels.set(page, channel);
  const rows = new Map<Request, Http>();
  const platformScope = mode === 'demo' ? 'fixture' : 'real';
  function allowed(url: URL) {
    const pathname = decodeURIComponent(url.pathname);
    if ([prefix, prefix + '/runtime'].includes(pathname)) return queryIs(url, {});
    if (pathname === prefix + '/observations') return queryIs(url, { limit: '20' });
    if (pathname === `/api/v1/predictions/releases/${release.id}`)
      return queryIs(url, { scope: 'formal', limit: '20' });
    for (const kind of ['accounts', 'backtests'] as const)
      if (pathname === prefix + '/' + kind)
        return queryIs(url, {
          scope: 'fixture',
          instrument_id: release.config.instrument_ids[0],
          limit: '20',
          ...(kind === 'accounts' ? { include_archived: 'true' } : {}),
        });
    for (const selected of manifest.targets) {
      if (pathname === `${prefix}/backtests/${selected.target.runId}`)
        return queryIs(url, {
          scope: 'fixture',
          instrument_id: release.config.instrument_ids[0],
          report_id: selected.target.reportId,
        });
      if (pathname === `/api/v1/backtests/reports/${selected.target.reportId}`)
        return queryIs(url, {});
    }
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
      return queryIs(url, { scope: platformScope });
    return (
      pathname === '/api/v1/system/alerts' &&
      queryIs(url, { scope: platformScope, status: 'active', limit: '20' })
    );
  }
  page.on('pageerror', (error) => state.errors.push(`pageerror:${error.name}:${error.message}`));
  page.on('request', (request) => {
    if (request.resourceType() === 'document') channel.epoch++;
    const row: Http = {
      id: state.requests.length + 1,
      page: channel.name,
      document_epoch: channel.epoch,
      phase: state.phase,
      resource_type: request.resourceType(),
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
    state.requests.push(row);
    rows.set(request, row);
  });
  page.on('requestfailed', (request) => {
    const row = rows.get(request);
    if (row) row.failure = request.failure()?.errorText ?? 'request_failed';
  });
  page.on('response', (response) => {
    state.pending.push(
      (async () => {
        const row = rows.get(response.request());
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
          const filename = state.info.outputPath(`http-${String(row.id).padStart(4, '0')}.bin`);
          row.body_file = state.relative(filename);
          row.body_bytes = bytes.length;
          row.body_sha256 = sha(bytes);
          await writeFile(filename, bytes, { flag: 'wx' });
          const url = new URL(row.url),
            pathname = decodeURIComponent(url.pathname);
          if (!pathname.startsWith('/api/'))
            expect(row.body_sha256).toBe(loaded.assets[url.pathname]);
          else {
            expect(row.status).toBe(200);
            expect(response.headers()['cache-control']).toBe('no-store');
            const value = JSON.parse(bytes.toString('utf8')) as Record<string, unknown>;
            if (pathname === prefix) expect(value).toEqual(release);
            else if (pathname === prefix + '/runtime') {
              expect(isObservationRuntime(value, release)).toBe(true);
              expect(value.latest_observation).toBeNull();
            } else if (pathname === prefix + '/observations') {
              expect(value).toMatchObject({
                release_id: release.id,
                instrument_id: release.config.instrument_ids[0],
                config_hash: release.config_hash,
                code_hash: release.code_hash,
                data_mode: 'fixture',
                items: [],
                next_cursor: null,
              });
              micros(value.as_of);
            } else if (pathname === `/api/v1/predictions/releases/${release.id}`) {
              expect(value).toMatchObject({
                release_id: release.id,
                instrument_id: release.config.instrument_ids[0],
                data_mode: 'fixture',
                scope: 'formal',
                target: release.config.prediction_target,
                items: [],
                next_cursor: null,
                reason_code: 'NO_PREDICTIONS',
              });
              micros(value.as_of);
            } else if (pathname === prefix + '/accounts') {
              const current = await parseReleaseAccounts(value, release);
              expect(withoutChecked(current)).toEqual(withoutChecked(manifest.accounts));
            } else if (pathname === prefix + '/backtests') {
              const current = await parseReleaseBacktests(value, release);
              expect(withoutChecked(current)).toEqual(withoutChecked(manifest.backtests));
            } else {
              const selected = manifest.targets.find(
                (target) =>
                  pathname === `${prefix}/backtests/${target.target.runId}` ||
                  pathname === `/api/v1/backtests/reports/${target.target.reportId}`,
              );
              if (selected && pathname.startsWith(prefix + '/backtests/')) {
                const current = parseReleaseBacktestReference(value, release, selected.target);
                expect(withoutChecked(current)).toEqual(withoutChecked(selected.reference));
                state.references.push({
                  id: row.id,
                  page: row.page,
                  epoch: row.document_epoch,
                  target: selected.target,
                  checked_at: current.checked_at,
                });
              } else if (selected) {
                const current = bindReleaseBacktestReport(
                  parseBacktestReport(value, selected.reference.item),
                  release,
                  selected.reference.item,
                );
                expect(current).toEqual(selected.report);
                state.reports.push({
                  id: row.id,
                  page: row.page,
                  epoch: row.document_epoch,
                  target: selected.target,
                  created_at: current.created_at,
                });
              }
            }
          }
          row.capture = 'actual_bytes';
        } catch (error) {
          row.capture = 'failed';
          state.errors.push(
            `successful_body_or_contract_failed:${row.id}:${error instanceof Error ? error.name : 'unknown'}`,
          );
        } finally {
          row.finished_at = new Date().toISOString();
        }
      })().catch((error: unknown) => {
        state.errors.push(
          `response_capture_failed:${error instanceof Error ? error.name : 'unknown'}`,
        );
      }),
    );
  });
  await page.routeWebSocket('**/*', (socket) => {
    state.rejected.push('websocket');
    socket.close();
  });
  await page.addInitScript((selectedMode) => {
    const marker = 'laicai.release-report-link-test-session';
    if (sessionStorage.getItem(marker) !== '1') {
      sessionStorage.clear();
      localStorage.clear();
      sessionStorage.setItem(marker, '1');
    }
    sessionStorage.setItem('laicai.mode', JSON.stringify(selectedMode));
    Reflect.set(window, '__releaseReportLinkDocument', crypto.randomUUID());
  }, mode);
  await page.route('**/*', async (route) => {
    const request = route.request(),
      url = new URL(request.url());
    const asset =
      url.pathname in loaded.assets &&
      (url.pathname === '/'
        ? [...loaded.urls, loaded.closedUrl].some(
            (allowedUrl) => url.search === new URL(allowedUrl).search,
          )
        : !url.search);
    if (
      url.origin !== ORIGIN ||
      request.method() !== 'GET' ||
      (url.pathname.startsWith('/api/') ? !allowed(url) : !asset)
    ) {
      state.rejected.push(`${request.method()}:${url.pathname}${url.search}`);
      await route.abort('blockedbyclient');
      return;
    }
    await route.continue();
  });
}
async function settled(state: State) {
  await expect
    .poll(() => state.requests.every((row) => row.failure !== null || row.capture !== 'pending'))
    .toBe(true);
  await Promise.all(state.pending);
  expect(state.errors).toEqual([]);
  expect(state.rejected).toEqual([]);
  expect(
    state.requests.every(
      (row) =>
        row.method === 'GET' &&
        row.status === 200 &&
        row.capture === 'actual_bytes' &&
        row.failure === null,
    ),
  ).toBe(true);
  for (const report of state.reports) {
    const reference = [...state.references]
      .reverse()
      .find(
        (item) =>
          item.id < report.id &&
          item.page === report.page &&
          item.epoch === report.epoch &&
          item.target.runId === report.target.runId &&
          item.target.reportId === report.target.reportId,
      );
    expect(reference).toBeDefined();
    expect(micros(report.created_at) <= micros(reference!.checked_at)).toBe(true);
  }
}
const directory = (page: Page) => page.getByRole('region', { name: '本版本历史回测', exact: true });
const slot = (page: Page) => page.locator('#release-backtest-report');
const reportView = (page: Page) =>
  slot(page).getByRole('region', { name: '历史回测报告', exact: true });
async function ready(page: Page, state: State, loaded: Loaded, selected: Target) {
  const release = loaded.value.release;
  await expect(
    page.getByRole('heading', { name: release.config.name, level: 1, exact: true }),
  ).toBeVisible();
  await expect(slot(page)).toHaveCount(1);
  for (const [name, value] of Object.entries({
    run: selected.target.runId,
    id: selected.target.reportId,
    release: release.id,
    instrument: release.config.instrument_ids[0],
    scope: 'fixture',
    state: 'ready',
    'chart-required': 'true',
  }))
    await expect(slot(page)).toHaveAttribute('data-release-report-' + name, value);
  await expect(reportView(page)).toBeAttached();
  await expect(reportView(page).locator('.bt-chart canvas').first()).toBeVisible();
  await expect(directory(page).getByText(/已读取 20 \/ 111 个登记任务/)).toBeAttached();
  await expect(
    page
      .getByRole('region', { name: '关联前瞻账户', exact: true })
      .getByText('本发布登记账户 21 个', { exact: true }),
  ).toBeAttached();
  await expect(page.getByText(loaded.value.newer_draft_name, { exact: true })).toHaveCount(0);
  const target = parseStrategyTarget(new URL(page.url()).search);
  expect(target).toEqual({
    kind: 'release',
    releaseId: release.id,
    instrumentId: release.config.instrument_ids[0],
    scope: 'fixture',
    report: selected.target,
  });
  const link = new URL(
    (await slot(page).getByRole('link', { name: '报告直链', exact: true }).getAttribute('href'))!,
    ORIGIN,
  );
  expect(parseStrategyTarget(link.search)).toEqual(target);
  await settled(state);
}
async function observe(page: Page, state: State, phase: string) {
  const value = await page.evaluate(() => ({
    id: Reflect.get(window, '__releaseReportLinkDocument') as string,
    url: location.href,
    state: history.state as unknown,
    scroll_y: scrollY,
    client_width: document.documentElement.clientWidth,
  }));
  expect(value.id).toMatch(/^[a-f0-9-]{36}$/);
  const channel = state.channels.get(page)!;
  state.documents.push({ phase, page: channel.name, document_epoch: channel.epoch, ...value });
  return value;
}
async function show(subject: Locator) {
  await subject.evaluate((element) => {
    const header = document.querySelector('.site-header')!.getBoundingClientRect();
    scrollTo({
      top: scrollY + element.getBoundingClientRect().top - header.bottom - 16,
      behavior: 'instant',
    });
  });
}
async function automaticPosition(subject: Locator) {
  await expect
    .poll(async () =>
      subject.evaluate((element) => {
        const top = element.getBoundingClientRect().top;
        const header = document.querySelector('.site-header')!.getBoundingClientRect().bottom;
        const margin = Number.parseFloat(getComputedStyle(element).scrollMarginTop) || 0;
        return top >= header - 0.5 && top <= Math.max(header, margin) + 2;
      }),
    )
    .toBe(true);
  return subject.evaluate((element) => ({
    top: element.getBoundingClientRect().top,
    header_bottom: document.querySelector('.site-header')!.getBoundingClientRect().bottom,
    scroll_margin_top: getComputedStyle(element).scrollMarginTop,
    scroll_y: scrollY,
  }));
}
async function geometry(subject: Locator, button = false) {
  const value = await subject.evaluate((element) => {
    const box = element.getBoundingClientRect(),
      range = document.createRange();
    range.selectNodeContents(element);
    const clips: { left: number; right: number }[] = [];
    for (let ancestor: Element | null = element; ancestor; ancestor = ancestor.parentElement)
      if (['hidden', 'clip', 'auto', 'scroll'].includes(getComputedStyle(ancestor).overflowX)) {
        const bounds = ancestor.getBoundingClientRect();
        clips.push({
          left: bounds.left + ancestor.clientLeft,
          right: bounds.left + ancestor.clientLeft + ancestor.clientWidth,
        });
      }
    const hit = document.elementFromPoint(box.left + box.width / 2, box.top + box.height / 2);
    return {
      text: element.textContent,
      width: box.width,
      height: box.height,
      left: box.left,
      right: box.right,
      top: box.top,
      bottom: box.bottom,
      client_width: document.documentElement.clientWidth,
      scroll_width: document.documentElement.scrollWidth,
      viewport_height: innerHeight,
      header_bottom: document.querySelector('.site-header')!.getBoundingClientRect().bottom,
      text_overflow: getComputedStyle(element).textOverflow,
      hit: hit === element || element.contains(hit),
      text_rects: [...range.getClientRects()].map((rect) => ({
        left: rect.left,
        right: rect.right,
        top: rect.top,
        bottom: rect.bottom,
      })),
      clips,
    };
  });
  expect(value.scroll_width).toBeLessThanOrEqual(value.client_width);
  expect(value.left).toBeGreaterThanOrEqual(0);
  expect(value.right).toBeLessThanOrEqual(value.client_width + 0.5);
  expect(value.top).toBeGreaterThanOrEqual(value.header_bottom);
  expect(value.bottom).toBeLessThanOrEqual(value.viewport_height);
  expect(value.text_overflow).not.toBe('ellipsis');
  for (const rect of value.text_rects) {
    expect(rect.left).toBeGreaterThanOrEqual(0);
    expect(rect.right).toBeLessThanOrEqual(value.client_width + 0.5);
    for (const clip of value.clips) {
      expect(rect.left).toBeGreaterThanOrEqual(clip.left - 0.5);
      expect(rect.right).toBeLessThanOrEqual(clip.right + 0.5);
    }
  }
  if (button) {
    expect(value.width).toBeGreaterThanOrEqual(44);
    expect(value.height).toBeGreaterThanOrEqual(44);
    expect(value.hit).toBe(true);
  }
  return value;
}
async function screenshot(page: Page, state: State, name: string) {
  const filename = state.info.outputPath(name),
    bytes = await page.screenshot({ path: filename, fullPage: false, animations: 'disabled' });
  expect(bytes.subarray(0, 8).toString('hex')).toBe('89504e470d0a1a0a');
  state.screenshots.push({
    file: state.relative(filename),
    sha256: sha(bytes),
    width: bytes.readUInt32BE(16),
    height: bytes.readUInt32BE(20),
  });
  await state.info.attach(name, { body: bytes, contentType: 'image/png' });
}
async function savedPosition(page: Page) {
  await expect
    .poll(async () =>
      page.evaluate(
        () =>
          !!history.state?.laicaiEntryId &&
          history.state.laicaiEntryScrollKey === history.state.laicaiEntryId &&
          typeof history.state.laicaiEntryScroll === 'number' &&
          history.state.laicaiEntryScroll > 0 &&
          Math.abs(history.state.laicaiEntryScroll - scrollY) <= 1,
      ),
    )
    .toBe(true);
  return page.evaluate(() => ({
    top: scrollY,
    key: history.state.laicaiEntryId as string,
    state: history.state as unknown,
  }));
}
function directoryCounts(state: State, loaded: Loaded) {
  const prefix = `/api/v1/strategies/releases/${loaded.value.release.id}`;
  return ['accounts', 'backtests'].map(
    (kind) =>
      state.requests.filter((row) => new URL(row.url).pathname === prefix + '/' + kind).length,
  );
}
function targetCounts(state: State, loaded: Loaded) {
  return loaded.value.targets.map((selected) => ({
    target: selected.target,
    references: state.references.filter((row) => row.target.runId === selected.target.runId).length,
    reports: state.reports.filter((row) => row.target.runId === selected.target.runId).length,
  }));
}
async function run(
  page: Page,
  info: TestInfo,
  scenario: Scenario,
  body: (state: State, loaded: Loaded) => Promise<void>,
  mode: 'real' | 'demo' = 'real',
) {
  const started = new Date().toISOString(),
    loaded = await loadManifest(),
    state = createState(info);
  await attach(page, state, loaded, 'main', mode);
  let primary: unknown,
    failed = false,
    passed = false;
  try {
    await page.goto(loaded.urls[0]);
    await ready(page, state, loaded, loaded.value.targets[0]);
    await body(state, loaded);
    await settled(state);
    const groups = new Map<string, Http[]>();
    for (const row of state.requests) {
      const key = `${row.page}:${row.document_epoch}`;
      groups.set(key, [...(groups.get(key) ?? []), row]);
    }
    for (const rows of groups.values()) {
      expect(rows.filter((row) => row.resource_type === 'document')).toHaveLength(1);
      expect(rows.some((row) => /\/assets\/.*\.js$/.test(new URL(row.url).pathname))).toBe(true);
      expect(rows.some((row) => /\/assets\/.*\.css$/.test(new URL(row.url).pathname))).toBe(true);
      const prefix = `/api/v1/strategies/releases/${loaded.value.release.id}`;
      for (const kind of ['accounts', 'backtests'])
        expect(
          rows.filter((row) => new URL(row.url).pathname === `${prefix}/${kind}`),
        ).toHaveLength(1);
    }
    for (const [url, digest] of Object.entries(loaded.assets))
      expect(sha(await readFile(new URL(url === '/' ? 'index.html' : url.slice(1), DIST)))).toBe(
        digest,
      );
    expect(sha(await readFile(loaded.filename))).toBe(loaded.hash);
    expect(state.documents.length).toBeGreaterThan(0);
    passed = true;
  } catch (error) {
    primary = error;
    failed = true;
  }
  const cleanupErrors: string[] = [];
  for (const context of state.contexts)
    try {
      await context.close();
    } catch (error) {
      cleanupErrors.push(error instanceof Error ? error.name : 'unknown');
    }
  try {
    await Promise.all(state.pending);
    const proof = {
      contract: 'release-report-link-live-browser-proof/v1',
      scenario,
      project: info.project.name,
      title: info.title,
      test_id: info.testId,
      started_at: started,
      finished_at: new Date().toISOString(),
      origin: ORIGIN,
      api_origin: API,
      manifest_sha256: loaded.hash,
      assets: loaded.assets,
      viewport: page.viewportSize(),
      browser_version: page.context().browser()!.version(),
      received_http: state.requests,
      screenshots: state.screenshots,
      documents: state.documents,
      references: state.references,
      reports: state.reports,
      observations: state.observations,
      target_counts: targetCounts(state, loaded),
      rejected: state.rejected,
      page_errors: state.errors,
      body_assertions_completed: passed,
      runner_status_at_seal: info.status,
      runner_errors_at_seal: info.errors.map((error) => ({ message: error.message })),
      original_body_error: failed
        ? {
            name: primary instanceof Error ? primary.name : 'NonError',
            message: primary instanceof Error ? primary.message : String(primary),
            stack: primary instanceof Error ? primary.stack : null,
          }
        : null,
      owned_contexts_closed: cleanupErrors.length === 0,
      context_cleanup_errors: cleanupErrors,
      scope:
        'normal-owned-test-api-built-ui_exact-report-selection_no-worker_no-source-no-real-permission',
    };
    await writeFile(
      info.outputPath('release-report-link-live-proof.json'),
      JSON.stringify(proof, null, 2),
      { flag: 'wx' },
    );
    if (passed && cleanupErrors.length) throw new Error('OWNED_CONTEXT_CLOSE_UNCONFIRMED');
  } catch (error) {
    if (!failed) throw error;
    info.annotations.push({
      type: 'proof_capture_failed',
      description: error instanceof Error ? error.name : 'unknown',
    });
  }
  if (failed) throw primary;
}

test('cold old fixed report outside the first twenty reads directly even in global demo', async ({
  page,
}, info) => {
  await run(
    page,
    info,
    'cold',
    async (state, loaded) => {
      expect(await page.evaluate(() => sessionStorage.getItem('laicai.mode'))).toBe('"demo"');
      const selected = loaded.value.targets[0];
      state.observations.automatic_cold_position = await automaticPosition(slot(page));
      expect(
        await directory(page).locator('.rf-run-list > li > code').allTextContents(),
      ).not.toContain(selected.target.runId);
      state.observations.selected_identity = await observe(page, state, 'cold-a');
      expect(directoryCounts(state, loaded)).toEqual([1, 1]);
      expect(targetCounts(state, loaded).map((item) => [item.references, item.reports])).toEqual([
        [1, 1],
        [0, 0],
      ]);
      await show(slot(page).locator('.rf-result-toolbar').first());
      state.observations.selected_id_geometry = await geometry(
        slot(page).locator('.rf-result-toolbar').first(),
      );
      await screenshot(page, state, 'cold-a-target.png');
      const canvas = reportView(page).locator('.bt-chart canvas').first();
      await show(canvas);
      state.observations.canvas_geometry = await geometry(canvas);
      let blue = 0;
      await expect
        .poll(async () => {
          blue = await canvas.evaluate((element) => {
            const pixels = (element as HTMLCanvasElement)
              .getContext('2d')!
              .getImageData(
                0,
                0,
                (element as HTMLCanvasElement).width,
                (element as HTMLCanvasElement).height,
              ).data;
            let count = 0;
            for (let i = 0; i < pixels.length; i += 4)
              if (
                pixels[i] >= 30 &&
                pixels[i] <= 90 &&
                pixels[i + 1] >= 70 &&
                pixels[i + 1] <= 150 &&
                pixels[i + 2] >= 150 &&
                pixels[i + 2] <= 245 &&
                pixels[i + 2] - pixels[i] > 60 &&
                pixels[i + 3] > 0
              )
                count++;
            return count;
          });
          return blue;
        })
        .toBeGreaterThan(20);
      state.observations.canvas_blue_pixels = blue;
      await screenshot(page, state, 'cold-a-complete-canvas.png');
    },
    'demo',
  );
});

test('report choice creates an owned entry and native back forward reread only each exact report', async ({
  page,
}, info) => {
  await run(page, info, 'history', async (state, loaded) => {
    const [a, b] = loaded.value.targets;
    const baseline = await observe(page, state, 'history-a');
    const list = directory(page).locator('.rf-run-list');
    const original = await list.elementHandle();
    const row = list
      .locator(':scope > li')
      .filter({ has: page.locator('code', { hasText: b.target.runId }) });
    const button = row.getByRole('button', { name: '同页查看固定报告', exact: true });
    await show(button);
    state.observations.select_control_geometry = await geometry(button, true);
    await savedPosition(page);
    state.phase = 'select-b';
    await button.click();
    await ready(page, state, loaded, b);
    state.observations.automatic_selected_position = await automaticPosition(slot(page));
    const chosen = await observe(page, state, 'selected-b');
    expect(chosen.id).toBe(baseline.id);
    expect(historyEntryKey(chosen.state)).not.toBe(historyEntryKey(baseline.state));
    expect(historyEntryPosition(chosen.state)!.index).toBe(
      historyEntryPosition(baseline.state)!.index + 1,
    );
    const beforeParams = new URL(baseline.url).searchParams,
      afterParams = new URL(chosen.url).searchParams;
    for (const key of [
      'strategy_from',
      'account',
      'simulation_scope',
      'include_archived',
      'accounts_context',
    ])
      expect(afterParams.get(key)).toBe(beforeParams.get(key));
    state.phase = 'native-back-a';
    await page.evaluate(() => history.back());
    await ready(page, state, loaded, a);
    const backed = await observe(page, state, 'native-back-a');
    expect(backed.id).toBe(baseline.id);
    expect(historyEntryKey(backed.state)).toBe(historyEntryKey(baseline.state));
    state.phase = 'native-forward-b';
    await page.evaluate(() => history.forward());
    await ready(page, state, loaded, b);
    const forwarded = await observe(page, state, 'native-forward-b');
    expect(forwarded.id).toBe(baseline.id);
    expect(historyEntryKey(forwarded.state)).toBe(historyEntryKey(chosen.state));
    expect(await list.evaluate((current, previous) => current === previous, original)).toBe(true);
    expect(directoryCounts(state, loaded)).toEqual([1, 1]);
    expect(targetCounts(state, loaded).map((item) => [item.references, item.reports])).toEqual([
      [2, 2],
      [2, 2],
    ]);
    const report = reportView(page);
    await report.getByText('数据、成本与可复现清单', { exact: true }).click();
    const field = report.getByText('初始资金', { exact: true }).locator('..');
    await show(field);
    await expect(field.locator('dd')).toHaveText('999,999,999,999.99 CNY');
    state.observations.full_cash_geometry = await geometry(field);
    await screenshot(page, state, 'history-b-full-cash.png');
  });
});

test('native reload restores the original deep open field while a fresh context cold address keeps only selection', async ({
  page,
  browser,
}, info) => {
  await run(page, info, 'reload', async (state, loaded) => {
    const a = loaded.value.targets[0],
      report = reportView(page);
    await expect(page).toHaveURL(loaded.urls[0]);
    const anchoredUrl = loaded.urls[0] + '#release-backtests';
    const requestsBeforeAnchor = state.requests.length;
    const originalDocument = await page.evaluate(() =>
      Reflect.get(window, '__releaseReportLinkDocument'),
    );
    const anchor = page
      .getByRole('navigation', { name: '本版本结果区块', exact: true })
      .getByRole('link', { name: '历史回测', exact: true });
    await expect(anchor).toHaveAttribute('href', '#release-backtests');
    await show(anchor);
    state.phase = 'native-report-anchor';
    await anchor.click();
    await expect(page).toHaveURL(anchoredUrl);
    await settled(state);
    expect(state.requests).toHaveLength(requestsBeforeAnchor);
    expect(await page.evaluate(() => Reflect.get(window, '__releaseReportLinkDocument'))).toBe(
      originalDocument,
    );
    state.observations.native_report_anchor = {
      from: loaded.urls[0],
      to: anchoredUrl,
      document_id: originalDocument,
      requests_before: requestsBeforeAnchor,
      requests_after: state.requests.length,
    };
    const summary = report.getByText('数据、成本与可复现清单', { exact: true });
    await summary.click();
    const details = summary.locator('..'),
      field = report.getByText('初始资金', { exact: true }).locator('..');
    await expect(details).toHaveJSProperty('open', true);
    await show(field);
    await expect(field.locator('dd')).toHaveText(
      `${backtestNumeric(a.reference.item.initial_cash)} ${a.reference.item.currency}`,
    );
    const before = await geometry(field),
      saved = await savedPosition(page),
      first = await observe(page, state, 'before-reload-a');
    state.observations.before_reload_field = before;
    state.observations.saved_position = saved;
    await screenshot(page, state, 'before-reload-a-deep-field.png');
    state.phase = 'native-reload-a';
    await page.reload();
    await ready(page, state, loaded, a);
    await expect(page).toHaveURL(anchoredUrl);
    await expect(details).toHaveJSProperty('open', true);
    await expect
      .poll(async () => {
        const box = await field.boundingBox();
        return box ? Math.abs(box.y - before.top) : Infinity;
      })
      .toBeLessThanOrEqual(2);
    const after = await geometry(field),
      reloaded = await observe(page, state, 'after-reload-a');
    expect(reloaded.id).not.toBe(first.id);
    expect(historyEntryKey(reloaded.state)).toBe(saved.key);
    expect(Math.abs(reloaded.scroll_y - saved.top)).toBeLessThanOrEqual(2);
    state.observations.after_reload_field = after;
    await screenshot(page, state, 'after-reload-a-deep-field.png');
    const copied = (await slot(page)
      .getByRole('link', { name: '报告直链', exact: true })
      .getAttribute('href'))!;
    expect(new URL(copied, ORIGIN).href).toBe(loaded.urls[0]);
    const context = await browser.newContext({
      viewport: page.viewportSize()!,
      locale: 'zh-CN',
      reducedMotion: 'reduce',
      serviceWorkers: 'block',
    });
    state.contexts.push(context);
    const reopened = await context.newPage();
    state.phase = 'cold-reopened-a';
    await attach(reopened, state, loaded, 'reopened', 'real');
    await reopened.goto(new URL(copied, ORIGIN).href);
    await ready(reopened, state, loaded, a);
    await expect(reopened).toHaveURL(loaded.urls[0]);
    state.observations.automatic_reopened_position = await automaticPosition(slot(reopened));
    const cold = await observe(reopened, state, 'cold-reopened-a');
    expect(cold.id).not.toBe(first.id);
    expect(cold.id).not.toBe(reloaded.id);
    await expect(
      reportView(reopened).getByText('数据、成本与可复现清单', { exact: true }).locator('..'),
    ).toHaveJSProperty('open', false);
    await show(slot(reopened).locator('.rf-result-toolbar').first());
    state.observations.cold_target_geometry = await geometry(
      slot(reopened).locator('.rf-result-toolbar').first(),
    );
    await screenshot(reopened, state, 'cold-reopened-a-target.png');
    expect(targetCounts(state, loaded).map((item) => [item.references, item.reports])).toEqual([
      [3, 3],
      [0, 0],
    ]);
  });
});

test('closing removes only the report pair and native back restores the same fixed report without directory replay', async ({
  page,
}, info) => {
  await run(page, info, 'collapse', async (state, loaded) => {
    const a = loaded.value.targets[0],
      first = await observe(page, state, 'before-close-a');
    const button = slot(page).getByRole('button', { name: '收起固定报告', exact: true });
    await show(button);
    state.observations.close_control_geometry = await geometry(button, true);
    state.phase = 'close';
    await button.click();
    await expect(slot(page)).toHaveCount(0);
    expect(page.url()).toBe(loaded.closedUrl);
    state.observations.automatic_collapsed_position = await automaticPosition(
      page.locator('#release-backtests'),
    );
    await settled(state);
    const closed = await observe(page, state, 'closed');
    expect(closed.id).toBe(first.id);
    expect(historyEntryKey(closed.state)).not.toBe(historyEntryKey(first.state));
    expect(targetCounts(state, loaded).map((item) => [item.references, item.reports])).toEqual([
      [1, 1],
      [0, 0],
    ]);
    state.phase = 'native-back-a';
    await page.evaluate(() => history.back());
    await ready(page, state, loaded, a);
    const restored = await observe(page, state, 'back-restored-a');
    expect(restored.id).toBe(first.id);
    expect(historyEntryKey(restored.state)).toBe(historyEntryKey(first.state));
    expect(directoryCounts(state, loaded)).toEqual([1, 1]);
    expect(targetCounts(state, loaded).map((item) => [item.references, item.reports])).toEqual([
      [2, 2],
      [0, 0],
    ]);
    await show(slot(page).locator('.rf-result-toolbar').first());
    state.observations.restored_target_geometry = await geometry(
      slot(page).locator('.rf-result-toolbar').first(),
    );
    await screenshot(page, state, 'back-restored-a-target.png');
  });
});
