// Synthetic read contracts only; these helpers are never imported by application code.
import type { Release } from './api';
import type {
  ObservationIdentity,
  ObservationRuntime,
  StrategyObservation,
  StrategyObservationPage,
} from './observation-api';

export const OBSERVATION_NOW = '2026-09-16T11:00:00Z';
export function observationIdentity(release: Release): ObservationIdentity {
  return {
    release_id: release.id,
    instrument_id: release.config.instrument_ids[0],
    strategy_version_id: release.strategy_version_id,
    algorithm_id: release.config.algorithm_id,
    config_hash: release.config_hash,
    code_hash: release.code_hash,
    data_mode: release.config.instrument_ids[0].startsWith('TEST:') ? 'fixture' : 'real',
  };
}
export function observationFixture(release: Release, id = 'observation-1'): StrategyObservation {
  return {
    ...observationIdentity(release),
    id,
    kind: 'formal',
    status: 'valid',
    direction: 'bullish',
    target_weight: '0.9',
    cash_weight: '0.1',
    reason_code: null,
    decision_date: '2026-09-16',
    generated_at: '2026-09-16T10:31:00Z',
    recorded_at: '2026-09-16T10:31:01Z',
    valid_until: '2026-09-17T07:00:00Z',
    explanation:
      release.config.algorithm_id === 'price-momentum'
        ? '过去 20 个交易间隔价格变化 0.02507119671066868643150833152997186756113395368968；阈值 0.01。'
        : '本版本规则满足偏多条件；仓位受固定风险边界约束，不代表交易指令。',
    metrics:
      release.config.algorithm_id === 'dual-ma'
        ? [
            { key: 'fast_ma', label: '短均线', value: '4.51', unit: 'price' },
            { key: 'slow_ma', label: '长均线', value: '4.42', unit: 'price' },
          ]
        : [
            { key: 'momentum_return', label: '区间价格变化', value: '0.025', unit: 'ratio' },
            { key: 'threshold_ratio', label: '固定阈值', value: '0.01', unit: 'ratio' },
          ],
    limitations: ['仅使用完成日线，不包含分红或交易成本；趋势观察不是未来价格预测。'],
    inputs: {
      snapshot_id: 'test-snapshot-1',
      input_hash: 'c'.repeat(64),
      calendar_id: 'test-calendar-1',
      cutoff: '2026-09-16T07:00:00Z',
      sample_count: release.config.minimum_history,
      source_observation_id: 'e'.repeat(64),
      calendar_snapshot_id: 'b'.repeat(64),
      calendar_evidence_hash: 'f'.repeat(64),
      sources: [
        {
          source_id: 'test-source-daily-v1',
          evidence_hash: 'a'.repeat(64),
          evidence_refs: ['https://example.com/source-audit', 'docs/test-source-audit.md'],
        },
      ],
    },
    run_id: 'test-run-1',
    attempt: 1,
    instance_revision: release.instance.revision,
    contract_hash: 'd'.repeat(64),
  };
}
export function runtimeFixture(release: Release): ObservationRuntime {
  return {
    ...observationIdentity(release),
    checked_at: OBSERVATION_NOW,
    instance: structuredClone(release.instance),
    worker_status: 'unknown',
    worker_last_scan: null,
    registered: false,
    last_run: null,
    next_window: null,
    next_retry_at: null,
    latest_observation: null,
  };
}
export function runningFixture(
  release: Release,
  row = observationFixture(release),
): ObservationRuntime {
  return {
    ...runtimeFixture(release),
    instance: {
      ...release.instance,
      desired_state: 'running',
      actual_state: 'running',
      reason_code: null,
      reason: '本版本任务已登记，专用后台在线。',
    },
    worker_status: 'online',
    worker_last_scan: '2026-09-16T10:59:30Z',
    registered: true,
    last_run: {
      id: row.run_id,
      status: 'succeeded',
      decision_date: row.decision_date,
      kind: row.kind,
      attempt: row.attempt,
      updated_at: row.recorded_at,
      reason_code: null,
    },
    next_window: {
      decision_date: '2026-09-17',
      window_start: '2026-09-17T07:30:00Z',
      window_end: '2026-09-17T13:00:00Z',
    },
    latest_observation: row,
  };
}
export function observationPageFixture(
  release: Release,
  items: StrategyObservation[] = [],
): StrategyObservationPage {
  return {
    ...observationIdentity(release),
    context: `context:${release.id}:1`,
    as_of: OBSERVATION_NOW,
    items,
    next_cursor: null,
  };
}
