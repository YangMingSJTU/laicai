import { createHash } from 'node:crypto';
import { readFile, readdir, writeFile } from 'node:fs/promises';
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
import type { PublishedOverview } from '../src/market/api';
import { categoryFixture, TEST_COLLECTION_STATUS } from '../src/market/api.test-support';
import {
  cashYieldPercent,
  parseFundCashYield,
  type FundCashYield,
  type FundCashYieldSource,
} from '../src/market/fund-cash-yield-api';
import { ALERT_COVERAGE } from '../src/platform/alerts-api';
import { testAttention } from '../src/platform/alerts.test-support';
import { monitorFixture } from '../src/platform/incident-monitor.test-support';
import { overviewFixture } from '../src/strategies/overview.test-support';
import { TEMPLATE_FIXTURES } from '../src/strategies/strategy.test-support';
import { OFFLINE_ORIGIN as ORIGIN } from './offline-origin';
import { scanFixture } from './scan-fixtures';

test.skip(
  process.env.LAICAI_FUND_CASH_YIELD_E2E !== '1',
  'Explicit original-HTTP replay opt-in required',
);
test.use({ serviceWorkers: 'block' });

const ID = 'XSHG:510300';
const SOURCE_LEAF = 'fund-cash-yield-live-20261023T060748Z-dbba84703149422a9b6e2ab7253ae045';
const SOURCE = path.resolve(
  path.dirname(fileURLToPath(import.meta.url)),
  '../../artifacts',
  SOURCE_LEAF,
);
const DIST = new URL('../dist/', import.meta.url);
const TARGET =
  '/?page=market&market_experiment_scope=real&market_experiment_instrument=XSHG%3A510300&market_observation_scope=real&market_observation_instrument=XSHG%3A510300&market_observation_kind=fixed';
const ORIGINAL_HASHES = {
  'overview.json': '3af573baa3371938806ead037615314f4d7ac6c64f95bb41d899caf395b82e26',
  'cash-yield-1.json': '9bdfc0cfe3ac90b3450a0b4ac67eece822f5f101e67d59ff5137f49a9de90a85',
  'bars-3m.json': 'c6060aeb62bff5eb4a0ce345293397620e2db2b3b628ede193a4934ae0327d22',
  'bars-all.json': 'cd435a8b3ecebd7155fdf1b0e00c32da6f04de4e630d87c327492887e8108e3f',
} as const;
const hash = (value: Buffer | string) => createHash('sha256').update(value).digest('hex');
type Ready = Extract<FundCashYield, { status: 'ready' }> & { source: FundCashYieldSource };
type Phase = 'original' | 'unknown' | 'ready' | '503' | '403';

function exact(url: URL, expected: Record<string, string>) {
  return (
    [...url.searchParams].length === Object.keys(expected).length &&
    Object.entries(expected).every(
      ([key, value]) =>
        url.searchParams.getAll(key).length === 1 && url.searchParams.get(key) === value,
    )
  );
}

async function original() {
  // Called only inside opted-in tests: discovery/default runs never read ignored artifacts.
  expect(path.resolve(process.env.LAICAI_FUND_CASH_YIELD_SOURCE!)).toBe(SOURCE);
  const files = new Map<string, Buffer>();
  for (const [name, expected] of Object.entries(ORIGINAL_HASHES)) {
    const bytes = await readFile(path.join(SOURCE, name));
    expect(bytes.length).toBeLessThan(2 * 1024 * 1024);
    expect(hash(bytes), `frozen original ${name}`).toBe(expected);
    files.set(name, bytes);
  }
  const receipt = JSON.parse(await readFile(path.join(SOURCE, 'receipt.json'), 'utf8'));
  expect(receipt.status).toBe('backend_verified');
  expect(receipt.normal_tcp_or_browser).toBe(false);
  expect(receipt.http[0]).toMatchObject({
    status: 200,
    sha256: ORIGINAL_HASHES['cash-yield-1.json'],
  });
  const overview = JSON.parse(files.get('overview.json')!.toString()) as PublishedOverview;
  const parsed = parseFundCashYield(
    JSON.parse(files.get('cash-yield-1.json')!.toString()),
    overview,
  );
  expect(parsed.status).toBe('ready');
  if (parsed.status !== 'ready' || parsed.source === null)
    throw new Error('Original ready source required');
  expect(parsed.price.close).toBe('4.107');
  expect(cashYieldPercent(parsed.result)).toBe('2.99%');
  const fixed = new Date(Date.parse(parsed.checked_at) + 2_000).toISOString();
  expect(Date.parse(fixed)).toBeLessThan(Date.parse(parsed.expires_at));
  return { files, overview, cash: parsed as Ready, fixed };
}

async function fixture(page: Page, synthetic: boolean) {
  const data = await original();
  const state = { phase: (synthetic ? 'unknown' : 'original') as Phase };
  const assets = new Map<string, string>([
    ['/', hash(await readFile(new URL('index.html', DIST)))],
  ]);
  for (const name of await readdir(new URL('assets/', DIST))) {
    expect(name).toMatch(/^[A-Za-z0-9_-][A-Za-z0-9._-]*$/);
    assets.set(`/assets/${name}`, hash(await readFile(new URL(`assets/${name}`, DIST))));
  }
  const rejected: string[] = [],
    errors: string[] = [],
    pending: Promise<void>[] = [];
  const planned: {
    id: number;
    path: string;
    query: string;
    status: number;
    phase: Phase;
    kind: string;
    sha256: string;
  }[] = [];
  const actual: {
    id: number | null;
    path: string;
    status: number;
    headers: Record<string, string>;
    size?: number;
    sha256?: string;
    capture: string;
  }[] = [];
  const requests = new Map<Request, (typeof planned)[number]>();
  page.on('pageerror', () => errors.push('pageerror'));
  page.on('response', (response) => {
    const url = new URL(response.url());
    if (url.origin !== ORIGIN) return;
    const plan = requests.get(response.request());
    const expected = plan?.sha256 ?? assets.get(url.pathname);
    if (!expected) return;
    const row: (typeof actual)[number] = {
      id: plan?.id ?? null,
      path: decodeURIComponent(url.pathname),
      status: response.status(),
      headers: response.headers(),
      capture: 'pending',
    };
    actual.push(row);
    if (!response.ok()) {
      // Error readers intentionally do not consume arbitrary response bodies.
      // Keep only actually received headers; a planned hash is not body evidence.
      row.capture = 'non_success_headers_only_not_collected';
      return;
    }
    pending.push(
      (async () => {
        try {
          const body = await response.body();
          row.size = body.length;
          row.sha256 = hash(body);
          row.capture = 'actual_body_hashed';
          expect(row.sha256).toBe(expected);
          expect(row.status).toBe(plan?.status ?? 200);
          if (plan) expect(row.headers['cache-control']).toBe('no-store');
        } catch {
          row.capture = 'actual_body_failed';
          errors.push(`body:${row.path}`);
        }
      })(),
    );
  });
  await page.addInitScript((fixed) => {
    const NativeDate = Date,
      now = NativeDate.parse(fixed);
    window.Date = new Proxy(NativeDate, {
      construct(target, args, newTarget) {
        return Reflect.construct(target, args.length ? args : [now], newTarget);
      },
      apply() {
        return new NativeDate(now).toString();
      },
      get(target, key, receiver) {
        return key === 'now' ? () => now : Reflect.get(target, key, receiver);
      },
    });
    localStorage.clear();
    sessionStorage.clear();
    sessionStorage.setItem('laicai.mode', '"real"');
  }, data.fixed);
  await page.routeWebSocket('**/*', (socket) => {
    rejected.push('WEBSOCKET');
    socket.close();
  });
  await page.route('**/*', async (route) => {
    const request = route.request(),
      url = new URL(request.url()),
      pathname = decodeURIComponent(url.pathname);
    const reject = async () => {
      rejected.push(`${request.method()} ${url.origin}${pathname}${url.search}`);
      await route.abort('blockedbyclient');
    };
    if (request.method() !== 'GET' || url.origin !== ORIGIN) return reject();
    if (!pathname.startsWith('/api/')) {
      if (
        !assets.has(pathname) ||
        (pathname === '/' ? url.search !== new URL(TARGET, ORIGIN).search : url.search !== '')
      )
        return reject();
      return route.continue();
    }
    let body: Buffer | string | undefined,
      status = 200,
      kind = 'closed-independent-fixture';
    const json = (value: unknown) => JSON.stringify(value);
    if (pathname === '/api/v1/instruments' && exact(url, {}))
      body = json({ items: [data.overview.instrument], catalog_source: 'registered_catalog' });
    else if (pathname === '/api/v1/market-categories' && exact(url, {}))
      body = json(categoryFixture([ID]));
    else if (pathname === '/api/v1/watchlist' && exact(url, {}))
      body = json({ items: [], total: 0 });
    else if (pathname === `/api/v1/instruments/${ID}/overview` && exact(url, {})) {
      body = data.files.get('overview.json');
      kind = 'original-http-bytes';
    } else if (
      pathname === `/api/v1/instruments/${ID}/cash-yield` &&
      exact(url, { view_context: data.cash.view_context.id })
    ) {
      if (state.phase === 'unknown')
        body = json({
          ...data.cash,
          status: 'unknown',
          reason_code: 'SOURCE_POLICY_UNVERIFIED',
          result: null,
        });
      else if (state.phase === '403' || state.phase === '503') {
        status = Number(state.phase);
        body = json({
          detail: {
            code: status === 403 ? 'FUND_CASH_YIELD_DISABLED' : 'FUND_CASH_YIELD_UNAVAILABLE',
          },
        });
      } else {
        body = data.files.get('cash-yield-1.json');
        kind = 'original-http-bytes';
      }
    } else if (pathname === `/api/v1/instruments/${ID}/bars`) {
      const interval = url.searchParams.get('interval');
      if (
        !['3m', 'all'].includes(interval ?? '') ||
        !exact(url, { view_context: data.cash.view_context.id, interval: interval! })
      )
        return reject();
      body = data.files.get(interval === 'all' ? 'bars-all.json' : 'bars-3m.json');
      kind = 'original-http-bytes';
    } else if (
      ['profile', 'profile-refresh', 'fund-cash-refresh', 'distributions'].some(
        (suffix) => pathname === `/api/v1/instruments/${ID}/${suffix}`,
      )
    ) {
      if (!(pathname.endsWith('/distributions') ? exact(url, { limit: '20' }) : exact(url, {})))
        return reject();
      status = 503;
      body = json({ detail: { code: 'CLOSED_INDEPENDENT_SERVICE_UNAVAILABLE' } });
    } else if (
      pathname === `/api/v1/instruments/${ID}/observations` &&
      ['3', '20'].some((limit) => exact(url, { view_context: data.cash.view_context.id, limit }))
    ) {
      status = 404;
      body = json({ detail: { code: 'CLOSED_HISTORY_NOT_REPLAYED' } });
    } else if (pathname === '/api/v1/research/collection-status' && exact(url, {}))
      body = json(TEST_COLLECTION_STATUS);
    else if (pathname === '/api/v1/strategies/templates' && exact(url, {}))
      body = json({ items: TEMPLATE_FIXTURES });
    else if (pathname === '/api/v1/strategies/drafts' && exact(url, {})) body = json({ items: [] });
    else if (
      pathname === '/api/v1/strategies/overview' &&
      exact(url, { scope: 'real', include_archived: 'false', sort: 'published' })
    )
      body = json({
        ...overviewFixture(0),
        checked_at: data.fixed,
        expires_at: new Date(Date.parse(data.fixed) + 60_000).toISOString(),
      });
    else if (
      pathname === '/api/v1/system/alerts' &&
      exact(url, { scope: 'real', status: 'active', limit: '20' })
    )
      body = json({
        scope: 'real',
        checked_at: data.fixed,
        coverage: [...ALERT_COVERAGE],
        counts: { active: 0, waiting: 0, recovered: 0, closed: 0 },
        attention: testAttention([]),
        filtered_count: 0,
        items: [],
        next_cursor: null,
      });
    else if (pathname === '/api/v1/system/scans' && exact(url, { scope: 'real' }))
      body = json(scanFixture('real', data.fixed));
    else if (pathname === '/api/v1/system/incident-monitor' && exact(url, { scope: 'real' }))
      body = json(monitorFixture('real', data.fixed, 'disabled'));
    else return reject();
    if (body === undefined) return reject();
    const call = {
      id: planned.length + 1,
      path: pathname,
      query: url.search,
      status,
      phase: state.phase,
      kind,
      sha256: hash(body),
    };
    planned.push(call);
    requests.set(request, call);
    await route.fulfill({
      status,
      contentType: 'application/json',
      headers: { 'Cache-Control': 'no-store' },
      body,
    });
  });
  return {
    data,
    state,
    planned,
    actual,
    rejected,
    errors,
    assets,
    cashCalls: () => planned.filter((row) => row.path.endsWith('/cash-yield')),
    async finish(info: TestInfo, completed: boolean, observations: unknown[]) {
      for (let previous = -1; previous !== pending.length; ) {
        previous = pending.length;
        await Promise.all(pending);
      }
      await writeFile(
        info.outputPath('replay-proof.json'),
        JSON.stringify(
          {
            evidence_kind: synthetic
              ? 'synthetic-state-sequence-over-original-quote'
              : 'historical-original-http-body-replay',
            normal_tcp_browser_chain: false,
            natural_current_read: false,
            source_directory: SOURCE,
            original_body_hashes: ORIGINAL_HASHES,
            browser_fixed_date: data.fixed,
            original_checked_at: data.cash.checked_at,
            original_source_clock_precision: [
              data.cash.source.started_at,
              data.cash.source.completed_at,
              ...data.cash.source.reports.map((row) => row.received_at),
            ].map((stamp) => stamp.match(/\.(\d+)/)?.[1].length ?? 0),
            assertions_completed: completed,
            project: info.project.name,
            viewport: info.project.use.viewport,
            planned,
            actual,
            rejected,
            errors,
            observations,
            verdict_authority: 'terminal Playwright runner result, not this proof',
          },
          null,
          2,
        ),
      );
      expect(rejected).toEqual([]);
      expect(errors).toEqual([]);
      expect(actual.some((row) => row.path === '/' && row.capture === 'actual_body_hashed')).toBe(
        true,
      );
      expect(
        actual.some((row) => row.path.endsWith('.js') && row.capture === 'actual_body_hashed'),
      ).toBe(true);
      expect(
        actual.some(
          (row) => row.path.endsWith('/cash-yield') && row.capture === 'actual_body_hashed',
        ),
      ).toBe(true);
    },
  };
}

const section = (page: Page) => page.getByRole('region', { name: '近12月现金分配率', exact: true });
const metric = (page: Page) => page.locator('.fcy-quote-stat');
async function belowHeader(locator: Locator) {
  await locator.evaluate((node) => {
    const header = document.querySelector('.site-header')!.getBoundingClientRect();
    scrollTo({
      top: scrollY + node.getBoundingClientRect().top - header.bottom - 16,
      behavior: 'instant',
    });
  });
  await locator
    .page()
    .evaluate(
      () =>
        new Promise<void>((resolve) =>
          requestAnimationFrame(() => requestAnimationFrame(() => resolve())),
        ),
    );
}
async function geometry(page: Page, expanded: boolean) {
  const value = await page.evaluate((expanded) => {
    const root = document.querySelector('.fcy-panel')!;
    const nodes = [
      ...document.querySelectorAll('.fcy-quote-stat'),
      ...root.querySelectorAll(
        expanded
          ? 'summary, button, dd, code, time, .fcy-report, .fcy-report a'
          : 'summary, button, .fcy-summary',
      ),
    ];
    return {
      client_width: document.documentElement.clientWidth,
      scroll_width: document.documentElement.scrollWidth,
      rectangles: nodes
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
            text_rects: [...range.getClientRects()].map((r) => ({ left: r.left, right: r.right })),
          };
        }),
    };
  }, expanded);
  expect(value.scroll_width).toBeLessThanOrEqual(value.client_width);
  for (const row of value.rectangles) {
    expect(row.left).toBeGreaterThanOrEqual(-1);
    expect(row.right).toBeLessThanOrEqual(value.client_width + 1);
    for (const rect of row.text_rects) {
      expect(rect.left).toBeGreaterThanOrEqual(-1);
      expect(rect.right).toBeLessThanOrEqual(value.client_width + 1);
    }
    if (['SUMMARY', 'BUTTON'].includes(row.tag)) expect(row.height).toBeGreaterThanOrEqual(44);
  }
  return value;
}

test('original HTTP replay: core 2.99% and same-page complete evidence at this width', async ({
  page,
}, info) => {
  const replay = await fixture(page, false),
    observations: unknown[] = [];
  let completed = false;
  try {
    await page.goto(TARGET, { waitUntil: 'domcontentloaded' });
    await expect(metric(page).locator('dd')).toHaveText('2.99%');
    await expect(metric(page)).toContainText(`截至 ${replay.data.cash.price.date}`);
    await expect(page.locator('.primary-price strong')).toHaveText('4.107');
    await expect(section(page).locator(':scope > details.fcy-evidence')).not.toHaveAttribute(
      'open',
      '',
    );
    await belowHeader(page.getByRole('region', { name: '当前品种', exact: true }));
    observations.push({ stage: 'core', geometry: await geometry(page, false) });
    const core = info.outputPath('core-original-http.png');
    await page.screenshot({ path: core });
    await info.attach('core-original-http', { path: core, contentType: 'image/png' });
    await page
      .getByRole('group', { name: '行情区间' })
      .getByRole('button', { name: '全部已接入', exact: true })
      .click();
    await expect
      .poll(() =>
        replay.planned.some(
          (row) => row.path.endsWith('/bars') && row.query.includes('interval=all'),
        ),
      )
      .toBe(true);
    await section(page).getByText('展开计算、来源与覆盖依据', { exact: true }).click();
    await expect(section(page).locator(':scope > details.fcy-evidence')).toHaveAttribute(
      'open',
      '',
    );
    const text = section(page);
    for (const exactText of [
      replay.data.cash.source.snapshot_id,
      replay.data.cash.source.receipt_id,
      replay.data.cash.source.started_at,
      replay.data.cash.source.completed_at,
      replay.data.cash.source.recorded_at,
      replay.data.cash.result.knowledge_cutoff,
    ])
      await expect(text.getByText(exactText, { exact: true })).toBeVisible();
    await expect(text).toContainText(
      `统计窗口 (${replay.data.cash.result.window_start_exclusive}, ${replay.data.cash.result.window_end_inclusive}]`,
    );
    await expect(text).toContainText('支付状态未核验');
    await belowHeader(text);
    const summary = info.outputPath('expanded-rate-and-calculation.png');
    await page.screenshot({ path: summary });
    await info.attach('expanded-rate-and-calculation', { path: summary, contentType: 'image/png' });
    const reports = text.locator('.fcy-report');
    await expect(reports).toHaveCount(2);
    for (const [index, report] of replay.data.cash.source.reports.entries()) {
      const article = reports.nth(index);
      await expect(article).toContainText(report.received_at);
      await expect(article).toContainText(report.document_sha256);
      await expect(article).toContainText(String(report.page_count));
      await expect(article.locator('a')).toHaveAttribute('href', report.document_url);
    }
    observations.push({ stage: 'expanded-all-details', geometry: await geometry(page, true) });
    await belowHeader(reports.first());
    const details = info.outputPath('expanded-original-reports.png');
    await page.screenshot({ path: details });
    await info.attach('expanded-original-reports', { path: details, contentType: 'image/png' });
    expect(replay.cashCalls()).toHaveLength(1);
    expect(replay.cashCalls()[0].sha256).toBe(ORIGINAL_HASHES['cash-yield-1.json']);
    completed = true;
  } finally {
    await replay.finish(info, completed, observations);
  }
});

test('explicit synthetic transitions: unknown → original ready → 503 → ready → 403', async ({
  page,
}, info) => {
  const replay = await fixture(page, true),
    observations: unknown[] = [];
  let completed = false;
  try {
    await page.goto(TARGET, { waitUntil: 'domcontentloaded' });
    await expect(metric(page).locator('dd')).toHaveText('—');
    await expect(section(page).getByRole('status', { name: '分配率核验状态' })).toHaveText(
      '来源含尚未审核的事项，覆盖待核验。',
    );
    const button = section(page).getByRole('button', { name: '重新读取分配率', exact: true });
    for (const phase of ['ready', '503', 'ready', '403'] as const) {
      replay.state.phase = phase;
      await button.click();
      await expect.poll(() => replay.cashCalls().at(-1)?.phase).toBe(phase);
      await expect(metric(page).locator('dd')).toHaveText(phase === 'ready' ? '2.99%' : '—');
      if (phase === '503')
        await expect(section(page).getByRole('status', { name: '分配率核验状态' })).toHaveText(
          '读取未确认，不沿用旧比例',
        );
      if (phase === '403')
        await expect(section(page).getByRole('status', { name: '分配率核验状态' })).toHaveText(
          '展示依据已撤回，旧比例已撤下',
        );
      observations.push({ phase, geometry: await geometry(page, false) });
    }
    await expect(section(page).locator('details')).toHaveCount(0);
    expect(replay.cashCalls().map((row) => row.phase)).toEqual([
      'unknown',
      'ready',
      '503',
      'ready',
      '403',
    ]);
    completed = true;
  } finally {
    await replay.finish(info, completed, observations);
  }
});
