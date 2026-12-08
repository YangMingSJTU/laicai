import fs from 'node:fs/promises';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { expect, test } from '@playwright/test';
import { parseAccount } from '../src/execution/accounts-api';

const root = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '../..');
const enabled =
  process.env.LAICAI_ACCOUNT_LEDGER_LIVE_E2E === '1' &&
  process.env.LAICAI_E2E_DATABASE_ISOLATED === '1';
type Manifest = {
  data_mode: 'fixture';
  database: string;
  account_count: number;
  partial_account_id: string;
  pending_account_id: string;
  historical_fixture_clock: true;
  statement_hashes: Record<string, string>;
};
let manifest: Manifest;
test.skip(!enabled, 'Requires both explicit account-ledger TEST isolation flags');
test.beforeAll(async ({ request }) => {
  manifest = JSON.parse(
    await fs.readFile(path.join(root, 'artifacts/account-ledger-manifest-20261011.json'), 'utf-8'),
  ) as Manifest;
  expect(manifest.data_mode).toBe('fixture');
  expect(manifest.database).toBe('laicai_test_ledger_ui20261011');
  expect(manifest.account_count).toBe(53);
  expect(manifest.historical_fixture_clock).toBe(true);
  expect((await request.get('/api/v1/ready')).ok()).toBe(true);
  const first = await request.get('/api/v1/simulations/accounts?scope=fixture&limit=50');
  expect(first.ok()).toBe(true);
  const list = (await first.json()) as { items: { id: string }[]; has_more: boolean };
  expect(list.items).toHaveLength(50);
  expect(list.has_more).toBe(true);
  expect(list.items.some((row) => row.id === manifest.partial_account_id)).toBe(false);
});

for (const viewport of [
  { width: 1440, height: 900 },
  { width: 1024, height: 768 },
  { width: 390, height: 844 },
]) {
  test(`fixed account pages, direct links and actual ledger downloads ${viewport.width}`, async ({
    page,
    request,
  }, testInfo) => {
    await page.setViewportSize(viewport);
    const requests: { method: string; url: string }[] = [];
    page.on('request', (request) => {
      if (new URL(request.url()).pathname.startsWith('/api/'))
        requests.push({ method: request.method(), url: request.url() });
    });
    const selected = manifest.partial_account_id;
    const raw = await request.get(`/api/v1/simulations/accounts/${selected}?scope=fixture`);
    expect(raw.ok()).toBe(true);
    const account = parseAccount(await raw.json(), 'fixture', selected);
    expect(account.cash).toBe('79980');
    expect(account.fees).toBe('20');
    expect(account.orders[0].filled_quantity).toBe('200');
    await page.goto(`/?page=simulation&simulation_scope=fixture&account=${selected}`);
    await expect(page.getByText('TEST 隔离验收账户 · 合成数据', { exact: true })).toBeVisible();
    await expect(page.locator('.sa-summary')).toContainText(account.name);
    await expect(page.getByText('79,980.00').first()).toBeVisible();
    const picker = page.getByRole('combobox', { name: '查看账户', exact: true });
    await expect(picker).toHaveValue(selected);
    await expect(page.getByText(/已显示 50 个账户/)).toBeVisible();
    await expect(picker.locator(`option[value="${selected}"]`)).toHaveText(/直达账户/);
    await page.getByRole('button', { name: '加载更多账户', exact: true }).click();
    await expect(page.getByText(/已显示 53 个账户/)).toBeVisible();
    await expect(page.getByRole('button', { name: '加载更多账户', exact: true })).toHaveCount(0);
    await expect(picker.locator('option')).toHaveCount(53);
    await expect(picker).toHaveValue(selected);
    expect(page.url()).toContain('accounts_context=');
    const exportGroup = page.getByRole('group', { name: '导出账本', exact: true });
    await expect(exportGroup).toContainText('不是可恢复备份');
    for (const format of ['json', 'csv'] as const) {
      const downloaded = page.waitForEvent('download');
      await exportGroup.getByRole('button', { name: `导出 ${format.toUpperCase()}` }).click();
      const download = await downloaded;
      expect(download.suggestedFilename()).toMatch(new RegExp(`\\.${format}$`));
      const filename = testInfo.outputPath(`actual-account-ledger.${format}`);
      await download.saveAs(filename);
      const bytes = await fs.readFile(filename);
      if (format === 'json') {
        const body = JSON.parse(bytes.toString('utf-8'));
        expect(body.contract).toBe('account-ledger-export/v1');
        expect(body.ledger_id).toBe(manifest.statement_hashes[selected]);
        expect(body.account).toMatchObject({
          id: selected,
          data_mode: 'fixture',
          currency: 'CNY',
          revision: account.revision,
          state_hash: account.state_hash,
          binding_hash: account.binding_hash,
        });
        expect(body.balances.cash).toBe(account.cash);
        expect(body.events).toHaveLength(account.events.length);
        expect(body.orders[0].filled_quantity).toBe('200');
        expect(body.facts).toHaveLength(account.revision!);
        expect(body).not.toHaveProperty('binding');
        expect(body).not.toHaveProperty('provider_payload');
      } else {
        expect([...bytes.subarray(0, 3)]).toEqual([0xef, 0xbb, 0xbf]);
        expect(bytes.toString('utf-8')).toContain('record_type');
        expect(bytes.toString('utf-8')).toContain(manifest.statement_hashes[selected]);
      }
    }
    await page.reload();
    await expect(page.locator('.sa-summary')).toContainText(account.name);
    await expect(picker).toHaveValue(selected);
    await page.getByRole('checkbox', { name: '显示已归档', exact: true }).check();
    await page.reload();
    await expect(page.getByRole('checkbox', { name: '显示已归档', exact: true })).toBeChecked();
    await expect(picker).toHaveValue(selected);
    await expect(page.locator('.sa-summary')).toContainText(account.name);
    await expect(page.getByText(/已显示 50 个账户/)).toBeVisible();
    await page.getByRole('button', { name: '加载更多账户', exact: true }).click();
    await expect(page.getByText(/已显示 53 个账户/)).toBeVisible();
    await expect(page.locator('.sa-workspace')).not.toContainText('正在读取');
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(
      true,
    );
    await page.evaluate(() => scrollTo(0, 0));
    await page.screenshot({
      path: path.join(root, `docs/assets/account-ledger-${viewport.width}.png`),
      fullPage: true,
    });
    expect(requests.length).toBeGreaterThan(0);
    expect(requests.every((entry) => entry.method === 'GET')).toBe(true);
    const current = await request.get(`/api/v1/simulations/accounts/${selected}?scope=fixture`);
    expect(parseAccount(await current.json(), 'fixture', selected)).toMatchObject({
      revision: account.revision,
      state_hash: account.state_hash,
      cash: account.cash,
    });
  });
}

test('missing account link stays explicit and does not switch to a different ledger', async ({
  page,
}) => {
  await page.goto('/?page=simulation&simulation_scope=fixture&account=missing-account');
  await expect(page.getByText('账户读取失败', { exact: true })).toBeVisible();
  await expect(page.getByRole('combobox', { name: '查看账户', exact: true })).toHaveValue(
    'missing-account',
  );
  await expect(page.locator('.sa-summary')).toHaveCount(0);
  await expect(page.getByRole('button', { name: '导出 JSON', exact: true })).toHaveCount(0);
  expect(page.url()).toContain('account=missing-account');
});
