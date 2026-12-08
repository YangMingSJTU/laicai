import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { expect, test, type Page } from '@playwright/test';
import type { Release } from '../src/strategies/api';
import type { PredictionPage } from '../src/strategies/prediction-api';

const enabled =
  process.env.LAICAI_T22_REAL_READONLY_E2E === '1' &&
  process.env.LAICAI_E2E_DATABASE_ISOLATED === '1';
const origin = 'http://127.0.0.1:8030';
const name = '真实预测验收 · 等待用途确认';
const assets = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '../../docs/assets');
let release: Release;

async function selectDraft(page: Page, label: string) {
  const sidebar = page.getByRole('complementary', { name: '策略列表' });
  const entry = sidebar.getByRole('button', { name: new RegExp(`^${label}`) });
  const more = sidebar.getByRole('button', { name: /展开更多策略/ });
  for (let index = 0; index < 10 && !(await entry.count()) && (await more.count()); index++)
    await more.click();
  await expect(entry).toBeVisible();
  await entry.click();
  await expect(page.getByLabel('策略名称', { exact: true })).toHaveValue(label);
}

test.describe('真实来源预测门禁 · 未开放状态的 GET-only 验收', () => {
  test.describe.configure({ mode: 'serial', retries: 0 });
  test.skip(!enabled, '需真实预测只读和数据库隔离双开关；不连接个人数据');

  test.beforeAll(async ({ request }, testInfo) => {
    expect(testInfo.project.use.baseURL).toBe(origin);
    const ready = await request.get(`${origin}/api/v1/ready`);
    expect(ready.ok()).toBe(true);
    expect((await ready.json()).simulation_enabled).toBe(false);
    const response = await request.get(`${origin}/api/v1/strategies/releases`);
    expect(response.ok()).toBe(true);
    const releases = ((await response.json()) as { items: Release[] }).items;
    const matching = releases.filter((item) => item.config.name === name);
    expect(matching).toHaveLength(1);
    release = matching[0];
    expect(release.config.instrument_ids).toEqual(['XSHG:510300']);
    expect(release.config.prediction_target?.horizon_sessions).toBe(1);
    expect(release.instance.desired_state).toBe('disabled');
    for (const scope of ['formal', 'backfill']) {
      const result = await request.get(
        `${origin}/api/v1/predictions/releases/${release.id}?scope=${scope}`,
      );
      expect(result.ok()).toBe(true);
      const page = (await result.json()) as PredictionPage;
      expect(page.data_mode).toBe('real');
      expect(page.items).toEqual([]);
      expect(page.summary.total).toBe(0);
      expect(page.summary.hit_rate).toBeNull();
      expect(page.issuance.status).toBe(scope === 'formal' ? 'blocked' : 'not_checked');
      if (scope === 'formal')
        expect(page.issuance.reason_code).toBe('REAL_PREDICTION_NOT_APPROVED');
    }
  });

  for (const viewport of [
    { width: 1440, height: 900 },
    { width: 1024, height: 900 },
    { width: 390, height: 844 },
  ]) {
    test(`真实未开放状态 ${viewport.width} · 不伪造预测或试探导出`, async ({ page }) => {
      const writes: string[] = [];
      const foreignApi: string[] = [];
      const pageErrors: string[] = [];
      const predictionReads: string[] = [];
      const downloads: string[] = [];
      page.on('pageerror', (error) => pageErrors.push(error.message));
      page.on('download', (item) => downloads.push(item.suggestedFilename()));
      await page.context().route('**/api/**', async (route) => {
        const request = route.request();
        const url = new URL(request.url());
        if (request.method() !== 'GET' || url.origin !== origin) {
          if (request.method() !== 'GET') writes.push(`${request.method()} ${url.pathname}`);
          if (url.origin !== origin) foreignApi.push(url.origin);
          await route.abort('blockedbyclient');
          return;
        }
        if (url.pathname.startsWith('/api/v1/predictions/')) predictionReads.push(url.pathname);
        await route.continue(); // Actual HTTP response, never synthetic fulfillment.
      });
      await page.setViewportSize(viewport);
      await page.goto(`${origin}/?page=strategies`);
      await selectDraft(page, name);
      const panel = page.getByRole('region', { name: '预测记录与评价', exact: true });
      await expect(panel.getByLabel('预测发布版本')).toHaveValue(release.id);
      await expect(panel.getByText('真实行情 · 正式预测范围', { exact: true })).toBeVisible();
      const gate = panel.getByLabel('当前发行门禁快照');
      await expect(gate).toContainText('新发行受限');
      await expect(gate).toContainText('真实来源尚未取得独立正式预测许可');
      await expect(panel.getByRole('heading', { name: '暂无此类预测记录' })).toBeVisible();
      await expect(panel.getByLabel('完整预测快照统计')).toContainText('0 / 0 有效样本');
      await expect(panel.getByText('0.00%', { exact: true })).toHaveCount(0);
      await expect(panel.getByRole('article')).toHaveCount(0);
      await expect(panel.getByRole('button', { name: /下载本条/ })).toHaveCount(0);
      await gate.getByText('发行门禁检查时点与原因', { exact: true }).click();
      await expect(gate.getByText('REAL_PREDICTION_NOT_APPROVED', { exact: true })).toBeVisible();
      await expect(gate).toContainText('UTC');
      await expect(gate).toContainText('统计');
      expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(
        true,
      );
      await panel.screenshot({
        path: path.join(assets, `t22-real-prediction-${viewport.width}.png`),
        animations: 'disabled',
        style: '.site-header, .skip-link { visibility: hidden !important; }',
      });
      await panel.getByRole('tab', { name: '历史回填', exact: true }).click();
      await expect(panel.getByText('真实行情 · 历史补算范围', { exact: true })).toBeVisible();
      await expect(panel.getByLabel('当前发行门禁快照')).toContainText('发行资格未核验');
      await expect(panel.getByText('0.00%', { exact: true })).toHaveCount(0);
      await expect(panel.getByRole('article')).toHaveCount(0);
      expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(
        true,
      );
      await selectDraft(page, '真实历史验收 · 双均线 · 18:00');
      await expect(panel.getByRole('heading', { name: '此版本仅做趋势观察' })).toBeVisible();
      await expect(panel.getByLabel('完整预测快照统计')).toHaveCount(0);
      expect(predictionReads.every((url) => url.endsWith(`/releases/${release.id}`))).toBe(true);
      expect(writes).toEqual([]);
      expect(foreignApi).toEqual([]);
      expect(pageErrors).toEqual([]);
      expect(downloads).toEqual([]);
    });
  }
});
