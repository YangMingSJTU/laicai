import { expect, test, type Page } from '@playwright/test';
import {
  createStrategyTestService,
  draftFixture,
  releaseFixture,
} from '../src/strategies/strategy.test-support';

async function connect(page: Page, service = createStrategyTestService()) {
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
  return service;
}

test('策略完整生命周期同页完成，发布与启用均明确确认', async ({ page }) => {
  const service = await connect(page);
  await expect(page.getByRole('navigation', { name: '主导航' }).getByRole('button')).toHaveCount(3);
  await page.getByRole('button', { name: /价格动量/ }).click();
  await page.getByRole('button', { name: '创建草稿' }).click();
  await page.getByLabel('策略名称', { exact: true }).fill('动量假设验收');
  await page.getByLabel('动量阈值', { exact: true }).fill('0.025');
  await page.getByRole('button', { name: '保存草稿', exact: true }).click();
  await expect(page.getByRole('button', { name: '校验已保存草稿' })).toBeEnabled();
  await page.reload();
  await expect(page.getByLabel('策略名称', { exact: true })).toHaveValue('动量假设验收');
  await expect(page.getByLabel('动量阈值', { exact: true })).toHaveValue('0.025');
  await page.getByRole('button', { name: '校验已保存草稿' }).click();
  await page.getByRole('button', { name: '发布此修订' }).click();
  await expect(page.getByRole('button', { name: '确认发布版本' })).toBeDisabled();
  expect(service.state.releases).toHaveLength(0);
  await page.getByLabel('我理解发布只冻结研究配置，不启动调度，也不执行交易。').check();
  await page.getByRole('button', { name: '确认发布版本' }).click();
  await expect(page.getByRole('button', { name: '启用观察调度' })).toBeVisible();
  expect(service.state.releases[0].instance.desired_state).toBe('disabled');
  await page.getByRole('button', { name: '启用观察调度' }).click();
  await page.getByLabel('我理解启用意图不等于已开始采集或交易。').check();
  await page.getByRole('button', { name: '确认启用观察' }).click();
  await expect(page.getByText('希望启用', { exact: true })).toBeVisible();
  await expect(page.getByText('前置条件未满足', { exact: true })).toBeVisible();
  await page.getByText('查看此版本的完整配置与标识').click();
  await expect(page.getByText('threshold_ratio = 0.025', { exact: false })).toBeVisible();
  const version = structuredClone(service.state.releases[0]);
  await page.getByRole('button', { name: '复制为新草稿' }).click();
  await expect.poll(() => service.state.drafts.length).toBe(2);
  await page.getByLabel('策略名称', { exact: true }).fill('独立研究副本');
  await page.getByRole('button', { name: '保存草稿', exact: true }).click();
  await expect(page.getByRole('button', { name: '保存草稿', exact: true })).toBeDisabled();
  expect(service.state.releases[0]).toEqual(version);
  expect(service.state.drafts[0].config.parameters.threshold_ratio).toBe('0.025');
  await expect(page).toHaveURL(/page=strategies/);
});

test('并发修订保留本地输入，确认重载前不覆盖编辑', async ({ page }) => {
  const service = await connect(page, createStrategyTestService([draftFixture()]));
  await page.getByLabel('策略名称', { exact: true }).fill('不能被覆盖的本地输入');
  service.state.drafts[0].revision = 2;
  service.state.drafts[0].config.name = '服务器修订的新名称';
  await page.getByRole('button', { name: '保存草稿', exact: true }).click();
  await expect(page.getByRole('heading', { name: '草稿版本发生冲突' })).toBeVisible();
  await expect(page.getByLabel('策略名称', { exact: true })).toHaveValue('不能被覆盖的本地输入');
  await page.getByRole('button', { name: '重新载入' }).click();
  await expect(page.getByLabel('策略名称', { exact: true })).toHaveValue('不能被覆盖的本地输入');
  await page.getByRole('button', { name: '放弃本地修改并载入' }).click();
  await expect(page.getByLabel('策略名称', { exact: true })).toHaveValue('服务器修订的新名称');
});

test('模板服务故障可重试，不退回示例策略或虚构业绩', async ({ page }) => {
  const service = createStrategyTestService();
  service.state.failTemplates = true;
  await connect(page, service);
  await expect(page.getByRole('heading', { name: '策略模板读取失败' })).toBeVisible();
  await expect(page.getByRole('button', { name: /双均线趋势/ })).toHaveCount(0);
  await expect(page.getByRole('heading', { name: '让每一次判断，都有依据。' })).toHaveCount(0);
  service.state.failTemplates = false;
  await page.getByRole('button', { name: '重试此区块' }).click();
  await expect(page.getByRole('button', { name: /双均线趋势/ })).toBeVisible();
  await expect(page.getByText(/累计收益|年化收益|关联账户：0/)).toHaveCount(0);
});

for (const viewport of [
  { width: 1440, height: 900 },
  { width: 1024, height: 768 },
  { width: 390, height: 844 },
]) {
  test(`策略工作区 ${viewport.width} 同页布局与截图`, async ({ page }, testInfo) => {
    const draft = draftFixture();
    draft.config.name = '宽基趋势观察';
    draft.config.hypothesis =
      '用短期与中期均价的位置关系观察宽基 ETF 趋势；震荡行情、除权除息与输入缺口可能使规则失效。';
    const release = releaseFixture(draft);
    await page.setViewportSize(viewport);
    await connect(page, createStrategyTestService([draft], [release]));
    await expect(page.getByLabel('策略名称', { exact: true })).toHaveValue('宽基趋势观察');
    await expect(page.getByRole('button', { name: '启用观察调度' })).toBeAttached();
    expect(
      await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth),
    ).toBe(true);
    await page.screenshot({
      path: testInfo.outputPath(`strategy-workspace-${viewport.width}.png`),
      fullPage: true,
      animations: 'disabled',
    });
  });
}
