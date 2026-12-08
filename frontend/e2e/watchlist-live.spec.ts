import { expect, test } from '@playwright/test';

// These checks mutate a real database through the application, never a route mock.
// Require an explicit declaration that port 8000 uses a dedicated test database.
const enabled =
  process.env.LAICAI_LIVE_E2E === '1' && process.env.LAICAI_E2E_DATABASE_ISOLATED === '1';
const candidateId = 'XSHG:510300';
const watchlistPath = `/api/v1/watchlist/${encodeURIComponent(candidateId)}`;
// A dedicated API can also serve the built UI, keeping the user's preview untouched.
if (process.env.LAICAI_LIVE_E2E_URL) {
  const target = new URL(process.env.LAICAI_LIVE_E2E_URL);
  if (target.protocol !== 'http:' || target.hostname !== '127.0.0.1') {
    throw new Error('Live browser checks require a loopback test service');
  }
  test.use({ baseURL: target.origin });
}

test.describe('真实 API 与 PostgreSQL 自选闭环', () => {
  test.skip(!enabled, 'Requires an explicitly selected isolated PostgreSQL test database and API');
  test.describe.configure({ mode: 'serial' });

  test('搜索、添加、幂等、新会话持久化、移除和刷新均通过真实服务', async ({
    page,
    request,
    browser,
  }) => {
    expect((await request.get('/api/v1/ready')).status()).toBe(200);
    const before = await request.get('/api/v1/watchlist');
    expect(before.status()).toBe(200);
    const initial = await before.json();
    test.skip(
      initial.items.some(
        (item: { instrument: { id: string } }) => item.instrument.id === candidateId,
      ),
      'Candidate already exists: preserve existing data; select a fresh dedicated test database',
    );
    let ownedAddedAt: string | undefined;
    try {
      await page.goto('/?page=market');
      await page.getByRole('button', { name: '展开品种与自选' }).click();
      await page.getByRole('searchbox', { name: '搜索代码或名称' }).fill('510300');
      const catalog = page.getByRole('region', { name: '品种目录与自选' });
      const add = catalog.getByRole('button', { name: /^加入自选 / });
      await expect(add).toHaveCount(1);
      await expect(add).toBeEnabled();
      const save = page.waitForResponse(
        (response) =>
          response.request().method() === 'PUT' && response.url().includes('/watchlist/'),
      );
      await add.click();
      const saved = await save;
      expect(saved.status()).toBe(200);
      const item = await saved.json();
      ownedAddedAt = item.added_at;
      expect(item.instrument.id).toBe(candidateId);
      expect(ownedAddedAt).toBeTruthy();

      const repeated = await request.put(watchlistPath);
      expect(repeated.status()).toBe(200);
      expect((await repeated.json()).added_at).toBe(ownedAddedAt);
      const stored = await (await request.get('/api/v1/watchlist')).json();
      expect(
        stored.items.filter(
          (entry: { instrument: { id: string } }) => entry.instrument.id === candidateId,
        ),
      ).toHaveLength(1);

      await page.reload();
      await expect(catalog.getByRole('button', { name: /^移出自选 / })).toBeEnabled();
      const freshContext = await browser.newContext();
      try {
        const freshPage = await freshContext.newPage();
        await freshPage.goto(new URL('/?page=market', page.url()).href);
        await expect(
          freshPage
            .getByRole('region', { name: '品种目录与自选' })
            .getByRole('button', { name: /^移出自选 / }),
        ).toBeEnabled();
      } finally {
        await freshContext.close();
      }

      await catalog.getByRole('button', { name: /^我的自选/ }).click();
      const remove = page.waitForResponse(
        (response) =>
          response.request().method() === 'DELETE' && response.url().includes('/watchlist/'),
      );
      await catalog.getByRole('button', { name: /^移出自选 / }).click();
      expect((await remove).status()).toBe(204);
      await expect(catalog.getByRole('button', { name: /^移出自选 / })).toHaveCount(0);
      await page.reload();
      const after = await (await request.get('/api/v1/watchlist')).json();
      expect(
        after.items.some(
          (entry: { instrument: { id: string } }) => entry.instrument.id === candidateId,
        ),
      ).toBe(false);
      expect((await request.delete(watchlistPath)).status()).toBe(204);
      expect((await request.get('/api/v1/instruments?q=510300')).status()).toBe(200);
    } finally {
      // Only clean up the exact membership created here, not an older or replacement one.
      if (ownedAddedAt) {
        const cleanup = await request.get('/api/v1/watchlist');
        if (cleanup.ok()) {
          const payload = await cleanup.json();
          if (
            payload.items.some(
              (entry: { instrument: { id: string }; added_at: string }) =>
                entry.instrument.id === candidateId && entry.added_at === ownedAddedAt,
            )
          ) {
            expect((await request.delete(watchlistPath)).status()).toBe(204);
          }
        }
      }
    }
  });

  for (const viewport of [
    { width: 1440, height: 900 },
    { width: 1024, height: 768 },
    { width: 390, height: 844 },
  ]) {
    test(`真实模式展示来源门槛且无演示行情 ${viewport.width}`, async ({ page }, testInfo) => {
      const errors: string[] = [];
      page.on('pageerror', (error) => errors.push(error.message));
      await page.setViewportSize(viewport);
      await page.goto('/?page=market');
      await expect(page.getByRole('region', { name: '品种目录与自选' })).toBeVisible();
      await expect(page.getByRole('button', { name: /^加入自选 / })).toBeEnabled();
      const detail = page.getByRole('region', { name: '当前品种' });
      await expect(detail).toContainText('510300');
      await expect(
        page.getByText('真实数据源、交易日历与覆盖尚未核验，当前无真实行情。').first(),
      ).toBeVisible();
      await expect(page.getByRole('heading', { name: '示例股份', exact: true })).toHaveCount(0);
      await expect(page.getByRole('img', { name: /演示日线收盘价走势图/ })).toHaveCount(0);
      await expect(page.locator('body')).not.toContainText('42.60');
      expect(
        await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth),
      ).toBe(true);
      expect(errors).toEqual([]);
      await page.screenshot({
        path: testInfo.outputPath(`catalog-live-${viewport.width}.png`),
        fullPage: true,
      });
    });
  }
});
