import { spawn, type ChildProcess } from 'node:child_process';
import { once } from 'node:events';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { expect, test, type Page } from '@playwright/test';

// Real browser/API/PostgreSQL/worker acceptance. Never intercept or mock HTTP.
const enabled =
  process.env.LAICAI_STRATEGY_LIVE_E2E === '1' && process.env.LAICAI_E2E_DATABASE_ISOLATED === '1';
const root = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '../..');
const python = path.join(
  root,
  'backend',
  '.venv',
  process.platform === 'win32' ? 'Scripts/python.exe' : 'bin/python',
);
type Manifest = {
  instrument_id: string;
  dataset_id: string;
  bar_count: number;
  data_mode: 'fixture';
};
let server: ChildProcess | undefined;
let worker: ChildProcess | undefined;
let manifest: Manifest | undefined;
let draftId = '';
let releaseId = '';
let runId = '';
let reportId = '';
let strategyName = '';

async function stopOwned(child: ChildProcess | undefined) {
  // Operate only on the handle we spawned, never enumerate/kill port owners.
  if (!child?.pid || child.exitCode !== null || child.signalCode !== null) return;
  const exited = once(child, 'exit');
  let timeout: ReturnType<typeof setTimeout> | undefined;
  try {
    child.kill();
    if (child.exitCode !== null || child.signalCode !== null) return;
    await Promise.race([
      exited,
      new Promise<never>((_, reject) => {
        timeout = setTimeout(() => {
          child.kill('SIGKILL');
          reject(new Error('测试拥有的进程未及时退出，已强制结束该进程'));
        }, 5000);
      }),
    ]);
  } finally {
    clearTimeout(timeout);
  }
}

function spawnOwned(args: string[]) {
  const child = spawn(python, args, {
    cwd: root,
    env: { ...process.env, PYTHONUNBUFFERED: '1' },
    windowsHide: true,
    stdio: ['ignore', 'pipe', 'pipe'],
  });
  // Drain private driver logs without putting credentials into test artifacts.
  child.stderr!.on('data', () => undefined);
  return child;
}

async function openDraft(page: Page) {
  await page.goto('/?page=strategies');
  const sidebar = page.getByRole('complementary', { name: '策略列表' });
  await expect(sidebar.getByRole('list')).toBeVisible();
  const entry = sidebar.getByRole('button', {
    name: new RegExp(strategyName),
  });
  // Other independent acceptance cases may append newer drafts in the same test DB.
  const more = sidebar.getByRole('button', { name: /展开更多策略/ });
  for (let index = 0; index < 10 && !(await entry.count()) && (await more.count()); index++) {
    await more.click();
  }
  await expect(entry).toBeVisible();
  await entry.click();
  await expect(page.getByLabel('策略名称', { exact: true })).toHaveValue(strategyName);
  await expect(page.getByLabel('适用品种', { exact: true })).toHaveValue(manifest!.instrument_id);
}

async function openReport(page: Page) {
  await openDraft(page);
  await page.getByRole('button', { name: '查看回测报告', exact: true }).click();
  const report = page.getByRole('region', { name: '历史回测报告', exact: true });
  await expect(report.getByText('合成夹具回测 · 非真实收益', { exact: true })).toBeVisible();
  await expect(report.getByRole('img', { name: /^历史回测净值/ })).toBeVisible();
  return report;
}

test.describe('独立 PostgreSQL 策略与历史回测全栈验收', () => {
  test.describe.configure({ mode: 'serial', retries: 0 });
  test.use({ baseURL: 'http://127.0.0.1:8013' });
  test.skip(!enabled, '需要 LAICAI_STRATEGY_LIVE_E2E=1 与独立测试数据库声明');

  test.beforeAll(async ({ request }) => {
    test.setTimeout(60_000);
    if (!process.env.LAICAI_DATABASE_URL) throw new Error('独立测试数据库环境变量缺失');
    let output = '';
    let startupFailed = false;
    server = spawnOwned(['backend/tests/strategy_browser_fixture.py', '--port', '8013']);
    server.on('error', () => {
      startupFailed = true;
    });
    server.stdout!.setEncoding('utf8');
    server.stdout!.on('data', (chunk: string) => {
      output = (output + chunk).slice(-16_384);
      const line = output.split('\n').find((value) => value.startsWith('LAICAI_STRATEGY_FIXTURE='));
      if (line) {
        try {
          manifest = JSON.parse(line.slice('LAICAI_STRATEGY_FIXTURE='.length)) as Manifest;
        } catch {
          // Wait for a complete safe-manifest line; never echo process environment.
        }
      }
    });
    try {
      await expect
        .poll(
          async () => {
            if (startupFailed || server?.exitCode !== null)
              throw new Error('隔离服务启动失败，请检查开关、端口和迁移');
            if (!manifest) return false;
            const ready = await request.get('/api/v1/ready', { timeout: 1500 }).catch(() => null);
            if (!ready?.ok()) return false;
            const response = await request.get('/api/v1/instruments');
            const { items } = await response.json();
            return items.some((item: { id: string }) => item.id === manifest!.instrument_id);
          },
          { timeout: 45_000, intervals: [100, 250, 500] },
        )
        .toBe(true);
      expect(manifest!.instrument_id).toMatch(/^TEST:[A-F0-9]{32}$/);
      expect(manifest!.dataset_id).toMatch(/^[a-f0-9]{64}$/);
      expect(manifest!.bar_count).toBe(60);
      expect(manifest!.data_mode).toBe('fixture');
      strategyName = `浏览器真实链路验收 ${manifest!.instrument_id.slice(-8)}`;
    } catch (error) {
      await stopOwned(server);
      throw error;
    }
  });

  test.afterAll(async () => {
    // Immutable TEST histories are deliberately retained. Only owned processes are stopped.
    try {
      await stopOwned(worker);
    } finally {
      await stopOwned(server);
    }
  });

  test('浏览器实际创建保存校验发布，刷新可恢复且发布不启用调度', async ({
    page,
    request,
  }, testInfo) => {
    await testInfo.attach('isolated-strategy-manifest', {
      body: JSON.stringify(manifest, null, 2),
      contentType: 'application/json',
    });
    await page.goto('/?page=strategies');
    await page.getByRole('button', { name: '新建', exact: true }).click();
    await page
      .getByRole('region', { name: '从已登记的规则开始' })
      .getByRole('button', { name: /双均线趋势/ })
      .click();
    const created = page.waitForResponse(
      (response) =>
        response.url().endsWith('/strategies/drafts') && response.request().method() === 'POST',
    );
    await page.getByRole('button', { name: '创建草稿', exact: true }).click();
    const createdResponse = await created;
    expect(createdResponse.ok()).toBe(true);
    draftId = (await createdResponse.json()).id;
    await page.getByLabel('策略名称', { exact: true }).fill(strategyName);
    await page
      .getByLabel('研究假设', { exact: true })
      .fill('仅用合成 60 日日线验收不可变版本与历史核算，不能据此推断投资收益。');
    await page.getByRole('button', { name: '保存草稿', exact: true }).click();
    await expect(page.getByRole('button', { name: '保存草稿', exact: true })).toBeDisabled();
    await page.reload();
    await expect(page.getByLabel('策略名称', { exact: true })).toHaveValue(strategyName);
    await expect(page.getByLabel('适用品种', { exact: true })).toHaveValue(manifest!.instrument_id);
    await page.getByRole('button', { name: '校验已保存草稿', exact: true }).click();
    await expect(page.getByRole('button', { name: '发布此修订', exact: true })).toBeEnabled();
    await page.getByRole('button', { name: '发布此修订', exact: true }).click();
    await expect(page.getByRole('button', { name: '确认发布版本', exact: true })).toBeDisabled();
    await page.getByLabel('我理解发布只冻结研究配置，不启动调度，也不执行交易。').check();
    const published = page.waitForResponse(
      (response) =>
        response.url().endsWith(`/strategies/drafts/${draftId}/publish`) &&
        response.request().method() === 'POST',
    );
    await page.getByRole('button', { name: '确认发布版本', exact: true }).click();
    const publishedResponse = await published;
    expect(publishedResponse.ok()).toBe(true);
    const release = await publishedResponse.json();
    releaseId = release.id;
    expect(release.config.name).toBe(strategyName);
    expect(release.config.instrument_ids).toEqual([manifest!.instrument_id]);
    expect(release.instance.desired_state).toBe('disabled');
    expect(release.instance.actual_state).toBe('disabled');
    await expect(page.getByRole('button', { name: '启用观察调度', exact: true })).toBeVisible();
    const persisted = await request.get(`/api/v1/strategies/releases/${releaseId}`);
    expect(await persisted.json()).toEqual(release);
  });

  test('真实队列 Worker 生成固定报告，下载不泄露原始行情且刷新后仍可读取', async ({
    page,
    request,
  }, testInfo) => {
    test.setTimeout(90_000);
    await openDraft(page);
    await expect(page.getByRole('combobox', { name: '回测数据集', exact: true })).toHaveValue(
      manifest!.dataset_id,
    );
    await expect(page.getByRole('button', { name: '创建历史回测', exact: true })).toBeDisabled();
    await page.getByLabel('我理解这是历史回测，不是前瞻模拟或真实交易。').check();
    const submitted = page.waitForResponse(
      (response) =>
        response.url().endsWith('/backtests/runs') && response.request().method() === 'POST',
    );
    await page.getByRole('button', { name: '创建历史回测', exact: true }).click();
    const submittedResponse = await submitted;
    expect(submittedResponse.ok()).toBe(true);
    const queued = await submittedResponse.json();
    runId = queued.id;
    expect(queued.release_id).toBe(releaseId);
    expect(queued.dataset_id).toBe(manifest!.dataset_id);
    expect(queued.status).toBe('queued');
    expect(queued.report_id).toBeNull();
    let workerFailed = false;
    worker = spawnOwned(['-m', 'laicai.worker', '--once']);
    worker.on('error', () => {
      workerFailed = true;
    });
    worker.stdout!.on('data', () => undefined);
    await expect
      .poll(
        async () => {
          if (workerFailed || (worker?.exitCode !== null && worker?.exitCode !== 0))
            throw new Error('验收 Worker 启动或执行失败');
          const response = await request.get(`/api/v1/backtests/runs/${runId}`);
          const run = await response.json();
          if (['failed', 'cancelled'].includes(run.status))
            throw new Error(`测试回测未完成：${run.reason_code ?? run.status}`);
          reportId = run.report_id ?? '';
          return run.status;
        },
        { timeout: 60_000, intervals: [200, 500, 1000] },
      )
      .toBe('succeeded');
    await page.getByRole('button', { name: '刷新回测记录', exact: true }).click();
    await page.getByRole('button', { name: '查看回测报告', exact: true }).click();
    const report = page.getByRole('region', { name: '历史回测报告', exact: true });
    await expect(report.getByRole('img', { name: /^历史回测净值/ })).toBeVisible();
    const response = await request.get(`/api/v1/backtests/reports/${reportId}`);
    expect(response.ok()).toBe(true);
    const frozen = await response.json();
    expect(frozen.release_id).toBe(releaseId);
    expect(frozen.dataset_id).toBe(manifest!.dataset_id);
    expect(frozen.data_mode).toBe('fixture');
    expect(frozen.result.status).toBe('completed');
    const points = frozen.result.series;
    expect(points).toHaveLength(59);
    expect(frozen.result.strategy_metrics.nav).toBe(points.at(-1).strategy.nav);
    expect(frozen.result.benchmark_metrics.nav).toBe(points.at(-1).benchmark.nav);
    expect(frozen.result.manifest.input.bars_summary.count).toBe(60);
    expect(frozen.result.manifest.input).not.toHaveProperty('bars');
    expect(frozen.result.manifest.input.calendar).not.toHaveProperty('sessions');
    expect(JSON.stringify(frozen)).not.toMatch(/"(historical_volume|open_price|entitlements)"/);
    const download = page.waitForEvent('download');
    await report.getByRole('button', { name: '导出衍生报告 JSON', exact: true }).click();
    const artifact = await download;
    expect(artifact.suggestedFilename()).toBe(`backtest-${reportId}.json`);
    await artifact.saveAs(testInfo.outputPath('synthetic-derived-report.json'));
    const exported = await request.get(`/api/v1/backtests/reports/${reportId}/export?format=json`);
    const exportedBody = await exported.json();
    expect(exportedBody).toEqual(frozen);
    await page.reload();
    await page.getByRole('button', { name: '查看回测报告', exact: true }).click();
    await expect(
      page
        .getByRole('region', { name: '历史回测报告', exact: true })
        .getByRole('img', { name: /^历史回测净值/ }),
    ).toBeVisible();
    expect(await (await request.get(`/api/v1/backtests/reports/${reportId}`)).json()).toEqual(
      frozen,
    );
  });

  for (const viewport of [
    { width: 1440, height: 900 },
    { width: 1024, height: 768 },
    { width: 390, height: 844 },
  ]) {
    test(`真实持久化策略和回测报告 ${viewport.width} 同页响应式验收`, async ({
      page,
    }, testInfo) => {
      await page.setViewportSize(viewport);
      const report = await openReport(page);
      await report.getByText('数据、成本与可复现清单', { exact: true }).click();
      await expect(report.getByText(reportId, { exact: true })).toBeVisible();
      await expect(report.getByText(manifest!.dataset_id, { exact: true })).toBeVisible();
      expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(
        true,
      );
      await page.screenshot({
        path: testInfo.outputPath(`strategy-live-${viewport.width}.png`),
        fullPage: true,
        animations: 'disabled',
      });
      await report.evaluate((element) => element.scrollIntoView({ block: 'start' }));
      const reportTitleTop = await report
        .getByRole('heading', { name: '历史回测报告', exact: true })
        .evaluate((element) => element.getBoundingClientRect().top);
      const headerBottom = await page
        .locator('.site-header')
        .evaluate((element) => element.getBoundingClientRect().bottom);
      expect(reportTitleTop).toBeGreaterThanOrEqual(headerBottom);
      await testInfo.attach('report-scroll-position', {
        body: JSON.stringify({ viewport, reportTitleTop, headerBottom }, null, 2),
        contentType: 'application/json',
      });
      console.log(
        `Report scroll ${viewport.width}: title.top=${reportTitleTop}, header.bottom=${headerBottom}`,
      );
      await page.screenshot({
        path: testInfo.outputPath(`strategy-report-${viewport.width}.png`),
        animations: 'disabled',
      });
    });
  }
});
