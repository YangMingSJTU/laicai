import type { Bar } from './fixtures';
import { coverageDay } from './market-coverage-api';
import { buildPriceIndex } from './price-index';

export type PriceComparisonResult =
  | { status: 'unavailable' | 'insufficient' }
  | {
      status: 'ready';
      basis: { date: string; left: number; right: number };
      dates: string[];
      left: (number | null)[];
      right: (number | null)[];
      commonCount: number;
      missingLeft: number;
      missingRight: number;
    };

function validBars(bars: readonly Bar[]): boolean {
  if (!Array.isArray(bars) || bars.length > 5000) return false;
  let previous = '';
  for (const bar of bars) {
    if (
      !bar ||
      !coverageDay(bar.date) ||
      bar.date <= previous ||
      !Number.isFinite(bar.close) ||
      bar.close <= 0
    )
      return false;
    previous = bar.date;
  }
  return true;
}

/** Compare admitted raw closes, never a return/NAV series or a guessed calendar. */
export function buildPriceComparison(
  left: readonly Bar[],
  right: readonly Bar[],
): PriceComparisonResult {
  if (!validBars(left) || !validBars(right)) return { status: 'unavailable' };
  let leftIndex = 0;
  let rightIndex = 0;
  let firstLeft = -1;
  let firstRight = -1;
  let lastLeft = -1;
  let lastRight = -1;
  let commonCount = 0;
  while (leftIndex < left.length && rightIndex < right.length) {
    if (left[leftIndex].date < right[rightIndex].date) leftIndex += 1;
    else if (left[leftIndex].date > right[rightIndex].date) rightIndex += 1;
    else {
      if (commonCount === 0) {
        firstLeft = leftIndex;
        firstRight = rightIndex;
      }
      lastLeft = leftIndex;
      lastRight = rightIndex;
      commonCount += 1;
      leftIndex += 1;
      rightIndex += 1;
    }
  }
  if (commonCount < 2) return { status: 'insufficient' };

  const leftBars = left.slice(firstLeft, lastLeft + 1);
  const rightBars = right.slice(firstRight, lastRight + 1);
  const leftProjection = buildPriceIndex(leftBars);
  const rightProjection = buildPriceIndex(rightBars);
  if (leftProjection.status !== 'ready' || rightProjection.status !== 'ready')
    return { status: 'unavailable' };

  const result: Extract<PriceComparisonResult, { status: 'ready' }> = {
    status: 'ready',
    basis: {
      date: leftProjection.basis.date,
      left: leftProjection.basis.close,
      right: rightProjection.basis.close,
    },
    dates: [],
    left: [],
    right: [],
    commonCount,
    missingLeft: 0,
    missingRight: 0,
  };
  leftIndex = 0;
  rightIndex = 0;
  while (leftIndex < leftBars.length || rightIndex < rightBars.length) {
    const leftDate = leftBars[leftIndex]?.date;
    const rightDate = rightBars[rightIndex]?.date;
    if (rightDate === undefined || (leftDate !== undefined && leftDate < rightDate)) {
      result.dates.push(leftDate!);
      result.left.push(leftProjection.prices[leftIndex]);
      result.right.push(null);
      result.missingRight += 1;
      leftIndex += 1;
    } else if (leftDate === undefined || rightDate < leftDate) {
      result.dates.push(rightDate);
      result.left.push(null);
      result.right.push(rightProjection.prices[rightIndex]);
      result.missingLeft += 1;
      rightIndex += 1;
    } else {
      result.dates.push(leftDate);
      result.left.push(leftProjection.prices[leftIndex]);
      result.right.push(rightProjection.prices[rightIndex]);
      leftIndex += 1;
      rightIndex += 1;
    }
  }
  return result;
}
