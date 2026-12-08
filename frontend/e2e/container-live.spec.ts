import { openAdvancedTools } from './advanced-tools';
import { readFile } from 'node:fs/promises';
import { expect, test, type Page, type TestInfo } from '@playwright/test';
import { captureComparisonPage } from './comparison-screenshots';

const enabled =
  process.env.LAICAI_CONTAINER_LIVE_E2E === '1' && process.env.LAICAI_E2E_DATABASE_ISOLATED === '1';
const origin = 'http://127.0.0.1:8024';

async function capture(page: Page, testInfo: TestInfo, name: string, width: number) {
  await page.evaluate(() => document.fonts.ready);
  await captureComparisonPage(page, testInfo.outputPath(`${name}-${width}-full.png`));
  await page.screenshot({
    path: testInfo.outputPath(`${name}-${width}.png`),
    animations: 'disabled',
  });
}

test.describe('T02 独立容器真实页面只读冒烟', () => {
  test.skip(!enabled, '需要容器验收与独立数据库双开关；不启动或重启服务');
  test.beforeAll(async ({ request }) => {
    const evidence = process.env.LAICAI_CONTAINER_E2E_AUDIT;
    if (!evidence) throw new Error('需要独立容器数据库的已核验 snapshot 文件');
    const audit = JSON.parse(await readFile(evidence, 'utf8'));
    expect(audit).toMatchObject({
      verified: true,
      stage: 'snapshot',
      database: 'laicai_test_container20261002',
      server_port: 5432,
      schema_revision: '0017_comparison_reports',
      application_counts: {
        simulation_accounts: 0,
        simulation_facts: 0,
        simulation_commands: 0,
        strategy_drafts: 0,
        watchlist_items: 0,
      },
    });
    const ready = await request.get(`${origin}/api/v1/ready`);
    expect(ready.status()).toBe(200);
    expect(await ready.json()).toMatchObject({
      database: { status: 'ready' },
      collection_enabled: false,
      simulation_enabled: false,
    });
  });

  for (const viewport of [
    { width: 1440, height: 900 },
    { width: 390, height: 844 },
  ]) {
    test(`容器资产与市场、策略、模拟同页导航 ${viewport.width}`, async ({ page }, testInfo) => {
      const errors: string[] = [];
      const calls: { method: string; path: string; status: number }[] = [];
      const writes: string[] = [];
      const assets: string[] = [];
      const externalRequests: string[] = [];
      page.on('pageerror', (error) => errors.push(error.message));
      page.on('console', (message) => {
        if (message.type() === 'error') errors.push(message.text());
      });
      page.on('request', (request) => {
        if (request.method() !== 'GET') writes.push(request.method());
        if (new URL(request.url()).origin !== origin) externalRequests.push(request.url());
      });
      page.on('response', (response) => {
        const url = new URL(response.url());
        if (url.pathname.startsWith('/api/')) {
          calls.push({
            method: response.request().method(),
            path: url.pathname,
            status: response.status(),
          });
        }
        if (url.pathname.startsWith('/assets/')) {
          assets.push(url.pathname);
          if (!response.ok()) errors.push(`asset ${response.status()}: ${url.pathname}`);
        }
      });
      await page.setViewportSize(viewport);
      expect((await page.goto('/?page=market'))?.status()).toBe(200);
      await expect(page.getByRole('heading', { name: '真实行情还没有就绪' })).toBeVisible();
      await expect(page.getByRole('heading', { name: '日线走势尚未接入' })).toBeVisible();
      await expect(page.getByRole('heading', { name: '策略观察尚未接入' })).toBeVisible();
      await expect(page.getByText('真实采集尚未启用 · 来源核验未通过')).toBeVisible();
      await expect(page.locator('.primary-price')).toHaveCount(0);
      await expect(page.getByRole('img', { name: /演示日线/ })).toHaveCount(0);
      await expect(page.getByRole('button', { name: /加入自选/ })).toHaveAttribute(
        'aria-pressed',
        'false',
      );
      await capture(page, testInfo, 'container-market', viewport.width);

      const navigation = page.getByRole('navigation', { name: '主导航' });
      await openAdvancedTools(page);
      await navigation.getByRole('button', { name: '策略', exact: true }).click();
      await expect(page).toHaveURL(/page=strategies$/);
      await expect(page.getByRole('heading', { name: '把想法，写成可验证的规则。' })).toBeVisible();
      await expect(
        page.getByText('还没有保存的策略。选择右侧模板，开始第一份研究草稿。'),
      ).toBeVisible();
      await expect(page.getByRole('button', { name: '创建草稿', exact: true })).toBeDisabled();
      await capture(page, testInfo, 'container-strategies', viewport.width);

      await openAdvancedTools(page);
      await navigation.getByRole('button', { name: '模拟盘', exact: true }).click();
      await expect(page).toHaveURL(/page=simulation$/);
      await expect(page.getByText('真实前瞻模拟尚未开放', { exact: true })).toBeVisible();
      const readiness = page.getByRole('region', { name: '模拟数据就绪检查' });
      await expect(readiness.getByText('0 / 4 项数据前置通过')).toBeVisible();
      await expect(readiness.getByRole('article')).toHaveCount(4);
      await expect(page.getByRole('button', { name: /开户|创建账户|开始模拟/ })).toHaveCount(0);
      await capture(page, testInfo, 'container-simulation', viewport.width);
      await readiness.getByText('展开证据与阻断原因', { exact: true }).click();
      await expect(readiness.getByText('未接入 · 不使用演示数据兜底')).toBeVisible();
      expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(
        true,
      );
      await navigation.getByRole('button', { name: '市场', exact: true }).click();
      await expect(page.getByRole('heading', { name: '真实行情还没有就绪' })).toBeVisible();

      expect(calls.some((call) => call.path.includes('/instruments'))).toBe(true);
      expect(calls.some((call) => call.path.includes('/strategies/drafts'))).toBe(true);
      expect(calls.some((call) => call.path.includes('/simulations/readiness'))).toBe(true);
      expect(calls.filter((call) => call.method !== 'GET' || call.status !== 200)).toEqual([]);
      expect(assets.some((asset) => asset.endsWith('.js'))).toBe(true);
      expect(assets.some((asset) => asset.endsWith('.css'))).toBe(true);
      expect(writes).toEqual([]);
      expect(externalRequests).toEqual([]);
      expect(errors).toEqual([]);
      await testInfo.attach('container-readonly-network.json', {
        body: JSON.stringify({ calls, assets, writes, externalRequests, errors }),
        contentType: 'application/json',
      });
    });
  }
});
