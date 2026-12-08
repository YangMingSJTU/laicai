import { describe, expect, it } from 'vitest';
import type { ComparisonPoint, ComparisonReport } from './comparison-api';
import {
  comparisonChartOptions,
  comparisonGapCount,
  comparisonTime,
  comparisonTooltip,
  plotNav,
} from './comparison-chart';
import { comparisonReport } from './comparison.test-support';

function pointsReport(values: (string | null)[]): ComparisonReport {
  const report = comparisonReport();
  const initial = structuredClone(report.points[0]);
  report.points = values.map(
    (nav, index): ComparisonPoint => ({
      ...structuredClone(initial),
      kind: index === 0 ? 'inception' : 'valuation',
      as_of: `2026-09-${String(15 + index).padStart(2, '0')}T15:00:00.000000Z`,
      comparable: nav !== null,
      strategy: { ...initial.strategy, status: nav === null ? 'missing' : 'complete', nav },
      benchmark: { ...initial.benchmark, status: nav === null ? 'incomplete' : 'complete', nav },
      reasons: nav === null ? ['VALUATION_MISSING'] : [],
    }),
  );
  report.start_at = report.points[0].as_of;
  report.end_at = report.points.at(-1)!.as_of;
  return report;
}

describe('fixed comparison chart options', () => {
  it('uses aligned original dates, straight blue and dashed gray lines and no gap bridging', () => {
    const report = pointsReport(['1', '1.1', null, '1.21']);
    const options = comparisonChartOptions(report);
    expect(options.xAxis.data).toEqual(report.points.map((point) => point.as_of));
    expect(options.animation).toBe(false);
    expect(options.series).toHaveLength(2);
    for (const series of options.series) {
      expect(series.connectNulls).toBe(false);
      expect(series.smooth).toBe(false);
      expect(series.data).toHaveLength(4);
      expect(series.data.map((value) => value?.value ?? null)).toEqual([1, 1.1, null, 1.21]);
    }
    expect(options.series[0].lineStyle).toMatchObject({ color: '#2e63d9', type: 'solid' });
    expect(options.series[1].lineStyle).toMatchObject({ color: '#94a3b8', type: 'dashed' });
    expect(comparisonGapCount(report)).toBe(1);
  });

  it('keeps zero NAV as a visible value, not missing or a falsy fallback', () => {
    const report = pointsReport(['1', '0']);
    const options = comparisonChartOptions(report);
    expect(options.series[0].data[1]?.value).toBe(0);
    expect(comparisonTooltip(report, 1)).toContain('策略 NAV 0.0000');
    expect(comparisonGapCount(report)).toBe(0);
  });

  it('shows both an inception-only symbol and an isolated post-gap valuation', () => {
    const initial = comparisonChartOptions(pointsReport(['1']));
    expect(initial.xAxis.data).toHaveLength(1);
    expect(initial.series[0].data[0]).toMatchObject({ value: 1, symbol: 'diamond', symbolSize: 6 });
    expect(initial.series[1].data[0]).toMatchObject({ symbol: 'diamond', symbolSize: 10 });
    const isolated = comparisonChartOptions(pointsReport(['1', null, '1.21', null]));
    expect(isolated.series[0].data[2]).toMatchObject({ value: 1.21, symbol: 'circle' });
  });

  it('does not rebase a requested range to one or recalculate returns from display floats', () => {
    const report = pointsReport(['1.1', '1.21']);
    report.points[0].kind = 'valuation';
    report.summary.strategy.period_return = '0.1';
    report.summary.strategy.cumulative_return = '0.21';
    const original = structuredClone(report);
    const options = comparisonChartOptions(report);
    expect(options.series[0].data.map((value) => value?.value)).toEqual([1.1, 1.21]);
    expect(report).toEqual(original);
    expect(comparisonTooltip(report, 0)).not.toContain('开户基准点');
  });

  it('keeps same-endpoint one-point ranges at their reported NAV', () => {
    const report = pointsReport(['1.217']);
    report.points[0].kind = 'valuation';
    const options = comparisonChartOptions(report);
    expect(report.start_at).toBe(report.end_at);
    expect(options.series[0].data).toEqual([{ value: 1.217, symbol: 'circle', symbolSize: 5 }]);
  });

  it('does not drop or fill consecutive missing dates, including the actual endpoint', () => {
    const report = pointsReport(['1', null, null]);
    const options = comparisonChartOptions(report);
    expect(options.series[0].data).toHaveLength(3);
    expect(options.series[0].data.slice(1)).toEqual([null, null]);
    expect(options.xAxis.data.at(-1)).toBe(report.end_at);
    expect(comparisonGapCount(report)).toBe(2);
    expect(comparisonTooltip(report, 2)).toContain('策略：缺少估值（未绘制）');
    expect(comparisonTooltip(report, 2)).toContain('买入持有基准：估值不完整（未绘制）');
  });

  it('breaks both lines when a point is incomparable even if supplied sides retain a value', () => {
    const report = pointsReport(['1', '1.2']);
    report.points[1].comparable = false;
    const options = comparisonChartOptions(report);
    expect(options.series.every((series) => series.data[1] === null)).toBe(true);
    expect(comparisonTooltip(report, 1)).toContain('当日不可比（未绘制）');
  });

  it('explains invalid historical evidence instead of drawing that side', () => {
    const report = pointsReport(['1']);
    report.points[0].strategy.status = 'invalid';
    expect(comparisonChartOptions(report).series[0].data[0]).toBeNull();
    expect(comparisonTooltip(report, 0)).toContain('历史依据已变更');
  });

  it('formats tooltip NAV from Decimal text, never its lossy plotting number', () => {
    const value = '10000000000000000.00015';
    const report = pointsReport([value]);
    expect(comparisonChartOptions(report).series[0].data[0]?.value).toBe(Number(value));
    expect(comparisonTooltip(report, 0)).toContain('10,000,000,000,000,000.0002');
    expect(report.points[0].strategy.nav).toBe(value);
  });

  it('labels the opening reference as initial principal, never a trade or a filled price', () => {
    const text = comparisonTooltip(pointsReport(['1']), 0);
    expect(text).toContain('开户基准点 · 初始本金，非成交');
    expect(text).toContain('2026年09月15日 15:00:00 UTC');
  });

  it('renders confined plain richText and ignores ECharts HTML fields or external labels', () => {
    const report = pointsReport(['1']);
    report.report_id = '<img src=x onerror=alert(1)>';
    report.points[0].reasons = ['<script>alert(1)</script>'];
    const options = comparisonChartOptions(report);
    expect(options.tooltip).toMatchObject({ renderMode: 'richText', confine: true });
    const text = options.tooltip.formatter([
      { dataIndex: 0, marker: '<img>', seriesName: '<script>' },
    ]);
    expect(text).toContain('NAV 1.0000');
    expect(text).not.toMatch(/<|>/);
    expect(options.tooltip.formatter({ dataIndex: 0 })).toBe(text);
    expect(options.tooltip.formatter([])).toBe('无可用对比点');
  });

  it('never interpolates against timestamps or supplies data sampling/large optimizations', () => {
    const options = comparisonChartOptions(pointsReport(['1', null, '1.1']));
    expect(options.xAxis.type).toBe('category');
    expect(options.series[0]).not.toHaveProperty('sampling');
    expect(options.series[0]).not.toHaveProperty('step');
    expect(options.grid).toMatchObject({ containLabel: true, left: 12, right: 14 });
  });
});

describe('comparison chart display-only conversion', () => {
  it.each([
    null,
    '',
    '-1',
    'NaN',
    'Infinity',
    '1e3',
    '1<img>',
    '9'.repeat(400),
    `0.${'0'.repeat(400)}1`,
  ])('does not turn unplottable %s into zero', (value) => expect(plotNav(value)).toBeNull());

  it('allows exact zero decimal strings and finite fractional NAV', () => {
    expect(plotNav('0.000')).toBe(0);
    expect(plotNav('1.12345678901234567890123')).toBe(Number('1.12345678901234567890123'));
  });

  it('uses UTC regardless of the input offset and preserves server microseconds', () => {
    expect(comparisonTime('2026-09-22T00:01:02.123456+08:00')).toBe(
      '2026年09月21日 16:01:02.123456 UTC',
    );
    expect(comparisonTime('invalid<img>')).toBe('未知时点');
  });
});
