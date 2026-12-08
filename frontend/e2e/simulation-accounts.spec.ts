import { expect, test, type Page } from '@playwright/test';
import { readFile } from 'node:fs/promises';
import { accountFixture, accountService } from '../src/execution/accounts.test-support';
import { createTestService, TEST_INSTRUMENT } from '../src/market/api.test-support';
async function connect(page: Page, service = accountService()) {
  const market = createTestService();
  // The app shell also reads the catalog/watchlist. Intercept the entire API
  // boundary so these mock-only regressions never fall through to a local API.
  await page.route('**/api/v1/**', async (route) => {
    const request = route.request();
    const path = decodeURIComponent(new URL(request.url()).pathname);
    const accountRequest = path.startsWith('/api/v1/simulations/accounts');
    if (!accountRequest) {
      expect(request.method()).toBe('GET');
      expect(
        [
          '/api/v1/instruments',
          '/api/v1/market-categories',
          '/api/v1/watchlist',
          '/api/v1/research/collection-status',
          '/api/v1/research/runs',
          '/api/v1/system/scans',
          '/api/v1/system/incident-monitor',
          '/api/v1/system/alerts',
        ].includes(path) || path.startsWith(`/api/v1/instruments/${TEST_INSTRUMENT.id}/`),
        `Unexpected global API read: ${path}`,
      ).toBe(true);
    }
    // These account regressions do not assert global scan/alert health. Keep
    // those shell reads explicitly unavailable rather than fabricating a
    // healthy empty result or allowing an API request to reach a real service.
    if (path === '/api/v1/system/scans' || path === '/api/v1/system/alerts') {
      await route.fulfill({
        status: 503,
        contentType: 'application/json',
        body: JSON.stringify({ code: 'TEST_SHELL_UNAVAILABLE' }),
      });
      return;
    }
    const response = await (accountRequest ? service : market).fetch(request.url(), {
      method: request.method(),
      body: request.postData(),
    });
    await route.fulfill({
      status: response.status,
      headers: Object.fromEntries(response.headers),
      body: Buffer.from(await response.arrayBuffer()),
    });
  });
  await page.goto('/?page=simulation&simulation_scope=fixture');
  await expect(page.getByText('89,990.00').first()).toBeVisible();
}
test('账户历史分页、直达恢复与固定版本账本导出', async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 });
  const service = accountService(
    Array.from({ length: 55 }, (_, index) => ({
      ...accountFixture(`history-account-${index + 1}`),
      name: `历史观察 ${index + 1}`,
    })),
  );
  await connect(page, service);
  await page.getByRole('button', { name: '加载更多账户' }).click();
  await expect(page.getByRole('option', { name: '历史观察 55 · CNY' })).toBeAttached();
  await page.getByRole('combobox', { name: '查看账户' }).selectOption('history-account-55');
  await expect(page.getByRole('heading', { name: '历史观察 55' })).toBeVisible();
  expect(page.url()).toContain('account=history-account-55');
  expect(page.url()).toContain('accounts_context=');
  await page.reload();
  await expect(page.getByRole('heading', { name: '历史观察 55' })).toBeVisible();
  await expect(page.getByRole('option', { name: /直达账户/ })).toBeAttached();
  for (const format of ['JSON', 'CSV'] as const) {
    const pending = page.waitForEvent('download');
    await page.getByRole('button', { name: `导出 ${format}`, exact: true }).click();
    const download = await pending;
    expect(download.suggestedFilename()).toBe(
      `account-ledger-fixture-CNY-r3.${format.toLowerCase()}`,
    );
    const content = await readFile((await download.path())!);
    if (format === 'JSON') {
      const document = JSON.parse(content.toString('utf8'));
      expect(document.account.id).toBe('history-account-55');
      expect(document.account.data_mode).toBe('fixture');
      expect(document.account.revision).toBe(3);
      expect(document.balances.cash).toBe('89990');
      expect(document.facts).toHaveLength(3);
      expect(document.events).toHaveLength(2);
    } else {
      expect([...content.subarray(0, 3)]).toEqual([0xef, 0xbb, 0xbf]);
      expect(content.toString('utf8')).toContain('record_type');
      expect(content.toString('utf8')).toContain('history-account-55');
    }
  }
  expect(service.calls.every((call) => call.method === 'GET')).toBe(true);
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true);
});
for (const viewport of [
  { width: 1440, height: 900 },
  { width: 1024, height: 768 },
  { width: 390, height: 844 },
]) {
  test(`账户现金与单页订单 ${viewport.width}`, async ({ page }, testInfo) => {
    await page.setViewportSize(viewport);
    await connect(page);
    await expect(page.getByText('TEST 隔离验收账户 · 合成数据')).toBeVisible();
    await expect(page.getByText('部分成交 · 余量取消')).toBeAttached();
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(
      true,
    );
    await page.screenshot({
      path: testInfo.outputPath(`accounts-${viewport.width}.png`),
      fullPage: true,
    });
    await page.getByText('展开 2 条账本事实').click();
    await expect(page.locator('strong').filter({ hasText: /^order_accepted$/ })).toBeVisible();
    await page.getByRole('button', { name: '暂停账户' }).click();
    await page.getByRole('button', { name: '确认操作' }).click();
    await expect(page.getByText('已暂停', { exact: true })).toBeVisible();
    await page.getByRole('button', { name: '检查恢复条件', exact: true }).click();
    await expect(page.getByText('暂不能恢复运行')).toBeVisible();
    await expect(page.getByRole('button', { name: '继续恢复' })).toHaveCount(0);
    expect(page.url()).toContain('page=simulation');
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(
      true,
    );
  });
  test(`恢复检查与等待后台的单页展示 ${viewport.width}`, async ({ page }, testInfo) => {
    await page.setViewportSize(viewport);
    const account = accountFixture();
    account.desired_state = 'paused';
    account.orders = account.orders.filter((order) => order.status !== 'pending');
    account.order_count = account.orders.length;
    account.available_cash = account.cash;
    account.frozen_cash = '0';
    const service = accountService([account]);
    await connect(page, service);
    await page.getByRole('button', { name: '检查恢复条件', exact: true }).click();
    await expect(page.getByText('本次恢复条件已通过，尚未恢复运行。')).toBeVisible();
    expect(service.calls.some((call) => call.method !== 'GET')).toBe(false);
    await page.getByRole('button', { name: '继续恢复' }).click();
    await expect(page.getByRole('group', { name: '确认恢复运行' })).toBeVisible();
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(
      true,
    );
    await page.evaluate(() => window.scrollTo(0, 0));
    await page.screenshot({
      path: testInfo.outputPath(`resume-check-${viewport.width}.png`),
      fullPage: true,
    });
    await page.getByRole('button', { name: '确认恢复运行', exact: true }).click();
    await expect(page.getByText('期望运行', { exact: true })).toBeVisible();
    await expect(page.getByText('等待后台检查', { exact: true })).toBeVisible();
    await expect(page.getByText('尚未扫描', { exact: true })).toBeVisible();
    expect(service.state.items[0].cash).toBe('89990');
    expect(service.state.items[0].order_count).toBe(1);
    await page.reload();
    await expect(page.getByText('等待后台检查', { exact: true })).toBeVisible();
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(
      true,
    );
    await page.evaluate(() => window.scrollTo(0, 0));
    await page.screenshot({
      path: testInfo.outputPath(`resume-waiting-${viewport.width}.png`),
      fullPage: true,
    });
  });
}
