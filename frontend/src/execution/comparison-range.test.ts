import { describe, expect, it } from 'vitest';
import { comparisonPresetRange } from './comparison-range';
import { comparisonReport } from './comparison.test-support';

function reportAt(times: [string, string, string, string]) {
  const report = comparisonReport();
  return {
    ...report,
    start_at: times[0],
    end_at: times[3],
    points: report.points.map((point, index) => ({ ...point, as_of: times[index] })),
  };
}

describe('fixed comparison calendar-day presets', () => {
  it.each([
    [30, '2026-10-21T07:00:00.000002Z'],
    [90, '2026-12-20T07:00:00.000002Z'],
  ] as const)('excludes a point one microsecond before the %i-day boundary', (days, end) => {
    const report = reportAt([
      '2026-01-01T08:00:00Z',
      '2026-09-21T07:00:00.000001Z',
      '2026-09-22T07:00:00.000001Z',
      end,
    ]);
    expect(comparisonPresetRange(report, days)).toEqual({
      start_at: report.points[2].as_of,
      end_at: end,
    });
  });

  it.each([
    '2026-09-21T07:00:00.000002Z',
    '2026-09-21T07:00:00.000003Z',
    '2026-09-21T07:00:00.000002+00:00',
    '2026-09-21T07:00:00.000002-00:00',
  ])('includes the exact boundary or later point and preserves its endpoint text (%s)', (point) => {
    const report = reportAt([
      '2026-01-01T08:00:00Z',
      point,
      '2026-09-22T07:00:00Z',
      '2026-10-21T07:00:00.000002Z',
    ]);
    expect(comparisonPresetRange(report, 30)).toEqual({
      start_at: point,
      end_at: report.end_at,
    });
  });

  it('handles a UTC fractional end and month boundary without rounding the cutoff', () => {
    const report = reportAt([
      '2026-01-01T08:00:00Z',
      '2026-03-01T07:00:00.199999Z',
      '2026-03-01T07:00:00.2Z',
      '2026-03-31T07:00:00.200000+00:00',
    ]);
    expect(comparisonPresetRange(report, 30)).toEqual({
      start_at: report.points[2].as_of,
      end_at: report.end_at,
    });
  });

  it('keeps whole-second boundary points inclusive', () => {
    const report = reportAt([
      '2026-01-01T08:00:00Z',
      '2026-09-21T07:00:00Z',
      '2026-09-22T07:00:00Z',
      '2026-10-21T07:00:00Z',
    ]);
    expect(comparisonPresetRange(report, 30)?.start_at).toBe(report.points[1].as_of);
  });

  it.each([30, 90] as const)('has no separate %i-day preset for a shorter report', (days) => {
    expect(comparisonPresetRange(comparisonReport(), days)).toBeUndefined();
  });

  it('disables a preset when its inclusive cutoff is exactly inception', () => {
    const report = reportAt([
      '2026-09-21T07:00:00.000002Z',
      '2026-09-22T07:00:00Z',
      '2026-09-23T07:00:00Z',
      '2026-10-21T07:00:00.000002Z',
    ]);
    expect(comparisonPresetRange(report, 30)).toBeUndefined();
  });

  it('can select a single existing end point without synthesizing an intermediate day', () => {
    const report = reportAt([
      '2026-01-01T08:00:00Z',
      '2026-01-02T08:00:00Z',
      '2026-01-03T08:00:00Z',
      '2026-10-21T07:00:00.000002Z',
    ]);
    const original = structuredClone(report);
    expect(comparisonPresetRange(report, 30)).toEqual({
      start_at: report.end_at,
      end_at: report.end_at,
    });
    expect(report).toEqual(original);
  });
});
