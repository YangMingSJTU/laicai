import { spawn, type ChildProcess } from 'node:child_process';
import { once } from 'node:events';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { expect, test, type Page } from '@playwright/test';

// Opt-in true HTTP + PostgreSQL + independent worker. No page.route or fabricated responses.
const enabled =
  process.env.LAICAI_PREDICTION_LIVE_E2E === '1' &&
  process.env.LAICAI_E2E_DATABASE_ISOLATED === '1';
const root = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '../..');
const python = path.join(
  root,
  'backend',
  '.venv',
  process.platform === 'win32' ? 'Scripts/python.exe' : 'bin/python',
);
const children = new Set<ChildProcess>();
type Manifest = {
  instrument_id: string;
  draft_id: string;
  release_id: string;
  strategy_name: string;
  prediction_count: number;
  expected_valid: number;
  expected_missing: number;
  revised_prediction_id: string;
  data_mode: 'fixture';
};
type Evaluation = {
  id: string;
  version: number;
  realized_return: string | null;
  hit: boolean | null;
};
type Row = {
  id: string;
  kind: string;
  status: string;
  generated_at: string;
  start_close_at: string;
  use_review: null;
  evaluation: Evaluation | null;
};
type View = {
  context: string;
  summary: {
    total: number;
    valid: number;
    missing: number;
    hits: number;
    awaiting_evaluation: number;
    hit_rate: string | null;
  };
  items: Row[];
  next_cursor: string | null;
};
let manifest: Manifest;
let pinned: View;
let original: Row;

function spawnOwned(args: string[]) {
  const child = spawn(python, args, {
    cwd: root,
    env: { ...process.env, PYTHONUNBUFFERED: '1' },
    windowsHide: true,
    stdio: ['ignore', 'pipe', 'pipe'],
  });
  children.add(child);
  child.stderr!.on('data', () => undefined); // Never publish driver URLs or environment values.
  return child;
}
async function stopOwned(child: ChildProcess) {
  if (!child.pid || child.exitCode !== null || child.signalCode !== null) return;
  const exited = once(child, 'exit');
  let timeout: ReturnType<typeof setTimeout> | undefined;
  try {
    child.kill();
    await Promise.race([
      exited,
      new Promise<never>((_, reject) => {
        timeout = setTimeout(() => {
          child.kill('SIGKILL');
          reject(new Error('测试拥有的进程退出超时'));
        }, 5000);
      }),
    ]);
  } finally {
    clearTimeout(timeout);
  }
}
async function command(args: string[]) {
  const child = spawnOwned(args);
  child.stdout!.on('data', () => undefined);
  let failed = false;
  child.on('error', () => {
    failed = true;
  });
  await expect
    .poll(
      () => {
        if (failed || (child.exitCode !== null && child.exitCode !== 0))
          throw new Error('隔离预测验收子进程失败');
        return child.exitCode;
      },
      { timeout: 30_000, intervals: [100, 250, 500] },
    )
    .toBe(0);
}
function responseFor(page: Page) {
  return page.waitForResponse((response) => {
    const url = new URL(response.url());
    return (
      url.pathname === `/api/v1/predictions/releases/${manifest.release_id}` &&
      url.searchParams.get('scope') === 'backfill' &&
      !url.searchParams.has('cursor')
    );
  });
}
async function openRecords(page: Page) {
  await page.goto('/?page=strategies');
  const sidebar = page.getByRole('complementary', { name: '策略列表' });
  await expect(sidebar.getByRole('list')).toBeVisible();
  const search = sidebar.getByRole('searchbox');
  if (await search.count()) await search.fill(manifest.strategy_name);
  await sidebar.getByRole('button', { name: new RegExp(manifest.strategy_name) }).click();
  const panel = page.getByRole('region', { name: '预测记录与评价', exact: true });
  await expect(panel.getByRole('combobox', { name: '预测发布版本' })).toHaveValue(
    manifest.release_id,
  );
  const loaded = responseFor(page);
  await panel.getByRole('tab', { name: '历史回填', exact: true }).click();
  const response = await loaded;
  expect(response.ok()).toBe(true);
  const view = (await response.json()) as View;
  await expect(panel.getByText('合成夹具预测 · 非真实市场结果', { exact: true })).toBeVisible();
  return { panel, view };
}

test.describe('独立 PostgreSQL 预测与到期评价真实链路', () => {
  test.describe.configure({ mode: 'serial', retries: 0 });
  test.use({ baseURL: 'http://127.0.0.1:8015' });
  test.skip(!enabled, '需要预测真实验收与数据库隔离双开关');

  test.beforeAll(async ({ request }) => {
    test.setTimeout(60_000);
    if (!process.env.LAICAI_DATABASE_URL) throw new Error('缺少独立测试数据库配置');
    const server = spawnOwned(['backend/tests/prediction_browser_fixture.py', '--port', '8015']);
    let output = '';
    let failed = false;
    server.on('error', () => {
      failed = true;
    });
    server.stdout!.setEncoding('utf8');
    server.stdout!.on('data', (chunk: string) => {
      output = (output + chunk).slice(-16_384);
      const line = output
        .split('\n')
        .find((value) => value.startsWith('LAICAI_PREDICTION_FIXTURE='));
      if (line)
        try {
          manifest = JSON.parse(line.slice('LAICAI_PREDICTION_FIXTURE='.length)) as Manifest;
        } catch {
          /* wait for complete safe manifest */
        }
    });
    try {
      await expect
        .poll(
          async () => {
            if (failed || server.exitCode !== null)
              throw new Error('隔离预测服务启动失败，请检查开关、端口和迁移');
            if (!manifest) return false;
            return (
              (await request.get('/api/v1/ready', { timeout: 1500 }).catch(() => null))?.ok() ??
              false
            );
          },
          { timeout: 45_000, intervals: [100, 250, 500] },
        )
        .toBe(true);
      expect(manifest.instrument_id).toMatch(/^TEST:[A-F0-9]{32}$/);
      expect(manifest.prediction_count).toBe(22);
      expect(manifest.data_mode).toBe('fixture');
    } catch (error) {
      await stopOwned(server);
      throw error;
    }
  });
  test.afterAll(async () => {
    const results = await Promise.allSettled([...children].map(stopOwned));
    expect(results.every((result) => result.status === 'fulfilled')).toBe(true);
  });

  test('后台自动评价22条补算，缺失与有效样本分开且分页固定上下文', async ({
    page,
    request,
  }, testInfo) => {
    test.setTimeout(90_000);
    await testInfo.attach('synthetic-prediction-manifest', {
      body: JSON.stringify(manifest, null, 2),
      contentType: 'application/json',
    });
    const formal = await request.get(
      `/api/v1/predictions/releases/${manifest.release_id}?scope=formal`,
    );
    expect((await formal.json()).summary.total).toBe(0);
    const { panel, view } = await openRecords(page);
    expect(view.summary.total).toBe(22);
    expect(view.summary.awaiting_evaluation).toBe(22);
    expect(view.summary.valid).toBe(0);
    expect(view.summary.hit_rate).toBeNull();
    expect(view.items.every((row) => row.use_review === null)).toBe(true);
    expect(
      view.items.every(
        (row) =>
          row.kind === 'backfill' && Date.parse(row.generated_at) > Date.parse(row.start_close_at),
      ),
    ).toBe(true);
    await expect(panel.getByRole('article')).toHaveCount(20);
    await expect(panel.getByText('到期待评估', { exact: true })).toHaveCount(20);
    await command(['-m', 'laicai.worker', '--once']);
    // Worker completion alone cannot mutate the already pinned browser cohort.
    await expect(panel.getByText('到期待评估', { exact: true })).toHaveCount(20);
    const frozen = await request.get(
      `/api/v1/predictions/releases/${manifest.release_id}?scope=backfill&context=${encodeURIComponent(view.context)}`,
    );
    expect((await frozen.json()).summary).toEqual(view.summary);
    const refreshed = responseFor(page);
    await panel.getByRole('button', { name: '刷新整个预测记录区', exact: true }).click();
    pinned = (await (await refreshed).json()) as View;
    expect(pinned.summary.valid).toBe(manifest.expected_valid);
    expect(pinned.summary.missing).toBe(manifest.expected_missing);
    expect(pinned.summary.awaiting_evaluation).toBe(0);
    expect(pinned.summary.hits).toBe(17);
    original = pinned.items.find((row) => row.id === manifest.revised_prediction_id)!;
    expect(original.evaluation?.version).toBe(1);
    const paginated = page.waitForResponse(
      (response) =>
        new URL(response.url()).searchParams.has('cursor') &&
        response.url().includes('/predictions/releases/'),
    );
    await panel.getByRole('button', { name: '再读取 20 条预测记录', exact: true }).click();
    const second = (await (await paginated).json()) as View;
    expect(second.context).toBe(pinned.context);
    expect(second.summary).toEqual(pinned.summary);
    expect([...pinned.items, ...second.items].every((row) => row.use_review === null)).toBe(true);
    await expect(panel.getByRole('article')).toHaveCount(22);
    expect(new Set([...pinned.items, ...second.items].map((row) => row.id)).size).toBe(22);
  });

  test('内部CLI修订到期bar，Worker追加v2，旧上下文不变并可下载脱敏JSON和CSV', async ({
    page,
    request,
  }, testInfo) => {
    test.setTimeout(90_000);
    const { panel, view } = await openRecords(page);
    const row = panel.getByRole('article', {
      name: `预测记录 ${manifest.revised_prediction_id}`,
      exact: true,
    });
    await row.getByText('展开解释、时点与来源', { exact: true }).click();
    await row.getByText('查看评估修订记录', { exact: true }).click();
    await expect(row.getByText('评估 v1 · 已评估 · 命中', { exact: true })).toBeVisible();
    await command([
      'backend/tests/prediction_browser_fixture.py',
      '--revise',
      manifest.instrument_id,
    ]);
    await command(['-m', 'laicai.worker', '--once']);
    const unchanged = await request.get(
      `/api/v1/predictions/releases/${manifest.release_id}?scope=backfill&context=${encodeURIComponent(view.context)}`,
    );
    const unchangedView = (await unchanged.json()) as View;
    expect(unchangedView.items.find((item) => item.id === original.id)?.evaluation).toEqual(
      original.evaluation,
    );
    await expect(row.getByText('评估 v1 · 已评估 · 命中', { exact: true })).toBeVisible();
    const refreshed = responseFor(page);
    await panel.getByRole('button', { name: '刷新整个预测记录区', exact: true }).click();
    const current = (await (await refreshed).json()) as View;
    const revised = current.items.find((item) => item.id === original.id)!;
    expect(revised.id).toBe(original.id);
    expect(revised.evaluation?.version).toBe(2);
    expect(revised.evaluation?.hit).toBe(false);
    expect(revised.evaluation?.realized_return).not.toBe(original.evaluation?.realized_return);
    expect(current.summary.valid).toBe(17);
    expect(current.summary.missing).toBe(5);
    expect(current.summary.hits).toBe(16);
    await row.getByText('展开解释、时点与来源', { exact: true }).click();
    await row.getByText('查看评估修订记录', { exact: true }).click();
    await expect(row.getByText('评估 v2 · 已评估 · 未命中', { exact: true })).toBeVisible();
    await expect(row.getByText('评估 v1 · 已评估 · 命中', { exact: true })).toBeVisible();
    for (const format of ['json', 'csv'] as const) {
      const download = page.waitForEvent('download');
      await row
        .getByRole('button', { name: `下载本条 ${format.toUpperCase()}`, exact: true })
        .click();
      const artifact = await download;
      expect(artifact.suggestedFilename()).toBe(`prediction-${original.id}.${format}`);
      await artifact.saveAs(testInfo.outputPath(`synthetic-prediction.${format}`));
      const response = await request.get(
        `/api/v1/predictions/${original.id}/export?format=${format}&context=${encodeURIComponent(current.context)}`,
      );
      expect(response.ok()).toBe(true);
      const content = await response.text();
      expect(content).toContain('fixture');
      expect(content).not.toMatch(/"(bars|open|high|low|close|volume|turnover|source_evidence)"/);
      if (format === 'json') {
        const record = JSON.parse(content).record;
        expect(record.evaluation.version).toBe(2);
        expect(record.use_review).toBeNull();
      }
    }
  });

  for (const viewport of [
    { width: 1440, height: 900 },
    { width: 1024, height: 768 },
    { width: 390, height: 844 },
  ]) {
    test(`预测统计与同页展开 ${viewport.width} 真实响应式截图`, async ({ page }, testInfo) => {
      await page.setViewportSize(viewport);
      const { panel, view } = await openRecords(page);
      expect(view.summary.valid).toBe(17);
      expect(view.summary.missing).toBe(5);
      expect(view.summary.hits).toBe(16);
      await panel.evaluate((element) => element.scrollIntoView({ block: 'start' }));
      await page.evaluate(() => window.scrollBy(0, -120));
      const titleTop = await panel
        .getByRole('heading', { name: '预测记录与评价', exact: true })
        .evaluate((element) => element.getBoundingClientRect().top);
      const headerBottom = await page
        .locator('.site-header')
        .evaluate((element) => element.getBoundingClientRect().bottom);
      expect(titleTop).toBeGreaterThanOrEqual(headerBottom);
      expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(
        true,
      );
      await testInfo.attach('prediction-scroll-position', {
        body: JSON.stringify({ viewport, titleTop, headerBottom }),
        contentType: 'application/json',
      });
      await page.screenshot({
        path: testInfo.outputPath(`prediction-${viewport.width}.png`),
        animations: 'disabled',
      });
    });
  }
});
