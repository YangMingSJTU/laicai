import { afterEach, describe, expect, it, vi } from 'vitest';
import { jsonResponse } from './api.test-support';
import { getStockProfile, parseStockProfile, STOCK_PROFILE_ID } from './stock-profile-api';
import { stockProfileFixture, stockUnavailable } from './stock-profile.test-support';

afterEach(() => vi.unstubAllGlobals());
type Payload = ReturnType<typeof stockProfileFixture>;
describe('independent display-only stock profile wire boundary', () => {
  it('accepts only the current reported projection without rewriting source identity', () => {
    const payload = stockProfileFixture();
    expect(parseStockProfile(payload, STOCK_PROFILE_ID)).toEqual(payload);
    expect(payload.contract).toBe('stock-profile-read/v3');
    expect(payload.current_source_contract).toBe('stock-profile/v3');
    expect(payload.profile.contract).toBe('stock-profile-projection/v2');
    expect(payload.profile.source_contract).toBe('stock-profile/v3');
    for (const row of payload.profile.distributions.records)
      expect(row).toMatchObject({
        status: 'reported',
        implementation_status: 'unverified',
        payment_status: 'unverified',
      });
  });
  it('preserves same-day distinct or identical source rows for current v3 facts', () => {
    const payload = stockProfileFixture();
    payload.profile.distributions.records[1] = { ...payload.profile.distributions.records[0] };
    expect(parseStockProfile(payload, STOCK_PROFILE_ID)).toEqual(payload);
    expect(payload.profile.distributions.records).toHaveLength(5);
  });
  it.each(['600519-display-profile/v1', '600519-display-profile/v2'])(
    'rejects parser %s throughout current facts and latest receipts',
    (opposite) => {
      for (const section of [
        'company',
        'shares',
        'quote',
        'financials',
        'industry',
        'distributions',
      ] as const) {
        const payload = stockProfileFixture();
        Object.assign(payload.profile[section].evidence, { parser_version: opposite });
        expect(() => parseStockProfile(payload, STOCK_PROFILE_ID)).toThrow('INVALID_RESPONSE');
      }
      const identity = stockProfileFixture();
      Object.assign(identity.profile.company.identity_evidence, { parser_version: opposite });
      expect(() => parseStockProfile(identity, STOCK_PROFILE_ID)).toThrow('INVALID_RESPONSE');
      for (let index = 0; index < 7; index++) {
        const payload = stockProfileFixture();
        Object.assign(payload.latest_receipt.evidence[index], { parser_version: opposite });
        expect(() => parseStockProfile(payload, STOCK_PROFILE_ID)).toThrow('INVALID_RESPONSE');
      }
    },
  );
  it('preserves the complete original batch and separate current evidence receipt without an as_of fiction', async () => {
    const payload = stockProfileFixture();
    expect(parseStockProfile(payload, STOCK_PROFILE_ID)).toEqual(payload);
    const fetch = vi.fn().mockResolvedValue(jsonResponse(payload));
    vi.stubGlobal('fetch', fetch);
    const controller = new AbortController();
    expect(await getStockProfile(STOCK_PROFILE_ID, controller.signal)).toEqual(payload);
    expect(fetch).toHaveBeenCalledExactlyOnceWith(
      '/api/v1/instruments/XSHG%3A600519/stock-profile',
      expect.objectContaining({ method: 'GET', cache: 'no-store', signal: controller.signal }),
    );
    expect(payload.profile.received_at).not.toBe(payload.latest_receipt.received_at);
    expect(payload).not.toHaveProperty('as_of');
  });
  it('accepts the exact unavailable envelope with both nullable fields absent together', () => {
    expect(parseStockProfile(stockUnavailable(), STOCK_PROFILE_ID)).toEqual(stockUnavailable());
  });
  it.each([
    ['extra envelope', (p: Payload) => Object.assign(p, { permissions: { trade: true } })],
    ['extra profile', (p: Payload) => Object.assign(p.profile, { yield: '0.05' })],
    [
      'old source as projection',
      (p: Payload) => Object.assign(p.profile, { contract: 'stock-profile/v2' }),
    ],
    [
      'unknown source contract',
      (p: Payload) => Object.assign(p.profile, { source_contract: 'stock-profile/v4' }),
    ],
    [
      'wrong source parser',
      (p: Payload) => Object.assign(p.profile, { parser_version: '600519-display-profile/v1' }),
    ],
    [
      'missing source contract',
      (p: Payload) => Reflect.deleteProperty(p.profile, 'source_contract'),
    ],
    [
      'legacy implemented assertion',
      (p: Payload) => Object.assign(p.profile.distributions.records[0], { status: 'implemented' }),
    ],
    [
      'implementation assertion',
      (p: Payload) =>
        Object.assign(p.profile.distributions.records[0], { implementation_status: 'verified' }),
    ],
    [
      'payment assertion',
      (p: Payload) => Object.assign(p.profile.distributions.records[0], { payment_status: 'paid' }),
    ],
    [
      'missing implementation status',
      (p: Payload) =>
        Reflect.deleteProperty(p.profile.distributions.records[0], 'implementation_status'),
    ],
    [
      'missing payment status',
      (p: Payload) => Reflect.deleteProperty(p.profile.distributions.records[0], 'payment_status'),
    ],
    ['wrong identity', (p: Payload) => Object.assign(p, { instrument_id: 'XSHE:600519' })],
    ['ETF profile', (p: Payload) => Object.assign(p.profile, { asset_type: 'etf' })],
    ['old wire version', (p: Payload) => Object.assign(p, { contract: 'stock-profile-read/v1' })],
    ['relabeled quality', (p: Payload) => Object.assign(p.quality, { reason: '资料实时就绪' })],
    ['short hash', (p: Payload) => Object.assign(p.profile, { snapshot_id: 'abcdef' })],
    [
      'unknown source',
      (p: Payload) => Object.assign(p.profile.quote.evidence, { source_id: 'etf-price/v1' }),
    ],
    [
      'credential URL',
      (p: Payload) =>
        Object.assign(p.profile.company.evidence, {
          evidence_url: 'https://query.sse.com.cn/?token=SECRET',
        }),
    ],
    [
      'duplicate current source',
      (p: Payload) => {
        p.latest_receipt.evidence[1] = p.latest_receipt.evidence[0];
      },
    ],
    [
      'missing current source',
      (p: Payload) => {
        p.latest_receipt.evidence.pop();
      },
    ],
    [
      'old current receipt',
      (p: Payload) => {
        p.latest_receipt.received_at = '2026-10-20T06:00:00Z';
      },
    ],
    [
      'out-of-order current sources',
      (p: Payload) => {
        p.latest_receipt.evidence.reverse();
      },
    ],
    [
      'older current evidence with a newer outer receipt',
      (p: Payload) => {
        p.latest_receipt.evidence[0].received_at = '2026-10-20T06:58:59.123456Z';
      },
    ],
    [
      'current evidence one microsecond before the first evidence',
      (p: Payload) => {
        p.latest_receipt.evidence[0].received_at = '2026-10-20T06:59:00.123455Z';
      },
    ],
    [
      'original evidence one microsecond after the batch receipt',
      (p: Payload) => {
        p.profile.quote.evidence.received_at = '2026-10-20T07:00:00.123457Z';
      },
    ],
    [
      'receipt one microsecond before the original batch',
      (p: Payload) => {
        p.latest_receipt.received_at = '2026-10-20T07:00:00.123455Z';
      },
    ],
    [
      'same-day quote substituted for the bounded prior-day query',
      (p: Payload) => {
        p.profile.quote.trade_date = '2026-10-20';
      },
    ],
    [
      'out-of-window quote',
      (p: Payload) => {
        p.profile.quote.trade_date = '2026-09-18';
      },
    ],
    [
      'later evidence',
      (p: Payload) => {
        p.profile.quote.evidence.received_at = '2026-10-20T09:00:00Z';
      },
    ],
    [
      'later current evidence',
      (p: Payload) => {
        p.latest_receipt.evidence[0].received_at = '2026-10-20T09:00:00Z';
      },
    ],
    [
      'naive date',
      (p: Payload) => {
        p.profile.received_at = '2026-10-20T07:00:00';
      },
    ],
    [
      'impossible date',
      (p: Payload) => {
        p.profile.shares.as_of = '2026-02-30';
      },
    ],
    [
      'future shares',
      (p: Payload) => {
        p.profile.shares.as_of = '2026-10-21';
      },
    ],
    ['numeric money', (p: Payload) => Object.assign(p.profile.quote.close, { value: 1324.97 })],
    [
      'NaN money',
      (p: Payload) => {
        p.profile.quote.close.value = 'NaN';
      },
    ],
    [
      'exponent money',
      (p: Payload) => {
        p.profile.quote.close.value = '1.3e3';
      },
    ],
    [
      'negative close',
      (p: Payload) => {
        p.profile.quote.close.value = '-1';
      },
    ],
    [
      'missing reason',
      (p: Payload) => {
        p.profile.quote.close.value = null;
      },
    ],
    [
      'value and reason',
      (p: Payload) => {
        p.profile.quote.close.unknown_reason = 'not_reported';
      },
    ],
    [
      'unreviewed price basis',
      (p: Payload) => Object.assign(p.profile.quote, { price_basis: 'adjusted' }),
    ],
    [
      'fund price unit',
      (p: Payload) => Object.assign(p.profile.quote, { price_unit: 'yuan_per_unit' }),
    ],
    ['lot volume unit', (p: Payload) => Object.assign(p.profile.quote, { volume_unit: 'lots' })],
    [
      'fractional volume',
      (p: Payload) => {
        p.profile.quote.volume.value = '12.5';
      },
    ],
    [
      'invalid turnover',
      (p: Payload) => {
        p.profile.quote.turnover.value = '100.001';
      },
    ],
    [
      'exact shares fiction',
      (p: Payload) => Object.assign(p.profile.shares, { exact_total_shares: '1250081600' }),
    ],
    [
      'market cap fiction',
      (p: Payload) => Object.assign(p.profile.shares, { market_cap_cny: '1000000' }),
    ],
    [
      'unreported shares precision',
      (p: Payload) => {
        p.profile.shares.reported_total.value = '125008.161';
      },
    ],
    [
      'Q3 silently substituted',
      (p: Payload) => Object.assign(p.profile.financials, { queried_quarter: 3 }),
    ],
    [
      'Q3 period silently substituted',
      (p: Payload) => Object.assign(p.profile.financials, { period_end: '2026-09-30' }),
    ],
    [
      'total revenue substituted',
      (p: Payload) => Object.assign(p.profile.financials, { revenue_basis: 'total_revenue' }),
    ],
    [
      'published before period',
      (p: Payload) => {
        p.profile.financials.published_on = '2026-06-29';
      },
    ],
    [
      'industry system conflated',
      (p: Payload) =>
        Object.assign(p.profile.industry, { classification: '中国上市公司协会行业分类' }),
    ],
    [
      'incomplete known industry',
      (p: Payload) => {
        p.profile.industry.updated_on = null;
      },
    ],
    [
      'missing page row',
      (p: Payload) => {
        p.profile.distributions.records.pop();
      },
    ],
    [
      'ascending dividend',
      (p: Payload) => {
        p.profile.distributions.records.reverse();
      },
    ],
    [
      'announced dividend',
      (p: Payload) => Object.assign(p.profile.distributions.records[0], { status: 'planned' }),
    ],
    [
      'payment date invented',
      (p: Payload) =>
        Object.assign(p.profile.distributions.records[0], { payment_date: '2026-06-26' }),
    ],
    [
      'tax certainty invented',
      (p: Payload) =>
        Object.assign(p.profile.distributions.records[0].net_cash_per_share, {
          value: '25',
          unknown_reason: null,
        }),
    ],
    [
      'TTM coverage invented',
      (p: Payload) => Object.assign(p.profile.distributions, { coverage: 'complete' }),
    ],
    [
      'TTM yield invented',
      (p: Payload) =>
        Object.assign(p.profile.distributions.ttm_yield, { value: '0.04', unknown_reason: null }),
    ],
  ])('rejects %s rather than rendering a trusted-looking partial response', (_name, mutate) => {
    const payload = stockProfileFixture();
    mutate(payload);
    expect(() => parseStockProfile(payload, STOCK_PROFILE_ID)).toThrow('INVALID_RESPONSE');
  });
  it('accepts source unknowns, negative PE/profit and genuine zero without replacement values', () => {
    const payload = stockProfileFixture();
    payload.profile.quote.pe_ttm.value = '-1.25';
    payload.profile.financials.net_profit.value = '-123.45';
    payload.profile.quote.volume.value = '0';
    payload.profile.quote.turnover.value = '0';
    payload.profile.shares.reported_total = { value: null, unknown_reason: 'not_reported' };
    expect(parseStockProfile(payload, STOCK_PROFILE_ID)).toEqual(payload);
    Object.assign(payload.profile.quote, {
      trade_date: null,
      ...Object.fromEntries(
        ['close', 'pe_ttm', 'pb_mrq', 'volume', 'turnover'].map((key) => [
          key,
          { value: null, unknown_reason: 'no_rows' },
        ]),
      ),
    });
    Object.assign(payload.profile.financials, {
      period_end: null,
      published_on: null,
      revenue: { value: null, unknown_reason: 'no_rows' },
      net_profit: { value: null, unknown_reason: 'no_rows' },
      eps_ttm: { value: null, unknown_reason: 'no_rows' },
      roe_average: { value: null, unknown_reason: 'no_rows' },
    });
    Object.assign(payload.profile.industry, {
      name: null,
      code: null,
      updated_on: null,
      unknown_reason: 'no_rows',
    });
    expect(parseStockProfile(payload, STOCK_PROFILE_ID)).toEqual(payload);
  });
  it('rejects other options without source IO and honors an already aborted request', async () => {
    const fetch = vi.fn();
    vi.stubGlobal('fetch', fetch);
    for (const id of ['XSHG:510300', 'XSHE:600519', 'TEST:600519', 'XSHG:600519?token=SECRET'])
      await expect(getStockProfile(id)).rejects.toMatchObject({ code: 'INVALID_OPTIONS' });
    const controller = new AbortController();
    controller.abort();
    await expect(getStockProfile(STOCK_PROFILE_ID, controller.signal)).rejects.toMatchObject({
      name: 'AbortError',
    });
    expect(fetch).not.toHaveBeenCalled();
  });
  it.each([403, 404, 503])('does not expose a raw %s response body', async (status) => {
    const response = jsonResponse({ detail: 'password=SECRET' }, status);
    const json = vi.spyOn(response, 'json');
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(response));
    await expect(getStockProfile(STOCK_PROFILE_ID)).rejects.toMatchObject({
      code: 'UNAVAILABLE',
      status,
    });
    expect(json).not.toHaveBeenCalled();
  });
  it('classifies malformed JSON and transport failures without raw details', async () => {
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(new Response('<html>token=SECRET</html>')));
    await expect(getStockProfile(STOCK_PROFILE_ID)).rejects.toMatchObject({
      code: 'INVALID_RESPONSE',
    });
    vi.stubGlobal('fetch', vi.fn().mockRejectedValue(new Error('password=SECRET')));
    await expect(getStockProfile(STOCK_PROFILE_ID)).rejects.toMatchObject({
      code: 'UNAVAILABLE',
      status: 0,
    });
  });
});
