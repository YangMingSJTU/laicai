import { writeFile } from 'node:fs/promises';
import { expect, test, type Locator, type Page, type TestInfo } from '@playwright/test';
import { NARROW_ORIGIN } from './narrow-layout-fixtures';
import {
  stockDistributionQueryFixture,
  type StockDistributionQueryFixture,
} from './stock-distribution-query-fixtures';

test.use({ serviceWorkers: 'block' });

const history = (page: Page) => page.getByRole('region', { name: '独立分红查询历史' });
const rows = (page: Page) => history(page).locator('.stock-query-row');

function closed(fixture: StockDistributionQueryFixture) {
  expect(fixture.rejected).toEqual([]);
  expect(fixture.errors).toEqual([]);
  expect(fixture.calls.every((call) => call.method === 'GET')).toBe(true);
  expect(
    fixture.calls.some((call) =>
      /\/(bars|observations|profile|profile-refresh|distributions)$/.test(call.path),
    ),
  ).toBe(false);
}

async function openHistory(page: Page) {
  await page.getByText('展开查询所得历史', { exact: false }).click();
  await expect(history(page)).toBeVisible();
}

async function artifact(info: TestInfo, name: string, value: unknown) {
  const path = info.outputPath(`${name}.json`);
  await writeFile(path, JSON.stringify(value, null, 2));
  await info.attach(name, { path, contentType: 'application/json' });
}

async function geometry(page: Page, info: TestInfo, name: string, engineering305 = false) {
  const reading = await page.locator('.stock-market').evaluate((element) => {
    const root = document.documentElement;
    const body = document.body;
    // Some headless stable-gutter engines include the reserved strip in the
    // root client width. Also enforce the actual body's usable right edge.
    const usableRight = Math.min(root.clientWidth, body.getBoundingClientRect().right);
    const visible = (node: Element) =>
      node.getClientRects().length > 0 && getComputedStyle(node).visibility !== 'hidden';
    const bad = [element, ...element.querySelectorAll('*')].flatMap((node) => {
      if (!visible(node)) return [];
      const rect = node.getBoundingClientRect();
      const html = node as HTMLElement;
      return rect.left < -1 ||
        rect.right > usableRight + 1 ||
        (html.clientWidth > 0 && html.scrollWidth > html.clientWidth + 1)
        ? [
            {
              tag: node.tagName,
              class: node.getAttribute('class'),
              left: rect.left,
              right: rect.right,
              client: html.clientWidth,
              scroll: html.scrollWidth,
            },
          ]
        : [];
    });
    const controls = [...element.querySelectorAll('button, summary, .real-section-nav a')]
      .filter(visible)
      .flatMap((control) => {
        const box = control.getBoundingClientRect();
        const walker = document.createTreeWalker(control, NodeFilter.SHOW_TEXT);
        const textRects: DOMRect[] = [];
        while (walker.nextNode()) {
          if (!walker.currentNode.textContent?.trim()) continue;
          const range = document.createRange();
          range.selectNodeContents(walker.currentNode);
          textRects.push(...range.getClientRects());
        }
        const icons = [...control.querySelectorAll('svg')].filter(visible);
        const overlap = textRects.some((text) =>
          icons.some((icon) => {
            const image = icon.getBoundingClientRect();
            return (
              Math.min(text.right, image.right) - Math.max(text.left, image.left) > 1 &&
              Math.min(text.bottom, image.bottom) - Math.max(text.top, image.top) > 1
            );
          }),
        );
        const outside = textRects.some(
          (text) => text.left < box.left - 1 || text.right > box.right + 1,
        );
        return overlap || outside
          ? [{ text: control.textContent, overlap, outside, width: box.width }]
          : [];
      });
    return {
      viewport: { width: innerWidth, height: innerHeight },
      client: root.clientWidth,
      scroll: root.scrollWidth,
      bodyClient: body.clientWidth,
      bodyScroll: body.scrollWidth,
      usableRight,
      gutterStyle: getComputedStyle(root).scrollbarGutter,
      bad,
      controls,
    };
  });
  await artifact(info, `${name}-geometry`, reading);
  expect(reading.scroll).toBeLessThanOrEqual(reading.client + 1);
  expect(reading.bodyScroll).toBeLessThanOrEqual(reading.bodyClient + 1);
  expect(reading.bad).toEqual([]);
  expect(reading.controls).toEqual([]);
  if (engineering305) {
    expect(reading.viewport.width).toBe(305);
    expect(reading.client, '305px content-width engineering, NOT a real320 viewport').toBe(305);
    expect(reading.bodyClient).toBe(305);
    info.annotations.push({
      type: 'engineering',
      description: '305 CSS-px content-width test; not a real320 classic-scrollbar viewport.',
    });
  } else {
    expect(reading.gutterStyle).toBe('stable');
    info.annotations.push({
      type: 'engineering-limit',
      description: `Synthetic headless stable gutter: inner=${reading.viewport.width}, root.clientWidth=${reading.client}, body.clientWidth=${reading.bodyClient}. Real Windows scrollbar evidence is separate.`,
    });
  }
}

async function screenshot(target: Locator, info: TestInfo, name: string) {
  const bytes = await target.screenshot({
    path: info.outputPath(`${name}.png`),
    animations: 'disabled',
  });
  await artifact(info, `${name}-dimensions`, {
    width: bytes.readUInt32BE(16),
    height: bytes.readUInt32BE(20),
    provenance: 'Offline synthetic fixture; not source/API evidence.305 is engineering, not320.',
  });
}

for (const viewport of [
  { width: 1440, height: 900 },
  { width: 1024, height: 768 },
  { width: 390, height: 844 },
  { width: 305, height: 844 },
])
  test(`fixed query same-page layout ${viewport.width}${viewport.width === 305 ? ' content-width engineering, not320' : ''}`, async ({
    page,
  }, info) => {
    await page.setViewportSize(viewport);
    const fixture = await stockDistributionQueryFixture(page, viewport.width === 305);
    try {
      await page.goto(fixture.url);
      const core = page.getByRole('region', { name: '当前股票' });
      await expect(core.getByText('1,324.97', { exact: true })).toBeVisible();
      await expect(core).toContainText('28.02423元 · 税前');
      await expect(core).toContainText('实施与支付状态未核验');
      await expect(history(page)).toHaveCount(0);
      await page.waitForLoadState('networkidle');
      expect(fixture.queryCalls).toEqual([]);
      await geometry(page, info, 'closed-core', viewport.width === 305);
      await screenshot(core, info, `query-core-${viewport.width}`);

      const pageCount = page.context().pages().length;
      const nav = page.getByRole('link', { name: '分红记录', exact: true });
      await expect(nav).toHaveAttribute('href', '#stock-distributions');
      await nav.click();
      await expect(page).toHaveURL(`${NARROW_ORIGIN}/?page=market#stock-distributions`);
      expect(page.context().pages()).toHaveLength(pageCount);
      expect(fixture.queryCalls).toEqual([]);
      await openHistory(page);
      await expect(history(page)).toContainText('已读 5 / 查询 9 条');
      await expect(rows(page)).toHaveCount(5);
      await expect(history(page)).toContainText('此批尚有后续记录');
      await expect(history(page)).toContainText('查完该查询不代表完整经济历史，TTM仍未知');
      await expect(
        history(page)
          .locator('.stock-query-row > div:first-child > strong')
          .filter({
            hasText: /^2026-10-18$/,
          }),
      ).toHaveCount(2);
      await expect(rows(page).first()).toContainText('1.123456789012');
      await expect(history(page)).not.toContainText('已实施');
      await expect(history(page)).not.toContainText('已支付');
      await history(page).getByRole('button', { name: '继续读取本批记录' }).click();
      await expect(rows(page)).toHaveCount(9);
      await expect(history(page)).toContainText('已读 9 / 查询 9 条');
      await expect(history(page)).toContainText('本次固定查询已列全');
      expect(fixture.queryCalls.map((call) => call.cursor)).toEqual([
        null,
        fixture.batches.initial.first.next_cursor,
      ]);
      expect(
        fixture.queryCalls.every(
          (call) => call.receipt === fixture.batches.initial.first.receipt.id,
        ),
      ).toBe(true);

      await rows(page).first().getByText('原始字段与口径', { exact: true }).click();
      await expect(rows(page).first()).toContainText('1.1234567890120000');
      await expect(rows(page).first()).toContainText('1.2345或0.9876');
      await expect(rows(page).first()).toContainText('125008.1601');
      await expect(rows(page).first()).toContainText('不是稳定经济事件ID');
      await history(page).getByText('展开独立查询依据', { exact: true }).click();
      const evidence = history(page).locator('.stock-query-evidence');
      await expect(evidence).toContainText(fixture.batches.initial.first.context.snapshot_id);
      await expect(evidence).toContainText(fixture.batches.initial.first.context.receipt_id);
      await expect(evidence).toContainText('不是服务器原子快照或金融入账许可');
      await expect(evidence.locator('.stock-query-round')).toHaveCount(2);
      await expect(evidence.locator('.stock-query-page-proof')).toHaveCount(4);
      const firstProof = evidence.locator('.stock-query-page-proof').first();
      await firstProof.locator('summary').click();
      const proof = fixture.batches.initial.first.receipt.rounds[0].pages[0];
      await expect(firstProof.getByText(proof.request_url, { exact: true })).toBeVisible();
      await expect(
        firstProof.getByText(`SHA-256 ${proof.raw_sha256}`, { exact: true }),
      ).toBeVisible();
      await geometry(page, info, 'raw-and-receipt-expanded', viewport.width === 305);
      await screenshot(history(page), info, `query-expanded-${viewport.width}`);
    } finally {
      closed(fixture);
    }
  });

test('manual reread replaces context; an old cursor never follows a new head', async ({ page }) => {
  const fixture = await stockDistributionQueryFixture(page);
  try {
    await page.goto(fixture.url);
    await openHistory(page);
    await expect(rows(page)).toHaveCount(5);
    fixture.queryState.head = 'fresh';
    await history(page).getByRole('button', { name: '继续读取本批记录' }).click();
    await expect(rows(page)).toHaveCount(9);
    await expect(
      rows(page)
        .locator('strong')
        .filter({ hasText: /^1\.123456789012/ }),
    ).toHaveCount(9);
    await history(page).getByRole('button', { name: '重新读取查询' }).click();
    await expect(rows(page)).toHaveCount(5);
    await expect(
      rows(page)
        .locator('strong')
        .filter({ hasText: /^2\.3457/ }),
    ).toHaveCount(5);
    await expect(history(page)).not.toContainText('1.123456789012');
    await history(page).getByRole('button', { name: '继续读取本批记录' }).click();
    await expect(rows(page)).toHaveCount(9);
    await expect(
      rows(page)
        .locator('strong')
        .filter({ hasText: /^2\.3457/ }),
    ).toHaveCount(9);
    await history(page).getByText('展开独立查询依据', { exact: true }).click();
    await expect(history(page)).toContainText(fixture.batches.fresh.first.receipt.id);
    await expect(history(page)).not.toContainText(fixture.batches.initial.first.receipt.id);
    expect(fixture.queryCalls.map((call) => [call.cursor, call.receipt])).toEqual([
      [null, fixture.batches.initial.first.receipt.id],
      [fixture.batches.initial.first.next_cursor, fixture.batches.initial.first.receipt.id],
      [null, fixture.batches.fresh.first.receipt.id],
      [fixture.batches.fresh.first.next_cursor, fixture.batches.fresh.first.receipt.id],
    ]);
  } finally {
    closed(fixture);
  }
});

test('503 keeps only read rows, marks an unfinished list, and retries the identical cursor', async ({
  page,
}) => {
  const fixture = await stockDistributionQueryFixture(page);
  try {
    await page.goto(fixture.url);
    await openHistory(page);
    await expect(rows(page)).toHaveCount(5);
    fixture.queryState.nextPageFailure = 503;
    await history(page).getByRole('button', { name: '继续读取本批记录' }).click();
    await expect(history(page).getByRole('alert')).toContainText(
      '后续页尚未加载完成，不是完整列表',
    );
    await expect(rows(page)).toHaveCount(5);
    await expect(history(page)).toContainText('已读 5 / 查询 9 条');
    await expect(history(page)).not.toContainText('本次固定查询已列全');
    fixture.queryState.nextPageFailure = null;
    await history(page).getByRole('button', { name: '重试本批下一页' }).click();
    await expect(rows(page)).toHaveCount(9);
    await expect(history(page).getByRole('alert')).toHaveCount(0);
    expect(fixture.queryCalls.map((call) => call.cursor)).toEqual([
      null,
      fixture.batches.initial.first.next_cursor,
      fixture.batches.initial.first.next_cursor,
    ]);
  } finally {
    closed(fixture);
  }
});

for (const failure of [403, 404, 409, 'invalid'] as const)
  test(`query ${failure} withdraws the full displayed batch, not the seven-source profile`, async ({
    page,
  }) => {
    const fixture = await stockDistributionQueryFixture(page);
    try {
      await page.goto(fixture.url);
      await openHistory(page);
      await expect(rows(page)).toHaveCount(5);
      fixture.queryState.nextPageFailure = failure;
      await history(page).getByRole('button', { name: '继续读取本批记录' }).click();
      await expect(history(page).getByRole('alert')).toContainText('已撤下');
      await expect(rows(page)).toHaveCount(0);
      await expect(history(page).locator('.stock-query-identifiers')).toHaveCount(0);
      await expect(history(page)).not.toContainText('本次固定查询已列全');
      await expect(history(page)).not.toContainText('1.123456789012');
      await expect(page.getByRole('region', { name: '当前股票' })).toContainText('1,324.97');
      expect(fixture.queryCalls).toHaveLength(2);
    } finally {
      closed(fixture);
    }
  });

test('independent history still reads when the seven-source profile is empty', async ({ page }) => {
  const fixture = await stockDistributionQueryFixture(page);
  fixture.emptyProfile();
  try {
    await page.goto(fixture.url);
    await expect(page.getByText('股票资料尚未就绪', { exact: true })).toBeVisible();
    expect(fixture.queryCalls).toEqual([]);
    await openHistory(page);
    await expect(rows(page)).toHaveCount(5);
    await expect(history(page)).toContainText('已读 5 / 查询 9 条');
    await expect(page.getByText('1,324.97', { exact: true })).toHaveCount(0);
    expect(fixture.queryCalls).toHaveLength(1);
  } finally {
    closed(fixture);
  }
});

test('an uncollected independent query is not an empty complete economic history', async ({
  page,
}) => {
  const fixture = await stockDistributionQueryFixture(page);
  fixture.queryState.head = 'empty';
  try {
    await page.goto(fixture.url);
    await openHistory(page);
    await expect(history(page).getByRole('status')).toContainText('空列表不代表无分红或完整历史');
    await expect(rows(page)).toHaveCount(0);
    await expect(history(page)).not.toContainText('本次固定查询已列全');
    await expect(history(page).locator('.stock-query-identifiers')).toHaveCount(0);
    expect(fixture.queryCalls).toEqual([{ cursor: null, snapshot: null, receipt: null }]);
  } finally {
    closed(fixture);
  }
});
