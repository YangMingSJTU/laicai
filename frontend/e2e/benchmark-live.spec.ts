import { spawn, type ChildProcess } from 'node:child_process';
import { once } from 'node:events';
import { readFile, writeFile } from 'node:fs/promises';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { expect, test, type APIRequestContext, type Page } from '@playwright/test';
import { parseAccount, parseAccounts, type AccountDetail } from '../src/execution/accounts-api';
import {
  parseBenchmark,
  type BenchmarkPair,
  type BenchmarkReport,
} from '../src/execution/benchmark-api';

// No route mocks. Evidence is explicit TEST-only synthetic input; HTTP performs GETs only.
const enabled =
  process.env.LAICAI_BENCHMARK_LIVE_E2E === '1' && process.env.LAICAI_E2E_DATABASE_ISOLATED === '1';
const root = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '../..');
const modes = ['paid', 'pending', 'blocked'] as const;
type Mode = (typeof modes)[number];
type Manifest = {
  data_mode: 'fixture';
  marker: string;
  system_clock: true;
  historical_fixture_clock: true;
  clock_control_exposed: false;
  prepared_at_utc: string;
  instrument_ids: string[];
  repeat_dispatch_unchanged: true;
  workers: { pid: number; system_clock: true; started_at: string; finished_at: string }[];
} & Record<
  | `${Mode}_strategy_account_id`
  | `${Mode}_strategy_name`
  | `${Mode}_benchmark_account_id`
  | `${Mode}_pair_id`,
  string
>;
let manifest: Manifest;
const accounts = {} as Record<Mode, AccountDetail>;
const reports = {} as Record<Mode, BenchmarkReport>;
const children = new Set<ChildProcess>();
type SafeDiagnostic = {
  error_type: string;
  trace: { file: string; function: string; lineno: number }[];
};
function safeDiagnostic(value: unknown): SafeDiagnostic | null {
  if (typeof value !== 'object' || value === null || Array.isArray(value)) return null;
  const item = value as Record<string, unknown>;
  if (
    typeof item.error_type !== 'string' ||
    !/^[A-Za-z_]\w{0,127}$/.test(item.error_type) ||
    !Array.isArray(item.trace)
  )
    return null;
  // Explicitly rebuild only location fields; never retain message/SQL/locals or raw paths.
  const trace: SafeDiagnostic['trace'] = [];
  for (const raw of item.trace.slice(0, 64)) {
    if (typeof raw !== 'object' || raw === null || Array.isArray(raw)) continue;
    const frame = raw as Record<string, unknown>;
    const lineno = frame.lineno ?? frame.line;
    if (
      typeof frame.file === 'string' &&
      /^[A-Za-z0-9_.-]{1,128}$/.test(frame.file) &&
      typeof frame.function === 'string' &&
      /^(?:[A-Za-z_]\w{0,127}|<(?:module|lambda|listcomp|dictcomp|setcomp|genexpr)>)$/.test(
        frame.function,
      ) &&
      typeof lineno === 'number' &&
      Number.isSafeInteger(lineno) &&
      lineno > 0
    )
      trace.push({ file: frame.file, function: frame.function, lineno });
  }
  return { error_type: item.error_type, trace };
}
function isolation() {
  let database: URL;
  try {
    database = new URL(process.env.LAICAI_DATABASE_URL ?? '');
  } catch {
    throw new Error('Missing isolated benchmark database configuration');
  }
  if (
    !['postgresql:', 'postgresql+psycopg:'].includes(database.protocol) ||
    !['127.0.0.1', 'localhost'].includes(database.hostname) ||
    database.pathname !== '/laicai_test_benchmark_accepted_final2_20260921'
  )
    throw new Error('Exact local benchmark acceptance database required');
}
function spawnOwned() {
  const child = spawn(
    path.join(
      root,
      'backend',
      '.venv',
      process.platform === 'win32' ? 'Scripts/python.exe' : 'bin/python',
    ),
    ['backend/tests/benchmark_browser_fixture.py', '--port', '8021'],
    {
      cwd: root,
      env: { ...process.env, PYTHONUNBUFFERED: '1' },
      windowsHide: true,
      stdio: ['ignore', 'pipe', 'pipe'],
    },
  );
  children.add(child);
  // Never surface raw stderr, which can contain connection configuration.
  child.stderr!.on('data', () => undefined);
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
          reject(new Error('Owned benchmark helper did not exit'));
        }, 5000);
      }),
    ]);
  } finally {
    clearTimeout(timer);
  }
}
async function readAccount(request: APIRequestContext, id: string) {
  const response = await request.get(`/api/v1/simulations/accounts/${id}?scope=fixture`);
  expect(response.ok()).toBe(true);
  expect(response.headers()['cache-control']).toBe('no-store');
  return parseAccount(await response.json(), 'fixture', id);
}
async function readBenchmark(request: APIRequestContext, account: AccountDetail) {
  const response = await request.get(
    `/api/v1/simulations/accounts/${account.id}/benchmark?scope=fixture`,
  );
  expect(response.ok()).toBe(true);
  expect(response.headers()['cache-control']).toBe('no-store');
  return parseBenchmark(await response.json(), account, 'fixture');
}
const pair = (mode: Mode) => reports[mode].pair as BenchmarkPair;
const financial = (account: AccountDetail) => ({
  revision: account.revision,
  state_hash: account.state_hash,
  cash: account.cash,
  available_cash: account.available_cash,
  frozen_cash: account.frozen_cash,
  fees: account.fees,
  positions: account.positions,
  orders: account.orders,
  events: account.events,
});
async function openAccount(page: Page, mode: Mode) {
  expect(
    (await page.goto('/?page=simulation&simulation_scope=fixture'))?.ok(),
    'Frozen dist must not be rebuilt during acceptance',
  ).toBe(true);
  await expect(page.getByText('TEST 隔离验收账户 · 合成数据', { exact: true })).toBeVisible();
  const picker = page.getByRole('combobox', { name: '查看账户', exact: true });
  for (const item of modes)
    await expect(
      picker.locator(`option[value="${manifest[`${item}_benchmark_account_id`]}"]`),
    ).toHaveCount(0);
  await expect(picker.locator(`option[value="${accounts[mode].id}"]`)).toHaveCount(1);
  await picker.selectOption(accounts[mode].id);
  const card = page.getByRole('region', { name: '独立基准账户' });
  await expect(card.locator('.ba-linked')).toBeVisible();
  await expect(card.getByRole('button', { name: '刷新独立基准', exact: true })).toBeEnabled();
  await expect(card.getByRole('button', { name: /暂停|停止|归档|恢复|下单|建仓/ })).toHaveCount(0);
  await expect(card.getByRole('link')).toHaveCount(0);
  await expect(card.locator('canvas')).toHaveCount(0);
  await expect(card.getByText(/累计收益|单位净值|超额收益|基准收益/)).toHaveCount(0);
  return card;
}
async function screenshot(page: Page, file: string) {
  await page.evaluate(() => window.scrollTo(0, 0));
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true);
  await page.screenshot({ path: file, fullPage: true, animations: 'disabled' });
}
test.describe('独立基准真实链路（TEST合成数据）', () => {
  test.describe.configure({ mode: 'serial', retries: 0 });
  test.use({ baseURL: 'http://127.0.0.1:8021' });
  test.skip(!enabled, '需要 LAICAI_BENCHMARK_LIVE_E2E=1 与显式测试数据库隔离声明');
  test.beforeAll(async ({ request }, testInfo) => {
    test.setTimeout(120_000);
    isolation();
    const external = process.env.LAICAI_BENCHMARK_E2E_EXTERNAL_MANIFEST;
    let server: ChildProcess | undefined;
    let failed = false;
    let seeded: unknown;
    const diagnostics = new Map<string, SafeDiagnostic>();
    if (external) manifest = JSON.parse(await readFile(external, 'utf8')) as Manifest;
    else {
      server = spawnOwned();
      server.on('error', () => {
        failed = true;
      });
      let output = '';
      server.stdout!.setEncoding('utf8');
      server.stdout!.on('data', (chunk: string) => {
        output = (output + chunk).slice(-131072);
        for (const line of output.split('\n')) {
          try {
            if (line.startsWith('LAICAI_BENCHMARK_SEEDED='))
              seeded = JSON.parse(line.slice('LAICAI_BENCHMARK_SEEDED='.length));
            if (line.startsWith('LAICAI_BENCHMARK_FIXTURE='))
              manifest = JSON.parse(line.slice('LAICAI_BENCHMARK_FIXTURE='.length)) as Manifest;
            if (line.startsWith('LAICAI_BENCHMARK_DIAGNOSTIC=')) {
              const diagnostic = safeDiagnostic(
                JSON.parse(line.slice('LAICAI_BENCHMARK_DIAGNOSTIC='.length)),
              );
              if (diagnostic) diagnostics.set(JSON.stringify(diagnostic), diagnostic);
            }
          } catch {
            /* await full line */
          }
        }
      });
    }
    try {
      await expect
        .poll(
          async () => {
            if (failed || (server && server.exitCode !== null))
              throw new Error(
                'Isolated benchmark helper failed; preserve DB and inspect safe diagnostics, never re-seed',
              );
            if (!manifest) return false;
            return (
              (await request.get('/api/v1/ready', { timeout: 1500 }).catch(() => null))?.ok() ??
              false
            );
          },
          { timeout: 100_000, intervals: [100, 250, 500] },
        )
        .toBe(true);
      const file = testInfo.outputPath('benchmark-manifest.json');
      await writeFile(file, JSON.stringify(manifest, null, 2), 'utf8');
      await testInfo.attach('synthetic-benchmark-manifest', {
        path: file,
        contentType: 'application/json',
      });
      expect(manifest).toMatchObject({
        data_mode: 'fixture',
        marker: 'synthetic:benchmark-browser-acceptance/no-external-data',
        system_clock: true,
        historical_fixture_clock: true,
        clock_control_exposed: false,
        repeat_dispatch_unchanged: true,
      });
      expect(manifest.instrument_ids).toHaveLength(3);
      expect(manifest.instrument_ids.every((id) => id.startsWith('TEST:'))).toBe(true);
      expect(
        new Set(
          modes.flatMap((mode) => [
            manifest[`${mode}_strategy_account_id`],
            manifest[`${mode}_benchmark_account_id`],
          ]),
        ).size,
      ).toBe(6);
      expect(manifest.workers).toHaveLength(2);
      expect(manifest.workers[0].pid).not.toBe(manifest.workers[1].pid);
      for (const worker of manifest.workers) {
        expect(worker.system_clock).toBe(true);
        expect(Date.parse(worker.started_at)).toBeGreaterThanOrEqual(
          Date.parse(manifest.prepared_at_utc),
        );
        expect(Date.parse(worker.finished_at)).toBeGreaterThanOrEqual(
          Date.parse(worker.started_at),
        );
      }
      for (const mode of modes) {
        const account = await readAccount(request, manifest[`${mode}_strategy_account_id`]);
        expect(account.name).toBe(manifest[`${mode}_strategy_name`]);
        expect(account.desired_state).toBe('paused');
        expect(manifest.instrument_ids).toContain(account.instrument_id);
        accounts[mode] = account;
        reports[mode] = await readBenchmark(request, account);
        expect(reports[mode].status).toBe('linked');
        expect(pair(mode).id).toBe(manifest[`${mode}_pair_id`]);
        expect(pair(mode).account.id).toBe(manifest[`${mode}_benchmark_account_id`]);
      }
    } catch (error) {
      const file = testInfo.outputPath('benchmark-startup-context.json');
      await writeFile(
        file,
        JSON.stringify(
          {
            manifest: manifest ?? null,
            seeded: seeded ?? null,
            diagnostics: [...diagnostics.values()],
          },
          null,
          2,
        ),
        'utf8',
      );
      await testInfo.attach('benchmark-startup-context', {
        path: file,
        contentType: 'application/json',
      });
      if (server) await stopOwned(server);
      throw error;
    }
  });
  test.afterAll(async () => {
    const results = await Promise.allSettled([...children].map(stopOwned));
    expect(results.every((result) => result.status === 'fulfilled')).toBe(true);
  });
  test('双独立Worker核算且重复执行不改财务，基准不进入策略账户列表', async ({
    request,
  }, testInfo) => {
    const response = await request.get(
      '/api/v1/simulations/accounts?scope=fixture&include_archived=true&limit=100',
    );
    expect(response.ok()).toBe(true);
    const list = parseAccounts(await response.json(), 'fixture');
    expect(list.has_more).toBe(false);
    for (const mode of modes) {
      expect(list.items.some((item) => item.id === accounts[mode].id)).toBe(true);
      expect(list.items.some((item) => item.id === pair(mode).account.id)).toBe(false);
      expect(pair(mode).account.initial_cash).toBe(accounts[mode].initial_cash);
      expect(pair(mode).account.orders).toHaveLength(1);
      expect(pair(mode).plan).toMatchObject({
        quantity: '500',
        budget: '100000',
        reference_close: '170',
        history_volume: '2000',
      });
      expect(accounts[mode]).toMatchObject({
        cash: '100000',
        available_cash: '100000',
        frozen_cash: '0',
        orders: [],
      });
      const fresh = await readAccount(request, accounts[mode].id);
      expect(financial(fresh)).toEqual(financial(accounts[mode]));
      expect((await readBenchmark(request, fresh)).pair).toEqual(pair(mode));
      expect(
        (
          await request.get(`/api/v1/simulations/accounts/${fresh.id}/benchmark?scope=real`)
        ).status(),
      ).toBe(403);
    }
    expect(pair('paid').account.orders[0].status).toBe('partial_cancelled');
    expect(pair('paid').account.orders[0].filled_quantity).toBe('200');
    expect(pair('paid').account.positions[0]).toMatchObject({ quantity: '400', cost: '20020' });
    expect(pair('paid').account).toMatchObject({
      cash: '80160',
      available_cash: '80160',
      frozen_cash: '0',
      fees: '20',
      corporate: {
        receivables: '0',
        payables: '0',
        net_dividend_paid: '180',
        dividend_tax_paid: '20',
      },
    });
    expect(pair('pending').account.orders[0]).toMatchObject({
      status: 'pending',
      filled_quantity: '0',
      confirmation: { status: 'waiting_evidence' },
    });
    expect(pair('pending').account.cash).toBe('100000');
    expect(pair('pending').account.available_cash).toBe('0');
    expect(pair('pending').account.frozen_cash).toBe(pair('pending').plan.budget);
    expect(pair('pending').account.positions).toEqual([]);
    expect(pair('blocked').account.orders[0]).toMatchObject({
      status: 'accepted',
      filled_quantity: '0',
      confirmation: { status: 'waiting_evidence', reason_code: 'CORPORATE_EVIDENCE_MISSING' },
    });
    expect(pair('blocked').account.cash).toBe('100000');
    expect(pair('blocked').account.available_cash).toBe('0');
    expect(pair('blocked').account.frozen_cash).toBe(pair('blocked').plan.budget);
    const file = testInfo.outputPath('benchmark-http-readback.json');
    await writeFile(
      file,
      JSON.stringify(
        {
          marker: manifest.marker,
          reports,
          strategies: Object.fromEntries(modes.map((mode) => [mode, financial(accounts[mode])])),
        },
        null,
        2,
      ),
      'utf8',
    );
    await testInfo.attach('benchmark-http-readback', {
      path: file,
      contentType: 'application/json',
    });
  });
  for (const viewport of [
    { width: 1440, height: 900 },
    { width: 1024, height: 768 },
    { width: 390, height: 844 },
  ]) {
    test(`独立基准已付与待确认 ${viewport.width} 真实截图`, async ({ page }, testInfo) => {
      const errors: string[] = [];
      page.on('pageerror', (error) => errors.push(error.name));
      page.on('console', (message) => {
        if (message.type() === 'error' && /same key|Each child|React/.test(message.text()))
          errors.push('React console error');
      });
      await page.setViewportSize(viewport);
      const paid = await openAccount(page, 'paid');
      await expect(paid.getByText('80,160.00', { exact: true })).toBeVisible();
      await expect(paid.getByText('400', { exact: true })).toBeVisible();
      await paid.getByText('展开基准订单与固定建仓计划', { exact: true }).click();
      await paid.getByText('展开基准成本与公司行动', { exact: true }).click();
      await expect(paid.getByText('180.00', { exact: true })).toBeVisible();
      await expect(paid.getByText(/不等待策略看多信号/)).toBeVisible();
      await screenshot(page, testInfo.outputPath(`benchmark-paid-${viewport.width}.png`));
      const pending = await openAccount(page, 'pending');
      await expect(
        pending.getByText('待证据确认 · 冻结保留', { exact: true }).first(),
      ).toBeVisible();
      await pending.getByText('展开基准订单与固定建仓计划', { exact: true }).click();
      await expect(pending.getByText('等待原执行证据', { exact: true })).toBeVisible();
      await expect(pending.getByText(/不据此推断 Worker 当前在线/)).toBeVisible();
      await screenshot(page, testInfo.outputPath(`benchmark-pending-${viewport.width}.png`));
      expect(errors).toEqual([]);
    });
  }
  test('缺行动依据明确等待且刷新持久，读取不生成订单或资金', async ({ page, request }) => {
    const blocked = await openAccount(page, 'blocked');
    await expect(blocked.getByText(/后台仍在等待原执行证据/)).toBeVisible();
    await blocked.getByText('展开基准订单与固定建仓计划', { exact: true }).click();
    await expect(blocked.getByText('CORPORATE_EVIDENCE_MISSING', { exact: true })).toBeVisible();
    expect((await page.reload())?.ok()).toBe(true);
    await page
      .getByRole('combobox', { name: '查看账户', exact: true })
      .selectOption(accounts.blocked.id);
    const card = page.getByRole('region', { name: '独立基准账户' });
    await expect(card.locator('.ba-linked')).toBeVisible();
    await card.getByRole('button', { name: '刷新独立基准', exact: true }).click();
    await expect(card.getByText(/后台仍在等待原执行证据/)).toBeVisible();
    for (const mode of modes) {
      const fresh = await readAccount(request, accounts[mode].id);
      expect(financial(fresh)).toEqual(financial(accounts[mode]));
      expect((await readBenchmark(request, fresh)).pair).toEqual(pair(mode));
    }
  });
});
