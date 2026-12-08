import { afterEach, describe, expect, it, vi } from 'vitest';
import { cashYieldFixture } from './fund-cash-yield.test-support';
import {
  cashYieldPercent,
  fundCashTicks,
  getFundCashYield,
  parseFundCashYield,
} from './fund-cash-yield-api';

afterEach(() => {
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
  vi.useRealTimers();
});
describe('closed same-anchor fund cash yield HTTP contract', () => {
  it('keeps original seven-digit receipts, large ordinal, exact math and independent ranges', () => {
    const { overview, response } = cashYieldFixture();
    expect(parseFundCashYield(response, overview)).toBe(response);
    expect(response.source!.completed_at).toBe('2026-10-23T05:59:55.0000123Z');
    expect(response.source!.ordinal).toBe('9223372036854775807');
    expect(response.result!.coverage_start).not.toBe(response.result!.window_start_exclusive);
    expect(cashYieldPercent(response.result!)).toBe('2.46%');
    expect(
      fundCashTicks('2026-10-23T06:00:00.1234568+00:00')! -
        fundCashTicks('2026-10-23T06:00:00.1234567Z')!,
    ).toBe(1n);
  });
  it('admits honest unknown without substituting mathematical zero', () => {
    const { overview, response } = cashYieldFixture();
    const unknown = {
      ...response,
      status: 'unknown',
      reason_code: 'SOURCE_NOT_COLLECTED',
      source: null,
      result: null,
    };
    expect(parseFundCashYield(unknown, overview)).toEqual(unknown);
    for (const reason of [
      'PRICE_OUTSIDE_REVIEWED_PERIOD',
      'SOURCE_COVERAGE_BEHIND_PRICE',
      'SOURCE_POLICY_UNVERIFIED',
    ])
      expect(
        parseFundCashYield({ ...unknown, source: response.source, reason_code: reason }, overview)
          .status,
      ).toBe('unknown');
  });
  it.each<[string, (v: ReturnType<typeof cashYieldFixture>['response']) => void]>([
    [
      'extra top',
      (v: ReturnType<typeof cashYieldFixture>['response']) =>
        Object.assign(v, { permission: true }),
    ],
    [
      'changed context binding',
      (v) => {
        v.view_context.quote_cutoff = '2026-10-22T10:01:00Z';
      },
    ],
    [
      'changed quote',
      (v) => {
        v.price.close = '5.01';
      },
    ],
    [
      'changed price id',
      (v) => {
        v.price.bar_id = '0'.repeat(64);
      },
    ],
    [
      'wrong unit',
      (v) => {
        Object.assign(v.price, { unit: 'share' });
      },
    ],
    [
      'paid',
      (v) => {
        Object.assign(v, { payment_status: 'paid' });
      },
    ],
    [
      'expired ordering',
      (v) => {
        v.expires_at = v.checked_at;
      },
    ],
    [
      'overlong TTL',
      (v) => {
        v.expires_at = '2026-10-23T06:01:00.000001Z';
      },
    ],
    [
      'seventh checked digit',
      (v) => {
        v.checked_at = '2026-10-23T06:00:00.0000001Z';
      },
    ],
    [
      'source extra',
      (v) => {
        Object.assign(v.source!, { economic_complete: true });
      },
    ],
    [
      'ordinal overflow',
      (v) => {
        v.source!.ordinal = '9223372036854775808';
      },
    ],
    [
      'ordinal numeric',
      (v) => {
        Object.assign(v.source!, { ordinal: 1 });
      },
    ],
    [
      'source backwards 100ns',
      (v) => {
        v.source!.completed_at = '2026-10-23T05:59:50.0000010Z';
      },
    ],
    [
      'late original registration',
      (v) => {
        v.source!.recorded_at = '2026-10-23T06:05:00Z';
      },
    ],
    [
      'report outside receipt',
      (v) => {
        v.source!.reports[0].received_at = '2026-10-23T05:59:55.0000124Z';
      },
    ],
    [
      'report receipt order',
      (v) => {
        v.source!.reports[1].received_at = '2026-10-23T05:59:51.0000010Z';
      },
    ],
    [
      'unreviewed report URL',
      (v) => {
        v.source!.reports[0].document_url = 'https://evil.example/report.pdf';
      },
    ],
    [
      'changed listing range',
      (v) => {
        v.source!.ranges[1].end = '2026-10-21';
      },
    ],
    [
      'source-less ready',
      (v) => {
        v.source = null;
      },
    ],
    [
      'invented policy',
      (v) => {
        Object.assign(v.result!, { policy_id: 'complete' });
      },
    ],
    [
      'changed window',
      (v) => {
        v.result!.window_start_exclusive = '2025-10-01';
      },
    ],
    [
      'forged knowledge cutoff',
      (v) => {
        v.result!.knowledge_cutoff = '2026-10-22T10:00:00.000001Z';
      },
    ],
    [
      'forged knowledge rule',
      (v) => {
        Object.assign(v.result!, { knowledge_rule: 'now' });
      },
    ],
    [
      'cash sum mismatch',
      (v) => {
        v.result!.cash_per_unit.numerator = '124';
      },
    ],
    [
      'ratio mismatch',
      (v) => {
        v.result!.yield_ratio.denominator = '5001';
      },
    ],
    [
      'non-reduced ratio',
      (v) => {
        v.result!.yield_ratio = { numerator: '246', denominator: '10000' };
      },
    ],
    [
      'rounded wrong',
      (v) => {
        v.result!.yield_percent = '2.460001';
      },
    ],
    [
      'event omitted',
      (v) => {
        v.result!.events.pop();
      },
    ],
    [
      'outside event included',
      (v) => {
        v.result!.events[0].included = true;
      },
    ],
    [
      'unknown extra event term',
      (v) => {
        Object.assign(v.result!.events[0], { paid: true });
      },
    ],
    [
      'duplicate id',
      (v) => {
        v.result!.events[1].id = v.result!.events[0].id;
      },
    ],
  ])('rejects %s', (_label, edit) => {
    const { overview, response } = cashYieldFixture();
    edit(response);
    expect(() => parseFundCashYield(response, overview)).toThrow('INVALID_RESPONSE');
  });
  it('rejects unknown/ready contradictory source and result combinations', () => {
    const { overview, response } = cashYieldFixture();
    expect(() =>
      parseFundCashYield(
        { ...response, status: 'unknown', reason_code: 'SOURCE_NOT_COLLECTED' },
        overview,
      ),
    ).toThrow();
    expect(() =>
      parseFundCashYield(
        { ...response, status: 'unknown', result: null, reason_code: 'SOURCE_NOT_COLLECTED' },
        overview,
      ),
    ).toThrow();
    expect(() =>
      parseFundCashYield(
        {
          ...response,
          status: 'unknown',
          result: null,
          source: null,
          reason_code: 'SOURCE_POLICY_UNVERIFIED',
        },
        overview,
      ),
    ).toThrow();
  });
  it('requires the actual real identity to be verified', () => {
    const { overview, response } = cashYieldFixture();
    overview.instrument.verification_status = 'unverified';
    expect(() => parseFundCashYield(response, overview)).toThrow('INVALID_OPTIONS');
  });
  it('does exact half-up rounding and never turns a small positive rate into zero', () => {
    const { overview, response } = cashYieldFixture();
    response.price.close = overview.quote.close = '2000';
    response.result!.yield_ratio = { numerator: '123', denominator: '2000000' };
    response.result!.yield_percent = '0.006150';
    expect(cashYieldPercent(parseFundCashYield(response, overview).result!)).toBe('<0.01%');
    response.price.close = overview.quote.close = '64';
    response.result!.yield_ratio = { numerator: '123', denominator: '64000' };
    response.result!.yield_percent = '0.192188';
    expect(parseFundCashYield(response, overview).result!.yield_percent).toBe('0.192188');
    response.result!.yield_percent = '0.192187';
    expect(() => parseFundCashYield(response, overview)).toThrow();
  });
  it('caps knowledge at the original price-day end after a normal next-day collection', () => {
    const { overview, response } = cashYieldFixture();
    overview.view_context.quote_cutoff =
      response.view_context.quote_cutoff =
      response.price.cutoff =
        '2026-10-23T02:00:00Z';
    response.result!.knowledge_cutoff = '2026-10-22T15:59:59.999999Z';
    expect(parseFundCashYield(response, overview).price.cutoff).toBe('2026-10-23T02:00:00Z');
    response.result!.knowledge_cutoff = response.price.cutoff;
    expect(() => parseFundCashYield(response, overview)).toThrow();
  });
  it('preserves original context and price UTC spellings but binds their exact instant', () => {
    const { overview, response } = cashYieldFixture();
    overview.view_context.quote_cutoff = response.view_context.quote_cutoff =
      '2026-10-22T10:00:00+00:00';
    expect(parseFundCashYield(response, overview).price.cutoff).toBe('2026-10-22T10:00:00Z');
    expect(response.view_context.quote_cutoff).toBe('2026-10-22T10:00:00+00:00');
    response.price.cutoff = '2026-10-22T10:00:00.000001Z';
    expect(() => parseFundCashYield(response, overview)).toThrow();
  });
  it('requests only its exact context with no-store and accounts for body latency/old server clocks', async () => {
    const { overview, response } = cashYieldFixture();
    vi.spyOn(Date, 'now').mockReturnValue(Date.parse(response.checked_at) + 10_000);
    vi.spyOn(performance, 'now').mockReturnValue(100);
    const fetcher = vi.fn().mockImplementation(async () => new Response(JSON.stringify(response)));
    vi.stubGlobal('fetch', fetcher);
    const reading = await getFundCashYield(overview);
    expect(reading.expiresAtMonotonic).toBe(50_100);
    const [url, options] = fetcher.mock.calls[0];
    const parsed = new URL(url, 'http://localhost');
    expect([...parsed.searchParams.entries()]).toEqual([
      ['view_context', overview.view_context.id],
    ]);
    expect(options).toMatchObject({ method: 'GET', cache: 'no-store' });
    vi.spyOn(Date, 'now').mockReturnValue(Date.parse(response.expires_at) + 1);
    expect((await getFundCashYield(overview)).expiresAtMonotonic).toBe(100);
  });
  it('rejects fixture mode before fetch, future checked times and aborted late responses', async () => {
    const { overview, response } = cashYieldFixture();
    const fetcher = vi.fn().mockResolvedValue(new Response(JSON.stringify(response)));
    vi.stubGlobal('fetch', fetcher);
    await expect(getFundCashYield({ ...overview, data_mode: 'fixture' })).rejects.toMatchObject({
      code: 'INVALID_OPTIONS',
    });
    expect(fetcher).not.toHaveBeenCalled();
    vi.spyOn(Date, 'now').mockReturnValue(Date.parse(response.checked_at) - 1);
    await expect(getFundCashYield(overview)).rejects.toMatchObject({ code: 'INVALID_RESPONSE' });
    const controller = new AbortController();
    controller.abort();
    await expect(getFundCashYield(overview, controller.signal)).rejects.toMatchObject({
      name: 'AbortError',
    });
  });
  it('keeps failure bodies out of user-facing errors', async () => {
    const { overview } = cashYieldFixture();
    vi.stubGlobal(
      'fetch',
      vi.fn().mockResolvedValue(new Response('PRIVATE TRACE', { status: 503 })),
    );
    await expect(getFundCashYield(overview)).rejects.toMatchObject({
      code: 'UNAVAILABLE',
      status: 503,
      message: 'UNAVAILABLE',
    });
  });
});
