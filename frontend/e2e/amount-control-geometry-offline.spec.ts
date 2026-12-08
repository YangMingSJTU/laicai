import { readFile } from 'node:fs/promises';
import { extname, resolve, sep } from 'node:path';
import { fileURLToPath } from 'node:url';
import { expect, test, type Locator, type Page } from '@playwright/test';
import { accountFixture } from '../src/execution/accounts.test-support';
import { comparisonService } from '../src/execution/comparison.test-support';
import { corporateService } from '../src/execution/corporate-test-support';
import { valuationService } from '../src/execution/valuation.test-support';

const ROOT = fileURLToPath(new URL('../../', import.meta.url));
const ORIGIN = 'https://laicai.invalid';
const dist = process.env.LAICAI_AMOUNT_CONTROL_DIST;
if (
  dist !== undefined &&
  (!dist ||
    ![
      'current47-amount-control-red-v1-dist-20261026',
      'current47-amount-control-fix-v1-dist-20261026',
    ].some((name) => resolve(dist) === resolve(ROOT, '.local', name)))
)
  throw new Error('Exact owned isolated presentation build is required');
const DIST = dist === undefined ? null : resolve(dist);
test.skip(DIST === null, 'Requires an explicit owned isolated amount-control presentation build');
const MIME: Record<string, string> = {
  '.html': 'text/html',
  '.js': 'text/javascript',
  '.css': 'text/css',
  '.svg': 'image/svg+xml',
  '.png': 'image/png',
  '.woff2': 'font/woff2',
};

async function fixture(page: Page) {
  if (DIST === null) throw new Error('Exact owned isolated presentation build is required');
  const account = accountFixture();
  const corporate = corporateService([account]);
  const comparison = comparisonService([account]);
  const valuation = valuationService([account]);
  const rejected: string[] = [],
    errors: string[] = [];
  page.on('pageerror', (error) => errors.push(error.message));
  await page.route('**/*', async (route) => {
    const request = route.request(),
      url = new URL(request.url());
    if (url.origin !== ORIGIN || request.method() !== 'GET') {
      rejected.push(request.method() + ' ' + url.origin + url.pathname);
      await route.abort('blockedbyclient');
      return;
    }
    if (!url.pathname.startsWith('/api/')) {
      const relative = url.pathname === '/' ? 'index.html' : url.pathname.slice(1);
      const filename = resolve(DIST, relative);
      if (
        !(relative === 'index.html' || /^assets\/[A-Za-z0-9._-]+$/.test(relative)) ||
        !filename.startsWith(DIST + sep) ||
        !MIME[extname(filename)]
      ) {
        rejected.push(url.pathname);
        await route.abort('blockedbyclient');
        return;
      }
      await route.fulfill({
        status: 200,
        contentType: MIME[extname(filename)],
        body: await readFile(filename),
      });
      return;
    }
    if (url.pathname.startsWith('/api/v1/system/')) {
      expect([
        '/api/v1/system/alerts',
        '/api/v1/system/scans',
        '/api/v1/system/incident-monitor',
      ]).toContain(url.pathname);
      await route.fulfill({
        status: 503,
        contentType: 'application/json',
        body: '{"code":"TEST_SHELL_UNAVAILABLE"}',
      });
      return;
    }
    expect(url.pathname).toMatch(/^\/api\/v1\/simulations\/accounts(?:\/|$)/);
    expect(url.searchParams.get('scope')).toBe('fixture');
    const service = url.pathname.endsWith('/valuation-reports')
      ? valuation
      : url.pathname.endsWith('/corporate-actions')
        ? corporate
        : comparison;
    const response = await service.fetch(request.url(), { method: 'GET' });
    await route.fulfill({
      status: response.status,
      headers: Object.fromEntries(response.headers),
      body: Buffer.from(await response.arrayBuffer()),
    });
  });
  await page.goto('/?page=simulation&simulation_scope=fixture');
  await expect(page.locator('.sa-summary .sa-metrics dd').first()).toHaveText('89,990.00');
  await expect(page.locator('.ac-report')).toBeVisible();
  await expect(page.locator('.av-equity dd')).toHaveText('100,580.00');
  await expect(page.locator('.ca-metrics')).toBeVisible();
  return { errors, rejected };
}

async function target(page: Page, locator: Locator) {
  await expect(locator).toBeVisible();
  await locator.evaluate((element) => {
    const header = document.querySelector('.site-header')?.getBoundingClientRect().bottom ?? 0;
    window.scrollTo({
      top: window.scrollY + element.getBoundingClientRect().top - header - 16,
      behavior: 'instant',
    });
  });
  const box = await locator.evaluate((element) => {
    const r = element.getBoundingClientRect();
    const hit = document.elementFromPoint((r.left + r.right) / 2, (r.top + r.bottom) / 2);
    const range = document.createRange();
    range.selectNodeContents(element);
    return {
      height: r.height,
      left: r.left,
      right: r.right,
      hit: hit === element || element.contains(hit),
      text: [...range.getClientRects()].map((x) => ({ left: x.left, right: x.right })),
    };
  });
  expect(box.height).toBeGreaterThanOrEqual(44);
  expect(box.hit).toBe(true);
  for (const text of box.text) {
    expect(text.left).toBeGreaterThanOrEqual(box.left);
    expect(text.right).toBeLessThanOrEqual(box.right);
  }
}

for (const width of [1440, 1024, 390, 320])
  test(`amount read/export targets keep 44px and complete expanded facts at client ${width}`, async ({
    page,
  }, info) => {
    const height = width <= 390 ? 844 : 900;
    await page.setViewportSize({ width, height });
    const state = await fixture(page);
    const initial = await page.evaluate(() => ({
      inner: innerWidth,
      client: document.documentElement.clientWidth,
    }));
    if (initial.client !== width) {
      expect(initial.inner).toBe(width);
      const delta = initial.inner - initial.client;
      expect(delta).toBeGreaterThan(0);
      await page.setViewportSize({ width: width + delta, height });
    }
    expect(await page.evaluate(() => document.documentElement.clientWidth)).toBe(width);
    const controls = page.locator(
      '.sa-export .button,.ac-export-row .button,.av-section > .sa-row > .button,.ca-section > .sa-row > .button',
    );
    await expect(controls).toHaveCount(6);
    for (const control of await controls.all()) await target(page, control);
    if (width > 639)
      // The scoped fix must not inflate unrelated dense range presets.
      expect((await page.locator('.ac-presets .button').first().boundingBox())!.height).toBe(32);
    const panel = page.getByRole('region', { name: '收益与基准', exact: true });
    await panel.getByText('费用与现金分红', { exact: false }).click();
    await expect(panel.getByRole('table')).toBeVisible();
    await panel.getByText('逐点数据与估值依据', { exact: false }).click();
    await expect(panel.getByText('开户原点', { exact: true })).toBeVisible();
    await page
      .getByRole('region', { name: '资产估值', exact: true })
      .getByText('展开报告持仓与价格依据', { exact: true })
      .click();
    await expect(page.getByText('10,500.00', { exact: true }).first()).toBeVisible();
    await page
      .getByRole('region', { name: '公司行动', exact: true })
      .getByText('展开分红阶段与依据', { exact: true })
      .click();
    await expect(page.locator('.ca-timeline')).toBeVisible();
    const geometry = await page.locator('.sa-account').evaluate((root) => {
      return {
        client: document.documentElement.clientWidth,
        scroll: document.documentElement.scrollWidth,
        amounts: [
          ...root.querySelectorAll('.sa-metrics dd,.av-metrics dd,.ac-ending dd,.ca-metrics dd'),
        ].map((element) => {
          const r = document.createRange();
          r.selectNodeContents(element);
          return {
            text: element.textContent,
            lines: new Set(
              [...r.getClientRects()].filter((x) => x.width && x.height).map((x) => x.top),
            ).size,
          };
        }),
      };
    });
    expect(geometry.scroll).toBeLessThanOrEqual(geometry.client);
    expect(geometry.amounts.every((x) => x.lines === 1)).toBe(true);
    await info.attach('expanded-amount-geometry', {
      body: JSON.stringify(geometry),
      contentType: 'application/json',
    });
    await page.screenshot({
      path: info.outputPath(`expanded-client-${width}.png`),
      fullPage: true,
    });
    expect(state.errors).toEqual([]);
    expect(state.rejected).toEqual([]);
  });
