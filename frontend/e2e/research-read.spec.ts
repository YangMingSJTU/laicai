import { expect, test, type Page } from '@playwright/test';
import { createPublishedTestService, publishedFixture } from '../src/market/published.test-support';
import { createTestService } from '../src/market/api.test-support';
import { captureComparisonPage } from './comparison-screenshots';

async function snapshots(page: Page, fixtures = [publishedFixture()]) {
  const service = createPublishedTestService(fixtures);
  await page.route('**/api/v1/**', async (route) => {
    const response = await service.fetch(route.request().url());
    await route.fulfill({
      status: response.status,
      contentType: 'application/json',
      body: await response.text(),
    });
  });
  return service;
}

test('未接入页面在底部如实显示自动观察阻断与空运行历史', async ({ page }) => {
  const service = createTestService();
  const calls: string[] = [];
  await page.route('**/api/v1/**', async (route) => {
    calls.push(route.request().url());
    const response = await service.fetch(route.request().url());
    await route.fulfill({
      status: response.status,
      contentType: 'application/json',
      body: await response.text(),
    });
  });
  await page.goto('/?page=market');
  const status = page.getByRole('region', { name: '自动观察运行状态' });
  await expect(status).toContainText('品种与日历待就绪');
  expect(calls.some((url) => url.includes('/research/runs'))).toBe(false);
  await status.getByRole('button', { name: '展开运行信息' }).click();
  await expect(status).toContainText('尚无运行记录');
  await expect(status).toContainText('采集是否完成以任务结果为准');
});

test('已发布快照下跌报价使用既有绿色主题，不被全局样式覆盖为上涨红色', async ({ page }) => {
  const fixture = publishedFixture();
  fixture.overview.quote.previous_close = '2.44';
  fixture.overview.quote.change = '-0.01';
  fixture.overview.quote.change_ratio = '-0.004098360655737704';
  await snapshots(page, [fixture]);
  await page.goto('/?page=market');
  const change = page.getByRole('region', { name: '当前品种' }).locator('.price-change');
  await expect(change).toContainText('-0.010');
  await expect(change).toHaveCSS('color', 'rgb(39, 118, 89)');
});

test('服务快照突出核心，观察分页和来源依据均在本页展开', async ({ page }) => {
  const service = await snapshots(page);
  await page.goto('/?page=market');
  await expect(page.getByText('工程验收夹具 · 非真实行情')).toBeVisible();
  await expect(page.getByRole('region', { name: '当前品种' })).toContainText('2.430');
  await expect(page.getByRole('img', { name: /测试夹具日线收盘价走势图/ })).toBeVisible();
  await expect(page.getByRole('complementary', { name: '当前策略观察' })).toContainText('偏多');
  await page.getByRole('link', { name: '策略观察', exact: true }).click();
  await expect(page).toHaveURL(/#real-observations$/);
  await page.getByRole('button', { name: '展开依据', exact: true }).first().click();
  await expect(page.getByRole('table')).toBeVisible();
  await page.getByRole('button', { name: '再加载 20 条观察' }).click();
  await expect(page.getByRole('button', { name: /展开依据|收起依据/ })).toHaveCount(23);
  await page.getByRole('button', { name: '展开来源' }).click();
  await expect(page.getByText('来源未提供')).toBeVisible();
  const calls = service.calls.filter((url) => /\/(bars|observations)$/.test(url.pathname));
  expect(new Set(calls.map((url) => url.searchParams.get('view_context'))).size).toBe(1);
  expect(calls.some((url) => url.searchParams.has('cursor'))).toBe(true);
});

test('曲线独立失败可重试，切换区间保留服务器上下文', async ({ page }) => {
  const service = await snapshots(page);
  service.state.failBars = true;
  await page.goto('/?page=market');
  await expect(page.getByRole('heading', { name: '日线走势读取失败' })).toBeVisible();
  await expect(page.getByRole('region', { name: '当前品种' })).toContainText('2.430');
  const overviewCount = service.calls.filter((url) => url.pathname.endsWith('/overview')).length;
  service.state.failBars = false;
  await page
    .getByRole('region', { name: '日线走势' })
    .getByRole('button', { name: '重试此区块' })
    .click();
  await expect(page.getByRole('img', { name: /测试夹具日线收盘价走势图/ })).toBeVisible();
  await page.getByRole('button', { name: '1 年', exact: true }).click();
  await expect
    .poll(() =>
      service.calls
        .filter((url) => url.pathname.endsWith('/bars'))
        .at(-1)
        ?.searchParams.get('interval'),
    )
    .toBe('1y');
  expect(service.calls.filter((url) => url.pathname.endsWith('/overview'))).toHaveLength(
    overviewCount,
  );
});

test('已发布行情的运行状态局部失败，不遮住报价和观察且可独立重试', async ({ page }) => {
  const service = await snapshots(page);
  service.state.failCollection = true;
  service.state.failRuns = true;
  await page.goto('/?page=market');
  const quote = page.getByRole('region', { name: '当前品种' });
  const status = page.getByRole('region', { name: '自动观察运行状态' });
  await expect(quote).toContainText('2.430');
  await expect(page.getByRole('img', { name: /测试夹具日线收盘价走势图/ })).toBeVisible();
  await expect(status.getByRole('button', { name: '重试运行状态' })).toBeVisible();
  await status.getByRole('button', { name: '展开运行信息' }).click();
  await expect(status.getByRole('button', { name: '重试任务记录' })).toBeVisible();
  await expect(status).not.toContainText('尚无运行记录');
  const overviewCount = service.calls.filter((url) => url.pathname.endsWith('/overview')).length;
  service.state.failCollection = false;
  service.state.failRuns = false;
  await status.getByRole('button', { name: '重试运行状态' }).click();
  await status.getByRole('button', { name: '重试任务记录' }).click();
  await expect(status).toContainText('品种与日历待就绪');
  await expect(status).toContainText('尚无运行记录');
  expect(service.calls.filter((url) => url.pathname.endsWith('/overview'))).toHaveLength(
    overviewCount,
  );
  await expect(quote).toContainText('2.430');
});

test('行情刷新失败保留带日期的快照，来源引用在同页安全展开', async ({ page }) => {
  const service = await snapshots(page);
  await page.goto('/?page=market');
  await expect(page.getByRole('img', { name: /测试夹具日线收盘价走势图/ })).toBeVisible();
  await page.getByRole('button', { name: '展开依据', exact: true }).first().click();
  service.state.failOverview = true;
  await page.getByRole('button', { name: '刷新品种', exact: true }).click();
  await expect(page.getByText('刷新失败，保留已发布快照')).toBeVisible();
  await expect(page.getByRole('region', { name: '当前品种' })).toContainText('尚未确认有无更新');
  await expect(page.getByRole('region', { name: '当前品种' })).toContainText('2.430');
  await expect(page.getByRole('button', { name: '收起依据', exact: true })).toBeVisible();
  await expect(page.getByText('真实行情还没有就绪')).toHaveCount(0);
  await expect(page.locator('.site-footer')).not.toContainText('真实数据尚未接入');
  await page.getByRole('button', { name: '展开来源' }).click();
  const source = page.getByRole('region', { name: '数据来源与版本' });
  const reference = source.getByRole('link', { name: 'https://example.org/data/daily-bars' });
  await expect(reference).toHaveAttribute('href', 'https://example.org/data/daily-bars');
  await expect(reference).toHaveAttribute('rel', 'noopener noreferrer');
  await expect(source).toContainText('TEST:calendar-audit-v1');
  service.state.failOverview = false;
  await page.getByRole('button', { name: '重试行情刷新' }).click();
  await expect(page.getByText('刷新失败，保留已发布快照')).toHaveCount(0);
  await expect(page.getByRole('region', { name: '当前品种' })).toContainText('2.430');
});

for (const viewport of [
  { width: 1440, height: 900 },
  { width: 1024, height: 768 },
  { width: 390, height: 844 },
]) {
  test(`快照读取 ${viewport.width} 无横向溢出且保留同页内容`, async ({ page }, testInfo) => {
    await snapshots(page);
    await page.setViewportSize(viewport);
    await page.goto('/?page=market');
    await expect(page.getByRole('img', { name: /测试夹具日线收盘价走势图/ })).toBeVisible();
    await expect(page.getByRole('heading', { name: '策略观察记录' })).toBeAttached();
    expect(
      await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth),
    ).toBe(true);
    await captureComparisonPage(page, testInfo.outputPath(`snapshot-${viewport.width}.png`));
    await page.getByRole('button', { name: '展开来源' }).click();
    await expect(
      page.getByRole('link', { name: 'https://example.org/data/daily-bars' }),
    ).toBeVisible();
    expect(
      await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth),
    ).toBe(true);
    await captureComparisonPage(
      page,
      testInfo.outputPath(`snapshot-${viewport.width}-sources.png`),
    );
  });
}
