import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { expect, test, type Page } from '@playwright/test';
import type { Release } from '../src/strategies/api';
import type { BacktestReport, BacktestRun, Dataset } from '../src/strategies/backtest-api';

// Actual sealed real prices and persisted reports, not mocked responses or live trading.
// The parent prepares and owns the isolated database; this suite is strictly GET-only.
const enabled =
  process.env.LAICAI_T14_REAL_READONLY_E2E === '1' &&
  process.env.LAICAI_E2E_DATABASE_ISOLATED === '1';
const origin = 'http://127.0.0.1:8030';
const reportId = 'ab0d4cbe2cdc013dd211a4ccb3b2778d7922cb84460d4cfd162d95e93161df7f';
const runId = '5c50453f-5d04-49bc-841f-b05a9b68d497';
const currentName = '真实历史验收 · 双均线 · 18:00';
const oldName = '真实验收 · 双均线趋势';
const assets = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '../../docs/assets');
let currentRelease: Release;
let oldRelease: Release;
let frozenReport: BacktestReport;
let currentDataset: Dataset;

async function openDraft(page: Page, name: string) {
  const sidebar = page.getByRole('complementary', { name: '策略列表' });
  const entry = sidebar.getByRole('button', { name: new RegExp(`^${name}`) });
  const more = sidebar.getByRole('button', { name: /展开更多策略/ });
  for (let index = 0; index < 10 && !(await entry.count()) && (await more.count()); index++)
    await more.click();
  await expect(entry).toBeVisible();
  await entry.click();
  await expect(page.getByLabel('策略名称', { exact: true })).toHaveValue(name);
}

async function noOverflow(page: Page) {
  expect(
    await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth),
    '长来源引用、实际接收时间与冻结标识不能造成页面横向溢出',
  ).toBe(true);
}

test.describe('真实价格受限历史回测 · 隔离 API 与已构建页面只读验收', () => {
  test.describe.configure({ mode: 'serial', retries: 0 });
  test.skip(!enabled, '需真实回测只读与数据库隔离双开关；不连接个人数据');

  test.beforeAll(async ({ request }, testInfo) => {
    expect(testInfo.project.use.baseURL).toBe(origin);
    const ready = await request.get(`${origin}/api/v1/ready`);
    expect(ready.ok()).toBe(true);
    expect((await ready.json()).simulation_enabled).toBe(false);
    const releasesResponse = await request.get(`${origin}/api/v1/strategies/releases`);
    expect(releasesResponse.ok()).toBe(true);
    const releases = ((await releasesResponse.json()) as { items: Release[] }).items;
    const current = releases.filter((item) => item.config.name === currentName);
    const previous = releases.filter((item) => item.config.name === oldName);
    expect(current).toHaveLength(1);
    expect(previous).toHaveLength(1);
    currentRelease = current[0];
    oldRelease = previous[0];
    expect(currentRelease.config.instrument_ids).toEqual(['XSHG:510300']);
    expect(currentRelease.config.timing.delay_minutes).toBe(180);
    expect(currentRelease.config.prediction_target).toBeNull();
    expect(currentRelease.instance.desired_state).toBe('disabled');
    expect(oldRelease.config.timing.delay_minutes).toBe(30);

    const reportsResponse = await request.get(`${origin}/api/v1/backtests/reports/${reportId}`);
    expect(reportsResponse.ok()).toBe(true);
    frozenReport = (await reportsResponse.json()) as BacktestReport;
    expect(frozenReport.id).toBe(reportId);
    expect(frozenReport.run_id).toBe(runId);
    expect(frozenReport.release_id).toBe(currentRelease.id);
    expect(frozenReport.data_mode).toBe('real');
    expect(frozenReport.result.research_quality).toBe('limited');
    expect(frozenReport.result.status).toBe('completed');
    expect(frozenReport.result.manifest.input.availability_policy).toBe('assume_after_close');
    expect(frozenReport.result.manifest.input.rules.max_order_quantity).toBe('1000000');
    expect(frozenReport.result.manifest.input.bars_summary.count).toBe(116);
    const basis = frozenReport.dataset_basis!;
    expect(basis.bar_count).toBe(116);
    expect(basis.unknown_publication_count).toBe(116);
    expect(basis.price_basis).toBe('unadjusted');
    expect(basis.execution_model).toBe('daily_open_proxy');
    expect(basis.captured_from).toMatch(/^2026-10-/);
    expect(basis.captured_through).toMatch(/^2026-10-/);
    expect(Date.parse(basis.captured_from!)).toBeGreaterThan(
      Date.parse(frozenReport.result.manifest.input.end_at),
    );

    const datasetsResponse = await request.get(
      `${origin}/api/v1/backtests/datasets?instrument_id=XSHG%3A510300`,
    );
    expect(datasetsResponse.ok()).toBe(true);
    const matching = ((await datasetsResponse.json()) as { items: Dataset[] }).items.filter(
      (item) => item.id === frozenReport.dataset_id,
    );
    expect(matching).toHaveLength(1);
    currentDataset = matching[0];
    expect(currentDataset.data_mode).toBe('real');
    expect(currentDataset.decision_delay_minutes).toBe(180);
    expect(currentDataset.derived_export_allowed).toBe(false);
    expect(currentDataset.basis).toEqual(basis);

    const runsResponse = await request.get(
      `${origin}/api/v1/backtests/runs?release_id=${currentRelease.id}&limit=20`,
    );
    expect(runsResponse.ok()).toBe(true);
    const runs = ((await runsResponse.json()) as { items: BacktestRun[] }).items;
    expect(runs.filter((item) => item.id === runId)).toMatchObject([
      { status: 'succeeded', data_mode: 'real', report_id: reportId },
    ]);
  });

  for (const viewport of [
    { width: 1440, height: 900 },
    { width: 1024, height: 900 },
    { width: 390, height: 844 },
  ]) {
    test(`真实冻结报告 ${viewport.width} · 核心、依据、旧版本阻断与零写入`, async ({ page }) => {
      const writes: string[] = [];
      const forbiddenReads: string[] = [];
      const pageErrors: string[] = [];
      const foreignApi: string[] = [];
      page.on('pageerror', (error) => pageErrors.push(error.message));
      await page.context().route('**/api/**', async (route) => {
        const request = route.request();
        const url = new URL(request.url());
        if (request.method() !== 'GET') {
          writes.push(`${request.method()} ${url.pathname}`);
          await route.abort('blockedbyclient');
          return;
        }
        if (url.origin !== origin) {
          foreignApi.push(url.origin);
          await route.abort('blockedbyclient');
          return;
        }
        if (/^\/api\/v1\/(predictions|simulations)(?:\/|$)/.test(url.pathname)) {
          forbiddenReads.push(url.pathname);
          await route.abort('blockedbyclient');
          return;
        }
        await route.continue(); // Real API response, unmodified; no synthetic fulfillment.
      });
      await page.setViewportSize(viewport);
      await page.goto(`${origin}/?page=strategies`);
      await openDraft(page, currentName);
      const panel = page.getByRole('region', { name: '历史回测', exact: true });
      await expect(panel.getByLabel('回测发布版本')).toHaveValue(currentRelease.id);
      await expect(panel.getByLabel('回测数据集')).toHaveValue(currentDataset.id);
      await expect(panel.getByRole('button', { name: '创建历史回测', exact: true })).toBeDisabled();
      await expect(panel.getByText('真实价格 · 受限历史研究', { exact: true })).toHaveCount(2);
      await expect(panel.getByText(/实际接收时间不能回填为历史可用时间/)).toBeVisible();
      await expect(panel.getByText(/不授予正式预测或前瞻模拟权限/)).toBeVisible();
      await panel.getByRole('button', { name: '查看回测报告', exact: true }).click();
      const report = panel.getByRole('region', { name: '历史回测报告', exact: true });
      await expect(report.getByText('真实价格 · 受限历史研究', { exact: true })).toBeVisible();
      await expect(report.getByText('-1.79%', { exact: true })).toBeVisible();
      await expect(report.getByText('8.05%', { exact: true })).toBeVisible();
      const chart = report.getByRole('img', { name: /^历史回测净值/ });
      await expect(chart).toBeVisible();
      await expect(chart.locator('canvas')).toBeVisible();
      await expect(report.getByRole('button', { name: '导出衍生报告 JSON' })).toBeDisabled();
      await expect(report.getByRole('button', { name: '导出净值 CSV' })).toBeDisabled();
      await expect(report.getByText('该数据集的衍生导出权限尚未确认。')).toBeVisible();
      await noOverflow(page);
      await page.evaluate(() => (document.activeElement as HTMLElement | null)?.blur());
      await report.screenshot({
        path: path.join(assets, `t14-real-backtest-${viewport.width}.png`),
        animations: 'disabled',
        style: '.site-header, .skip-link { visibility: hidden !important; }',
      });

      await report.locator('summary').filter({ hasText: '数据、成本与可复现清单' }).click();
      await expect(report.getByText(reportId, { exact: true })).toBeVisible();
      await expect(report.getByText(currentDataset.basis!.label, { exact: true })).toBeVisible();
      await expect(report.getByText('116 条；不提供原始 OHLC', { exact: true })).toBeVisible();
      await expect(report.getByText('116 / 116 条', { exact: true })).toBeVisible();
      await expect(
        report.getByText(frozenReport.dataset_basis!.captured_from!, { exact: true }).first(),
      ).toBeVisible();
      await expect(report.getByText('1000000', { exact: true })).toBeVisible();
      await expect(report.getByText(/日线开盘价仅是假设执行代理，不是逐笔成交证明/)).toBeVisible();
      await expect(
        report.getByRole('link', {
          name: 'https://www.baostock.com/mainContent?file=stockKData.md',
          exact: true,
        }),
      ).toBeVisible();
      await expect(
        report.getByText('docs/baostock-execution-review.md', { exact: true }),
      ).toBeVisible();
      await noOverflow(page);
      await page.evaluate(() => (document.activeElement as HTMLElement | null)?.blur());
      await report.screenshot({
        path: path.join(assets, `t14-real-backtest-${viewport.width}-evidence.png`),
        animations: 'disabled',
        style: '.site-header, .skip-link { visibility: hidden !important; }',
      });

      await openDraft(page, oldName);
      const previous = page.getByRole('region', { name: '历史回测', exact: true });
      await expect(previous.getByLabel('回测发布版本')).toHaveValue(oldRelease.id);
      await expect(
        previous.getByText(/当前发布版本收盘后 30 分钟决策，此数据集要求 180 分钟/),
      ).toBeVisible();
      await expect(previous.getByText(/复制\/新建草稿、调整延迟后校验并发布新版本/)).toBeVisible();
      await expect(
        previous.getByRole('button', { name: '创建历史回测', exact: true }),
      ).toBeDisabled();
      await noOverflow(page);
      expect(writes, '全部非 GET API 请求均拦截，且页面不能尝试写入').toEqual([]);
      expect(forbiddenReads, '历史回测不触发预测或模拟 API').toEqual([]);
      expect(foreignApi, '仅连接固定隔离 API').toEqual([]);
      expect(pageErrors).toEqual([]);
    });
  }
});
