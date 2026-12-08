import { createHash } from 'node:crypto';
import { writeFile } from 'node:fs/promises';
import { fileURLToPath } from 'node:url';
import { expect, test } from '@playwright/test';
import { narrowLayoutFixture } from './narrow-layout-fixtures';
import type { StockCashEvidenceResponse } from '../src/market/stock-cash-evidence-api';

test.skip(process.env.LAICAI_OWNED_REGRESSION_E2E !== '1', 'Explicit closed-DTO browser opt-in');
test.use({ serviceWorkers: 'block' });
const DIST = fileURLToPath(new URL('../../artifacts/stock-v3-dist/', import.meta.url));

test('current source EPS and average ROE retain their report period and original values', async ({
  page,
}, info) => {
  const fixture = await narrowLayoutFixture(page, 'stock', false, DIST, true);
  await page.route(/\/stock-cash-evidence(?:\?.*)?$/, async (route) => {
    const request = route.request();
    const url = new URL(request.url());
    const endpoint = '/api/v1/instruments/XSHG:600519/stock-cash-evidence';
    if (
      url.origin !== new URL(fixture.url).origin ||
      decodeURIComponent(url.pathname) !== endpoint ||
      url.search ||
      request.method() !== 'GET'
    ) {
      fixture.rejected.push('unapproved cash-evidence fixture request');
      await route.abort('blockedbyclient');
      return;
    }
    fixture.calls.push({ method: 'GET', path: endpoint, query: [] });
    const empty: StockCashEvidenceResponse = {
      contract: 'stock-cash-evidence-read/v1',
      scope: 'real',
      instrument_id: 'XSHG:600519',
      checked_at: new Date().toISOString(),
      state: 'not_collected',
      snapshot_id: null,
      receipt_id: null,
      receipt_ordinal: null,
      recorded_at: null,
      started_at: null,
      completed_at: null,
      evidence: null,
    };
    await route.fulfill({
      status: 200,
      headers: { 'content-type': 'application/json', 'cache-control': 'no-store' },
      body: JSON.stringify(empty),
    });
  });
  await page.goto(fixture.url, { waitUntil: 'domcontentloaded' });
  const section = page.getByRole('region', { name: '报告期财务', exact: true });
  await expect(section.locator('dd').filter({ hasText: /^65\.1429\s*元\/股$/ })).toBeVisible();
  await expect(section.locator('dd').filter({ hasText: /^17\.95%$/ })).toBeVisible();
  await expect(section).toContainText('2026 Q2');
  await expect(section).toContainText('不声称是最新财报');
  await expect(section).toContainText('2026-06-30');
  await expect(section).toContainText('2026-08-15');
  await expect(section).toContainText('平均口径 · 非加权、非年化');
  const profileReads = () =>
    fixture.calls.filter((call) => call.path.endsWith('/stock-profile')).length;
  expect(profileReads()).toBe(1);
  await section.getByText('展开原值与财务口径', { exact: true }).click();
  await expect(section.getByText('65.142936 元/股', { exact: true })).toBeVisible();
  await expect(section.getByText('0.179543', { exact: true })).toBeVisible();
  await expect(section).toContainText('不用于重算当日PE');
  expect(profileReads()).toBe(1);
  const geometry = await section.evaluate((node) => {
    const client = document.documentElement.clientWidth;
    const controls = [...node.querySelectorAll('button,summary')]
      .filter((e) => e.getClientRects().length)
      .map((e) => {
        const r = e.getBoundingClientRect();
        return { height: r.height, left: r.left, right: r.right };
      });
    const text: { left: number; right: number }[] = [];
    const walker = document.createTreeWalker(node, NodeFilter.SHOW_TEXT);
    while (walker.nextNode()) {
      const range = document.createRange();
      range.selectNodeContents(walker.currentNode);
      for (const r of range.getClientRects())
        if (r.width && r.height) text.push({ left: r.left, right: r.right });
    }
    return {
      client_width: client,
      scroll_width: document.documentElement.scrollWidth,
      controls,
      text,
    };
  });
  expect(geometry.scroll_width).toBeLessThanOrEqual(geometry.client_width);
  for (const r of [...geometry.controls, ...geometry.text]) {
    expect(r.left).toBeGreaterThanOrEqual(-0.5);
    expect(r.right).toBeLessThanOrEqual(geometry.client_width + 0.5);
  }
  for (const r of geometry.controls) expect(r.height).toBeGreaterThanOrEqual(44);
  // Capture the full document from its real top so its fixed header does not
  // paint over a mid-document component crop. The fixture caption stays in flow.
  await page.evaluate(() => window.scrollTo({ top: 0, behavior: 'instant' }));
  await expect.poll(() => page.evaluate(() => window.scrollY)).toBe(0);
  const screenshot = await page.screenshot({
    path: info.outputPath('financials-expanded.png'),
    fullPage: true,
    animations: 'disabled',
  });
  expect(fixture.rejected).toEqual([]);
  expect(fixture.errors).toEqual([]);
  expect(fixture.calls.every((call) => call.method === 'GET')).toBe(true);
  await writeFile(
    info.outputPath('financials-proof.json'),
    JSON.stringify(
      {
        contract: 'stock-financials-closed-dto-proof/v1',
        evidence: 'Offline closed DTOs and built assets; no PG, normal API or real-source claim',
        project: info.project.name,
        viewport: info.project.use.viewport,
        source_contract: fixture.stock.current_source_contract,
        financials: fixture.stock.profile.financials,
        profile_reads: profileReads(),
        geometry,
        screenshot_sha256: createHash('sha256').update(screenshot).digest('hex'),
        rejected: fixture.rejected,
        errors: fixture.errors,
      },
      null,
      2,
    ),
  );
});
