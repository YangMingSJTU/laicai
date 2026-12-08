/** Normal same-origin API and built assets. No response fulfillment or synthetic prices. */
import { createHash } from 'node:crypto';
import { installNativeDatasetGuard } from './dataset-preparation-native-guard';
import {
  installDatasetResponseObserver,
  type DatasetResponseCopy,
} from './dataset-preparation-response-observer';
import { readFile, readdir, writeFile } from 'node:fs/promises';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { expect, test, type Locator, type Request, type Response } from '@playwright/test';
import type { Release } from '../src/strategies/api';
import { parseBacktestReport, type BacktestRun } from '../src/strategies/backtest-api';
import { bindReleaseBacktestReport } from '../src/strategies/release-backtest-report';
import {
  parseReleaseBacktestReference,
  type ReleaseBacktestReference,
} from '../src/strategies/release-report-target-api';
import { strategyTargetUrl } from '../src/strategies/strategy-links';
import {
  parseDatasetPreparation,
  parseDatasetRegistration,
  type DatasetPreparation,
} from '../src/strategies/dataset-preparation-api';

const enabled =
  process.env.LAICAI_DATASET_PREPARATION_LIVE_E2E === '1' &&
  process.env.LAICAI_E2E_DATABASE_ISOLATED === '1';
test.skip(!enabled, 'Explicit normal owned TEST dataset-preparation opt-ins required');
const ORIGIN = 'http://127.0.0.1:8053';
const ARTIFACTS = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '../../artifacts');
const DIST = new URL('../dist/', import.meta.url);
const sha = (value: Uint8Array | string) => createHash('sha256').update(value).digest('hex');
type Manifest = {
  contract: 'reviewed-dataset-preparation-live-browser/v1';
  schema_revision: '0046_forward_simulation';
  origin: typeof ORIGIN;
  created_at: string;
  release: Release;
  preview: DatasetPreparation;
  identity: Record<string, string | number>;
};
type Http = {
  id: number;
  phase: string;
  method: string;
  url: string;
  resource_type: string;
  request_body: unknown;
  requested_at: string;
  status: number | null;
  headers: { name: string; value: string }[];
  received_at: string | null;
  finished_at: string | null;
  capture: 'pending' | 'actual_bytes' | 'failed';
  failure: string | null;
  body_file: string | null;
  body_sha256: string | null;
  body_bytes: number | null;
  body_representation: 'protocol_body';
};
function owned(value: string | undefined) {
  expect(value && path.isAbsolute(value)).toBeTruthy();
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
async function loadManifest() {
  const bytes = await readFile(owned(process.env.LAICAI_DATASET_PREPARATION_BROWSER_MANIFEST));
  expect(bytes.length).toBeLessThan(256 * 1024);
  const value = JSON.parse(bytes.toString('utf8')) as Manifest;
  expect(value.contract).toBe('reviewed-dataset-preparation-live-browser/v1');
  expect(value.schema_revision).toBe('0046_forward_simulation');
  expect(value.origin).toBe(ORIGIN);
  expect(value.release.config.instrument_ids).toEqual(['XSHG:510300']);
  expect(value.release.config.timing.delay_minutes).toBe(180);
  expect(value.release.instance.desired_state).toBe('disabled');
  expect(value.identity.database).toMatch(/(?:^|_)test(?:_|$)/);
  const preview = parseDatasetPreparation(value.preview, value.release);
  expect(preview.state).toBe('ready');
  expect(preview.candidate?.basis.bar_count).toBe(116);
  expect(preview.candidate?.derived_export_allowed).toBe(false);
  const assets: Record<string, string> = { '/': sha(await readFile(new URL('index.html', DIST))) };
  for (const name of await readdir(new URL('assets/', DIST)))
    assets['/assets/' + name] = sha(await readFile(new URL('assets/' + name, DIST)));
  return { value, assets, hash: sha(bytes) };
}
async function geometry(control: Locator) {
  await control.scrollIntoViewIfNeeded();
  return control.evaluate((node) => {
    const r = node.getBoundingClientRect();
    const range = document.createRange();
    range.selectNodeContents(node);
    return {
      x: r.x,
      y: r.y,
      right: r.right,
      bottom: r.bottom,
      width: r.width,
      height: r.height,
      client_width: document.documentElement.clientWidth,
      viewport_height: innerHeight,
      header_bottom: document.querySelector('header')?.getBoundingClientRect().bottom ?? 0,
      hit: node.contains(document.elementFromPoint(r.x + r.width / 2, r.y + r.height / 2)),
      text_rects: [...range.getClientRects()].map((t) => ({
        x: t.x,
        right: t.right,
        width: t.width,
      })),
    };
  });
}

test('preview and register reviewed data, then create and read the normal Worker report', async ({
  browser,
}, info) => {
  const startedAt = new Date().toISOString();
  const loaded = await loadManifest();
  const output = owned(process.env.LAICAI_DATASET_PREPARATION_BROWSER_OUTPUT);
  const release = loaded.value.release;
  const relative = (file: string) => path.relative(output, file).split(path.sep).join('/');
  const context = await browser.newContext({
    viewport: info.project.use.viewport,
    locale: 'zh-CN',
    reducedMotion: 'reduce',
    serviceWorkers: 'block',
  });
  const page = await context.newPage();
  const http: Http[] = [];
  const pending: Promise<void>[] = [];
  const requests = new Map<Request, Http>();
  const capturedBodies = new Map<Request, Promise<Buffer>>();
  const bodyResolvers = new Map<
    Request,
    { resolve: (bytes: Buffer) => void; reject: (error: unknown) => void }
  >();
  const runStates = new Map<string, BacktestRun>();
  const rejected: string[] = [];
  const errors: string[] = [];
  const screenshots: { file: string; sha256: string; width: number; height: number }[] = [];
  const measured: Awaited<ReturnType<typeof geometry>>[] = [];
  let phase = 'open';
  let registration: ReturnType<typeof parseDatasetRegistration> | null = null;
  let run: BacktestRun | null = null;
  let completedRun: BacktestRun | null = null;
  let reference: ReleaseBacktestReference | null = null;
  let report: ReturnType<typeof parseBacktestReport> | null = null;
  let preview: DatasetPreparation | null = null;
  let primary: unknown = null;
  let complete = false;
  let closed = false;
  let clientWidth: number | null = null;
  let guardRejections: unknown = null;
  let responseCopies: DatasetResponseCopy[] = [];
  let chartPixels: { width: number; height: number; painted: number; blue: number } | null = null;
  async function screenshot(name: string) {
    const file = info.outputPath(name + '.png');
    const bytes = await page.screenshot({ path: file, animations: 'disabled' });
    screenshots.push({ file: relative(file), sha256: sha(bytes), ...page.viewportSize()! });
  }
  async function actualJson(response: Response): Promise<unknown> {
    const capture = capturedBodies.get(response.request());
    if (!capture) throw new Error('RESPONSE_WITHOUT_ORIGINAL_BODY_CAPTURE');
    return JSON.parse((await capture).toString('utf8')) as unknown;
  }
  async function saveBody(row: Http, bytes: Buffer) {
    expect(bytes.length).toBeLessThanOrEqual(8 * 1024 * 1024);
    const file = info.outputPath(`http-${String(row.id).padStart(4, '0')}.bin`);
    await writeFile(file, bytes, { flag: 'wx' });
    row.body_file = relative(file);
    row.body_bytes = bytes.length;
    row.body_sha256 = sha(bytes);
    row.capture = 'actual_bytes';
    row.finished_at = new Date().toISOString();
    expect(row.status).toBe(200);
    const pathname = new URL(row.url).pathname;
    if (!pathname.startsWith('/api/')) expect(row.body_sha256).toBe(loaded.assets[pathname]);
    if (row.method === 'GET' && pathname === '/api/v1/backtests/runs') {
      const payload = JSON.parse(bytes.toString('utf8')) as { items: BacktestRun[] };
      for (const item of payload.items) runStates.set(item.id, item);
    }
  }
  async function measure(control: Locator) {
    await scrollTo(control);
    const result = await geometry(control);
    expect(result.height).toBeGreaterThanOrEqual(44);
    expect(result.x).toBeGreaterThanOrEqual(0);
    expect(result.right).toBeLessThanOrEqual(result.client_width);
    expect(result.y).toBeGreaterThanOrEqual(result.header_bottom);
    expect(result.bottom).toBeLessThanOrEqual(result.viewport_height);
    expect(result.hit).toBe(true);
    expect(result.text_rects.every((r) => r.x >= 0 && r.right <= result.client_width)).toBe(true);
    measured.push(result);
  }
  async function scrollTo(control: Locator) {
    await control.evaluate((element) => {
      const top = element.getBoundingClientRect().top + scrollY;
      const header = document.querySelector('header')?.getBoundingClientRect().bottom ?? 0;
      window.scrollTo({ top: top - header - 16, behavior: 'instant' });
    });
  }
  function allowedRead(url: URL) {
    const p = url.pathname;
    const plain = [
      '/api/v1/auth/session',
      '/api/v1/runtime',
      '/api/v1/market-categories',
      '/api/v1/instruments',
      '/api/v1/watchlist',
      '/api/v1/strategies/templates',
      '/api/v1/strategies/drafts',
      `/api/v1/strategies/drafts/${release.draft_id}`,
      `/api/v1/strategies/releases/${release.id}/runtime`,
    ];
    if (plain.includes(p)) return queryIs(url, {});
    if (p === '/api/v1/strategies/releases')
      return queryIs(url, { draft_id: release.draft_id, include_archived: 'true' });
    if (p === '/api/v1/strategies/overview')
      return queryIs(url, { scope: 'real', include_archived: 'false', sort: 'published' });
    if (p === `/api/v1/strategies/releases/${release.id}/observations`)
      return queryIs(url, { limit: '20' });
    if (p === `/api/v1/predictions/releases/${release.id}`)
      return queryIs(url, { scope: 'formal', limit: '20' });
    if (p === '/api/v1/backtests/datasets') return queryIs(url, { instrument_id: 'XSHG:510300' });
    if (p === '/api/v1/backtests/dataset-preparation')
      return phase === 'preview' && queryIs(url, { release_id: release.id });
    if (p === '/api/v1/backtests/runs')
      return queryIs(url, { release_id: release.id, limit: '20' });
    if (
      completedRun?.report_id &&
      p === `/api/v1/strategies/releases/${release.id}/backtests/${completedRun.id}`
    )
      return (
        phase === 'report' &&
        queryIs(url, {
          scope: 'real',
          instrument_id: 'XSHG:510300',
          report_id: completedRun.report_id,
        })
      );
    if (completedRun?.report_id && p === `/api/v1/backtests/reports/${completedRun.report_id}`)
      return queryIs(url, {});
    if (['/api/v1/system/scans', '/api/v1/system/incident-monitor'].includes(p))
      return queryIs(url, { scope: 'real' });
    if (p === '/api/v1/system/alerts')
      return queryIs(url, { scope: 'real', status: 'active', limit: '20' });
    return p in loaded.assets && queryIs(url, p === '/' ? { page: 'strategies' } : {});
  }
  function allowedWrite(request: Request, url: URL) {
    if (url.search || request.method() !== 'POST') return false;
    const body = request.postDataJSON() as Record<string, unknown>;
    if (!body || body.release_id !== release.id || Object.keys(body).length !== 4) return false;
    if (url.pathname === '/api/v1/backtests/datasets/reviewed-registration')
      return (
        phase === 'register' &&
        !!preview &&
        body.view_context_id === preview.view_context_id &&
        body.review_hash === preview.review_hash &&
        body.expected_dataset_id === preview.dataset_id
      );
    return (
      url.pathname === '/api/v1/backtests/runs' &&
      phase === 'create' &&
      !!registration &&
      body.dataset_id === registration.dataset.id &&
      body.initial_cash === '100000' &&
      typeof body.idempotency_key === 'string' &&
      /^[a-f0-9-]{36}$/.test(body.idempotency_key)
    );
  }
  try {
    await installNativeDatasetGuard(page, {
      origin: ORIGIN,
      releaseId: release.id,
      draftId: release.draft_id,
      preview: {
        view_context_id: loaded.value.preview.view_context_id!,
        review_hash: loaded.value.preview.review_hash,
        dataset_id: loaded.value.preview.dataset_id!,
      },
    });
    await installDatasetResponseObserver(page);
    await page.addInitScript(() => {
      sessionStorage.clear();
      localStorage.clear();
      sessionStorage.setItem('laicai.mode', JSON.stringify('real'));
    });
    page.on('pageerror', () => errors.push('page_error'));
    page.on('request', (request) => {
      const url = new URL(request.url());
      if (
        url.origin !== ORIGIN ||
        !(request.method() === 'GET' ? allowedRead(url) : allowedWrite(request, url))
      )
        rejected.push(`${request.method()}:${url.pathname}${url.search}`);
      let body: unknown = null;
      try {
        body = request.postDataJSON();
      } catch {
        body = request.postData();
      }
      const row: Http = {
        id: http.length + 1,
        phase,
        method: request.method(),
        url: request.url(),
        resource_type: request.resourceType(),
        request_body: body,
        requested_at: new Date().toISOString(),
        status: null,
        headers: [],
        received_at: null,
        finished_at: null,
        capture: 'pending',
        failure: null,
        body_file: null,
        body_sha256: null,
        body_bytes: null,
        body_representation: 'protocol_body',
      };
      requests.set(request, row);
      http.push(row);
      const bodyPromise = new Promise<Buffer>((resolve, reject) =>
        bodyResolvers.set(request, { resolve, reject }),
      );
      capturedBodies.set(request, bodyPromise);
      void bodyPromise.catch(() => {});
    });
    page.on('requestfailed', (request) => {
      const row = requests.get(request);
      if (row) row.failure = request.failure()?.errorText ?? 'request_failed';
      bodyResolvers.get(request)?.reject(new Error('ORIGINAL_REQUEST_FAILED'));
    });
    page.on('response', (response) => {
      const capture = (async () => {
        const row = requests.get(response.request());
        if (!row) throw new Error('RESPONSE_WITHOUT_REQUEST');
        if (row.status !== null) expect(response.status()).toBe(row.status);
        row.status = response.status();
        row.received_at ??= new Date().toISOString();
        row.headers = await response.headersArray();
        if (new URL(row.url).pathname.startsWith('/api/'))
          expect(response.headers()['cache-control']).toBe('no-store');
        const bytes = await response.body();
        await saveBody(row, bytes);
        bodyResolvers.get(response.request())!.resolve(bytes);
      })();
      pending.push(
        capture
          .then(() => {})
          .catch(() => {
            const row = requests.get(response.request());
            if (row && row.capture !== 'actual_bytes') row.capture = 'failed';
            errors.push('response_body_or_assertion_failed');
            bodyResolvers
              .get(response.request())
              ?.reject(new Error('ORIGINAL_BODY_CAPTURE_FAILED'));
          }),
      );
    });
    await page.goto('/?page=strategies');
    const sidebar = page.getByRole('complementary', { name: '策略列表' });
    const entry = sidebar.getByRole('button', { name: new RegExp(`^${release.config.name}`) });
    await expect(entry).toBeVisible();
    await entry.click();
    await expect(page.getByLabel('策略名称', { exact: true })).toHaveValue(release.config.name);
    const panel = page.getByRole('region', { name: '历史回测', exact: true });
    await expect(panel.getByLabel('回测发布版本')).toHaveValue(release.id);
    const preparation = panel.getByRole('region', { name: '准备历史执行数据', exact: true });
    const previewButton = preparation.getByRole('button', {
      name: '预览本地封存数据',
      exact: true,
    });
    await expect(previewButton).toBeVisible();
    expect(
      http.filter((r) => new URL(r.url).pathname.endsWith('/dataset-preparation')),
    ).toHaveLength(0);
    await measure(previewButton);
    phase = 'preview';
    const previewResponse = page.waitForResponse(
      (r) => new URL(r.url()).pathname === '/api/v1/backtests/dataset-preparation',
    );
    await previewButton.click();
    preview = parseDatasetPreparation(await actualJson(await previewResponse), release);
    expect(['ready', 'registered']).toContain(preview.state);
    const fixedPreview = (value: DatasetPreparation) => ({
      ...value,
      checked_at: null,
      state: null,
    });
    expect(Date.parse(preview.checked_at)).toBeGreaterThanOrEqual(
      Date.parse(loaded.value.preview.checked_at),
    );
    expect(fixedPreview(preview)).toEqual(fixedPreview(loaded.value.preview));
    await expect(preparation.getByText('116 条', { exact: true })).toBeVisible();
    await scrollTo(preparation);
    await screenshot('preview-core');
    const detail = preparation.locator('details').filter({ hasText: '费用、覆盖与完整依据' });
    await detail.locator('summary').click();
    await expect(detail).toHaveAttribute('open', '');
    await expect(detail).toContainText(preview.review_hash);
    await scrollTo(detail);
    await screenshot('preview-evidence');
    clientWidth = await page.evaluate(() => document.documentElement.clientWidth);
    expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(
      clientWidth,
    );
    await preparation
      .getByLabel('我确认仅按这份固定范围登记，不会开始回测。', { exact: true })
      .check();
    const register = preparation.getByRole('button', {
      name: preview.state === 'ready' ? '登记这份数据集' : '确认并选择已登记数据集',
      exact: true,
    });
    await measure(register);
    phase = 'register';
    const registrationResponse = page.waitForResponse(
      (r) => new URL(r.url()).pathname === '/api/v1/backtests/datasets/reviewed-registration',
    );
    await register.click();
    registration = parseDatasetRegistration(
      await actualJson(await registrationResponse),
      release,
      preview,
    );
    await expect(panel.getByRole('combobox', { name: /^回测数据集/ })).toHaveValue(
      registration.dataset.id,
    );
    await expect(preparation).toContainText('数据集登记已确认并选中');
    await scrollTo(panel.locator('.bt-create'));
    await screenshot('registered-dataset');
    await panel.getByLabel('回测初始资金', { exact: true }).fill('100000');
    await panel.getByLabel('我理解这是历史回测，不是前瞻模拟或真实交易。', { exact: true }).check();
    const create = panel.getByRole('button', { name: '创建历史回测', exact: true });
    await measure(create);
    phase = 'create';
    const createResponse = page.waitForResponse(
      (r) =>
        r.request().method() === 'POST' && new URL(r.url()).pathname === '/api/v1/backtests/runs',
    );
    await create.click();
    run = (await actualJson(await createResponse)) as BacktestRun;
    expect(run.release_id).toBe(release.id);
    expect(run.dataset_id).toBe(registration.dataset.id);
    expect(run.data_mode).toBe('real');
    const newest = panel.locator('.bt-runs > li').first();
    await expect(newest.getByRole('button', { name: '查看回测报告', exact: true })).toBeVisible();
    await expect.poll(() => runStates.get(run!.id)?.status).toBe('succeeded');
    completedRun = runStates.get(run.id)!;
    for (const value of [run, completedRun]) {
      expect(value.instrument_id).toBe('XSHG:510300');
      expect(value.currency).toBe(registration.dataset.currency);
      expect(value.start_at).toBe(registration.dataset.start_at);
      expect(value.end_at).toBe(registration.dataset.end_at);
      expect(value.initial_cash).toMatch(/^100000(?:\.0+)?$/);
    }
    const target = { runId: completedRun.id, reportId: completedRun.report_id! };
    await page.evaluate(
      (value) => Reflect.get(window, '__laicaiAdmitObservedDatasetReport')(value),
      target,
    );
    phase = 'report';
    const referenceResponse = page.waitForResponse(
      (r) =>
        new URL(r.url()).pathname ===
        `/api/v1/strategies/releases/${release.id}/backtests/${completedRun!.id}`,
    );
    const reportResponse = page.waitForResponse((r) =>
      /^\/api\/v1\/backtests\/reports\/[a-f0-9]{64}$/.test(new URL(r.url()).pathname),
    );
    await newest.getByRole('button', { name: '查看回测报告', exact: true }).click();
    reference = parseReleaseBacktestReference(
      await actualJson(await referenceResponse),
      release,
      target,
    );
    expect(reference.item).toEqual(completedRun);
    report = bindReleaseBacktestReport(
      parseBacktestReport(await actualJson(await reportResponse), completedRun),
      release,
      completedRun,
    );
    expect(report.run_id).toBe(run.id);
    expect(report.dataset_id).toBe(registration.dataset.id);
    expect(report.result.status).toBe('completed');
    expect(report.result.research_quality).toBe('limited');
    const fixedSlot = panel.locator('#release-backtest-report');
    await expect(fixedSlot).toHaveAttribute('data-release-report-state', 'ready');
    await expect(fixedSlot).toHaveAttribute('data-release-report-run', target.runId);
    await expect(fixedSlot).toHaveAttribute('data-release-report-id', target.reportId);
    await expect(fixedSlot.getByRole('link', { name: '报告直链', exact: true })).toHaveAttribute(
      'href',
      strategyTargetUrl(
        {
          kind: 'release',
          releaseId: release.id,
          instrumentId: 'XSHG:510300',
          scope: 'real',
          report: target,
        },
        page.url(),
      ),
    );
    await expect(
      fixedSlot.getByRole('button', { name: '收起固定报告', exact: true }),
    ).toBeEnabled();
    const reportRegion = panel.getByRole('region', { name: '历史回测报告', exact: true });
    await expect(reportRegion.getByRole('img', { name: /^历史回测净值/ })).toBeVisible();
    await expect(reportRegion).toContainText('真实价格');
    await scrollTo(reportRegion);
    await screenshot('normal-worker-report');
    const chart = reportRegion.getByRole('img', { name: /^历史回测净值/ });
    await scrollTo(chart);
    const pixels = () =>
      chart.evaluate((element) => {
        const canvas = element.querySelector('canvas');
        if (!canvas?.width || !canvas.height) return null;
        const context = canvas.getContext('2d');
        if (!context) return null;
        const rgba = context.getImageData(0, 0, canvas.width, canvas.height).data;
        let painted = 0,
          blue = 0;
        for (let i = 0; i < rgba.length; i += 4) {
          if (rgba[i + 3] > 0) painted++;
          if (rgba[i + 3] > 100 && rgba[i + 2] > rgba[i] + 40 && rgba[i + 2] > rgba[i + 1] + 20)
            blue++;
        }
        return { width: canvas.width, height: canvas.height, painted, blue };
      });
    await expect.poll(async () => (await pixels())?.blue ?? 0).toBeGreaterThan(50);
    chartPixels = await pixels();
    await screenshot('normal-worker-chart');
    expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(
      clientWidth,
    );
    await expect
      .poll(() => http.every((r) => r.capture !== 'pending' || r.failure !== null))
      .toBe(true);
    await Promise.all(pending);
    guardRejections = await page.evaluate(() =>
      Reflect.get(window, '__laicaiDatasetGuardRejections'),
    );
    await expect
      .poll(async () => {
        responseCopies = await page.evaluate(() =>
          Reflect.get(window, '__laicaiDatasetResponseCopies'),
        );
        return (
          responseCopies.length === 2 &&
          responseCopies.every(
            (copy) => copy.error === null && /^[a-f0-9]{64}$/.test(copy.sha256 ?? ''),
          )
        );
      })
      .toBe(true);
    for (const copy of responseCopies) {
      const original = http.filter((row) => row.url === copy.url);
      expect(original).toHaveLength(1);
      expect(copy.bytes).toBe(original[0].body_bytes);
      expect(copy.sha256).toBe(original[0].body_sha256);
    }
    expect(guardRejections).toEqual([]);
    expect(rejected).toEqual([]);
    expect(errors).toEqual([]);
    expect(
      http.every((r) => r.status === 200 && r.capture === 'actual_bytes' && r.failure === null),
    ).toBe(true);
    expect(http.filter((r) => r.method === 'POST')).toHaveLength(2);
    const thinReads = http.filter(
      (row) =>
        new URL(row.url).pathname ===
        `/api/v1/strategies/releases/${release.id}/backtests/${target.runId}`,
    );
    const reportReads = http.filter(
      (row) => new URL(row.url).pathname === `/api/v1/backtests/reports/${target.reportId}`,
    );
    expect(thinReads).toHaveLength(1);
    expect(reportReads).toHaveLength(1);
    expect(thinReads[0].id).toBeLessThan(reportReads[0].id);
    expect(thinReads[0].received_at! <= reportReads[0].requested_at).toBe(true);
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
  await Promise.all(pending);
  const proof = {
    contract: 'reviewed-dataset-preparation-browser-proof/v1',
    request_guard: 'native-fetch-parameter-guard/v1',
    guard_rejections: guardRejections,
    response_copy_observer: 'two-native-summary-copies/v1',
    response_copies: responseCopies,
    project: info.project.name,
    status: complete && primary === null && closed ? 'passed' : 'failed',
    manifest_sha256: loaded.hash,
    started_at: startedAt,
    finished_at: new Date().toISOString(),
    viewport: info.project.use.viewport,
    actual_client_width: clientWidth,
    context_closed: closed,
    run_id: run?.id ?? null,
    report_id: report?.id ?? null,
    dataset_id: registration?.dataset.id ?? null,
    preview,
    registration,
    run,
    completed_run: completedRun,
    reference,
    report,
    geometry: measured,
    chart_pixels: chartPixels,
    screenshots,
    assets: loaded.assets,
    http,
    rejected,
    errors,
    runner_status_at_seal: info.status,
    runner_errors_at_seal: info.errors.map((e) => ({ message: e.message ?? null })),
  };
  try {
    await writeFile(info.outputPath('proof.json'), JSON.stringify(proof, null, 2), { flag: 'wx' });
  } catch (error) {
    primary ??= error;
  }
  if (primary !== null) throw primary;
});
