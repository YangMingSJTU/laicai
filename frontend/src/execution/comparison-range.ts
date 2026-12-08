import type { ComparisonRange, ComparisonReport } from './comparison-api';

// Report timestamps are validated UTC instants with at most six fraction digits.
// Parse only whole seconds through Date so sub-millisecond boundaries stay exact.
function microseconds(value: string): bigint {
  const wholeSecond = BigInt(Date.parse(`${value.slice(0, 19)}Z`)) * 1000n;
  const fraction = (value.match(/\.(\d+)/)?.[1] ?? '').padEnd(6, '0');
  return wholeSecond + BigInt(fraction);
}

/** Select an existing endpoint from an already validated, immutable report. */
export function comparisonPresetRange(
  report: Pick<ComparisonReport, 'start_at' | 'end_at' | 'points'>,
  days: 30 | 90,
): ComparisonRange | undefined {
  const cutoff = microseconds(report.end_at) - BigInt(days) * 86_400_000_000n;
  const first = report.points.find((point) => microseconds(point.as_of) >= cutoff)!;
  return first.as_of === report.start_at
    ? undefined
    : { start_at: first.as_of, end_at: report.end_at };
}
