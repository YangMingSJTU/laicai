/** Real owned API/built assets, no routing or fulfilled responses. */
import { createHash } from 'node:crypto';
import { lstat, mkdir, readFile, readdir, writeFile } from 'node:fs/promises';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import {
  expect,
  test,
  type Request,
  type Response as HttpResponse,
  type Locator,
} from '@playwright/test';
import { parseAccount, type AccountDetail } from '../src/execution/accounts-api';
import { parseBenchmark, type BenchmarkReport } from '../src/execution/benchmark-api';
import { accountTargetUrl } from '../src/execution/account-links';

const enabled =
  process.env.LAICAI_ACCOUNT_READ_PERFORMANCE_LIVE_E2E === '1' &&
  process.env.LAICAI_E2E_DATABASE_ISOLATED === '1';
test.skip(!enabled, 'Explicit owned TEST account reading opt-ins required');
const ORIGIN = 'http://127.0.0.1:8056';
const ARTIFACTS = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '../../artifacts');
const sha = (value: Uint8Array) => createHash('sha256').update(value).digest('hex');
type Manifest = {
  contract: string;
  schema_revision: string;
  origin: string;
  created_at: string;
  identity: Record<string, unknown>;
  account: AccountDetail;
  benchmark: BenchmarkReport;
  assets: Record<string, string>;
};
type Row = {
  id: number;
  phase: string;
  method: string;
  url: string;
  resource_type: string;
  started_at: string;
  finished_at: string | null;
  status: number | null;
  headers: Record<string, string>;
  capture: string;
  body_file: string | null;
  body_bytes: number | null;
  body_sha256: string | null;
};
function owned(value: string | undefined) {
  expect(typeof value).toBe('string');
  expect(path.isAbsolute(value!)).toBe(true);
  const resolved = path.resolve(value!);
  expect(resolved.startsWith(ARTIFACTS + path.sep)).toBe(true);
  return resolved;
}
function normalized(value: string) {
  const url = new URL(value, ORIGIN);
  url.searchParams.sort();
  return url.href;
}
const stable = <T extends { checked_at?: string }>(value: T) => {
  const { checked_at, ...rest } = value;
  if (checked_at !== undefined) expect(Number.isFinite(Date.parse(checked_at))).toBe(true);
  return rest;
};
async function geometry(section: Locator) {
  return section.evaluate((node) => {
    const width = document.documentElement.clientWidth;
    const controls = [...node.querySelectorAll('button,summary')]
      .filter((e) => e.getClientRects().length)
      .map((e) => {
        const r = e.getBoundingClientRect();
        return { height: r.height, left: r.left, right: r.right };
      });
    const text = [];
    const walker = document.createTreeWalker(node, NodeFilter.SHOW_TEXT);
    while (walker.nextNode()) {
      const range = document.createRange();
      range.selectNodeContents(walker.currentNode);
      for (const rect of range.getClientRects())
        if (rect.width && rect.height) text.push({ left: rect.left, right: rect.right });
    }
    return { width, controls, text, overflow: document.documentElement.scrollWidth > width };
  });
}

test('one owned benchmark read per current admission and explicit refresh at each width', async ({
  browser,
}, info) => {
  const filename = owned(process.env.LAICAI_ACCOUNT_READ_PERFORMANCE_BROWSER_MANIFEST);
  const metadata = await lstat(filename);
  expect(
    metadata.isFile() &&
      !metadata.isSymbolicLink() &&
      metadata.nlink === 1 &&
      metadata.size < 1024 * 1024,
  ).toBe(true);
  const manifestBytes = await readFile(filename);
  const manifest = JSON.parse(manifestBytes.toString('utf8')) as Manifest;
  expect(Object.keys(manifest).sort()).toEqual(
    [
      'contract',
      'schema_revision',
      'origin',
      'created_at',
      'identity',
      'account',
      'benchmark',
      'assets',
    ].sort(),
  );
  expect(manifest.contract).toBe('account-read-performance-browser/v1');
  expect(manifest.schema_revision).toBe('0046_forward_simulation');
  expect(manifest.origin).toBe(ORIGIN);
  const account = parseAccount(manifest.account, 'fixture', manifest.account.id);
  const benchmark = parseBenchmark(manifest.benchmark, account, 'fixture');
  expect(benchmark.status).toBe('linked');
  const assets: Record<string, string> = {
    'index.html': sha(await readFile(new URL('../dist/index.html', import.meta.url))),
  };
  for (const name of await readdir(new URL('../dist/assets/', import.meta.url)))
    assets['assets/' + name] = sha(
      await readFile(new URL('../dist/assets/' + name, import.meta.url)),
    );
  expect(assets).toEqual(manifest.assets);
  const target = accountTargetUrl(
    {
      accountId: account.id,
      scope: 'fixture',
      instrumentId: account.instrument_id,
      releaseId: account.strategy_release.id,
      includeArchived: false,
    },
    ORIGIN,
  );
  const base = `/api/v1/simulations/accounts/${account.id}`;
  const benchmarkPath = base + '/benchmark';
  const apiUrls = [
    '/api/v1/system/alerts?scope=fixture&status=active&limit=20',
    '/api/v1/system/scans?scope=fixture',
    '/api/v1/system/incident-monitor?scope=fixture',
    '/api/v1/simulations/accounts?scope=fixture&include_archived=false&limit=50',
    base + '?scope=fixture',
    benchmarkPath + '?scope=fixture',
    base + '/valuation-reports?scope=fixture&limit=20',
    base + '/comparison-reports?scope=fixture&limit=20',
    base + '/corporate-actions?scope=fixture',
    base + '/decisions?scope=fixture&limit=10',
  ].map(normalized);
  const allowed = new Set([
    ...apiUrls,
    normalized(target),
    ...Object.keys(assets)
      .filter((key) => key !== 'index.html')
      .map((key) => normalized('/' + key)),
  ]);
  const output = owned(process.env.LAICAI_ACCOUNT_READ_PERFORMANCE_BROWSER_OUTPUT);
  const directory = path.join(output, info.project.name);
  await mkdir(directory, { recursive: false });
  const context = await browser.newContext({
    viewport: info.project.use.viewport,
    locale: 'zh-CN',
    reducedMotion: 'reduce',
    serviceWorkers: 'block',
  });
  await context.addInitScript(
    ({ origin, urls }) => {
      if (location.origin === origin) sessionStorage.setItem('laicai.mode', JSON.stringify('demo'));
      const admitted = new Set(urls);
      const nativeFetch = globalThis.fetch;
      const failures: string[] = [];
      Object.defineProperty(globalThis, '__accountReadGuardFailures', { value: failures });
      globalThis.fetch = function (input, init) {
        try {
          const url = new URL(input instanceof Request ? input.url : String(input), location.href);
          url.searchParams.sort();
          const method = init?.method ?? (input instanceof Request ? input.method : 'GET');
          if (
            url.origin !== origin ||
            method !== 'GET' ||
            init?.body != null ||
            !admitted.has(url.href)
          )
            throw new Error();
        } catch {
          failures.push('request_rejected');
          return Promise.reject(new TypeError('ACCOUNT_READ_REQUEST_REJECTED'));
        }
        return Reflect.apply(nativeFetch, this, [input, init]);
      };
    },
    { origin: ORIGIN, urls: [...allowed] },
  );
  const page = await context.newPage();
  const requests: Row[] = [],
    errors: string[] = [],
    rejected: string[] = [],
    shots: object[] = [];
  const rows = new Map<Request, Row>();
  const pending: Promise<void>[] = [];
  const started = new Date().toISOString();
  let phase = 'initial',
    completed = false,
    closed = false;
  const checkpoints: object[] = [];
  let primary: unknown;
  let failed = false;
  let guardRejections: string[] = [];
  page.on('pageerror', () => errors.push('page_error'));
  page.on('request', (request) => {
    if (request.method() !== 'GET' || !allowed.has(normalized(request.url())))
      rejected.push('unknown_request');
    const row: Row = {
      id: requests.length + 1,
      phase,
      method: request.method(),
      url: request.url(),
      resource_type: request.resourceType(),
      started_at: new Date().toISOString(),
      finished_at: null,
      status: null,
      headers: {},
      capture: 'pending',
      body_file: null,
      body_bytes: null,
      body_sha256: null,
    };
    requests.push(row);
    rows.set(request, row);
  });
  async function capture(response: HttpResponse) {
    const row = rows.get(response.request());
    if (!row) throw new Error('UNBOUND_RESPONSE');
    row.status = response.status();
    row.headers = response.headers();
    const bytes = await response.body();
    row.finished_at = new Date().toISOString();
    expect(bytes.length).toBeLessThanOrEqual(8 * 1024 * 1024);
    const name = `http-${String(row.id).padStart(4, '0')}.bin`;
    await writeFile(path.join(directory, name), bytes, { flag: 'wx' });
    row.body_file = `${info.project.name}/${name}`;
    row.body_bytes = bytes.length;
    row.body_sha256 = sha(bytes);
    row.capture = 'actual_bytes';
    expect(row.status).toBe(200);
    const url = new URL(row.url);
    if (url.pathname === benchmarkPath) {
      expect(row.headers['cache-control']).toBe('no-store');
      const value = parseBenchmark(JSON.parse(bytes.toString('utf8')), account, 'fixture');
      expect(stable(value)).toEqual(stable(benchmark));
    } else if (url.pathname === base)
      expect(
        stable(parseAccount(JSON.parse(bytes.toString('utf8')), 'fixture', account.id)),
      ).toEqual(stable(account));
    else if (!url.pathname.startsWith('/api/'))
      expect(sha(bytes)).toBe(assets[url.pathname === '/' ? 'index.html' : url.pathname.slice(1)]);
  }
  page.on('response', (response) =>
    pending.push(
      capture(response).catch(() => {
        const row = rows.get(response.request());
        if (row?.capture === 'pending') row.capture = 'failed';
        errors.push('response_capture_or_validation_failed');
      }),
    ),
  );
  page.on('requestfailed', (request) => {
    const row = rows.get(request);
    if (row) {
      row.capture = 'failed';
      row.finished_at = new Date().toISOString();
    }
    errors.push('request_failed');
  });
  const benchmarkReads = () =>
    requests.filter((row) => new URL(row.url).pathname === benchmarkPath);
  const measurements: object[] = [];
  try {
    await page.goto(new URL(target, ORIGIN).href, { waitUntil: 'domcontentloaded' });
    const comparison = page.getByRole('region', { name: '收益与基准', exact: true });
    const passive = page.getByRole('region', { name: '独立基准账户', exact: true });
    const performanceRefresh = comparison.getByRole('button', {
      name: '刷新收益报告',
      exact: true,
    });
    const benchmarkRefresh = passive.getByRole('button', { name: '刷新独立基准', exact: true });
    async function ready(expected: number) {
      await expect
        .poll(() => benchmarkReads().filter((row) => row.capture === 'actual_bytes').length)
        .toBe(expected);
      await expect(performanceRefresh).toBeEnabled();
      await expect(benchmarkRefresh).toBeEnabled();
      await expect(passive.locator('.ba-context')).toContainText(`策略账户 r${account.revision}`);
      // The next explicit refresh must not abort this stage's still-loading
      // report directory or other account reads. Keep the original6s budget.
      await expect(comparison.locator('.ac-job')).toBeVisible();
      await expect
        .poll(
          () =>
            requests.length > 0 &&
            requests.every((row) => row.capture === 'actual_bytes' && row.status === 200),
        )
        .toBe(true);
      expect(benchmarkReads()).toHaveLength(expected);
      checkpoints.push({
        phase,
        benchmark_reads: expected,
        account_reads: requests.filter((row) => new URL(row.url).pathname === base).length,
      });
    }
    await ready(1);
    phase = 'performance-refresh';
    await performanceRefresh.click();
    await ready(2);
    phase = 'benchmark-refresh';
    await benchmarkRefresh.click();
    await ready(3);
    phase = 'account-refresh';
    await page.getByRole('button', { name: '刷新账户', exact: true }).click();
    await ready(4);
    for (const text of [
      '展开基准订单与固定建仓计划',
      '展开基准成本与公司行动',
      '展开基准独立性与版本标识',
    ])
      await passive.getByText(text, { exact: true }).click();
    for (const section of [comparison, passive]) {
      const value = await geometry(section);
      measurements.push(value);
      expect(value.overflow).toBe(false);
      for (const item of value.controls) {
        expect(item.height).toBeGreaterThanOrEqual(44);
        expect(item.left).toBeGreaterThanOrEqual(-0.5);
        expect(item.right).toBeLessThanOrEqual(value.width + 0.5);
      }
      for (const item of value.text) {
        expect(item.left).toBeGreaterThanOrEqual(-0.5);
        expect(item.right).toBeLessThanOrEqual(value.width + 0.5);
      }
    }
    await Promise.all(pending);
    expect(errors).toEqual([]);
    expect(rejected).toEqual([]);
    expect(
      await page.evaluate(
        () =>
          (globalThis as typeof globalThis & { __accountReadGuardFailures: string[] })
            .__accountReadGuardFailures,
      ),
    ).toEqual([]);
    expect(benchmarkReads()).toHaveLength(4);
    await passive.evaluate((node) => node.scrollIntoView({ block: 'center', behavior: 'instant' }));
    const shot = await page.screenshot({
      path: path.join(directory, 'expanded.png'),
      fullPage: true,
      animations: 'disabled',
    });
    shots.push({
      file: `${info.project.name}/expanded.png`,
      sha256: sha(shot),
      bytes: shot.length,
    });
    completed = true;
  } catch (error) {
    failed = true;
    primary = error;
  } finally {
    try {
      let count = -1;
      while (count !== pending.length) {
        count = pending.length;
        await Promise.all(pending);
      }
      guardRejections = await page.evaluate(
        () =>
          (globalThis as typeof globalThis & { __accountReadGuardFailures: string[] })
            .__accountReadGuardFailures,
      );
      await context.close();
      closed = true;
      count = -1;
      while (count !== pending.length) {
        count = pending.length;
        await Promise.all(pending);
      }
    } catch (error) {
      errors.push('context_or_final_capture_failed');
      if (!failed) {
        failed = true;
        primary = error;
      }
    }
    await writeFile(
      path.join(directory, 'proof.json'),
      JSON.stringify(
        {
          contract: 'account-read-performance-browser-proof/v1',
          project: info.project.name,
          manifest_sha256: sha(manifestBytes),
          started_at: started,
          finished_at: new Date().toISOString(),
          viewport: info.project.use.viewport,
          completed,
          context_closed: closed,
          request_guard: 'original-fetch-parameter-guard/v1',
          guard_rejections: guardRejections,
          requests,
          checkpoints,
          measurements,
          screenshots: shots,
          errors,
          rejected,
        },
        null,
        2,
      ),
      { flag: 'wx' },
    );
  }
  if (failed) throw primary;
  expect(completed && closed).toBe(true);
  expect(errors).toEqual([]);
  expect(rejected).toEqual([]);
  expect(guardRejections).toEqual([]);
  expect(requests.every((row) => row.capture === 'actual_bytes' && row.status === 200)).toBe(true);
  expect(benchmarkReads()).toHaveLength(4);
});
