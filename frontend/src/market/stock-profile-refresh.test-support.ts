// Synthetic operational DTOs, never proof of a running Worker or source collection.
import { STOCK_PROFILE_ID } from './stock-profile-api';
import type { StockProfileRefresh } from './stock-profile-refresh-api';

export function stockProfileRefreshFixture(
  state: StockProfileRefresh['state'] = 'scheduled',
): StockProfileRefresh {
  const result: StockProfileRefresh = {
    contract: 'stock-profile-refresh/v2',
    source_contract: 'stock-profile/v3',
    instrument_id: STOCK_PROFILE_ID,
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
    reason_code: 'STOCK_PROFILE_REFRESH_UNCHANGED',
    snapshot_id: 'a'.repeat(64),
    receipt_id: 'c'.repeat(64),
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
      receipt_id: null,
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
      state === 'retry_wait'
        ? 'STOCK_PROFILE_REFRESH_SOURCE_REJECTED'
        : 'STOCK_PROFILE_REFRESH_IN_PROGRESS';
  }
  if (state === 'overdue') {
    result.checked_at = '2026-10-20T01:00:30Z';
    result.expires_at = '2026-10-20T01:01:30Z';
  }
  return result;
}
