import { openAdvancedTools } from './advanced-tools';
/** Built UI with closed DTOs; this is not a normal API, PG or source-permission acceptance. */
import { mkdir, readFile, readdir, writeFile } from 'node:fs/promises';
import path from 'node:path';
import { expect, test, type Locator, type Page, type Request } from '@playwright/test';
import { categoryFixture } from '../src/market/api.test-support';
import { ALERT_COVERAGE } from '../src/platform/alerts-api';
import { testAttention } from '../src/platform/alerts.test-support';
import { monitorFixture } from '../src/platform/incident-monitor.test-support';
import { scanFixture } from './scan-fixtures';
import { creationResponse } from '../src/execution/creation.test-support';
import {
  CAPITAL_INPUT,
  CAPITAL_DISPLAY,
  creationScenario,
  exactQuery,
  type CreationScenario,
} from './simulation-creation-fixtures';
import {
  CREATION_ORIGIN,
  bodyHash,
  verifyCreationBody,
  type CreationResponseEvidence,
} from './simulation-creation-evidence';

test.skip(
  process.env.LAICAI_OWNED_REGRESSION_E2E !== '1',
  'Explicit owned closed-DTO preview opt-in required',
);
const DIST = new URL('../../artifacts/simulation-v8-dist/', import.meta.url);
type Geo = {
  client_width: number;
  scroll_width: number;
  controls: { name: string; left: number; right: number; height: number }[];
  text: { left: number; right: number }[];
};
async function geometry(locator: Locator): Promise<Geo> {
  const geo = await locator.evaluate((root) => {
    const visible = (node: Element) =>
      node.getClientRects().length > 0 && getComputedStyle(node).visibility !== 'hidden';
    const controls = [
      ...root.querySelectorAll(
        'button,select,summary,input:not([type=checkbox]),a.ce-open,label.ce-confirm',
      ),
    ]
      .filter(visible)
      .map((node) => {
        const r = node.getBoundingClientRect();
        return {
          name: node.getAttribute('aria-label') ?? node.textContent?.trim().slice(0, 100) ?? '',
          left: r.left,
          right: r.right,
          height: r.height,
        };
      });
    const text: { left: number; right: number }[] = [];
    const walker = document.createTreeWalker(root, NodeFilter.SHOW_TEXT);
    while (walker.nextNode()) {
      const node = walker.currentNode,
        parent = node.parentElement;
      if (!node.textContent?.trim() || !parent || !visible(parent) || parent.closest('select'))
        continue;
      const range = document.createRange();
      range.selectNodeContents(node);
      for (const rect of range.getClientRects())
        if (rect.width && rect.height) text.push({ left: rect.left, right: rect.right });
    }
    return {
      client_width: document.documentElement.clientWidth,
      scroll_width: document.documentElement.scrollWidth,
      controls,
      text,
    };
  });
  expect(geo.client_width).toBeGreaterThan(0);
  expect(geo.scroll_width).toBeLessThanOrEqual(geo.client_width);
  expect(geo.controls.length).toBeGreaterThan(0);
  for (const control of geo.controls) {
    expect(control.height, control.name).toBeGreaterThanOrEqual(44);
    expect(control.left).toBeGreaterThanOrEqual(-1);
    expect(control.right).toBeLessThanOrEqual(geo.client_width + 1);
  }
  for (const rect of geo.text) {
    expect(rect.left).toBeGreaterThanOrEqual(-1);
    expect(rect.right).toBeLessThanOrEqual(geo.client_width + 1);
  }
  return geo;
}
async function configure(page: Page, fixture: ReturnType<typeof creationScenario>) {
  const form = page.getByRole('region', { name: '新建模拟实验' });
  await form.getByRole('button', { name: '配置新实验', exact: true }).click();
  await expect(
    form.getByRole('option', { name: fixture.draft.config.name, exact: true }),
  ).toHaveCount(1);
  await form
    .getByRole('combobox', { name: '选择策略', exact: true })
    .selectOption(fixture.draft.id);
  await expect(
    form.getByRole('option', { name: new RegExp(`^v${fixture.release.version}`) }),
  ).toHaveCount(1);
  await form
    .getByRole('combobox', { name: '冻结发布版本', exact: true })
    .selectOption(fixture.release.id);
  await form.getByLabel('实验名称', { exact: true }).fill(fixture.request.name);
  await form.getByLabel('初始资金', { exact: true }).fill(CAPITAL_INPUT);
  await expect(form.getByLabel('初始资金', { exact: true })).toHaveValue(CAPITAL_INPUT);
  await form.getByRole('button', { name: '检查创建条件', exact: true }).click();
  await expect(
    form.getByRole('heading', {
      name: fixture.check.status === 'ready' ? '本次条件通过，尚未创建' : '暂不能创建实验',
      exact: true,
    }),
  ).toBeVisible();
  return form;
}

test('closed DTO creation, original unknown command and unstarted independent benchmark', async ({
  page,
}, info) => {
  const output = path.join(process.env.LAICAI_SIMULATION_CREATION_ARTIFACT_DIR!, info.project.name);
  await mkdir(path.join(output, 'bodies'), { recursive: true });
  const started = new Date().toISOString();
  const requests: CreationResponseEvidence[] = [],
    rejected: string[] = [],
    errors: string[] = [];
  const screenshots: { file: string; sha256: string; bytes: number }[] = [],
    geometries: { phase: string; value: Geo }[] = [];
  const byRequest = new Map<Request, CreationResponseEvidence>(),
    pending: Promise<void>[] = [];
  const assets: Record<string, string> = {
    '/': bodyHash(await readFile(new URL('index.html', DIST))),
  };
  for (const file of (await readdir(new URL('assets/', DIST))).sort())
    assets['/assets/' + file] = bodyHash(await readFile(new URL('assets/' + file, DIST)));
  let scenario: CreationScenario = 'created',
    fixture = creationScenario(scenario),
    phase = 'creation';
  let completed = false;
  const observations: Record<string, unknown> = {};
  page.on('pageerror', (error) => errors.push(`pageerror:${error.name}`));
  page.on('request', (request) => {
    const row: CreationResponseEvidence = {
      id: requests.length + 1,
      phase,
      method: request.method(),
      url: request.url(),
      resource_type: request.resourceType(),
      request_body: request.postData(),
      started_at: new Date().toISOString(),
      finished_at: null,
      status: null,
      headers: [],
      planned_status: null,
      planned_sha256: null,
      capture: 'pending',
      body_file: null,
      body_bytes: null,
      body_sha256: null,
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
        const bytes = await response.body();
        row.finished_at = new Date().toISOString();
        row.body_file = `bodies/${row.id}.bin`;
        row.body_bytes = bytes.length;
        row.body_sha256 = bodyHash(bytes);
        row.capture = 'actual_body';
        verifyCreationBody(row, bytes, assets);
        await writeFile(path.join(output, row.body_file), bytes, { flag: 'wx' });
      })().catch(() => {
        errors.push('response_body_not_verified');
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
    Reflect.set(window, '__simulationCreationDocument', crypto.randomUUID());
  });
  await page.route('**/*', async (route) => {
    const request = route.request(),
      url = new URL(request.url()),
      method = request.method(),
      row = byRequest.get(request);
    const reject = async () => {
      rejected.push(`${method}:${url.pathname}${url.search}`);
      await route.abort('blockedbyclient');
    };
    if (url.origin !== CREATION_ORIGIN || url.hash || !row) return reject();
    if (!url.pathname.startsWith('/api/')) {
      const plain = exactQuery(url, {
        page: 'simulation',
        simulation_scope: fixture.request.scope,
      });
      const account = exactQuery(url, {
        page: 'simulation',
        simulation_scope: fixture.request.scope,
        account: fixture.created.id,
        account_release: fixture.release.id,
        account_instrument: fixture.created.instrument_id,
        account_from: 'creation',
      });
      if (
        method !== 'GET' ||
        !(url.pathname in assets) ||
        (url.pathname === '/' ? !plain && !account : !!url.search)
      )
        return reject();
      row.planned_status = 200;
      row.planned_sha256 = assets[url.pathname];
      return route.continue();
    }
    let response = await fixture.handle(url, method, request.postData());
    if (!response && method === 'GET') {
      const now = new Date().toISOString();
      if (url.pathname === '/api/v1/auth/session' && exactQuery(url, {}))
        response = creationResponse({
          contract: 'single-user-session/v1',
          mode: 'password',
          state: 'authenticated',
          csrf_token: 'a'.repeat(64),
          expires_in_seconds: 3600,
        });
      else if (url.pathname === '/api/v1/market-categories' && exactQuery(url, {}))
        response = creationResponse(categoryFixture([]));
      else if (url.pathname === '/api/v1/instruments' && exactQuery(url, {}))
        response = creationResponse({ items: [], catalog_source: 'configured_candidate' });
      else if (url.pathname === '/api/v1/watchlist' && exactQuery(url, {}))
        response = creationResponse({ items: [], total: 0 });
      else
        for (const scope of ['real', 'fixture'] as const) {
          if (
            url.pathname === '/api/v1/system/alerts' &&
            exactQuery(url, { scope, status: 'active', limit: '20' })
          )
            response = creationResponse({
              scope,
              checked_at: now,
              coverage: [...ALERT_COVERAGE],
              counts: { active: 0, waiting: 0, recovered: 0, closed: 0 },
              attention: testAttention([]),
              filtered_count: 0,
              items: [],
              next_cursor: null,
            });
          else if (url.pathname === '/api/v1/system/scans' && exactQuery(url, { scope }))
            response = creationResponse(scanFixture(scope, now));
          else if (url.pathname === '/api/v1/system/incident-monitor' && exactQuery(url, { scope }))
            response = creationResponse(monitorFixture(scope, now, 'disabled'));
        }
    }
    if (!response) return reject();
    const bytes = Buffer.from(await response.arrayBuffer());
    row.planned_status = response.status;
    row.planned_sha256 = bodyHash(bytes);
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
  async function settled() {
    await expect.poll(() => requests.every((row) => row.capture === 'actual_body')).toBe(true);
    await Promise.all(pending);
    expect(errors).toEqual([]);
    expect(rejected).toEqual([]);
  }
  async function capture(name: string, locator: Locator) {
    const value = await geometry(locator);
    geometries.push({ phase: name, value });
    await settled();
    const bytes = await page.screenshot({ fullPage: true });
    const file = `${name}.png`;
    await writeFile(path.join(output, file), bytes, { flag: 'wx' });
    screenshots.push({ file, sha256: bodyHash(bytes), bytes: bytes.length });
  }
  try {
    await page.goto(`${CREATION_ORIGIN}/?page=simulation&simulation_scope=fixture`);
    let form = await configure(page, fixture);
    await form.getByText('完整费用、执行机会与独立基准', { exact: true }).click();
    for (const [label, key] of [
      ['币种', 'currency'],
      ['最小交易单位', 'lot_size'],
      ['价格刻度', 'tick_size'],
      ['单笔申报上限', 'max_order_quantity'],
      ['买入费率', 'buy_fee_rate'],
      ['卖出费率', 'sell_fee_rate'],
      ['最低手续费', 'minimum_fee'],
      ['买入税率', 'buy_tax_rate'],
      ['卖出税率', 'sell_tax_rate'],
      ['滑点（基点）', 'slippage_bps'],
      ['金额精度', 'money_quantum'],
      ['历史量参与上限', 'participation'],
      ['最低现金缓冲', 'cash_buffer'],
      ['开盘前截止（分钟）', 'cutoff_minutes'],
    ] as const) {
      const term = form.getByText(label, { exact: true });
      await expect(term).toBeVisible();
      await expect(term.locator('..').locator('dd')).toHaveText(
        String(fixture.check.execution!.rules[key]),
      );
    }
    await expect(form.getByText(CAPITAL_DISPLAY, { exact: false })).toBeVisible();
    await expect(form.getByRole('button', { name: '确认创建实验', exact: true })).toBeDisabled();
    await capture('check-expanded', form);
    await form.getByRole('checkbox').check();
    await form.getByRole('button', { name: '确认创建实验', exact: true }).click();
    const link = form.getByRole('link', { name: '打开本次实验账户', exact: true });
    await expect(link).toBeVisible();
    const href = await link.getAttribute('href');
    const target = new URL(href!, CREATION_ORIGIN);
    expect(
      exactQuery(target, {
        page: 'simulation',
        simulation_scope: 'fixture',
        account: fixture.created.id,
        account_release: fixture.release.id,
        account_instrument: fixture.created.instrument_id,
        account_from: 'creation',
      }),
    ).toBe(true);
    expect(fixture.commands).toHaveLength(1);
    expect(fixture.commands[0].initial_cash).toBe(CAPITAL_INPUT);
    observations.success = { href, command: fixture.commands[0], result: fixture.created };
    await settled();
    await link.click();
    await expect(page).toHaveURL(target.href);
    await expect(page.getByText('已创建 · 尚未启用', { exact: true })).toBeVisible();
    await expect(page.getByText('独立基准已创建，尚未开始', { exact: true })).toBeVisible();
    await expect(page.getByText(/独立基准尚未开始，暂无可显示的比较收益/)).toBeVisible();
    await expect(page.getByRole('button', { name: '检查启用条件', exact: true })).toBeVisible();
    geometries.push({
      phase: 'explicit-activation',
      value: await geometry(page.locator('.sa-resume')),
    });
    await expect(page.getByRole('button', { name: '暂停账户', exact: true })).toHaveCount(0);
    await expect(page.getByText('0.00%', { exact: true })).toHaveCount(0);
    const summary = page.locator('.sa-summary');
    await expect(summary.getByText(CAPITAL_DISPLAY, { exact: true })).toHaveCount(2);
    await capture('created-account', page.getByRole('region', { name: '新建模拟实验' }));
    observations.account = {
      id: fixture.account.id,
      revision: fixture.account.revision,
      orders: fixture.account.orders.length,
      decision_schedule: fixture.account.decision_schedule,
      pair_plan: fixture.benchmark.pair!.plan,
    };

    await settled();
    scenario = 'unknown';
    fixture = creationScenario(scenario);
    phase = scenario;
    await page.goto(`${CREATION_ORIGIN}/?page=simulation&simulation_scope=fixture`);
    form = await configure(page, fixture);
    await form.getByRole('checkbox').check();
    await form.getByRole('button', { name: '确认创建实验', exact: true }).click();
    await expect(form.getByText('创建结果待确认', { exact: true })).toBeVisible();
    const original = structuredClone(fixture.commands[0]);
    await expect(form.getByLabel('实验名称', { exact: true })).toBeDisabled();
    await openAdvancedTools(page);
    await page
      .getByRole('navigation', { name: '主导航' })
      .getByRole('button', { name: '策略', exact: true })
      .click();
    const dialog = page.getByRole('dialog');
    await expect(
      dialog.getByRole('button', { name: '放弃修改并继续', exact: true }),
    ).toBeDisabled();
    await dialog.getByRole('button', { name: '继续编辑', exact: true }).click();
    await expect(form.getByLabel('实验名称', { exact: true })).toHaveValue(fixture.request.name);
    await form.getByRole('button', { name: '核对本次创建结果', exact: true }).click();
    await expect(form.getByText(/尚未查到已确认结果/)).toBeVisible();
    await expect(form.getByText(original.idempotency_key, { exact: true })).toBeVisible();
    await capture('unknown-original', form);
    await form.getByRole('button', { name: '核对本次创建结果', exact: true }).click();
    await expect(form.getByRole('link', { name: '打开本次实验账户' })).toBeVisible();
    expect(fixture.commands).toEqual([original]);
    expect(fixture.lookupCount()).toBe(2);
    observations.unknown = { command: original, lookups: 2, recreated: false };

    await settled();
    scenario = 'real-blocked';
    fixture = creationScenario(scenario);
    phase = scenario;
    await page.goto(`${CREATION_ORIGIN}/?page=simulation&simulation_scope=real`);
    form = await configure(page, fixture);
    await expect(
      form.getByText(/真实前瞻模拟来源用途尚未获准；展示或历史回测许可不能替代/),
    ).toBeVisible();
    await expect(form.getByRole('button', { name: '确认创建实验', exact: true })).toHaveCount(0);
    expect(fixture.commands).toEqual([]);
    observations.real = {
      status: fixture.check.status,
      reason: 'REAL_SIMULATION_DISABLED',
      writes: 0,
    };
    await capture('real-blocked', form);
    expect(
      requests.filter(
        (row) => new URL(row.url).pathname === '/' && row.resource_type === 'document',
      ),
    ).toHaveLength(4);
    expect(
      requests.filter(
        (row) => new URL(row.url).pathname === '/api/v1/simulations' && row.method === 'POST',
      ),
    ).toHaveLength(2);
    completed = true;
  } finally {
    // An uncollected body is an explicit failed candidate. Do not wait outside
    // the original test deadline or replace it with the planned fixture bytes.
    if (requests.some((row) => row.capture !== 'actual_body'))
      errors.push('body_drain_unconfirmed');
    await writeFile(
      path.join(output, 'proof.json'),
      JSON.stringify(
        {
          contract: 'simulation-creation-closed-browser/v1',
          scope: 'closed_dto_only',
          project: info.project.name,
          viewport: info.project.use.viewport,
          started_at: started,
          finished_at: new Date().toISOString(),
          completed,
          origin: CREATION_ORIGIN,
          assets,
          requests,
          rejected,
          errors,
          screenshots,
          geometries,
          observations,
          limitations: [
            'API responses are closed fixtures, not normal API or PostgreSQL persistence.',
            'Full-page screenshots are not a claim that all content fits in one viewport.',
            '320px client width is not a classic-scrollbar device claim.',
          ],
        },
        null,
        2,
      ),
      { flag: 'wx' },
    );
  }
});
