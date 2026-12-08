import { readFile } from 'node:fs/promises';
import { extname, resolve, sep } from 'node:path';
import { fileURLToPath } from 'node:url';
import { expect, test, type Locator, type Page, type TestInfo } from '@playwright/test';
import {
  createTestService,
  TEST_INSTRUMENT,
  TEST_OVERVIEW,
  TEST_SECTION,
  categoryFixture,
} from '../src/market/api.test-support';
import { FUND_PROFILE_ID, parseFundProfile } from '../src/market/fund-profile-api';
import { parseFundProfileRefresh } from '../src/market/fund-profile-refresh-api';
import { ALERT_COVERAGE } from '../src/platform/alerts-api';
import { testAttention } from '../src/platform/alerts.test-support';
import { monitorFixture } from '../src/platform/incident-monitor.test-support';
import { scanFixture } from './scan-fixtures';

const ORIGIN = 'https://laicai.invalid',
  DIST = fileURLToPath(new URL('../dist/', import.meta.url));
const PROFILE = `/api/v1/instruments/${FUND_PROFILE_ID}/profile`,
  REFRESH = `${PROFILE}-refresh`;
const mime: Record<string, string> = {
  '.html': 'text/html',
  '.js': 'text/javascript',
  '.css': 'text/css',
  '.svg': 'image/svg+xml',
  '.woff2': 'font/woff2',
  '.png': 'image/png',
};
function decode(value: string): string {
  return value.replace(/&(?:quot|apos|lt|gt|amp);|&#(?:\d+|x[0-9a-fA-F]+);/g, (entity) => {
    if (entity.startsWith('&#x'))
      return String.fromCodePoint(Number.parseInt(entity.slice(3, -1), 16));
    if (entity.startsWith('&#')) return String.fromCodePoint(Number(entity.slice(2, -1)));
    return (
      { '&quot;': '"', '&apos;': "'", '&lt;': '<', '&gt;': '>', '&amp;': '&' } as Record<
        string,
        string
      >
    )[entity];
  });
}
async function captures(file: string, property: string): Promise<unknown[]> {
  if (!/^[a-z0-9-]+\.xml$/.test(file)) throw new Error('INVALID_CAPTURE_NAME');
  const xml = await readFile(
    fileURLToPath(new URL(`../../artifacts/${file}`, import.meta.url)),
    'utf8',
  );
  expect(xml).not.toMatch(/(?:failures|errors|skipped)="[1-9]/);
  return [
    ...xml.matchAll(new RegExp(`<property name="${property}" value="([^"]*)"\\s*\\/>`, 'g')),
  ].map((match) => JSON.parse(decode(match[1])));
}
async function fixture(page: Page) {
  const raw = await captures(
    process.env.LAICAI_FUND_PROFILE_REFRESH_JUNIT ?? 'profile-refresh-owned-pg-final-20261019.xml',
    'fund_profile_refresh_public_dto',
  );
  const refreshed = raw.map((value) => parseFundProfileRefresh(value, FUND_PROFILE_ID));
  expect(refreshed).toHaveLength(8);
  const profiles = (await captures(
    'fund-profiles-decimal-owned-pg-20261019.xml',
    'fund_profile_public_dto',
  )) as { payload: unknown }[];
  const report = profiles
    .map((r) => parseFundProfile(r.payload, FUND_PROFILE_ID))
    .find((p) => p.data_mode === 'real')!;
  expect(report.data_mode).toBe('real');
  const selected = refreshed[5];
  const now = selected.checked_at;
  const behavior = { refresh: selected, failure: null as null | 403 | 404 | 503 | 'bad200' };
  const instrument = structuredClone(TEST_INSTRUMENT);
  instrument.name = '界面验收 ETF · 离线复现公开响应（非当前运行证明）';
  instrument.capabilities.profile = {
    status: 'available',
    reason_code: 'FUND_REPORTED_PROFILE',
    reason: '固定报告期资料；刷新状态为隔离测试库的实际公开响应。',
  };
  instrument.capabilities.research = {
    status: 'disabled',
    reason_code: 'UI_FIXTURE_QUOTE_ONLY',
    reason: '界面验收，不连接当前研究输出。',
  };
  const source = createTestService(),
    calls: string[] = [],
    rejected: string[] = [],
    errors: string[] = [];
  const allowed = new Set([
    '/api/v1/market-categories',
    '/api/v1/instruments',
    '/api/v1/watchlist',
    '/api/v1/research/collection-status',
    '/api/v1/research/runs',
    '/api/v1/system/incident-monitor',
    '/api/v1/system/scans',
    '/api/v1/system/alerts',
    ...['overview', 'bars', 'profile', 'profile-refresh', 'distributions', 'observations'].map(
      (name) => `/api/v1/instruments/${FUND_PROFILE_ID}/${name}`,
    ),
  ]);
  page.on('pageerror', (error) => errors.push(error.message));
  await page.clock.install({ time: new Date(now) });
  await page.addInitScript(() => sessionStorage.setItem('laicai.mode', '"real"'));
  await page.route('**/*', async (route) => {
    const request = route.request(),
      url = new URL(request.url()),
      path = decodeURIComponent(url.pathname);
    if (url.origin !== ORIGIN || request.method() !== 'GET') {
      rejected.push(`${request.method()} ${url.origin}${path}`);
      await route.abort('blockedbyclient');
      return;
    }
    if (!path.startsWith('/api/')) {
      if (path === '/favicon.ico') {
        await route.fulfill({ status: 204, body: '' });
        return;
      }
      const relative = path === '/' ? 'index.html' : path.slice(1),
        asset = resolve(DIST, relative);
      if (
        !(relative === 'index.html' || /^assets\/[A-Za-z0-9._-]+$/.test(relative)) ||
        !asset.startsWith(`${resolve(DIST)}${sep}`) ||
        !mime[extname(asset)]
      ) {
        rejected.push(`asset ${path}`);
        await route.abort('blockedbyclient');
        return;
      }
      await route.fulfill({
        status: 200,
        contentType: mime[extname(asset)],
        body: await readFile(asset),
      });
      return;
    }
    if (!allowed.has(path)) {
      rejected.push(`API ${path}`);
      await route.abort('blockedbyclient');
      return;
    }
    calls.push(path);
    let body: unknown;
    if (path === REFRESH) {
      expect([...url.searchParams]).toEqual([]);
      if (typeof behavior.failure === 'number') {
        await route.fulfill({
          status: behavior.failure,
          contentType: 'text/plain',
          body: 'PRIVATE_REFRESH_REFUSAL',
        });
        return;
      }
      body =
        behavior.failure === 'bad200'
          ? { ...behavior.refresh, state: 'healthy' }
          : behavior.refresh;
    } else if (path === PROFILE) {
      expect([...url.searchParams]).toEqual([]);
      body = report;
    } else if (path === '/api/v1/instruments')
      body = { items: [instrument], catalog_source: 'registered_catalog' };
    else if (path === '/api/v1/market-categories') body = categoryFixture([FUND_PROFILE_ID]);
    else if (path.endsWith('/overview')) body = { ...TEST_OVERVIEW, instrument };
    else if (
      path.endsWith('/bars') ||
      path.endsWith('/distributions') ||
      path.endsWith('/observations')
    )
      body = path.endsWith('/bars') ? { ...TEST_SECTION, session_projection: null } : TEST_SECTION;
    else if (path === '/api/v1/system/incident-monitor') body = monitorFixture('real', now);
    else if (path === '/api/v1/system/scans') body = scanFixture('real', now);
    else if (path === '/api/v1/system/alerts')
      body = {
        scope: 'real',
        checked_at: now,
        coverage: [...ALERT_COVERAGE],
        counts: { active: 0, waiting: 0, recovered: 0, closed: 0 },
        attention: testAttention([]),
        filtered_count: 0,
        items: [],
        next_cursor: null,
      };
    else body = await (await source.fetch(url.href)).json();
    await route.fulfill({
      status: 200,
      contentType: 'application/json',
      body: JSON.stringify(body),
    });
  });
  return { behavior, calls, rejected, errors, refreshed, report };
}
const section = (page: Page) => page.getByRole('region', { name: '基金资料', exact: true });
async function open(page: Page) {
  await page.goto(
    '/?page=market&market_observation_scope=real&market_observation_instrument=XSHG%3A510300&market_observation_kind=fixed',
  );
  await expect(section(page).getByText('948.72亿元', { exact: true })).toBeVisible();
  await expect(section(page).getByText('按计划核查报告来源', { exact: true })).toBeVisible();
}
async function shot(page: Page, anchor: Locator, info: TestInfo, name: string) {
  // Keep this bounded engineering provenance visible even after scrolling away
  // from the instrument name. It is test-owned, never production UI or data.
  await page.evaluate(() => {
    if (document.querySelector('[data-engineering-provenance]')) return;
    const banner = document.createElement('div');
    banner.dataset.engineeringProvenance = 'profile-refresh';
    banner.textContent = '界面验收 · 离线复现隔离库响应，非当前 Worker 状态';
    Object.assign(banner.style, {
      position: 'fixed',
      zIndex: '1000',
      left: '0',
      right: '0',
      top: `${document.querySelector('.site-header')?.getBoundingClientRect().height ?? 104}px`,
      textAlign: 'center',
      color: '#56647c',
      background: '#f2f5fa',
      borderBottom: '1px solid #dfe6ef',
      padding: '6px 12px',
      fontSize: '11px',
      lineHeight: '1.6',
      pointerEvents: 'none',
    });
    document.body.append(banner);
  });
  await anchor.evaluate((element) => {
    const header = document.querySelector('.site-header')?.getBoundingClientRect().height ?? 104;
    const provenance =
      document.querySelector('[data-engineering-provenance]')?.getBoundingClientRect().height ?? 0;
    window.scrollTo({
      top: scrollY + element.getBoundingClientRect().top - header - provenance - 14,
      behavior: 'instant',
    });
  });
  expect(
    await page.evaluate(
      () => document.documentElement.scrollWidth <= document.documentElement.clientWidth + 1,
    ),
  ).toBe(true);
  await page.screenshot({ path: info.outputPath(name), animations: 'disabled' });
}
function clean(state: Awaited<ReturnType<typeof fixture>>) {
  expect(state.rejected).toEqual([]);
  expect(state.errors).toEqual([]);
}
for (const viewport of [
  { width: 1440, height: 900 },
  { width: 1024, height: 768 },
  { width: 390, height: 844 },
])
  test(`offline captured refresh same-page hierarchy ${viewport.width}`, async ({ page }, info) => {
    await page.setViewportSize(viewport);
    const state = await fixture(page);
    await open(page);
    await expect(section(page).getByText(/最近核查成功/)).toBeVisible();
    await expect(section(page).getByText('最近尝试', { exact: true })).toHaveCount(0);
    const distribution = page.getByRole('region', { name: '收益分配', exact: true });
    const distributionBefore = viewport.width > 760 ? await distribution.boundingBox() : null;
    await shot(page, section(page), info, `profile-refresh-${viewport.width}-core.png`);
    await section(page).getByRole('button', { name: '展开报告资料与来源', exact: true }).click();
    await expect(section(page).getByText('最近尝试', { exact: true })).toBeVisible();
    await expect(section(page)).toContainText('已取得并核验报告，保存了新的资料快照');
    await expect(section(page)).toContainText('不是 Worker 在线证明');
    await expect(section(page)).toContainText('后台扫描返回也不等于资料采集成功');
    if (viewport.width > 760) {
      const [reportBox, distributionAfter] = await Promise.all([
        section(page).boundingBox(),
        distribution.boundingBox(),
      ]);
      expect(distributionBefore).not.toBeNull();
      expect(reportBox).not.toBeNull();
      expect(distributionAfter).not.toBeNull();
      expect(Math.abs(distributionAfter!.height - distributionBefore!.height)).toBeLessThan(1);
      expect(distributionAfter!.height).toBeLessThan(reportBox!.height / 2);
    }
    await shot(
      page,
      section(page).getByRole('heading', { name: '资料自动核查' }),
      info,
      `profile-refresh-${viewport.width}-details.png`,
    );
    expect(state.calls.filter((p) => p === PROFILE)).toHaveLength(1);
    expect(state.calls.filter((p) => p === REFRESH)).toHaveLength(1);
    clean(state);
  });
for (const failure of [403, 404, 503, 'bad200'] as const)
  test(`offline refresh ${failure} withdrawal respects report permission boundary`, async ({
    page,
  }) => {
    const state = await fixture(page);
    await open(page);
    const original = page.url(),
      prior = state.calls.filter((p) => p !== PROFILE && p !== REFRESH);
    state.behavior.failure = failure;
    await section(page).getByRole('button', { name: '刷新基金资料', exact: true }).click();
    if (failure === 403) {
      await expect(section(page).getByRole('alert')).toBeVisible();
      await expect(section(page)).not.toContainText('948.72亿元');
    } else {
      await expect(section(page).getByText('核查状态待确认', { exact: true })).toBeVisible();
      await expect(section(page)).toContainText('948.72亿元');
    }
    await expect(section(page).getByText('按计划核查报告来源', { exact: true })).toHaveCount(0);
    await expect(section(page)).not.toContainText('PRIVATE_REFRESH_REFUSAL');
    expect(page.url()).toBe(original);
    expect(state.calls.filter((p) => p !== PROFILE && p !== REFRESH)).toEqual(prior);
    clean(state);
  });
test('offline captured failed refresh retains the last actual successful check without inventing collection success', async ({
  page,
}) => {
  const state = await fixture(page);
  await open(page);
  state.behavior.refresh = state.refreshed[6];
  await section(page).getByRole('button', { name: '刷新基金资料', exact: true }).click();
  await expect(section(page).getByText('上次核查未完成，等待重试', { exact: true })).toBeVisible();
  await section(page).getByRole('button', { name: '展开报告资料与来源', exact: true }).click();
  await expect(section(page)).toContainText('来源未通过核验');
  await expect(section(page)).toContainText('不是报告缺失或业务任务数量');
  await expect(section(page)).toContainText('948.72亿元');
  clean(state);
});
