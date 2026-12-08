// Local synthetic preview fixtures; never imported by application code.
import type { Release } from './api';
import { observationFixture, runtimeFixture } from './observation.test-support';
import type { ObservationRuntime } from './observation-api';
import { predictionFixture } from './prediction.test-support';
import type { PredictionInputPreview } from './prediction-input-api';

export const INPUT_NOW = '2026-09-16T11:00:00.000000+00:00';
export function predictionInputFixture(release: Release = predictionFixture().release) {
  const observation = observationFixture(release, '1'.repeat(64));
  observation.inputs.snapshot_id = '4'.repeat(64);
  observation.inputs.cutoff = '2026-09-16T07:30:00.000000+00:00';
  const runtime: ObservationRuntime = {
    ...runtimeFixture(release),
    checked_at: INPUT_NOW,
    latest_observation: observation,
  };
  const preview: PredictionInputPreview = {
    contract: 'prediction-input-preview/v1',
    release_id: release.id,
    strategy_observation_id: observation.id,
    instrument_id: release.config.instrument_ids[0],
    config_hash: release.config_hash,
    code_hash: release.code_hash,
    data_mode: release.config.instrument_ids[0].startsWith('TEST:') ? 'fixture' : 'real',
    checked_at: INPUT_NOW,
    expires_at: '2026-09-16T11:01:00.000000+00:00',
    status: 'blocked',
    reason_code: 'PREVIEW_BLOCKED',
    snapshot_id: observation.inputs.snapshot_id,
    source_observation_id: observation.inputs.source_observation_id,
    calendar_snapshot_id: observation.inputs.calendar_snapshot_id,
    instance_revision: release.instance.revision,
    observation_instance_revision: observation.instance_revision,
    input_context_hash: '2'.repeat(64),
    observation: {
      kind: observation.kind,
      status: observation.status,
      decision_date: observation.decision_date,
      generated_at: observation.generated_at,
      recorded_at: observation.recorded_at,
      valid_until: observation.valid_until,
    },
    market: {
      record_status: 'verified',
      sample_count: release.config.minimum_history,
      coverage_start: '2026-08-01',
      coverage_end: '2026-09-16',
      received_at: '2026-09-16T07:20:00.000000+00:00',
    },
    calendar: {
      record_status: 'verified',
      calendar_id: observation.inputs.calendar_id,
      evidence_hash: observation.inputs.calendar_evidence_hash,
      coverage_start: '2026-01-01',
      coverage_end: '2026-12-31',
      session_count: 250,
      as_of: '2026-08-01T00:00:00.000000+00:00',
    },
    target: release.config.prediction_target
      ? {
          status: 'resolved',
          horizon_sessions: release.config.prediction_target.horizon_sessions,
          start_date: '2026-09-16',
          end_date: '2026-09-23',
          start_close_at: '2026-09-16T07:00:00.000000+00:00',
          end_close_at: '2026-09-23T07:00:00.000000+00:00',
        }
      : {
          status: 'unavailable',
          horizon_sessions: null,
          start_date: null,
          end_date: null,
          start_close_at: null,
          end_close_at: null,
        },
    checks: [
      release.config.prediction_target
        ? { category: 'target', status: 'verified', reason_code: null }
        : { category: 'target', status: 'blocked', reason_code: 'PREDICTION_TARGET_REQUIRED' },
      { category: 'sealed_input', status: 'verified', reason_code: null },
      { category: 'registered_observation', status: 'verified', reason_code: null },
      release.config.prediction_target
        ? { category: 'calendar_target', status: 'verified', reason_code: null }
        : {
            category: 'calendar_target',
            status: 'not_checked',
            reason_code: 'TARGET_NOT_CONFIGURED',
          },
      { category: 'formal_window', status: 'verified', reason_code: null },
      { category: 'prediction_use', status: 'not_checked', reason_code: 'FIXTURE_PREVIEW_ONLY' },
      { category: 'strategy_intent', status: 'blocked', reason_code: 'STRATEGY_NOT_RUNNING' },
    ],
    limitations: ['仅核对精确注册观察；未执行发行事务，不是发行或交易许可。'],
  };
  return { release, observation, runtime, preview };
}
