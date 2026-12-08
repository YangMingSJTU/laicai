import { openAdvancedTools } from './advanced-tools';
import { fulfillDisabledMonitor } from './monitor-fixtures';
import { fileURLToPath } from 'node:url';
import { expect, test, type Page } from '@playwright/test';
import { testAttention } from '../src/platform/alerts.test-support';
import { createTestService, jsonResponse, TEST_INSTRUMENT } from '../src/market/api.test-support';
import { ALERT_COVERAGE, type AlertsPage } from '../src/platform/alerts-api';
import type {
  AcknowledgeCommand,
  AcknowledgeReceipt,
  IncidentPage,
  IncidentRow,
} from '../src/platform/incident-api';
import {
  CHECKED,
  hashId,
  incident,
  page as historyPage,
  receipt,
  task,
} from '../src/platform/incident-api.test-support';
import { captureComparisonViewport } from './comparison-screenshots';
import { scanFixture } from './scan-fixtures';

// Explicit synthetic browser responses, including the sole acknowledgement POST.
// No business request reaches an API, database, financial writer or Worker.
const ORIGIN = 'http://127.0.0.1:5173';
const HISTORY_PATH = '/api/v1/system/incidents';
const ACK_PATH = `${HISTORY_PATH}/${incident().incident_id}/acknowledgements`;
const uuid = /^[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}$/;
const screenshot = (width: number, view: string) =>
  fileURLToPath(
    new URL(`../../docs/assets/timeline-history-${width}-${view}.png`, import.meta.url),
  );
function currentPage(): AlertsPage {
  return {
    scope: 'fixture',
    checked_at: CHECKED,
    coverage: [...ALERT_COVERAGE],
    counts: { active: 1, waiting: 0, recovered: 0, closed: 0 },
    attention: testAttention([task()]),
    filtered_count: 1,
    items: [{ ...task(), message: 'TEST：当前来源仍待核对，知悉不隐藏本条' }],
    next_cursor: null,
  };
}
function initialRows(): IncidentRow[] {
  const rows = Array.from({ length: 5 }, (_, index) => incident(index));
  const windowTask = rows[1].snapshot.task!;
  Object.assign(windowTask, {
    kind: 'decision_window',
    occurred_at: '2026-10-16T07:20:00Z',
    severity: 'error',
    reason_code: 'DECISION_WINDOW_MISSED',
    source_status: 'missed',
    attempt: null,
    message: 'TEST：历史窗口错过仍需核对',
    suggested_action: '仅核对原登记，不补做历史机会。',
    decision_window: {
      account_id: windowTask.object_id,
      window_id: hashId(4001),
      resume_fact_id: hashId(4002),
      release_id: 'b1234567-1234-1234-1234-123456789abc',
      decision_close: '2026-10-16T07:00:00Z',
      window_start: '2026-10-16T07:10:00Z',
      window_end: '2026-10-16T07:25:00Z',
      opens_at: '2026-10-16T08:00:00Z',
      execution_closes_at: '2026-10-16T09:00:00Z',
      last_checked_at: '2026-10-16T07:20:00Z',
      next_check_at: null,
      successor_missing: false,
    },
  });
  rows[1].binding.source_key = 'decision_window';
  rows[1].source_occurred_at = windowTask.occurred_at;
  rows[1].history_terminal = true;
  rows[2].binding = {
    source_scope: 'shared',
    source_type: 'scan',
    source_key: 'backtest',
    source_id: '770b0516531f01f929afba89357fd3c44c3ca6871229a46f03bbd3653789cb62',
    instrument_id: null,
  };
  rows[2].source_occurred_at = '2026-10-16T07:01:00Z';
  rows[2].snapshot = {
    task: null,
    monitor: null,
    scan: {
      record_fingerprint: hashId(7000),
      worker_mode: 'full',
      configuration_match: 'matched',
      cycle_started_at: '2026-10-16T07:00:00Z',
      item: {
        key: 'backtest',
        execution_scope: 'shared',
        state: 'late',
        reason_code: 'SCAN_OVERDUE',
        started_at: '2026-10-16T07:00:00Z',
        last_scan: '2026-10-16T07:01:00Z',
        outcome: 'returned',
      },
    },
  };
  rows[3].binding = {
    source_scope: 'fixture',
    source_type: 'monitor',
    source_key: 'source_snapshot',
    source_id: '8fc29b96e07343bf0b926f8baed2a3a6fdda8ad86c66aa73793443402cf734c4',
    instrument_id: null,
  };
  rows[3].snapshot = {
    task: null,
    scan: null,
    monitor: { reason_code: 'INCIDENT_SOURCE_UNAVAILABLE' },
  };
  rows[3].state = 'unverified';
  rows[3].source_occurred_at = null;
  const waitingTask = rows[4].snapshot.task!;
  Object.assign(waitingTask, {
    kind: 'order_confirmation',
    severity: 'info',
    state: 'waiting',
    reason_code: 'CONFIRMATION_WAITING_EVIDENCE',
    source_status: 'waiting_evidence',
    message: 'TEST：确认依据尚未齐备',
    confirmation: {
      account_id: waitingTask.object_id,
      account_role: 'strategy',
      order_id: hashId(5000),
      due_at: '2026-10-16T06:00:00Z',
      next_attempt_at: '2026-10-16T08:30:00Z',
    },
  });
  rows[4].binding.source_key = 'order_confirmation';
  rows[4].state = 'waiting';
  return rows;
}
async function routes(page: Page) {
  const market = createTestService();
  const allowed = new Set([
    '/api/v1/system/alerts',
    '/api/v1/system/scans',
    HISTORY_PATH,
    '/api/v1/market-categories',
    '/api/v1/instruments',
    '/api/v1/watchlist',
    '/api/v1/research/collection-status',
    '/api/v1/research/runs',
    ...['overview', 'bars', 'profile', 'distributions', 'observations'].map(
      (section) => `/api/v1/instruments/${TEST_INSTRUMENT.id}/${section}`,
    ),
  ]);
  const calls: {
    path: string;
    method: string;
    params: [string, string][];
    command?: AcknowledgeCommand;
  }[] = [];
  const rejected: string[] = [],
    errors: string[] = [];
  const contexts = new Map<
    string,
    { all: IncidentRow[]; checked: string; watermark: number; status: string; offset: number }
  >();
  const acknowledgements = new Map<
    string,
    { command: AcknowledgeCommand; receipt: AcknowledgeReceipt }
  >();
  const behavior = {
    rows: initialRows(),
    generation: 0,
    refusal: null as null | 'html403' | 'empty404' | 'invalid200',
    unknownOnce: false,
    forceConflict: false,
    cursorConflict: false,
  };
  page.on('pageerror', (error) => errors.push(error.message));
  await page.addInitScript(() => sessionStorage.setItem('laicai.mode', '"demo"'));
  await page.route('**/*', async (route) => {
    const request = route.request(),
      url = new URL(request.url()),
      path = decodeURIComponent(url.pathname);
    const api = path === '/api' || path.startsWith('/api/');
    if (await fulfillDisabledMonitor(route, url)) return;
    if (!api && url.origin === ORIGIN && request.method() === 'GET') {
      await route.continue();
      return;
    }
    const isAck =
      url.origin === ORIGIN &&
      request.method() === 'POST' &&
      path === ACK_PATH &&
      url.search === '';
    if (
      (!isAck && (request.method() !== 'GET' || !allowed.has(path))) ||
      url.origin !== ORIGIN ||
      !api
    ) {
      rejected.push(`${request.method()} ${path}`);
      await route.abort('blockedbyclient');
      return;
    }
    const call: (typeof calls)[number] = {
      path,
      method: request.method(),
      params: [...url.searchParams],
    };
    calls.push(call);
    let response: Response;
    if (isAck) {
      expect(request.headers()['content-type']).toBe('application/json');
      expect(request.headers()['origin']).toBe(ORIGIN);
      const command = request.postDataJSON() as AcknowledgeCommand;
      expect(Object.keys(command).sort()).toEqual(['expected_event_id', 'request_id', 'scope']);
      expect(command.scope).toBe('fixture');
      expect(command.request_id).toMatch(uuid);
      expect(command.expected_event_id).toMatch(/^[a-f0-9]{64}$/);
      call.command = command;
      const previous = acknowledgements.get(command.request_id);
      const row = behavior.rows.find((item) => item.incident_id === incident().incident_id)!;
      if (previous) {
        expect(command).toEqual(previous.command);
        response = jsonResponse(previous.receipt);
      } else if (behavior.forceConflict)
        response = jsonResponse(
          { detail: { code: 'INCIDENT_HEAD_CHANGED', message: 'PRIVATE_CONFLICT' } },
          409,
        );
      else {
        expect(command.expected_event_id).toBe(row.event_id);
        expect(row.acknowledgement).toBeNull();
        const result = receipt(row, command.request_id);
        acknowledgements.set(command.request_id, { command, receipt: result });
        const acknowledged: IncidentRow = {
          ...row,
          version: result.version,
          event_id: result.event_id,
          recorded_at: result.acknowledged_at,
          acknowledgement: {
            event_id: result.event_id,
            request_id: result.request_id,
            acknowledged_event_id: result.acknowledged_event_id,
            acknowledged_at: result.acknowledged_at,
          },
        };
        behavior.rows = behavior.rows.map((item) =>
          item.incident_id === row.incident_id ? acknowledged : item,
        );
        behavior.generation++;
        if (behavior.unknownOnce) {
          behavior.unknownOnce = false;
          await route.abort('failed');
          return;
        }
        response = jsonResponse(result);
      }
    } else if (path === '/api/v1/system/alerts') {
      expect([...url.searchParams.keys()]).toEqual(['scope', 'status', 'limit']);
      expect(url.searchParams.get('scope')).toBe('fixture');
      expect(url.searchParams.get('limit')).toBe('20');
      expect(['active', 'all']).toContain(url.searchParams.get('status'));
      response = jsonResponse(currentPage());
    } else if (path === '/api/v1/system/scans') {
      expect([...url.searchParams]).toEqual([['scope', 'fixture']]);
      response = jsonResponse(scanFixture('fixture', CHECKED));
    } else if (path === HISTORY_PATH) {
      expect([...url.searchParams.keys()]).toEqual(
        url.searchParams.has('cursor')
          ? ['scope', 'status', 'limit', 'cursor']
          : ['scope', 'status', 'limit'],
      );
      expect(url.searchParams.get('scope')).toBe('fixture');
      expect(url.searchParams.get('limit')).toBe('20');
      const status = url.searchParams.get('status')!;
      expect(['unacknowledged', 'all']).toContain(status);
      if (behavior.refusal)
        response =
          behavior.refusal === 'invalid200'
            ? jsonResponse({ private: 'PRIVATE_BAD_RESPONSE' })
            : new Response(behavior.refusal === 'html403' ? '<html>PRIVATE_REFUSAL</html>' : '', {
                status: behavior.refusal === 'html403' ? 403 : 404,
              });
      else if (url.searchParams.has('cursor') && behavior.cursorConflict)
        response = jsonResponse({ detail: { code: 'INCIDENTS_CONTEXT_CHANGED' } }, 409);
      else {
        const cursor = url.searchParams.get('cursor');
        const context = cursor
          ? contexts.get(cursor)!
          : {
              all: structuredClone(behavior.rows),
              checked:
                behavior.generation === 0
                  ? CHECKED
                  : `2026-10-16T08:${String(behavior.generation + 1).padStart(2, '0')}:00Z`,
              watermark: 100 + behavior.generation,
              status,
              offset: 0,
            };
        expect(context).toBeDefined();
        expect(context.status).toBe(status);
        context.all.sort(
          (a, b) =>
            Date.parse(b.first_detected_at) - Date.parse(a.first_detected_at) ||
            b.incident_id.localeCompare(a.incident_id),
        );
        const filtered =
          status === 'all'
            ? context.all
            : context.all.filter((row) => row.acknowledgement === null);
        const value: IncidentPage = historyPage(context.all, {
          checked_at: context.checked,
          watermark: context.watermark,
          filtered_count: filtered.length,
          items: filtered.slice(context.offset, context.offset + 20),
        });
        if (context.offset + 20 < filtered.length) {
          value.next_cursor = Buffer.from(
            `incident:fixture:${status}:${context.watermark}:${context.offset + 20}`,
          ).toString('base64url');
          contexts.set(value.next_cursor, { ...context, offset: context.offset + 20 });
        }
        response = jsonResponse(value);
      }
    } else {
      response = await market.fetch(request.url(), { method: 'GET' });
      expect(response.status).toBe(200);
    }
    await route.fulfill({
      status: response.status,
      headers: Object.fromEntries(response.headers),
      body: Buffer.from(await response.arrayBuffer()),
    });
  });
  return { calls, rejected, errors, behavior };
}
function clean(network: Awaited<ReturnType<typeof routes>>) {
  expect(network.rejected).toEqual([]);
  expect(network.errors).toEqual([]);
  expect(
    network.calls.every(
      (call) => call.method === 'GET' || (call.method === 'POST' && call.path === ACK_PATH),
    ),
  ).toBe(true);
  expect(
    network.calls
      .filter((call) => call.path.startsWith('/api/v1/system/') && call.method === 'GET')
      .every((call) => new URLSearchParams(call.params).get('scope') === 'fixture'),
  ).toBe(true);
  expect(network.calls.some((call) => /\/simulations\/|\/strategies\//.test(call.path))).toBe(
    false,
  );
}
async function open(page: Page, network: Awaited<ReturnType<typeof routes>>) {
  const trigger = page.getByRole('button', { name: '运行提醒 1 · 测试范围', exact: true });
  await trigger.click();
  const panel = page.getByRole('region', { name: '后台任务提醒', exact: true });
  await expect(panel.locator('.sys-alert-record')).toHaveCount(1);
  expect(network.calls.filter((call) => call.path === HISTORY_PATH)).toHaveLength(0);
  const history = panel.getByRole('region', { name: '异常记录与知悉', exact: true });
  await expect(
    history.getByRole('button', { name: '异常记录与知悉', exact: true }),
  ).toHaveAttribute('aria-expanded', 'false');
  await history.getByRole('button', { name: '异常记录与知悉', exact: true }).click();
  await expect(history.locator('.incident-record')).toHaveCount(
    Math.min(20, network.behavior.rows.length),
  );
  return { panel, history, trigger };
}
for (const viewport of [
  { width: 1440, height: 900 },
  { width: 1024, height: 768 },
  { width: 390, height: 844 },
]) {
  test(`mock incident history: same-page snapshot and acknowledgement does not hide current problem ${viewport.width}`, async ({
    page,
  }) => {
    await page.setViewportSize(viewport);
    const network = await routes(page);
    await page.goto('/?page=market');
    const { panel, history, trigger } = await open(page, network),
      original = page.url();
    await expect(history.locator('.incident-counts dd')).toHaveText(['5', '5', '0']);
    await expect(history).toContainText('不是完整历史');
    await expect(history).toContainText('不隐藏当前故障、不减少上方提醒数量');
    await expect(history).toContainText('本次未再报告，未证明恢复');
    await expect(history).toContainText('历史终态，不可补做');
    await expect(history).toContainText('同库共享扫描');
    await captureComparisonViewport(
      page,
      history.locator('.incident-toggle'),
      screenshot(viewport.width, 'summary'),
    );
    const row = history.locator('.incident-record').first();
    await row.locator('summary').click();
    await expect(row.getByText(incident().event_id, { exact: true })).toBeVisible();
    await expect(row).toContainText('SOURCE_TEMPORARILY_UNAVAILABLE');
    await expect(row.locator('details')).toHaveAttribute('open', '');
    await captureComparisonViewport(page, row.locator('h4'), screenshot(viewport.width, 'details'));
    const currentReads = network.calls.filter(
      (call) => call.path === '/api/v1/system/alerts',
    ).length;
    await row.getByRole('button', { name: '确认已知悉', exact: true }).click();
    await expect(history.locator('.incident-counts dd')).toHaveText(['5', '4', '1']);
    await expect(history.locator('.incident-record')).toHaveCount(4);
    await expect(trigger).toHaveText(/1/);
    await expect(trigger).toHaveAttribute('data-attention', 'true');
    await expect(panel.locator('.sys-alert-record')).toHaveCount(1);
    await expect(panel).toContainText('TEST：当前来源仍待核对，知悉不隐藏本条');
    expect(network.calls.filter((call) => call.path === '/api/v1/system/alerts')).toHaveLength(
      currentReads,
    );
    await history.getByRole('button', { name: '全部异常记录', exact: true }).click();
    await expect(history.locator('.incident-record')).toHaveCount(5);
    const acknowledged = history.locator('.incident-record').first();
    await expect(acknowledged).toContainText('已知悉此版本');
    await expect(acknowledged).toContainText('当时需处理');
    await acknowledged.locator('summary').click();
    await expect(acknowledged.getByText(incident().event_id, { exact: true })).toBeVisible();
    await expect(acknowledged).toContainText('已知悉；不表示问题恢复');
    expect(page.url()).toBe(original);
    expect(await page.evaluate(() => sessionStorage.getItem('laicai.mode'))).toBe('"demo"');
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(
      true,
    );
    const navigation = page.getByRole('navigation', { name: '主导航' });
    await expect(navigation.getByRole('button')).toHaveText(['市场', '策略', '模拟盘']);
    await openAdvancedTools(page);
    await navigation.getByRole('button', { name: '策略', exact: true }).click();
    await expect.poll(() => new URL(page.url()).searchParams.get('page')).toBe('strategies');
    await openAdvancedTools(page);
    await navigation.getByRole('button', { name: '模拟盘', exact: true }).click();
    await expect.poll(() => new URL(page.url()).searchParams.get('page')).toBe('simulation');
    expect(network.calls.filter((call) => call.method === 'POST')).toHaveLength(1);
    clean(network);
  });
}
test('mock incident history: an unknown committed response retries exactly the same UUID and event', async ({
  page,
}) => {
  const network = await routes(page);
  network.behavior.unknownOnce = true;
  await page.goto('/?page=market');
  const { history, trigger } = await open(page, network);
  const row = history.locator('.incident-record').first();
  await row.getByRole('button', { name: '确认已知悉', exact: true }).click();
  await expect(row.getByRole('alert')).toContainText('提交结果尚未确认');
  await expect(history.locator('.incident-counts dd')).toHaveText(['5', '5', '0']);
  await row.getByRole('button', { name: '重试同一次知悉', exact: true }).click();
  await expect(history.locator('.incident-counts dd')).toHaveText(['5', '4', '1']);
  const posts = network.calls.filter((call) => call.method === 'POST');
  expect(posts).toHaveLength(2);
  expect(posts[1].command).toEqual(posts[0].command);
  await expect(trigger).toHaveAttribute('aria-label', '运行提醒 1 · 测试范围');
  clean(network);
});
test('mock incident history: version conflict never automatically acknowledges a replacement source', async ({
  page,
}) => {
  const network = await routes(page);
  network.behavior.forceConflict = true;
  await page.goto('/?page=market');
  const { history } = await open(page, network);
  const row = history.locator('.incident-record').first();
  await row.getByRole('button', { name: '确认已知悉', exact: true }).click();
  await expect(row.getByRole('alert')).toContainText('未自动知悉新版本');
  await expect(row.getByRole('button', { name: '确认已知悉', exact: true })).toBeDisabled();
  network.behavior.forceConflict = false;
  network.behavior.generation++;
  Object.assign(network.behavior.rows[0], {
    version: 2,
    event_id: hashId(9000),
    detected_at: '2026-10-16T07:50:00Z',
    recorded_at: '2026-10-16T07:50:00Z',
  });
  await history.getByRole('button', { name: '刷新异常记录', exact: true }).click();
  await expect(
    history
      .locator('.incident-record')
      .first()
      .getByRole('button', { name: '确认已知悉', exact: true }),
  ).toBeEnabled();
  expect(network.calls.filter((call) => call.method === 'POST')).toHaveLength(1);
  await history
    .locator('.incident-record')
    .first()
    .getByRole('button', { name: '确认已知悉', exact: true })
    .click();
  await expect(history.locator('.incident-counts dd')).toHaveText(['5', '4', '1']);
  const posts = network.calls.filter((call) => call.method === 'POST');
  expect(posts).toHaveLength(2);
  expect(posts[0].command!.expected_event_id).toBe(incident().event_id);
  expect(posts[1].command!.expected_event_id).toBe(hashId(9000));
  expect(posts[1].command!.request_id).not.toBe(posts[0].command!.request_id);
  clean(network);
});
for (const refusal of ['html403', 'empty404', 'invalid200'] as const) {
  test(`mock incident history: ${refusal} removes retained private subjects without hiding current tasks`, async ({
    page,
  }) => {
    const network = await routes(page);
    await page.goto('/?page=market');
    const { history, panel, trigger } = await open(page, network);
    await history.locator('.incident-record').first().locator('summary').click();
    await expect(history.getByText(incident().event_id, { exact: true })).toBeVisible();
    network.behavior.refusal = refusal;
    await history.getByRole('button', { name: '刷新异常记录', exact: true }).click();
    await expect(history.getByRole('alert')).toContainText(
      refusal === 'invalid200' ? '未通过核验' : refusal === 'html403' ? '不允许' : '不可访问',
    );
    await expect(history.locator('.incident-record')).toHaveCount(0);
    await expect(history.getByText(incident().event_id, { exact: true })).toHaveCount(0);
    await expect(history.getByRole('button', { name: '确认已知悉', exact: true })).toHaveCount(0);
    await expect(history.locator('a')).toHaveCount(0);
    await expect(history).not.toContainText('PRIVATE');
    await expect(panel.locator('.sys-alert-record')).toHaveCount(1);
    await expect(trigger).toHaveAttribute('aria-label', '运行提醒 1 · 测试范围');
    clean(network);
  });
}
test('mock incident history: watermark append excludes later records until explicit independent refresh', async ({
  page,
}) => {
  const network = await routes(page);
  network.behavior.rows = Array.from({ length: 21 }, (_, i) => incident(i));
  await page.goto('/?page=market');
  const { history } = await open(page, network);
  await expect(history).toContainText('已显示 20 / 21 条');
  const first = history.locator('.incident-record').first();
  await first.locator('summary').click();
  const newRow = incident(30);
  newRow.first_detected_at = newRow.detected_at = newRow.recorded_at = '2026-10-16T07:40:00Z';
  network.behavior.rows.unshift(newRow);
  network.behavior.generation++;
  const oldTaskRequests = network.calls.filter(
    (call) => call.path === '/api/v1/system/alerts',
  ).length;
  await history.getByRole('button', { name: '再加载 20 条异常记录', exact: true }).click();
  await expect(history).toContainText('已显示 21 / 21 条');
  await expect(history.locator('.incident-toolbar')).toContainText('水位 100');
  await expect(first.locator('details')).toHaveAttribute('open', '');
  await expect(history.getByText(newRow.event_id, { exact: true })).toHaveCount(0);
  await history.getByRole('button', { name: '刷新异常记录', exact: true }).click();
  await expect(history).toContainText('已显示 20 / 22 条');
  await expect(history.locator('.incident-toolbar')).toContainText('水位 101');
  await history.locator('.incident-record').first().locator('summary').click();
  await expect(history.getByText(newRow.event_id, { exact: true })).toBeVisible();
  expect(network.calls.filter((call) => call.path === '/api/v1/system/alerts')).toHaveLength(
    oldTaskRequests,
  );
  clean(network);
});
test('mock incident history: a refused cursor cannot mix new pages and refresh resets its context', async ({
  page,
}) => {
  const network = await routes(page);
  network.behavior.rows = Array.from({ length: 21 }, (_, i) => incident(i));
  await page.goto('/?page=market');
  const { history } = await open(page, network);
  network.behavior.cursorConflict = true;
  await history.getByRole('button', { name: '再加载 20 条异常记录', exact: true }).click();
  await expect(history.getByRole('alert')).toContainText('固定读取上下文已变化');
  await expect(history.locator('.incident-record')).toHaveCount(20);
  await expect(
    history.getByRole('button', { name: '再加载 20 条异常记录', exact: true }),
  ).toBeDisabled();
  network.behavior.cursorConflict = false;
  network.behavior.generation++;
  await history.getByRole('button', { name: '刷新异常记录', exact: true }).click();
  await expect(history.getByRole('alert')).toHaveCount(0);
  await expect(
    history.getByRole('button', { name: '再加载 20 条异常记录', exact: true }),
  ).toBeEnabled();
  await history.getByRole('button', { name: '再加载 20 条异常记录', exact: true }).click();
  await expect(history.locator('.incident-record')).toHaveCount(21);
  clean(network);
});
