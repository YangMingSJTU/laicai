import { readFile } from 'node:fs/promises';
import { expect, test, type Page } from '@playwright/test';
import {
  comparisonHistory,
  comparisonReport,
  comparisonService,
} from '../src/execution/comparison.test-support';
import { createTestService } from '../src/market/api.test-support';
import { captureComparisonPage, captureComparisonViewport } from './comparison-screenshots';

async function connect(page: Page, kind: 'complete' | 'middle_gap' | 'end_gap' = 'complete') {
  const service = comparisonService();
  const account = service.state.items[0];
  const report = comparisonReport(account, { kind });
  service.comparison.reports.set(report.report_id, report);
  service.comparison.histories.set(account.id, comparisonHistory(account, [report]));
  const market = createTestService();
  await page.route('**/api/v1/**', async (route) => {
    const request = route.request();
    expect(request.method()).toBe('GET');
    const url = new URL(request.url());
    const response = await (
      url.pathname.startsWith('/api/v1/simulations/accounts') ? service : market
    ).fetch(request.url(), { method: 'GET' });
    await route.fulfill({
      status: response.status,
      headers: Object.fromEntries(response.headers),
      body: Buffer.from(await response.arrayBuffer()),
    });
  });
  await page.goto('/?page=simulation&simulation_scope=fixture');
  const panel = page.getByRole('region', { name: '收益与基准', exact: true });
  await expect(panel.locator('.ac-report')).toHaveAttribute('data-report-id', report.report_id);
  await expect(panel.locator('canvas')).toHaveCount(1);
  return { panel, service, account, report };
}

for (const viewport of [
  { width: 1440, height: 900 },
  { width: 1024, height: 768 },
  { width: 390, height: 844 },
]) {
  test(`收益与基准同页展开 ${viewport.width}`, async ({ page }, testInfo) => {
    await page.setViewportSize(viewport);
    const { panel, service } = await connect(page);
    await expect(panel.locator('.ac-returns')).toContainText('+6.00%');
    await expect(panel.locator('.ac-returns')).toContainText('+8.00%');
    await expect(panel.locator('.ac-returns')).toContainText('-2.00 pp');
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(
      true,
    );
    await captureComparisonPage(
      page,
      testInfo.outputPath(`comparison-panel-${viewport.width}-page.png`),
    );
    await captureComparisonViewport(
      page,
      panel.locator('.ac-selection'),
      testInfo.outputPath(`comparison-panel-${viewport.width}.png`),
    );
    await panel.getByText('费用与现金分红', { exact: false }).click();
    await expect(panel.getByRole('table')).toBeVisible();
    await panel.getByText('逐点数据与估值依据', { exact: false }).click();
    await expect(panel.getByText('开户原点', { exact: true })).toBeVisible();
    await panel.getByText('报告版本与计算口径', { exact: false }).click();
    await expect(panel.getByText('不可变快照', { exact: true })).toBeVisible();
    expect(page.url()).toContain('page=simulation');
    expect(service.calls.every((call) => call.method === 'GET')).toBe(true);
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(
      true,
    );
    await captureComparisonViewport(
      page,
      panel.locator('.ac-detail-stack > details').first(),
      testInfo.outputPath(`comparison-panel-${viewport.width}-expanded.png`),
    );
  });
}

test('真实浏览器范围切换、JSON下载与单点图一致（接口夹具）', async ({ page }) => {
  const { panel, report } = await connect(page);
  await panel.getByText('自定义区间', { exact: true }).click();
  const start = report.points[1].as_of;
  await panel.getByRole('combobox', { name: '收益区间起点' }).selectOption(start);
  await panel.getByRole('button', { name: '应用区间', exact: true }).click();
  await expect(panel.locator('.ac-report')).toHaveAttribute('data-range-start', start);
  await expect(panel.locator('.ac-returns')).toContainText('+3.92%');
  const downloadEvent = page.waitForEvent('download');
  await panel.getByRole('button', { name: '导出 JSON', exact: true }).click();
  const download = await downloadEvent;
  const content = JSON.parse(await readFile((await download.path())!, 'utf8'));
  expect(content.report_id).toBe(report.report_id);
  expect(content.start_at).toBe(start);
  expect(content.points).toEqual(report.points.slice(1));
  await panel.getByRole('combobox', { name: '收益区间终点' }).selectOption(start);
  await panel.getByRole('button', { name: '应用区间', exact: true }).click();
  await expect(panel.locator('.ac-report')).toHaveAttribute('data-range-end', start);
  await expect(panel.locator('.ac-returns')).toContainText('0.00%');
  await expect(panel.locator('canvas')).toHaveCount(1);
});

test('中间缺日明确断线，端点收益仍保留', async ({ page }, testInfo) => {
  const { panel } = await connect(page, 'middle_gap');
  await expect(panel.getByText('区间证据不完整 · 1 个时点不可比', { exact: true })).toBeVisible();
  await expect(panel.locator('.ac-returns')).toContainText('+6.00%');
  await expect(panel.getByRole('img')).toHaveAttribute('aria-label', /1/);
  await captureComparisonViewport(
    page,
    panel.locator('.ac-chart-heading'),
    testInfo.outputPath('comparison-middle-gap.png'),
  );
});

test('末日缺失不改用上一有效日期', async ({ page }) => {
  const { panel, report } = await connect(page, 'end_gap');
  await expect(panel.locator('.ac-report')).toHaveAttribute('data-range-end', report.end_at);
  await expect(panel.locator('.ac-returns dd')).toHaveText(['—', '—', '—']);
  await expect(panel.locator('canvas')).toHaveCount(1);
});
