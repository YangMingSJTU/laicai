import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { expect, test } from '@playwright/test';

const enabled =
  process.env.LAICAI_SOURCE_INVENTORY_LIVE_E2E === '1' &&
  process.env.LAICAI_E2E_DATABASE_ISOLATED === '1';
const origin = 'http://127.0.0.1:8030';
const assets = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '../../docs/assets');

test.describe('真实来源库存 · 不授予模拟资格', () => {
  test.describe.configure({ mode: 'serial', retries: 0 });
  test.skip(!enabled, '需来源库存只读和数据库隔离双开关；不连接个人数据');

  test.beforeAll(async ({ request }, testInfo) => {
    expect(testInfo.project.use.baseURL).toBe(origin);
    const ready = await request.get('/api/v1/ready');
    expect(ready.ok()).toBe(true);
    expect((await ready.json()).simulation_enabled).toBe(false);
    const result = await request.get('/api/v1/simulations/sources?instrument_id=XSHG%3A510300');
    expect(result.ok()).toBe(true);
    const inventory = await result.json();
    expect(inventory.contract).toBe('simulation-source-inventory/v2');
    expect(inventory.simulation_enabled).toBe(false);
    expect(inventory.formal_data_ready).toBe(false);
    const market = inventory.items.find((item: { category: string }) => item.category === 'market');
    expect(market.record_status).toBe('present');
    expect(market.record_count).toBe(183);
  });

  for (const viewport of [
    { width: 1440, height: 900 },
    { width: 1024, height: 900 },
    { width: 390, height: 844 },
  ]) {
    test(`已存日线、缺项与刷新 ${viewport.width}`, async ({ page }) => {
      const writes: string[] = [];
      const foreign: string[] = [];
      const errors: string[] = [];
      let reads = 0;
      page.on('pageerror', (error) => errors.push(error.message));
      await page.context().route('**/api/**', async (route) => {
        const request = route.request();
        const url = new URL(request.url());
        if (request.method() !== 'GET' || url.origin !== origin) {
          if (request.method() !== 'GET') writes.push(`${request.method()} ${url.pathname}`);
          if (url.origin !== origin) foreign.push(url.origin);
          await route.abort('blockedbyclient');
          return;
        }
        if (url.pathname === '/api/v1/simulations/sources') reads++;
        await route.continue(); // Real HTTP, never fulfill synthetic data.
      });
      await page.setViewportSize(viewport);
      await page.goto('/?page=simulation');
      const panel = page.getByRole('region', { name: '已存来源与模拟缺项', exact: true });
      await expect(panel).toContainText('183 条');
      await expect(panel).toContainText('不是模拟许可');
      await expect(page.getByText('0 / 4 项数据前置通过', { exact: true })).toBeVisible();
      await page.screenshot({
        path: path.join(assets, `source-inventory-viewport-${viewport.width}.png`),
        animations: 'disabled',
      });
      await panel.getByText('展开来源库存明细', { exact: true }).click();
      await expect(panel.getByLabel('已存行情记录')).toContainText('2026-01-05');
      await expect(panel.getByLabel('已存行情记录')).toContainText('2026-10-09');
      await expect(panel.getByLabel('已存交易日历')).toContainText('2026-12-31');
      for (const label of ['开盘确认依据', '公司行动覆盖', '当前交易规则']) {
        await expect(panel.getByLabel(label)).toContainText(/尚无|尚未/);
        await expect(panel.getByLabel(label)).not.toContainText('0 条');
      }
      await expect(panel).toContainText('UTC');
      await expect(page.getByRole('button', { name: /开启模拟|创建账户/ })).toHaveCount(0);
      expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(
        true,
      );
      await panel.screenshot({
        path: path.join(assets, `source-inventory-${viewport.width}.png`),
        animations: 'disabled',
        style: '.site-header, .skip-link { visibility: hidden !important; }',
      });
      await page.reload();
      await expect(panel).toContainText('183 条');
      expect(reads).toBeGreaterThanOrEqual(2);
      expect(writes).toEqual([]);
      expect(foreign).toEqual([]);
      expect(errors).toEqual([]);
    });
  }
});
