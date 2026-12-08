import { expect, test, type Page } from '@playwright/test';
import { createTestService, TEST_INSTRUMENT } from '../src/market/api.test-support';

// Explicit HTTP fixtures isolate interaction/error regressions. These are not live-data acceptance.
async function fixtureService(page: Page) {
  const service = createTestService();
  const state = {
    watchlistUnavailable: false,
    profileUnavailable: false,
    connectionFailure: false,
  };
  await page.route('**/api/v1/**', async (route) => {
    const path = new URL(route.request().url()).pathname;
    if (state.connectionFailure) {
      await route.abort('connectionrefused');
      return;
    }
    if (
      (state.watchlistUnavailable && path.includes('/watchlist')) ||
      (state.profileUnavailable && path.endsWith('/profile'))
    ) {
      await route.fulfill({
        status: 503,
        contentType: 'application/json',
        body: JSON.stringify({
          detail: { code: 'TEST_UNAVAILABLE', message: 'private diagnostic must not be displayed' },
        }),
      });
      return;
    }
    const response = await service.fetch(route.request().url(), {
      method: route.request().method(),
    });
    await route.fulfill({
      status: response.status,
      contentType: 'application/json',
      body: await response.text(),
    });
  });
  return state;
}

test('真实模式默认请求目录和各资料区块，显示标准身份而不混入示例价格', async ({ page }) => {
  await fixtureService(page);
  const calls: string[] = [];
  page.on('request', (request) => {
    if (request.url().includes('/api/v1/')) calls.push(request.url());
  });
  await page.goto('/?page=market');
  await expect(
    page.getByRole('heading', { name: TEST_INSTRUMENT.name, exact: true }),
  ).toBeVisible();
  await expect(page.getByRole('heading', { name: '真实行情还没有就绪' })).toBeVisible();
  await expect(page.getByRole('heading', { name: '日线走势尚未接入' })).toBeVisible();
  for (const endpoint of ['overview', 'bars', 'profile', 'distributions', 'observations'])
    expect(calls.some((url) => new URL(url).pathname.endsWith(`/${endpoint}`))).toBe(true);
  expect(calls.some((url) => url.includes('view_context=test-context'))).toBe(true);
  await expect(page.getByRole('region', { name: '当前品种' })).toContainText('XSHG:510300');
  await expect(page.getByRole('region', { name: '当前品种' })).toContainText('CNY');
  await expect(page.locator('.primary-price')).toHaveCount(0);
  await expect(page.getByLabel('预览品种')).toHaveCount(0);
  await page.getByRole('link', { name: '收益分配', exact: true }).click();
  await expect(page).toHaveURL(/#real-distributions$/);
  await expect(page.getByRole('heading', { name: '分配记录尚未接入' })).toBeVisible();
});

test('自选通过服务保存，刷新保留，移除当前品种不改变详情上下文', async ({ page }) => {
  await fixtureService(page);
  await page.goto('/?page=market');
  await page.getByRole('button', { name: /^加入自选/ }).click();
  await expect(page.getByRole('button', { name: /^移出自选/ })).toBeEnabled();
  await page.reload();
  await expect(page.getByRole('button', { name: /^移出自选/ })).toBeEnabled();
  await page.getByRole('button', { name: /^我的自选/ }).click();
  await page.getByRole('button', { name: /^移出自选/ }).focus();
  await page.keyboard.press('Enter');
  await expect(page.getByRole('heading', { name: '还没有自选品种' })).toBeVisible();
  await expect(
    page.getByRole('heading', { name: TEST_INSTRUMENT.name, exact: true }),
  ).toBeVisible();
  await page.getByRole('button', { name: '查看策略规则', exact: true }).click();
  await expect(page.getByText('示例股份')).toHaveCount(0);
  await page.getByRole('button', { name: '返回当前品种', exact: true }).click();
  await expect(page.getByRole('button', { name: /^我的自选/ })).toHaveAttribute(
    'aria-pressed',
    'true',
  );
  await expect(
    page.getByRole('heading', { name: TEST_INSTRUMENT.name, exact: true }),
  ).toBeVisible();
});

test('搜索代码和空结果均在本页处理，不改写当前观察品种', async ({ page }) => {
  await fixtureService(page);
  await page.goto('/?page=market');
  await page.getByRole('button', { name: '展开品种与自选' }).click();
  const input = page.getByLabel('搜索代码或名称');
  await input.fill('不存在');
  await expect(page.getByRole('heading', { name: '没有匹配的品种' })).toBeVisible();
  await expect(
    page.getByRole('heading', { name: TEST_INSTRUMENT.name, exact: true }),
  ).toBeVisible();
  await input.fill('510300');
  await expect(page.getByRole('button', { name: /^查看 测试/ })).toBeVisible();
  await input.fill('');
  await expect(page.getByRole('button', { name: /^查看 测试/ })).toBeVisible();
});

test('保存请求未完成时查看品种仍保持写入锁，确认后才恢复星标', async ({ page }) => {
  await fixtureService(page);
  let finish: () => void = () => {};
  const gate = new Promise<void>((resolve) => {
    finish = resolve;
  });
  let writes = 0;
  await page.route('**/api/v1/watchlist/*', async (route) => {
    if (route.request().method() === 'PUT') {
      writes += 1;
      await gate;
    }
    await route.fallback();
  });
  await page.goto('/?page=market');
  const star = page.getByRole('button', { name: /^加入自选/ });
  await star.click();
  await expect.poll(() => writes).toBe(1);
  await expect(star).toBeDisabled();
  await page.getByRole('button', { name: '展开品种与自选' }).click();
  await page.getByRole('button', { name: /^查看 测试/ }).click();
  await expect(star).toBeDisabled();
  await expect(page.getByText(/正在保存 XSHG:510300/)).toBeVisible();
  await page.getByRole('button', { name: '预览设置' }).click();
  await page.getByLabel('数据模式').selectOption('demo');
  await page.getByLabel('数据模式').selectOption('real');
  await expect(star).toBeDisabled();
  await expect(page.getByText(/正在保存 XSHG:510300/)).toBeVisible();
  expect(writes).toBe(1);
  finish();
  await expect(page.getByRole('button', { name: /^移出自选/ })).toBeEnabled();
  await expect(page.getByText(/XSHG:510300 · 已加入自选/)).toBeVisible();
});

test('数据库不可用时自选显示读取失败，修复后可重试而非伪造空列表', async ({ page }) => {
  const state = await fixtureService(page);
  state.watchlistUnavailable = true;
  await page.goto('/?page=market');
  await expect(page.getByRole('heading', { name: '自选状态暂不可用' })).toBeVisible();
  await expect(page.getByRole('button', { name: /^自选状态待确认/ })).toBeDisabled();
  await page.getByRole('button', { name: /^我的自选/ }).click();
  await expect(page.getByRole('heading', { name: '自选列表读取失败' })).toBeVisible();
  await expect(page.getByRole('heading', { name: '还没有自选品种' })).toHaveCount(0);
  await expect(page.getByText(/private diagnostic/)).toHaveCount(0);
  state.watchlistUnavailable = false;
  await page
    .getByRole('region', { name: '品种目录与自选' })
    .getByRole('button', { name: '重试此区块' })
    .click();
  await expect(page.getByRole('heading', { name: '还没有自选品种' })).toBeVisible();
});

test('资料局部失败不影响其它区块，连接中断不会假装行情未接入', async ({ page }) => {
  const state = await fixtureService(page);
  state.profileUnavailable = true;
  await page.goto('/?page=market');
  await expect(page.getByRole('heading', { name: '基金资料读取失败' })).toBeVisible();
  await expect(page.getByRole('heading', { name: '分配记录尚未接入' })).toBeAttached();
  state.profileUnavailable = false;
  await page
    .getByRole('region', { name: '基金资料' })
    .getByRole('button', { name: '重试此区块' })
    .click();
  await expect(page.getByRole('heading', { name: '基金资料尚未接入' })).toBeVisible();
  state.connectionFailure = true;
  await page.reload();
  await expect(page.getByRole('heading', { name: '品种目录读取失败' })).toBeVisible();
  await expect(page.getByText(/服务连接失败/).first()).toBeVisible();
  await expect(page.getByRole('heading', { name: '真实行情还没有就绪' })).toHaveCount(0);
});

for (const viewport of [
  { width: 1440, height: 900 },
  { width: 390, height: 844 },
]) {
  test(`目录自选视口 ${viewport.width} 可用且无横向溢出`, async ({ page }, testInfo) => {
    await fixtureService(page);
    await page.setViewportSize(viewport);
    await page.goto('/?page=market');
    await expect(page.getByRole('button', { name: /^加入自选/ })).toBeEnabled();
    await expect(page.getByRole('heading', { name: '日线走势尚未接入' })).toBeAttached();
    expect(
      await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth),
    ).toBe(true);
    const star = await page.getByRole('button', { name: /^加入自选/ }).boundingBox();
    expect(star!.height).toBeGreaterThanOrEqual(44);
    expect(star!.width).toBeGreaterThanOrEqual(44);
    await page.screenshot({
      path: testInfo.outputPath(`catalog-${viewport.width}.png`),
      fullPage: true,
      animations: 'disabled',
    });
  });
}
