import { openAdvancedTools } from './advanced-tools';
import { spawn, type ChildProcess } from 'node:child_process';
import { once } from 'node:events';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { expect, test, type APIRequestContext, type Page } from '@playwright/test';

const enabled =
  process.env.LAICAI_CATEGORY_LIVE_E2E === '1' && process.env.LAICAI_E2E_DATABASE_ISOLATED === '1';
const root = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '../..');
const python = path.join(
  root,
  'backend',
  '.venv',
  process.platform === 'win32' ? 'Scripts/python.exe' : 'bin/python',
);
const fixture = 'backend/tests/catalog_browser_fixture.py';
type GuardedState = Record<string, { count: number; sha256: string }>;
type Manifest = {
  gold: { instrument_id: string; snapshot_id: string; quote_close: string; bar_count: number };
  normal: { instrument_id: string; snapshot_id: string; quote_close: string; bar_count: number };
  peers: { id: string; currency: string; timezone: string }[];
  guarded_state: GuardedState;
};
let server: ChildProcess | undefined;
let manifest: Manifest;
let baseline: GuardedState;
const ownedMemberships = new Map<string, string>();

async function stopServer() {
  const child = server;
  server = undefined;
  if (!child?.pid || child.exitCode !== null || child.signalCode !== null) return;
  const exited = once(child, 'exit');
  let timeout: ReturnType<typeof setTimeout> | undefined;
  try {
    child.kill();
    await Promise.race([
      exited,
      new Promise<never>((_, reject) => {
        timeout = setTimeout(() => {
          child.kill('SIGKILL');
          reject(new Error('仅本测试拥有的分类 API 未及时退出'));
        }, 5000);
      }),
    ]);
  } finally {
    clearTimeout(timeout);
  }
}

async function startServer(request: APIRequestContext, retired = false) {
  let output = '';
  let received: Manifest | undefined;
  let startupError = false;
  server = spawn(python, [fixture, ...(retired ? ['--retire-gold'] : [])], {
    cwd: root,
    env: { ...process.env, PYTHONUNBUFFERED: '1', PYTHONIOENCODING: 'utf-8' },
    windowsHide: true,
    stdio: ['ignore', 'pipe', 'pipe'],
  });
  server.on('error', () => {
    startupError = true;
  });
  server.stderr!.on('data', () => undefined); // Driver errors may contain credentials.
  server.stdout!.setEncoding('utf8');
  server.stdout!.on('data', (chunk: string) => {
    output = (output + chunk).slice(-32_768);
    const line = output.split('\n').find((value) => value.startsWith('LAICAI_CATEGORY_FIXTURE='));
    if (line) {
      try {
        received = JSON.parse(line.slice('LAICAI_CATEGORY_FIXTURE='.length)) as Manifest;
      } catch {
        /* Wait for the complete JSON line. */
      }
    }
  });
  try {
    await expect
      .poll(
        async () => {
          if (startupError || server?.exitCode !== null)
            throw new Error('隔离分类 API 启动失败；检查开关、端口、迁移和专用数据库');
          if (!received) return false;
          return (
            (await request.get('/api/v1/ready', { timeout: 1500 }).catch(() => null))?.ok() ?? false
          );
        },
        { timeout: 35_000, intervals: [100, 250, 500] },
      )
      .toBe(true);
    manifest = received!;
    expect(manifest.gold.instrument_id).toMatch(/^TEST:[A-F0-9]{32}$/);
    expect(manifest.gold.bar_count).toBe(40);
    if (baseline) expect(manifest.guarded_state).toEqual(baseline);
    else baseline = manifest.guarded_state;
  } catch (error) {
    await stopServer();
    throw error;
  }
}

async function audit() {
  const child = spawn(python, [fixture, '--audit'], {
    cwd: root,
    env: { ...process.env, PYTHONIOENCODING: 'utf-8' },
    windowsHide: true,
    stdio: ['ignore', 'pipe', 'pipe'],
  });
  let output = '';
  child.stdout!.setEncoding('utf8');
  child.stdout!.on('data', (chunk: string) => {
    output += chunk;
  });
  child.stderr!.on('data', () => undefined);
  const [code] = await once(child, 'exit');
  expect(code, '只读金融/任务指纹审计成功').toBe(0);
  return JSON.parse(output) as GuardedState;
}

const catalog = (page: Page) => page.getByRole('region', { name: '品种目录与自选' });
async function expand(page: Page) {
  const button = page.getByRole('button', { name: '展开品种与自选' });
  if (await button.isVisible()) await button.click();
}
async function category(page: Page, label: string) {
  await page
    .getByRole('navigation', { name: '市场分类' })
    .getByRole('button', { name: new RegExp(`^${label}`) })
    .click();
}
async function openGold(page: Page) {
  await page.goto('/?page=market');
  await category(page, '贵金属');
  await expect(page.getByRole('region', { name: '当前品种' })).toContainText(
    manifest.gold.instrument_id,
  );
  await expect(page.getByText('工程验收夹具 · 非真实行情')).toBeVisible();
  await expect(page.getByRole('img', { name: /测试夹具日线收盘价走势图/ })).toBeVisible();
}
async function remember(response: Awaited<ReturnType<APIRequestContext['put']>>) {
  expect(response.status()).toBe(200);
  const saved = await response.json();
  ownedMemberships.set(saved.instrument.id, saved.added_at);
  return saved;
}

test.describe('分类、身份与仅行情 · 真实 API/PG/已构建页面', () => {
  test.describe.configure({ mode: 'serial', retries: 0 });
  test.use({ baseURL: 'http://127.0.0.1:8031' });
  test.skip(!enabled, '需要分类验收和数据库隔离双开关；不连接个人数据');
  test.beforeAll(async ({ request }) => {
    test.setTimeout(45_000);
    if (!process.env.LAICAI_DATABASE_URL) throw new Error('缺少专用分类数据库');
    await startServer(request);
    const existing = await (await request.get('/api/v1/watchlist')).json();
    expect(existing.items, '新测试库必须没有已有个人自选；绝不删除它们').toEqual([]);
  });
  test.afterAll(async ({ request }) => {
    try {
      if (server) {
        const response = await request.get('/api/v1/watchlist');
        if (response.ok()) {
          const { items } = await response.json();
          for (const [id, addedAt] of ownedMemberships) {
            if (
              items.some(
                (item: { instrument: { id: string }; added_at: string }) =>
                  item.instrument.id === id && item.added_at === addedAt,
              )
            ) {
              expect(
                (await request.delete(`/api/v1/watchlist/${encodeURIComponent(id)}`)).status(),
              ).toBe(204);
            }
          }
        }
        expect(await audit()).toEqual(baseline);
      }
    } finally {
      await stopServer();
    }
  });

  test('分类契约、同代码场所与 quote-only 固定上下文均不串用', async ({ request }, info) => {
    await info.attach('category-fixture-manifest', {
      body: JSON.stringify(manifest, null, 2),
      contentType: 'application/json',
    });
    const groups = await (await request.get('/api/v1/market-categories')).json();
    expect(groups.items.map((item: { id: string }) => item.id)).toEqual([
      'a-shares',
      'hong-kong',
      'us',
      'metals',
      'test-quotes',
    ]);
    for (const id of ['a-shares', 'metals', 'test-quotes']) {
      const result = await (
        await request.get('/api/v1/instruments', { params: { category_id: id } })
      ).json();
      expect(
        result.items.some((item: { id: string }) => item.id === manifest.gold.instrument_id),
      ).toBe(true);
    }
    for (const id of ['unknown', 'test-hidden'])
      expect(
        (await request.get('/api/v1/instruments', { params: { category_id: id } })).status(),
      ).toBe(404);
    const peers = await (
      await request.get('/api/v1/instruments', { params: { q: 'ETF001' } })
    ).json();
    expect(peers.items.map((item: { id: string }) => item.id)).toEqual([
      'XTA:ETF001',
      'XTB:ETF001',
    ]);
    expect(peers.items.map((item: { currency: string }) => item.currency)).toEqual(['USD', 'HKD']);
    const overviewPath = `/api/v1/instruments/${encodeURIComponent(manifest.gold.instrument_id)}`;
    const gold = await (await request.get(`${overviewPath}/overview`)).json();
    expect(gold.data_mode).toBe('fixture');
    expect(gold.quote.close).toBe(String(Number(manifest.gold.quote_close)));
    expect(gold.strategy).toBeNull();
    expect(gold.strategy_lagging).toBe(false);
    expect(gold.view_context.strategy_result_id).toBeNull();
    expect(gold.view_context.id).toContain(':none:');
    const history = await (
      await request.get(`${overviewPath}/observations`, {
        params: { view_context: gold.view_context.id },
      })
    ).json();
    expect(history.items).toEqual([]);
    expect(history.quality.reason_code).toBe('RESEARCH_DISABLED');
    const bars = await request.get(`${overviewPath}/bars`, {
      params: { view_context: gold.view_context.id, interval: '1y' },
    });
    expect(bars.ok()).toBe(true);
    const series = await bars.json();
    expect(series.items).toHaveLength(40);
    expect(series.view_context).toEqual(gold.view_context);
    const other = await (
      await request.get(
        `/api/v1/instruments/${encodeURIComponent(manifest.normal.instrument_id)}/overview`,
      )
    ).json();
    expect(other.strategy).not.toBeNull();
    expect(
      (
        await request.get(`${overviewPath}/bars`, {
          params: { view_context: other.view_context.id },
        })
      ).status(),
    ).toBe(409);
    expect(await audit()).toEqual(baseline);
  });

  test('跨分类星标去重、原时间保留、API 重启后仍持久化', async ({ page, request }) => {
    await openGold(page);
    const saving = page.waitForResponse(
      (response) => response.request().method() === 'PUT' && response.url().includes('/watchlist/'),
    );
    await catalog(page)
      .getByRole('button', { name: /^加入自选 TEST 黄金/ })
      .click();
    const savedResponse = await saving;
    expect(savedResponse.status()).toBe(200);
    const saved = await savedResponse.json();
    ownedMemberships.set(saved.instrument.id, saved.added_at);
    await expect(catalog(page).getByRole('button', { name: /^移出自选 TEST 黄金/ })).toBeEnabled();
    await category(page, 'A股');
    await expect(catalog(page).getByRole('button', { name: /^移出自选 TEST 黄金/ })).toBeEnabled();
    const attempts = await Promise.all(
      [0, 1, 2].map(() =>
        request.put(`/api/v1/watchlist/${encodeURIComponent(manifest.gold.instrument_id)}`),
      ),
    );
    for (const response of attempts) expect((await response.json()).added_at).toBe(saved.added_at);
    const entries = await (await request.get('/api/v1/watchlist')).json();
    expect(
      entries.items.filter(
        (item: { instrument: { id: string } }) =>
          item.instrument.id === manifest.gold.instrument_id,
      ),
    ).toHaveLength(1);
    await stopServer();
    await startServer(request);
    await page.reload();
    await expect(catalog(page).getByRole('button', { name: /^移出自选 TEST 黄金/ })).toBeEnabled();
    expect((await (await request.get('/api/v1/watchlist')).json()).items[0].added_at).toBe(
      saved.added_at,
    );
    await category(page, '贵金属');
    await catalog(page)
      .getByRole('button', { name: /^移出自选 TEST 黄金/ })
      .click();
    await expect(catalog(page).getByRole('button', { name: /^加入自选 TEST 黄金/ })).toBeEnabled();
    await category(page, 'A股');
    await expect(catalog(page).getByRole('button', { name: /^加入自选 TEST 黄金/ })).toBeEnabled();
    expect(await audit()).toEqual(baseline);
  });

  test('同代码不同场所独立选择、币种不串、自选各一条', async ({ page, request }) => {
    for (const peer of manifest.peers)
      await remember(await request.put(`/api/v1/watchlist/${encodeURIComponent(peer.id)}`));
    await page.goto('/?page=market');
    await category(page, 'A股');
    await expand(page);
    await catalog(page)
      .getByRole('button', { name: /^我的自选/ })
      .click();
    await catalog(page).getByRole('combobox', { name: '自选分类' }).selectOption('all');
    await page.getByRole('searchbox', { name: '搜索代码或名称' }).fill('ETF001');
    await expect(catalog(page).getByRole('button', { name: /^查看 TEST 同代码/ })).toHaveCount(2);
    for (const peer of manifest.peers) {
      await expand(page);
      await catalog(page)
        .getByRole('button', { name: /^我的自选/ })
        .click();
      await catalog(page).getByRole('combobox', { name: '自选分类' }).selectOption('all');
      await page.getByRole('searchbox', { name: '搜索代码或名称' }).fill('ETF001');
      await catalog(page)
        .getByRole('button', { name: new RegExp(`查看 .* ${peer.id}$`) })
        .click();
      const quote = page.getByRole('region', { name: '当前品种' });
      await expect(quote).toContainText(
        `${peer.id} · ${peer.id.split(':')[0]} · ${peer.currency} · ${peer.timezone}`,
      );
      await expect(quote.getByRole('heading', { name: '真实行情还没有就绪' })).toBeVisible();
      await expect(page.getByRole('img', { name: /测试夹具日线收盘价走势图/ })).toHaveCount(0);
    }
    const entries = await (await request.get('/api/v1/watchlist')).json();
    expect(
      entries.items.filter((item: { instrument: { id: string } }) =>
        item.instrument.id.endsWith(':ETF001'),
      ),
    ).toHaveLength(2);
  });

  test('各分类偏好、刷新与主导航往返恢复；空分类不残留报价', async ({ page }) => {
    await openGold(page);
    await page.getByRole('button', { name: '1 年', exact: true }).click();
    await page.getByRole('button', { name: '展开来源' }).click();
    await expect(page.getByRole('region', { name: '数据来源与版本' })).toContainText(
      manifest.gold.snapshot_id,
    );
    await expand(page);
    await page.getByRole('searchbox', { name: '搜索代码或名称' }).fill('黄金');
    await category(page, 'A股');
    await expand(page);
    await page.getByRole('searchbox', { name: '搜索代码或名称' }).fill('宽基');
    await catalog(page)
      .getByRole('button', { name: /^查看 TEST 宽基/ })
      .click();
    await expect(page.getByRole('region', { name: '当前品种' })).toContainText(
      manifest.normal.instrument_id,
    );
    await page.getByRole('button', { name: '6 月', exact: true }).click();
    await category(page, '贵金属');
    await expect(page.getByRole('button', { name: '1 年', exact: true })).toHaveAttribute(
      'aria-pressed',
      'true',
    );
    await expand(page);
    await expect(page.getByRole('searchbox', { name: '搜索代码或名称' })).toHaveValue('黄金');
    await page.reload();
    await expect(page.getByRole('button', { name: '1 年', exact: true })).toHaveAttribute(
      'aria-pressed',
      'true',
    );
    await expect(page.getByRole('button', { name: '收起来源' })).toBeVisible();
    await openAdvancedTools(page);
    await page
      .getByRole('navigation', { name: '主导航' })
      .getByRole('button', { name: /策略/ })
      .click();
    await page.goBack();
    await expect(page.getByRole('region', { name: '当前品种' })).toContainText(
      manifest.gold.instrument_id,
    );
    await expect(page.getByRole('button', { name: '1 年', exact: true })).toHaveAttribute(
      'aria-pressed',
      'true',
    );
    await page.goForward();
    await page
      .getByRole('navigation', { name: '主导航' })
      .getByRole('button', { name: /市场/ })
      .click();
    await expect(page.getByRole('button', { name: '1 年', exact: true })).toHaveAttribute(
      'aria-pressed',
      'true',
    );
    await category(page, '美股');
    await expect(page.getByRole('heading', { name: '该市场尚未接入行情' })).toBeVisible();
    await expect(page.getByRole('region', { name: '当前品种' })).toHaveCount(0);
    await expect(page.getByRole('img', { name: /测试夹具日线收盘价走势图/ })).toHaveCount(0);
    await page.reload();
    await expect(page.getByRole('heading', { name: '该市场尚未接入行情' })).toBeVisible();
    await category(page, '贵金属');
    await expect(page.getByRole('region', { name: '当前品种' })).toContainText(
      manifest.gold.instrument_id,
    );
    await expect(page.getByRole('button', { name: '1 年', exact: true })).toHaveAttribute(
      'aria-pressed',
      'true',
    );
  });

  for (const viewport of [
    { width: 1440, height: 900 },
    { width: 1024, height: 768 },
    { width: 390, height: 844 },
  ]) {
    test(`仅行情同页布局 ${viewport.width}：不请求研究、无溢出`, async ({ page }, info) => {
      const researchCalls: string[] = [];
      const errors: string[] = [];
      page.on('pageerror', (error) => errors.push(error.message));
      page.on('request', (request) => {
        if (
          /(\/(observations|collection)$|\/api\/v1\/(strategies|research|predictions|simulations|runs)(\/|$))/.test(
            new URL(request.url()).pathname,
          )
        )
          researchCalls.push(request.url());
      });
      await page.setViewportSize(viewport);
      await openGold(page);
      await expect(page.getByText('仅行情', { exact: true })).toBeVisible();
      await expect(page.getByRole('checkbox', { name: /MA5/ })).toHaveCount(0);
      await expect(page.getByRole('heading', { name: '策略观察记录' })).toHaveCount(0);
      await page.getByRole('button', { name: '展开来源' }).click();
      await expect(page.getByRole('region', { name: '数据来源与版本' })).toContainText(
        'synthetic-category-v1',
      );
      await expect(page.getByRole('region', { name: '当前品种' })).toContainText(
        Number(manifest.gold.quote_close).toFixed(3),
      );
      expect(
        await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth),
      ).toBe(true);
      expect(researchCalls).toEqual([]);
      expect(errors).toEqual([]);
      await page.evaluate(() => {
        if (document.activeElement instanceof HTMLElement) document.activeElement.blur();
        window.scrollTo({ top: 0, behavior: 'instant' });
      });
      await expect.poll(() => page.evaluate(() => window.scrollY)).toBe(0);
      await page.screenshot({
        path: info.outputPath(`category-quote-only-${viewport.width}-viewport.png`),
        animations: 'disabled',
      });
      await page.screenshot({
        path: info.outputPath(`category-quote-only-${viewport.width}.png`),
        fullPage: true,
        animations: 'disabled',
      });
    });
  }

  test('目录移除触发明确回退，但不删除历史自选或封存数据', async ({ page, request }) => {
    await remember(
      await request.put(`/api/v1/watchlist/${encodeURIComponent(manifest.gold.instrument_id)}`),
    );
    await openGold(page);
    await stopServer();
    await startServer(request, true);
    await page.reload();
    await expect(page.getByText(/已不在当前分类|已停用|不再收录|已调整/).first()).toBeVisible();
    await expect(page.getByRole('region', { name: '当前品种' })).toHaveCount(0);
    expect(
      (await (await request.get('/api/v1/watchlist')).json()).items.some(
        (item: { instrument: { id: string } }) =>
          item.instrument.id === manifest.gold.instrument_id,
      ),
    ).toBe(true);
    expect(
      (
        await request.get(
          `/api/v1/instruments/${encodeURIComponent(manifest.gold.instrument_id)}/overview`,
        )
      ).status(),
    ).toBe(404);
    expect(await audit()).toEqual(baseline);
    await stopServer();
    await startServer(request);
  });
});
