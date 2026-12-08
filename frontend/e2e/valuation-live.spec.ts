import { spawn, type ChildProcess } from 'node:child_process';
import { once } from 'node:events';
import { readFile, writeFile } from 'node:fs/promises';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { expect, test, type APIRequestContext, type Page } from '@playwright/test';
import { parseAccount, type AccountDetail } from '../src/execution/accounts-api';
import { money } from '../src/execution/account-format';
import {
  initialValuationPage,
  parseValuationReports,
  type ValuationPage,
  type ValuationReports,
} from '../src/execution/valuation-api';

// True API/PostgreSQL read path, synthetic TEST history. No route interception,
// client clock controls, mutation HTTP, automatic approvals or performance claim.
const enabled =
  process.env.LAICAI_VALUATION_LIVE_E2E === '1' && process.env.LAICAI_E2E_DATABASE_ISOLATED === '1';
const root = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '../..');
const marker = 'synthetic:valuation-browser-acceptance/no-external-data';
const modes = ['complete', 'missing', 'pending', 'blocked'] as const;
type Mode = (typeof modes)[number];
type Manifest = {
  data_mode: 'fixture';
  marker: string;
  system_clock: true;
  historical_fixture_clock: true;
  clock_control_exposed: false;
  instrument_ids: string[];
} & Record<`${Mode}_account_id` | `${Mode}_account_name`, string>;
let manifest: Manifest;
const accounts = {} as Record<Mode, AccountDetail>;
const histories = {} as Record<Mode, ValuationReports>;
const children = new Set<ChildProcess>();

function requireIsolation() {
  // Never print the credential-bearing URL. The helper also checks the actual DB.
  let configured: URL;
  try {
    configured = new URL(process.env.LAICAI_DATABASE_URL ?? '');
  } catch {
    throw new Error('Missing valid isolated valuation database configuration');
  }
  if (
    !['postgresql:', 'postgresql+psycopg:'].includes(configured.protocol) ||
    !['127.0.0.1', 'localhost'].includes(configured.hostname) ||
    configured.pathname !== '/laicai_test_valuation_accepted20260921'
  )
    throw new Error('Exact local valuation acceptance database required');
}
function spawnOwned() {
  const child = spawn(
    path.join(
      root,
      'backend',
      '.venv',
      process.platform === 'win32' ? 'Scripts/python.exe' : 'bin/python',
    ),
    ['backend/tests/valuation_browser_fixture.py', '--port', '8019'],
    {
      cwd: root,
      env: { ...process.env, PYTHONUNBUFFERED: '1' },
      windowsHide: true,
      stdio: ['ignore', 'pipe', 'pipe'],
    },
  );
  children.add(child);
  child.stderr!.on('data', () => undefined); // Private logs may contain DB configuration.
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
          reject(new Error('Owned valuation acceptance process did not exit'));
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
async function readReports(
  request: APIRequestContext,
  account: AccountDetail,
  page: ValuationPage = initialValuationPage,
  limit = 20,
) {
  const query = new URLSearchParams({ scope: 'fixture', limit: String(limit) });
  if (page.cursor !== null) query.set('cursor', page.cursor);
  const response = await request.get(
    `/api/v1/simulations/accounts/${account.id}/valuation-reports?${query}`,
  );
  expect(response.ok()).toBe(true);
  expect(response.headers()['cache-control']).toBe('no-store');
  const raw = await response.json();
  const prohibited =
    /^(?:nav|unit_nav|returns?|total_return|net_return|benchmark|benchmark_return)$/i;
  const checkKeys = (value: unknown) => {
    if (Array.isArray(value)) value.forEach(checkKeys);
    else if (typeof value === 'object' && value !== null)
      for (const [key, item] of Object.entries(value)) {
        expect(prohibited.test(key), 'T17A must not expose performance metrics').toBe(false);
        checkKeys(item);
      }
  };
  checkKeys(raw);
  return parseValuationReports(raw, account, 'fixture', page);
}
async function openAccount(page: Page, mode: Mode) {
  const account = accounts[mode];
  const response = await page.goto('/?page=simulation&simulation_scope=fixture');
  expect(response?.ok(), 'Do not rebuild frozen dist during live acceptance').toBe(true);
  await expect(page.getByText('TEST 隔离验收账户 · 合成数据', { exact: true })).toBeVisible();
  const selector = page.getByRole('combobox', { name: '查看账户', exact: true });
  await expect(selector.locator(`option[value="${account.id}"]`)).toHaveCount(1);
  await selector.selectOption(account.id);
  await expect(page.locator('.sa-summary')).toContainText(account.instrument_id);
  const card = page.getByRole('region', { name: '资产估值' });
  await expect(card.getByRole('button', { name: '刷新估值报告', exact: true })).toBeEnabled();
  await expect(card.getByText('估值报告读取失败', { exact: true })).toHaveCount(0);
  return card;
}
async function screenshot(page: Page, file: string) {
  await page.evaluate(() => window.scrollTo(0, 0));
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true);
  await page.screenshot({ path: file, fullPage: true, animations: 'disabled' });
}
async function expectMetric(page: Page, selector: string, name: string, value: string | null) {
  const metric = page.locator(selector).filter({ has: page.locator('dt', { hasText: name }) });
  await expect(metric.locator('dd')).toHaveText(money(value));
}

test.describe('真实API固定估值报告验收（仅TEST合成数据）', () => {
  test.describe.configure({ mode: 'serial', retries: 0 });
  test.use({ baseURL: 'http://127.0.0.1:8019' });
  test.skip(!enabled, '需要 LAICAI_VALUATION_LIVE_E2E=1 与显式测试数据库隔离声明');
  test.beforeAll(async ({ request }) => {
    test.setTimeout(60_000);
    requireIsolation();
    // Parent may supply its already-owned helper manifest to avoid reseeding.
    // That process is never stopped here; default runs own/clean their helper.
    const external = process.env.LAICAI_VALUATION_E2E_EXTERNAL_MANIFEST;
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
        output = (output + chunk).slice(-32768);
        const line = output
          .split('\n')
          .find((value) => value.startsWith('LAICAI_VALUATION_FIXTURE='));
        if (line)
          try {
            manifest = JSON.parse(line.slice('LAICAI_VALUATION_FIXTURE='.length)) as Manifest;
          } catch {
            /* await complete manifest */
          }
      });
    }
    try {
      await expect
        .poll(
          async () => {
            if (failed || (server && server.exitCode !== null))
              throw new Error('Isolated valuation API failed startup; verify flags, port and DB');
            if (!manifest) return false;
            return (
              (await request.get('/api/v1/ready', { timeout: 1500 }).catch(() => null))?.ok() ??
              false
            );
          },
          { timeout: 45_000, intervals: [100, 250, 500] },
        )
        .toBe(true);
      expect(manifest).toMatchObject({
        data_mode: 'fixture',
        marker,
        system_clock: true,
        historical_fixture_clock: true,
        clock_control_exposed: false,
      });
      expect(manifest.instrument_ids).toHaveLength(4);
      expect(manifest.instrument_ids.every((id) => id.startsWith('TEST:'))).toBe(true);
      expect(new Set(modes.map((mode) => manifest[`${mode}_account_id`])).size).toBe(4);
      for (const mode of modes) {
        const account = await readAccount(request, manifest[`${mode}_account_id`]);
        expect(account.name).toBe(manifest[`${mode}_account_name`]);
        expect(manifest.instrument_ids).toContain(account.instrument_id);
        accounts[mode] = account;
        histories[mode] = await readReports(request, account);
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

  test('读取固定报告不产出新报告，完整缺价未确认与缺依据分离', async ({ request }, testInfo) => {
    const manifestPath = testInfo.outputPath('valuation-manifest.json');
    await writeFile(manifestPath, JSON.stringify(manifest, null, 2), 'utf8');
    await testInfo.attach('synthetic-valuation-manifest', {
      path: manifestPath,
      contentType: 'application/json',
    });
    expect(histories.complete.items.map((report) => report.status)).toEqual([
      'complete',
      'incomplete',
    ]);
    expect(histories.missing.items).toHaveLength(1);
    expect(histories.missing.items[0].reasons.map((reason) => reason.code)).toContain(
      'PRICE_MISSING',
    );
    expect(histories.pending.items).toHaveLength(1);
    expect(histories.pending.items[0].reasons.map((reason) => reason.code)).toContain(
      'EXECUTION_UNRESOLVED',
    );
    expect(accounts.pending.orders.some((order) => order.status === 'pending')).toBe(true);
    expect(accounts.pending.frozen_cash).not.toMatch(/^0(?:\.0+)?$/);
    expect(histories.blocked.items).toEqual([]);
    expect(histories.blocked.job?.status).toBe('blocked');
    for (const mode of modes) {
      expect(await readReports(request, accounts[mode])).toEqual(histories[mode]);
      const after = await readAccount(request, accounts[mode].id);
      expect(after.state_hash).toBe(accounts[mode].state_hash);
      expect(after.revision).toBe(accounts[mode].revision);
      expect(after.events).toEqual(accounts[mode].events);
      const real = await request.get(
        `/api/v1/simulations/accounts/${after.id}/valuation-reports?scope=real`,
      );
      expect(real.status()).toBe(403);
    }
    const proofPath = testInfo.outputPath('fixed-valuation-reports.json');
    await writeFile(proofPath, JSON.stringify({ marker, histories }, null, 2), 'utf8');
    await testInfo.attach('immutable-report-readback', {
      path: proofPath,
      contentType: 'application/json',
    });
  });

  test('服务分页固定最新报告水位，跨账户cursor拒绝', async ({ request }) => {
    const account = accounts.complete;
    const first = await readReports(request, account, initialValuationPage, 1);
    expect(first.items).toHaveLength(1);
    expect(first.has_more).toBe(true);
    const next = {
      cursor: first.next_cursor,
      latest: first.latest_report_id,
      reports: first.items.map((report) => report.report_id),
      cursors: [],
    };
    const second = await readReports(request, account, next, 1);
    expect(second.has_more).toBe(false);
    expect(second.next_cursor).toBeNull();
    expect(second.latest_report_id).toBe(first.latest_report_id);
    expect([...first.items, ...second.items]).toEqual(histories.complete.items);
    const query = new URLSearchParams({ scope: 'fixture', cursor: first.next_cursor! });
    expect(
      (
        await request.get(
          `/api/v1/simulations/accounts/${accounts.missing.id}/valuation-reports?${query}`,
        )
      ).status(),
    ).toBe(422);
  });

  for (const viewport of [
    { width: 1440, height: 900 },
    { width: 1024, height: 768 },
    { width: 390, height: 844 },
  ]) {
    test(`完整摘要与同页缺价历史 ${viewport.width} 真实截图`, async ({ page }, testInfo) => {
      await page.setViewportSize(viewport);
      const card = await openAccount(page, 'complete');
      const current = histories.complete.items[0];
      await expect(card.getByText('估值完整', { exact: true })).toBeVisible();
      await expectMetric(page, '.av-metrics > div', '账户权益', current.components.equity);
      await expectMetric(
        page,
        '.av-metrics > div',
        '持仓市值',
        current.components.held_market_value,
      );
      await expectMetric(page, '.av-metrics > div', '报告时点现金', current.components.cash);
      await expect(card.getByText(/累计收益|单位净值|超额收益|基准收益/)).toHaveCount(0);
      await screenshot(page, testInfo.outputPath(`valuation-complete-${viewport.width}.png`));
      await card.getByText('展开历史估值报告 · 已载入 2 份', { exact: true }).click();
      await card.getByRole('button', { name: /不完整/ }).click();
      await expect(card.getByText('历史固定报告 · CNY', { exact: true })).toBeVisible();
      await expect(card.getByText('估值不完整', { exact: true })).toBeVisible();
      await expectMetric(page, '.av-metrics > div', '账户权益', null);
      await expectMetric(page, '.av-metrics > div', '持仓市值', null);
      await card.getByText('展开报告持仓与价格依据', { exact: true }).click();
      await expect(card.getByText('缺失，未以零替代', { exact: true })).toBeVisible();
      expect(page.url()).toContain('page=simulation&simulation_scope=fixture');
      await screenshot(page, testInfo.outputPath(`valuation-history-${viewport.width}.png`));
    });
  }

  test('缺价未确认与缺依据同页显示，刷新不改变现金或报告', async ({ page, request }) => {
    const missing = await openAccount(page, 'missing');
    await expect(missing.getByText('估值不完整', { exact: true })).toBeVisible();
    await expect(missing.locator('.sa-reason-code')).toContainText('PRICE_MISSING');
    const pending = await openAccount(page, 'pending');
    await expect(pending.locator('.sa-reason-code')).toContainText('EXECUTION_UNRESOLVED');
    await expectMetric(page, '.sa-metrics > div', '冻结资金', accounts.pending.frozen_cash);
    await expectMetric(page, '.av-metrics > div', '账户权益', null);
    const blocked = await openAccount(page, 'blocked');
    await expect(blocked.getByText('尚无报告，后台估值已阻断', { exact: true })).toBeVisible();
    await expect(blocked.locator('.av-job code')).toHaveText(histories.blocked.job!.reason_code!);
    await expect(blocked.locator('.av-metrics')).toHaveCount(0);
    await openAccount(page, 'complete');
    expect((await page.reload())?.ok()).toBe(true);
    await page
      .getByRole('combobox', { name: '查看账户', exact: true })
      .selectOption(accounts.complete.id);
    const card = page.getByRole('region', { name: '资产估值' });
    await expect(card.getByText('估值完整', { exact: true })).toBeVisible();
    await card.getByRole('button', { name: '刷新估值报告', exact: true }).click();
    await expect(card.getByText('估值完整', { exact: true })).toBeVisible();
    expect(await readReports(request, accounts.complete)).toEqual(histories.complete);
    expect((await readAccount(request, accounts.pending.id)).frozen_cash).toBe(
      accounts.pending.frozen_cash,
    );
  });
});
