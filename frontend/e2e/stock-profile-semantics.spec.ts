import { expect, test, type Page, type TestInfo } from '@playwright/test';
import { stockSemanticsFixture } from './stock-profile-semantics-fixtures';

test.use({ serviceWorkers: 'block' });

async function geometry(page: Page, info: TestInfo, name: string, engineering305: boolean) {
  const reading = await page.locator('.stock-market').evaluate((element) => {
    const root = document.documentElement;
    const bad = [element, ...element.querySelectorAll('*')].flatMap((node) => {
      if (!node.getClientRects().length || getComputedStyle(node).visibility === 'hidden')
        return [];
      const rect = node.getBoundingClientRect();
      const html = node as HTMLElement;
      return rect.left < -1 ||
        rect.right > root.clientWidth + 1 ||
        (html.clientWidth > 0 && html.scrollWidth > html.clientWidth + 1)
        ? [
            {
              tag: node.tagName,
              class: node.className,
              left: rect.left,
              right: rect.right,
              client: html.clientWidth,
              scroll: html.scrollWidth,
            },
          ]
        : [];
    });
    return { inner: innerWidth, client: root.clientWidth, scroll: root.scrollWidth, bad };
  });
  await info.attach(`${name}-geometry`, {
    body: JSON.stringify(reading),
    contentType: 'application/json',
  });
  expect(reading.scroll).toBeLessThanOrEqual(reading.client + 1);
  expect(reading.bad).toEqual([]);
  if (engineering305) {
    expect(reading.inner).toBe(305);
    expect(reading.client, 'Explicit content-width engineering, not a 320px viewport').toBe(305);
  }
}

function closed(fixture: Awaited<ReturnType<typeof stockSemanticsFixture>>) {
  expect(fixture.rejected).toEqual([]);
  expect(fixture.errors).toEqual([]);
  expect(fixture.calls.every((call) => call.method === 'GET')).toBe(true);
  expect(
    fixture.calls.some((call) =>
      /\/(bars|observations|profile|profile-refresh|distributions)$/.test(call.path),
    ),
  ).toBe(false);
}

for (const source of ['stock-profile/v3'] as const)
  for (const viewport of [
    { width: 1440, height: 900 },
    { width: 1024, height: 768 },
    { width: 390, height: 844 },
    { width: 305, height: 844 },
  ])
    test(`reported stock projection ${source} ${viewport.width}${viewport.width === 305 ? ' content-width engineering, not320' : ''}`, async ({
      page,
    }, info) => {
      await page.setViewportSize(viewport);
      const fixture = await stockSemanticsFixture(page, source, viewport.width === 305);
      try {
        await page.goto(fixture.url);
        const core = page.getByRole('region', { name: '当前股票' });
        await expect(core.getByText('1,324.97', { exact: true })).toBeVisible();
        await expect(
          core.getByRole('definition').filter({ hasText: /^28\.02423元 · 税前$/ }),
        ).toBeVisible();
        await expect(core).toContainText('2026-06-26 除息');
        await expect(core).toContainText('实施与支付状态未核验');
        await expect(core).toContainText('TTM 股息率');
        await expect(core).toContainText('待核验');
        await expect(page.locator('.stock-market')).not.toContainText('已实施');
        await geometry(page, info, 'core', viewport.width === 305);
        await core.screenshot({
          path: info.outputPath(`reported-core-${viewport.width}.png`),
          animations: 'disabled',
        });
        const records = page.getByRole('region', { name: '分红记录' });
        await expect(page.getByRole('link', { name: '分红记录', exact: true })).toHaveAttribute(
          'href',
          '#stock-distributions',
        );
        await expect(records).toContainText('来源报告');
        await expect(records).toContainText('5 / 来源报告 9 条');
        await expect(records.locator('article')).toHaveCount(5);
        if (source === 'stock-profile/v3')
          await expect(records.getByText('2026-06-26', { exact: true })).toHaveCount(2);
        await records.getByText('展开分红日期、税务与覆盖说明', { exact: true }).click();
        await expect(records).toContainText('来源报告不等于实施或支付确认');
        await expect(records).toContainText('TTM股息率保持未知');
        await expect(records).toContainText('不触发模拟账户现金入账');
        await page.getByText('展开最近收取依据与指纹', { exact: true }).click();
        await page.getByText('展开原始快照与原始依据', { exact: true }).click();
        await geometry(page, info, 'expanded', viewport.width === 305);
        await records.screenshot({
          path: info.outputPath(`reported-expanded-${viewport.width}.png`),
          animations: 'disabled',
        });
        expect(fixture.payload.profile.distributions.coverage).toBe('partial');
        expect(fixture.payload.profile.distributions.ttm_yield.value).toBeNull();
      } finally {
        closed(fixture);
      }
    });

test('ordinary503 retains dated reported facts, never upgrades implementation', async ({
  page,
}) => {
  const fixture = await stockSemanticsFixture(page, 'stock-profile/v3');
  try {
    await page.goto(fixture.url);
    await expect(page.getByText('1,324.97', { exact: true })).toBeVisible();
    fixture.state.status = 503;
    fixture.state.body = { detail: { code: 'SYNTHETIC_UNAVAILABLE' } };
    await page.getByRole('button', { name: '重新读取股票资料' }).click();
    await expect(page.getByRole('heading', { name: '股票资料重新读取未完成' })).toBeVisible();
    await expect(page.getByText('1,324.97', { exact: true })).toBeVisible();
    await expect(page.getByRole('region', { name: '分红记录' })).toContainText(
      '实施与支付状态未核验',
    );
    await expect(page.locator('.stock-market')).not.toContainText('已实施');
  } finally {
    closed(fixture);
  }
});

for (const status of [403, 404, 'invalid'] as const)
  test(`withdraw reported stock facts on${status}`, async ({ page }) => {
    const fixture = await stockSemanticsFixture(page, 'stock-profile/v3');
    try {
      await page.goto(fixture.url);
      await expect(page.getByText('1,324.97', { exact: true })).toBeVisible();
      fixture.state.status = status === 'invalid' ? 200 : status;
      fixture.state.body =
        status === 'invalid'
          ? { ...fixture.payload, contract: 'stock-profile-read/v1' }
          : { detail: { code: 'SYNTHETIC_WITHDRAWAL' } };
      await page.getByRole('button', { name: '重新读取股票资料' }).click();
      await expect(page.getByRole('heading', { name: '股票资料读取失败' })).toBeVisible();
      await expect(page.getByText('1,324.97', { exact: true })).toHaveCount(0);
      await expect(page.getByRole('region', { name: '分红记录' })).toHaveCount(0);
    } finally {
      closed(fixture);
    }
  });
