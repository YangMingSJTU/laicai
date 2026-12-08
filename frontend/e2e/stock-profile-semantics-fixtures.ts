import type { Page } from '@playwright/test';
import { jsonResponse } from '../src/market/api.test-support';
import { STOCK_PROFILE_ID, type StockSourceContract } from '../src/market/stock-profile-api';
import { stockProfileFixture } from '../src/market/stock-profile.test-support';
import { NARROW_ORIGIN, narrowLayoutFixture } from './narrow-layout-fixtures';

// Extend only the exact stock GET of the existing closed offline shell. Assets,
// system reads and all unknown requests remain locally fulfilled or rejected.
export async function stockSemanticsFixture(
  page: Page,
  source: StockSourceContract,
  engineering305 = false,
) {
  const shell = await narrowLayoutFixture(page, 'stock', engineering305);
  const payload = stockProfileFixture(source);
  if (source === 'stock-profile/v3') {
    // Explicit synthetic same-day rows prove the current contract does not dedupe.
    payload.profile.distributions.records[1] = { ...payload.profile.distributions.records[0] };
  }
  const state = { status: 200, body: payload as unknown };
  const path = `/api/v1/instruments/${STOCK_PROFILE_ID}/stock-profile`;
  await page.route(/\/stock-profile(?:\?.*)?$/, async (route) => {
    const request = route.request();
    const url = new URL(request.url());
    if (
      url.origin !== NARROW_ORIGIN ||
      decodeURIComponent(url.pathname) !== path ||
      request.method() !== 'GET' ||
      [...url.searchParams].length !== 0
    ) {
      shell.rejected.push(`${request.method()} ${url.origin}${url.pathname}?${url.searchParams}`);
      await route.abort('blockedbyclient');
      return;
    }
    shell.calls.push({ method: 'GET', path, query: [] });
    const response = jsonResponse(state.body, state.status);
    await route.fulfill({
      status: response.status,
      contentType: 'application/json',
      headers: { 'cache-control': 'no-store' },
      body: await response.text(),
    });
  });
  return { ...shell, payload, state, path };
}
