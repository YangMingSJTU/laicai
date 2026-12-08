import { expect, test, type Page } from '@playwright/test';
import {
  incompleteReport,
  valuationPage,
  valuationReport,
  valuationService,
} from '../src/execution/valuation.test-support';
import { createTestService, TEST_INSTRUMENT } from '../src/market/api.test-support';

async function connect(page: Page) {
  const service = valuationService();
  const account = service.state.items[0];
  const complete = valuationReport(account);
  const older = incompleteReport(account);
  older.account_revision = 1;
  older.as_of = '2026-09-20T08:00:00Z';
  const first = valuationPage(account, [complete]);
  first.has_more = true;
  first.next_cursor = 'fixture-page-1';
  service.valuation.pages.set(account.id, [
    first,
    { ...valuationPage(account, [older]), latest_report_id: complete.report_id },
  ]);
  const market = createTestService();
  await page.route('**/api/v1/**', async (route) => {
    const request = route.request();
    const pathname = decodeURIComponent(new URL(request.url()).pathname);
    expect(request.method()).toBe('GET');
    const accounts = pathname.startsWith('/api/v1/simulations/accounts');
    if (!accounts)
      expect(
        [
          '/api/v1/instruments',
          '/api/v1/market-categories',
          '/api/v1/watchlist',
          '/api/v1/research/collection-status',
          '/api/v1/research/runs',
        ].includes(pathname) || pathname.startsWith(`/api/v1/instruments/${TEST_INSTRUMENT.id}/`),
      ).toBe(true);
    const response = await (accounts ? service : market).fetch(request.url(), {
      method: request.method(),
    });
    await route.fulfill({
      status: response.status,
      contentType: 'application/json',
      body: await response.text(),
    });
  });
  await page.goto('/?page=simulation&simulation_scope=fixture');
  await expect(
    page.getByRole('region', { name: '资产估值' }).getByText('100,580.00', { exact: true }),
  ).toBeVisible();
  return service;
}
for (const viewport of [
  { width: 1440, height: 900 },
  { width: 1024, height: 768 },
  { width: 390, height: 844 },
]) {
  test(`固定资产报告与同页历史 ${viewport.width}`, async ({ page }, testInfo) => {
    await page.setViewportSize(viewport);
    const service = await connect(page);
    const card = page.getByRole('region', { name: '资产估值' });
    await expect(page.locator('.sa-summary').getByText('89,990.00', { exact: true })).toBeVisible();
    await expect(card.getByText('估值完整', { exact: true })).toBeVisible();
    await expect(card.getByText(/报告依据账户版本 r2/)).toBeVisible();
    await expect(card.getByText(/累计收益|单位净值|超额收益|基准收益/)).toHaveCount(0);
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(
      true,
    );
    await page.evaluate(() => window.scrollTo(0, 0));
    await page.screenshot({
      path: testInfo.outputPath(`valuation-${viewport.width}.png`),
      fullPage: true,
    });
    await card.getByText('展开历史估值报告 · 已载入 1 份', { exact: true }).click();
    await expect(card.getByText(/并非全部历史/)).toBeVisible();
    await card.getByRole('button', { name: '加载更多历史报告', exact: true }).click();
    await card.getByRole('button', { name: /r1 · 不完整/ }).click();
    await expect(card.getByText('历史固定报告 · CNY', { exact: true })).toBeVisible();
    await expect(card.getByText('估值不完整', { exact: true })).toBeVisible();
    await expect(card.getByText('100,580.00', { exact: true })).toHaveCount(0);
    await expect(card.getByText('报告不完整，暂不可得', { exact: true })).toBeVisible();
    await card.getByText('展开报告持仓与价格依据', { exact: true }).click();
    await expect(card.getByText('缺失，未以零替代', { exact: true })).toBeVisible();
    expect(service.calls.every((call) => call.method === 'GET')).toBe(true);
    expect(page.url()).toContain('page=simulation&simulation_scope=fixture');
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(
      true,
    );
    await page.evaluate(() => window.scrollTo(0, 0));
    await page.screenshot({
      path: testInfo.outputPath(`valuation-incomplete-${viewport.width}.png`),
      fullPage: true,
    });
  });
}
test('估值刷新失败不回退旧金额且保留当前现金', async ({ page }) => {
  const service = await connect(page);
  service.valuation.fail = true;
  const card = page.getByRole('region', { name: '资产估值' });
  await card.getByRole('button', { name: '刷新估值报告', exact: true }).click();
  await expect(card.getByText('估值报告读取失败', { exact: true })).toBeVisible();
  await expect(card.getByText('100,580.00', { exact: true })).toHaveCount(0);
  await expect(page.locator('.sa-summary').getByText('89,990.00', { exact: true })).toBeVisible();
});
