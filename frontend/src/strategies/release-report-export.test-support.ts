// Synthetic public export bytes only. No collection, financial permission or live evidence.
import { releaseReportTargetFixture } from './release-report-target.test-support';
import type { BacktestReport } from './backtest-api';
import type { ReleaseReportExportFormat } from './release-report-export-api';

export function releaseReportExportFixture() {
  // Simulate the public JSON wire, including omission of JS-only undefined optional properties.
  const value = JSON.parse(JSON.stringify(releaseReportTargetFixture())) as ReturnType<
    typeof releaseReportTargetFixture
  >;
  value.report.environment.export_note = '独立合成报告 · 中文 ✓';
  value.report.result.series.forEach((point, index) =>
    Object.assign(point, {
      strategy_daily_return: index === 0 ? null : '0.000000000000000123',
      benchmark_daily_return: index === 0 ? null : '-0.000000000000000001',
    }),
  );
  return value;
}
export const EXPORT_CSV_HEADER =
  'report_id,kind,data_mode,quality,release_id,instrument_id,currency,unit,as_of,known_at,strategy_nav,benchmark_nav,strategy_equity,benchmark_equity,strategy_return,benchmark_return';
export function releaseReportExportBytes(
  format: ReleaseReportExportFormat,
  report: BacktestReport,
) {
  if (format === 'json') return new TextEncoder().encode(JSON.stringify(report));
  // Valid fixture column values contain no delimiter/quote/newline. This oracle is deliberately
  // independent of the production quoting routine and preserves every decimal string verbatim.
  const input = report.result.manifest.input;
  const rows = report.result.series.map((point) => {
    const returns = point as unknown as {
      strategy_daily_return: string | null;
      benchmark_daily_return: string | null;
    };
    return [
      report.id,
      'historical_backtest',
      report.data_mode,
      report.result.research_quality,
      report.release_id,
      input.instrument_id,
      input.currency,
      'nav=ratio;equity=currency',
      point.as_of,
      point.known_at,
      point.strategy.nav,
      point.benchmark.nav,
      point.strategy.equity,
      point.benchmark.equity,
      returns.strategy_daily_return,
      returns.benchmark_daily_return,
    ].join(',');
  });
  return new TextEncoder().encode('\uFEFF' + [EXPORT_CSV_HEADER, ...rows].join('\r\n') + '\r\n');
}
export function releaseReportExportResponse(
  format: ReleaseReportExportFormat,
  report: BacktestReport,
  bytes = releaseReportExportBytes(format, report),
) {
  return new Response(bytes.slice().buffer, {
    headers: {
      'Content-Type': format === 'json' ? 'application/json' : 'text/csv; charset=utf-8',
      'Cache-Control': 'no-store',
      'X-Content-Type-Options': 'nosniff',
      'Content-Disposition': `attachment; filename="backtest-${report.id}.${format}"`,
    },
  });
}
