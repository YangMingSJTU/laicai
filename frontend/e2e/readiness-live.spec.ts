import { spawn, type ChildProcess } from 'node:child_process';
import { once } from 'node:events';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { expect, test } from '@playwright/test';

const enabled =
  process.env.LAICAI_READINESS_LIVE_E2E === '1' && process.env.LAICAI_E2E_DATABASE_ISOLATED === '1';
const root = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '../..');
const python = path.join(
  root,
  'backend',
  '.venv',
  process.platform === 'win32' ? 'Scripts/python.exe' : 'bin/python',
);
let server: ChildProcess | undefined;
async function stopOwned() {
  if (!server?.pid || server.exitCode !== null || server.signalCode !== null) return;
  const exited = once(server, 'exit');
  let timer: ReturnType<typeof setTimeout> | undefined;
  try {
    server.kill();
    await Promise.race([
      exited,
      new Promise<never>((_, reject) => {
        timer = setTimeout(() => {
          server?.kill('SIGKILL');
          reject(new Error('只读验收进程退出超时'));
        }, 5000);
      }),
    ]);
  } finally {
    clearTimeout(timer);
  }
}

test.describe('真实服务数据就绪页面（不注册行情来源）', () => {
  test.describe.configure({ mode: 'serial', retries: 0 });
  test.use({ baseURL: 'http://127.0.0.1:8016' });
  test.skip(!enabled, '需要只读就绪验收与数据库隔离双开关');
  test.beforeAll(async ({ request }) => {
    test.setTimeout(60_000);
    server = spawn(python, ['backend/tests/readiness_browser_fixture.py', '--port', '8016'], {
      cwd: root,
      env: { ...process.env, PYTHONUNBUFFERED: '1' },
      windowsHide: true,
      stdio: ['ignore', 'pipe', 'pipe'],
    });
    let output = '';
    let failed = false;
    server.on('error', () => {
      failed = true;
    });
    server.stderr!.on('data', () => undefined);
    server.stdout!.setEncoding('utf8');
    server.stdout!.on('data', (chunk: string) => {
      output = (output + chunk).slice(-4096);
    });
    try {
      await expect
        .poll(
          async () => {
            if (failed || server!.exitCode !== null) throw new Error('只读验收服务启动失败');
            if (!output.includes('LAICAI_READINESS_READY=')) return false;
            return (
              (await request.get('/api/v1/ready', { timeout: 1500 }).catch(() => null))?.ok() ??
              false
            );
          },
          { timeout: 45_000, intervals: [100, 250, 500] },
        )
        .toBe(true);
    } catch (error) {
      await stopOwned();
      throw error;
    }
  });
  test.afterAll(stopOwned);

  test('真实接口固定服务时钟，四项缺证据且模拟启用被拒绝', async ({ request }) => {
    const response = await request.get('/api/v1/simulations/readiness?instrument_id=XSHG%3A510300');
    expect(response.ok()).toBe(true);
    expect(response.headers()['cache-control']).toBe('no-store');
    const result = await response.json();
    expect(result).toMatchObject({
      status: 'blocked',
      data_mode: 'unavailable',
      formal_data_ready: false,
      fixture_data_ready: false,
      simulation_enabled: false,
      next_session: null,
    });
    expect(result.capabilities).toHaveLength(4);
    expect(result.reasons).toHaveLength(4);
    expect(
      result.reasons.every((reason: { code: string }) => reason.code === 'EVIDENCE_MISSING'),
    ).toBe(true);
    expect(Math.abs(Date.now() - Date.parse(result.checked_at))).toBeLessThan(30_000);
    expect(
      (
        await request.get('/api/v1/simulations/readiness?instrument_id=XSHG%3A510300&now=2020')
      ).status(),
    ).toBe(422);
    expect(
      (await request.get('/api/v1/simulations/readiness?instrument_id=TEST%3AX')).status(),
    ).toBe(404);
    expect((await request.post('/api/v1/simulations', { data: {} })).status()).toBe(403);
  });

  test('页面同页读取真实门禁，刷新与展开不采集、不开户', async ({ page }) => {
    const writes: string[] = [];
    page.on('request', (request) => {
      if (request.method() !== 'GET') writes.push(request.url());
    });
    await page.goto('/?page=simulation');
    const panel = page.getByRole('region', { name: '模拟数据就绪检查' });
    await expect(panel.getByText('0 / 4 项数据前置通过')).toBeVisible();
    await expect(panel.getByRole('article')).toHaveCount(4);
    await expect(panel.getByText('尚未通过', { exact: true })).toHaveCount(4);
    await expect(panel.getByRole('button', { name: /开户|创建账户|开始模拟/ })).toHaveCount(0);
    await panel.getByText('展开证据与阻断原因', { exact: true }).click();
    await expect(panel.getByText('未接入 · 不使用演示数据兜底')).toBeVisible();
    await expect(panel.getByText('无可用窗口，不按工作日猜测')).toBeVisible();
    const refreshed = page.waitForResponse(
      (response) => response.url().includes('/simulations/readiness') && response.ok(),
    );
    await panel.getByRole('button', { name: '重新核验' }).click();
    await refreshed;
    await page.reload();
    await expect(panel.getByText('0 / 4 项数据前置通过')).toBeVisible();
    expect(writes).toEqual([]);
    await panel.getByRole('button', { name: '返回市场观察' }).click();
    await expect(page).toHaveURL(/page=market/);
  });

  for (const viewport of [
    { width: 1440, height: 900 },
    { width: 1024, height: 768 },
    { width: 390, height: 844 },
  ]) {
    test(`${viewport.width} 实际服务同页布局`, async ({ page }, testInfo) => {
      await page.setViewportSize(viewport);
      await page.goto('/?page=simulation');
      const panel = page.getByRole('region', { name: '模拟数据就绪检查' });
      await expect(panel.getByText('0 / 4 项数据前置通过')).toBeVisible();
      expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(
        true,
      );
      await page.screenshot({
        path: testInfo.outputPath(`readiness-${viewport.width}.png`),
        fullPage: true,
        animations: 'disabled',
      });
      await panel.getByText('展开证据与阻断原因', { exact: true }).click();
      await expect(panel.getByText('未接入 · 不使用演示数据兜底')).toBeVisible();
      expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(
        true,
      );
      await page.screenshot({
        path: testInfo.outputPath(`readiness-details-${viewport.width}.png`),
        fullPage: true,
        animations: 'disabled',
      });
    });
  }
});
