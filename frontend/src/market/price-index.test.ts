import { describe, expect, it } from 'vitest';
import type { Bar } from './fixtures';
import { buildPriceIndex, type PriceScale } from './price-index';

const bars = (prices: readonly number[]): Bar[] =>
  prices.map((close, index) => ({ date: `2026-10-${String(index + 1).padStart(2, '0')}`, close }));

describe('price index drawing projection', () => {
  it('exports the two display scale literals without a data or permission mode', () => {
    const scales: PriceScale[] = ['price', 'index'];
    expect(scales).toEqual(['price', 'index']);
  });

  it('uses the first parent-range close as a shared base, without rounding coordinates', () => {
    expect(buildPriceIndex(bars([80, 100, 60, 80]))).toEqual({
      status: 'ready',
      basis: { date: '2026-10-01', close: 80 },
      prices: [100, 125, 75, 100],
    });
    const result = buildPriceIndex(bars([3, 1]));
    expect(result.status).toBe('ready');
    if (result.status === 'ready') expect(result.prices[1]).toBe(100 / 3);
  });

  it('does not rebase a later slice of a completed projection', () => {
    const source = bars([20, 22, 24, 26]);
    const result = buildPriceIndex(source);
    expect(result.status).toBe('ready');
    if (result.status !== 'ready') return;
    expect(result.prices.slice(2)).toEqual([120, 130]);
    expect(result.basis).toEqual({ date: source[0].date, close: 20 });
    expect(buildPriceIndex(source.slice(2))).toEqual({
      status: 'ready',
      basis: { date: source[2].date, close: 24 },
      prices: [100, (26 * 100) / 24],
    });
  });

  it('retains a single date and price as the explicit 100 basis', () => {
    expect(buildPriceIndex([{ date: '2026-10-20', close: 1307 }])).toEqual({
      status: 'ready',
      basis: { date: '2026-10-20', close: 1307 },
      prices: [100],
    });
  });

  it('keeps empty input distinct from an unusable index', () => {
    expect(buildPriceIndex([])).toEqual({ status: 'empty' });
    expect(buildPriceIndex([], { ma5: [], ma20: [] })).toEqual({ status: 'empty' });
    expect(buildPriceIndex([], { ma5: [null], ma20: [] })).toEqual({
      status: 'unavailable',
    });
  });

  it('projects supplied prewarmed averages with the price basis and preserves nulls', () => {
    expect(
      buildPriceIndex(bars([50, 60, 40]), {
        ma5: [45, 50, 55],
        ma20: [null, 25, null],
      }),
    ).toEqual({
      status: 'ready',
      basis: { date: '2026-10-01', close: 50 },
      prices: [100, 120, 80],
      averages: { ma5: [90, 100, 110], ma20: [null, 50, null] },
    });
  });

  it('does not calculate missing averages or turn nulls into zero or 100', () => {
    const without = buildPriceIndex(bars([10, 20]));
    expect(without).not.toHaveProperty('averages');
    const result = buildPriceIndex(bars([10, 20]), {
      ma5: [null, null],
      ma20: [null, null],
    });
    expect(result.status).toBe('ready');
    if (result.status === 'ready')
      expect(result.averages).toEqual({ ma5: [null, null], ma20: [null, null] });
  });

  it('scales finite zero and negative average coordinates without inventing admission rules', () => {
    const result = buildPriceIndex(bars([40, 50, 60]), {
      ma5: [0, -20, 20],
      ma20: [-40, 0, null],
    });
    expect(result.status).toBe('ready');
    if (result.status === 'ready')
      expect(result.averages).toEqual({ ma5: [0, -50, 50], ma20: [-100, 0, null] });
  });

  it.each([0, -0, -1, NaN, Infinity, -Infinity])(
    'rejects invalid first price %s without finding a later replacement',
    (value) => {
      expect(buildPriceIndex(bars([value, 100]))).toEqual({ status: 'unavailable' });
    },
  );

  it.each([0, -0, -1, NaN, Infinity, -Infinity])('rejects invalid later price %s', (value) => {
    expect(buildPriceIndex(bars([100, value, 110]))).toEqual({ status: 'unavailable' });
  });

  it.each([NaN, Infinity, -Infinity])('does not disguise average %s as a null sample', (value) => {
    for (const key of ['ma5', 'ma20'] as const) {
      const averages = { ma5: [null, 10], ma20: [null, 10] };
      averages[key][1] = value;
      expect(buildPriceIndex(bars([10, 20]), averages)).toEqual({ status: 'unavailable' });
    }
  });

  it.each([
    { ma5: [null], ma20: [null, null] },
    { ma5: [null, null], ma20: [null] },
    { ma5: [null, null, null], ma20: [null, null] },
    { ma5: [null, null], ma20: [null, null, null] },
  ])('rejects misaligned supplied full-range averages: %j', (averages) => {
    expect(buildPriceIndex(bars([10, 20]), averages)).toEqual({ status: 'unavailable' });
  });

  it.each([Number.MIN_VALUE, Number.MAX_VALUE, 1e-300, 1e300])(
    'keeps equal extreme value %s exactly at 100',
    (value) => {
      expect(buildPriceIndex(bars([value, value]))).toMatchObject({
        status: 'ready',
        prices: [100, 100],
      });
    },
  );

  it('avoids false overflow from multiplying a large coordinate first', () => {
    const result = buildPriceIndex(bars([Number.MAX_VALUE, Number.MAX_VALUE / 2]));
    expect(result.status).toBe('ready');
    if (result.status === 'ready') expect(result.prices).toEqual([100, 50]);
  });

  it('avoids false underflow from dividing a tiny coordinate first', () => {
    const result = buildPriceIndex(bars([100, Number.MIN_VALUE]));
    expect(result.status).toBe('ready');
    if (result.status === 'ready') {
      expect(result.prices).toEqual([100, Number.MIN_VALUE]);
      expect(result.prices[1]).not.toBe(0);
    }
  });

  it.each([
    [1, Number.MAX_VALUE],
    [Number.MAX_VALUE, Number.MIN_VALUE],
    [Number.MIN_VALUE, 1],
  ])(
    'rejects unrepresentable prices with base %s and later value %s without clipping or zero',
    (base, value) => {
      expect(buildPriceIndex(bars([base, value]))).toEqual({ status: 'unavailable' });
    },
  );

  it.each([
    [1, Number.MAX_VALUE],
    [1, -Number.MAX_VALUE],
    [Number.MAX_VALUE, Number.MIN_VALUE],
    [Number.MAX_VALUE, -Number.MIN_VALUE],
  ])('rejects an unrepresentable MA coordinate with base %s and value %s', (base, value) => {
    for (const key of ['ma5', 'ma20'] as const) {
      const averages = { ma5: [null, null] as (number | null)[], ma20: [null, null] };
      averages[key][1] = value;
      expect(buildPriceIndex(bars([base, base]), averages)).toEqual({ status: 'unavailable' });
    }
  });

  it('accepts representable extreme MA values using that same price basis', () => {
    const result = buildPriceIndex(bars([100, 100]), {
      ma5: [Number.MIN_VALUE, -Number.MIN_VALUE],
      ma20: [Number.MAX_VALUE / 100, 0],
    });
    expect(result.status).toBe('ready');
    if (result.status === 'ready') {
      expect(result.averages?.ma5).toEqual([Number.MIN_VALUE, -Number.MIN_VALUE]);
      expect(result.averages?.ma20[0]).toBeGreaterThan(0);
      expect(Number.isFinite(result.averages?.ma20[0])).toBe(true);
    }
  });

  it('does not coerce runtime number-like prices or average samples', () => {
    for (const value of ['10', null, undefined, true, false, {}, []]) {
      expect(buildPriceIndex(bars([10, value as number]))).toEqual({ status: 'unavailable' });
      if (value !== null)
        expect(buildPriceIndex(bars([10]), { ma5: [value as number], ma20: [null] })).toEqual({
          status: 'unavailable',
        });
    }
  });

  it('rejects sparse samples and malformed runtime arrays rather than returning partial success', () => {
    expect(buildPriceIndex(new Array<Bar>(1))).toEqual({ status: 'unavailable' });
    expect(buildPriceIndex(bars([10]), { ma5: new Array<number>(1), ma20: [null] })).toEqual({
      status: 'unavailable',
    });
    for (const value of [null, undefined, {}, 'bars'])
      expect(buildPriceIndex(value as unknown as Bar[])).toEqual({ status: 'unavailable' });
    for (const value of [null, {}, { ma5: null, ma20: [] }, { ma5: [], ma20: 'MA' }])
      expect(buildPriceIndex(bars([10]), value as never)).toEqual({ status: 'unavailable' });
  });

  it('leaves frozen original prices, dates and averages untouched and returns detached arrays', () => {
    const source = Object.freeze(bars([40, 50, 60]).map((bar) => Object.freeze(bar)));
    const averages = Object.freeze({
      ma5: Object.freeze([null, 40, 50]),
      ma20: Object.freeze([30, null, 40]),
    });
    const before = JSON.stringify({ source, averages });
    const result = buildPriceIndex(source, averages);
    expect(result.status).toBe('ready');
    if (result.status !== 'ready') return;
    expect(result.prices).toEqual([100, 125, 150]);
    expect(result.averages).toEqual({ ma5: [null, 100, 125], ma20: [75, null, 100] });
    result.basis.close = 1;
    result.prices[0] = 1;
    result.averages!.ma5[0] = 1;
    expect(JSON.stringify({ source, averages })).toBe(before);
    expect(buildPriceIndex(source, averages)).toMatchObject({
      status: 'ready',
      basis: { date: '2026-10-01', close: 40 },
      prices: [100, 125, 150],
    });
  });
});
