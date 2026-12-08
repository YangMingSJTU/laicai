import { createHash } from 'node:crypto';
import { readFile, readdir, writeFile } from 'node:fs/promises';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { expect, test, type Locator, type Page, type TestInfo } from '@playwright/test';
import { ALERT_COVERAGE } from '../src/platform/alerts-api';
import { testAttention } from '../src/platform/alerts.test-support';
import { CHECKED, page as historyPage, task } from '../src/platform/incident-api.test-support';
import { monitorFixture } from '../src/platform/incident-monitor.test-support';
import { taskTransitionTimeline } from '../src/platform/task-transition.test-support';
import { scanFixture } from './scan-fixtures';

const enabled = process.env.LAICAI_INCIDENT_HISTORY_LOADING_E2E === '1';
// Selected explicitly in the dedicated config; a default checkout never reads dist.
test.skip(!enabled, 'Explicit isolated built-bundle loading check required');
const ORIGIN = 'http://127.0.0.1:4174';
const DIST = fileURLToPath(new URL('../dist/', import.meta.url));
const INCIDENTS = '/api/v1/system/incidents';
const hash = (value: Buffer) => createHash('sha256').update(value).digest('hex');
type Asset = {
  path: string;
  at: string;
  method: string;
  status?: number;
  controlled: 'none' | 'delay' | '404';
};

async function fixture(page: Page) {
  const files = (await readdir(path.join(DIST, 'assets'))).filter((name) => name.endsWith('.js'));
  const chunks = files.filter((name) => /^IncidentHistoryContent-[A-Za-z0-9_-]+\.js$/.test(name));
  // A real emitted production module is required, not a test-generated script.
  expect(chunks).toHaveLength(1);
  const chunk = `/assets/${chunks[0]}`;
  const chunkHash = hash(await readFile(path.join(DIST, 'assets', chunks[0])));
  const assetNames = new Set(
    (await readdir(path.join(DIST, 'assets'))).map((name) => `/assets/${name}`),
  );
  const timeline = taskTransitionTimeline(),
    outer = timeline.items[0].record;
  const timelinePath = `${INCIDENTS}/${outer.incident_id}/events`;
  const assets: Asset[] = [],
    calls: { path: string; method: string; at: string }[] = [];
  const rejected: string[] = [],
    errors: string[] = [];
  const behavior = { block: false, delay: false };
  let release: (() => void) | undefined;
  const delay = new Promise<void>((resolve) => {
    release = resolve;
  });
  let frameEvents = 0;
  const documents: { path: string; at: string }[] = [];
  const documentNonces: string[] = [];
  page.on('framenavigated', (frame) => {
    if (frame === page.mainFrame()) frameEvents++;
  });
  page.on('request', (request) => {
    if (request.isNavigationRequest() && request.frame() === page.mainFrame())
      documents.push({ path: new URL(request.url()).pathname, at: new Date().toISOString() });
  });
  page.on('pageerror', () => errors.push('pageerror'));
  page.on('response', (response) => {
    const url = new URL(response.url());
    if (url.origin !== ORIGIN || url.pathname.startsWith('/api/')) return;
    const entry = assets.findLast(
      (item) => item.path === url.pathname && item.status === undefined,
    );
    if (entry) entry.status = response.status();
  });
  await page.clock.install({ time: new Date(CHECKED) });
  await page.addInitScript(() => {
    sessionStorage.setItem('laicai.mode', '"demo"');
    Reflect.set(window, '__laicaiHistoryLoadingDocument', crypto.randomUUID());
  });
  await page.route('**/*', async (route) => {
    const request = route.request(),
      url = new URL(request.url());
    if (url.origin !== ORIGIN || request.method() !== 'GET') {
      rejected.push(`${request.method()} ${url.origin}${url.pathname}`);
      await route.abort('blockedbyclient');
      return;
    }
    if (!url.pathname.startsWith('/api/')) {
      if (
        !(url.pathname === '/' || assetNames.has(url.pathname)) ||
        (url.pathname !== '/' && url.search)
      ) {
        rejected.push(`asset ${url.pathname}`);
        await route.abort('blockedbyclient');
        return;
      }
      const controlled =
        url.pathname === chunk
          ? behavior.block
            ? '404'
            : behavior.delay
              ? 'delay'
              : 'none'
          : 'none';
      assets.push({
        path: url.pathname,
        at: new Date().toISOString(),
        method: request.method(),
        controlled,
      });
      if (controlled === '404') {
        await route.fulfill({
          status: 404,
          contentType: 'text/plain',
          body: 'Controlled missing history module',
          headers: { 'Cache-Control': 'no-store' },
        });
        return;
      }
      if (controlled === 'delay') await delay;
      // Successful HTML/JS/CSS is always served by the real strict-port preview.
      await route.continue();
      return;
    }
    const allowed = new Set([
      '/api/v1/system/alerts',
      '/api/v1/system/scans',
      '/api/v1/system/incident-monitor',
      INCIDENTS,
      timelinePath,
    ]);
    if (!allowed.has(url.pathname)) {
      rejected.push(`API ${url.pathname}`);
      await route.abort('blockedbyclient');
      return;
    }
    expect(url.searchParams.getAll('scope')).toEqual(['fixture']);
    calls.push({ path: url.pathname, method: request.method(), at: new Date().toISOString() });
    let body: unknown;
    if (url.pathname === '/api/v1/system/alerts') {
      expect([...url.searchParams.keys()]).toEqual(['scope', 'status', 'limit']);
      expect(url.searchParams.get('limit')).toBe('20');
      expect(['active', 'all']).toContain(url.searchParams.get('status'));
      const current = task();
      body = {
        scope: 'fixture',
        checked_at: CHECKED,
        coverage: [...ALERT_COVERAGE],
        counts: { active: 1, waiting: 0, recovered: 0, closed: 0 },
        attention: testAttention([current]),
        filtered_count: 1,
        items: [current],
        next_cursor: null,
      };
    } else if (url.pathname === '/api/v1/system/scans') {
      expect([...url.searchParams.keys()]).toEqual(['scope']);
      body = scanFixture('fixture', CHECKED);
    } else if (url.pathname === '/api/v1/system/incident-monitor') {
      expect([...url.searchParams.keys()]).toEqual(['scope']);
      body = monitorFixture('fixture', CHECKED, 'recorded');
    } else if (url.pathname === INCIDENTS) {
      expect([...url.searchParams.keys()]).toEqual(['scope', 'status', 'limit']);
      expect(url.searchParams.get('limit')).toBe('20');
      expect(['unacknowledged', 'all']).toContain(url.searchParams.get('status'));
      body = historyPage([outer], { watermark: timeline.watermark });
    } else {
      expect([...url.searchParams.keys()]).toEqual([
        'scope',
        'head_event_id',
        'watermark',
        'limit',
      ]);
      expect(url.searchParams.get('head_event_id')).toBe(outer.event_id);
      expect(url.searchParams.get('watermark')).toBe(String(timeline.watermark));
      expect(url.searchParams.get('limit')).toBe('20');
      body = timeline;
    }
    await route.fulfill({
      status: 200,
      contentType: 'application/json',
      body: JSON.stringify(body),
      headers: { 'Cache-Control': 'no-store' },
    });
  });
  return {
    assets,
    calls,
    rejected,
    errors,
    behavior,
    chunk,
    chunkHash,
    outer,
    release: () => release!(),
    navigations: () => documents.length,
    documents,
    documentNonces,
    frameEvents: () => frameEvents,
    chunks: () => assets.filter((entry) => entry.path === chunk),
    historyReads: () => calls.filter((entry) => entry.path === INCIDENTS),
  };
}

async function openBell(page: Page) {
  await page.getByRole('button', { name: /^运行提醒/ }).click();
  const panel = page.getByRole('region', { name: '后台任务提醒' });
  await expect(panel.getByRole('heading', { name: '后台任务提醒' })).toBeVisible();
  return panel;
}

async function geometry(page: Page, anchor: Locator) {
  await anchor.evaluate((element) => {
    const header = document.querySelector('.site-header')?.getBoundingClientRect().height ?? 104;
    window.scrollTo({
      top: window.scrollY + element.getBoundingClientRect().top - header - 14,
      behavior: 'instant',
    });
  });
  const result = await anchor.evaluate((element) => {
    const width = document.documentElement.clientWidth;
    const bad = [...element.querySelectorAll('button, summary, dt, dd, code, p')].filter((item) => {
      const node = item as HTMLElement;
      if (!node.getClientRects().length) return false;
      const box = node.getBoundingClientRect();
      return (
        box.left < -1 ||
        box.right > width + 1 ||
        (node.clientWidth > 0 && node.scrollWidth > node.clientWidth + 1)
      );
    });
    return { width, bad: bad.length, overflow: document.documentElement.scrollWidth > width + 1 };
  });
  expect(result.bad).toBe(0);
  expect(result.overflow).toBe(false);
  return result.width;
}

async function screenshot(page: Page, anchor: Locator, info: TestInfo, name: string) {
  const width = await geometry(page, anchor);
  const bytes = await page.screenshot({ path: info.outputPath(name), animations: 'disabled' });
  return { path: name, sha256: hash(bytes), client_width: width };
}

async function evidence(
  info: TestInfo,
  page: Page,
  state: Awaited<ReturnType<typeof fixture>>,
  started: string,
  screenshots: unknown[],
) {
  expect(state.rejected).toEqual([]);
  expect(state.errors).toEqual([]);
  const value = {
    contract: 'incident-history-loading-browser/v1',
    scope: 'fixture',
    project: info.project.name,
    started_at: started,
    finished_at: new Date().toISOString(),
    browser_version: page.context().browser()!.version(),
    history_chunk: state.chunk,
    history_chunk_sha256: state.chunkHash,
    assets: state.assets,
    api_requests: state.calls,
    navigations: state.navigations(),
    document_requests: state.documents,
    document_nonces: state.documentNonces,
    frame_events_including_same_document: state.frameEvents(),
    screenshots,
    limits:
      'Real built assets; synthetic API fixtures, no API/DB/Worker or same-URL module recovery claim',
  };
  await writeFile(info.outputPath('loading-proof.json'), JSON.stringify(value, null, 2) + '\n', {
    flag: 'wx',
  });
}

test('cold market and bell defer history; first expansion loads the real production chunk', async ({
  page,
}, info) => {
  const started = new Date().toISOString(),
    state = await fixture(page);
  state.behavior.delay = true;
  try {
    await page.goto('/?page=market', { waitUntil: 'networkidle' });
    const documentNonce = await page.evaluate(() =>
      Reflect.get(window, '__laicaiHistoryLoadingDocument'),
    );
    expect(documentNonce).toMatch(/^[0-9a-f-]{36}$/);
    state.documentNonces.push(documentNonce);
    expect(state.chunks()).toHaveLength(0);
    expect(state.historyReads()).toHaveLength(0);
    const panel = await openBell(page);
    expect(state.chunks()).toHaveLength(0);
    expect(state.historyReads()).toHaveLength(0);
    await panel.getByRole('button', { name: '异常记录与知悉', exact: true }).click();
    await expect.poll(() => state.chunks().length).toBe(1);
    const history = panel.getByRole('region', { name: '异常记录与知悉' });
    await expect(history.getByRole('status')).toContainText(/载入|加载/);
    expect(state.historyReads()).toHaveLength(0);
    const loading = await screenshot(page, history, info, 'loading.png');
    state.release();
    const record = history.locator('.incident-record').first();
    await expect(record).toBeVisible();
    expect(state.historyReads()).toHaveLength(1);
    expect(state.chunks()).toHaveLength(1);
    expect(state.chunks()[0].status).toBe(200);
    await expect(record.getByLabel('当时来源转换')).toContainText('来源事件');
    await record.locator(':scope > details > summary').click();
    await expect(
      record.getByText(state.outer.snapshot.task_transition!.source_fingerprint, { exact: true }),
    ).toBeVisible();
    await record.getByRole('button', { name: '查看此记录的变化历史' }).click();
    await expect(
      record.getByRole('list', { name: '此记录已保留的事件' }).locator('li'),
    ).toHaveCount(6);
    const loaded = await screenshot(page, record, info, 'inline-history.png');
    expect(state.navigations()).toBe(1);
    expect(await page.evaluate(() => Reflect.get(window, '__laicaiHistoryLoadingDocument'))).toBe(
      documentNonce,
    );
    await evidence(info, page, state, started, [loading, loaded]);
  } finally {
    state.release();
  }
});

test('real module 404 stays local; explicit page reload recovers after the asset returns', async ({
  page,
}, info) => {
  const started = new Date().toISOString(),
    state = await fixture(page);
  state.behavior.block = true;
  await page.goto('/?page=market', { waitUntil: 'networkidle' });
  const documentNonce = await page.evaluate(() =>
    Reflect.get(window, '__laicaiHistoryLoadingDocument'),
  );
  expect(documentNonce).toMatch(/^[0-9a-f-]{36}$/);
  state.documentNonces.push(documentNonce);
  let panel = await openBell(page);
  expect(state.chunks()).toHaveLength(0);
  await panel.getByRole('button', { name: '异常记录与知悉', exact: true }).click();
  let history = panel.getByRole('region', { name: '异常记录与知悉' });
  const error = history.getByRole('alert');
  await expect(error).toContainText(/组件|模块/);
  await expect(error).toContainText(/保存/);
  const reload = history.getByRole('button', { name: '刷新页面重新载入', exact: true });
  await expect(reload).toBeVisible();
  await expect(history.getByRole('button', { name: '重试显示异常历史', exact: true })).toHaveCount(
    0,
  );
  expect(state.historyReads()).toHaveLength(0);
  expect(state.chunks()).toHaveLength(1);
  expect(state.chunks()[0].status).toBe(404);
  await expect(
    page
      .getByRole('link', { name: '市场', exact: true })
      .or(page.getByRole('button', { name: '市场', exact: true })),
  ).toBeVisible();
  await expect(panel).toContainText('本轮已确认');
  // Event-driven DOM operations and a settled animation frame, not a fake retry.
  await page.evaluate(
    () =>
      new Promise<void>((resolve) =>
        requestAnimationFrame(() => requestAnimationFrame(() => resolve())),
      ),
  );
  expect(state.navigations()).toBe(1);
  expect(await page.evaluate(() => Reflect.get(window, '__laicaiHistoryLoadingDocument'))).toBe(
    documentNonce,
  );
  const failed = await screenshot(page, history, info, 'module-error.png');
  state.behavior.block = false;
  // The UI may add an explicit native save-warning confirmation as well as text.
  page.once('dialog', async (dialog) => {
    expect(dialog.type()).toBe('confirm');
    await dialog.accept();
  });
  await Promise.all([page.waitForNavigation({ waitUntil: 'networkidle' }), reload.click()]);
  expect(state.navigations()).toBe(2);
  const reloadedNonce = await page.evaluate(() =>
    Reflect.get(window, '__laicaiHistoryLoadingDocument'),
  );
  expect(reloadedNonce).toMatch(/^[0-9a-f-]{36}$/);
  expect(reloadedNonce).not.toBe(documentNonce);
  state.documentNonces.push(reloadedNonce);
  panel = await openBell(page);
  await panel.getByRole('button', { name: '异常记录与知悉', exact: true }).click();
  history = panel.getByRole('region', { name: '异常记录与知悉' });
  await expect(history.locator('.incident-record').first()).toBeVisible();
  expect(state.historyReads()).toHaveLength(1);
  expect(state.chunks().map((entry) => entry.status)).toEqual([404, 200]);
  const recovered = await screenshot(page, history, info, 'page-reloaded.png');
  await evidence(info, page, state, started, [failed, recovered]);
});
