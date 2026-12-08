/** Built UI replay of an actual owned-PG public DTO; not a live-market proof. */
import { createHash } from 'node:crypto';
import { readFile, readdir, stat, writeFile } from 'node:fs/promises';
import path from 'node:path';
import { expect, test, type Page, type TestInfo } from '@playwright/test';
import {
  categoryFixture,
  TEST_COLLECTION_STATUS,
  TEST_INSTRUMENT,
} from '../src/market/api.test-support';
import { ALERT_COVERAGE } from '../src/platform/alerts-api';
import { testAttention } from '../src/platform/alerts.test-support';
import { monitorFixture } from '../src/platform/incident-monitor.test-support';
import {
  normalizeOverviewOptions,
  parseStrategyOverview,
  type OverviewOptions,
} from '../src/strategies/overview-api';
import { draftFixture, TEMPLATE_FIXTURES } from '../src/strategies/strategy.test-support';
import { scanFixture } from './scan-fixtures';

const enabled = process.env.LAICAI_STRATEGY_OVERVIEW_E2E === '1';
test.skip(!enabled, 'Explicit owned-PG DTO replay opt-in required');
const ORIGIN = 'http://127.0.0.1:4174';
const TARGET = '/?page=strategies&strategy_scope=fixture';
const DIST = new URL('../dist/', import.meta.url);
const digest = (value: Buffer | string) => createHash('sha256').update(value).digest('hex');

async function setup(page: Page) {
  const capture = process.env.LAICAI_STRATEGY_OVERVIEW_CAPTURE;
  const expected = process.env.LAICAI_STRATEGY_OVERVIEW_CAPTURE_SHA256;
  const artifacts = path.resolve(import.meta.dirname, '../../artifacts');
  expect(capture && path.isAbsolute(capture) && capture.startsWith(artifacts + path.sep)).toBe(
    true,
  );
  expect(expected).toMatch(/^[a-f0-9]{64}$/);
  expect((await stat(capture!)).size).toBeLessThan(4 * 1024 * 1024);
  const bytes = await readFile(capture!);
  expect(digest(bytes)).toBe(expected);
  const source = parseStrategyOverview(JSON.parse(bytes.toString('utf8')), { scope: 'fixture' });
  expect(source.items.length).toBeGreaterThanOrEqual(3);
  expect(new Set(source.items.map((row) => row.release.config.algorithm_id)).size).toBe(2);
  expect(source.items.every((row) => Number.isSafeInteger(row.visible_account_count))).toBe(true);
  const draft = draftFixture();
  draft.config.name = '布局测试未保存草稿';
  draft.created_at = source.checked_at;
  draft.updated_at = source.checked_at;
  const assets = new Map<string, string>([
    ['/', digest(await readFile(new URL('index.html', DIST)))],
  ]);
  for (const name of await readdir(new URL('assets/', DIST))) {
    expect(name).toMatch(/^[A-Za-z0-9_-][A-Za-z0-9._-]*$/);
    assets.set('/assets/' + name, digest(await readFile(new URL('assets/' + name, DIST))));
  }
  const state = { denied: false, malformed: false, unavailable: false };
  const calls: { path: string; query: string; method: string; status: number }[] = [];
  const rejected: string[] = [],
    errors: string[] = [];
  page.on('pageerror', () => errors.push('pageerror'));
  await page.clock.install({ time: new Date(source.checked_at) });
  await page.addInitScript(() => {
    sessionStorage.clear();
    localStorage.clear();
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
    if (url.origin !== ORIGIN || request.method() !== 'GET') {
      rejected.push(request.method() + ' ' + url.origin + pathname);
      await route.abort('blockedbyclient');
      return;
    }
    if (!pathname.startsWith('/api/')) {
      if (
        !assets.has(pathname) ||
        (pathname === '/' ? url.search !== TARGET.slice(1) : url.search !== '')
      ) {
        rejected.push('ASSET ' + pathname + url.search);
        await route.abort('blockedbyclient');
        return;
      }
      await route.continue();
      return;
    }
    let body: unknown,
      status = 200;
    if (pathname === '/api/v1/strategies/overview') {
      const options: Record<string, unknown> = Object.fromEntries(url.searchParams);
      options.include_archived = options.include_archived === 'true';
      const { scope, filters } = normalizeOverviewOptions(options as OverviewOptions);
      expect(scope).toBe('fixture');
      const items = source.items.filter(
        ({ release, instrument, runtime, category_ids }) =>
          (!filters.category_id || category_ids.includes(filters.category_id)) &&
          (!filters.asset_type || instrument.asset_type === filters.asset_type) &&
          (!filters.algorithm_id || release.config.algorithm_id === filters.algorithm_id) &&
          (!filters.desired_state || runtime.instance.desired_state === filters.desired_state) &&
          (!filters.actual_state || runtime.instance.actual_state === filters.actual_state) &&
          (filters.include_archived || !release.archived) &&
          (!filters.q ||
            [release.config.name, release.config.hypothesis, instrument.name, instrument.id].some(
              (value) => value.toLowerCase().includes(filters.q.toLowerCase()),
            )),
      );
      body = { ...source, filters, items, total: items.length };
      if (state.denied) {
        status = 403;
        body = { detail: { code: 'FIXTURE_TEST_DATABASE_REQUIRED' } };
      } else if (state.unavailable) {
        status = 503;
        body = { detail: { code: 'STRATEGY_OVERVIEW_UNAVAILABLE' } };
      } else if (state.malformed) body = { ...source, filters, total: 199 };
    } else if (pathname === '/api/v1/strategies/templates' && url.search === '')
      body = { items: TEMPLATE_FIXTURES };
    else if (pathname === '/api/v1/strategies/drafts' && url.search === '')
      body = { items: [draft] };
    else if (pathname === '/api/v1/strategies/drafts/' + draft.id && url.search === '')
      body = draft;
    else if (
      pathname === '/api/v1/strategies/releases' &&
      url.searchParams.get('draft_id') === draft.id &&
      [...url.searchParams.keys()].every((key) => ['draft_id', 'include_archived'].includes(key))
    )
      body = { items: [] };
    else if (pathname === '/api/v1/instruments' && url.search === '')
      body = { items: [TEST_INSTRUMENT], catalog_source: 'configured_candidate' };
    else if (pathname === '/api/v1/market-categories' && url.search === '')
      body = categoryFixture([TEST_INSTRUMENT.id]);
    else if (pathname === '/api/v1/watchlist' && url.search === '') body = { items: [], total: 0 };
    else if (pathname === '/api/v1/research/collection-status' && url.search === '')
      body = TEST_COLLECTION_STATUS;
    else if (
      (url.search === '' &&
        [
          '/api/v1/instruments/XSHG:510300/profile',
          '/api/v1/instruments/XSHG:510300/profile-refresh',
          '/api/v1/instruments/XSHG:510300/overview',
        ].includes(pathname)) ||
      (pathname === '/api/v1/instruments/XSHG:510300/distributions' && url.search === '?limit=20')
    ) {
      // The app's initial market mount can issue these before routing settles.
      // They are explicit unavailable responses, never source calls or fixtures
      // used to make the strategy overview healthy.
      status = 503;
      body = { detail: { code: 'SOURCE_NOT_VERIFIED' } };
    } else if (
      pathname === '/api/v1/system/alerts' &&
      url.search === '?scope=real&status=active&limit=20'
    )
      body = {
        scope: 'real',
        checked_at: source.checked_at,
        coverage: [...ALERT_COVERAGE],
        counts: { active: 0, waiting: 0, recovered: 0, closed: 0 },
        attention: testAttention([]),
        filtered_count: 0,
        items: [],
        next_cursor: null,
      };
    else if (pathname === '/api/v1/system/scans' && url.search === '?scope=real')
      body = scanFixture('real', source.checked_at);
    else if (pathname === '/api/v1/system/incident-monitor' && url.search === '?scope=real')
      body = monitorFixture('real', source.checked_at, 'disabled');
    if (body === undefined) {
      rejected.push('API ' + pathname + url.search);
      await route.abort('blockedbyclient');
      return;
    }
    calls.push({ path: pathname, query: url.search, method: 'GET', status });
    await route.fulfill({
      status,
      contentType: 'application/json',
      headers: { 'Cache-Control': 'no-store' },
      body: JSON.stringify(body),
    });
  });
  return {
    source,
    state,
    calls,
    rejected,
    errors,
    capture_hash: expected,
    assets: Object.fromEntries(assets),
  };
}
async function geometry(page: Page) {
  return page.getByTestId('strategy-overview').evaluate((root) => {
    const width = document.documentElement.clientWidth;
    const bad = [root, ...root.querySelectorAll('*')].flatMap((node) => {
      const element = node as HTMLElement;
      if (!element.getClientRects().length || getComputedStyle(element).visibility === 'hidden')
        return [];
      const rect = element.getBoundingClientRect();
      return rect.left < -1 ||
        rect.right > width + 1 ||
        (element.clientWidth > 0 && element.scrollWidth > element.clientWidth + 1)
        ? [{ tag: element.tagName, class: element.className, left: rect.left, right: rect.right }]
        : [];
    });
    return { width, scrollWidth: document.documentElement.scrollWidth, bad };
  });
}
async function proof(info: TestInfo, value: Awaited<ReturnType<typeof setup>>, layout: unknown) {
  expect(value.rejected).toEqual([]);
  expect(value.errors).toEqual([]);
  expect(value.calls.every((call) => call.method === 'GET')).toBe(true);
  const body = {
    contract: 'strategy-overview-built-pg-replay/v1',
    capture_hash: value.capture_hash,
    checked_at: value.source.checked_at,
    assets: value.assets,
    calls: value.calls,
    layout,
    no_live_market_claim: true,
    no_writes: true,
  };
  await writeFile(info.outputPath('proof.json'), JSON.stringify(body, null, 2) + '\n', {
    flag: 'wx',
  });
  await info.attach('proof.json', {
    path: info.outputPath('proof.json'),
    contentType: 'application/json',
  });
}

test('exact published versions, same-page detail, filters and dirty editor isolation', async ({
  page,
}, info) => {
  const fixture = await setup(page),
    overview = page.getByTestId('strategy-overview');
  await page.goto(TARGET);
  await expect(overview).toHaveAttribute('data-current', 'true');
  const first = overview.locator('[data-release-id]').first();
  await expect(first).toContainText(fixture.source.items[0].release.config.name);
  await expect(first).toContainText('发布 v' + fixture.source.items[0].release.version);
  await expect(first.locator('.sov-summary')).toContainText('可见账户');
  if ([1440, 390].includes(page.viewportSize()!.width)) {
    const core = await first.locator('.sov-summary > div').evaluateAll((nodes) =>
      nodes.slice(0, 3).map((node) => {
        const rect = node.getBoundingClientRect();
        return { top: rect.top, bottom: rect.bottom, height: window.innerHeight };
      }),
    );
    expect(core).toHaveLength(3);
    expect(core.filter((rect) => rect.top < 0 || rect.bottom > rect.height)).toEqual([]);
  }
  let layout = await geometry(page);
  expect(layout.bad).toEqual([]);
  expect(layout.scrollWidth).toBeLessThanOrEqual(layout.width + 1);
  await page.screenshot({ path: info.outputPath('overview-first.png'), fullPage: false });
  await first.locator('summary').click();
  await expect(first.locator('details[open]')).toContainText(fixture.source.items[0].release.id);
  layout = await geometry(page);
  expect(layout.bad).toEqual([]);
  await first.screenshot({ path: info.outputPath('overview-detail.png') });
  const input = page.getByLabel('策略名称', { exact: true });
  await input.fill('本地输入必须保留');
  await expect(overview.getByRole('button', { name: '查看固定版本' }).first()).toBeDisabled();
  const filters = overview.locator('.sov-filter-panel > summary');
  await filters.focus();
  await page.keyboard.press('Enter');
  await expect(overview.getByLabel('总览算法类型')).toBeVisible();
  await overview.getByLabel('总览算法类型').selectOption('price-momentum');
  await overview.getByRole('button', { name: '应用筛选' }).click();
  await expect(overview).toHaveAttribute('data-current', 'true');
  await expect(overview.locator('[data-release-id]')).toHaveCount(
    Math.min(
      4,
      fixture.source.items.filter((item) => item.release.config.algorithm_id === 'price-momentum')
        .length,
    ),
  );
  await expect(input).toHaveValue('本地输入必须保留');
  await overview.getByRole('button', { name: '刷新运行总览' }).click();
  await expect(overview).toHaveAttribute('data-current', 'true');
  await expect(input).toHaveValue('本地输入必须保留');
  await proof(info, fixture, layout);
});

test('expiry and failed refresh withdraw current evidence; 403 removes the old family', async ({
  page,
}, info) => {
  const fixture = await setup(page),
    overview = page.getByTestId('strategy-overview');
  await page.goto(TARGET);
  await expect(overview).toHaveAttribute('data-current', 'true');
  fixture.state.unavailable = true;
  await page.clock.fastForward(61_000);
  await expect(overview).toHaveAttribute('data-current', 'false');
  await expect(overview.locator('[data-release-id]').first()).toContainText('当前状态待核对');
  await expect(overview.locator('[data-release-id]').first()).toContainText('数量待核对');
  fixture.state.denied = true;
  await overview.getByRole('button', { name: '刷新运行总览' }).click();
  await expect(overview.getByRole('alert')).toContainText('旧总览已撤下');
  await expect(overview.locator('[data-release-id]')).toHaveCount(0);
  const layout = await geometry(page);
  expect(layout.bad).toEqual([]);
  await page.screenshot({ path: info.outputPath('overview-withdrawn.png'), fullPage: false });
  await proof(info, fixture, layout);
});
