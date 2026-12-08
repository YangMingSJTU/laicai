import { expect, test, type Page } from '@playwright/test';
import { createBacktestTestService } from '../src/strategies/backtest.test-support';

async function connect(page: Page, service = createBacktestTestService()) {
  await page.route('**/api/v1/**', async (route) => {
    const response = await service.fetch(route.request().url(), {
      method: route.request().method(),
      body: route.request().postData(),
    });
    const headers = Object.fromEntries(response.headers);
    const url = new URL(route.request().url());
    if (url.pathname.endsWith('/export') && response.status === 200) {
      // This spec serves synthetic public JSON, including the normal download envelope.
      expect(url.search).toBe('?format=json');
      Object.assign(headers, {
        'cache-control': 'no-store',
        'x-content-type-options': 'nosniff',
        'content-disposition': `attachment; filename="backtest-${service.report.id}.json"`,
      });
    }
    await route.fulfill({
      status: response.status,
      headers,
      body: await response.text(),
    });
  });
  await page.goto('/?page=strategies');
  return service;
}

test('合成历史报告固定身份区间，成交证据分页且导出保留数据模式', async ({ page }) => {
  const service = await connect(page);
  await page.getByRole('button', { name: '查看回测报告' }).click();
  const report = page.getByRole('region', { name: '历史回测报告', exact: true });
  await expect(report.getByText('合成夹具回测 · 非真实收益')).toBeVisible();
  await expect(report.getByText('12.00%', { exact: true })).toBeVisible();
  await expect(report.getByRole('img', { name: /^历史回测净值/ })).toBeVisible();
  await report.locator('summary').filter({ hasText: '策略成交与成本' }).click();
  const table = report.getByRole('table', { name: '策略成交与成本' });
  await expect(table.getByRole('row')).toHaveCount(21);
  await report.getByRole('button', { name: '再展开 20 条策略成交与成本' }).click();
  await expect(table.getByRole('row')).toHaveCount(26);
  await report.locator('summary').filter({ hasText: '数据、成本与可复现清单' }).click();
  await expect(report.getByText(service.report.id, { exact: true })).toBeVisible();
  const download = page.waitForEvent('download');
  await report.getByRole('button', { name: '导出衍生报告 JSON' }).click();
  expect((await download).suggestedFilename()).toBe(`backtest-${service.report.id}.json`);
  expect(service.calls.filter((call) => call.path.endsWith('/export'))).toHaveLength(1);
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)).toBe(
    true,
  );
});

test('没有获准执行数据时不出现假回测入口', async ({ page }) => {
  await connect(page, createBacktestTestService(false, false));
  await expect(
    page.getByRole('heading', { name: '尚未登记可用执行数据，暂不能创建回测' }),
  ).toBeVisible();
  await expect(page.getByRole('button', { name: '创建历史回测' })).toHaveCount(0);
  await expect(page.getByRole('img', { name: /^历史回测净值/ })).toHaveCount(0);
});

test('创建后台回测需确认，可取消排队任务且不伪造报告', async ({ page }) => {
  const service = await connect(page, createBacktestTestService(false));
  await page.getByLabel('回测初始资金', { exact: true }).fill('25000.00');
  await expect(page.getByRole('button', { name: '创建历史回测' })).toBeDisabled();
  await page.getByLabel('我理解这是历史回测，不是前瞻模拟或真实交易。').check();
  await page.getByRole('button', { name: '创建历史回测' }).click();
  await expect(page.getByText('排队中', { exact: true })).toBeVisible();
  await page.getByRole('button', { name: '取消回测' }).click();
  await expect(page.getByText('已取消', { exact: true })).toBeVisible();
  await expect(page.getByRole('button', { name: '查看回测报告' })).toHaveCount(0);
  expect(service.state.runs[0].initial_cash).toBe('25000.00');
});

for (const viewport of [
  { width: 1440, height: 900 },
  { width: 1024, height: 768 },
  { width: 390, height: 844 },
]) {
  test(`历史回测报告 ${viewport.width} 视觉验收`, async ({ page }, testInfo) => {
    await page.setViewportSize(viewport);
    await connect(page);
    await page.getByRole('button', { name: '查看回测报告' }).click();
    await expect(page.getByRole('img', { name: /^历史回测净值/ })).toBeVisible();
    expect(
      await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth),
    ).toBe(true);
    await page.getByRole('region', { name: '历史回测', exact: true }).screenshot({
      path: testInfo.outputPath(`strategy-backtest-${viewport.width}.png`),
      animations: 'disabled',
      style: '.site-header, .skip-link { visibility: hidden !important; }',
    });
  });
}
