import { jsonResponse } from '../market/api.test-support';
import { createStrategyTestService, draftFixture, releaseFixture } from './strategy.test-support';
import type { BacktestReport, BacktestRun, Dataset, Metrics } from './backtest-api';

export function backtestFixture() {
  const draft = draftFixture();
  draft.config.name = '合成历史研究';
  draft.config.instrument_ids = ['TEST:BROWSER-BACKTEST'];
  const release = releaseFixture(draft);
  release.strategy_version_id = `strategy:${release.draft_id}:v${release.version}`;
  release.published_at = '2026-09-16T09:00:00Z';
  const dataset: Dataset = {
    id: 'c'.repeat(64),
    label: '独立合成执行数据',
    instrument_id: draft.config.instrument_ids[0],
    data_mode: 'fixture',
    currency: 'CNY',
    start_at: '2026-08-01T00:00:00+00:00',
    end_at: '2026-08-25T15:00:00+00:00',
    availability_policy: 'assume_after_close',
    decision_delay_minutes: 30,
    rules: {
      currency: 'CNY',
      lot_size: '100',
      tick_size: '0.001',
      buy_fee_rate: '0.0001',
      sell_fee_rate: '0.0001',
      minimum_fee: '0',
      buy_tax_rate: '0',
      sell_tax_rate: '0',
      slippage_bps: '0',
      money_quantum: '0.01',
      participation: '0.1',
      cash_buffer: '0',
      cutoff_minutes: 15,
    },
    corporate_action_coverage: {
      complete: true,
      starts_at: '2026-08-01T00:00:00+00:00',
      ends_at: '2026-08-25T15:00:00+00:00',
      evidence_hash: 'd'.repeat(64),
    },
    derived_export_allowed: true,
  };
  const run: BacktestRun = {
    id: '20000000-0000-4000-8000-000000000001',
    release_id: release.id,
    dataset_id: dataset.id,
    kind: 'historical_backtest',
    data_mode: 'fixture',
    status: 'succeeded',
    reason_code: null,
    attempt: 1,
    created_at: '2026-09-16T10:00:00Z',
    updated_at: '2026-09-16T10:00:01Z',
    report_id: 'e'.repeat(64),
    instrument_id: dataset.instrument_id,
    currency: dataset.currency,
    start_at: dataset.start_at,
    end_at: dataset.end_at,
    initial_cash: '100000',
  };
  const metrics: Metrics = {
    complete: true,
    as_of: dataset.end_at,
    equity: '112000',
    nav: '1.12',
    cumulative_return: '0.12',
    interval_return: '0.12',
    maximum_drawdown: '0',
    current_drawdown: '0',
    fees: '25',
    order_count: 25,
    fill_count: 25,
    turnover: '0.9',
  };
  const report: BacktestReport = {
    id: run.report_id!,
    run_id: run.id,
    created_at: run.updated_at,
    kind: 'historical_backtest',
    data_mode: 'fixture',
    release_id: release.id,
    dataset_id: dataset.id,
    environment: { python: '3.12.test', execution_code_hash: 'synthetic-test-hash' },
    result: {
      report_type: 'historical_backtest',
      input_hash: 'f'.repeat(64),
      report_hash: '1'.repeat(64),
      data_mode: 'fixture',
      research_quality: 'limited',
      status: 'completed',
      warnings: ['SYNTHETIC_TEST'],
      series: Array.from({ length: 25 }, (_, index) => {
        const as_of = `2026-08-${String(index + 1).padStart(2, '0')}T15:00:00+00:00`;
        return {
          as_of,
          known_at: as_of,
          strategy: {
            complete: true,
            as_of,
            nav: (1 + index * 0.005).toFixed(4),
            equity: String(100000 + index * 500),
          },
          benchmark: {
            complete: true,
            as_of,
            nav: (1 + index * 0.004).toFixed(4),
            equity: String(100000 + index * 400),
          },
        };
      }),
      strategy_metrics: metrics,
      benchmark_metrics: {
        ...metrics,
        equity: '109600',
        nav: '1.096',
        cumulative_return: '0.096',
        interval_return: '0.096',
        fees: '10',
        order_count: 1,
        fill_count: 1,
      },
      return_difference: '0.024',
      strategy_trades: Array.from({ length: 25 }, (_, index) => ({
        order_id: `order-${index}`,
        instrument_id: dataset.instrument_id,
        side: 'buy',
        quantity: '100',
        price: '2.1',
        commission: '1',
        tax: '0',
        assumed_executed_at: dataset.start_at,
        confirmed_at: dataset.start_at,
      })),
      benchmark_trades: [],
      strategy_positions: [
        {
          instrument_id: dataset.instrument_id,
          quantity: '2500',
          total_cost: '5275',
          average_cost: '2.11',
        },
      ],
      benchmark_positions: [],
      strategy_account: {
        events: Array.from({ length: 25 }, (_, index) => ({
          event_id: `event-${index}`,
          kind: 'fill',
          effective_at: dataset.start_at,
          booked_at: dataset.start_at,
          cash: '-211',
          quantity: '100',
          commission: '1',
          tax: '0',
        })),
      },
      benchmark_account: { events: [] },
      manifest: {
        input: {
          instrument_id: dataset.instrument_id,
          currency: 'CNY',
          start_at: dataset.start_at,
          end_at: dataset.end_at,
          initial_cash: '100000',
          availability_policy: dataset.availability_policy,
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
          rules: dataset.rules,
          bars_summary: { count: 25, sha256: 'a'.repeat(64) },
        },
      },
    },
  };
  return { draft, release, dataset, run, report };
}
export function createBacktestTestService(withRun = true, withDataset = true) {
  const fixture = backtestFixture();
  const strategies = createStrategyTestService([fixture.draft], [fixture.release]);
  const state = {
    runs: withRun ? [structuredClone(fixture.run)] : ([] as BacktestRun[]),
    datasets: withDataset ? [fixture.dataset] : ([] as Dataset[]),
    report: fixture.report,
    failReport: false,
    failDatasets: false,
    exportAllowed: true,
    writes: 0,
  };
  const calls: { path: string; method: string; body: Record<string, unknown> }[] = [];
  const fetch = async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = new URL(String(input), 'http://localhost');
    const path = decodeURIComponent(url.pathname);
    const method = init?.method ?? 'GET';
    if (path.startsWith(`/api/v1/strategies/releases/${fixture.release.id}/backtests/`)) {
      calls.push({ path, method, body: {} });
      const run = state.runs.find((item) => path.endsWith('/' + item.id));
      const response = jsonResponse(
        run
          ? {
              contract: 'strategy-release-backtest/v1',
              release_id: fixture.release.id,
              instrument_id: fixture.release.config.instrument_ids[0],
              scope: fixture.release.config.instrument_ids[0].startsWith('TEST:')
                ? 'fixture'
                : 'real',
              config_hash: fixture.release.config_hash,
              code_hash: fixture.release.code_hash,
              checked_at: '2026-10-24T04:00:00Z',
              item: run,
            }
          : { detail: { code: 'NOT_FOUND' } },
        run ? 200 : 404,
      );
      response.headers.set('Cache-Control', 'no-store');
      return response;
    }
    if (!path.startsWith('/api/v1/backtests')) return strategies.fetch(input, init);
    const body = init?.body ? (JSON.parse(String(init.body)) as Record<string, unknown>) : {};
    calls.push({ path, method, body });
    const failure = (code: string, status = 503) => jsonResponse({ detail: { code } }, status);
    if (path.endsWith('/datasets'))
      return state.failDatasets
        ? failure('BACKTEST_STORAGE_UNAVAILABLE')
        : jsonResponse({ items: state.datasets });
    if (path.endsWith('/runs') && method === 'GET') return jsonResponse({ items: state.runs });
    if (path.endsWith('/runs') && method === 'POST') {
      state.writes++;
      const run = {
        ...structuredClone(fixture.run),
        status: 'queued' as const,
        report_id: null,
        dataset_id: String(body.dataset_id),
        initial_cash: String(body.initial_cash),
      };
      state.runs.unshift(run);
      return jsonResponse(run);
    }
    if (path.endsWith('/cancel')) {
      state.writes++;
      state.runs[0].status = 'cancelled';
      return jsonResponse(state.runs[0]);
    }
    if (path.endsWith('/export'))
      return state.exportAllowed
        ? jsonResponse(state.report)
        : failure('DERIVED_EXPORT_NOT_ALLOWED', 403);
    if (path.includes('/reports/')) {
      const response = state.failReport
        ? failure('BACKTEST_STORAGE_UNAVAILABLE')
        : jsonResponse(state.report);
      response.headers.set('Cache-Control', 'no-store');
      return response;
    }
    return failure('NOT_FOUND', 404);
  };
  return { ...fixture, state, calls, fetch, strategies };
}
