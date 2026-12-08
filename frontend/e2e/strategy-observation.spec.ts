import { resolve } from 'node:path';
import { expect, test, type Page } from '@playwright/test';
import { jsonResponse } from '../src/market/api.test-support';
import {
  observationFixture,
  observationPageFixture,
  runningFixture,
} from '../src/strategies/observation.test-support';
import {
  configFixture,
  createStrategyTestService,
  draftFixture,
  releaseFixture,
} from '../src/strategies/strategy.test-support';

function observedService() {
  const draft = draftFixture();
  draft.config.instrument_ids = ['TEST:510300'];
  draft.config.name = '双均线 · 趋势研究';
  const release = releaseFixture(draft);
  const momentum = structuredClone(release);
  momentum.id = '10000000-0000-4000-8000-000000000002';
  momentum.instance.release_id = momentum.id;
  momentum.lifecycle.release_id = momentum.id;
  momentum.version = 2;
  momentum.strategy_version_id = 'test-momentum-version';
  momentum.config_hash = 'e'.repeat(64);
  momentum.config = configFixture('price-momentum');
  momentum.config.instrument_ids = ['TEST:510300'];
  momentum.config.name = '价格动量 · 变化研究';
  const service = createStrategyTestService([draft], [release, momentum]);
  for (const item of [release, momentum]) {
    const row = observationFixture(item);
    const insufficient = {
      ...row,
      id: `${item.id}:insufficient`,
      decision_date: '2026-09-15',
      status: 'insufficient' as const,
      kind: 'initialization' as const,
      direction: null,
      target_weight: null,
      cash_weight: null,
      metrics: [],
      reason_code: 'INSUFFICIENT_HISTORY',
      explanation: '初始化时可用历史不足。保留已封存输入，不推断方向或目标仓位。',
      generated_at: '2026-09-15T10:31:00Z',
      recorded_at: '2026-09-15T10:31:01Z',
      valid_until: '2026-09-16T07:00:00Z',
      inputs: { ...row.inputs, cutoff: '2026-09-15T07:00:00Z', sample_count: 12 },
    };
    service.state.runtimes[item.id] = runningFixture(item, row);
    service.state.observations[item.id] = observationPageFixture(item, [row, insufficient]);
  }
  return { service, release, momentum };
}
async function connect(page: Page, service: ReturnType<typeof createStrategyTestService>) {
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
  return page.getByRole('region', { name: '运行与策略观察' });
}

test('运行每分钟独立更新，不覆盖草稿或刷新展开中的观察快照', async ({ page }) => {
  const { service, release } = observedService();
  await page.clock.install({ time: new Date('2026-09-16T11:00:00Z') });
  const panel = await connect(page, service);
  await expect(panel.getByText('观察调度已就绪', { exact: true })).toBeVisible();
  await page.getByLabel('策略名称', { exact: true }).fill('后台更新不能覆盖的草稿');
  const article = panel.getByRole('article').first();
  await article.getByText('展开本条依据与来源').click();
  await expect(article.getByText('test-snapshot-1')).toBeVisible();
  const reads = service.calls.filter((call) => call.path.endsWith('/observations')).length;
  const runtimeReads = service.calls.filter((call) => call.path.endsWith('/runtime')).length;
  const detailReads = service.calls.filter(
    (call) => call.path === `/api/v1/strategies/drafts/${service.state.drafts[0].id}`,
  ).length;
  service.state.runtimes[release.id].latest_observation!.id = 'new-observation';
  await page.clock.fastForward(61_000);
  await expect
    .poll(() => service.calls.filter((call) => call.path.endsWith('/runtime')).length)
    .toBe(runtimeReads + 1);
  await expect(panel.getByText(/后台已有新观察/)).toBeVisible();
  await expect(page.getByLabel('策略名称', { exact: true })).toHaveValue('后台更新不能覆盖的草稿');
  await expect(article.getByText('test-snapshot-1')).toBeVisible();
  expect(service.calls.filter((call) => call.path.endsWith('/observations'))).toHaveLength(reads);
  expect(
    service.calls.filter(
      (call) => call.path === `/api/v1/strategies/drafts/${service.state.drafts[0].id}`,
    ),
  ).toHaveLength(detailReads);
  expect(service.state.writes).toBe(0);
});

test('通用观察切换版本不混用均线与动量；不足历史不变成中性或零仓位', async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 });
  const { service, momentum } = observedService();
  const panel = await connect(page, service);
  await expect(
    panel.getByRole('article').first().getByText('短均线', { exact: true }),
  ).toBeVisible();
  const insufficient = panel.getByRole('article').nth(1);
  await expect(insufficient.getByText('样本不足', { exact: true })).toBeVisible();
  await expect(insufficient.getByText('—', { exact: true })).toHaveCount(2);
  await expect(insufficient.getByText('中性', { exact: true })).toHaveCount(0);
  await panel.getByLabel('观察版本').selectOption(momentum.id);
  await expect(
    panel.getByRole('article').first().getByText('区间价格变化', { exact: true }),
  ).toBeVisible();
  await expect(panel.getByRole('article').first().getByText('2.5%', { exact: true })).toBeVisible();
  await expect(
    panel.getByRole('article').first().getByText('区间价格变化 2.5%；固定阈值 1%。'),
  ).toBeVisible();
  await expect(panel.getByText('短均线', { exact: true })).toHaveCount(0);
  await expect(panel.getByText('合成夹具观察 · 非真实市场结果')).toBeVisible();
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)).toBe(
    true,
  );
  await expect(page).toHaveURL(/page=strategies/);
  await panel.getByRole('article').first().getByText('展开本条依据与来源').click();
  await expect(panel.getByRole('article').first().getByText('完整计算说明')).toBeVisible();
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)).toBe(
    true,
  );
  expect(service.state.writes).toBe(0);
});

test('运行刷新失败不保留在线断言；固定快照续页不接受异版本记录', async ({ page }) => {
  const { service, release } = observedService();
  const first = service.state.observations[release.id];
  first.next_cursor = 'page-two';
  let nextPage = false;
  let cursorContext: string | null = null;
  const fetch = service.fetch;
  service.fetch = async (input, init) => {
    const url = new URL(String(input), 'http://localhost');
    if (url.pathname.endsWith('/observations') && url.searchParams.has('cursor')) {
      nextPage = true;
      cursorContext = url.searchParams.get('context');
      return jsonResponse({
        ...first,
        items: [{ ...first.items[0], release_id: 'other-release' }],
        next_cursor: null,
      });
    }
    return fetch(input, init);
  };
  await page.clock.install({ time: new Date('2026-09-16T11:00:00Z') });
  const panel = await connect(page, service);
  await expect(panel.getByText('观察调度已就绪', { exact: true })).toBeVisible();
  await panel.getByRole('button', { name: '再读取 20 条观察' }).click();
  await expect(panel.getByText('更多观察读取失败', { exact: true })).toBeVisible();
  expect(nextPage).toBe(true);
  expect(cursorContext).toBe(first.context);
  await expect(panel.getByRole('article')).toHaveCount(2);
  service.state.failRuntime = true;
  await page.clock.fastForward(61_000);
  await expect(panel.getByText('运行状态读取失败', { exact: true })).toBeVisible();
  await expect(panel.getByText('尚未确认', { exact: true })).toBeVisible();
  await expect(panel.getByText('观察调度已就绪', { exact: true })).toHaveCount(0);
  await expect(panel.getByRole('article')).toHaveCount(2);
});

for (const viewport of [
  { name: 'desktop', width: 1440, height: 900 },
  { name: 'tablet', width: 1024, height: 900 },
  { name: 'mobile', width: 390, height: 844 },
]) {
  test(`策略真实读取契约三视口布局（合成夹具）：${viewport.name}`, async ({ page }) => {
    const { service } = observedService();
    await page.setViewportSize(viewport);
    const panel = await connect(page, service);
    await expect(panel.getByText('观察调度已就绪', { exact: true })).toBeVisible();
    await expect(panel.getByRole('article')).toHaveCount(2);
    await panel.evaluate((element) =>
      window.scrollTo(0, element.getBoundingClientRect().top + window.scrollY - 100),
    );
    await expect(panel.getByRole('heading', { name: '运行与策略观察' })).toBeVisible();
    expect(
      await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth),
    ).toBe(true);
    const summary = panel.locator('.so-runtime');
    expect(await summary.evaluate((element) => element.scrollWidth <= element.clientWidth)).toBe(
      true,
    );
    if (viewport.name === 'desktop') {
      const judgment = panel.getByRole('article').first();
      const box = await judgment.boundingBox();
      expect(box!.y).toBeLessThan(viewport.height - 100);
    }
    await page.screenshot({
      path: resolve('..', 'docs', 'assets', `t12-strategy-observation-${viewport.name}.png`),
    });
    await panel.getByRole('article').first().getByText('展开本条依据与来源').click();
    await expect(panel.getByRole('article').first().getByText('test-snapshot-1')).toBeVisible();
    expect(
      await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth),
    ).toBe(true);
    expect(service.state.writes).toBe(0);
  });
}
