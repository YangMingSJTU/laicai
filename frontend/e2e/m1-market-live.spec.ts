import { expect, test } from '@playwright/test';
import { resolve } from 'node:path';

test.skip(process.env.LAICAI_M1_LIVE_E2E !== '1', 'Enable only for read-only M1 live acceptance');

for (const [name, viewport] of [
  ['desktop', { width: 1440, height: 900 }],
  ['tablet', { width: 1024, height: 900 }],
  ['mobile', { width: 390, height: 844 }],
] as const) {
  test(`真实 ETF 同页观察与运行状态 · ${name}`, async ({ page, request }) => {
    const overviewResponse = await request.get('/api/v1/instruments/XSHG:510300/overview');
    expect(overviewResponse.ok()).toBe(true);
    const overview = await overviewResponse.json();
    expect(overview.data_mode).toBe('real');
    expect(overview.instrument.verification_status).toBe('verified');
    expect(overview.quote.source_id).toContain('baostock');
    expect(overview.strategy.ma5).not.toBeNull();
    expect(overview.strategy.ma20).not.toBeNull();

    const errors: string[] = [];
    const writes: string[] = [];
    page.on('pageerror', (error) => errors.push(error.message));
    await page.route('**/api/v1/**', async (route) => {
      if (route.request().method() !== 'GET') {
        writes.push(`${route.request().method()} ${route.request().url()}`);
        await route.abort();
        return;
      }
      await route.continue();
    });
    await page.setViewportSize(viewport);
    await page.addInitScript(() => sessionStorage.setItem('laicai.mode', '"real"'));
    await page.goto('/?page=market');
    await expect(
      page.getByRole('heading', { name: overview.instrument.name, exact: true }),
    ).toBeVisible();
    const quote = page.getByRole('region', { name: '当前品种' });
    await expect(quote).toContainText(overview.quote.trading_date);
    if (Number(overview.quote.change) < 0) {
      await expect(quote.locator('.price-change')).toHaveCSS('color', 'rgb(39, 118, 89)');
    }
    await expect(page.getByRole('img', { name: /已发布快照日线收盘价走势图/ })).toBeVisible();
    if (name === 'desktop') {
      for (const element of [
        quote.locator('.primary-price strong'),
        page.getByRole('heading', { name: '日线走势', exact: true }),
        page
          .getByRole('complementary', { name: '当前策略观察' })
          .getByRole('heading', { name: /中性|偏多|样本不足/ }),
      ]) {
        const box = await element.boundingBox();
        expect(box).not.toBeNull();
        expect(box!.y).toBeGreaterThanOrEqual(0);
        expect(box!.y + box!.height).toBeLessThanOrEqual(900);
      }
      const catalog = await page.getByRole('region', { name: '品种目录与自选' }).boundingBox();
      expect(catalog!.height).toBeLessThanOrEqual(90);
      await page.screenshot({
        path: resolve('..', 'docs', 'assets', 'm1-market-live-overview.png'),
        animations: 'disabled',
      });
    }
    await expect(page.getByText('工程验收夹具 · 非真实行情')).toHaveCount(0);
    await expect(page.getByRole('heading', { name: '真实行情还没有就绪' })).toHaveCount(0);
    await expect(page.getByText(/当前无真实行情/)).toHaveCount(0);

    const status = page.getByRole('region', { name: '自动观察运行状态' });
    await expect(status.getByText('来源与日历已就绪')).toBeVisible();
    await expect(status.getByText('后台扫描正常')).toBeVisible();
    await status.getByRole('button', { name: '展开运行信息' }).click();
    await expect(status.getByText('基础信息更新')).toBeVisible();
    await expect(status.getByText('最近后台扫描')).toBeVisible();
    await expect(status.getByText(/后台处理遇到问题/)).toHaveCount(0);
    await expect(status.getByText(/已完成 · 尝试/).first()).toBeVisible();
    await page.getByRole('button', { name: '展开依据', exact: true }).first().click();
    await expect(page.getByRole('table')).toBeVisible();
    await page.getByRole('button', { name: '展开来源' }).click();
    const sources = page.getByRole('region', { name: '数据来源与版本' });
    await expect(sources.getByRole('link', { name: /baostock.com/ }).first()).toBeVisible();
    expect(
      await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth),
    ).toBe(true);
    expect(errors).toEqual([]);
    expect(writes).toEqual([]);
    await page.evaluate(() => window.scrollTo(0, 0));
    await page.screenshot({
      path: resolve('..', 'docs', 'assets', `m1-market-live-${name}.png`),
      fullPage: true,
      animations: 'disabled',
    });
  });
}
