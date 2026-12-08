/** Normal owned API + sealed built assets; guard-only routing, no DTO replacement. */
import { createHash } from 'node:crypto';
import { mkdir, readFile, stat, writeFile } from 'node:fs/promises';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { expect, test, type Locator, type Request } from '@playwright/test';
import { decimalText } from '../src/execution/account-format';
import {
  parseStockCashEvidence,
  stockCashEvidenceTicks,
  verifyStockCashEvidenceSnapshot,
  type StockCashEvidenceResponse,
} from '../src/market/stock-cash-evidence-api';

const enabled =
  process.env.LAICAI_STOCK_CASH_EVIDENCE_LIVE_E2E === '1' &&
  process.env.LAICAI_E2E_DATABASE_ISOLATED === '1';
test.skip(!enabled, 'Explicit owned TEST stock cash evidence browser opt-ins required');
const ORIGIN = 'http://127.0.0.1:8044';
const ID = 'XSHG:600519';
const BASE = `/api/v1/instruments/${ID}`;
const ENDPOINT = `${BASE}/stock-cash-evidence`;
const PAGE =
  `${ORIGIN}/?page=market&market_experiment_scope=real&market_experiment_instrument=XSHG%3A600519` +
  '#stock-distributions';
const artifacts = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '../../artifacts');
const sha = (bytes: Buffer) => createHash('sha256').update(bytes).digest('hex');
const exact = (value: object, keys: string[]) =>
  expect(Object.keys(value).sort()).toEqual([...keys].sort());
const stable = (value: StockCashEvidenceResponse) =>
  Object.fromEntries(Object.entries(value).filter(([key]) => key !== 'checked_at'));
const tick = (value: string) => {
  const result = stockCashEvidenceTicks(value);
  expect(result).not.toBeNull();
  return result!;
};
const finishedClock = () => new Date().toISOString();
// Test-only native Python/Node clock quantization bound; not a source TTL or service SLA.
const CLOCK_QUANTIZATION_TICKS = 312_500n;
type Manifest = {
  contract: 'stock-cash-evidence-browser/v1';
  origin: string;
  page_url: string;
  endpoint: string;
  expected: StockCashEvidenceResponse;
  source_identity: {
    database: string;
    oid: number;
    owner: string;
    owner_oid: number;
    marker: string;
    system_identifier: string;
  };
  assets: Record<string, string>;
  created_at: string;
};
function ownedPath(value: string | undefined) {
  expect(value).toBeDefined();
  expect(path.isAbsolute(value!)).toBe(true);
  const resolved = path.resolve(value!);
  expect(resolved.startsWith(artifacts + path.sep)).toBe(true);
  return resolved;
}
async function manifest() {
  const filename = ownedPath(process.env.LAICAI_STOCK_CASH_EVIDENCE_BROWSER_MANIFEST);
  expect((await stat(filename)).size).toBeLessThanOrEqual(1024 * 1024);
  const bytes = await readFile(filename);
  const wire = JSON.parse(bytes.toString('utf8')) as Manifest;
  exact(wire, [
    'contract',
    'origin',
    'page_url',
    'endpoint',
    'expected',
    'source_identity',
    'assets',
    'created_at',
  ]);
  expect(wire.contract).toBe('stock-cash-evidence-browser/v1');
  expect(wire.origin).toBe(ORIGIN);
  expect(wire.page_url).toBe(PAGE);
  expect(wire.endpoint).toBe(ENDPOINT);
  expect(parseStockCashEvidence(wire.expected, ID)).toEqual(wire.expected);
  expect(wire.expected.state).toBe('stored');
  await verifyStockCashEvidenceSnapshot(wire.expected);
  expect(tick(wire.expected.checked_at)).toBeLessThanOrEqual(tick(wire.created_at));
  expect(tick(wire.created_at)).toBeLessThanOrEqual(tick(finishedClock()));
  const identity = wire.source_identity;
  exact(identity, ['database', 'oid', 'owner', 'owner_oid', 'marker', 'system_identifier']);
  expect(identity.database).toMatch(/^laicai_test_process_[a-f0-9]{32}$/);
  expect(Number.isSafeInteger(identity.oid) && identity.oid > 0).toBe(true);
  expect(identity.owner).toBe('laicai');
  expect(identity.owner_oid).toBe(10);
  expect(identity.marker).toMatch(/^laicai-process-smoke-owner:[a-f0-9]{32}$/);
  expect(identity.system_identifier).toMatch(/^[1-9]\d{0,19}$/);
  expect(Object.keys(wire.assets).length).toBeGreaterThan(0);
  expect(Object.keys(wire.assets).length).toBeLessThanOrEqual(128);
  expect(wire.assets['index.html']).toMatch(/^[a-f0-9]{64}$/);
  for (const [name, digest] of Object.entries(wire.assets)) {
    expect(name).toMatch(/^(?:index\.html|assets\/[A-Za-z0-9_-][A-Za-z0-9._-]*)$/);
    expect(name).not.toContain('..');
    expect(digest).toMatch(/^[a-f0-9]{64}$/);
  }
  return { wire, digest: sha(bytes) };
}
const queryIs = (url: URL, values: Record<string, string>) =>
  [...url.searchParams].length === Object.keys(values).length &&
  Object.entries(values).every(
    ([key, value]) =>
      url.searchParams.getAll(key).length === 1 && url.searchParams.get(key) === value,
  );
function allowedApi(url: URL) {
  const pathname = decodeURIComponent(url.pathname);
  if (
    [
      '/api/v1/market-categories',
      '/api/v1/instruments',
      '/api/v1/watchlist',
      `${BASE}/overview`,
      `${BASE}/stock-profile`,
      `${BASE}/stock-profile-refresh`,
      `${BASE}/stock-daily`,
      `${BASE}/stock-daily-refresh`,
      ENDPOINT,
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
type Http = {
  method: string;
  url: string;
  status: number | null;
  started_at: string;
  finished_at: string | null;
  capture: string;
  body_file: string | null;
  body_sha256: string | null;
  body_bytes: number | null;
  headers: { content_type: string | null; cache_control: string | null };
};
type Screenshot = { file: string; sha256: string; width: number; height: number };
type Geometry = {
  client_width: number;
  scroll_width: number;
  min_control_height: number;
  text_inside: boolean;
  controls_inside: boolean;
};
async function measure(subject: Locator): Promise<Geometry> {
  const result = await subject.evaluate((root) => {
    const width = document.documentElement.clientWidth;
    const visible = [
      ...root.querySelectorAll('p, button, summary, dt, dd, code, time, a, strong, span, h3, h4'),
    ].filter(
      (node) => node.getClientRects().length && getComputedStyle(node).visibility !== 'hidden',
    );
    const controls = visible.filter((node) => ['BUTTON', 'SUMMARY', 'A'].includes(node.tagName));
    const inside = (rect: DOMRect) => rect.left >= -1 && rect.right <= width + 1;
    return {
      client_width: width,
      scroll_width: document.documentElement.scrollWidth,
      min_control_height: Math.min(...controls.map((node) => node.getBoundingClientRect().height)),
      controls_inside:
        controls.length >= 6 && controls.every((node) => inside(node.getBoundingClientRect())),
      text_inside:
        visible.length >= 40 &&
        visible.every((node) => {
          const range = document.createRange();
          range.selectNodeContents(node);
          return inside(node.getBoundingClientRect()) && [...range.getClientRects()].every(inside);
        }),
    };
  });
  expect(result.scroll_width).toBeLessThanOrEqual(result.client_width);
  expect(result.min_control_height).toBeGreaterThanOrEqual(44);
  expect(result.text_inside).toBe(true);
  expect(result.controls_inside).toBe(true);
  return result;
}
async function belowHeader(subject: Locator) {
  await subject.evaluate((node) => {
    const header = document.querySelector('.site-header')!.getBoundingClientRect();
    scrollTo({
      top: scrollY + node.getBoundingClientRect().top - header.bottom - 16,
      behavior: 'instant',
    });
  });
  await subject
    .page()
    .evaluate(
      () =>
        new Promise<void>((resolve) =>
          requestAnimationFrame(() => requestAnimationFrame(() => resolve())),
        ),
    );
}

test('normal saved cash evidence stays complete, explicit and same-page at each width', async ({
  page,
}, info) => {
  const { wire, digest } = await manifest();
  const output = ownedPath(process.env.LAICAI_STOCK_CASH_EVIDENCE_BROWSER_OUTPUT);
  const directory = path.join(output, info.project.name);
  await mkdir(directory, { recursive: false });
  const started = new Date().toISOString();
  const requests: Http[] = [],
    screenshots: Screenshot[] = [],
    rejected: string[] = [],
    errors: string[] = [];
  const pending: Promise<void>[] = [];
  const byRequest = new Map<Request, Http>();
  let evidenceReads = 0,
    complete = false,
    geometry: Geometry | null = null;
  const relative = (name: string) => `${info.project.name}/${name}`;
  page.on('pageerror', () => errors.push('pageerror'));
  page.on('requestfailed', (request) => {
    if (byRequest.has(request)) errors.push('request_failed');
  });
  page.on('response', (response) => {
    const row = byRequest.get(response.request());
    if (!row) return;
    row.status = response.status();
    row.headers = {
      content_type: response.headers()['content-type'] ?? null,
      cache_control: response.headers()['cache-control'] ?? null,
    };
    if (!response.ok()) {
      row.finished_at = finishedClock();
      row.capture = 'non_success_headers_only_not_collected';
      return;
    }
    const id = requests.indexOf(row) + 1;
    pending.push(
      (async () => {
        try {
          const bytes = await response.body();
          row.finished_at = finishedClock();
          expect(bytes.length).toBeLessThanOrEqual(8 * 1024 * 1024);
          row.body_file = relative(`http-${String(id).padStart(4, '0')}.bin`);
          row.body_sha256 = sha(bytes);
          row.body_bytes = bytes.length;
          await writeFile(path.join(output, row.body_file), bytes, { flag: 'wx' });
          const url = new URL(row.url),
            pathname = decodeURIComponent(url.pathname);
          if (!pathname.startsWith('/api/')) {
            expect(row.body_sha256).toBe(
              wire.assets[pathname === '/' ? 'index.html' : pathname.slice(1)],
            );
          } else if (pathname === ENDPOINT) {
            expect(response.status()).toBe(200);
            expect(row.headers.cache_control).toBe('no-store');
            const actual = parseStockCashEvidence(JSON.parse(bytes.toString('utf8')), ID);
            await verifyStockCashEvidenceSnapshot(actual);
            expect(stable(actual)).toEqual(stable(wire.expected));
            expect(tick(actual.checked_at)).toBeGreaterThanOrEqual(
              tick(row.started_at) - CLOCK_QUANTIZATION_TICKS,
            );
            expect(tick(actual.checked_at)).toBeLessThanOrEqual(
              tick(row.finished_at) + CLOCK_QUANTIZATION_TICKS,
            );
            evidenceReads += 1;
          }
          row.capture = 'body_captured';
        } catch {
          row.capture = 'body_failed';
          errors.push('body_capture_or_validation_failed');
        }
      })(),
    );
  });
  const capture = async (name: string) => {
    const file = relative(name);
    const bytes = await page.screenshot({ path: path.join(output, file), fullPage: false });
    // PNG IHDR dimensions are the actual raster dimensions, not planned viewport numbers.
    expect(bytes.subarray(0, 8).equals(Buffer.from([137, 80, 78, 71, 13, 10, 26, 10]))).toBe(true);
    screenshots.push({
      file,
      sha256: sha(bytes),
      width: bytes.readUInt32BE(16),
      height: bytes.readUInt32BE(20),
    });
  };
  try {
    await page.addInitScript(() => {
      localStorage.clear();
      sessionStorage.clear();
      sessionStorage.setItem('laicai.mode', '"real"');
    });
    await page.routeWebSocket('**/*', (socket) => {
      rejected.push('WEBSOCKET');
      socket.close();
    });
    await page.route('**/*', async (route) => {
      const request = route.request(),
        url = new URL(request.url());
      const pathname = decodeURIComponent(url.pathname);
      const allowed =
        request.method() === 'GET' &&
        url.origin === ORIGIN &&
        (pathname.startsWith('/api/')
          ? allowedApi(url)
          : pathname === '/'
            ? url.search === new URL(PAGE).search
            : url.search === '' && Object.hasOwn(wire.assets, pathname.slice(1)));
      if (!allowed) {
        rejected.push(`${request.method()} ${url.origin}${pathname}${url.search}`);
        return route.abort('blockedbyclient');
      }
      const row: Http = {
        method: request.method(),
        url: request.url(),
        status: null,
        started_at: new Date().toISOString(),
        finished_at: null,
        capture: 'awaiting_response',
        body_file: null,
        body_sha256: null,
        body_bytes: null,
        headers: { content_type: null, cache_control: null },
      };
      requests.push(row);
      byRequest.set(request, row);
      // Continue the browser's original request. No route.fetch/fulfill/rewrite.
      return route.continue();
    });
    await page.goto(wire.page_url, { waitUntil: 'domcontentloaded' });
    const region = page.getByRole('region', { name: '独立分红实施依据', exact: true });
    await expect(region.getByText('报告记载已实施', { exact: true })).toBeVisible();
    const expected = wire.expected.evidence!;
    const cards = region.locator('.sce-notice');
    await expect(cards).toHaveCount(2);
    for (const [index, notice] of [expected.interim_notice, expected.annual_notice].entries()) {
      await expect(cards.nth(index).locator('.sce-amount strong')).toHaveText(
        decimalText(notice.gross_cash_per_ex_date_share, 8, true),
      );
      await expect(cards.nth(index)).toContainText(notice.scheduled_record_date);
      await expect(cards.nth(index)).toContainText(notice.scheduled_ex_date);
    }
    await expect(cards.nth(1)).toContainText('实际实施待核验');
    await expect(region).toContainText('TTM股息率保持未知');
    await belowHeader(region);
    await capture('core.png');
    const details = region.locator('details.sce-details');
    await expect(details).not.toHaveAttribute('open', '');
    await details.locator('summary').click();
    await expect(details).toHaveAttribute('open', '');
    const revision = details.locator('.sce-revision');
    for (const amount of [
      expected.revision.original_cash_per_share,
      expected.revision.adjusted_cash_per_share,
      expected.revision.original_intended_total_cash,
      expected.revision.adjusted_rounded_total_cash,
    ])
      await expect(revision).toContainText(`${decimalText(amount, 8, true)} 元`);
    const sources = details.locator('.sce-sources li');
    await expect(sources).toHaveCount(4);
    for (const [index, source] of [
      expected.interim_notice,
      expected.annual_notice,
      expected.revision,
      expected.confirmation,
    ].entries()) {
      await expect(sources.nth(index).locator('a')).toHaveAttribute('href', source.document_url);
      await expect(sources.nth(index).locator('code')).toHaveText(
        `SHA-256 ${source.document_sha256}`,
      );
      await expect(sources.nth(index).locator('time')).toHaveText(source.received_at);
    }
    await expect(details).toContainText('年报公开发布日期未知');
    await expect(details).toContainText(expected.confirmation.implemented_on);
    await expect(details.locator('.sce-anchors')).toContainText(wire.expected.snapshot_id!);
    await expect(details.locator('.sce-anchors')).toContainText(wire.expected.receipt_id!);
    geometry = await measure(region);
    await belowHeader(details);
    await capture('expanded.png');
    await belowHeader(sources.nth(0));
    await capture('sources.png');
    const before = requests.filter(
      (row) => decodeURIComponent(new URL(row.url).pathname) === ENDPOINT,
    ).length;
    expect(before).toBe(1);
    const button = region.getByRole('button', { name: '重新读取分红依据', exact: true });
    await button.click();
    await expect.poll(() => evidenceReads).toBe(2);
    await expect(button).toBeEnabled();
    expect(
      requests.filter((row) => decodeURIComponent(new URL(row.url).pathname) === ENDPOINT),
    ).toHaveLength(2);
    await expect(details).toHaveAttribute('open', '');
    expect(page.url()).toBe(wire.page_url);
    geometry = await measure(region);
    complete = true;
  } finally {
    for (let prior = -1; prior !== pending.length; ) {
      prior = pending.length;
      await Promise.all(pending);
    }
    for (const row of requests) {
      if (
        row.status === null ||
        row.finished_at === null ||
        (row.status >= 200 && row.status < 300
          ? row.capture !== 'body_captured'
          : row.capture !== 'non_success_headers_only_not_collected')
      )
        errors.push('incomplete_http_evidence');
    }
    const hasDocument = requests.some(
      (row) => new URL(row.url).pathname === '/' && row.capture === 'body_captured',
    );
    const hasScript = requests.some(
      (row) => new URL(row.url).pathname.endsWith('.js') && row.capture === 'body_captured',
    );
    if (!hasDocument || !hasScript) errors.push('missing_built_assets');
    const viewport = page.viewportSize()!;
    await writeFile(
      path.join(directory, 'proof.json'),
      JSON.stringify(
        {
          contract: 'stock-cash-evidence-browser-proof/v1',
          completed: complete && !errors.length && !rejected.length,
          project: info.project.name,
          viewport,
          client_width: await page.evaluate(() => document.documentElement.clientWidth),
          manifest_sha256: digest,
          started_at: started,
          finished_at: finishedClock(),
          url: page.url(),
          requests,
          screenshots,
          evidence_reads: evidenceReads,
          unreplaced_api: true,
          rejected,
          errors,
          geometry,
        },
        null,
        2,
      ),
      { flag: 'wx' },
    );
    expect(errors).toEqual([]);
    expect(rejected).toEqual([]);
  }
});
