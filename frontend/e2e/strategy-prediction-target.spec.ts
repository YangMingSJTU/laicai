import { expect, test } from '@playwright/test';
import { predictionNodeFixtures } from './prediction-node-fixtures';
const { createStrategyTestService, draftFixture } = await predictionNodeFixtures(
  () => import('../src/strategies/strategy.test-support'),
);

for (const viewport of [
  { width: 1440, height: 900 },
  { width: 1024, height: 768 },
  { width: 390, height: 844 },
]) {
  test(`明确预测目标 ${viewport.width} 同页编辑与冻结验收`, async ({ page }, testInfo) => {
    const service = createStrategyTestService([draftFixture()]);
    await page.setViewportSize(viewport);
    await page.route('**/api/v1/**', async (route) => {
      const response = await service.fetch(route.request().url(), {
        method: route.request().method(),
        body: route.request().postData(),
      });
      await route.fulfill({
        status: response.status,
        contentType: 'application/json',
        body: await response.text(),
      });
    });
    await page.goto('/?page=strategies');
    await expect(page.getByLabel('启用明确预测目标')).not.toBeChecked();
    await page.getByLabel('启用明确预测目标').check();
    await page.getByLabel('预测跨度（交易日）', { exact: true }).fill('10');
    await page.getByLabel('上涨阈值（比例）', { exact: true }).fill('0.0200');
    await page.getByRole('button', { name: '保存草稿', exact: true }).click();
    await expect(page.getByRole('button', { name: '保存草稿', exact: true })).toBeDisabled();
    await page.reload();
    await expect(page.getByLabel('上涨阈值（比例）', { exact: true })).toHaveValue('0.0200');
    await page.getByRole('button', { name: '校验已保存草稿' }).click();
    await page.getByRole('button', { name: '发布此修订' }).click();
    await expect(page.getByText(/本次同时冻结明确预测目标/)).toBeVisible();
    await page.getByLabel('我理解发布只冻结研究配置，不启动调度，也不执行交易。').check();
    await page.getByRole('button', { name: '确认发布版本' }).click();
    await expect(page.getByRole('button', { name: '启用观察调度' })).toBeAttached();
    expect(service.state.releases[0].instance.desired_state).toBe('disabled');
    const panel = page.getByRole('region', { name: '预测目标与评价口径' });
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(
      true,
    );
    await panel.screenshot({
      path: testInfo.outputPath(`prediction-target-${viewport.width}.png`),
      animations: 'disabled',
      style: '.site-header,.skip-link,.sw-save-bar-active { visibility: hidden !important; }',
    });
  });
}
