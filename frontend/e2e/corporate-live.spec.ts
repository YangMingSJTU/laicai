import { spawn, type ChildProcess } from 'node:child_process';
import { once } from 'node:events';
import { readFile, writeFile } from 'node:fs/promises';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { expect, test, type APIRequestContext, type Page } from '@playwright/test';
import { parseAccount, type AccountDetail } from '../src/execution/accounts-api';
import { parseCorporateActions, type CorporateActionsReport } from '../src/execution/corporate-api';

// Real API, isolated PostgreSQL, two independent system-clock dispatch helpers.
// All evidence is explicit synthetic TEST input; no browser route mocks or writes.
const enabled =
  process.env.LAICAI_CORPORATE_LIVE_E2E === '1' && process.env.LAICAI_E2E_DATABASE_ISOLATED === '1';
const root = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '../..');
const modes = ['paid', 'unpaid', 'fractional', 'missing'] as const;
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
  workers: {
    pid: number;
    system_clock: true;
    started_at: string;
    finished_at: string;
    outcomes: Record<string, boolean>;
  }[];
} & Record<`${Mode}_account_id` | `${Mode}_account_name`, string>;
let manifest: Manifest;
const accounts = {} as Record<Mode, AccountDetail>;
const reports = {} as Record<Mode, CorporateActionsReport>;
const children = new Set<ChildProcess>();
function requireIsolation() {
  let configured: URL;
  try {
    configured = new URL(process.env.LAICAI_DATABASE_URL ?? '');
  } catch {
    throw new Error('Missing isolated corporate database configuration');
  }
  if (
    !['postgresql:', 'postgresql+psycopg:'].includes(configured.protocol) ||
    !['127.0.0.1', 'localhost'].includes(configured.hostname) ||
    configured.pathname !== '/laicai_test_actions_accepted_final20260921'
  )
    throw new Error('Exact local corporate acceptance database required');
}
function spawnOwned() {
  const child = spawn(
    path.join(
      root,
      'backend',
      '.venv',
      process.platform === 'win32' ? 'Scripts/python.exe' : 'bin/python',
    ),
    ['backend/tests/corporate_browser_fixture.py', '--port', '8020'],
    {
      cwd: root,
      env: { ...process.env, PYTHONUNBUFFERED: '1' },
      windowsHide: true,
      stdio: ['ignore', 'pipe', 'pipe'],
    },
  );
  children.add(child);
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
          reject(new Error('Owned corporate helper did not exit'));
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
async function readActions(request: APIRequestContext, account: AccountDetail) {
  const response = await request.get(
    `/api/v1/simulations/accounts/${account.id}/corporate-actions?scope=fixture`,
  );
  expect(response.ok()).toBe(true);
  expect(response.headers()['cache-control']).toBe('no-store');
  return parseCorporateActions(await response.json(), account, 'fixture');
}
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
    'Do not rebuild dist during live acceptance',
  ).toBe(true);
  await expect(page.getByText('TEST 隔离验收账户 · 合成数据', { exact: true })).toBeVisible();
  const picker = page.getByRole('combobox', { name: '查看账户', exact: true });
  await expect(picker.locator(`option[value="${accounts[mode].id}"]`)).toHaveCount(1);
  await picker.selectOption(accounts[mode].id);
  await expect(page.locator('.sa-summary')).toContainText(accounts[mode].instrument_id);
  const card = page.getByRole('region', { name: '公司行动' });
  await expect(card.getByRole('button', { name: '刷新公司行动', exact: true })).toBeEnabled();
  await expect(card.getByText('公司行动读取失败', { exact: true })).toHaveCount(0);
  return card;
}
async function screenshot(page: Page, path: string) {
  await page.evaluate(() => window.scrollTo(0, 0));
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true);
  await page.screenshot({ path, fullPage: true, animations: 'disabled' });
}

test.describe('真实公司行动持久化与同页核算（TEST合成数据）', () => {
  test.describe.configure({ mode: 'serial', retries: 0 });
  test.use({ baseURL: 'http://127.0.0.1:8020' });
  test.skip(!enabled, '需要 LAICAI_CORPORATE_LIVE_E2E=1 与显式测试数据库隔离声明');
  test.beforeAll(async ({ request }) => {
    test.setTimeout(120_000);
    requireIsolation();
    const external = process.env.LAICAI_CORPORATE_E2E_EXTERNAL_MANIFEST;
    let server: ChildProcess | undefined;
    let failed = false;
    if (external) manifest = JSON.parse(await readFile(external, 'utf8')) as Manifest;
    else {
      server = spawnOwned();
      server.on('error', () => {
        failed = true;
      });
      let output = '';
      server.stdout!.setEncoding('utf8');
      server.stdout!.on('data', (chunk: string) => {
        output = (output + chunk).slice(-65536);
        const line = output
          .split('\n')
          .find((value) => value.startsWith('LAICAI_CORPORATE_FIXTURE='));
        if (line)
          try {
            manifest = JSON.parse(line.slice('LAICAI_CORPORATE_FIXTURE='.length)) as Manifest;
          } catch {
            /* await full line */
          }
      });
    }
    try {
      await expect
        .poll(
          async () => {
            if (failed || (server && server.exitCode !== null))
              throw new Error(
                'Isolated corporate helper failed; verify flags, exact DB, migrations and frozen source',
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
      expect(manifest).toMatchObject({
        data_mode: 'fixture',
        marker: 'synthetic:corporate-browser-acceptance/no-external-data',
        system_clock: true,
        historical_fixture_clock: true,
        clock_control_exposed: false,
        repeat_dispatch_unchanged: true,
      });
      expect(manifest.instrument_ids).toHaveLength(4);
      expect(manifest.instrument_ids.every((id) => id.startsWith('TEST:'))).toBe(true);
      expect(new Set(modes.map((mode) => manifest[`${mode}_account_id`])).size).toBe(4);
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
        expect(Object.values(worker.outcomes)).toEqual([true, true, true, true]);
      }
      for (const mode of modes) {
        const account = await readAccount(request, manifest[`${mode}_account_id`]);
        expect(account.name).toBe(manifest[`${mode}_account_name`]);
        expect(manifest.instrument_ids).toContain(account.instrument_id);
        accounts[mode] = account;
        reports[mode] = await readActions(request, account);
      }
    } catch (error) {
      if (server) await stopOwned(server);
      throw error;
    }
  });
  test.afterAll(async () => {
    const results = await Promise.allSettled([...children].map(stopOwned));
    expect(results.every((result) => result.status === 'fulfilled')).toBe(true);
  });

  test('独立系统时钟Worker持久化分红与拆股，重复dispatch不重复入账', async ({
    request,
  }, testInfo) => {
    const file = testInfo.outputPath('corporate-manifest.json');
    await writeFile(file, JSON.stringify(manifest, null, 2), 'utf8');
    await testInfo.attach('synthetic-corporate-manifest', {
      path: file,
      contentType: 'application/json',
    });
    expect(accounts.paid).toMatchObject({
      cash: '80160',
      available_cash: '80160',
      frozen_cash: '0',
      fees: '20',
      desired_state: 'paused',
    });
    expect(accounts.paid.positions[0]).toMatchObject({ quantity: '400', cost: '20020' });
    expect(reports.paid.totals).toEqual({
      receivables: '0',
      payables: '0',
      gross_dividend_accrued: '200',
      dividend_tax_accrued: '20',
      net_dividend_paid: '180',
      dividend_tax_paid: '20',
    });
    const dividend = reports.paid.items.find((item) => item.kind === 'cash_dividend')!;
    expect(dividend.financial_stage).toBe('paid');
    expect(dividend.dividend).toMatchObject({
      entitlement_quantity: '200',
      gross_receivable: '0',
      tax_payable: '0',
      net_cash_paid: '180',
    });
    expect(dividend.stages.map((stage) => stage.stage)).toEqual(['record', 'accrue', 'pay']);
    for (const action of reports.paid.items)
      for (const stage of action.stages) {
        expect(stage.event_id).not.toBeNull();
        expect(stage.booked_at).not.toBeNull();
        expect(Date.parse(stage.booked_at!)).toBeGreaterThanOrEqual(
          Date.parse(manifest.prepared_at_utc),
        );
        expect(Date.parse(stage.effective_at)).toBeLessThan(Date.parse(stage.booked_at!));
        expect(
          accounts.paid.events.filter((event) => event.event_id === stage.event_id),
        ).toHaveLength(1);
      }
    expect(reports.unpaid.totals).toMatchObject({
      receivables: '200',
      payables: '20',
      net_dividend_paid: '0',
    });
    expect(accounts.unpaid.cash).toBe('79980');
    expect(reports.unpaid.items[0]).toMatchObject({
      financial_stage: 'blocked',
      reason_code: 'ACTION_PAYMENT_UNCONFIRMED',
    });
    expect(reports.unpaid.items[0].stages[2].event_id).toBeNull();
    expect(reports.fractional.job?.reason_code).toBe('ACTION_FRACTIONAL_UNSUPPORTED');
    expect(accounts.fractional.positions[0]).toMatchObject({ quantity: '200', cost: '20020' });
    expect(reports.fractional.items[0].split).toMatchObject({
      ratio: '0.003',
      quantity_after: null,
      fractional_status: 'unsupported',
    });
    expect(reports.missing.items).toEqual([]);
    expect(reports.missing.coverage.status).toBe('blocked');
    expect(reports.missing.job?.reason_code).toBe('CORPORATE_EVIDENCE_MISSING');
    for (const mode of modes) {
      const fresh = await readAccount(request, accounts[mode].id);
      expect(financial(fresh)).toEqual(financial(accounts[mode]));
      expect(await readActions(request, fresh)).toEqual(reports[mode]);
      expect(
        (
          await request.get(`/api/v1/simulations/accounts/${fresh.id}/corporate-actions?scope=real`)
        ).status(),
      ).toBe(403);
    }
    const evidence = testInfo.outputPath('corporate-http-readback.json');
    await writeFile(
      evidence,
      JSON.stringify(
        {
          marker: manifest.marker,
          reports,
          finances: Object.fromEntries(modes.map((mode) => [mode, financial(accounts[mode])])),
        },
        null,
        2,
      ),
      'utf8',
    );
    await testInfo.attach('corporate-http-readback', {
      path: evidence,
      contentType: 'application/json',
    });
  });

  for (const viewport of [
    { width: 1440, height: 900 },
    { width: 1024, height: 768 },
    { width: 390, height: 844 },
  ]) {
    test(`已付分红拆股与待支付 ${viewport.width} 真实截图`, async ({ page }, testInfo) => {
      await page.setViewportSize(viewport);
      const card = await openAccount(page, 'paid');
      await expect(card.getByText('分红已到账', { exact: true })).toBeVisible();
      await expect(card.getByText('份额已调整', { exact: true })).toBeVisible();
      await expect(card.getByText(/交易费用不包含分红预提税/)).toBeVisible();
      await card.getByText('展开分红阶段与依据', { exact: true }).click();
      await card.getByText('展开拆合股详情与依据', { exact: true }).click();
      await expect(card.getByText('登记资格份数', { exact: true })).toBeVisible();
      await expect(card.getByText('200 份', { exact: true })).toBeVisible();
      await expect(card.getByText('实际入账', { exact: false }).first()).toBeVisible();
      await expect(card.getByText('20,020.00', { exact: true })).toHaveCount(2);
      await expect(card.getByText('行动来源', { exact: true }).first()).toBeVisible();
      await expect(card.getByText(/累计收益|单位净值|超额收益|基准收益/)).toHaveCount(0);
      await screenshot(page, testInfo.outputPath(`corporate-paid-${viewport.width}.png`));
      const unpaid = await openAccount(page, 'unpaid');
      await expect(
        unpaid.getByText('ACTION_PAYMENT_UNCONFIRMED', { exact: true }).first(),
      ).toBeVisible();
      await expect(
        unpaid.getByText(/剩余税前应收 200.00 · 剩余预提税应付 20.00 · 净额到账 尚未入账/),
      ).toBeVisible();
      await unpaid.getByText('展开分红阶段与依据', { exact: true }).click();
      await expect(unpaid.getByText('实际入账 尚未发生', { exact: true })).toBeVisible();
      expect(page.url()).toContain('page=simulation&simulation_scope=fixture');
      await screenshot(page, testInfo.outputPath(`corporate-unpaid-${viewport.width}.png`));
    });
  }

  test('碎股与缺证据诚实阻断，浏览器刷新不改已入账事实', async ({ page, request }) => {
    const fractional = await openAccount(page, 'fractional');
    await expect(fractional.getByText('处理被阻断', { exact: true })).toBeVisible();
    await expect(fractional.getByText(/数量 尚未入账 → 尚未入账 · 比例 0.003/)).toBeVisible();
    await fractional.getByText('展开拆合股详情与依据', { exact: true }).click();
    await expect(
      fractional.getByText('暂不支持；保留精确份额，不补造现金', { exact: true }),
    ).toBeVisible();
    const missing = await openAccount(page, 'missing');
    await expect(
      missing.getByText('尚无可展示行动；覆盖未通过，不能认定没有分红或拆合股。', { exact: true }),
    ).toBeVisible();
    await expect(missing.getByText('CORPORATE_EVIDENCE_MISSING', { exact: true })).toBeVisible();
    await expect(missing.locator('.ca-items')).toHaveCount(0);
    await openAccount(page, 'paid');
    expect((await page.reload())?.ok(), 'Frozen dist must not be rebuilt during acceptance').toBe(
      true,
    );
    await page
      .getByRole('combobox', { name: '查看账户', exact: true })
      .selectOption(accounts.paid.id);
    const card = page.getByRole('region', { name: '公司行动' });
    await expect(card.getByText('分红已到账', { exact: true })).toBeVisible();
    await card.getByRole('button', { name: '刷新公司行动', exact: true }).click();
    await expect(card.getByText('分红已到账', { exact: true })).toBeVisible();
    for (const mode of modes)
      expect(financial(await readAccount(request, accounts[mode].id))).toEqual(
        financial(accounts[mode]),
      );
  });
});
