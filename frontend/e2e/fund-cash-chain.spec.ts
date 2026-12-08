/** Owned normal API -> unmodified proxy -> built UI. No DTO replay or clock patch. */
import { createHash } from 'node:crypto';
import { readFile, writeFile } from 'node:fs/promises';
import {
  expect,
  test,
  type Locator,
  type Page,
  type Request,
  type TestInfo,
} from '@playwright/test';
import type { PublishedOverview } from '../src/market/api';
import { parseFundCashRefresh, type FundCashRefresh } from '../src/market/fund-cash-refresh-api';
import {
  cashYieldPercent,
  fundCashYieldReasons,
  parseFundCashYield,
  type FundCashYield,
  type FundCashYieldResult,
} from '../src/market/fund-cash-yield-api';
import { coverageMicros } from '../src/market/market-coverage-api';
import { EXPECTED_API_SCHEMA } from '../src/platform/api-runtime';
import { resolveOfflineOrigin } from './offline-origin';

const enabled =
  process.env.LAICAI_FUND_CASH_CHAIN_LIVE_E2E === '1' &&
  process.env.LAICAI_E2E_DATABASE_ISOLATED === '1';
test.skip(!enabled, 'Explicit owned TEST normal fund cash chain opt-ins required');
test.use({ serviceWorkers: 'block' });
const ORIGIN = resolveOfflineOrigin(process.env.LAICAI_OFFLINE_E2E_PORT ?? '4189');
const ID = 'XSHG:510300',
  BASE = `/api/v1/instruments/${ID}`;
const TARGET =
  '/?page=market&market_experiment_scope=real&market_experiment_instrument=XSHG%3A510300&market_observation_scope=real&market_observation_instrument=XSHG%3A510300&market_observation_kind=fixed';
const hash = (bytes: Buffer) => createHash('sha256').update(bytes).digest('hex');
const exact = (url: URL, fields: Record<string, string>) =>
  [...url.searchParams].length === Object.keys(fields).length &&
  Object.entries(fields).every(
    ([key, value]) =>
      url.searchParams.getAll(key).length === 1 && url.searchParams.get(key) === value,
  );
type ReadyExpected = {
  contract: 'fund-cash-ready-expected/v1';
  view_context: FundCashYield['view_context'];
  price: FundCashYield['price'];
  source: NonNullable<FundCashYield['source']>;
  result: FundCashYieldResult;
  summary_percent: string;
};
type Manifest = {
  contract: 'fund-cash-chain-browser/v1';
  schema_revision: typeof EXPECTED_API_SCHEMA;
  api_origin: string;
  created_at: string;
  refresh: FundCashRefresh;
  cash_yield: FundCashYield;
  overview: PublishedOverview;
  assets: Record<string, string>;
} & (
  | { acceptance_profile?: never; ready_expected?: never }
  | { acceptance_profile: 'cash-yield-ready'; ready_expected: ReadyExpected }
);
const stable = (value: FundCashRefresh | FundCashYield) =>
  Object.fromEntries(
    Object.entries(value).filter(([key]) => !['checked_at', 'expires_at'].includes(key)),
  );

/** A second integer-only oracle, independent of the production parser/formatter. */
function readyExpected(value: ReadyExpected, actual: FundCashYield) {
  expect(Object.keys(value).sort()).toEqual(
    ['contract', 'view_context', 'price', 'source', 'result', 'summary_percent'].sort(),
  );
  expect(value.contract).toBe('fund-cash-ready-expected/v1');
  expect(actual.status).toBe('ready');
  if (actual.status !== 'ready') throw new Error('Ready cash-yield acceptance required');
  expect(actual.reason_code).toBeNull();
  expect(actual.view_context).toEqual(value.view_context);
  expect(actual.price).toEqual(value.price);
  expect(actual.source).toEqual(value.source);
  expect(actual.result).toEqual(value.result);
  const gcd = (a: bigint, b: bigint): bigint => {
    while (b !== 0n) [a, b] = [b, a % b];
    return a;
  };
  const reduce = (n: bigint, d: bigint): [bigint, bigint] => {
    const factor = gcd(n, d);
    return [n / factor, d / factor];
  };
  const decimal = (text: string): [bigint, bigint] => {
    expect(text).toMatch(/^(?:0|[1-9]\d{0,37})(?:\.\d{1,18})?$/);
    expect(text.length).toBeLessThanOrEqual(58);
    const [whole, fraction = ''] = text.split('.');
    return reduce(BigInt(whole + fraction), 10n ** BigInt(fraction.length));
  };
  const fraction = ([numerator, denominator]: [bigint, bigint]) => ({
    numerator: String(numerator),
    denominator: String(denominator),
  });
  const roundedPercent = (n: bigint, d: bigint, places: number) => {
    const scale = 10n ** BigInt(places),
      units = (2n * n * 100n * scale + d) / (2n * d);
    return `${units / scale}.${String(units % scale).padStart(places, '0')}`;
  };
  const { result, price, source } = value;
  expect(result.window_start_exclusive).toBe(
    `${Number(price.date.slice(0, 4)) - 1}${price.date.slice(4)}`,
  );
  expect(result.window_end_inclusive).toBe(price.date);
  expect(result.coverage_end).toBe(source.ranges[1].end);
  expect(result.coverage_end >= price.date).toBe(true);
  const quoteCutoff = coverageMicros(price.cutoff)!,
    dayEnd = coverageMicros(`${price.date}T15:59:59.999999Z`)!;
  expect(coverageMicros(result.knowledge_cutoff)).toBe(quoteCutoff < dayEnd ? quoteCutoff : dayEnd);
  let cash: [bigint, bigint] = [0n, 1n];
  for (const event of result.events) {
    const included = event.ex_date > result.window_start_exclusive && event.ex_date <= price.date;
    expect(event.included).toBe(included);
    expect(event.exclusion_reason).toBe(included ? null : 'outside_window');
    const amount = decimal(event.cash_per_unit);
    if (included) cash = reduce(cash[0] * amount[1] + amount[0] * cash[1], cash[1] * amount[1]);
  }
  expect(result.events.some((event) => event.included)).toBe(true);
  expect(result.events.some((event) => !event.included)).toBe(true);
  expect(result.cash_per_unit).toEqual(fraction(cash));
  const close = decimal(price.close),
    rate = reduce(cash[0] * close[1], cash[1] * close[0]);
  expect(rate[0]).toBeGreaterThan(0n);
  expect(result.yield_ratio).toEqual(fraction(rate));
  expect(result.yield_percent).toBe(roundedPercent(...rate, 6));
  expect(value.summary_percent).toBe(
    rate[0] * 10_000n < rate[1] ? '<0.01%' : `${roundedPercent(...rate, 2)}%`,
  );
  return value;
}

async function manifest() {
  // Inside the opted-in test only: default discovery reads no ignored artifacts.
  const raw = await readFile(process.env.LAICAI_FUND_CASH_CHAIN_BROWSER_MANIFEST!);
  expect(raw.length).toBeLessThanOrEqual(2 * 1024 * 1024);
  const digest = hash(raw);
  expect(digest).toBe(process.env.LAICAI_FUND_CASH_CHAIN_BROWSER_MANIFEST_SHA256);
  const value = JSON.parse(raw.toString('utf8')) as Manifest;
  const keys = [
    'contract',
    'schema_revision',
    'api_origin',
    'created_at',
    'refresh',
    'cash_yield',
    'overview',
    'assets',
  ];
  if (Object.hasOwn(value, 'acceptance_profile')) {
    expect(value.acceptance_profile).toBe('cash-yield-ready');
    keys.push('acceptance_profile', 'ready_expected');
  }
  expect(Object.keys(value).sort()).toEqual(keys.sort());
  expect(value.contract).toBe('fund-cash-chain-browser/v1');
  expect(value.schema_revision).toBe(EXPECTED_API_SCHEMA);
  expect(value.api_origin).toBe('http://127.0.0.1:8045');
  expect(value.api_origin).toBe(process.env.LAICAI_FUND_CASH_CHAIN_API_BASE);
  const created = coverageMicros(value.created_at);
  expect(created).not.toBeNull();
  expect(created!).toBeLessThanOrEqual(BigInt(Date.now()) * 1000n + 999n);
  parseFundCashRefresh(value.refresh, ID);
  parseFundCashYield(value.cash_yield, value.overview);
  if (value.acceptance_profile === 'cash-yield-ready')
    readyExpected(value.ready_expected, value.cash_yield);
  expect(value.refresh.collection_enabled).toBe(true);
  expect(value.refresh.state).toBe('scheduled');
  expect(['published', 'unchanged']).toContain(value.refresh.outcome);
  expect(value.cash_yield.source).not.toBeNull();
  expect(value.refresh.snapshot_id).toBe(value.cash_yield.source!.snapshot_id);
  expect(value.refresh.receipt_id).toBe(value.cash_yield.source!.receipt_id);
  for (const clock of [value.refresh.checked_at, value.cash_yield.checked_at])
    expect(coverageMicros(clock)!).toBeLessThanOrEqual(created!);
  expect(
    value.assets !== null && typeof value.assets === 'object' && !Array.isArray(value.assets),
  ).toBe(true);
  expect(Object.keys(value.assets).length).toBeGreaterThan(0);
  expect(Object.keys(value.assets).length).toBeLessThanOrEqual(128);
  expect(value.assets['index.html']).toMatch(/^[a-f0-9]{64}$/);
  for (const [name, digest] of Object.entries(value.assets)) {
    expect(name).toMatch(/^(?:index\.html|assets\/[A-Za-z0-9_-][A-Za-z0-9._-]*)$/);
    expect(name).not.toContain('..');
    expect(digest).toMatch(/^[a-f0-9]{64}$/);
  }
  return { value, digest };
}

function allowedApi(url: URL, context: string) {
  const pathname = decodeURIComponent(url.pathname);
  if (
    [
      '/api/v1/instruments',
      '/api/v1/market-categories',
      '/api/v1/watchlist',
      '/api/v1/research/collection-status',
      '/api/v1/strategies/templates',
      '/api/v1/strategies/drafts',
      `${BASE}/overview`,
      `${BASE}/profile`,
      `${BASE}/profile-refresh`,
      `${BASE}/fund-cash-refresh`,
    ].includes(pathname)
  )
    return exact(url, {});
  if (pathname === `${BASE}/cash-yield`) return exact(url, { view_context: context });
  if (pathname === `${BASE}/bars`) return exact(url, { view_context: context, interval: '3m' });
  if (pathname === `${BASE}/observations`)
    return ['3', '20'].some((limit) => exact(url, { view_context: context, limit }));
  if (pathname === `${BASE}/distributions`) return exact(url, { limit: '20' });
  if (pathname === '/api/v1/strategies/overview')
    return exact(url, { scope: 'real', include_archived: 'false', sort: 'published' });
  if (pathname === '/api/v1/system/alerts')
    return exact(url, { scope: 'real', status: 'active', limit: '20' });
  return (
    ['/api/v1/system/scans', '/api/v1/system/incident-monitor'].includes(pathname) &&
    exact(url, { scope: 'real' })
  );
}

type Http = {
  id: number;
  method: string;
  path: string;
  query: string;
  started_at: string;
  received_at?: string;
  status?: number;
  headers?: Record<string, string>;
  capture: string;
  body_file?: string;
  size?: number;
  sha256?: string;
};
async function observe(page: Page, wire: Manifest, info: TestInfo) {
  const calls: Http[] = [],
    rejected: string[] = [],
    errors: string[] = [],
    pending: Promise<void>[] = [];
  const requests = new Map<Request, Http>();
  const samples = {
    refresh: [] as FundCashRefresh[],
    cash: [] as FundCashYield[],
    overview: [] as PublishedOverview[],
  };
  page.on('pageerror', () => errors.push('pageerror'));
  page.on('requestfailed', (request) => {
    if (requests.has(request))
      errors.push(`request_failed:${decodeURIComponent(new URL(request.url()).pathname)}`);
  });
  page.on('response', (response) => {
    const row = requests.get(response.request());
    if (!row) return;
    row.received_at = new Date().toISOString();
    row.status = response.status();
    row.headers = response.headers();
    if (!response.ok()) {
      row.capture = 'non_success_headers_only_not_collected';
      return;
    }
    pending.push(
      (async () => {
        try {
          const bytes = await response.body();
          expect(bytes.length).toBeLessThanOrEqual(4 * 1024 * 1024);
          row.size = bytes.length;
          row.sha256 = hash(bytes);
          row.body_file = `http-body-${String(row.id).padStart(4, '0')}.bin`;
          await writeFile(info.outputPath(row.body_file), bytes);
          if (row.path.startsWith('/api/')) {
            if (row.path === `${BASE}/fund-cash-refresh`) {
              const actual = parseFundCashRefresh(JSON.parse(bytes.toString('utf8')), ID);
              expect(stable(actual)).toEqual(stable(wire.refresh));
              samples.refresh.push(actual);
            } else if (row.path === `${BASE}/cash-yield`) {
              const actual = parseFundCashYield(JSON.parse(bytes.toString('utf8')), wire.overview);
              expect(stable(actual)).toEqual(stable(wire.cash_yield));
              if (wire.acceptance_profile === 'cash-yield-ready')
                readyExpected(wire.ready_expected, actual);
              samples.cash.push(actual);
            } else if (row.path === `${BASE}/overview`) {
              const actual = JSON.parse(bytes.toString('utf8')) as PublishedOverview;
              expect(actual).toEqual(wire.overview);
              samples.overview.push(actual);
            }
          } else
            expect(row.sha256).toBe(
              wire.assets[row.path === '/' ? 'index.html' : row.path.slice(1)],
            );
          row.capture = 'actual_body_hashed';
        } catch {
          row.capture = 'actual_body_failed';
          errors.push(`body:${row.path}`);
        }
      })(),
    );
  });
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
      url = new URL(request.url()),
      pathname = decodeURIComponent(url.pathname);
    const allowed =
      request.method() === 'GET' &&
      url.origin === ORIGIN &&
      (pathname.startsWith('/api/')
        ? allowedApi(url, wire.cash_yield.view_context.id)
        : pathname === '/'
          ? url.search === new URL(TARGET, ORIGIN).search
          : url.search === '' && Object.hasOwn(wire.assets, pathname.slice(1)));
    if (!allowed) {
      rejected.push(`${request.method()} ${url.origin}${pathname}${url.search}`);
      return route.abort('blockedbyclient');
    }
    const row: Http = {
      id: calls.length + 1,
      method: request.method(),
      path: pathname,
      query: url.search,
      started_at: new Date().toISOString(),
      capture: 'awaiting_response',
    };
    calls.push(row);
    requests.set(request, row);
    // Guard only: never fetch, fulfill, replace, or manufacture an API response.
    return route.continue();
  });
  return {
    calls,
    rejected,
    errors,
    samples,
    reads: (suffix: string) => calls.filter((row) => row.path === `${BASE}/${suffix}`),
    async finish(completed: boolean, digest: string, observations: unknown[]) {
      for (let prior = -1; prior !== pending.length; ) {
        prior = pending.length;
        await Promise.all(pending);
      }
      await writeFile(
        info.outputPath('fund-cash-chain-proof.json'),
        JSON.stringify(
          {
            contract: 'fund-cash-chain-browser-proof/v1',
            completed: completed && errors.length === 0 && rejected.length === 0,
            manifest_sha256: digest,
            ...(wire.acceptance_profile === 'cash-yield-ready'
              ? {
                  acceptance_profile: wire.acceptance_profile,
                  ready_expected: wire.ready_expected,
                }
              : {}),
            project: info.project.name,
            api_origin: wire.api_origin,
            preview_origin: ORIGIN,
            browser_clock: 'native_unmodified',
            response_mode: 'normal_proxy_tcp_no_fulfillment',
            calls,
            samples,
            errors,
            rejected,
            observations,
            verdict_authority: 'terminal Playwright runner result, not this proof',
          },
          null,
          2,
        ),
      );
      expect(errors).toEqual([]);
      expect(rejected).toEqual([]);
      for (const row of calls) {
        expect(row.method).toBe('GET');
        expect(row.status).toBeDefined();
        expect([200, 403, 404, 503]).toContain(row.status);
        expect(row.capture).toBe(
          row.status === 200 ? 'actual_body_hashed' : 'non_success_headers_only_not_collected',
        );
        if (
          [`${BASE}/overview`, `${BASE}/cash-yield`, `${BASE}/fund-cash-refresh`].includes(row.path)
        ) {
          expect(row.status).toBe(200);
          expect(row.headers?.['cache-control']).toBe('no-store');
        }
      }
      expect(calls.some((row) => row.path === '/' && row.capture === 'actual_body_hashed')).toBe(
        true,
      );
      expect(
        calls.some((row) => row.path.endsWith('.js') && row.capture === 'actual_body_hashed'),
      ).toBe(true);
    },
  };
}

const panel = (page: Page) => page.getByRole('region', { name: '近12月现金分配率', exact: true });
const operation = (page: Page) => page.locator('.fcy-refresh');
async function belowHeader(target: Locator) {
  await target.evaluate((node) => {
    const header = document.querySelector('.site-header')!.getBoundingClientRect();
    scrollTo({
      top: scrollY + node.getBoundingClientRect().top - header.bottom - 16,
      behavior: 'instant',
    });
  });
  await target
    .page()
    .evaluate(
      () =>
        new Promise<void>((resolve) =>
          requestAnimationFrame(() => requestAnimationFrame(() => resolve())),
        ),
    );
}
async function geometry(subject: Locator, completeText = false, minimumRectangles = 3) {
  const result = await subject.evaluate(
    (root, complete) => ({
      client_width: document.documentElement.clientWidth,
      scroll_width: document.documentElement.scrollWidth,
      rectangles: [
        ...root.querySelectorAll(
          complete
            ? 'p, button, summary, dt, dd, code, time, a, strong, span, h2, h3'
            : 'p, button, summary, dt, dd, code, time, a',
        ),
      ]
        .filter((node) => node.getClientRects().length > 0)
        .map((node) => {
          const box = node.getBoundingClientRect(),
            range = document.createRange();
          range.selectNodeContents(node);
          return {
            tag: node.tagName,
            text: node.textContent,
            left: box.left,
            right: box.right,
            height: box.height,
            text_rects: [...range.getClientRects()].map((rect) => ({
              left: rect.left,
              right: rect.right,
            })),
          };
        }),
    }),
    completeText,
  );
  expect(result.scroll_width).toBeLessThanOrEqual(result.client_width);
  expect(result.rectangles.length).toBeGreaterThan(minimumRectangles);
  for (const row of result.rectangles) {
    expect(row.left).toBeGreaterThanOrEqual(-1);
    expect(row.right).toBeLessThanOrEqual(result.client_width + 1);
    if (['SUMMARY', 'BUTTON'].includes(row.tag)) expect(row.height).toBeGreaterThanOrEqual(44);
    for (const rect of row.text_rects) {
      expect(rect.left).toBeGreaterThanOrEqual(-1);
      expect(rect.right).toBeLessThanOrEqual(result.client_width + 1);
    }
  }
  return result;
}

async function readyDetails(
  page: Page,
  source: Locator,
  expected: ReadyExpected,
  info: TestInfo,
  observations: unknown[],
) {
  const { price, result, source: original } = expected;
  const field = (label: string) =>
    source
      .locator('dl > div')
      .filter({ has: page.getByText(label, { exact: true }) })
      .locator('dd');
  for (const identity of [price.bar_id, expected.view_context.id, result.policy_id])
    await expect(source.getByText(identity, { exact: true })).toBeVisible();
  await expect(field('每份窗口现金（精确）')).toHaveText(
    `${result.cash_per_unit.numerator} / ${result.cash_per_unit.denominator} 元 / 份`,
  );
  await expect(field('分配率（精确比值）')).toHaveText(
    `${result.yield_ratio.numerator} / ${result.yield_ratio.denominator}`,
  );
  await expect(field('百分数显示口径')).toContainText(`${result.yield_percent}%`);
  await expect(field('公开信息核验截止')).toContainText(result.knowledge_cutoff);
  await expect(field('公开信息核验截止')).toContainText('不是当时实际收取或精确发布时间');
  await expect(field('来源政策 / 覆盖')).toContainText(
    `${result.coverage_start} 至 ${result.coverage_end}`,
  );
  await expect(field('来源政策 / 覆盖')).toContainText('不是上述12个月窗口起点');
  for (const range of original.ranges)
    await expect(field('完整目录范围')).toContainText(`${range.start} 至 ${range.end}`);
  await expect(field('完整目录范围')).toContainText(
    `每轮 ${original.pages_per_round} 页 · ${original.row_count} 条；两轮核对，不重复计数`,
  );
  await expect(field('来源事实 / 选定收据')).toContainText(`第 ${original.ordinal} 次收据`);
  await belowHeader(field('每份窗口现金（精确）'));
  observations.push({ stage: 'ready-exact-calculation', geometry: await geometry(source, true) });
  await page.screenshot({ path: info.outputPath('normal-cash-ready-calculation.png') });

  const events = source.locator('.fcy-events > li');
  await expect(events).toHaveCount(result.events.length);
  for (const [index, event] of result.events.entries()) {
    const item = events.nth(index);
    await expect(item.locator('strong')).toHaveText(`${event.cash_per_unit} 元 / 份`);
    await expect(item.locator('span')).toHaveText(
      `实际市场除息 ${event.ex_date} · ${event.included ? '计入窗口' : '窗口外，不计入'}`,
    );
    await expect(item.locator('p')).toHaveText(`宣告日 ${event.declared_on} · 普通现金分配`);
    await expect(item.locator('code')).toHaveText(event.id);
  }
  await belowHeader(source.locator('.fcy-events'));
  observations.push({
    stage: 'ready-included-excluded-events',
    geometry: await geometry(source, true),
  });
  await page.screenshot({ path: info.outputPath('normal-cash-ready-events.png') });

  const reports = source.locator('.fcy-report');
  await expect(reports).toHaveCount(original.reports.length);
  for (const [index, report] of original.reports.entries()) {
    const item = reports.nth(index);
    await expect(item.locator('h3')).toHaveText(
      `${report.year}年${report.kind === 'annual' ? '年度' : '中期'}报告`,
    );
    await expect(item.locator('p').first()).toHaveText(
      `公开送出日 ${report.published_on} · ${report.page_count} 页 · ${report.document_size} 字节`,
    );
    await expect(item.locator('time')).toHaveText(report.received_at);
    await expect(item.locator('code')).toHaveText(report.document_sha256);
    const link = item.getByRole('link', { name: '查看上交所原报告', exact: true });
    await expect(link).toHaveAttribute('href', report.document_url);
    await expect(link).toHaveAttribute('target', '_blank');
    await expect(link).toHaveAttribute('rel', 'noopener noreferrer');
    await expect(link).toHaveAttribute('referrerpolicy', 'no-referrer');
    await belowHeader(item);
    const rect = await item.boundingBox();
    expect(rect).not.toBeNull();
    expect(rect!.y + rect!.height).toBeLessThanOrEqual(page.viewportSize()!.height + 1);
    observations.push({
      stage: `ready-${report.kind}-report`,
      report: report.document_url,
      document_sha256: report.document_sha256,
      geometry: await geometry(item, true),
    });
    await page.screenshot({ path: info.outputPath(`normal-cash-ready-${report.kind}-report.png`) });
  }
  await expect(source).toContainText('非账户收益、未来分红承诺或交易许可。支付状态未核验。');
}

test('normal owned cash source: native-clock GETs and same-page original evidence', async ({
  page,
}, info) => {
  const { value: wire, digest } = await manifest(),
    readings = await observe(page, wire, info),
    observations: unknown[] = [];
  let completed = false;
  try {
    await page.goto(TARGET, { waitUntil: 'domcontentloaded' });
    await expect
      .poll(() => [
        readings.samples.overview.length,
        readings.samples.refresh.length,
        readings.samples.cash.length,
      ])
      .toEqual([1, 1, 1]);
    const cash = readings.samples.cash[0],
      refresh = readings.samples.refresh[0];
    const ready = wire.acceptance_profile === 'cash-yield-ready' ? wire.ready_expected : null;
    if (ready) readyExpected(ready, cash);
    await expect(page.getByRole('status', { name: '来源核查状态', exact: true })).toContainText(
      '现金分配来源按计划核查',
    );
    await expect(page.locator('.primary-price strong')).toHaveText(
      Number(cash.price.close).toLocaleString('zh-CN', {
        minimumFractionDigits: 3,
        maximumFractionDigits: 3,
      }),
    );
    const rate = page.locator('.fcy-quote-stat dd');
    const summary =
      ready?.summary_percent ?? (cash.status === 'ready' ? cashYieldPercent(cash.result) : '—');
    await expect(rate).toHaveText(summary);
    if (ready) {
      await expect(panel(page).locator('.fcy-summary > strong')).toHaveText(summary);
      await expect(
        panel(page).getByRole('status', { name: '分配率核验状态', exact: true }),
      ).toHaveText(`价格日期 ${ready.price.date} · ${ready.price.close} 元 / 份`);
      await expect(panel(page)).toContainText(
        `统计窗口 (${ready.result.window_start_exclusive}, ${ready.result.window_end_inclusive}]`,
      );
      await expect(panel(page)).toContainText('实际市场除息不等于个人支付到账');
      const distributions = page.getByRole('region', { name: '收益分配', exact: true });
      await expect(
        distributions.getByRole('heading', { name: '分配记录尚未接入', exact: true }),
      ).toBeVisible();
      await expect(
        distributions.getByText('本区尚未提供基金分配记录；缺少记录不等于没有分红。', {
          exact: true,
        }),
      ).toBeVisible();
      await expect(distributions).not.toContainText('近12个月现金分配率暂未提供');
      const metric = page.locator('.fcy-quote-stat');
      await belowHeader(metric);
      observations.push({ stage: 'ready-quote-metric', geometry: await geometry(metric, true, 2) });
      await page.screenshot({ path: info.outputPath('normal-cash-ready-quote.png') });
    }
    if (cash.status === 'unknown')
      await expect(page.getByRole('status', { name: '分配率核验状态', exact: true })).toHaveText(
        fundCashYieldReasons[cash.reason_code],
      );
    await belowHeader(panel(page));
    observations.push({
      stage: 'native-core',
      geometry: await geometry(panel(page), Boolean(ready)),
    });
    await page.screenshot({ path: info.outputPath('normal-cash-core.png') });
    await panel(page).getByText('展开计算、来源与覆盖依据', { exact: true }).click();
    const source = panel(page).locator(':scope > details.fcy-evidence');
    for (const value of [
      cash.source!.snapshot_id,
      cash.source!.receipt_id,
      cash.source!.started_at,
      cash.source!.completed_at,
      cash.source!.recorded_at,
      cash.price.cutoff,
    ])
      await expect(source.getByText(value, { exact: true }).first()).toBeVisible();
    await expect(source).toContainText(`${cash.price.close} CNY / 份`);
    if (ready) await readyDetails(page, source, ready, info, observations);
    await operation(page).getByText('展开来源核查记录与计划', { exact: true }).click();
    await expect(operation(page).getByText(refresh.snapshot_id!, { exact: true })).toBeVisible();
    await expect(operation(page).getByText(refresh.receipt_id!, { exact: true })).toBeVisible();
    for (const moment of [
      refresh.last_attempt_at,
      refresh.last_finished_at,
      refresh.last_success_at,
      refresh.next_attempt_at,
    ])
      expect(await operation(page).locator(`time[datetime="${moment}"]`).count()).toBeGreaterThan(
        0,
      );
    const nextLocal = new Intl.DateTimeFormat('zh-CN', {
      timeZone: 'Asia/Shanghai',
      dateStyle: 'short',
      timeStyle: 'medium',
      hour12: false,
    }).format(new Date(refresh.next_attempt_at!));
    expect(nextLocal).toContain('00:05:00');
    await expect(operation(page)).toContainText(nextLocal);
    await expect(operation(page)).toContainText('此处只读取本机记录，不触发外部采集');
    await belowHeader(operation(page));
    observations.push({ stage: 'native-original-details', geometry: await geometry(panel(page)) });
    await page.screenshot({ path: info.outputPath('normal-cash-details.png') });
    const before = {
      rate: readings.reads('cash-yield').length,
      price: readings.reads('overview').length,
      bars: readings.reads('bars').length,
      refresh: readings.reads('fund-cash-refresh').length,
    };
    await operation(page).getByRole('button', { name: '重新读取核查状态', exact: true }).click();
    await expect.poll(() => readings.samples.refresh.length).toBe(2);
    await expect(page.getByRole('status', { name: '来源核查状态', exact: true })).toContainText(
      '现金分配来源按计划核查',
    );
    expect(readings.reads('fund-cash-refresh').length).toBe(before.refresh + 1);
    expect(readings.reads('cash-yield').length).toBe(before.rate);
    expect(readings.reads('overview').length).toBe(before.price);
    expect(readings.reads('bars').length).toBe(before.bars);
    expect(coverageMicros(readings.samples.refresh[1].checked_at)!).toBeGreaterThan(
      coverageMicros(refresh.checked_at)!,
    );
    await expect(rate).toHaveText(summary);
    await expect(page).toHaveURL(new URL(TARGET, ORIGIN).href);
    observations.push({
      stage: 'readonly-operational-reread',
      geometry: await geometry(panel(page)),
    });
    completed = true;
  } finally {
    await readings.finish(completed, digest, observations);
  }
});
