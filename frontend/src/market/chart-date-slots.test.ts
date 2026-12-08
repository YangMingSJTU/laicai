import { describe, expect, it } from 'vitest';
import type { Bar } from './fixtures';
import { fullWindow, type ChartWindow } from './chart-window';
import {
  alignChartSlotSeries,
  buildChartDateSlots,
  reconcileTailWindow,
  type ChartDateSlot,
} from './chart-date-slots';

const bars: readonly Bar[] = Object.freeze([
  Object.freeze({ date: '2026-10-19', close: 101 }),
  Object.freeze({ date: '2026-10-20', close: 102 }),
]);
const missing = Object.freeze(['2026-10-21', '2026-10-23']);
const expected = [
  { date: '2026-10-19', barIndex: 0 },
  { date: '2026-10-20', barIndex: 1 },
  { date: '2026-10-21', barIndex: null },
  { date: '2026-10-23', barIndex: null },
];

function withDates(dates: readonly string[]): ChartDateSlot[] {
  return buildChartDateSlots(dates.map((date) => ({ date, close: 100 })));
}

function testDates(count: number): string[] {
  const first = Date.parse('1980-01-01');
  return Array.from({ length: count }, (_, index) =>
    new Date(first + index * 86_400_000).toISOString().slice(0, 10),
  );
}

describe('provided chart date slots', () => {
  it('retains original row indexes and only the exact provided later dates', () => {
    expect(buildChartDateSlots(bars, missing)).toEqual(expected);
    expect(buildChartDateSlots(bars)).toEqual(expected.slice(0, 2));
    // No calendar, weekday or intermediate date is inferred.
    expect(buildChartDateSlots(bars, missing).map((slot) => slot.date)).not.toContain('2026-10-22');
  });

  it('does not change frozen source arrays or attach prices to missing slots', () => {
    const before = JSON.stringify([bars, missing]);
    const output = buildChartDateSlots(bars, missing);
    output[0].date = '2000-01-01';
    expect(JSON.stringify([bars, missing])).toBe(before);
    expect(buildChartDateSlots(bars, missing)).toEqual(expected);
    expect(output[2]).not.toHaveProperty('close');
  });

  it('has one empty result and cannot admit missing dates without an original last price', () => {
    expect(buildChartDateSlots([])).toEqual([]);
    expect(() => buildChartDateSlots([], missing)).toThrow(
      new RangeError('INVALID_CHART_DATE_SLOTS'),
    );
  });

  it.each(
    [
      ['2026-10-20'],
      ['2026-10-18'],
      ['2026-10-23', '2026-10-21'],
      ['2026-10-21', '2026-10-21'],
      ['2026-02-30'],
      ['2026-2-01'],
      ['0000-01-01'],
      ['2026-10-21T00:00:00Z'],
      [' 2026-10-21'],
    ].map((dates) => [dates]),
  )('rejects bad, unsorted, repeated or non-tail missing dates %j', (dates) => {
    expect(() => buildChartDateSlots(bars, dates)).toThrow(
      new RangeError('INVALID_CHART_DATE_SLOTS'),
    );
  });

  it('rejects reordered or duplicate source dates rather than silently sorting facts', () => {
    for (const input of [
      [bars[1], bars[0]],
      [bars[0], bars[0]],
    ]) {
      expect(() => buildChartDateSlots(input)).toThrow(new RangeError('INVALID_CHART_DATE_SLOTS'));
    }
  });

  it('accepts actual leap days/year boundaries without deciding whether dates are sessions', () => {
    const leap = [{ date: '2024-02-28', close: Number.MIN_VALUE }];
    expect(
      buildChartDateSlots(leap, ['2024-02-29', '2024-03-01']).map((slot) => slot.date),
    ).toEqual(['2024-02-28', '2024-02-29', '2024-03-01']);
    expect(buildChartDateSlots([{ date: '2026-12-31', close: 1 }], ['2027-01-01'])).toHaveLength(2);
    expect(buildChartDateSlots([{ date: '0001-01-01', close: 1 }], ['9999-12-31'])).toHaveLength(2);
    // This helper does not promote source-independent weekday assumptions.
    expect(buildChartDateSlots([{ date: '2026-10-23', close: 1 }], ['2026-10-24'])).toHaveLength(2);
  });

  it.each(['1900-02-29', '2023-02-29', '2026-04-31', '2026-13-01', '2026-00-01'])(
    'rejects non-calendar ISO source dates %s',
    (date) => {
      expect(() => buildChartDateSlots([{ date, close: 1 }])).toThrow(
        new RangeError('INVALID_CHART_DATE_SLOTS'),
      );
    },
  );

  it.each([NaN, Infinity, -Infinity, 0, -1, true, '100', null, undefined])(
    'rejects invalid original price %s rather than manufacturing a slot from it',
    (close) => {
      expect(() => buildChartDateSlots([{ date: '2026-10-19', close } as Bar])).toThrow(
        new RangeError('INVALID_CHART_DATE_SLOTS'),
      );
    },
  );

  it('rejects nonarray/sparse inputs and inherited pseudo-facts without coercion', () => {
    for (const invalid of [null, undefined, true, 'dates', {}, { length: 2 }, new Array(2)]) {
      expect(() => buildChartDateSlots(invalid as readonly Bar[], missing)).toThrow(
        new RangeError('INVALID_CHART_DATE_SLOTS'),
      );
      if (invalid !== undefined) {
        expect(() => buildChartDateSlots(bars, invalid as readonly string[])).toThrow(
          new RangeError('INVALID_CHART_DATE_SLOTS'),
        );
      }
    }
    expect(() => buildChartDateSlots([Object.create(bars[0])])).toThrow(
      new RangeError('INVALID_CHART_DATE_SLOTS'),
    );
  });

  it('admits both exact upper bounds and rejects either overflow before projecting', () => {
    const dates = testDates(15_001);
    const originals = dates.slice(0, 5_000).map((date) => ({ date, close: 10 }));
    const tail = dates.slice(5_000, 15_000);
    const slots = buildChartDateSlots(originals, tail);
    expect(slots).toHaveLength(15_000);
    expect(slots[4_999]).toEqual({ date: dates[4_999], barIndex: 4_999 });
    expect(slots[5_000]).toEqual({ date: dates[5_000], barIndex: null });
    expect(slots.at(-1)).toEqual({ date: dates[14_999], barIndex: null });
    const aligned = alignChartSlotSeries(
      Array.from({ length: 5_000 }, () => 10),
      slots,
    );
    expect(aligned.slice(0, 5_000)).toEqual(Array.from({ length: 5_000 }, () => 10));
    expect(aligned.slice(5_000)).toEqual(Array.from({ length: 10_000 }, () => null));
    expect(() => buildChartDateSlots([...originals, { date: dates[5_000], close: 10 }])).toThrow(
      new RangeError('INVALID_CHART_DATE_SLOTS'),
    );
    expect(() => buildChartDateSlots(originals, dates.slice(5_000))).toThrow(
      new RangeError('INVALID_CHART_DATE_SLOTS'),
    );
  });
});

describe('unaltered price and prewarmed MA alignment', () => {
  it('retains exact values and genuine original MA nulls, appending only absent slots', () => {
    const slots = buildChartDateSlots(bars, missing);
    expect(alignChartSlotSeries([101, 102], slots)).toEqual([101, 102, null, null]);
    expect(alignChartSlotSeries([null, -0.25], slots)).toEqual([null, -0.25, null, null]);
    expect(alignChartSlotSeries([0, Number.MIN_VALUE], slots)).toEqual([
      0,
      Number.MIN_VALUE,
      null,
      null,
    ]);
  });

  it.each([[], [1], [1, 2, 3]].map((values) => [values]))(
    'rejects insufficient or extra original values %j',
    (values) => {
      expect(() => alignChartSlotSeries(values, expected)).toThrow(
        new RangeError('INVALID_CHART_SLOT_SERIES'),
      );
    },
  );

  it('supports an empty original series without inventing a price', () => {
    expect(alignChartSlotSeries([], [])).toEqual([]);
  });

  it.each([NaN, Infinity, -Infinity, undefined, false, '1', {}, new Number(1)])(
    'rejects invalid non-null series values %s',
    (invalid) => {
      expect(() => alignChartSlotSeries([invalid, 2] as (number | null)[], expected)).toThrow(
        new RangeError('INVALID_CHART_SLOT_SERIES'),
      );
    },
  );

  it('retains negative zero, null and full numeric values without changing frozen inputs', () => {
    const values = Object.freeze([-0, null]);
    const frozenSlots = Object.freeze(expected.map((slot) => Object.freeze({ ...slot })));
    const output = alignChartSlotSeries(values, frozenSlots);
    expect(Object.is(output[0], -0)).toBe(true);
    expect(output).toEqual([-0, null, null, null]);
    output[1] = 123;
    expect(values).toEqual([-0, null]);
    expect(alignChartSlotSeries(values, frozenSlots)).not.toBe(output);
    for (const input of [null, {}, new Array(2)]) {
      expect(() => alignChartSlotSeries(input as (number | null)[], expected)).toThrow(
        new RangeError('INVALID_CHART_SLOT_SERIES'),
      );
    }
  });
});

describe('complete slot admission at every consumer', () => {
  it.each([
    { label: 'initial missing', value: [{ date: '2026-10-19', barIndex: null }] },
    { label: 'index gap', value: [{ ...expected[0], barIndex: 1 }] },
    { label: 'repeat index', value: [expected[0], { ...expected[1], barIndex: 0 }] },
    { label: 'negative index', value: [{ ...expected[0], barIndex: -1 }] },
    { label: 'fraction index', value: [{ ...expected[0], barIndex: 0.5 }] },
    { label: 'NaN index', value: [{ ...expected[0], barIndex: NaN }] },
    { label: 'coerced index', value: [{ ...expected[0], barIndex: '0' }] },
    {
      label: 'non-tail gap',
      value: [expected[0], { ...expected[1], barIndex: null }, { ...expected[2], barIndex: 1 }],
    },
    { label: 'reverse dates', value: [expected[1], expected[0]] },
    { label: 'same date', value: [expected[0], expected[0]] },
    { label: 'invalid date', value: [{ date: '2026-02-30', barIndex: 0 }] },
    { label: 'unknown metadata', value: [{ ...expected[0], close: 0 }] },
    { label: 'inherited row', value: [Object.create(expected[0])] },
    { label: 'sparse axis', value: new Array(1) },
    { label: 'oversized axis', value: new Array(15_001) },
    { label: 'nonarray axis', value: {} },
    { label: 'null axis', value: null },
  ])('rejects $label, rather than sorting or repairing it', ({ value }) => {
    const invalid = value as readonly ChartDateSlot[];
    expect(() => alignChartSlotSeries([101, 102], invalid)).toThrow(
      new RangeError('INVALID_CHART_DATE_SLOTS'),
    );
    expect(() => reconcileTailWindow(invalid, expected, fullWindow(2))).toThrow(
      new RangeError('INVALID_CHART_DATE_SLOTS'),
    );
    expect(() => reconcileTailWindow(expected, invalid, fullWindow(2))).toThrow(
      new RangeError('INVALID_CHART_DATE_SLOTS'),
    );
  });

  it('enforces independent original and missing limits in caller-supplied slots', () => {
    const dates = testDates(10_002);
    const tooManyBars = dates.slice(0, 5_001).map((date, barIndex) => ({ date, barIndex }));
    const tooManyMissing = [
      { date: dates[0], barIndex: 0 },
      ...dates.slice(1).map((date) => ({ date, barIndex: null })),
    ];
    for (const slots of [tooManyBars, tooManyMissing]) {
      expect(() => alignChartSlotSeries([], slots)).toThrow(
        new RangeError('INVALID_CHART_DATE_SLOTS'),
      );
    }
  });
});

describe('independent tail window reconciliation', () => {
  it('retains the date window when a former missing date gains a real bar', () => {
    const next = buildChartDateSlots([...bars, { date: missing[0], close: 103 }], [missing[1]]);
    const window = Object.freeze({ start: 1, end: 2 });
    expect(reconcileTailWindow(expected, next, window)).toEqual(window);
    expect(reconcileTailWindow(expected, next, window)).not.toBe(window);
  });

  it('expands an old full tail window on an exact date prefix extension', () => {
    const next = buildChartDateSlots(bars, [...missing, '2026-10-26']);
    expect(reconcileTailWindow(expected, next, fullWindow(expected.length))).toEqual(
      fullWindow(next.length),
    );
    expect(reconcileTailWindow([], next, fullWindow(0))).toEqual(fullWindow(next.length));
  });

  it('preserves old local indexes when only tail dates are appended', () => {
    const next = buildChartDateSlots(bars, [...missing, '2026-10-26']);
    for (const window of [
      { start: 1, end: 2 },
      { start: 2, end: 3 },
    ]) {
      expect(reconcileTailWindow(expected, next, window)).toEqual(window);
    }
  });

  it('relocates changed axes using only surviving dates inside the old interval', () => {
    const previous = withDates(['2026-10-16', '2026-10-19', '2026-10-20', '2026-10-21']);
    const next = withDates(['2026-10-19', '2026-10-20', '2026-10-22']);
    expect(reconcileTailWindow(previous, next, { start: 1, end: 2 })).toEqual({ start: 0, end: 1 });
    expect(reconcileTailWindow(previous, next, { start: 2, end: 3 })).toEqual({ start: 1, end: 1 });
  });

  it('returns the new full view if no date in the old interval survives, including empty axes', () => {
    const next = withDates(['2026-11-02', '2026-11-03']);
    expect(reconcileTailWindow(expected, next, { start: 1, end: 3 })).toEqual(fullWindow(2));
    expect(reconcileTailWindow(expected, [], { start: 1, end: 3 })).toEqual(fullWindow(0));
  });

  it('normalizes finite integer bounds and rejects malformed windows by existing contract', () => {
    expect(reconcileTailWindow(expected, expected, { start: -10, end: 99 })).toEqual(fullWindow(4));
    for (const window of [null, {}, { start: NaN, end: 1 }, { start: 0.5, end: 1 }]) {
      expect(() => reconcileTailWindow(expected, expected, window as ChartWindow)).toThrow(
        new RangeError('INVALID_CHART_WINDOW'),
      );
    }
  });

  it('preserves read dates when an earlier valid date is inserted, without inventing old ones', () => {
    const next = withDates(['2026-10-16', '2026-10-19', '2026-10-20', '2026-10-21', '2026-10-23']);
    expect(reconcileTailWindow(expected, next, { start: 1, end: 2 })).toEqual({ start: 2, end: 3 });
    const before = JSON.stringify([expected, next]);
    const window = Object.freeze({ start: 1, end: 2 });
    expect(reconcileTailWindow(expected, next, window)).not.toBe(window);
    expect(JSON.stringify([expected, next])).toBe(before);
  });

  it('relocates a removed missing-only local window without transferring the price window', () => {
    const oldPriceWindow = Object.freeze({ start: 1, end: 1 });
    const next = buildChartDateSlots(bars);
    expect(reconcileTailWindow(expected, next, { start: 2, end: 3 })).toEqual(fullWindow(2));
    expect(oldPriceWindow).toEqual({ start: 1, end: 1 });
  });

  it('normalizes reversed/obsolete finite windows before locating their dates', () => {
    const next = withDates(['2026-10-20', '2026-10-21', '2026-10-23']);
    expect(reconcileTailWindow(expected, next, { start: 99, end: -10 })).toEqual({
      start: 2,
      end: 2,
    });
    expect(() => reconcileTailWindow([], [], { start: NaN, end: -1 })).toThrow(
      new RangeError('INVALID_CHART_WINDOW'),
    );
    expect(reconcileTailWindow([], [], fullWindow(0))).toEqual(fullWindow(0));
  });
});
