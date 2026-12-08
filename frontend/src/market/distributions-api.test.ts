import { afterEach, describe, expect, it, vi } from 'vitest';
import { apiErrorMessage } from './api';
import { jsonResponse, TEST_SECTION } from './api.test-support';
import { getDistributions, type DistributionPageRequest } from './distributions-api';
import { DISTRIBUTION_ID, distributionPage } from './distributions.test-support';

const originalFetch = globalThis.fetch;
afterEach(() => vi.stubGlobal('fetch', originalFetch));
function respond(value: unknown) {
  const fetch = vi.fn().mockResolvedValue(jsonResponse(value));
  vi.stubGlobal('fetch', fetch);
  return fetch;
}
function pageRequest(): DistributionPageRequest {
  const first = distributionPage({ total: 23 });
  return {
    cursor: 'page-20',
    snapshot: first,
    seenIds: first.items.map((item) => item.id),
    lastItem: first.items[19],
  };
}

describe('official ETF distributions API boundary', () => {
  it('preserves exact per-unit decimals and cancellation without leaking cached requests', async () => {
    const value = distributionPage();
    value.items[0].cash_per_unit = '0.12300001';
    const fetch = respond(value);
    const controller = new AbortController();
    expect(await getDistributions(DISTRIBUTION_ID, undefined, controller.signal)).toEqual(value);
    expect(fetch).toHaveBeenCalledWith(
      '/api/v1/instruments/XSHG%3A510300/distributions?limit=20',
      expect.objectContaining({
        signal: controller.signal,
        cache: 'no-store',
        headers: { Accept: 'application/json' },
      }),
    );
  });
  it.each([
    'https://www.sse.com.cn/disclosure/fund/announcement/c/2026-09-30/510300_20260930_VTCZ.pdf',
    'https://www.sse.com.cn/disclosure/fund/announcement/c/new/2026-09-30/510300_20260930_X_Y.pdf',
    'https://www.sse.com.cn/disclosure/fund/announcement/c/2026-09-30/510300_20260930_X_Y.pdf',
  ])('accepts the reviewed official path variant %s', async (documentUrl) => {
    const value = distributionPage();
    value.items[0].document_url = documentUrl;
    respond(value);
    expect(await getDistributions(DISTRIBUTION_ID)).toEqual(value);
  });
  it('accepts an honest zero-record search without turning missing TTM into zero', async () => {
    const value = distributionPage({ total: 0 });
    respond(value);
    expect(await getDistributions(DISTRIBUTION_ID)).toEqual(value);
  });
  it('accepts unavailable contracts, including explicitly isolated fixture identities', async () => {
    respond(TEST_SECTION);
    expect(await getDistributions(DISTRIBUTION_ID)).toEqual(TEST_SECTION);
    respond({ ...TEST_SECTION, instrument_id: 'TEST:ETF' });
    expect((await getDistributions('TEST:ETF')).data_mode).toBe('unavailable');
  });
  it('reads a second page only against its frozen snapshot, summary and previous tail', async () => {
    const value = distributionPage({ total: 23, offset: 20 });
    const fetch = respond(value);
    expect(await getDistributions(DISTRIBUTION_ID, pageRequest())).toEqual(value);
    expect(fetch.mock.calls[0][0]).toContain('limit=20&cursor=page-20');
  });
  it.each([
    ['instrument_id', 'XSHG:510500'],
    ['data_mode', 'fixture'],
    ['snapshot_id', 'abc'],
    ['quality.status', 'valid'],
    ['quality.reason_code', 'DATA_READY'],
    ['quality.reason', ' '],
    ['quality.secret', 'never-display'],
    ['summary.record_count', -1],
    ['summary.record_count', 0.5],
    ['summary.record_count', '1'],
    ['summary.coverage_start', '2026-02-30'],
    ['summary.coverage_start', '2027-01-01'],
    ['summary.coverage_end', '2026-09-29'],
    ['summary.history_complete', true],
    ['summary.ttm_cash_per_unit', '0'],
    ['summary.distribution_yield_ttm', '0'],
    ['summary.extra', 'unreviewed'],
    ['as_of', '2026-10-11 10:01:00'],
    ['as_of', '2026-10-11T10:01:00'],
    ['as_of', '2026-02-30T10:01:00Z'],
    ['as_of', '2026-10-11T24:00:00Z'],
    ['as_of', '2026-10-11T09:59:59Z'],
    ['next_cursor', 'javascript:alert(1)'],
    ['next_cursor', 'x'.repeat(2049)],
    ['items.0.id', 'A'.repeat(64)],
    ['items.0.document_sha256', 'a'.repeat(63)],
    ['items.0.announced_on', '2026-02-30'],
    ['items.0.record_date', '2026-09-01'],
    ['items.0.ex_date', '2026-10-03'],
    ['items.0.payment_date', '2026-10-01'],
    ['items.0.currency', 'USD'],
    ['items.0.cash_per_unit', '0'],
    ['items.0.cash_per_unit', '-1'],
    ['items.0.cash_per_unit', '01.23'],
    ['items.0.cash_per_unit', '1e-3'],
    ['items.0.cash_per_unit', 0.123],
    ['items.0.cash_per_unit', '1'.repeat(65)],
    ['items.0.cash_per_unit', '1000.00000001'],
    ['items.0.cash_per_unit', '0.123456789'],
    ['items.0.received_at', '2026-10-11T10:00:00'],
    ['items.0.received_at', '2026-10-11T11:00:00Z'],
    ['items.0.received_at', '2026-09-29T15:59:59Z'],
    ['items.0.document_url', 'javascript:alert(1)'],
    [
      'items.0.document_url',
      'https://user:secret@www.sse.com.cn/disclosure/fund/announcement/c/new/2026-09-30/510300_20260930_VTCZ.pdf',
    ],
    [
      'items.0.document_url',
      'https://evil.example/disclosure/fund/announcement/c/new/2026-09-30/510300_20260930_VTCZ.pdf',
    ],
    [
      'items.0.document_url',
      'https://www.sse.com.cn.evil.example/disclosure/fund/announcement/c/new/2026-09-30/510300_20260930_VTCZ.pdf',
    ],
    [
      'items.0.document_url',
      'https://www.sse.com.cn/disclosure/fund/announcement/c/new/2026-09-30/510500_20260930_VTCZ.pdf',
    ],
    [
      'items.0.document_url',
      'https://www.sse.com.cn/disclosure/fund/announcement/c/new/2026-09-30/510300_20260930_VTCZ.pdf?token=secret',
    ],
    [
      'items.0.document_url',
      'https://www.sse.com.cn/disclosure/fund/announcement/c/new/2026-09-30/510300_20260930_VTCZ.pdf#fragment',
    ],
    [
      'items.0.document_url',
      'http://www.sse.com.cn/disclosure/fund/announcement/c/new/2026-09-30/510300_20260930_VTCZ.pdf',
    ],
    ['items.0.raw_payload', { secret: 'never-display' }],
    ['provider_secret', 'never-display'],
  ])('rejects malformed or overclaimed %s', async (path, invalid) => {
    const value: unknown = distributionPage();
    const keys = path.split('.');
    let parent = value as Record<string, unknown>;
    for (const key of keys.slice(0, -1)) parent = parent[key] as Record<string, unknown>;
    parent[keys.at(-1)!] = invalid;
    respond(value);
    await expect(getDistributions(DISTRIBUTION_ID)).rejects.toMatchObject({
      code: 'INVALID_RESPONSE',
    });
  });
  it('does not round microsecond receipt chronology to JavaScript milliseconds', async () => {
    const value = distributionPage();
    value.items[0].received_at = '2026-10-11T10:01:00.000001Z';
    value.as_of = '2026-10-11T10:01:00.000000Z';
    respond(value);
    await expect(getDistributions(DISTRIBUTION_ID)).rejects.toMatchObject({
      code: 'INVALID_RESPONSE',
    });
  });
  it('rejects incomplete pages, duplicates, disorder and false terminal totals', async () => {
    const duplicate = distributionPage({ total: 2 });
    duplicate.items[1] = duplicate.items[0];
    const disorder = distributionPage({ total: 2 });
    disorder.items.reverse();
    const tooMany = distributionPage({ total: 23 });
    tooMany.items.push(distributionPage({ total: 23, offset: 20 }).items[0]);
    for (const value of [
      duplicate,
      disorder,
      tooMany,
      { ...distributionPage({ total: 23 }), next_cursor: null },
      { ...distributionPage(), next_cursor: 'unnecessary' },
      { ...distributionPage(), items: [] },
      { ...distributionPage(), data_mode: 'unavailable' },
    ]) {
      respond(value);
      await expect(getDistributions(DISTRIBUTION_ID)).rejects.toMatchObject({
        code: 'INVALID_RESPONSE',
      });
    }
  });
  it('rejects same-day incorrectly sorted IDs', async () => {
    const value = distributionPage({ total: 2 });
    value.items[1] = { ...value.items[0], id: 'f'.repeat(64) };
    respond(value);
    await expect(getDistributions(DISTRIBUTION_ID)).rejects.toMatchObject({
      code: 'INVALID_RESPONSE',
    });
  });
  it.each(['snapshot', 'summary', 'as_of', 'duplicate', 'disorder', 'cursor', 'unavailable'])(
    'rejects cross-page %s',
    async (invalid) => {
      const value = distributionPage({ total: 23, offset: 20 });
      const page = pageRequest();
      if (invalid === 'snapshot') value.snapshot_id = 'c'.repeat(64);
      if (invalid === 'summary') value.summary.coverage_start = '2026-01-06';
      if (invalid === 'as_of') value.as_of = '2026-10-11T10:02:00Z';
      if (invalid === 'duplicate') value.items[0] = page.snapshot.items[0];
      if (invalid === 'disorder') value.items[0] = { ...page.lastItem, id: 'f'.repeat(64) };
      if (invalid === 'cursor') value.next_cursor = page.cursor;
      respond(invalid === 'unavailable' ? TEST_SECTION : value);
      await expect(getDistributions(DISTRIBUTION_ID, page)).rejects.toMatchObject({
        code: 'INVALID_RESPONSE',
      });
    },
  );
  it('never accepts a real response under a TEST identity', async () => {
    const value = distributionPage();
    value.instrument_id = 'TEST:ETF';
    respond(value);
    await expect(getDistributions('TEST:ETF')).rejects.toMatchObject({ code: 'INVALID_RESPONSE' });
  });
  it('sanitizes server and proxy failures and propagates cancellation', async () => {
    vi.stubGlobal(
      'fetch',
      vi
        .fn()
        .mockResolvedValue(
          new Response('<secret>postgresql://password@private</secret>', { status: 503 }),
        ),
    );
    await expect(getDistributions(DISTRIBUTION_ID)).rejects.toMatchObject({
      code: 'REQUEST_FAILED',
      status: 503,
    });
    vi.stubGlobal(
      'fetch',
      vi
        .fn()
        .mockResolvedValue(
          jsonResponse({ detail: { code: 'DISCLOSURE_SNAPSHOT_CHANGED', raw: 'secret' } }, 409),
        ),
    );
    try {
      await getDistributions(DISTRIBUTION_ID);
    } catch (error) {
      expect(apiErrorMessage(error)).toContain('资料版本已变化');
      expect(apiErrorMessage(error)).not.toContain('secret');
    }
    vi.stubGlobal('fetch', vi.fn().mockRejectedValue(new Error('private socket')));
    await expect(getDistributions(DISTRIBUTION_ID)).rejects.toMatchObject({
      code: 'CONNECTION_FAILED',
    });
    const controller = new AbortController();
    controller.abort();
    vi.stubGlobal('fetch', vi.fn().mockRejectedValue(new DOMException('Aborted', 'AbortError')));
    await expect(
      getDistributions(DISTRIBUTION_ID, undefined, controller.signal),
    ).rejects.toMatchObject({ name: 'AbortError' });
    vi.stubGlobal(
      'fetch',
      vi.fn().mockResolvedValue(new Response('invalid-json', { status: 200 })),
    );
    await expect(getDistributions(DISTRIBUTION_ID)).rejects.toMatchObject({
      code: 'INVALID_RESPONSE',
    });
  });
});
