import { createHash } from 'node:crypto';
import { readFile, readdir, writeFile } from 'node:fs/promises';
import {
  expect,
  test,
  type Locator,
  type Page,
  type Request,
  type TestInfo,
} from '@playwright/test';
import { categoryFixture, TEST_INSTRUMENT } from '../src/market/api.test-support';
import { ALERT_COVERAGE } from '../src/platform/alerts-api';
import { testAttention } from '../src/platform/alerts.test-support';
import { monitorFixture } from '../src/platform/incident-monitor.test-support';
import {
  createStrategyTestService,
  TEMPLATE_FIXTURES,
} from '../src/strategies/strategy.test-support';
import type { StrategyConfig } from '../src/strategies/api';
import { scanFixture } from './scan-fixtures';

test.skip(
  process.env.LAICAI_OWNED_REGRESSION_E2E !== '1',
  'Owned closed-DTO preview opt-in required',
);
const ORIGIN = 'http://127.0.0.1:4184';
const DIST = new URL('../dist/', import.meta.url);
const NAME = '2026上半年 · 受限历史研究';
const hash = (value: Buffer | string) => createHash('sha256').update(value).digest('hex');
type Received = {
  id: number;
  url: string;
  method: string;
  request_body: string | null;
  started_at: string;
  finished_at: string | null;
  status: number | null;
  headers: { name: string; value: string }[];
  planned_status: number | null;
  planned_sha256: string | null;
  capture: 'pending' | 'actual_body' | 'failed';
  bytes: number | null;
  sha256: string | null;
  raw_base64: string | null;
};
function exact(url: URL, values: Record<string, string>) {
  return (
    [...url.searchParams].length === Object.keys(values).length &&
    Object.entries(values).every(
      ([key, value]) =>
        url.searchParams.getAll(key).length === 1 && url.searchParams.get(key) === value,
    )
  );
}
function keys(value: unknown, names: string[]): value is Record<string, unknown> {
  return (
    !!value &&
    typeof value === 'object' &&
    !Array.isArray(value) &&
    Object.keys(value).sort().join('|') === [...names].sort().join('|')
  );
}
async function setup(page: Page) {
  const noInput = JSON.parse(
    await readFile(
      new URL('../src/strategies/dataset-preparation.test-support.json', import.meta.url),
      'utf8',
    ),
  ).no_input as Record<string, unknown>;
  const assets: Record<string, string> = { '/': hash(await readFile(new URL('index.html', DIST))) };
  for (const name of (await readdir(new URL('assets/', DIST))).sort())
    assets[`/assets/${name}`] = hash(await readFile(new URL(`assets/${name}`, DIST)));
  const service = createStrategyTestService();
  const requests: Received[] = [];
  const rejected: string[] = [];
  const errors: string[] = [];
  const pending: Promise<void>[] = [];
  const byRequest = new Map<Request, Received>();
  page.on('pageerror', (error) => errors.push(`pageerror:${error.name}`));
  page.on('request', (request) => {
    const row: Received = {
      id: requests.length + 1,
      url: request.url(),
      method: request.method(),
      request_body: request.postData(),
      started_at: new Date().toISOString(),
      finished_at: null,
      status: null,
      headers: [],
      planned_status: null,
      planned_sha256: null,
      capture: 'pending',
      bytes: null,
      sha256: null,
      raw_base64: null,
    };
    requests.push(row);
    byRequest.set(request, row);
  });
  page.on('requestfailed', (request) => {
    const row = byRequest.get(request);
    if (row) row.capture = 'failed';
    errors.push('request_failed');
  });
  page.on('response', (response) => {
    pending.push(
      (async () => {
        const row = byRequest.get(response.request());
        if (!row) throw new Error('UNBOUND_RESPONSE');
        row.status = response.status();
        row.headers = await response.headersArray();
        const body = await response.body();
        if (row.status !== 200 || !body.length || body.length > 4 * 1024 * 1024)
          throw new Error('UNEXPECTED_BODY');
        row.bytes = body.length;
        row.sha256 = hash(body);
        row.raw_base64 = body.toString('base64');
        row.finished_at = new Date().toISOString();
        row.capture = 'actual_body';
      })().catch(() => {
        errors.push('response_capture_failed');
      }),
    );
  });
  await page.routeWebSocket('**/*', (socket) => {
    rejected.push('websocket');
    socket.close();
  });
  await page.addInitScript(() => {
    sessionStorage.clear();
    localStorage.clear();
    sessionStorage.setItem('laicai.mode', '"real"');
    Reflect.set(window, '__researchStartDocument', crypto.randomUUID());
  });
  await page.route('**/*', async (route) => {
    const request = route.request();
    const url = new URL(request.url());
    const method = request.method();
    const row = byRequest.get(request);
    const reject = async () => {
      rejected.push(`${method}:${url.pathname}${url.search}`);
      await route.abort('blockedbyclient');
    };
    if (url.origin !== ORIGIN || !row) return reject();
    if (!url.pathname.startsWith('/api/')) {
      if (
        method !== 'GET' ||
        !(url.pathname in assets) ||
        (url.pathname === '/' ? !exact(url, { page: 'strategies' }) : !!url.search)
      )
        return reject();
      row.planned_status = 200;
      row.planned_sha256 = assets[url.pathname];
      return route.continue();
    }
    const json = (value: unknown) =>
      new Response(JSON.stringify(value), {
        headers: { 'Content-Type': 'application/json' },
      });
    const draft = service.state.drafts.find((item) => url.pathname.includes('/' + item.id));
    const release = service.state.releases.find((item) => url.pathname.includes('/' + item.id));
    let response: Response | undefined;
    if (method === 'GET') {
      if (url.pathname === '/api/v1/auth/session' && exact(url, {}))
        response = json({
          contract: 'single-user-session/v1',
          mode: 'password',
          state: 'authenticated',
          csrf_token: 'a'.repeat(64),
          expires_in_seconds: 3600,
        });
      else if (url.pathname === '/api/v1/market-categories' && exact(url, {}))
        response = json(categoryFixture([]));
      else if (url.pathname === '/api/v1/instruments' && exact(url, {}))
        response = json({ items: [TEST_INSTRUMENT], catalog_source: 'configured_candidate' });
      else if (url.pathname === '/api/v1/watchlist' && exact(url, {}))
        response = json({ items: [], total: 0 });
      else if (
        url.pathname === '/api/v1/system/alerts' &&
        exact(url, { scope: 'real', status: 'active', limit: '20' })
      )
        response = json({
          scope: 'real',
          checked_at: new Date().toISOString(),
          coverage: [...ALERT_COVERAGE],
          counts: { active: 0, waiting: 0, recovered: 0, closed: 0 },
          attention: testAttention([]),
          filtered_count: 0,
          items: [],
          next_cursor: null,
        });
      else if (url.pathname === '/api/v1/system/scans' && exact(url, { scope: 'real' }))
        response = json(scanFixture('real', new Date().toISOString()));
      else if (url.pathname === '/api/v1/system/incident-monitor' && exact(url, { scope: 'real' }))
        response = json(monitorFixture('real', new Date().toISOString(), 'disabled'));
      else if (
        ['/api/v1/strategies/templates', '/api/v1/strategies/drafts'].includes(url.pathname) &&
        exact(url, {})
      )
        response = await service.fetch(url.href);
      else if (
        url.pathname === '/api/v1/strategies/overview' &&
        exact(url, { scope: 'real', include_archived: 'false', sort: 'published' })
      )
        response = await service.fetch(url.href);
      else if (draft && url.pathname === `/api/v1/strategies/drafts/${draft.id}` && exact(url, {}))
        response = await service.fetch(url.href);
      else if (
        url.pathname === '/api/v1/strategies/releases' &&
        service.state.drafts.some((item) =>
          exact(url, { draft_id: item.id, include_archived: 'true' }),
        )
      )
        response = await service.fetch(url.href);
      else if (
        release &&
        url.pathname === `/api/v1/strategies/releases/${release.id}/runtime` &&
        exact(url, {})
      )
        response = await service.fetch(url.href);
      else if (
        release &&
        url.pathname === `/api/v1/strategies/releases/${release.id}/observations` &&
        exact(url, { limit: '20' })
      )
        response = await service.fetch(url.href);
      else if (
        url.pathname === '/api/v1/backtests/datasets' &&
        exact(url, { instrument_id: TEST_INSTRUMENT.id })
      )
        response = json({ items: [] });
      else if (
        url.pathname === '/api/v1/backtests/runs' &&
        service.state.releases.some((item) => exact(url, { release_id: item.id, limit: '20' }))
      )
        response = json({ items: [] });
      else if (
        url.pathname === '/api/v1/backtests/dataset-preparation' &&
        service.state.releases.some((item) => exact(url, { release_id: item.id }))
      ) {
        const current = service.state.releases.find(
          (item) => item.id === url.searchParams.get('release_id'),
        )!;
        response = json({
          ...noInput,
          release_id: current.id,
          checked_at: new Date().toISOString(),
        });
      }
    } else if (exact(url, {})) {
      const body: unknown = JSON.parse(request.postData() ?? 'null');
      const command = method === 'POST' && url.pathname === '/api/v1/strategies/drafts';
      const save =
        method === 'PATCH' && draft && url.pathname === `/api/v1/strategies/drafts/${draft.id}`;
      const confirm =
        method === 'POST' &&
        draft &&
        ['validate', 'publish'].some(
          (suffix) => url.pathname === `/api/v1/strategies/drafts/${draft.id}/${suffix}`,
        );
      if (
        (command && keys(body, ['config', 'idempotency_key'])) ||
        (save && keys(body, ['config', 'expected_revision', 'idempotency_key'])) ||
        (confirm && keys(body, ['expected_revision', 'idempotency_key']))
      )
        response = await service.fetch(url.href, { method, body: request.postData() });
    }
    if (!response) return reject();
    const bytes = Buffer.from(await response.arrayBuffer());
    row.planned_status = response.status;
    row.planned_sha256 = hash(bytes);
    await route.fulfill({
      status: response.status,
      headers: {
        ...Object.fromEntries(response.headers),
        'Cache-Control': 'no-store',
        'X-Content-Type-Options': 'nosniff',
      },
      body: bytes,
    });
  });
  return { service, assets, requests, rejected, errors, pending };
}
type Network = Awaited<ReturnType<typeof setup>>;
async function settled(network: Network) {
  await expect
    .poll(() => network.requests.every((row) => row.capture === 'actual_body'))
    .toBe(true);
  await Promise.all(network.pending);
  expect(network.errors).toEqual([]);
  expect(network.rejected).toEqual([]);
  for (const row of network.requests) {
    expect(row.status).toBe(row.planned_status);
    expect(row.sha256).toBe(row.planned_sha256);
    expect(Buffer.from(row.raw_base64!, 'base64').length).toBe(row.bytes);
  }
}
async function geometry(locator: Locator) {
  const value = await locator.evaluate((element) => {
    const width = document.documentElement.clientWidth;
    const visible = (item: Element) => item.getClientRects().length > 0;
    const controls = [...element.querySelectorAll('button,select')].filter(visible).map((item) => {
      const r = item.getBoundingClientRect();
      return {
        name: item.getAttribute('aria-label') ?? item.textContent?.trim(),
        left: r.left,
        right: r.right,
        width: r.width,
        height: r.height,
      };
    });
    const text: { left: number; right: number }[] = [];
    const walker = document.createTreeWalker(element, NodeFilter.SHOW_TEXT);
    while (walker.nextNode()) {
      const node = walker.currentNode;
      if (
        !node.textContent?.trim() ||
        !node.parentElement ||
        !visible(node.parentElement) ||
        node.parentElement.closest('select')
      )
        continue;
      const range = document.createRange();
      range.selectNodeContents(node);
      for (const rect of range.getClientRects())
        if (rect.width) text.push({ left: rect.left, right: rect.right });
    }
    return {
      client_width: width,
      scroll_width: document.documentElement.scrollWidth,
      controls,
      text,
    };
  });
  expect(value.scroll_width).toBeLessThanOrEqual(value.client_width);
  expect(value.controls.length).toBeGreaterThan(0);
  for (const control of value.controls) {
    expect(control.height, control.name).toBeGreaterThanOrEqual(44);
    expect(control.width, control.name).toBeGreaterThanOrEqual(44);
    expect(control.left, control.name).toBeGreaterThanOrEqual(-0.5);
    expect(control.right, control.name).toBeLessThanOrEqual(value.client_width + 0.5);
  }
  for (const rect of value.text) {
    expect(rect.left).toBeGreaterThanOrEqual(-0.5);
    expect(rect.right).toBeLessThanOrEqual(value.client_width + 0.5);
  }
  return value;
}
async function screenshot(page: Page, info: TestInfo, name: string) {
  await page.evaluate(() => scrollTo({ top: 0, behavior: 'instant' }));
  const bytes = await page.screenshot({
    path: info.outputPath(name),
    fullPage: true,
    animations: 'disabled',
  });
  return {
    name,
    bytes: bytes.length,
    sha256: hash(bytes),
    width: bytes.readUInt32BE(16),
    height: bytes.readUInt32BE(20),
  };
}

test('显式已审历史起点保留默认与普通草稿发布流程', async ({ page }, info) => {
  const network = await setup(page);
  const startedAt = new Date().toISOString();
  const screenshots: Awaited<ReturnType<typeof screenshot>>[] = [];
  const measurements: Record<string, unknown> = {};
  let completed = false;
  try {
    await page.goto('/?page=strategies');
    const chooser = page.getByRole('region', { name: '从已登记的规则开始' });
    await chooser.getByRole('button', { name: /双均线趋势/ }).click();
    await expect(chooser.getByRole('combobox', { name: '草稿起点' })).toHaveValue('template');
    expect(TEMPLATE_FIXTURES.map((item) => item.default_config.timing.delay_minutes)).toEqual([
      30, 30,
    ]);
    expect(network.service.state.writes).toBe(0);
    await chooser.getByRole('button', { name: '创建草稿' }).click();
    await expect(page.getByLabel('收盘后开始（分钟）')).toHaveValue('30');
    expect(network.service.state.drafts[0].config).toEqual(TEMPLATE_FIXTURES[0].default_config);
    const ordinary = structuredClone(network.service.state.drafts[0]);
    await page
      .getByRole('complementary', { name: '策略列表' })
      .getByRole('button', { name: '新建', exact: true })
      .click();
    await chooser.getByRole('button', { name: /价格动量/ }).click();
    await chooser.getByRole('combobox', { name: '草稿起点' }).selectOption('reviewed-history');
    await expect(chooser.getByText('2026-02-02 — 2026-06-30', { exact: true })).toBeVisible();
    await expect(chooser.getByText(/2026-01-05起预热/)).toBeVisible();
    await expect(chooser.getByText(/不代表本地数据已封存或用途权限已就绪/)).toBeVisible();
    expect(network.service.state.writes).toBe(1);
    measurements.chooser = await geometry(chooser);
    screenshots.push(await screenshot(page, info, 'reviewed-start.png'));
    await chooser.getByRole('button', { name: '创建草稿' }).click();
    await expect(page.getByLabel('收盘后开始（分钟）')).toHaveValue('180');
    const expected: StrategyConfig = {
      ...structuredClone(TEMPLATE_FIXTURES[1].default_config),
      instrument_ids: ['XSHG:510300'],
      timing: { ...TEMPLATE_FIXTURES[1].default_config.timing, delay_minutes: 180 },
    };
    expect(network.service.state.drafts[0].config).toEqual(expected);
    expect(network.service.state.releases).toHaveLength(0);
    await expect(page.getByRole('button', { name: '发布此修订', exact: true })).toBeDisabled();
    await page.getByLabel('策略名称', { exact: true }).fill(NAME);
    await expect(page.getByRole('button', { name: '校验已保存草稿', exact: true })).toBeDisabled();
    await page.getByRole('button', { name: '保存草稿', exact: true }).click();
    await expect(page.getByRole('button', { name: '校验已保存草稿', exact: true })).toBeEnabled();
    await page.getByRole('button', { name: '校验已保存草稿', exact: true }).click();
    await expect(page.getByRole('button', { name: '发布此修订', exact: true })).toBeEnabled();
    expect(network.service.state.releases).toHaveLength(0);
    const rules = page.getByRole('region', { name: '运行规则与发布' });
    measurements.rules = await geometry(rules);
    await rules.getByRole('button', { name: '发布此修订', exact: true }).click();
    const confirmation = rules.locator('.sw-confirm');
    await expect(
      confirmation.getByRole('button', { name: '确认发布版本', exact: true }),
    ).toBeDisabled();
    measurements.confirmation = await geometry(confirmation);
    screenshots.push(await screenshot(page, info, 'explicit-publication.png'));
    await confirmation.getByLabel('我理解发布只冻结研究配置，不启动调度，也不执行交易。').check();
    await confirmation.getByRole('button', { name: '确认发布版本', exact: true }).click();
    await expect(page.getByRole('button', { name: '启用观察调度', exact: true })).toBeVisible();
    expect(network.service.state.releases).toHaveLength(1);
    expect(network.service.state.releases[0].config).toEqual({ ...expected, name: NAME });
    expect(network.service.state.releases[0].instance.desired_state).toBe('disabled');
    expect(network.service.state.drafts.find((item) => item.id === ordinary.id)).toEqual(ordinary);
    expect(network.service.state.writes).toBe(5);
    expect(
      network.service.calls
        .filter((row) => row.method !== 'GET')
        .map((row) => [row.method, row.path]),
    ).toEqual([
      ['POST', '/api/v1/strategies/drafts'],
      ['POST', '/api/v1/strategies/drafts'],
      ['PATCH', expect.stringMatching(/\/drafts\/[^/]+$/)],
      ['POST', expect.stringMatching(/\/drafts\/[^/]+\/validate$/)],
      ['POST', expect.stringMatching(/\/drafts\/[^/]+\/publish$/)],
    ]);
    await settled(network);
    expect(
      network.requests.some(
        (row) => new URL(row.url).pathname === '/' && row.capture === 'actual_body',
      ),
    ).toBe(true);
    expect(
      network.requests.some(
        (row) => new URL(row.url).pathname.endsWith('.js') && row.capture === 'actual_body',
      ),
    ).toBe(true);
    completed = true;
  } finally {
    await Promise.all(network.pending);
    await writeFile(
      info.outputPath('research-start-proof.json'),
      JSON.stringify(
        {
          contract: 'research-start-closed-browser/v1',
          purpose: 'closed synthetic DTOs; no normal API, PostgreSQL or real permission claim',
          project: info.project.name,
          viewport: info.project.use.viewport,
          started_at: startedAt,
          finished_at: new Date().toISOString(),
          completed,
          document_id: await page
            .evaluate(() => Reflect.get(window, '__researchStartDocument'))
            .catch(() => null),
          assets: network.assets,
          requests: network.requests,
          rejected: network.rejected,
          errors: network.errors,
          measurements,
          screenshots,
          state: network.service.state,
          commands: network.service.calls.filter((row) => row.method !== 'GET'),
        },
        null,
        2,
      ),
      { flag: 'wx' },
    );
  }
});
