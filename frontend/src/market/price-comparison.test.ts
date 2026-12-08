import { describe, expect, it } from 'vitest';
import type { Bar } from './fixtures';
import { buildPriceComparison } from './price-comparison';

const bars = (...values: [string, number][]): Bar[] =>
  values.map(([date, close]) => ({ date, close }));
const sample = () => bars(['2026-10-01', 20], ['2026-10-02', 30]);
const days = (count: number, offset = 0): Bar[] =>
  Array.from({ length: count }, (_, index) => ({
    date: new Date(Date.UTC(2000, 0, index + offset + 1)).toISOString().slice(0, 10),
    close: index + 1,
  }));

describe('same-date price comparison projection', () => {
  it('fixes both bases to the first common date, not either original first row', () => {
    const left = bars(['2026-09-30', 1000], ['2026-10-01', 20], ['2026-10-02', 30]);
    const right = bars(['2026-10-01', 80], ['2026-10-02', 40], ['2026-10-03', 1000]);
    expect(buildPriceComparison(left, right)).toEqual({
      status: 'ready',
      basis: { date: '2026-10-01', left: 20, right: 80 },
      dates: ['2026-10-01', '2026-10-02'],
      left: [100, 150],
      right: [100, 50],
      commonCount: 2,
      missingLeft: 0,
      missingRight: 0,
    });
  });

  it('uses the actual date union inside common endpoints and retains one-sided nulls', () => {
    const left = bars(['2026-10-01', 20], ['2026-10-02', 30], ['2026-10-05', 40]);
    const right = bars(['2026-10-01', 80], ['2026-10-04', 40], ['2026-10-05', 120]);
    expect(buildPriceComparison(left, right)).toEqual({
      status: 'ready',
      basis: { date: '2026-10-01', left: 20, right: 80 },
      dates: ['2026-10-01', '2026-10-02', '2026-10-04', '2026-10-05'],
      left: [100, 150, null, 200],
      right: [100, null, 50, 150],
      commonCount: 2,
      missingLeft: 1,
      missingRight: 1,
    });
  });

  it('counts every common row and does not insert dates absent from both sides', () => {
    const source = bars(['2024-02-29', 3], ['2024-03-02', 1], ['2024-03-06', 6]);
    const result = buildPriceComparison(source, source);
    expect(result).toEqual({
      status: 'ready',
      basis: { date: '2024-02-29', left: 3, right: 3 },
      dates: ['2024-02-29', '2024-03-02', '2024-03-06'],
      left: [100, 100 / 3, 200],
      right: [100, 100 / 3, 200],
      commonCount: 3,
      missingLeft: 0,
      missingRight: 0,
    });
  });

  it('keeps the original common basis when a consumer slices the drawing arrays', () => {
    const result = buildPriceComparison(sample(), bars(['2026-10-01', 80], ['2026-10-02', 40]));
    expect(result.status).toBe('ready');
    if (result.status !== 'ready') return;
    expect(result.left.slice(1)).toEqual([150]);
    expect(result.right.slice(1)).toEqual([50]);
    expect(result.basis).toEqual({ date: '2026-10-01', left: 20, right: 80 });
  });

  it.each([
    [[], []],
    [[], sample()],
    [sample(), []],
    [sample(), bars(['2026-11-01', 2], ['2026-11-02', 3])],
    [sample(), bars(['2026-10-02', 2], ['2026-11-02', 3])],
    [bars(['2026-10-01', 2]), bars(['2026-10-01', 3])],
    [bars(['2026-10-01', 2], ['2026-10-03', 3]), bars(['2026-10-02', 4])],
  ])('requires two actual common dates, not merely overlapping spans: %j / %j', (left, right) => {
    expect(buildPriceComparison(left, right)).toEqual({ status: 'insufficient' });
  });

  it.each([
    '',
    '2026-1-01',
    '2026-10-1',
    '2026-10-01T00:00:00Z',
    ' 2026-10-01',
    '2026-10-01 ',
    '0000-01-01',
    '2026-00-01',
    '2026-13-01',
    '2026-01-00',
    '2026-01-32',
    '2026-02-29',
    '1900-02-29',
    '2026-04-31',
  ])('rejects noncanonical or impossible date %j on either side', (date) => {
    const bad = bars([date, 20], ['2026-10-02', 30]);
    expect(buildPriceComparison(bad, sample())).toEqual({ status: 'unavailable' });
    expect(buildPriceComparison(sample(), bad)).toEqual({ status: 'unavailable' });
  });

  it.each([null, undefined, 20261001, true, {}, []].map((date) => ({ date })))(
    'does not coerce a runtime date %j',
    ({ date }) => {
      const bad = bars([date as string, 20], ['2026-10-02', 30]);
      expect(buildPriceComparison(bad, sample())).toEqual({ status: 'unavailable' });
      expect(buildPriceComparison(sample(), bad)).toEqual({ status: 'unavailable' });
    },
  );

  it.each(
    [
      bars(['2026-10-02', 20], ['2026-10-01', 30]),
      bars(['2026-10-01', 20], ['2026-10-01', 30]),
    ].map((bad) => ({ bad })),
  )('rejects unordered or duplicate dates on either side without sorting', ({ bad }) => {
    expect(buildPriceComparison(bad, sample())).toEqual({ status: 'unavailable' });
    expect(buildPriceComparison(sample(), bad)).toEqual({ status: 'unavailable' });
  });

  it.each(
    [0, -0, -1, NaN, Infinity, -Infinity, '20', null, undefined, true, {}, []].map((close) => ({
      close,
    })),
  )('rejects nonpositive, nonfinite or coerced close %j anywhere in either source', ({ close }) => {
    for (const index of [0, 1]) {
      const bad = sample();
      bad[index].close = close as number;
      expect(buildPriceComparison(bad, sample())).toEqual({ status: 'unavailable' });
      expect(buildPriceComparison(sample(), bad)).toEqual({ status: 'unavailable' });
    }
  });

  it('validates rows outside the common endpoints and before an insufficient outcome', () => {
    const bad = bars(
      ['2026-09-30', 0],
      ...sample().map(({ date, close }) => [date, close] as [string, number]),
    );
    expect(buildPriceComparison(bad, sample())).toEqual({ status: 'unavailable' });
    expect(buildPriceComparison([], bad)).toEqual({ status: 'unavailable' });
    expect(buildPriceComparison(bad, [])).toEqual({ status: 'unavailable' });
  });

  it.each(
    [null, undefined, {}, 'bars', new Array<Bar>(2), [null], [undefined]].map((value) => ({
      value,
    })),
  )('rejects malformed or sparse runtime arrays: %j', ({ value }) => {
    expect(buildPriceComparison(value as readonly Bar[], sample())).toEqual({
      status: 'unavailable',
    });
    expect(buildPriceComparison(sample(), value as readonly Bar[])).toEqual({
      status: 'unavailable',
    });
  });

  it('admits exactly 5000 rows per side and rejects 5001 on either side', () => {
    const source = days(5000);
    const result = buildPriceComparison(source, source);
    expect(result.status).toBe('ready');
    if (result.status === 'ready') {
      expect(result.commonCount).toBe(5000);
      expect(result.dates).toHaveLength(5000);
      expect(result.left.at(-1)).toBe(500000);
    }
    expect(buildPriceComparison(days(5001), source)).toEqual({ status: 'unavailable' });
    expect(buildPriceComparison(source, days(5001))).toEqual({ status: 'unavailable' });
  });

  it('bounds each source separately without truncating a 9998-date union', () => {
    const source = days(9998);
    const inside = source.slice(1, -1);
    const left = [source[0], ...inside.filter((_, index) => index % 2 === 0), source.at(-1)!];
    const right = [source[0], ...inside.filter((_, index) => index % 2 === 1), source.at(-1)!];
    expect(left).toHaveLength(5000);
    expect(right).toHaveLength(5000);
    const result = buildPriceComparison(left, right);
    expect(result.status).toBe('ready');
    if (result.status !== 'ready') return;
    expect(result.dates).toEqual(source.map((bar) => bar.date));
    expect(result.commonCount).toBe(2);
    expect(result.missingLeft).toBe(4998);
    expect(result.missingRight).toBe(4998);
    expect(result.left.filter((value) => value === null)).toHaveLength(4998);
    expect(result.right.filter((value) => value === null)).toHaveLength(4998);
  });

  it.each([
    [1, Number.MAX_VALUE],
    [Number.MIN_VALUE, 1],
    [Number.MAX_VALUE, Number.MIN_VALUE],
  ])('rejects index overflow or nonzero underflow: %s / %s', (base, close) => {
    const bad = bars(['2026-10-01', base], ['2026-10-02', close]);
    expect(buildPriceComparison(bad, sample())).toEqual({ status: 'unavailable' });
    expect(buildPriceComparison(sample(), bad)).toEqual({ status: 'unavailable' });
  });

  it('rejects unrepresentable one-sided samples inside the comparison interval', () => {
    const right = bars(['2026-10-01', 1], ['2026-10-03', 1]);
    const left = bars(['2026-10-01', 1], ['2026-10-02', Number.MAX_VALUE], ['2026-10-03', 1]);
    expect(buildPriceComparison(left, right)).toEqual({ status: 'unavailable' });
    expect(buildPriceComparison(right, left)).toEqual({ status: 'unavailable' });
  });

  it.each([Number.MIN_VALUE, Number.MAX_VALUE])(
    'retains equal extreme positive closes %s at 100',
    (close) => {
      const source = bars(['2026-10-01', close], ['2026-10-02', close]);
      expect(buildPriceComparison(source, source)).toMatchObject({
        status: 'ready',
        left: [100, 100],
        right: [100, 100],
      });
    },
  );

  it('preserves representable tiny values and avoids intermediate multiplication overflow', () => {
    expect(
      buildPriceComparison(bars(['2026-10-01', 100], ['2026-10-02', Number.MIN_VALUE]), sample()),
    ).toMatchObject({
      status: 'ready',
      left: [100, Number.MIN_VALUE],
    });
    expect(
      buildPriceComparison(
        bars(['2026-10-01', Number.MAX_VALUE], ['2026-10-02', Number.MAX_VALUE / 2]),
        sample(),
      ),
    ).toMatchObject({
      status: 'ready',
      left: [100, 50],
    });
  });

  it('only projects the common interval, not extreme valid prices outside it', () => {
    const left = bars(
      ['2026-09-30', Number.MIN_VALUE],
      ['2026-10-01', 20],
      ['2026-10-02', 30],
      ['2026-10-03', Number.MAX_VALUE],
    );
    expect(buildPriceComparison(left, sample())).toMatchObject({
      status: 'ready',
      left: [100, 150],
    });
  });

  it('does not mutate frozen inputs and returns detached result arrays and basis', () => {
    const left = Object.freeze(sample().map((bar) => Object.freeze(bar)));
    const right = Object.freeze(
      bars(['2026-10-01', 80], ['2026-10-02', 40]).map((bar) => Object.freeze(bar)),
    );
    const before = JSON.stringify({ left, right });
    const result = buildPriceComparison(left, right);
    expect(result.status).toBe('ready');
    if (result.status !== 'ready') return;
    result.basis.left = 1;
    result.dates[0] = '2000-01-01';
    result.left[0] = null;
    result.right[0] = 1;
    expect(JSON.stringify({ left, right })).toBe(before);
    expect(buildPriceComparison(left, right)).toMatchObject({
      status: 'ready',
      basis: { date: '2026-10-01', left: 20, right: 80 },
      left: [100, 150],
      right: [100, 50],
    });
  });
});
