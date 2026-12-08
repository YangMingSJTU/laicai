import { expect, test, type Page } from '@playwright/test';
import { createCategoryTestService } from '../src/market/category.test-support';

// Explicit synthetic HTTP fixtures. No live source/database or personal watchlist writes.
async function fixtureService(page: Page) {
  const service = createCategoryTestService();
  await page.route('**/api/v1/**', async (route) => {
    const response = await service.fetch(route.request().url(), {
      method: route.request().method(),
    });
    await route.fulfill({
      status: response.status,
      contentType: 'application/json',
      body: await response.text(),
    });
  });
  return service;
}
const category = (page: Page, name: string) =>
  page
    .getByRole('navigation', { name: '市场分类' })
    .getByRole('button', { name: new RegExp(`^${name}`) });

test('合成合同 AC03：上市分类与贵金属共用收藏，全部自选仍只有一条', async ({ page }) => {
  const service = await fixtureService(page);
  await page.goto('/?page=market');
  await page.getByRole('button', { name: /^加入自选 合成黄金/ }).click();
  await expect(page.getByRole('button', { name: /^移出自选 合成黄金/ })).toBeEnabled();
  await category(page, '贵金属').click();
  await expect(page.getByRole('button', { name: /^移出自选 合成黄金/ })).toBeEnabled();
  expect([...service.saved]).toEqual(['TEST:GOLD']);
  await page.getByRole('button', { name: /^我的自选/ }).click();
  await page.getByLabel('自选分类').selectOption('all');
  await expect(
    page.getByRole('region', { name: '品种目录与自选' }).getByRole('listitem'),
  ).toHaveCount(1);
  await page.getByRole('button', { name: /^移出自选 合成黄金/ }).click();
  await expect(page.getByRole('heading', { name: '还没有自选品种' })).toBeVisible();
  await category(page, 'A股').click();
  await expect(page.getByRole('button', { name: /^加入自选 合成黄金/ })).toBeEnabled();
});

test('合成合同 AC04：同代码不同场所明确选择，不串报价或收藏', async ({ page }) => {
  await fixtureService(page);
  await page.goto('/?page=market');
  await page.getByRole('button', { name: '展开品种与自选' }).click();
  await page.getByLabel('搜索代码或名称').fill('SAME');
  await page.getByRole('button', { name: '查看 合成同码 · 上海 XSHG:SAME' }).click();
  await expect(page.getByRole('region', { name: '当前品种' })).toContainText('2.430');
  await page.getByRole('button', { name: /^加入自选 合成同码/ }).click();
  await expect(page.getByRole('button', { name: /^移出自选 合成同码/ })).toBeEnabled();
  await category(page, '港股').click();
  await expect(page.getByRole('region', { name: '当前品种' })).toContainText('XHKG:SAME');
  await expect(page.getByRole('region', { name: '当前品种' })).toContainText('9.870');
  await expect(page.getByRole('region', { name: '当前品种' })).toContainText('HKD');
  await expect(page.getByRole('button', { name: /^加入自选 合成同码/ })).toBeEnabled();
  await page.getByRole('button', { name: /^我的自选/ }).click();
  await page.getByLabel('自选分类').selectOption('all');
  await expect(page.getByRole('button', { name: '查看 合成同码 · 上海 XSHG:SAME' })).toBeVisible();
  await expect(page.getByRole('button', { name: '查看 合成同码 · 香港 XHKG:SAME' })).toHaveCount(0);
  await page.getByRole('button', { name: '查看 合成同码 · 上海 XSHG:SAME' }).click();
  await expect(category(page, 'A股')).toHaveAttribute('aria-pressed', 'true');
  await expect(page.getByRole('region', { name: '当前品种' })).toContainText('2.430');
});

test('合成合同：真实模式浏览偏好跨主导航与刷新恢复，空分类没有旧报价', async ({ page }) => {
  await fixtureService(page);
  await page.goto('/?page=market');
  await page.getByRole('button', { name: '1 年', exact: true }).click();
  await page.getByRole('button', { name: '展开来源', exact: true }).click();
  await page.getByRole('button', { name: '展开品种与自选' }).click();
  await page.getByLabel('搜索代码或名称').fill('GOLD');
  await page.getByRole('button', { name: '收起品种与自选' }).click();
  await category(page, '港股').click();
  await page.getByRole('button', { name: '1 月', exact: true }).click();
  await page.getByRole('button', { name: '查看策略规则', exact: true }).click();
  await page.getByRole('button', { name: '返回当前品种', exact: true }).click();
  await expect(category(page, '港股')).toHaveAttribute('aria-pressed', 'true');
  await page.reload();
  await expect(page.getByRole('button', { name: '1 月', exact: true })).toHaveAttribute(
    'aria-pressed',
    'true',
  );
  await category(page, 'A股').click();
  await expect(page.getByRole('button', { name: '1 年', exact: true })).toHaveAttribute(
    'aria-pressed',
    'true',
  );
  await expect(page.getByRole('button', { name: '收起来源', exact: true })).toBeVisible();
  await page.getByRole('button', { name: '展开品种与自选' }).click();
  await expect(page.getByLabel('搜索代码或名称')).toHaveValue('GOLD');
  await category(page, '美股').click();
  await expect(page.getByRole('heading', { name: '该市场尚未接入行情' })).toBeVisible();
  await expect(page.getByRole('region', { name: '当前品种' })).toHaveCount(0);
  await page.reload();
  await expect(category(page, '美股')).toHaveAttribute('aria-pressed', 'true');
  await expect(page.locator('.primary-price')).toHaveCount(0);
});

for (const viewport of [
  { width: 1440, height: 900 },
  { width: 768, height: 1024 },
  { width: 390, height: 844 },
]) {
  test(`合成合同 AC28：仅行情分类 ${viewport.width} 保留核心层级与能力边界`, async ({
    page,
  }, testInfo) => {
    const service = await fixtureService(page);
    await page.setViewportSize(viewport);
    await page.goto('/?page=market');
    await category(page, '贵金属').click();
    await expect(page.locator('.primary-price')).toContainText('2.430');
    await expect(page.getByRole('heading', { name: '仅行情' })).toBeVisible();
    await expect(page.getByText('策略观察、预测、模拟未开放')).toBeVisible();
    await expect(page.getByLabel('显示 MA5 / MA20')).toHaveCount(0);
    await expect(page.getByRole('button', { name: '查看策略规则', exact: true })).toHaveCount(0);
    await expect(page.locator('.price-chart canvas')).toBeVisible();
    expect(
      service.calls.some((call) => /observations|collection-status|research\/runs/.test(call.path)),
    ).toBe(false);
    expect(
      await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth),
    ).toBe(true);
    if (viewport.width === 1440) {
      const chartHeading = await page
        .getByRole('heading', { name: '日线走势', exact: true })
        .boundingBox();
      const capability = await page.getByRole('heading', { name: '仅行情' }).boundingBox();
      expect(chartHeading!.y + chartHeading!.height).toBeLessThan(viewport.height);
      expect(capability!.y + capability!.height).toBeLessThan(viewport.height);
    }
    await page.screenshot({
      path: testInfo.outputPath(`t23-synthetic-quote-only-${viewport.width}.png`),
      fullPage: true,
    });
  });
}
