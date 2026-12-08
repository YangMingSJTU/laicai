/** Original normal TCP responses and actual files; routes only admit, never fulfill. */
import { createHash } from 'node:crypto';
import { readFile, readdir, stat, writeFile } from 'node:fs/promises';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { expect, test, type Locator, type Request } from '@playwright/test';
import type { Release } from '../src/strategies/api';
import { parseBacktestReport, type BacktestReport } from '../src/strategies/backtest-api';
import { bindReleaseBacktestReport } from '../src/strategies/release-backtest-report';
import { parseFocusedRelease } from '../src/strategies/release-focus-api';
import {
  parseReleaseAccounts,
  parseReleaseBacktests,
  releaseDirectoryMicros,
  type ReleaseAccountsPage,
  type ReleaseBacktestsPage,
} from '../src/strategies/release-directory-api';
import {
  parseReleaseBacktestReference,
  type ReleaseBacktestReference,
} from '../src/strategies/release-report-target-api';
import { validateReleaseReportExport } from '../src/strategies/release-report-export-api';
import { strategyTargetUrl, type ReleaseReportTarget } from '../src/strategies/strategy-links';

const enabled =
  process.env.LAICAI_RELEASE_REPORT_EXPORT_LIVE_E2E === '1' &&
  process.env.LAICAI_E2E_DATABASE_ISOLATED === '1';
test.skip(!enabled, 'Explicit normal owned TEST report-export opt-ins required');
const ORIGIN = 'http://127.0.0.1:4188';
const API = 'http://127.0.0.1:8048';
const ARTIFACTS = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '../../artifacts');
const DIST = new URL('../dist/', import.meta.url);
const sha = (bytes: Uint8Array | string) => createHash('sha256').update(bytes).digest('hex');
type Target = {
  target: ReleaseReportTarget;
  reference: ReleaseBacktestReference;
  report: BacktestReport;
};
type Manifest = {
  contract: 'release-report-export-live-browser/v1';
  schema_revision: '0046_forward_simulation';
  api_origin: typeof API;
  origin: typeof ORIGIN;
  created_at: string;
  release: Release;
  accounts: ReleaseAccountsPage;
  backtests: ReleaseBacktestsPage;
  targets: [Target, Target];
};
type Http = {
  id: number;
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
  capture: 'pending' | 'actual_bytes' | 'failed';
  body_file: string | null;
  body_sha256: string | null;
  body_bytes: number | null;
  body_representation: 'protocol_body' | 'decoded_utf8_text_bom_removed' | null;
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
function withoutChecked<T extends { checked_at: string }>(value: T) {
  const { checked_at, ...fixed } = value;
  expect(releaseDirectoryMicros(checked_at)).not.toBeNull();
  return fixed;
}
async function loadManifest() {
  const filename = owned(process.env.LAICAI_RELEASE_REPORT_EXPORT_BROWSER_MANIFEST);
  expect((await stat(filename)).size).toBeLessThanOrEqual(8 * 1024 * 1024);
  const bytes = await readFile(filename);
  const value = JSON.parse(bytes.toString('utf8')) as Manifest;
  exact(value, [
    'contract',
    'schema_revision',
    'api_origin',
    'origin',
    'created_at',
    'release',
    'accounts',
    'backtests',
    'targets',
  ]);
  expect(value.contract).toBe('release-report-export-live-browser/v1');
  expect(value.schema_revision).toBe('0046_forward_simulation');
  expect(value.origin).toBe(ORIGIN);
  expect(value.api_origin).toBe(API);
  expect(releaseDirectoryMicros(value.created_at)).not.toBeNull();
  const release = value.release;
  const instrumentId = release.config.instrument_ids[0];
  expect(instrumentId).toMatch(/^TEST:/);
  expect(
    parseFocusedRelease(release, { releaseId: release.id, instrumentId, scope: 'fixture' }),
  ).toEqual(release);
  expect(await parseReleaseAccounts(value.accounts, release)).toEqual(value.accounts);
  expect(await parseReleaseBacktests(value.backtests, release)).toEqual(value.backtests);
  expect(value.targets).toHaveLength(2);
  for (const target of value.targets) {
    exact(target, ['target', 'reference', 'report']);
    expect(parseReleaseBacktestReference(target.reference, release, target.target)).toEqual(
      target.reference,
    );
    expect(
      bindReleaseBacktestReport(
        parseBacktestReport(target.report, target.reference.item),
        release,
        target.reference.item,
      ),
    ).toEqual(target.report);
  }
  expect(value.targets[0].target.reportId).not.toBe(value.targets[1].target.reportId);
  expect(value.targets[1].report.result.manifest.input.initial_cash).toBe('999999999999.99');
  const assets: Record<string, string> = { '/': sha(await readFile(new URL('index.html', DIST))) };
  for (const name of await readdir(new URL('assets/', DIST))) {
    expect(name).toMatch(/^[A-Za-z0-9_-][A-Za-z0-9._-]*$/);
    assets['/assets/' + name] = sha(await readFile(new URL('assets/' + name, DIST)));
  }
  return { value, hash: sha(bytes), assets };
}
async function geometry(locator: Locator) {
  return locator.evaluate((node) => {
    const button = node as HTMLElement;
    const rect = button.getBoundingClientRect();
    const header = document.querySelector('header')?.getBoundingClientRect();
    const range = document.createRange();
    range.selectNodeContents(button);
    const texts = [...range.getClientRects()].map((r) => ({
      x: r.x,
      y: r.y,
      right: r.right,
      bottom: r.bottom,
      width: r.width,
      height: r.height,
    }));
    return {
      x: rect.x,
      y: rect.y,
      right: rect.right,
      bottom: rect.bottom,
      width: rect.width,
      height: rect.height,
      client_width: document.documentElement.clientWidth,
      viewport_height: innerHeight,
      header_bottom: header?.bottom ?? 0,
      texts,
    };
  });
}

for (const format of ['json', 'csv'] as const) {
  test(`normal ${format} export downloads exact admitted report and preserves source labels`, async ({
    browser,
  }, info) => {
    const startedAt = new Date().toISOString();
    const loaded = await loadManifest();
    const output = owned(process.env.LAICAI_RELEASE_REPORT_EXPORT_BROWSER_OUTPUT);
    const relative = (file: string) => path.relative(output, file).split(path.sep).join('/');
    const target = loaded.value.targets[format === 'json' ? 0 : 1];
    const release = loaded.value.release;
    const prefix = `/api/v1/strategies/releases/${release.id}`;
    const reportPath = `/api/v1/backtests/reports/${target.target.reportId}`;
    const href =
      ORIGIN +
      strategyTargetUrl(
        {
          kind: 'release',
          releaseId: release.id,
          instrumentId: release.config.instrument_ids[0],
          scope: 'fixture',
          report: target.target,
        },
        ORIGIN + '/?page=strategies',
      );
    const context = await browser.newContext({
      viewport: info.project.use.viewport,
      locale: 'zh-CN',
      reducedMotion: 'reduce',
      serviceWorkers: 'block',
      acceptDownloads: true,
    });
    const page = await context.newPage();
    let phase = 'initial';
    const requests: Http[] = [];
    const pending: Promise<void>[] = [];
    const rejected: string[] = [];
    const errors: string[] = [];
    const screenshots: { file: string; sha256: string; width: number; height: number }[] = [];
    const downloads: {
      ordinal: number;
      requested_at: string;
      finished_at: string;
      file: string;
      filename: string;
      bytes: number;
      sha256: string;
      response_request_id: number;
    }[] = [];
    const observations: Record<string, unknown> = {};
    const rows = new Map<Request, Http>();
    let primary: unknown = null;
    let complete = false;
    let closed = false;
    async function settle() {
      await expect
        .poll(() => requests.every((r) => r.capture !== 'pending' || r.failure !== null))
        .toBe(true);
      await Promise.all(pending);
      expect(rejected).toEqual([]);
      expect(errors).toEqual([]);
      expect(
        requests.every(
          (r) =>
            r.method === 'GET' &&
            r.status === 200 &&
            r.failure === null &&
            r.capture === 'actual_bytes',
        ),
      ).toBe(true);
    }
    async function screenshot(name: string) {
      const file = info.outputPath(name + '.png');
      const bytes = await page.screenshot({ path: file, animations: 'disabled' });
      const viewport = page.viewportSize()!;
      screenshots.push({ file: relative(file), sha256: sha(bytes), ...viewport });
    }
    function allowed(url: URL) {
      const pathname = decodeURIComponent(url.pathname);
      if ([prefix, prefix + '/runtime', reportPath].includes(pathname)) return queryIs(url, {});
      if (pathname === reportPath + '/export') return queryIs(url, { format });
      if (pathname === prefix + '/observations') return queryIs(url, { limit: '20' });
      if (pathname === `/api/v1/predictions/releases/${release.id}`)
        return queryIs(url, { scope: 'formal', limit: '20' });
      if (pathname === prefix + '/accounts' || pathname === prefix + '/backtests')
        return queryIs(url, {
          scope: 'fixture',
          instrument_id: release.config.instrument_ids[0],
          limit: '20',
          ...(pathname.endsWith('/accounts') ? { include_archived: 'true' } : {}),
        });
      if (pathname === `${prefix}/backtests/${target.target.runId}`)
        return queryIs(url, {
          scope: 'fixture',
          instrument_id: release.config.instrument_ids[0],
          report_id: target.target.reportId,
        });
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
    try {
      await page.addInitScript(() => {
        sessionStorage.clear();
        localStorage.clear();
        sessionStorage.setItem('laicai.mode', JSON.stringify('real'));
        Reflect.set(window, '__releaseReportExportDocument', crypto.randomUUID());
      });
      page.on('pageerror', () => errors.push('page_error'));
      page.on('request', (request) => {
        const row: Http = {
          id: requests.length + 1,
          phase,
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
          body_representation: null,
        };
        requests.push(row);
        rows.set(request, row);
      });
      page.on('requestfailed', (request) => {
        const row = rows.get(request);
        if (row) row.failure = request.failure()?.errorText ?? 'request_failed';
      });
      page.on('response', (response) => {
        const job = (async () => {
          const row = rows.get(response.request());
          if (!row) throw new Error('RESPONSE_WITHOUT_REQUEST');
          row.status = response.status();
          row.received_at = new Date().toISOString();
          row.headers = await response.headersArray();
          expect(row.status).toBe(200);
          const bytes = await response.body();
          expect(bytes.length).toBeGreaterThan(0);
          expect(bytes.length).toBeLessThanOrEqual(8 * 1024 * 1024);
          const file = info.outputPath(`http-${String(row.id).padStart(4, '0')}.bin`);
          await writeFile(file, bytes, { flag: 'wx' });
          row.body_file = relative(file);
          row.body_bytes = bytes.length;
          row.body_sha256 = sha(bytes);
          const url = new URL(row.url);
          const csvExport = url.pathname === reportPath + '/export' && format === 'csv';
          row.body_representation =
            csvExport && !bytes.subarray(0, 3).equals(Buffer.from([0xef, 0xbb, 0xbf]))
              ? 'decoded_utf8_text_bom_removed'
              : 'protocol_body';
          if (!url.pathname.startsWith('/api/'))
            expect(row.body_sha256).toBe(loaded.assets[url.pathname]);
          else {
            expect(response.headers()['cache-control']).toBe('no-store');
            if (
              url.pathname === reportPath + '/export' &&
              row.body_representation === 'protocol_body'
            )
              validateReleaseReportExport(bytes, release, target.reference, target.report, format);
            else if (url.pathname !== reportPath + '/export') {
              const value: unknown = JSON.parse(bytes.toString('utf8'));
              if (url.pathname === prefix) expect(value).toEqual(release);
              else if (url.pathname === prefix + '/accounts')
                expect(withoutChecked(await parseReleaseAccounts(value, release))).toEqual(
                  withoutChecked(loaded.value.accounts),
                );
              else if (url.pathname === prefix + '/backtests')
                expect(withoutChecked(await parseReleaseBacktests(value, release))).toEqual(
                  withoutChecked(loaded.value.backtests),
                );
              else if (url.pathname === `${prefix}/backtests/${target.target.runId}`)
                expect(
                  withoutChecked(parseReleaseBacktestReference(value, release, target.target)),
                ).toEqual(withoutChecked(target.reference));
              else if (url.pathname === reportPath)
                expect(
                  bindReleaseBacktestReport(
                    parseBacktestReport(value, target.reference.item),
                    release,
                    target.reference.item,
                  ),
                ).toEqual(target.report);
            }
          }
          row.capture = 'actual_bytes';
          row.finished_at = new Date().toISOString();
        })().catch(() => {
          const row = rows.get(response.request());
          if (row) {
            row.capture = 'failed';
            row.finished_at = new Date().toISOString();
          }
          errors.push('response_body_failed');
        });
        pending.push(job);
      });
      await page.route('**/*', async (route) => {
        const request = route.request();
        const url = new URL(request.url());
        const asset =
          url.pathname in loaded.assets &&
          (url.pathname === '/' ? url.search === new URL(href).search : !url.search);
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
      await page.routeWebSocket('**/*', (socket) => {
        rejected.push('websocket');
        socket.close();
      });
      await page.goto(href);
      const slot = page.locator('#release-backtest-report');
      await expect(slot).toHaveAttribute('data-release-report-state', 'ready');
      await expect(slot).toHaveAttribute('data-release-report-id', target.target.reportId);
      await expect(slot.locator('.bt-chart canvas').first()).toBeVisible();
      await settle();
      expect(requests.filter((r) => new URL(r.url).pathname.endsWith('/export'))).toHaveLength(0);
      expect(requests.some((r) => new URL(r.url).pathname.includes('/datasets'))).toBe(false);
      observations.no_export_before_click = true;
      observations.document_id = await page.evaluate(() =>
        Reflect.get(window, '__releaseReportExportDocument'),
      );
      observations.entry_url = page.url();
      if (format === 'csv') {
        const detail = slot
          .locator('details')
          .filter({ has: page.getByText('数据、成本与可复现清单', { exact: true }) })
          .first();
        await detail.locator('summary').first().click();
        const cash = slot
          .locator('dt')
          .filter({ hasText: /^初始资金$/ })
          .locator('..');
        await cash.scrollIntoViewIfNeeded();
        await expect(cash).toContainText('999,999,999,999.99 CNY');
        observations.large_cash_text = await cash.innerText();
        observations.large_cash_geometry = await geometry(cash);
        await screenshot('full-cash-before-export');
      }
      const controls = slot.locator('.bt-report-export');
      const button = controls.getByRole('button', {
        name: format === 'json' ? '导出衍生报告 JSON' : '导出净值 CSV',
        exact: true,
      });
      await button.scrollIntoViewIfNeeded();
      await expect(button).toBeEnabled();
      const buttons = controls.getByRole('button');
      const measured = [];
      for (const element of await buttons.all()) {
        const box = await geometry(element);
        expect(box.height).toBeGreaterThanOrEqual(44);
        expect(box.x).toBeGreaterThanOrEqual(0);
        expect(box.right).toBeLessThanOrEqual(box.client_width);
        expect(box.y).toBeGreaterThanOrEqual(box.header_bottom);
        expect(box.bottom).toBeLessThanOrEqual(box.viewport_height);
        expect(
          box.texts.every(
            (r) => r.x >= 0 && r.right <= box.client_width && r.y >= box.header_bottom,
          ),
        ).toBe(true);
        measured.push(box);
      }
      observations.control_geometry = measured;
      await screenshot('export-controls');
      for (let ordinal = 1; ordinal <= (format === 'json' ? 2 : 1); ordinal++) {
        phase = `export-${ordinal}`;
        const requestedAt = new Date().toISOString();
        const promised = page.waitForEvent('download');
        await button.click();
        const download = await promised;
        expect(download.suggestedFilename()).toBe(`backtest-${target.target.reportId}.${format}`);
        const file = info.outputPath(`download-${ordinal}.${format}`);
        await download.saveAs(file);
        expect(await download.failure()).toBeNull();
        const bytes = await readFile(file);
        validateReleaseReportExport(bytes, release, target.reference, target.report, format);
        const matching = requests.filter(
          (r) => r.phase === phase && new URL(r.url).pathname === reportPath + '/export',
        );
        expect(matching).toHaveLength(1);
        downloads.push({
          ordinal,
          requested_at: requestedAt,
          finished_at: new Date().toISOString(),
          file: relative(file),
          filename: download.suggestedFilename(),
          bytes: bytes.length,
          sha256: sha(bytes),
          response_request_id: matching[0].id,
        });
        await settle();
        const protocol = await readFile(path.join(output, matching[0].body_file!));
        if (matching[0].body_representation === 'decoded_utf8_text_bom_removed') {
          expect(format).toBe('csv');
          expect(bytes.subarray(0, 3)).toEqual(Buffer.from([0xef, 0xbb, 0xbf]));
          expect(protocol).toEqual(bytes.subarray(3));
        } else expect(protocol).toEqual(bytes);
        await expect(button).toBeEnabled();
      }
      expect(requests.filter((r) => new URL(r.url).pathname.endsWith('/export'))).toHaveLength(
        format === 'json' ? 2 : 1,
      );
      await screenshot('download-ready');
      observations.same_document = await page.evaluate(() =>
        Reflect.get(window, '__releaseReportExportDocument'),
      );
      expect(observations.same_document).toBe(observations.document_id);
      expect(page.url()).toBe(href);
      complete = true;
    } catch (error) {
      primary = error;
    }
    try {
      await context.close();
      closed = true;
    } catch (error) {
      primary ??= error;
    }
    const proof = {
      contract: 'release-report-export-browser-proof/v2',
      scenario: format,
      project: info.project.name,
      title: info.title,
      test_id: info.testId,
      started_at: startedAt,
      finished_at: new Date().toISOString(),
      origin: ORIGIN,
      api_origin: API,
      manifest_sha256: loaded.hash,
      assets: loaded.assets,
      viewport: info.project.use.viewport,
      browser_version: browser.version(),
      received_http: requests,
      screenshots,
      downloads,
      observations,
      rejected,
      page_errors: errors,
      body_assertions_completed: complete,
      original_body_error: primary !== null,
      owned_context_closed: closed,
      runner_status_at_seal: info.status,
      runner_errors_at_seal: info.errors.map((e) => ({ message: e.message ?? null })),
      scope: {
        normal_tcp: true,
        actual_download_files: true,
        fixture_only: true,
        live_policy_403: false,
        worker: false,
      },
    };
    try {
      await writeFile(info.outputPath('proof.json'), JSON.stringify(proof, null, 2), {
        flag: 'wx',
      });
    } catch (error) {
      if (primary !== null)
        info.annotations.push({
          type: 'proof_save_failed',
          description: 'Original test error retained.',
        });
      else primary = error;
    }
    if (primary !== null) throw primary;
  });
}
