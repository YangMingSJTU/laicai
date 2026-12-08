import type { Page } from '@playwright/test';
import { STOCK_QUERY_ID } from '../src/market/stock-distribution-query-api';
import {
  emptyQueryFixture,
  queryFixture,
} from '../src/market/stock-distribution-query.test-support';
import { stockUnavailable } from '../src/market/stock-profile.test-support';
import { NARROW_ORIGIN } from './narrow-layout-fixtures';
import { stockSemanticsFixture } from './stock-profile-semantics-fixtures';

export type QueryFailure = 403 | 404 | 409 | 503 | 'invalid' | null;

/** Synthetic, locally fulfilled evidence; neither a source capture nor an API probe. */
export async function stockDistributionQueryFixture(page: Page, engineering305 = false) {
  const shell = await stockSemanticsFixture(page, 'stock-profile/v3', engineering305);
  const batches = {
    initial: {
      first: queryFixture({ sameDate: true, cash: '1.1234567890120000' }),
      next: queryFixture({ sameDate: true, cash: '1.1234567890120000', offset: 5 }),
    },
    fresh: {
      first: queryFixture({ sameDate: true, cash: '2.34570', seconds: 60 }),
      next: queryFixture({ sameDate: true, cash: '2.34570', seconds: 60, offset: 5 }),
    },
  };
  const state = {
    head: 'initial' as 'initial' | 'fresh' | 'empty',
    nextPageFailure: null as QueryFailure,
  };
  const queryCalls: { cursor: string | null; snapshot: string | null; receipt: string | null }[] =
    [];
  const path = `/api/v1/instruments/${STOCK_QUERY_ID}/stock-distributions`;
  // Registered after the existing catch-all shell, this exact route never falls
  // through. Unknown origin, method, path, parameters or cursors are rejected.
  await page.route(/\/stock-distributions(?:\?.*)?$/, async (route) => {
    const request = route.request();
    const url = new URL(request.url());
    const cursor = url.searchParams.get('cursor');
    const parameters = [...url.searchParams];
    const batch = Object.values(batches).find((item) => item.first.next_cursor === cursor);
    if (
      url.origin !== NARROW_ORIGIN ||
      request.method() !== 'GET' ||
      decodeURIComponent(url.pathname) !== path ||
      url.searchParams.get('limit') !== '5' ||
      parameters.length !== (cursor === null ? 1 : 2) ||
      parameters.some(([key]) => !['limit', 'cursor'].includes(key)) ||
      parameters.some(([key]) => url.searchParams.getAll(key).length !== 1) ||
      (cursor !== null && !batch)
    ) {
      shell.rejected.push(`${request.method()} ${url.origin}${url.pathname}?${url.searchParams}`);
      await route.abort('blockedbyclient');
      return;
    }
    const response = cursor
      ? batch!.next
      : state.head === 'empty'
        ? emptyQueryFixture()
        : batches[state.head].first;
    shell.calls.push({ method: request.method(), path, query: parameters });
    queryCalls.push({
      cursor,
      snapshot: response.context?.snapshot_id ?? null,
      receipt: response.context?.receipt_id ?? null,
    });
    const failure = cursor ? state.nextPageFailure : null;
    const body: unknown =
      failure === 'invalid' && response.data_mode === 'real'
        ? {
            ...response,
            // A machine-level semantic violation, not merely a changed label.
            items: response.items.map((item, index) =>
              index === 0 ? { ...item, implementation_status: 'implemented' } : item,
            ),
          }
        : failure
          ? { detail: { code: 'SYNTHETIC_QUERY_REJECTION' } }
          : response;
    await route.fulfill({
      status: typeof failure === 'number' ? failure : 200,
      contentType: 'application/json',
      headers: { 'cache-control': 'no-store' },
      body: JSON.stringify(body),
    });
  });
  return {
    ...shell,
    queryState: state,
    batches,
    queryCalls,
    queryPath: path,
    emptyProfile: () => {
      shell.state.body = stockUnavailable();
    },
  };
}

export type StockDistributionQueryFixture = Awaited<
  ReturnType<typeof stockDistributionQueryFixture>
>;
