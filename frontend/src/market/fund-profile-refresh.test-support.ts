// Synthetic operational DTOs, never proof of a running Worker or source collection.
import { FUND_PROFILE_ID } from './fund-profile-api';
import type { FundProfileRefresh } from './fund-profile-refresh-api';

export function fundProfileRefreshFixture(
  state: FundProfileRefresh['state'] = 'scheduled',
): FundProfileRefresh {
  const result: FundProfileRefresh = {
    contract: 'fund-profile-refresh/v1',
    instrument_id: FUND_PROFILE_ID,
    checked_at: '2026-10-19T14:00:00Z',
    expires_at: '2026-10-19T14:01:00Z',
    collection_enabled: state !== 'disabled',
    state,
    last_attempt_at: '2026-10-19T13:00:00Z',
    last_finished_at: '2026-10-19T13:00:30Z',
    last_success_at: '2026-10-19T13:00:30Z',
    next_attempt_at: '2026-10-20T01:00:30Z',
    consecutive_failures: 0,
    outcome: 'unchanged',
    reason_code: 'PROFILE_REFRESH_UNCHANGED',
    snapshot_id: 'a'.repeat(64),
  };
  if (state === 'not_recorded')
    Object.assign(result, {
      last_attempt_at: null,
      last_finished_at: null,
      last_success_at: null,
      next_attempt_at: null,
      outcome: null,
      reason_code: null,
      snapshot_id: null,
    });
  if (state === 'in_progress' || state === 'unconfirmed' || state === 'retry_wait') {
    result.last_attempt_at =
      state === 'in_progress' ? '2026-10-19T13:59:30Z' : '2026-10-19T13:57:00Z';
    result.next_attempt_at =
      state === 'in_progress' ? '2026-10-19T14:14:30Z' : '2026-10-19T14:12:00Z';
    result.last_finished_at = state === 'retry_wait' ? '2026-10-19T13:57:30Z' : null;
    result.consecutive_failures = state === 'retry_wait' ? 1 : 0;
    result.outcome = state === 'retry_wait' ? 'failed' : 'in_progress';
    result.reason_code =
      state === 'retry_wait' ? 'PROFILE_SOURCE_REJECTED' : 'PROFILE_REFRESH_IN_PROGRESS';
  }
  if (state === 'overdue') {
    result.checked_at = '2026-10-20T01:00:30Z';
    result.expires_at = '2026-10-20T01:01:30Z';
  }
  return result;
}
