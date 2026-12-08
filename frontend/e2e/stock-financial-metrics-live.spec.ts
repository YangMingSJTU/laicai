import { createHash } from 'node:crypto';
import { lstat, mkdir, readFile, writeFile } from 'node:fs/promises';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { expect, test, type Locator, type Request, type Response } from '@playwright/test';
import {
  parseStockProfile,
  STOCK_PROFILE_ID,
  type StockNumber,
  type StockProfileResponse,
} from '../src/market/stock-profile-api';

const enabled =
  process.env.LAICAI_STOCK_FINANCIAL_METRICS_LIVE_E2E === '1' &&
  process.env.LAICAI_E2E_DATABASE_ISOLATED === '1';
test.skip(!enabled, 'Explicit owned normal API financial-metrics browser opt-ins required');
const ORIGIN = 'http://127.0.0.1:8057';
const ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '../..');
const PROFILE = `/api/v1/instruments/${STOCK_PROFILE_ID}/stock-profile`;
const PAGE = `${ORIGIN}/?page=market&market_experiment_scope=real&market_experiment_instrument=XSHG%3A600519&market_observation_scope=real&market_observation_instrument=XSHG%3A600519&market_observation_kind=fixed`;
const sha = (data: Uint8Array) => createHash('sha256').update(data).digest('hex');
type Ready = Extract<StockProfileResponse, { data_mode: 'real' }>;
type Manifest = {
  contract: 'stock-financial-metrics-browser/v1';
  schema_revision: '0046_forward_simulation';
  origin: typeof ORIGIN;
  created_at: string;
  identity: Record<string, unknown>;
  profile: Ready;
  assets: Record<string, string>;
};
type Row = {
  id: number;
  method: string;
  url: string;
  resource_type: string;
  started_at: string;
  finished_at: string | null;
  status: number | null;
  headers: Record<string, string>;
  capture: 'pending' | 'actual_bytes' | 'failed' | 'rejected_not_collected';
  body_file: string | null;
  body_bytes: number | null;
  body_sha256: string | null;
};
function owned(value: string | undefined) {
  expect(typeof value).toBe('string');
  expect(path.isAbsolute(value!)).toBe(true);
  const resolved = path.resolve(value!);
  expect(resolved.startsWith(path.join(ROOT, 'artifacts') + path.sep)).toBe(true);
  return resolved;
}
function allowedApi(url: URL) {
  const pathname = decodeURIComponent(url.pathname);
  if (
    [
      '/api/v1/market-categories',
      '/api/v1/instruments',
      '/api/v1/watchlist',
      ...[
        'overview',
        'stock-profile',
        'stock-profile-refresh',
        'stock-daily',
        'stock-daily-refresh',
        'stock-cash-evidence',
      ].map((name) => `/api/v1/instruments/${STOCK_PROFILE_ID}/${name}`),
    ].includes(pathname)
  )
    return url.search === '';
  if (['/api/v1/system/scans', '/api/v1/system/incident-monitor'].includes(pathname))
    return url.search === '?scope=real';
  return (
    pathname === '/api/v1/system/alerts' && url.search === '?scope=real&status=active&limit=20'
  );
}
// Test-only coefficient arithmetic, independent of the product's display
// formatter and its decimal-string ratio shifting implementation.
function display(value: StockNumber, digits = 2, shift = 0) {
  if (value.value === null) return '—';
  const negative = value.value.startsWith('-');
  const [integer, fraction = ''] = value.value.replace(/^-/, '').split('.');
  const coefficient = BigInt(integer + fraction);
  function rounded(places: number): bigint {
    const exponent = places + shift - fraction.length;
    if (exponent >= 0) return coefficient * 10n ** BigInt(exponent);
    const denominator = 10n ** BigInt(-exponent);
    return (2n * coefficient + denominator) / (2n * denominator);
  }
  let places = digits;
  let units = rounded(places);
  if (units === 0n && coefficient !== 0n) {
    places = 12;
    units = rounded(places);
  }
  const text = units.toString().padStart(places + 1, '0');
  const whole = text.slice(0, -places).replace(/\B(?=(\d{3})+(?!\d))/g, ',');
  const decimals = text.slice(-places).replace(/0+$/, '');
  return `${negative && units !== 0n ? '-' : ''}${whole}${decimals ? '.' + decimals : ''}`;
}
function money(value: StockNumber) {
  if (value.value === null) return '—亿元';
  const [whole, fraction = ''] = value.value.replace(/^-/, '').split('.');
  const coefficient = BigInt(whole + fraction);
  const scale = 10n ** BigInt(fraction.length);
  const places = coefficient >= 100_000_000n * scale ? 8 : coefficient >= 10_000n * scale ? 4 : 0;
  return display(value, 2, -places) + (places === 8 ? '亿元' : places === 4 ? '万元' : '元');
}
async function field(section: Locator, label: string, text: string) {
  const item = section
    .locator('dl.stock-financial-metrics > div')
    .filter({ has: section.page().getByText(label, { exact: true }) });
  await expect(item).toHaveCount(1);
  await expect(item.locator('dd')).toHaveText(text);
}

test('normal current EPS and average ROE use the original profile and native same-page financial anchor', async ({
  browser,
}, info) => {
  const filename = owned(process.env.LAICAI_STOCK_FINANCIAL_METRICS_BROWSER_MANIFEST);
  const stat = await lstat(filename);
  expect(
    stat.isFile() && !stat.isSymbolicLink() && stat.nlink === 1 && stat.size <= 1024 * 1024,
  ).toBe(true);
  const manifestBytes = await readFile(filename);
  const manifest = JSON.parse(manifestBytes.toString('utf8')) as Manifest;
  expect(Object.keys(manifest).sort()).toEqual(
    ['contract', 'schema_revision', 'origin', 'created_at', 'identity', 'profile', 'assets'].sort(),
  );
  expect(manifest.contract).toBe('stock-financial-metrics-browser/v1');
  expect(manifest.schema_revision).toBe('0046_forward_simulation');
  expect(manifest.origin).toBe(ORIGIN);
  expect(Number.isFinite(Date.parse(manifest.created_at))).toBe(true);
  expect(Object.keys(manifest.identity).sort()).toEqual(
    ['database', 'oid', 'owner', 'owner_oid', 'marker', 'system_identifier'].sort(),
  );
  const expected = parseStockProfile(manifest.profile, STOCK_PROFILE_ID);
  expect(expected.data_mode).toBe('real');
  if (expected.data_mode !== 'real') throw new Error('NORMAL_PROFILE_REQUIRED');
  const f = expected.profile.financials;
  expect(f.eps_ttm.value).not.toBeNull();
  expect(f.roe_average.value).not.toBeNull();
  for (const [name, digest] of Object.entries(manifest.assets)) {
    expect(name === 'index.html' || /^assets\/[A-Za-z0-9._-]+$/.test(name)).toBe(true);
    expect(digest).toMatch(/^[0-9a-f]{64}$/);
  }
  expect(manifest.assets['index.html']).toMatch(/^[0-9a-f]{64}$/);
  const output = owned(process.env.LAICAI_STOCK_FINANCIAL_METRICS_BROWSER_OUTPUT);
  const directory = path.join(output, info.project.name);
  await mkdir(directory, { recursive: false });
  const context = await browser.newContext({
    viewport: info.project.use.viewport,
    locale: 'zh-CN',
    reducedMotion: 'reduce',
    serviceWorkers: 'block',
  });
  await context.addInitScript(() => {
    Object.defineProperty(globalThis, '__stockFinancialDocumentId', { value: crypto.randomUUID() });
    sessionStorage.setItem('laicai.mode', '"real"');
  });
  const page = await context.newPage();
  const requests: Row[] = [],
    errors: string[] = [],
    rejected: string[] = [];
  const map = new Map<Request, Row>();
  const pending = new Set<Promise<void>>();
  type Shot = {
    file: string;
    bytes: number;
    sha256: string;
    width: number;
    height: number;
    kind: 'cards' | 'expanded';
  };
  const screenshots: Shot[] = [];
  const started = new Date().toISOString();
  let completed = false,
    closed = false,
    primary: unknown,
    failed = false;
  let geometry: object | null = null,
    anchor: object | null = null,
    financials: Ready['profile']['financials'] | null = null;
  const admitted = (value: string) => {
    const url = new URL(value);
    if (url.origin !== ORIGIN) return false;
    if (url.pathname.startsWith('/api/')) return allowedApi(url);
    if (url.pathname === '/') return url.href === PAGE;
    return (
      url.search === '' && url.hash === '' && Object.hasOwn(manifest.assets, url.pathname.slice(1))
    );
  };
  page.on('pageerror', () => errors.push('page_error'));
  page.on('websocket', () => rejected.push('websocket_not_allowed'));
  page.on('request', (request) => {
    if (request.method() !== 'GET' || !admitted(request.url()))
      rejected.push('request_not_allowed');
    const row: Row = {
      id: requests.length + 1,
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
    map.set(request, row);
  });
  async function capture(response: Response) {
    const row = map.get(response.request());
    if (!row) throw new Error('UNBOUND_RESPONSE');
    row.status = response.status();
    row.headers = response.headers();
    if (!admitted(row.url) || row.method !== 'GET') {
      row.capture = 'rejected_not_collected';
      row.finished_at = new Date().toISOString();
      return;
    }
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
    if (decodeURIComponent(url.pathname) === PROFILE) {
      expect(row.headers['cache-control']).toBe('no-store');
      expect(row.headers['content-type'].split(';')[0]).toBe('application/json');
      const actual = parseStockProfile(JSON.parse(bytes.toString('utf8')), STOCK_PROFILE_ID);
      expect(actual).toEqual(expected);
      if (actual.data_mode !== 'real') throw new Error('NORMAL_PROFILE_REQUIRED');
      financials = actual.profile.financials;
    } else if (!url.pathname.startsWith('/api/'))
      expect(sha(bytes)).toBe(
        manifest.assets[url.pathname === '/' ? 'index.html' : url.pathname.slice(1)],
      );
  }
  page.on('response', (response) => {
    const result = capture(response).catch(() => {
      const row = map.get(response.request());
      if (row) row.capture = 'failed';
      errors.push('response_body_or_validation_failed');
    });
    pending.add(result);
    void result.finally(() => pending.delete(result));
  });
  page.on('requestfailed', (request) => {
    const row = map.get(request);
    if (row) {
      row.capture = 'failed';
      row.finished_at = new Date().toISOString();
    }
    errors.push('request_failed');
  });
  const profileReads = () =>
    requests.filter((row) => decodeURIComponent(new URL(row.url).pathname) === PROFILE).length;
  const drain = async () => {
    while (pending.size) await Promise.all([...pending]);
  };
  async function shot(kind: Shot['kind']) {
    const name = `${kind}.png`;
    const bytes = await page.screenshot({
      path: path.join(directory, name),
      fullPage: kind === 'expanded',
      animations: 'disabled',
    });
    screenshots.push({
      file: `${info.project.name}/${name}`,
      bytes: bytes.length,
      sha256: sha(bytes),
      width: bytes.readUInt32BE(16),
      height: bytes.readUInt32BE(20),
      kind,
    });
  }
  try {
    await page.goto(PAGE, { waitUntil: 'domcontentloaded' });
    const section = page.getByRole('region', { name: '报告期财务', exact: true });
    await field(section, '主营业务收入', money(f.revenue));
    await field(section, '来源报告净利润', money(f.net_profit));
    await field(section, '每股收益 EPS TTM', display(f.eps_ttm, 4) + '元/股');
    await field(section, '平均净资产收益率 ROE', display(f.roe_average, 2, 2) + '%');
    await expect(section).toContainText('2026 Q2');
    await expect(section).toContainText('不声称是最新财报');
    await expect(section).toContainText(f.period_end!);
    await expect(section).toContainText(f.published_on!);
    await expect
      .poll(
        () =>
          requests.length > 0 &&
          requests.every((row) => row.capture === 'actual_bytes' && row.status === 200),
      )
      .toBe(true);
    expect(profileReads()).toBe(1);
    const from = page.url();
    expect(from).toBe(PAGE);
    const documentId = () =>
      page.evaluate(
        () =>
          (globalThis as typeof globalThis & { __stockFinancialDocumentId: string })
            .__stockFinancialDocumentId,
      );
    const before = await documentId();
    const link = page
      .getByRole('navigation', { name: '股票本页内容' })
      .getByRole('link', { name: '报告期财务', exact: true });
    await link.click();
    await expect(page).toHaveURL(PAGE + '#stock-financials');
    let prior: number | null = null;
    const position = () =>
      section.locator('h2').evaluate((heading) => {
        const current = document.querySelectorAll(
          'nav[aria-label="股票本页内容"] a[aria-current="location"]',
        );
        return {
          header_bottom: document.querySelector('.site-header')!.getBoundingClientRect().bottom,
          heading_top: heading.getBoundingClientRect().top,
          company_top: document.getElementById('stock-company')!.getBoundingClientRect().top,
          financial_top: document.getElementById('stock-financials')!.getBoundingClientRect().top,
          current_section: current.length === 1 ? current[0].getAttribute('href')?.slice(1) : null,
        };
      });
    await expect
      .poll(async () => {
        const value = await position();
        const stable = prior !== null && Math.abs(prior - value.heading_top) < 0.5;
        prior = value.heading_top;
        // Parallel company/financial cards intentionally keep the first column
        // current; their native financial anchor still exposes the target.
        const current =
          Math.abs(value.company_top - value.financial_top) <= 1
            ? 'stock-company'
            : 'stock-financials';
        return (
          stable &&
          value.current_section === current &&
          value.heading_top >= value.header_bottom &&
          value.heading_top < (info.project.use.viewport?.height ?? 0)
        );
      })
      .toBe(true);
    anchor = {
      from,
      to: page.url(),
      document_id_before: before,
      document_id_after: await documentId(),
      ...(await position()),
    };
    expect(await documentId()).toBe(before);
    await shot('cards');
    await section.getByText('展开原值与财务口径', { exact: true }).click();
    await expect(
      section.getByText(display(f.eps_ttm, 12) + ' 元/股', { exact: true }),
    ).toBeVisible();
    await expect(section.getByText(display(f.roe_average, 12), { exact: true })).toBeVisible();
    await expect(section).toContainText('非加权、非年化');
    await expect(section).toContainText('不用于重算当日PE');
    geometry = await section.evaluate((node) => {
      const controls = [...node.querySelectorAll('button,summary')]
        .filter((e) => e.getClientRects().length)
        .map((e) => {
          const r = e.getBoundingClientRect();
          return { tag: e.tagName.toLowerCase(), height: r.height, left: r.left, right: r.right };
        });
      const text: { left: number; right: number }[] = [];
      const walker = document.createTreeWalker(node, NodeFilter.SHOW_TEXT);
      while (walker.nextNode()) {
        const range = document.createRange();
        range.selectNodeContents(walker.currentNode);
        for (const r of range.getClientRects())
          if (r.width && r.height) text.push({ left: r.left, right: r.right });
      }
      return {
        client_width: document.documentElement.clientWidth,
        scroll_width: document.documentElement.scrollWidth,
        controls,
        text,
      };
    });
    const g = geometry as {
      client_width: number;
      scroll_width: number;
      controls: { height: number; left: number; right: number }[];
      text: { left: number; right: number }[];
    };
    expect(g.scroll_width).toBeLessThanOrEqual(g.client_width);
    for (const r of [...g.controls, ...g.text]) {
      expect(r.left).toBeGreaterThanOrEqual(-0.5);
      expect(r.right).toBeLessThanOrEqual(g.client_width + 0.5);
    }
    for (const r of g.controls) expect(r.height).toBeGreaterThanOrEqual(44);
    await page.evaluate(() => window.scrollTo({ top: 0, behavior: 'instant' }));
    await expect.poll(() => page.evaluate(() => window.scrollY)).toBe(0);
    await shot('expanded');
    await drain();
    expect(errors).toEqual([]);
    expect(rejected).toEqual([]);
    expect(profileReads()).toBe(1);
    expect(requests.some((row) => row.resource_type === 'document')).toBe(true);
    expect(requests.some((row) => new URL(row.url).pathname.endsWith('.js'))).toBe(true);
    expect(requests.some((row) => new URL(row.url).pathname.endsWith('.css'))).toBe(true);
    completed = true;
  } catch (error) {
    failed = true;
    primary = error;
  } finally {
    try {
      await drain();
      await context.close();
      closed = true;
      await drain();
    } catch (error) {
      errors.push('context_or_body_cleanup_failed');
      if (!failed) {
        failed = true;
        primary = error;
      }
    }
    if (
      !closed ||
      errors.length ||
      rejected.length ||
      requests.some((r) => r.capture !== 'actual_bytes' || r.status !== 200)
    )
      completed = false;
    await writeFile(
      path.join(directory, 'proof.json'),
      JSON.stringify(
        {
          contract: 'stock-financial-metrics-browser-proof/v1',
          project: info.project.name,
          viewport: info.project.use.viewport,
          manifest_sha256: sha(manifestBytes),
          started_at: started,
          finished_at: new Date().toISOString(),
          completed,
          context_closed: closed,
          url: page.url(),
          requests,
          screenshots,
          geometry,
          anchor,
          profile_reads: profileReads(),
          financials,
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
  expect(requests.every((row) => row.capture === 'actual_bytes' && row.status === 200)).toBe(true);
});
