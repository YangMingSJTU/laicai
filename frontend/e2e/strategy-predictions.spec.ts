import { expect, test, type Page } from '@playwright/test';
import { predictionNodeFixtures } from './prediction-node-fixtures';
const { createPredictionTestService } = await predictionNodeFixtures(
  () => import('../src/strategies/prediction.test-support'),
);
async function connect(page: Page, service = createPredictionTestService()) {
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
  await expect(
    page.getByRole('region', { name: '预测记录与评价' }).getByText('52.38%'),
  ).toBeAttached();
  return service;
}
test('同快照分页、旧评估展开与正式回填隔离', async ({ page }) => {
  const service = await connect(page);
  const panel = page.getByRole('region', { name: '预测记录与评价' });
  await panel.getByRole('button', { name: '再读取 20 条预测记录' }).click();
  await expect(panel.getByRole('article')).toHaveCount(25);
  expect(service.calls.find((item) => item.cursor === 'opaque-next')?.context).toContain(
    ':formal:1',
  );
  const row = panel.getByRole('article', { name: '预测记录 prediction-5', exact: true });
  await row.getByText('展开解释、时点与来源').click();
  await row.getByText('查看评估修订记录').click();
  await row.getByRole('button', { name: '再读取 20 条评估修订' }).click();
  await expect(row.getByText('评估 v1 · 已评估 · 未命中')).toBeVisible();
  await expect(row.getByText('评估 v2 · 已评估 · 命中')).toBeVisible();
  const downloadPromise = page.waitForEvent('download');
  await row.getByRole('button', { name: '下载本条 JSON' }).click();
  expect((await downloadPromise).suggestedFilename()).toBe('prediction-prediction-5.json');
  await panel.getByRole('tab', { name: '历史回填' }).click();
  await expect(panel.getByRole('article')).toHaveCount(1);
  await expect(panel.getByText('100.00%')).toBeVisible();
  await expect(panel.getByText('52.38%')).toHaveCount(0);
});
test('合成合同：读取许可后导出被拒绝不触发下载，服务故障不退示例', async ({ page }) => {
  const service = await connect(page);
  service.state.exportAllowed = false;
  let downloads = 0;
  page.on('download', () => downloads++);
  const row = page.getByRole('article', { name: '预测记录 prediction-5', exact: true });
  await row.getByText('展开解释、时点与来源').click();
  await row.getByRole('button', { name: '下载本条 CSV' }).click();
  await expect(row.getByRole('heading', { name: '预测记录导出未完成' })).toBeVisible();
  expect(downloads).toBe(0);
  service.state.failFirst = true;
  await page.getByRole('button', { name: '刷新整个预测记录区' }).click();
  await expect(page.getByRole('heading', { name: '预测记录读取失败' })).toBeVisible();
  await expect(
    page.getByRole('region', { name: '预测记录与评价' }).getByText('52.38%'),
  ).toHaveCount(0);
});
test('合成合同：未获导出许可先禁用按钮，来源与门禁快照同页展开', async ({ page }) => {
  const service = createPredictionTestService();
  service.rows[4].export_permission = {
    allowed: false,
    reason_code: 'DERIVED_EXPORT_NOT_ALLOWED',
  };
  service.state.issuance = {
    status: 'blocked',
    reason_code: 'RESEARCH_DISABLED',
    checked_at: '2026-09-16T17:00:00+08:00',
  };
  let downloads = 0;
  page.on('download', () => downloads++);
  await connect(page, service);
  const panel = page.getByRole('region', { name: '预测记录与评价' });
  const row = panel.getByRole('article', { name: '预测记录 prediction-5', exact: true });
  expect(service.rows.every((item) => item.use_review === null)).toBe(true);
  const readsBeforeExpansion = service.calls.length;
  await row.getByText('展开解释、时点与来源').click();
  await expect(row.getByText('合成夹具：未绑定真实用途复核', { exact: true })).toBeVisible();
  expect(service.calls).toHaveLength(readsBeforeExpansion);
  await expect(row.getByRole('button', { name: '下载本条 JSON' })).toBeDisabled();
  await expect(row.getByRole('button', { name: '下载本条 CSV' })).toBeDisabled();
  await expect(row.getByText(/不会通过下载试探权限/)).toBeVisible();
  await expect(
    row.getByLabel('预测来源审核引用').getByText('发行输入 · synthetic-prediction-source'),
  ).toBeVisible();
  const gate = panel.getByLabel('当前发行门禁快照');
  await gate.getByText('发行门禁检查时点与原因').click();
  await expect(gate.getByText(/2026-09-16 09:00 UTC/)).toBeVisible();
  await expect(gate.getByText(/该品种仅开放行情/)).toBeVisible();
  await expect(panel.getByText(/统计快照 2026-09-16 08:00 UTC/)).toBeVisible();
  await expect(panel.getByText('52.38%')).toBeVisible();
  expect(downloads).toBe(0);
  expect(service.calls.some((call) => call.path.endsWith('/export'))).toBe(false);
});
for (const viewport of [
  { width: 1440, height: 900 },
  { width: 1024, height: 768 },
  { width: 390, height: 844 },
]) {
  test(`预测评价 ${viewport.width} 核心统计与同页详情`, async ({ page }, testInfo) => {
    await page.setViewportSize(viewport);
    await connect(page);
    const panel = page.getByRole('region', { name: '预测记录与评价' });
    for (const scope of ['正式预测', '历史回填'] as const) {
      await panel.getByRole('tab', { name: scope }).click();
      const summary = panel.getByLabel('完整预测快照统计');
      await expect(summary).toContainText(scope === '正式预测' ? '52.38%' : '100.00%');
      await expect(summary.locator('dt')).toHaveCount(5);
      await panel.evaluate((element) => {
        element.scrollIntoView({ block: 'start' });
        window.scrollBy(0, -120);
      });
      const bounds = await panel.evaluate((element) => {
        const heading = element.querySelector('h2')!.getBoundingClientRect();
        const header = document.querySelector('.site-header')!.getBoundingClientRect();
        const boundary = element.querySelector('.pr-boundary')!.getBoundingClientRect();
        const summary = element.querySelector('.pr-summary')!.getBoundingClientRect();
        return {
          headingTop: heading.top,
          headerBottom: header.bottom,
          boundaryBottom: boundary.bottom,
          summaryTop: summary.top,
          metricsBottom: Math.max(
            ...Array.from(
              element.querySelectorAll('.pr-summary dt, .pr-summary dd, .pr-summary small'),
            ).map((metric) => metric.getBoundingClientRect().bottom),
          ),
          viewportHeight: innerHeight,
          overflow: document.documentElement.scrollWidth > innerWidth,
        };
      });
      expect(bounds.headingTop).toBeGreaterThanOrEqual(bounds.headerBottom);
      expect(bounds.boundaryBottom).toBeLessThanOrEqual(bounds.summaryTop);
      expect(bounds.metricsBottom).toBeLessThanOrEqual(bounds.viewportHeight);
      expect(bounds.overflow).toBe(false);
      await expect(panel.getByText('合成夹具预测 · 非真实市场结果')).toBeVisible();
      await expect(panel.getByText('仅验证预测与评价链路，不计入真实正式预测业绩。')).toBeVisible();
      await expect(panel.getByText(/此处没有未来价格曲线、盈利概率或保证/)).toBeVisible();
      await expect(panel.getByText(/不自动推断统计显著性/)).toBeVisible();
      if (scope === '历史回填')
        await expect(
          panel.getByText('历史回填研究 · 与正式预测严格分开，不作为当时真实发出的判断。'),
        ).toBeVisible();
      await testInfo.attach(`prediction-summary-bounds-${scope}`, {
        body: JSON.stringify(bounds),
        contentType: 'application/json',
      });
      await page.screenshot({
        path: testInfo.outputPath(`prediction-summary-${viewport.width}-${scope}.png`),
        animations: 'disabled',
      });
    }
    await panel.getByRole('tab', { name: '正式预测' }).click();
    const first = panel.getByRole('article', { name: '预测记录 prediction-1', exact: true });
    await first.getByText('展开解释、时点与来源').click();
    await expect(first.getByText('2026-09-01 07:00 UTC', { exact: true })).toBeVisible();
  });
}
