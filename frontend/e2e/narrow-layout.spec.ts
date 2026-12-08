import { expect, test, type Locator, type Page, type TestInfo } from '@playwright/test';
import {
  NARROW_VIEWPORTS,
  narrowLayoutFixture,
  type NarrowFixture,
} from './narrow-layout-fixtures';

test.use({ serviceWorkers: 'block' });

const shell = '.site-header, .header-inner, .primary-nav, .header-actions, .main-container';

async function checkLayout(page: Page, info: TestInfo, label: string, panels: string, text = '') {
  const reading = await page.evaluate(
    ({ boxes, textBoxes }) => {
      const root = document.documentElement,
        body = document.body;
      const visible = (element: Element) =>
        element.getClientRects().length > 0 && getComputedStyle(element).visibility !== 'hidden';
      const outside = [...document.querySelectorAll(boxes)].filter(visible).flatMap((element) => {
        const box = element.getBoundingClientRect();
        return box.left < -1 || box.right > root.clientWidth + 1
          ? [
              {
                element: element.className,
                left: box.left,
                right: box.right,
                client: root.clientWidth,
              },
            ]
          : [];
      });
      const clipped = textBoxes
        ? [...document.querySelectorAll(textBoxes)].filter(visible).flatMap((element) => {
            const node = element as HTMLElement;
            return node.clientWidth > 0 && node.scrollWidth > node.clientWidth + 1
              ? [
                  {
                    element: node.className || node.tagName,
                    text: node.textContent?.slice(0, 80),
                    width: node.clientWidth,
                    scroll: node.scrollWidth,
                  },
                ]
              : [];
          })
        : [];
      return {
        inner: innerWidth,
        client: root.clientWidth,
        gutter: innerWidth - root.clientWidth,
        html: root.scrollWidth,
        body: body.scrollWidth,
        height: root.scrollHeight,
        viewportHeight: innerHeight,
        outside,
        clipped,
        gutterStyle: getComputedStyle(root).scrollbarGutter,
      };
    },
    { boxes: `${shell}, ${panels}`, textBoxes: text },
  );
  await info.attach(`${label}-measurements.json`, {
    body: JSON.stringify(reading),
    contentType: 'application/json',
  });
  await page.screenshot({ path: info.outputPath(`${label}.png`), animations: 'disabled' });
  expect(reading.height, 'The long page must actually need vertical scrolling').toBeGreaterThan(
    reading.viewportHeight,
  );
  expect(
    reading.html,
    'html overflow must be measured against the usable client width',
  ).toBeLessThanOrEqual(reading.client + 1);
  expect(
    reading.body,
    'body overflow must be measured against the usable client width',
  ).toBeLessThanOrEqual(reading.client + 1);
  expect(reading.outside, 'Visible panels/controls must stay inside the usable viewport').toEqual(
    [],
  );
  expect(reading.clipped, 'Expanded values must not be hidden inside a fitting parent').toEqual([]);
}

async function checkGutter(page: Page, info: TestInfo, equivalent305: boolean) {
  const geometry = await page.evaluate(() => ({
    inner: innerWidth,
    client: document.documentElement.clientWidth,
    reserved: innerWidth - document.documentElement.clientWidth,
    style: getComputedStyle(document.documentElement).scrollbarGutter,
  }));
  await info.attach('gutter-engineering-condition.json', {
    body: JSON.stringify(geometry),
    contentType: 'application/json',
  });
  if (equivalent305) {
    expect(geometry.inner).toBe(305);
    expect(geometry.client, '305px equivalence must not subtract another scrollbar width').toBe(
      305,
    );
    info.annotations.push({
      type: 'engineering',
      description:
        '305 CSS-px content-width companion; NOT a real 320px viewport/classic scrollbar measurement.',
    });
  } else {
    expect(geometry.style).toBe('stable');
    if (geometry.reserved > 0) expect(geometry.reserved).toBeGreaterThan(0);
    else
      info.annotations.push({
        type: 'engineering-limit',
        description:
          'This headless engine reserves 0px despite stable gutter. This case proves only its nominal viewport; the separate explicit 305px case tests the constrained content width. Real Windows classic-scrollbar evidence is separate.',
      });
  }
}

async function headerControls(page: Page) {
  const bad = await page.locator('.header-inner').evaluate((header) => {
    const parent = header.getBoundingClientRect();
    return [
      ...header.querySelectorAll(
        '.primary-nav > button, .primary-nav > details > summary, .header-actions button',
      ),
    ].flatMap((element) => {
      const box = element.getBoundingClientRect();
      return box.left < parent.left - 1 ||
        box.right > parent.right + 1 ||
        box.top < parent.top - 1 ||
        box.bottom > parent.bottom + 1
        ? [{ text: element.textContent, left: box.left, right: box.right, bottom: box.bottom }]
        : [];
    });
  });
  expect(bad, 'Header controls must not wrap outside the fixed-height sticky header').toEqual([]);
}

async function catalogHeading(catalog: Locator) {
  const bad = await catalog.locator('.catalog-heading').evaluate((heading) => {
    const copy = heading.querySelector(':scope > div:first-child')!.getBoundingClientRect();
    const actions = heading.querySelector('.catalog-heading-actions')!.getBoundingClientRect();
    const buttons = [...heading.querySelectorAll('.catalog-heading-actions button')];
    const overlap = (a: DOMRect, b: DOMRect) =>
      Math.max(0, Math.min(a.right, b.right) - Math.max(a.left, b.left)) *
      Math.max(0, Math.min(a.bottom, b.bottom) - Math.max(a.top, b.top));
    return buttons.flatMap((button, index) => {
      const box = button.getBoundingClientRect();
      const errors: string[] = [];
      if (
        box.left < actions.left - 1 ||
        box.right > actions.right + 1 ||
        box.top < actions.top - 1 ||
        box.bottom > actions.bottom + 1
      )
        errors.push('button outside actions parent');
      if (overlap(copy, box) > 1) errors.push('button overlaps heading text');
      if (buttons.slice(index + 1).some((other) => overlap(box, other.getBoundingClientRect()) > 1))
        errors.push('buttons overlap');
      return errors.map((reason) => ({ button: button.textContent, reason }));
    });
  });
  expect(bad, 'Check actual nowrap buttons, not merely their narrower flex parent').toEqual([]);
}

async function chartFits(page: Page) {
  await expect(page.locator('.price-chart canvas')).toHaveCount(1);
  await expect
    .poll(() =>
      page.locator('.price-chart').evaluate((chart) => {
        const canvas = chart.querySelector('canvas')!.getBoundingClientRect();
        const box = chart.getBoundingClientRect();
        return (
          box.width > 0 &&
          box.height > 0 &&
          canvas.width > 0 &&
          canvas.height > 0 &&
          Math.abs(canvas.width - box.width) <= 1 &&
          canvas.left >= box.left - 1 &&
          canvas.right <= box.right + 1
        );
      }),
    )
    .toBe(true);
  const outside = await page.locator('.published-market .segmented').evaluate((group) => {
    const parent = group.getBoundingClientRect();
    return [...group.querySelectorAll('button')]
      .filter((button) => {
        const box = button.getBoundingClientRect();
        return box.left < parent.left - 1 || box.right > parent.right + 1;
      })
      .map((button) => button.textContent);
  });
  expect(outside, 'Range controls must fit their own group, not merely the whole page').toEqual([]);
}

async function finish(state: NarrowFixture, info: TestInfo) {
  await info.attach('closed-fixture-network.json', {
    body: JSON.stringify({ calls: state.calls, rejected: state.rejected, errors: state.errors }),
    contentType: 'application/json',
  });
  // Preserve an earlier geometry failure while still failing on any unexpected
  // request or runtime error; finally must not replace the original evidence.
  expect.soft(state.rejected).toEqual([]);
  expect.soft(state.errors).toEqual([]);
  expect.soft(state.calls.length).toBeGreaterThan(0);
  expect.soft(state.calls.every((call) => call.method === 'GET')).toBe(true);
}

for (const viewport of NARROW_VIEWPORTS) {
  const label = viewport.equivalent305
    ? 'engineering 305px content companion (not 320 viewport)'
    : `${viewport.width}px viewport, stable-gutter engineering probe`;

  test(`offline stock core/catalog/all sources: ${label}`, async ({ page }, info) => {
    await page.setViewportSize({ width: viewport.width, height: viewport.height });
    const state = await narrowLayoutFixture(page, 'stock', viewport.equivalent305);
    try {
      await page.goto(state.url);
      const quote = page.getByRole('region', { name: '当前股票', exact: true });
      await expect(quote).toContainText('1,324.97');
      await expect(quote).toContainText('20.34');
      await checkGutter(page, info, viewport.equivalent305);
      await checkLayout(
        page,
        info,
        'stock-core',
        '.catalog-panel, .stock-market .panel, .stock-market .button',
        '.stock-core-metrics dd, .stock-primary-price strong',
      );
      await headerControls(page);
      const catalog = page.getByRole('region', { name: '品种目录与自选', exact: true });
      await catalog.getByRole('button', { name: '展开品种与自选', exact: true }).click();
      await expect(catalog.getByRole('heading', { name: '从关注一个品种开始' })).toBeVisible();
      await checkLayout(
        page,
        info,
        'stock-catalog-expanded',
        '.catalog-panel, .catalog-heading-actions, .catalog-heading-actions button, .catalog-search, .catalog-tabs',
      );
      await catalogHeading(catalog);
      const sources = page.getByRole('region', { name: '股票资料来源', exact: true });
      for (const summary of await sources.locator('details > summary').all()) await summary.click();
      await expect(sources.locator('details[open]')).toHaveCount(3);
      await expect(sources.locator('.stock-evidence-list')).toHaveCount(2);
      await expect(sources.locator('.stock-evidence-list > div')).toHaveCount(14);
      await expect(sources.getByText(`SHA-256 ${'b'.repeat(64)}`, { exact: true })).toHaveCount(14);
      await expect(
        sources.getByText(state.stock.profile.distributions.evidence.evidence_url, { exact: true }),
      ).toHaveCount(2);
      await expect(
        sources.getByText(state.stock.latest_receipt.receipt_id, { exact: true }),
      ).toBeVisible();
      await checkLayout(
        page,
        info,
        'stock-all-sources-expanded',
        '.stock-market .panel, .stock-evidence-list, .stock-refresh-details, .stock-market summary',
        '.stock-facts dd, .stock-receipts dd, .stock-evidence-list dd, .stock-evidence-list code',
      );
    } finally {
      await finish(state, info);
    }
  });

  test(`offline ETF canvas initial and wide/narrow resize: ${label}`, async ({ page }, info) => {
    await page.setViewportSize({ width: viewport.width, height: viewport.height });
    const state = await narrowLayoutFixture(page, 'etf', viewport.equivalent305);
    try {
      await page.goto(state.url);
      await expect(page.getByRole('region', { name: '当前品种', exact: true })).toContainText(
        '工程验收 ETF',
      );
      await chartFits(page);
      await page.locator('.price-chart').scrollIntoViewIfNeeded();
      await checkGutter(page, info, viewport.equivalent305);
      await checkLayout(
        page,
        info,
        'etf-initial',
        '.catalog-panel, .published-market .panel, .price-chart, .price-chart canvas, .chart-tools, .segmented',
      );
      await headerControls(page);
      const resized =
        viewport.width <= 390 ? { width: 1440, height: 900 } : { width: 320, height: 844 };
      await page.setViewportSize(resized);
      await chartFits(page);
      await page.locator('.price-chart').scrollIntoViewIfNeeded();
      await checkLayout(
        page,
        info,
        'etf-resized',
        '.published-market .panel, .price-chart, .price-chart canvas, .chart-tools, .segmented',
      );
      await page.setViewportSize({ width: viewport.width, height: viewport.height });
      await chartFits(page);
      await page.locator('.price-chart').scrollIntoViewIfNeeded();
      await checkLayout(
        page,
        info,
        'etf-returned-to-initial',
        '.published-market .panel, .price-chart, .price-chart canvas, .chart-tools, .segmented',
      );
    } finally {
      await finish(state, info);
    }
  });

  test(`offline TEST account long holding/large money/ledger/long versions expanded: ${label}`, async ({
    page,
  }, info) => {
    await page.setViewportSize({ width: viewport.width, height: viewport.height });
    const state = await narrowLayoutFixture(page, 'account', viewport.equivalent305);
    try {
      await page.goto(state.url);
      await expect(page.locator('.sa-summary')).toContainText(state.account.name);
      await expect(page.locator('.sa-summary .sa-metrics')).toContainText('999,999,989,990.00');
      const holding = page.locator('.sa-positions > div');
      await expect(holding.locator('strong')).toHaveText(state.account.instrument_id);
      await expect(holding.locator('span')).toHaveText(['1,000 份', '累计成本 10,010.00 CNY']);
      const holdingGeometry = await holding.evaluate((row) => {
        const viewportRight = document.documentElement.clientWidth;
        return [row, ...row.querySelectorAll('strong,span')].map((node) => {
          const box = node.getBoundingClientRect();
          const element = node as HTMLElement;
          const range = document.createRange();
          range.selectNodeContents(node);
          const text = [...range.getClientRects()];
          return {
            text: node.textContent,
            fits:
              box.left >= -1 &&
              box.right <= viewportRight + 1 &&
              element.scrollWidth <= element.clientWidth + 1 &&
              text.every((part) => part.left >= box.left - 1 && part.right <= box.right + 1),
            lines: new Set(text.map((part) => Math.round(part.top))).size,
          };
        });
      });
      await info.attach('full-holding-geometry.json', {
        body: JSON.stringify(holdingGeometry),
        contentType: 'application/json',
      });
      expect(
        holdingGeometry.every((item) => item.fits),
        'Keep every holding ID digit visible',
      ).toBe(true);
      expect(holdingGeometry.slice(2).every((item) => item.lines === 1)).toBe(true);
      await page.locator('.sa-summary .sa-metrics').scrollIntoViewIfNeeded();
      await checkGutter(page, info, viewport.equivalent305);
      await checkLayout(
        page,
        info,
        'account-core-large-money',
        '.sa-workspace .panel, .sa-actions .button, .sa-picker select, .sa-positions, .sa-positions > div, .sa-positions strong, .sa-positions span',
        '.sa-metrics dd, .sa-order-metrics dd, .sa-positions, .sa-positions > div, .sa-positions strong, .sa-positions span',
      );
      const moneyLines = await page.locator('.sa-metrics dd').evaluateAll((values) =>
        values.map((value) => {
          const range = document.createRange();
          range.selectNodeContents(value);
          return { text: value.textContent, lines: range.getClientRects().length };
        }),
      );
      expect(
        moneyLines.every((value) => value.lines === 1),
        `Metric columns must adapt before splitting these full monetary amounts: ${JSON.stringify(moneyLines)}`,
      ).toBe(true);
      await headerControls(page);
      const versions = page.getByText('查看费用、执行约束与版本标识', { exact: true });
      await versions.click();
      const versionDetails = versions.locator('xpath=..');
      await expect(versionDetails).toHaveAttribute('open', '');
      for (const hash of [
        state.account.binding_hash,
        state.account.state_hash,
        state.account.strategy_release.config_hash,
        state.account.strategy_release.code_hash,
      ])
        await expect(versionDetails.getByText(hash, { exact: true })).toBeVisible();
      await page.getByText('展开输入快照与策略决策依据', { exact: true }).click();
      await expect(
        page.getByText(state.account.source_context[0].registered_observation!.id, { exact: true }),
      ).toBeVisible();
      await page.getByText('展开 2 条账本事实', { exact: true }).click();
      for (const summary of await page.locator('.sa-ledger summary').all()) await summary.click();
      for (const summary of await page.locator('.sa-order details > summary').all())
        await summary.click();
      await expect(page.locator('.sa-ledger details[open]')).toHaveCount(2);
      await expect(page.locator('.sa-ledger .sa-details')).toHaveCount(2);
      await expect(page.locator('.sa-ledger')).toContainText('fill-one');
      await expect(page.locator('.sa-ledger')).toContainText('-10010');
      await checkLayout(
        page,
        info,
        'account-ledger-versions-all-open',
        '.sa-workspace .panel, .sa-details, .sa-ledger, .sa-order, .sa-workspace summary',
        '.sa-metrics dd, .sa-order-metrics dd, .sa-details dd, .sa-ledger p',
      );
    } finally {
      await finish(state, info);
    }
  });
}
