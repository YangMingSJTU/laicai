import { spawn, type ChildProcess } from 'node:child_process';
import { once } from 'node:events';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { expect, test, type Page } from '@playwright/test';

// Real HTTP acceptance, never page.route()/route.fulfill(). No production catalog bypass.
const enabled =
  process.env.LAICAI_RESEARCH_LIVE_E2E === '1' && process.env.LAICAI_E2E_DATABASE_ISOLATED === '1';
const root = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '../..');
type Manifest = {
  instrument_id: string;
  snapshot_id: string;
  observation_id: string;
  observation_count: number;
  bar_count: number;
  quote_close: string;
  decision_date: string;
  kind: 'formal' | 'initialization';
};
let server: ChildProcess | undefined;
let manifest: Manifest | undefined;

async function stopOwnedServer() {
  const child = server;
  server = undefined;
  // spawn errors have no PID and may never emit exit. Never wait on or kill them.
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
          reject(new Error('隔离服务未及时退出；已强制结束本测试启动的进程'));
        }, 5000);
      }),
    ]);
  } finally {
    clearTimeout(timeout);
  }
}

async function openSnapshot(page: Page) {
  await page.goto('/?page=market');
  await expect(page.getByText('工程验收夹具 · 非真实行情')).toBeVisible();
  await expect(page.getByRole('region', { name: '当前品种' })).toContainText(
    manifest!.instrument_id,
  );
  await expect(page.getByRole('region', { name: '当前品种' })).toContainText(
    Number(manifest!.quote_close).toFixed(3),
  );
  await expect(page.getByRole('img', { name: /测试夹具日线收盘价走势图/ })).toBeVisible();
  await expect(page.getByRole('complementary', { name: '当前策略观察' })).toContainText('偏多');
  await expect(page.getByRole('button', { name: '展开依据', exact: true })).toHaveCount(3);
}

test.describe('独立 PostgreSQL 已发布快照全栈验收', () => {
  test.describe.configure({ mode: 'serial', retries: 0 });
  test.use({ baseURL: 'http://127.0.0.1:8011' });
  test.skip(!enabled, '需要 LAICAI_RESEARCH_LIVE_E2E=1 与独立测试数据库声明');

  test.beforeAll(async ({ request }) => {
    test.setTimeout(60_000);
    if (!process.env.LAICAI_DATABASE_URL) throw new Error('独立测试数据库环境变量缺失');
    const python = path.join(
      root,
      'backend',
      '.venv',
      process.platform === 'win32' ? 'Scripts/python.exe' : 'bin/python',
    );
    let output = '';
    let startupError: Error | undefined;
    server = spawn(python, ['backend/tests/snapshot_browser_fixture.py', '--port', '8011'], {
      cwd: root,
      env: { ...process.env, PYTHONUNBUFFERED: '1' },
      windowsHide: true,
      stdio: ['ignore', 'pipe', 'pipe'],
    });
    server.on('error', (error) => {
      startupError = error;
    });
    server.stdout!.setEncoding('utf8');
    server.stdout!.on('data', (chunk: string) => {
      output = (output + chunk).slice(-16_384);
      const line = output.split('\n').find((value) => value.startsWith('LAICAI_BROWSER_FIXTURE='));
      if (line) {
        try {
          manifest = JSON.parse(line.slice('LAICAI_BROWSER_FIXTURE='.length)) as Manifest;
        } catch {
          // Wait for the remainder of this stdout chunk; never expose environment values.
        }
      }
    });
    // Drain, but do not publish child logs that might include driver connection details.
    server.stderr!.on('data', () => undefined);
    try {
      await expect
        .poll(
          async () => {
            if (startupError) throw new Error('无法启动隔离验收服务');
            if (server?.exitCode !== null) throw new Error('隔离服务提前退出，请检查开关和迁移');
            if (!manifest) return false;
            const response = await request
              .get('/api/v1/ready', { timeout: 1500 })
              .catch(() => null);
            if (!response?.ok()) return false;
            const catalog = await request.get('/api/v1/instruments');
            const { items } = await catalog.json();
            return items.some((item: { id: string }) => item.id === manifest!.instrument_id);
          },
          { timeout: 45_000, intervals: [100, 250, 500] },
        )
        .toBe(true);
      expect(manifest!.instrument_id).toMatch(/^TEST:[A-F0-9]{32}$/);
      expect(manifest!.observation_count).toBe(25);
      expect(manifest!.bar_count).toBe(44);
    } catch (error) {
      await stopOwnedServer();
      throw error;
    }
  });

  test.afterAll(async () => {
    // Only our spawned process is terminated; immutable TEST history is intentionally retained.
    await stopOwnedServer();
  });

  test('真实 API 报价、固定快照曲线、观察分页与证据在同页联通', async ({
    page,
    request,
  }, testInfo) => {
    await testInfo.attach('isolated-fixture-manifest', {
      body: JSON.stringify(manifest, null, 2),
      contentType: 'application/json',
    });
    const calls: URL[] = [];
    page.on('request', (request) => {
      const url = new URL(request.url());
      if (/\/(bars|observations)$/.test(url.pathname)) calls.push(url);
    });
    await openSnapshot(page);
    const overviewResponse = await request.get(
      `/api/v1/instruments/${encodeURIComponent(manifest!.instrument_id)}/overview`,
    );
    expect(overviewResponse.ok()).toBe(true);
    const overview = await overviewResponse.json();
    expect(overview.data_mode).toBe('fixture');
    expect(overview.view_context.snapshot_id).toBe(manifest!.snapshot_id);
    expect(overview.strategy.id).toBe(manifest!.observation_id);
    expect(overview.strategy.kind).toBe(manifest!.kind);
    await page.getByRole('button', { name: '1 年', exact: true }).click();
    await expect
      .poll(() =>
        calls
          .filter((url) => url.pathname.endsWith('/bars'))
          .at(-1)
          ?.searchParams.get('interval'),
      )
      .toBe('1y');
    await page.getByRole('link', { name: '策略观察', exact: true }).click();
    await expect(page).toHaveURL(/#real-observations$/);
    await page.getByRole('button', { name: '展开依据', exact: true }).first().click();
    const table = page.getByRole('table');
    await expect(table).toBeVisible();
    await expect(table.getByRole('row')).toHaveCount(21);
    await expect(page.getByText(manifest!.snapshot_id, { exact: true })).toBeVisible();
    await page.getByRole('button', { name: '再加载 20 条观察' }).click();
    await expect(page.getByRole('button', { name: /展开依据|收起依据/ })).toHaveCount(23);
    await page.getByRole('button', { name: '再加载 20 条观察' }).click();
    await expect(page.getByRole('button', { name: /展开依据|收起依据/ })).toHaveCount(25);
    await expect(page.getByRole('button', { name: '再加载 20 条观察' })).toHaveCount(0);
    await page.getByRole('button', { name: '展开来源' }).click();
    const provenance = page.getByRole('region', { name: '数据来源与版本' });
    await expect(provenance).toContainText(manifest!.snapshot_id);
    await expect(provenance).toContainText('synthetic-browser-v1');
    await expect(provenance).toContainText('这是测试来源，不是已获准的真实行情源');
    expect(new Set(calls.map((url) => url.searchParams.get('view_context')))).toEqual(
      new Set([overview.view_context.id]),
    );
    expect(calls.filter((url) => url.searchParams.has('cursor'))).toHaveLength(2);
    await page.getByRole('button', { name: /查看 沪深300 ETF/ }).click();
    await expect(page.getByRole('heading', { name: '真实行情还没有就绪' })).toBeVisible();
    await expect(page.getByText('工程验收夹具 · 非真实行情')).toHaveCount(0);
    const candidate = await request.get('/api/v1/instruments/XSHG%3A510300/overview');
    expect((await candidate.json()).data_mode).toBe('unavailable');
    await page.getByRole('button', { name: /查看 链路验收 ETF/ }).click();
    await expect(page.getByText('工程验收夹具 · 非真实行情')).toBeVisible();
  });

  for (const viewport of [
    { width: 1440, height: 900 },
    { width: 1024, height: 768 },
    { width: 390, height: 844 },
  ]) {
    test(`已构建页面 ${viewport.width} 布局与截图验收`, async ({ page }, testInfo) => {
      await page.setViewportSize(viewport);
      await openSnapshot(page);
      await expect(page.getByRole('heading', { name: '策略观察记录' })).toBeAttached();
      expect(
        await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth),
      ).toBe(true);
      await page.screenshot({
        path: testInfo.outputPath(`research-live-${viewport.width}.png`),
        fullPage: true,
        animations: 'disabled',
      });
    });
  }
});
