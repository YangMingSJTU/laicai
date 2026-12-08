import { resolve } from 'node:path';
import { expect, test } from '@playwright/test';
import type { Release } from '../src/strategies/api';
import type {
  ObservationRuntime,
  StrategyObservationPage,
} from '../src/strategies/observation-api';

// The parent prepares this dedicated test database using actual clocks and approved real inputs.
// Only GETs are forwarded; no browser action creates, enables, archives, or edits anything.
const enabled = process.env.LAICAI_T12_LIVE_E2E === '1';
const origin = 'http://127.0.0.1:8030';
for (const viewport of [
  { name: 'desktop', width: 1440, height: 900 },
  { name: 'tablet', width: 1024, height: 900 },
  { name: 'mobile', width: 390, height: 844 },
]) {
  test(`真实策略观察只读三视口验收：${viewport.name}`, async ({ page, request }) => {
    test.skip(
      !enabled,
      'Requires prepared isolated real-input strategy acceptance API on port 8030.',
    );
    const response = await request.get(`${origin}/api/v1/strategies/releases`);
    expect(response.ok()).toBe(true);
    const releases = ((await response.json()) as { items: Release[] }).items;
    const owned = releases.filter(
      (item) =>
        item.config.name.startsWith('真实验收 · ') &&
        item.config.instrument_ids[0] === 'XSHG:510300',
    );
    expect(owned).toHaveLength(2);
    const writes: string[] = [];
    const errors: string[] = [];
    page.on('pageerror', (error) => errors.push(error.message));
    await page.route('**/api/v1/**', async (route) => {
      if (route.request().method() !== 'GET') {
        writes.push(route.request().url());
        await route.abort();
        return;
      }
      const original = new URL(route.request().url());
      const actual = await route.fetch({ url: `${origin}${original.pathname}${original.search}` });
      await route.fulfill({ response: actual });
    });
    await page.setViewportSize(viewport);
    await page.goto('/?page=strategies');
    for (const release of owned.sort((a, b) =>
      a.config.algorithm_id.localeCompare(b.config.algorithm_id),
    )) {
      await page
        .getByRole('complementary', { name: '策略列表' })
        .getByRole('button', { name: new RegExp(release.config.name) })
        .click();
      const panel = page.getByRole('region', { name: '运行与策略观察' });
      await expect(panel.getByLabel('观察版本')).toHaveValue(release.id);
      await expect(panel.getByRole('article')).toHaveCount(1);
      await expect(panel.getByText('运行状态读取失败', { exact: true })).toHaveCount(0);
      await expect(panel.getByText('观察记录读取失败', { exact: true })).toHaveCount(0);
      await expect(panel.getByText('合成夹具观察 · 非真实市场结果')).toHaveCount(0);
      const runtimeResponse = await request.get(
        `${origin}/api/v1/strategies/releases/${release.id}/runtime`,
      );
      const runtime = (await runtimeResponse.json()) as ObservationRuntime;
      const observationsResponse = await request.get(
        `${origin}/api/v1/strategies/releases/${release.id}/observations`,
      );
      const observations = (await observationsResponse.json()) as StrategyObservationPage;
      expect(runtime.data_mode).toBe('real');
      expect(observations.data_mode).toBe('real');
      expect(observations.items).toHaveLength(1);
      const row = observations.items[0];
      expect(row.kind).toBe('initialization');
      expect(row.status).toBe('valid');
      expect(row.config_hash).toBe(release.config_hash);
      expect(row.code_hash).toBe(release.code_hash);
      expect(row.strategy_version_id).toBe(release.strategy_version_id);
      expect(row.instrument_id).toBe('XSHG:510300');
      expect(row.algorithm_id).toBe(release.config.algorithm_id);
      expect(row.inputs.sample_count).toBeGreaterThanOrEqual(release.config.minimum_history);
      expect(row.direction).toBe(release.config.algorithm_id === 'dual-ma' ? 'neutral' : 'bearish');
      const article = panel.getByRole('article');
      await expect(article.getByText(row.explanation, { exact: true })).not.toBeVisible();
      for (const metric of row.metrics)
        await expect(article.getByText(metric.label, { exact: true })).toBeVisible();
      await panel.evaluate((element) =>
        window.scrollTo(0, element.getBoundingClientRect().top + window.scrollY - 108),
      );
      await expect(panel.getByRole('heading', { name: '运行与策略观察' })).toBeVisible();
      expect(
        await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth),
      ).toBe(true);
      await page.screenshot({
        path: resolve(
          '..',
          'docs',
          'assets',
          `t12-strategy-live-${release.config.algorithm_id}-${viewport.name}.png`,
        ),
      });
      await article.getByText('展开本条依据与来源').click();
      await expect(article.getByText(row.explanation, { exact: true })).toBeVisible();
      await expect(article.getByText(row.inputs.snapshot_id, { exact: true })).toBeVisible();
      await expect(article.getByText(/初始化只建立当前基线/)).toBeVisible();
      await expect(article.getByText('baostock-etf-daily-v1', { exact: true })).toBeVisible();
      await expect(
        article.getByRole('link', {
          name: 'https://www.baostock.com/mainContent?file=stockKData.md',
          exact: true,
        }),
      ).toBeVisible();
      await expect(
        article.getByText('docs/baostock-source-review.md', { exact: true }),
      ).toBeVisible();
      await panel.getByText('展开运行时点与证据').click();
      await expect(
        panel.getByText(
          runtime.worker_status === 'online'
            ? '后台在线'
            : runtime.worker_status === 'late'
              ? '后台心跳延迟'
              : '后台状态未知',
          { exact: true },
        ),
      ).toBeVisible();
      expect(
        await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth),
      ).toBe(true);
      await panel.screenshot({
        style:
          '.site-header { position: static !important; } .skip-link { visibility: hidden !important; }',
        path: resolve(
          '..',
          'docs',
          'assets',
          `t12-strategy-live-${release.config.algorithm_id}${viewport.name === 'desktop' ? '' : `-${viewport.name}`}-evidence.png`,
        ),
      });
    }
    expect(writes).toEqual([]);
    expect(errors).toEqual([]);
  });
}
