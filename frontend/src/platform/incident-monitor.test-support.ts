/** Explicit serving-API status fixtures; not a production legacy fallback. */
import type { AlertScope } from './alerts-api';
import type { IncidentMonitorStatus } from './incident-monitor-api';

export function monitorFixture(
  scope: AlertScope,
  checkedAt: string,
  state: IncidentMonitorStatus['state'] = 'disabled',
): IncidentMonitorStatus {
  const checked = Date.parse(checkedAt),
    at = (seconds: number) => new Date(checked - seconds * 1000).toISOString();
  const result: IncidentMonitorStatus = {
    contract: 'platform-incident-monitor/v2',
    scope,
    authority: 'serving_api',
    observer_context: 'f'.repeat(64),
    history_complete: false,
    checked_at: checkedAt,
    valid_until: new Date(checked + 60_000).toISOString(),
    interval_seconds: 60,
    stale_after_seconds: 180,
    process_started_at: at(120),
    enabled: state !== 'disabled',
    state,
    attempt: null,
    last_commit: null,
  };
  if (state === 'disabled' || state === 'starting' || state === 'stopping' || state === 'stopped')
    return result;
  const outcome = state === 'late' ? 'running' : state;
  result.attempt = {
    cycle: 2,
    queued_at: at(30),
    started_at: outcome === 'queued' ? null : at(29),
    finished_at: outcome === 'queued' || outcome === 'running' ? null : at(5),
    outcome,
  };
  if (state === 'recorded' || state === 'delivery_pending' || state === 'source_unavailable')
    result.last_commit = {
      cycle: 2,
      source_checked_at: at(20),
      confirmed_at: at(5),
      source_outcome: state === 'source_unavailable' ? 'unavailable' : 'sampled',
      delivery_outcome: state === 'delivery_pending' ? 'pending' : 'no_pending',
    };
  return result;
}
