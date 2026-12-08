import { StrategyApiError, type Release } from './api';
import { getBacktestReport, type BacktestReport, type BacktestRun } from './backtest-api';
import { parseFocusedRelease } from './release-focus-api';

const object = (value: unknown): value is Record<string, unknown> =>
  typeof value === 'object' && value !== null && !Array.isArray(value);
function reject(): never {
  throw new StrategyApiError(502, 'INVALID_RESPONSE');
}
function decimal(value: unknown): string | null {
  if (typeof value !== 'string' || value.length > 128 || !/^-?\d+(?:\.\d+)?$/.test(value))
    return null;
  const negative = value.startsWith('-');
  const [whole, fraction = ''] = (negative ? value.slice(1) : value).split('.');
  const normalized = `${whole.replace(/^0+(?=\d)/, '')}.${fraction.replace(/0+$/, '')}`;
  return `${negative && /[1-9]/.test(normalized) ? '-' : ''}${normalized}`;
}
/** A report may be historical, but its frozen strategy must be this exact release. */
export function bindReleaseBacktestReport(
  report: BacktestReport,
  release: Release,
  run: BacktestRun,
): BacktestReport {
  const input = report.result.manifest.input;
  const strategy = input.strategy;
  if (
    report.release_id !== release.id ||
    run.release_id !== release.id ||
    report.run_id !== run.id ||
    report.id !== run.report_id ||
    input.instrument_id !== release.config.instrument_ids[0] ||
    report.data_mode !== (input.instrument_id.startsWith('TEST:') ? 'fixture' : 'real') ||
    !object(strategy) ||
    strategy.release_id !== release.id ||
    strategy.algorithm_id !== release.config.algorithm_id ||
    strategy.code_hash !== release.code_hash ||
    strategy.minimum_history !== release.config.minimum_history ||
    decimal(strategy.max_position_weight) === null ||
    decimal(strategy.max_position_weight) !== decimal(release.config.risk.max_position_weight) ||
    decimal(strategy.min_cash_weight) === null ||
    decimal(strategy.min_cash_weight) !== decimal(release.config.risk.min_cash_weight) ||
    input.decision_delay_minutes !== release.config.timing.delay_minutes ||
    !Array.isArray(strategy.parameters) ||
    strategy.parameters.length !== Object.keys(release.config.parameters).length
  )
    reject();
  const seen = new Set<string>();
  for (const entry of strategy.parameters) {
    if (
      !Array.isArray(entry) ||
      entry.length !== 2 ||
      typeof entry[0] !== 'string' ||
      seen.has(entry[0]) ||
      !Object.hasOwn(release.config.parameters, entry[0]) ||
      entry[1] !== release.config.parameters[entry[0]]
    )
      reject();
    seen.add(entry[0]);
  }
  return report;
}

export async function getReleaseBacktestReport(
  release: Release,
  run: BacktestRun,
  signal?: AbortSignal,
): Promise<BacktestReport> {
  const checkAbort = () => {
    if (signal?.aborted) throw new DOMException('Cancelled report read', 'AbortError');
  };
  checkAbort();
  const instrumentId = release.config.instrument_ids[0];
  const scope = instrumentId.startsWith('TEST:') ? 'fixture' : 'real';
  parseFocusedRelease(release, { releaseId: release.id, instrumentId, scope });
  if (
    run.release_id !== release.id ||
    run.instrument_id !== instrumentId ||
    run.data_mode !== scope ||
    run.report_id === null ||
    !/^[a-f0-9]{64}$/.test(run.report_id)
  )
    reject();
  try {
    const report = await getBacktestReport(run, signal);
    checkAbort();
    return bindReleaseBacktestReport(report, release, run);
  } catch (error) {
    // The existing wire parser can reject a body that was cancelled mid-read.
    // Preserve cancellation rather than withdrawing a different live reader.
    checkAbort();
    throw error;
  }
}
