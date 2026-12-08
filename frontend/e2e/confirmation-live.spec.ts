import { spawn, type ChildProcess } from 'node:child_process';
import { once } from 'node:events';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { expect, test, type APIRequestContext, type Page } from '@playwright/test';
import { parseAccount, type AccountDetail } from '../src/execution/accounts-api';

// Real HTTP/PostgreSQL/independent worker. No routes or mocked browser responses.
const enabled =
  process.env.LAICAI_CONFIRMATION_LIVE_E2E === '1' &&
  process.env.LAICAI_E2E_DATABASE_ISOLATED === '1';
const development = process.env.LAICAI_CONFIRMATION_E2E_DEVELOPMENT === '1';
const root = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '../..');
const python = path.join(
  root,
  'backend',
  '.venv',
  process.platform === 'win32' ? 'Scripts/python.exe' : 'bin/python',
);
const children = new Set<ChildProcess>();
type Manifest = {
  data_mode: 'fixture';
  historical_fixture_clock: true;
  fixture_clock_note: string;
  fixture_created_at_utc: string;
  prepared_at_utc: string;
  partial_account_id: string;
  pending_account_id: string;
  control_account_id: string;
  partial_order_id: string;
  pending_order_id: string;
  instrument_ids: string[];
  expected: {
    partial_cash: string;
    partial_frozen: string;
    partial_available: string;
    partial_fees: string;
    filled_quantity: string;
    cancelled_quantity: string;
    pending_cash: string;
    pending_frozen: string;
    pending_available: string;
  };
};
let manifest: Manifest;
let partial: AccountDetail;
let pending: AccountDetail;

function spawnOwned(args: string[]) {
  const child = spawn(python, args, {
    cwd: root,
    env: { ...process.env, PYTHONUNBUFFERED: '1' },
    windowsHide: true,
    stdio: ['ignore', 'pipe', 'pipe'],
  });
  children.add(child);
  child.stderr!.on('data', () => undefined); // Private driver logs can contain URLs; never attach them.
  return child;
}
async function stopOwned(child: ChildProcess) {
  if (!child.pid || child.exitCode !== null || child.signalCode !== null) return;
  const exited = once(child, 'exit');
  let timer: ReturnType<typeof setTimeout> | undefined;
  try {
    child.kill();
    await Promise.race([
      exited,
      new Promise<never>((_, reject) => {
        timer = setTimeout(() => {
          child.kill('SIGKILL');
          reject(new Error('Owned confirmation acceptance process did not exit'));
        }, 5000);
      }),
    ]);
  } finally {
    clearTimeout(timer);
  }
}
async function workerOnce() {
  const child = spawnOwned(['-m', 'laicai.worker', '--once']);
  child.stdout!.on('data', () => undefined);
  let failed = false;
  child.on('error', () => {
    failed = true;
  });
  await expect
    .poll(
      () => {
        if (failed || (child.exitCode !== null && child.exitCode !== 0))
          throw new Error('Isolated confirmation worker failed');
        return child.exitCode;
      },
      { timeout: 40_000, intervals: [100, 250, 500] },
    )
    .toBe(0);
}
async function read(request: APIRequestContext, id: string) {
  const response = await request.get(`/api/v1/simulations/accounts/${id}?scope=fixture`);
  expect(response.ok()).toBe(true);
  expect(response.headers()['cache-control']).toBe('no-store');
  return parseAccount(await response.json(), 'fixture', id);
}
async function openAccount(page: Page, id: string, archived = false) {
  await page.goto('/?page=simulation&simulation_scope=fixture');
  await expect(page.getByText('TEST 隔离验收账户 · 合成数据', { exact: true })).toBeVisible();
  if (archived) await page.getByRole('checkbox', { name: '显示已归档', exact: true }).check();
  const selector = page.getByRole('combobox', { name: '查看账户', exact: true });
  // A fresh isolated suite is required when older future-clock cases fill the 50-row list.
  await expect(
    selector.locator(`option[value="${id}"]`),
    'TEST account must be in the bounded visible list; run this suite before future-clock bulk tests',
  ).toHaveCount(1);
  await selector.selectOption(id);
  await expect(page.locator('.sa-summary')).toBeVisible();
  await expect(page.locator('.sa-summary')).toContainText(
    manifest.instrument_ids.find(
      (identity) =>
        identity ===
        (id === manifest.partial_account_id ? partial.instrument_id : pending.instrument_id),
    )!,
  );
  return page.locator('.sa-account');
}
async function confirm(page: Page, label: string) {
  await page.getByRole('button', { name: label, exact: true }).click();
  const group = page.getByRole('group', { name: '确认账户操作', exact: true });
  await expect(group).toBeVisible();
  await group.getByRole('button', { name: '确认操作', exact: true }).click();
  await expect(group).toHaveCount(0);
  await expect(page.getByText('操作已保存，账户与订单已同步更新。', { exact: true })).toBeVisible();
}

test.describe('真实API与独立Worker的TEST账户确认验收', () => {
  test.describe.configure({ mode: 'serial', retries: 0 });
  test.use({ baseURL: 'http://127.0.0.1:8017' });
  test.skip(!enabled, '需要 LAICAI_CONFIRMATION_LIVE_E2E=1 与显式测试数据库隔离声明');
  test.beforeAll(async ({ request }) => {
    test.setTimeout(60_000);
    if (!process.env.LAICAI_DATABASE_URL)
      throw new Error('Missing isolated database configuration');
    const server = spawnOwned([
      'backend/tests/confirmation_browser_fixture.py',
      '--port',
      '8017',
      ...(development ? ['--development'] : []),
    ]);
    let output = '';
    let failed = false;
    server.on('error', () => {
      failed = true;
    });
    server.stdout!.setEncoding('utf8');
    server.stdout!.on('data', (chunk: string) => {
      output = (output + chunk).slice(-32768);
      const line = output
        .split('\n')
        .find((value) => value.startsWith('LAICAI_CONFIRMATION_FIXTURE='));
      if (line)
        try {
          manifest = JSON.parse(line.slice('LAICAI_CONFIRMATION_FIXTURE='.length)) as Manifest;
        } catch {
          /* incomplete manifest line */
        }
    });
    try {
      await expect
        .poll(
          async () => {
            if (failed || server.exitCode !== null)
              throw new Error(
                'Isolated confirmation API failed startup; verify flags, port, exact database and migrations',
              );
            if (!manifest) return false;
            return (
              (await request.get('/api/v1/ready', { timeout: 1500 }).catch(() => null))?.ok() ??
              false
            );
          },
          { timeout: 45_000, intervals: [100, 250, 500] },
        )
        .toBe(true);
      expect(manifest.data_mode).toBe('fixture');
      expect(manifest.historical_fixture_clock).toBe(true);
      expect(manifest.fixture_clock_note).toContain('TEST');
      expect(manifest.instrument_ids).toHaveLength(2);
      expect(manifest.instrument_ids.every((id) => /^TEST:/.test(id))).toBe(true);
      expect(manifest.control_account_id).toBe(manifest.partial_account_id);
      expect(manifest.expected).toMatchObject({
        partial_cash: '79980',
        partial_frozen: '0',
        partial_available: '79980',
        partial_fees: '20',
        filled_quantity: '200',
        cancelled_quantity: '500',
        pending_cash: '100000',
        pending_frozen: '90000',
        pending_available: '10000',
      });
    } catch (error) {
      await stopOwned(server);
      throw error;
    }
  });
  test.afterAll(async () => {
    const results = await Promise.allSettled([...children].map(stopOwned));
    expect(results.every((result) => result.status === 'fulfilled')).toBe(true);
  });

  test('独立Worker确认部分成交与缺证据保留冻结，重跑不重复记账', async ({
    page,
    request,
  }, testInfo) => {
    test.setTimeout(120_000);
    await testInfo.attach('test-only-historical-clock-manifest', {
      body: JSON.stringify(manifest, null, 2),
      contentType: 'application/json',
    });
    partial = await read(request, manifest.partial_account_id);
    pending = await read(request, manifest.pending_account_id);
    const realList = await request.get('/api/v1/simulations/accounts?scope=real');
    expect(realList.ok()).toBe(true);
    expect(await realList.json()).toMatchObject({
      data_mode: 'real',
      simulation_enabled: false,
      items: [],
    });
    const wrongScope = await request.get(
      `/api/v1/simulations/accounts/${manifest.partial_account_id}?scope=real`,
    );
    expect(wrongScope.status()).toBe(403);
    expect(partial.orders[0].status).toBe('accepted');
    expect(pending.orders[0].status).toBe('accepted');
    expect(partial.frozen_cash).toBe('90000');
    expect(pending.frozen_cash).toBe('90000');
    await page.goto('about:blank'); // No browser-triggered confirmation endpoint exists.
    const started = Date.now();
    await workerOnce();
    partial = await read(request, manifest.partial_account_id);
    pending = await read(request, manifest.pending_account_id);
    expect(partial).toMatchObject({
      cash: '79980',
      available_cash: '79980',
      frozen_cash: '0',
      fees: '20',
    });
    expect(partial.orders[0]).toMatchObject({
      id: manifest.partial_order_id,
      status: 'partial_cancelled',
      filled_quantity: '200',
      cancelled_quantity: '500',
      execution_price: '100',
      commission: '20',
      tax: '0',
      can_cancel: false,
    });
    expect(partial.orders[0].confirmation?.status).toBe('succeeded');
    expect(Date.parse(partial.orders[0].confirmed_at!)).toBeGreaterThanOrEqual(started - 1000);
    expect(pending).toMatchObject({
      cash: '100000',
      available_cash: '10000',
      frozen_cash: '90000',
      fees: '0',
    });
    expect(pending.orders[0]).toMatchObject({
      id: manifest.pending_order_id,
      status: 'pending',
      filled_quantity: '0',
      cancelled_quantity: '0',
      execution_price: null,
      confirmed_at: null,
      can_cancel: false,
    });
    expect(pending.orders[0].confirmation?.status).toBe('waiting_evidence');
    expect(pending.valuation).toBeNull();
    const immutable = {
      partial: partial.events,
      pending: pending.events,
      partialState: partial.state_hash,
      pendingState: pending.state_hash,
    };
    await workerOnce();
    const replayedPartial = await read(request, manifest.partial_account_id);
    const replayedPending = await read(request, manifest.pending_account_id);
    expect(replayedPartial.events).toEqual(immutable.partial);
    expect(replayedPending.events).toEqual(immutable.pending);
    expect(replayedPartial.state_hash).toBe(immutable.partialState);
    expect(replayedPending.state_hash).toBe(immutable.pendingState);
    await openAccount(page, manifest.partial_account_id);
    await expect(page.locator('.sa-summary').getByText('79,980.00')).toHaveCount(2);
    await expect(page.getByText('部分成交 · 余量取消', { exact: true })).toBeVisible();
    await page.getByText(`展开 ${partial.events.length} 条账本事实`, { exact: true }).click();
    await expect(page.locator('.sa-ledger')).toBeVisible();
    await page.getByText('展开输入快照与策略决策依据', { exact: true }).click();
    await expect(page.getByText('实际策略决策时间', { exact: true })).toBeVisible();
  });

  for (const viewport of [
    { width: 1440, height: 900 },
    { width: 1024, height: 768 },
    { width: 390, height: 844 },
  ]) {
    test(`账户/订单同页 ${viewport.width} 真实API截图`, async ({ page }, testInfo) => {
      await page.setViewportSize(viewport);
      await openAccount(page, manifest.partial_account_id);
      await expect(page.getByText('部分成交 · 余量取消', { exact: true })).toBeVisible();
      expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(
        true,
      );
      await page.screenshot({
        path: testInfo.outputPath(`accounts-${viewport.width}.png`),
        fullPage: true,
        animations: 'disabled',
      });
      await openAccount(page, manifest.pending_account_id);
      await expect(page.locator('.sa-summary').getByText(/笔订单待证据确认/)).toBeVisible();
      await expect(
        page.locator('.sa-summary').getByText('90,000.00', { exact: true }),
      ).toBeVisible();
      expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(
        true,
      );
      await page.screenshot({
        path: testInfo.outputPath(`accounts-pending-${viewport.width}.png`),
        fullPage: true,
        animations: 'disabled',
      });
    });
  }

  test('暂停停止与归档刷新持久，持仓和锁定待确认订单不清空', async ({ page, request }) => {
    await openAccount(page, manifest.control_account_id);
    await confirm(page, '暂停账户');
    let current = await read(request, manifest.control_account_id);
    expect(current.desired_state).toBe('paused');
    expect(current.positions).toEqual(partial.positions);
    expect(current.cash).toBe('79980');
    await page.reload();
    await page
      .getByRole('combobox', { name: '查看账户', exact: true })
      .selectOption(manifest.control_account_id);
    await expect(page.getByText('已暂停', { exact: true })).toBeVisible();
    await page.getByRole('button', { name: '检查恢复条件', exact: true }).click();
    await expect(page.getByText('暂不能恢复运行', { exact: true })).toBeVisible();
    await expect(page.getByRole('button', { name: '确认恢复运行', exact: true })).toHaveCount(0);
    await confirm(page, '永久停止');
    current = await read(request, manifest.control_account_id);
    expect(current.desired_state).toBe('stopped');
    expect(current.positions).toEqual(partial.positions);
    await confirm(page, '归档账户');
    await openAccount(page, manifest.control_account_id, true);
    await expect(page.getByText('已永久停止 · 已归档', { exact: true })).toBeVisible();
    await confirm(page, '取消归档');
    current = await read(request, manifest.control_account_id);
    expect(current.archived).toBe(false);
    expect(current.desired_state).toBe('stopped');
    expect(current.cash).toBe('79980');
    await openAccount(page, manifest.pending_account_id);
    await confirm(page, '暂停账户');
    const pausedPending = await read(request, manifest.pending_account_id);
    expect(pausedPending.desired_state).toBe('paused');
    expect(pausedPending.orders[0].status).toBe('pending');
    expect(pausedPending.frozen_cash).toBe('90000');
    expect(pausedPending.available_cash).toBe('10000');
    expect(pausedPending.orders[0].can_cancel).toBe(false);
    await page.reload();
    await page
      .getByRole('combobox', { name: '查看账户', exact: true })
      .selectOption(manifest.pending_account_id);
    await expect(page.getByText('已暂停', { exact: true })).toBeVisible();
    await expect(page.locator('.sa-summary').getByText('90,000.00', { exact: true })).toBeVisible();
  });
});
