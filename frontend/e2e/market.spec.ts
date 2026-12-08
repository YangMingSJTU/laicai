import { openAdvancedTools } from './advanced-tools';
import { expect, test, type Page } from '@playwright/test';
import { createTestService } from '../src/market/api.test-support';

test.beforeEach(async ({ page }) => {
  // These 12 preview regressions deliberately exercise the fixed demo, not the default service.
  await page.addInitScript(() => sessionStorage.setItem('laicai.mode', '"demo"'));
  const service = createTestService();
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
});

async function openMarket(page: Page) {
  await page.goto('/?page=market');
  await expect(page.getByRole('heading', { name: '示例股份', exact: true })).toBeVisible();
  await expect(page.getByRole('img', { name: /演示日线收盘价走势图/ })).toBeVisible();
}

async function changeScenario(page: Page, scenario: string) {
  await page.getByRole('button', { name: '预览设置', exact: true }).click();
  await page.getByLabel('演示状态').selectOption(scenario);
}

test('核心区和同页资料均可访问，默认不是折叠空标题', async ({ page }) => {
  const errors: string[] = [];
  page.on('pageerror', (error) => errors.push(error.message));
  await openMarket(page);
  await expect(page.locator('.primary-price')).toContainText('42.60');
  await expect(page.locator('.core-metrics')).toContainText('股息率 TTM');
  await expect(page.locator('.strategy-card')).toBeVisible();
  await page
    .getByRole('navigation', { name: '本页内容' })
    .getByRole('link', { name: '分红记录' })
    .click();
  await expect(page).toHaveURL(/#distributions$/);
  await expect(page.locator('#distributions .record-row')).toHaveCount(2);
  await expect(page.locator('#profile')).toBeAttached();
  await expect(page.locator('#observations')).toBeAttached();
  await expect(page.getByRole('dialog')).toHaveCount(0);
  expect(errors).toEqual([]);
});

test('原地追加分页与输入依据保留阅读位置和键盘焦点', async ({ page }) => {
  await openMarket(page);
  await page
    .getByRole('navigation', { name: '本页内容' })
    .getByRole('link', { name: '分红记录' })
    .click();
  await expect(page.locator('#distributions .record-row')).toHaveCount(2);
  const more = page.getByRole('button', { name: /展开.*分红记录/ });
  await more.click();
  await expect(page.locator('#distributions .record-row')).toHaveCount(22);
  expect(await page.evaluate(() => window.scrollY)).toBeGreaterThan(100);
  await page
    .getByRole('navigation', { name: '本页内容' })
    .getByRole('link', { name: '观察记录', exact: true })
    .click();
  await expect(page.locator('#observations .observation-group')).toHaveCount(3);
  const evidence = page.getByRole('button', { name: '查看依据', exact: true }).first();
  await evidence.click();
  await expect(page.locator('.observation-detail')).toHaveCount(1);
  await expect(page.getByRole('button', { name: '收起依据', exact: true })).toBeFocused();
  await page.getByRole('button', { name: '收起依据', exact: true }).click();
  await expect(page.locator('.observation-detail')).toHaveCount(0);
  await expect(evidence).toBeFocused();
  await page.getByRole('button', { name: /展开更多观察记录/ }).click();
  await expect(page.locator('#observations .observation-group')).toHaveCount(23);
});

test('区间和展开状态跨策略导航与刷新保留', async ({ page }) => {
  await openMarket(page);
  await page.getByRole('button', { name: '1 年', exact: true }).click();
  await page.getByRole('button', { name: '均线', exact: true }).click();
  await page.getByRole('button', { name: '展开完整简介', exact: true }).click();
  await page.getByRole('button', { name: '查看策略', exact: true }).click();
  await expect(page.getByRole('heading', { name: '让每一次判断，都有依据。' })).toBeVisible();
  await page.getByRole('button', { name: /返回 示例股份 行情/ }).click();
  await expect(page.getByRole('button', { name: '1 年', exact: true })).toHaveAttribute(
    'aria-pressed',
    'true',
  );
  await expect(page.getByRole('button', { name: '收起完整简介', exact: true })).toBeVisible();
  await page.reload();
  await expect(page.getByRole('button', { name: '均线', exact: true })).toHaveAttribute(
    'aria-pressed',
    'true',
  );
  await expect(page.getByRole('button', { name: '收起完整简介', exact: true })).toBeAttached();
});

test('ETF 字段与真实未接入态不会串用个股示例', async ({ page }) => {
  await openMarket(page);
  await page.getByLabel('预览品种').selectOption('demo-etf');
  await expect(page.getByRole('heading', { name: '宽基 ETF 示例', exact: true })).toBeVisible();
  await expect(page.locator('.core-metrics')).not.toContainText('市盈率');
  await expect(page.locator('.core-metrics')).toContainText('基金规模');
  await page.locator('#distributions').scrollIntoViewIfNeeded();
  await expect(page.locator('#distributions')).toContainText('分配覆盖尚未验证');
  await expect(page.locator('#distributions .record-row')).toHaveCount(0);
  await page.getByRole('button', { name: '预览设置', exact: true }).click();
  await page.getByLabel('数据模式').selectOption('real');
  await expect(page.getByRole('heading', { name: '真实行情还没有就绪' })).toBeVisible();
  await expect(page.locator('.primary-price')).toHaveCount(0);
  await expect(page.getByRole('img', { name: /演示日线/ })).toHaveCount(0);
});

test('局部失败只重试本区块，其他资料仍可阅读', async ({ page }) => {
  await openMarket(page);
  await changeScenario(page, 'error');
  await page.locator('#distributions').scrollIntoViewIfNeeded();
  await expect(page.getByRole('heading', { name: '分红资料暂时无法获取' })).toBeVisible();
  await expect(page.locator('.primary-price')).toContainText('42.60');
  await page.getByRole('button', { name: '重试此区块', exact: true }).click();
  await expect(page.locator('#distributions .record-row')).toHaveCount(2);
  await expect(page.getByRole('heading', { name: '分红资料暂时无法获取' })).toHaveCount(0);
});

test('过期观察显式标记，模拟盘不显示虚假收益', async ({ page }) => {
  await openMarket(page);
  await changeScenario(page, 'stale');
  await expect(page.locator('.quality-banner')).toContainText('最新观察尚未生成');
  await expect(page.locator('.strategy-meta')).toContainText('2026-09-14');
  await openAdvancedTools(page);
  await page
    .getByRole('navigation', { name: '主导航' })
    .getByRole('button', { name: '模拟盘', exact: true })
    .click();
  await expect(page.getByRole('heading', { name: '模拟盘正在等待前置能力' })).toBeVisible();
  await expect(page.getByRole('button', { name: '创建账户' })).toHaveCount(0);
  await expect(page.locator('.simulation-empty')).not.toContainText('100,000');
});

test('加载、无分红与样本不足各有明确含义', async ({ page }, testInfo) => {
  await openMarket(page);
  await changeScenario(page, 'loading');
  await expect(page.getByLabel('行情加载中', { exact: true })).toBeVisible();
  await expect(page.locator('.primary-price')).not.toContainText('42.60');
  await page.screenshot({ path: testInfo.outputPath('loading.png'), animations: 'disabled' });
  await page.getByLabel('演示状态').selectOption('empty');
  await page.locator('#distributions').scrollIntoViewIfNeeded();
  await expect(page.getByRole('heading', { name: '覆盖期内没有现金分红' })).toBeVisible();
  await expect(page.locator('#distributions')).toContainText('0.00%');
  await expect(page.locator('#distributions .record-row')).toHaveCount(0);
  await page.screenshot({ path: testInfo.outputPath('empty.png'), animations: 'disabled' });
  await page.getByLabel('演示状态').selectOption('insufficient');
  await page.locator('.strategy-card').scrollIntoViewIfNeeded();
  await expect(page.locator('.strategy-card')).toContainText('暂无判断');
  await page.locator('#observations').scrollIntoViewIfNeeded();
  await expect(page.getByRole('heading', { name: '有效样本不足 20 条' })).toBeVisible();
});

test('快速切换品种和区间不混用迟到的演示响应', async ({ page }) => {
  await openMarket(page);
  await page.getByLabel('预览品种').selectOption('demo-etf');
  await page.getByRole('button', { name: '1 年', exact: true }).click();
  await page.getByLabel('预览品种').selectOption('demo-stock');
  await page.getByLabel('预览品种').selectOption('demo-etf');
  await expect(page.locator('.primary-price')).toContainText('4.260');
  await expect(page.locator('.core-metrics')).not.toContainText('总市值');
  await expect(page.getByRole('img', { name: /最后收盘价 4.260 元/ })).toBeVisible();
  await page.locator('#profile').scrollIntoViewIfNeeded();
  await expect(page.getByRole('heading', { name: '基金概览', exact: true })).toBeVisible();
});

test('直接进入策略页后返回，隐藏图表不按零尺寸初始化', async ({ page }) => {
  const errors: string[] = [];
  page.on('console', (message) => {
    if (/DOM width|DOM height|already been initialized/.test(message.text()))
      errors.push(message.text());
  });
  await page.goto('/?page=strategies');
  await expect(page.getByRole('heading', { name: '让每一次判断，都有依据。' })).toBeVisible();
  await page.getByRole('button', { name: /返回 示例股份 行情/ }).click();
  await expect(page.locator('.price-chart canvas')).toHaveCount(1);
  await expect(page.getByRole('img', { name: /演示日线收盘价走势图/ })).toBeVisible();
  expect(errors).toEqual([]);
});

for (const viewport of [
  { width: 1440, height: 900 },
  { width: 1024, height: 768 },
  { width: 390, height: 844 },
]) {
  test(`视口 ${viewport.width}×${viewport.height} 无横向溢出并保存完整页面`, async ({
    page,
  }, testInfo) => {
    await page.setViewportSize(viewport);
    await openMarket(page);
    await page.locator('#profile').scrollIntoViewIfNeeded();
    await expect(page.getByRole('button', { name: '展开完整简介', exact: true })).toBeVisible();
    await page.locator('#distributions').scrollIntoViewIfNeeded();
    await expect(page.locator('#distributions .record-row')).toHaveCount(2);
    await page.locator('#sources').scrollIntoViewIfNeeded();
    await expect(page.locator('#observations .observation-group')).toHaveCount(3);
    await page.evaluate(() => window.scrollTo({ top: 0, behavior: 'instant' }));
    await expect(page.getByRole('link', { name: '走势与策略', exact: true })).toHaveAttribute(
      'aria-current',
      'location',
    );
    expect(
      await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth),
    ).toBe(true);
    await page.screenshot({
      path: testInfo.outputPath(`market-${viewport.width}.png`),
      fullPage: true,
      animations: 'disabled',
    });
    if (viewport.width === 1440) {
      const card = await page.locator('.strategy-card').boundingBox();
      expect(card!.y + card!.height).toBeLessThanOrEqual(viewport.height);
    }
    if (viewport.width === 390) {
      const actions = await page.locator('.header-actions').boundingBox();
      const selector = await page.getByLabel('预览品种').boundingBox();
      expect(actions!.y + actions!.height).toBeLessThanOrEqual(selector!.y);
      const settings = await page
        .getByRole('button', { name: '预览设置', exact: true })
        .boundingBox();
      expect(settings!.height).toBeGreaterThanOrEqual(44);
      expect(settings!.width).toBeGreaterThanOrEqual(44);
    }
  });
}
