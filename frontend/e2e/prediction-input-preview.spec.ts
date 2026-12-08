import { expect, test, type Locator, type Page, type TestInfo } from '@playwright/test';
import { inputPreviewBrowserFixture } from './prediction-input-preview-fixtures';

test.use({ serviceWorkers: 'block' });
const heading = '当前封存输入核对';

async function alignUnderHeader(element: Locator) {
  await element.evaluate((node) => {
    node.scrollIntoView({ block: 'start' });
    const header = document.querySelector('.site-header')?.getBoundingClientRect().height ?? 0;
    window.scrollBy(0, -header - 16);
  });
}

async function geometry(page: Page, info: TestInfo, name: string) {
  const reading = await page.getByRole('region', { name: heading }).evaluate((element) => {
    const root = document.documentElement;
    const bad = [...element.querySelectorAll('*')].flatMap((node) => {
      if (!node.getClientRects().length) return [];
      const box = node.getBoundingClientRect(),
        html = node as HTMLElement;
      return box.left < -1 ||
        box.right > root.clientWidth + 1 ||
        (html.clientWidth > 0 && html.scrollWidth > html.clientWidth + 1)
        ? [
            {
              tag: node.tagName,
              class: node.className,
              width: html.clientWidth,
              scroll: html.scrollWidth,
              left: box.left,
              right: box.right,
            },
          ]
        : [];
    });
    return { client: root.clientWidth, scroll: root.scrollWidth, inner: innerWidth, bad };
  });
  await info.attach(`${name}-geometry`, {
    body: JSON.stringify(reading),
    contentType: 'application/json',
  });
  expect(reading.scroll).toBeLessThanOrEqual(reading.client + 1);
  expect(reading.bad).toEqual([]);
  if (page.viewportSize()?.width === 305) {
    expect(reading.inner).toBe(305);
    expect(reading.client, '工程条件必须实际提供305px内容宽，而非再减一次滚动条').toBe(305);
  }
}

for (const viewport of [
  { width: 1440, height: 900 },
  { width: 1024, height: 768 },
  { width: 390, height: 844 },
  { width: 305, height: 844 },
]) {
  test(`同页精确输入核对 ${viewport.width}${viewport.width === 305 ? '内容宽工程，非320视口' : ''}`, async ({
    page,
  }, info) => {
    await page.setViewportSize(viewport);
    const fixture = await inputPreviewBrowserFixture(page, {
      engineering305: viewport.width === 305,
    });
    try {
      await page.goto(fixture.url);
      const panel = page.getByRole('region', { name: heading });
      await expect(panel.getByRole('button', { name: '核对当前封存输入' })).toBeAttached();
      expect(fixture.calls.filter((call) => call.path === fixture.paths.preview)).toHaveLength(0);
      await panel.getByRole('button', { name: '核对当前封存输入' }).click();
      await expect(panel.getByLabel('本次输入核对结果')).toBeVisible();
      await expect(panel).toContainText('TEST');
      await expect(panel).toContainText('未执行发行事务');
      await alignUnderHeader(panel);
      await geometry(page, info, 'collapsed');
      await page.screenshot({
        path: info.outputPath(`input-summary-${viewport.width}.png`),
        animations: 'disabled',
      });
      await panel.getByText('展开七项核对与封存事实', { exact: true }).click();
      await expect(panel.getByLabel('七项输入核对').locator('li')).toHaveCount(7);
      const facts = panel.getByLabel('所选观察的封存事实');
      await expect(facts).toContainText('2026-09-16');
      await panel.getByText('查看精确标识与证据引用', { exact: true }).click();
      await expect(panel).toContainText(fixture.observation.id);
      await expect(panel).toContainText(fixture.preview.input_context_hash);
      await expect(
        page.getByRole('region', { name: '预测记录与评价' }).getByText('52.38%'),
      ).toBeAttached();
      await geometry(page, info, 'expanded');
      await alignUnderHeader(panel);
      await page.screenshot({
        path: info.outputPath(`input-expanded-${viewport.width}.png`),
        animations: 'disabled',
      });
      await alignUnderHeader(panel.getByText('查看精确标识与证据引用', { exact: true }));
      await page.screenshot({
        path: info.outputPath(`input-references-${viewport.width}.png`),
        animations: 'disabled',
      });
      expect(fixture.calls.filter((call) => call.path === fixture.paths.preview)).toHaveLength(1);
      expect(fixture.calls.find((call) => call.path === fixture.paths.preview)?.query).toBe(
        `?strategy_observation_id=${fixture.observation.id}`,
      );
    } finally {
      expect.soft(fixture.rejected).toEqual([]);
      expect.soft(fixture.errors).toEqual([]);
    }
  });
}

test('再次读取失败撤下旧事实，不影响固定预测统计', async ({ page }) => {
  const fixture = await inputPreviewBrowserFixture(page);
  try {
    await page.goto(fixture.url);
    const panel = page.getByRole('region', { name: heading });
    const button = panel.getByRole('button', { name: '核对当前封存输入' });
    await button.click();
    await expect(panel.getByLabel('本次输入核对结果')).toBeVisible();
    fixture.state.failPreview = true;
    await button.click();
    await expect(panel.getByLabel('本次输入核对结果')).toHaveCount(0);
    await expect(panel).toContainText('输入核对暂不可用');
    await expect(panel.getByLabel('所选观察的封存事实')).toHaveCount(0);
    await expect(
      page.getByRole('region', { name: '预测记录与评价' }).getByText('52.38%'),
    ).toBeAttached();
  } finally {
    expect.soft(fixture.rejected).toEqual([]);
    expect.soft(fixture.errors).toEqual([]);
  }
});

test('选择两次变化即停止，不无限重试或显示旧结果', async ({ page }) => {
  const fixture = await inputPreviewBrowserFixture(page);
  fixture.state.selectionChanges = 3;
  try {
    await page.goto(fixture.url);
    const panel = page.getByRole('region', { name: heading });
    await panel.getByRole('button', { name: '核对当前封存输入' }).click();
    await expect(panel).toContainText('变化');
    await expect(panel.getByLabel('本次输入核对结果')).toHaveCount(0);
    expect(fixture.calls.filter((call) => call.path === fixture.paths.preview)).toHaveLength(2);
  } finally {
    expect.soft(fixture.rejected).toEqual([]);
    expect.soft(fixture.errors).toEqual([]);
  }
});

test('没有注册观察不猜ID、不请求输入预检', async ({ page }) => {
  const fixture = await inputPreviewBrowserFixture(page);
  fixture.state.noObservation = true;
  try {
    await page.goto(fixture.url);
    const panel = page.getByRole('region', { name: heading });
    await panel.getByRole('button', { name: '核对当前封存输入' }).click();
    await expect(panel).toContainText('尚无注册观察');
    expect(fixture.calls.filter((call) => call.path === fixture.paths.preview)).toHaveLength(0);
  } finally {
    expect.soft(fixture.rejected).toEqual([]);
    expect.soft(fixture.errors).toEqual([]);
  }
});

test('未配置目标仍可同页核对已有封存事实', async ({ page }) => {
  const fixture = await inputPreviewBrowserFixture(page, { target: false });
  try {
    await page.goto(fixture.url);
    const panel = page.getByRole('region', { name: heading });
    await panel.getByRole('button', { name: '核对当前封存输入' }).click();
    await expect(panel.getByLabel('本次输入核对结果')).toBeVisible();
    await panel.getByText('展开七项核对与封存事实', { exact: true }).click();
    await expect(panel.getByLabel('七项输入核对')).toContainText('尚未配置明确预测目标');
    await expect(panel.getByLabel('所选观察的封存事实')).toContainText('封存已核验');
    expect(fixture.calls.filter((call) => call.path === fixture.paths.preview)).toHaveLength(1);
  } finally {
    expect.soft(fixture.rejected).toEqual([]);
    expect.soft(fixture.errors).toEqual([]);
  }
});

test('核对有效期结束撤下事实，不自动重复请求', async ({ page }) => {
  const fixture = await inputPreviewBrowserFixture(page);
  try {
    await page.goto(fixture.url);
    const panel = page.getByRole('region', { name: heading });
    await panel.getByRole('button', { name: '核对当前封存输入' }).click();
    await expect(panel.getByLabel('本次输入核对结果')).toBeVisible();
    await page.clock.fastForward(61_000);
    await expect(panel).toContainText('核对快照已过期');
    await expect(panel.getByLabel('本次输入核对结果')).toHaveCount(0);
    expect(fixture.calls.filter((call) => call.path === fixture.paths.preview)).toHaveLength(1);
  } finally {
    expect.soft(fixture.rejected).toEqual([]);
    expect.soft(fixture.errors).toEqual([]);
  }
});
