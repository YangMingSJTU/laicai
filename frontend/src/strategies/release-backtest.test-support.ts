// Explicitly synthetic public reports; never source, execution or financial evidence.
import { backtestFixture } from './backtest.test-support';
import { directoryBacktest, directoryRelease } from './release-directory.test-support';
import type { BacktestRun } from './backtest-api';
import type { Release } from './api';

export function releaseBacktestFixture(
  release: Release = directoryRelease(),
  selected: BacktestRun = directoryBacktest(release),
) {
  const { report: template } = backtestFixture();
  const run = structuredClone(selected);
  const report = structuredClone(template);
  report.id = run.report_id!;
  report.run_id = run.id;
  report.release_id = release.id;
  report.dataset_id = run.dataset_id;
  report.data_mode = run.data_mode;
  report.created_at = run.updated_at;
  report.result.data_mode = run.data_mode;
  const input = report.result.manifest.input;
  Object.assign(input, {
    instrument_id: run.instrument_id,
    currency: run.currency,
    start_at: run.start_at,
    end_at: run.end_at,
    initial_cash: run.initial_cash,
    decision_delay_minutes: release.config.timing.delay_minutes,
    strategy: {
      release_id: release.id,
      algorithm_id: release.config.algorithm_id,
      code_hash: release.code_hash,
      parameters: Object.entries(release.config.parameters),
      minimum_history: release.config.minimum_history,
      max_position_weight: release.config.risk.max_position_weight,
      min_cash_weight: release.config.risk.min_cash_weight,
    },
  });
  const from = Date.parse(run.start_at),
    through = Date.parse(run.end_at);
  const times = report.result.series.map((_, index, rows) =>
    new Date(
      from + Math.floor(((through - from) * index) / Math.max(1, rows.length - 1)),
    ).toISOString(),
  );
  report.result.series.forEach((point, index) => {
    point.as_of = times[index];
    point.known_at = times[index];
    point.strategy.as_of = times[index];
    point.benchmark.as_of = times[index];
  });
  report.result.strategy_metrics.as_of = times.at(-1)!;
  report.result.benchmark_metrics.as_of = times.at(-1)!;
  for (const trades of [report.result.strategy_trades, report.result.benchmark_trades])
    trades.forEach((trade, index) => {
      trade.assumed_executed_at = times[index % times.length];
      trade.confirmed_at = trade.assumed_executed_at;
      trade.instrument_id = run.instrument_id;
    });
  for (const account of [report.result.strategy_account, report.result.benchmark_account])
    account.events.forEach((event, index) => {
      event.effective_at = times[index % times.length];
      event.booked_at = event.effective_at;
    });
  for (const positions of [report.result.strategy_positions, report.result.benchmark_positions])
    positions.forEach((position) => {
      position.instrument_id = run.instrument_id;
    });
  return { release, run, report };
}
