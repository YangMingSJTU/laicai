import type { Bar } from './fixtures';

export type PriceScale = 'price' | 'index';

type Averages = Readonly<{
  ma5: readonly (number | null)[];
  ma20: readonly (number | null)[];
}>;

export type PriceIndexResult =
  | { status: 'empty' }
  | { status: 'unavailable' }
  | {
      status: 'ready';
      basis: { date: string; close: number };
      prices: number[];
      averages?: { ma5: (number | null)[]; ma20: (number | null)[] };
    };

function indexValue(value: number, basis: number): number | undefined {
  if (!Number.isFinite(value)) return undefined;
  if (value === basis) return 100;
  // Multiplying first avoids a tiny intermediate quotient rounding to zero.
  // If that multiplication overflows, the quotient-first fallback is safe
  // from intermediate underflow: |value| is already greater than MAX / 100.
  const scaled = value * 100;
  const result = Number.isFinite(scaled) ? scaled / basis : (value / basis) * 100;
  return Number.isFinite(result) && (value === 0 || result !== 0) ? result : undefined;
}

function indexAverage(
  values: readonly (number | null)[],
  basis: number,
): (number | null)[] | undefined {
  const result: (number | null)[] = [];
  for (const value of values) {
    if (value === null) {
      result.push(null);
    } else {
      const indexed = indexValue(value, basis);
      if (indexed === undefined) return undefined;
      result.push(indexed);
    }
  }
  return result;
}

/** Drawing coordinates only; callers supply already admitted, prewarmed data. */
export function buildPriceIndex(bars: readonly Bar[], averages?: Averages): PriceIndexResult {
  if (!Array.isArray(bars)) return { status: 'unavailable' };
  if (
    averages !== undefined &&
    (!averages ||
      !Array.isArray(averages.ma5) ||
      !Array.isArray(averages.ma20) ||
      averages.ma5.length !== bars.length ||
      averages.ma20.length !== bars.length)
  )
    return { status: 'unavailable' };
  if (!bars.length) return { status: 'empty' };
  for (const bar of bars) {
    if (!bar || typeof bar.date !== 'string' || !Number.isFinite(bar.close) || bar.close <= 0)
      return { status: 'unavailable' };
  }

  const basis = { date: bars[0].date, close: bars[0].close };
  const prices: number[] = [];
  for (const bar of bars) {
    const indexed = indexValue(bar.close, basis.close);
    if (indexed === undefined) return { status: 'unavailable' };
    prices.push(indexed);
  }
  if (averages === undefined) return { status: 'ready', basis, prices };

  const ma5 = indexAverage(averages.ma5, basis.close);
  const ma20 = indexAverage(averages.ma20, basis.close);
  if (ma5 === undefined || ma20 === undefined) return { status: 'unavailable' };
  return { status: 'ready', basis, prices, averages: { ma5, ma20 } };
}
