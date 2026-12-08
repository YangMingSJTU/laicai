import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { expect, test } from '@playwright/test';
import { type PublishedDistributions } from '../src/market/distributions-api';
import { captureComparisonViewport } from './comparison-screenshots';

// Real stored official documents and ETF prices. No mocks, seed, database connection or process.
const root = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '../..');
const origin = 'http://127.0.0.1:8035';
const endpoint = '/api/v1/instruments/XSHG%3A510300/distributions?limit=20';
const enabled =
  process.env.LAICAI_DISTRIBUTIONS_LIVE_E2E === '1' &&
  process.env.LAICAI_E2E_DATABASE_ISOLATED === '1';
let source: PublishedDistributions;

function isolation() {
  const url = new URL(process.env.LAICAI_DISTRIBUTIONS_DATABASE_URL ?? '');
  if (
    !['postgresql:', 'postgresql+psycopg:'].includes(url.protocol) ||
    url.hostname !== '127.0.0.1' ||
    url.port !== '15432' ||
    url.pathname !== '/laicai_test_fund_distributions_live20261011' ||
    url.search !== '' ||
    url.hash !== ''
  )
    throw new Error('Exact isolated real-distributions database required; this suite never seeds');
}

test.describe('真实官方 ETF 分配同页只读验收', () => {
  test.skip(!enabled, 'Requires explicit distributions and isolated-database flags');
  test.beforeAll(async ({ request }) => {
    isolation();
    const response = await request.get(endpoint);
    expect(response.ok()).toBe(true);
    expect(response.headers()['cache-control']).toBe('no-store');
    source = (await response.json()) as PublishedDistributions;
    expect(source).toMatchObject({
      instrument_id: 'XSHG:510300',
      data_mode: 'real',
      quality: { status: 'partial', reason_code: 'DISCLOSURE_RECORDS_ONLY' },
      summary: {
        record_count: 1,
        coverage_start: '2026-01-05',
        history_complete: false,
        ttm_cash_per_unit: null,
        distribution_yield_ttm: null,
      },
      next_cursor: null,
    });
    expect(source.snapshot_id).toMatch(/^[a-f0-9]{64}$/);
    expect(source.items).toHaveLength(1);
    expect(source.items[0]).toMatchObject({
      announced_on: '2026-01-12',
      record_date: '2026-01-16',
      ex_date: '2026-01-19',
      payment_date: '2026-01-27',
      cash_per_unit: '0.123',
      currency: 'CNY',
      document_url:
        'https://www.sse.com.cn/disclosure/fund/announcement/c/new/2026-01-12/510300_20260112_VTCZ.pdf',
      document_sha256: 'c8ff747d02fa90db72320458c38249f73720b932d61b7e088f033583aab63992',
    });
  });
  for (const viewport of [
    { width: 1440, height: 900 },
    { width: 1024, height: 768 },
    { width: 390, height: 844 },
  ]) {
    test(`official amount, dates, source and layout ${viewport.width}`, async ({
      page,
      request,
    }) => {
      await page.setViewportSize(viewport);
      const pageErrors: string[] = [];
      const requests: { method: string; origin: string }[] = [];
      page.on('pageerror', (error) => pageErrors.push(error.message));
      page.on('request', (request) => {
        const url = new URL(request.url());
        if (url.pathname.startsWith('/api/'))
          requests.push({ method: request.method(), origin: url.origin });
      });
      await page.goto('/?page=market');
      await expect(
        page.getByRole('region', { name: '当前品种' }).getByText('4.385', { exact: true }),
      ).toBeVisible();
      const panel = page.getByRole('region', { name: '收益分配', exact: true });
      await expect(panel.locator('.fund-distribution-summary dd')).toHaveText([
        /0\.123\s*元\s*\/\s*份/,
        '2026-01-19',
        /1\s*条/,
      ]);
      await expect(panel.getByText(/公告资料非实时行情/)).toBeVisible();
      await expect(panel.getByText(/未核验完整历史，不计算 TTM 分配率/)).toBeVisible();
      await expect(panel.getByText('0.00%', { exact: true })).toHaveCount(0);
      await expect(panel.getByText('公告派息日', { exact: true })).toHaveCount(0);
      await expect(panel.getByRole('button', { name: '再加载 20 条分配公告' })).toHaveCount(0);
      await captureComparisonViewport(
        page,
        panel,
        path.join(root, `docs/assets/fund-distributions-core-${viewport.width}.png`),
      );
      const beforeUrl = page.url();
      await panel.getByRole('button', { name: '展开公告依据', exact: true }).click();
      await expect(panel.getByText('权益登记日', { exact: true }).locator('..')).toContainText(
        '2026-01-16',
      );
      await expect(panel.getByText('公告派息日', { exact: true }).locator('..')).toContainText(
        '2026-01-27',
      );
      await expect(panel.getByText(source.items[0].document_sha256, { exact: true })).toBeVisible();
      await expect(
        panel.getByText(new URL(source.items[0].document_url).pathname, { exact: true }),
      ).toBeVisible();
      await expect(panel.getByText(/不是账户资格、扣税结果或实际到账凭证/)).toBeVisible();
      await panel.getByRole('button', { name: '展开检索范围与来源', exact: true }).click();
      await expect(panel.getByText(source.snapshot_id, { exact: true })).toBeVisible();
      await expect(
        panel.getByText(`${source.summary.coverage_start} 至 ${source.summary.coverage_end}`, {
          exact: true,
        }),
      ).toBeVisible();
      await expect(panel.getByText('1 / 1 条', { exact: true })).toBeVisible();
      const links = panel.getByRole('link', { name: '上海证券交易所' });
      await expect(links).toHaveCount(2);
      for (const link of await links.all()) {
        await expect(link).toHaveAttribute('href', 'https://www.sse.com.cn');
        await expect(link).toHaveAttribute('rel', 'noopener noreferrer');
        await expect(link).toHaveAttribute('referrerpolicy', 'no-referrer');
      }
      await expect(panel.locator('iframe')).toHaveCount(0);
      expect(page.url()).toBe(beforeUrl);
      await captureComparisonViewport(
        page,
        panel.locator('.fund-distribution-record'),
        path.join(root, `docs/assets/fund-distributions-source-${viewport.width}.png`),
      );
      expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(
        true,
      );
      const after = await request.get(endpoint);
      expect(await after.json()).toEqual(source);
      expect(pageErrors).toEqual([]);
      expect(requests.length).toBeGreaterThan(0);
      expect(
        requests.every((request) => request.method === 'GET' && request.origin === origin),
      ).toBe(true);
    });
  }
});
