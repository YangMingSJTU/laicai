import { spawn, type ChildProcess } from 'node:child_process';
import { randomUUID } from 'node:crypto';
import { once } from 'node:events';
import { writeFile } from 'node:fs/promises';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { expect, test, type APIRequestContext, type Page } from '@playwright/test';
import {
  parseAccount,
  parseResumeCheck,
  type AccountDetail,
  type ResumeCheck,
} from '../src/execution/accounts-api';

// Real isolated API/PostgreSQL and independent production worker; no route mocks,
// clock injection, evidence POST, or claim that a future job has already executed.
const enabled =
  process.env.LAICAI_RESUME_LIVE_E2E === '1' && process.env.LAICAI_E2E_DATABASE_ISOLATED === '1';
const development = process.env.LAICAI_RESUME_E2E_DEVELOPMENT === '1';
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
  ready_account_id: string;
  blocked_account_id: string;
  instrument_ids: string[];
  prepared_at_utc: string;
  first_decision_close_at: string;
  system_clock: true;
  historical_fixture_clock: true;
  clock_control_exposed: false;
  fixture_clock_note: string;
  provider_policy: string;
  [key: string]: unknown;
};
let manifest: Manifest;
let initial: AccountDetail;
let blocked: AccountDetail;
let accepted: AccountDetail;
let originalCheck: ResumeCheck;

function spawnOwned(args: string[]) {
  const child = spawn(python, args, {
    cwd: root,
    env: { ...process.env, PYTHONUNBUFFERED: '1' },
    windowsHide: true,
    stdio: ['ignore', 'pipe', 'pipe'],
  });
  children.add(child);
  child.stderr!.on('data', () => undefined); // Do not attach private logs or database URLs.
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
          reject(new Error('Owned resume acceptance process did not exit'));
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
          throw new Error('Isolated resume worker failed');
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
async function check(request: APIRequestContext, account: AccountDetail) {
  const response = await request.get(
    `/api/v1/simulations/accounts/${account.id}/resume-check?scope=fixture`,
  );
  expect(response.ok()).toBe(true);
  expect(response.headers()['cache-control']).toBe('no-store');
  return parseResumeCheck(await response.json(), account, 'fixture');
}
const command = (account: AccountDetail) => ({
  expected_revision: account.revision,
  idempotency_key: randomUUID(),
  confirmed: true,
});
const finances = (account: AccountDetail) => ({
  cash: account.cash,
  available: account.available_cash,
  frozen: account.frozen_cash,
  fees: account.fees,
  positions: account.positions,
  orders: account.orders,
  count: account.order_count,
});
async function openAccount(page: Page, account: AccountDetail) {
  const response = await page.goto('/?page=simulation&simulation_scope=fixture');
  expect(
    response?.ok(),
    'The frozen frontend build must remain available while the isolated API serves it',
  ).toBe(true);
  await expect(page.getByText('TEST 隔离验收账户 · 合成数据', { exact: true })).toBeVisible();
  const selector = page.getByRole('combobox', { name: '查看账户', exact: true });
  await expect(
    selector.locator(`option[value="${account.id}"]`),
    'Fresh isolated accounts must be in the bounded list; do not run bulk future-clock suites first',
  ).toHaveCount(1);
  await selector.selectOption(account.id);
  await expect(page.locator('.sa-summary')).toContainText(account.instrument_id);
}
async function screenshot(page: Page, file: string) {
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true);
  await page.evaluate(() => window.scrollTo(0, 0));
  await page.screenshot({ path: file, fullPage: true, animations: 'disabled' });
}

test.describe('真实API与独立Worker的TEST恢复登记验收', () => {
  test.describe.configure({ mode: 'serial', retries: 0 });
  test.use({ baseURL: 'http://127.0.0.1:8018' });
  test.skip(!enabled, '需要 LAICAI_RESUME_LIVE_E2E=1 与显式测试数据库隔离声明');
  test.beforeAll(async ({ request }) => {
    test.setTimeout(60_000);
    if (!process.env.LAICAI_DATABASE_URL)
      throw new Error('Missing isolated database configuration');
    const server = spawnOwned([
      'backend/tests/resume_browser_fixture.py',
      '--port',
      '8018',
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
      const line = output.split('\n').find((value) => value.startsWith('LAICAI_RESUME_FIXTURE='));
      if (line)
        try {
          manifest = JSON.parse(line.slice('LAICAI_RESUME_FIXTURE='.length)) as Manifest;
        } catch {
          /* await complete manifest */
        }
    });
    try {
      await expect
        .poll(
          async () => {
            if (failed || server.exitCode !== null)
              throw new Error(
                'Isolated resume API failed startup; verify flags, port, exact database and migrations',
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
      expect(manifest.instrument_ids).toHaveLength(2);
      expect(manifest.instrument_ids.every((id) => /^TEST:/.test(id))).toBe(true);
      expect(manifest.ready_account_id).not.toBe(manifest.blocked_account_id);
      expect(manifest.system_clock).toBe(true);
      expect(manifest.historical_fixture_clock).toBe(true);
      expect(manifest.clock_control_exposed).toBe(false);
      expect(manifest.fixture_clock_note).toContain('TEST');
      expect(manifest.provider_policy).toContain('TEST-only');
      expect(Date.parse(manifest.first_decision_close_at)).toBeGreaterThan(
        Date.parse(manifest.prepared_at_utc),
      );
      initial = await read(request, manifest.ready_account_id);
      blocked = await read(request, manifest.blocked_account_id);
      expect(initial.desired_state).toBe('paused');
      expect(blocked.desired_state).toBe('paused');
      expect(initial.decision_schedule).toBeNull();
      expect(initial.orders).toEqual([]);
    } catch (error) {
      await stopOwned(server);
      throw error;
    }
  });
  test.afterAll(async () => {
    const results = await Promise.allSettled([...children].map(stopOwned));
    expect(results.every((result) => result.status === 'fulfilled')).toBe(true);
  });

  test('服务器ready与blocked分离，拒绝真实scope及外部时钟日历证据', async ({
    request,
  }, testInfo) => {
    const manifestPath = testInfo.outputPath('resume-manifest.json');
    await writeFile(manifestPath, JSON.stringify(manifest, null, 2), 'utf8');
    await testInfo.attach('test-only-system-clock-manifest', {
      path: manifestPath,
      contentType: 'application/json',
    });
    originalCheck = await check(request, initial);
    expect(originalCheck.status).toBe('ready');
    expect(originalCheck.first_decision?.closes_at).toBe(manifest.first_decision_close_at);
    expect((await check(request, blocked)).status).toBe('blocked');
    const real = await request.get('/api/v1/simulations/accounts?scope=real');
    expect(await real.json()).toMatchObject({
      data_mode: 'real',
      simulation_enabled: false,
      items: [],
    });
    const base = `/api/v1/simulations/accounts/${initial.id}`;
    for (const suffix of ['', '/resume-check'])
      expect((await request.get(`${base}${suffix}?scope=real`)).status()).toBe(403);
    expect(
      (
        await request.post(`${base}/resume?scope=real`, {
          data: { ...command(initial), check_id: originalCheck.check_id },
        })
      ).status(),
    ).toBe(403);
    for (const field of ['checked_at', 'calendar', 'evidence', 'provider', 'snapshot_id']) {
      expect(
        (
          await request.post(`${base}/resume?scope=fixture`, {
            data: {
              ...command(initial),
              check_id: originalCheck.check_id,
              [field]: 'caller-controlled',
            },
          })
        ).status(),
      ).toBe(422);
    }
    expect(
      (await request.get(`${base}/resume-check?scope=fixture&checked_at=2026-01-01`)).status(),
    ).toBe(422);
    expect(
      (
        await request.post(`${base}/state?scope=fixture`, {
          data: { ...command(initial), state: 'running' },
        })
      ).status(),
    ).toBe(422);
    expect(
      (
        await request.post(`${base}/resume?scope=fixture`, {
          data: { ...command(initial), check_id: '0'.repeat(64) },
        })
      ).status(),
    ).toBe(409);
    const unchanged = await read(request, initial.id);
    expect(unchanged.state_hash).toBe(initial.state_hash);
    expect(unchanged.revision).toBe(initial.revision);
    expect(unchanged.decision_schedule).toBeNull();
  });

  test('同页二次确认持久登记，独立生产Worker在未来窗口前不提前下单', async ({
    page,
    request,
  }, testInfo) => {
    test.setTimeout(90_000);
    await openAccount(page, initial);
    await page.getByRole('button', { name: '检查恢复条件', exact: true }).click();
    await expect(
      page.getByText('本次恢复条件已通过，尚未恢复运行。', { exact: true }),
    ).toBeVisible();
    await expect(page.getByRole('button', { name: '确认恢复运行', exact: true })).toHaveCount(0);
    await page.getByRole('button', { name: '继续恢复', exact: true }).click();
    const group = page.getByRole('group', { name: '确认恢复运行', exact: true });
    await expect(group).toContainText('不立即下单，不改变现金、持仓或旧订单');
    await screenshot(page, testInfo.outputPath('resume-check-1440.png'));
    await group.getByRole('button', { name: '确认恢复运行', exact: true }).click();
    await expect(group).toHaveCount(0);
    await expect(page.getByText('期望运行', { exact: true })).toBeVisible();
    await expect(page.getByText('等待后台检查', { exact: true })).toBeVisible();
    await expect(page.getByText('尚未扫描', { exact: true })).toBeVisible();
    accepted = await read(request, initial.id);
    expect(accepted.desired_state).toBe('running');
    expect(accepted.revision).toBe(initial.revision! + 1);
    expect(finances(accepted)).toEqual(finances(initial));
    expect(accepted.decision_schedule).toMatchObject({
      status: 'waiting',
      decision_close: originalCheck.first_decision!.closes_at,
      window_start: originalCheck.first_decision!.window_start,
      window_end: originalCheck.first_decision!.window_end,
      opens_at: originalCheck.first_decision!.opens_at,
      last_checked_at: null,
      order_id: null,
    });
    expect(Date.parse(accepted.checked_at)).toBeLessThan(
      Date.parse(accepted.decision_schedule!.window_start),
    );
    await page.goto('about:blank');
    await workerOnce();
    const afterWorker = await read(request, initial.id);
    expect(afterWorker.state_hash).toBe(accepted.state_hash);
    expect(afterWorker.events).toEqual(accepted.events);
    expect(finances(afterWorker)).toEqual(finances(accepted));
    expect(afterWorker.decision_schedule?.status).toBe('waiting');
    expect(afterWorker.decision_schedule?.order_id).toBeNull();
    await openAccount(page, accepted);
    expect(
      (await page.reload())?.ok(),
      'Frontend entry reload must succeed; do not rebuild dist during live acceptance',
    ).toBe(true);
    await page.getByRole('combobox', { name: '查看账户', exact: true }).selectOption(accepted.id);
    await expect(page.getByText('等待后台检查', { exact: true })).toBeVisible();
    await expect(
      page.getByText('尚无订单。账户创建不等于已经提交交易。', { exact: true }),
    ).toBeVisible();
    const proofPath = testInfo.outputPath('window-before-worker-proof.json');
    await writeFile(
      proofPath,
      JSON.stringify(
        {
          claim:
            'Worker ran before the future decision window; this is not proof of order submission.',
          checked_at: afterWorker.checked_at,
          decision_schedule: afterWorker.decision_schedule,
          account_id: afterWorker.id,
          revision: afterWorker.revision,
          state_hash: afterWorker.state_hash,
          finances: finances(afterWorker),
        },
        null,
        2,
      ),
      'utf8',
    );
    await testInfo.attach('window-before-worker-proof', {
      path: proofPath,
      contentType: 'application/json',
    });
  });

  for (const viewport of [
    { width: 1440, height: 900 },
    { width: 1024, height: 768 },
    { width: 390, height: 844 },
  ]) {
    test(`同页等待与阻断 ${viewport.width} 真实API截图`, async ({ page }, testInfo) => {
      await page.setViewportSize(viewport);
      await openAccount(page, accepted);
      await expect(page.getByText('等待后台检查', { exact: true })).toBeVisible();
      await screenshot(page, testInfo.outputPath(`resume-waiting-${viewport.width}.png`));
      await openAccount(page, blocked);
      await page.getByRole('button', { name: '检查恢复条件', exact: true }).click();
      await expect(page.getByText('暂不能恢复运行', { exact: true })).toBeVisible();
      await expect(page.getByText('RESUME_EVIDENCE_MISSING', { exact: true })).toBeVisible();
      await expect(page.getByRole('button', { name: '继续恢复', exact: true })).toHaveCount(0);
      await expect(page.getByRole('button', { name: '确认恢复运行', exact: true })).toHaveCount(0);
      await screenshot(page, testInfo.outputPath(`resume-blocked-${viewport.width}.png`));
    });
  }

  test('旧revision不可覆盖恢复结果，永久停止不可恢复', async ({ page, request }) => {
    const base = `/api/v1/simulations/accounts/${initial.id}`;
    const stale = await request.post(`${base}/state?scope=fixture`, {
      data: { ...command(initial), state: 'stopped' },
    });
    expect(stale.status()).toBe(409);
    expect((await read(request, initial.id)).state_hash).toBe(accepted.state_hash);
    await openAccount(page, accepted);
    await page.getByRole('button', { name: '永久停止', exact: true }).click();
    await expect(page.getByText(/停止后不能恢复运行/)).toBeVisible();
    await page.getByRole('button', { name: '确认操作', exact: true }).click();
    await expect(page.getByText('已永久停止', { exact: true })).toBeVisible();
    await expect(
      page.getByText('账户已永久停止，已登记窗口不会产生新订单；锁定订单仍按原流程确认。', {
        exact: true,
      }),
    ).toBeVisible();
    const stopped = await read(request, initial.id);
    expect(stopped.desired_state).toBe('stopped');
    expect(finances(stopped)).toEqual(finances(initial));
    expect(
      (await page.reload())?.ok(),
      'Frontend entry reload must succeed; do not rebuild dist during live acceptance',
    ).toBe(true);
    await page.getByRole('combobox', { name: '查看账户', exact: true }).selectOption(stopped.id);
    await expect(page.getByRole('button', { name: '检查恢复条件', exact: true })).toHaveCount(0);
    expect((await check(request, stopped)).status).toBe('blocked');
    expect(
      (
        await request.post(`${base}/resume?scope=fixture`, {
          data: { ...command(stopped), check_id: originalCheck.check_id },
        })
      ).status(),
    ).toBe(409);
    expect((await read(request, initial.id)).state_hash).toBe(stopped.state_hash);
  });
});
