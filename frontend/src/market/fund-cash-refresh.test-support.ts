// Synthetic operational records; never a source collection or Worker witness.
import { FUND_CASH_YIELD_ID } from './fund-cash-yield-api';
import type { FundCashRecovery, FundCashRefresh } from './fund-cash-refresh-api';

export function fundCashRefreshFixture(
  state: FundCashRefresh['state'] = 'scheduled',
): FundCashRefresh {
  const value: FundCashRefresh = {
    contract: 'fund-cash-refresh/v2',
    instrument_id: FUND_CASH_YIELD_ID,
    checked_at: '2026-10-23T06:00:00Z',
    expires_at: '2026-10-23T06:01:00Z',
    collection_enabled: state !== 'disabled',
    state,
    last_attempt_at: '2026-10-23T05:00:00Z',
    last_finished_at: '2026-10-23T05:00:30Z',
    last_success_at: '2026-10-23T05:00:30Z',
    next_attempt_at: '2026-10-23T16:05:00Z',
    consecutive_failures: 0,
    outcome: 'unchanged',
    reason_code: 'FUND_CASH_REFRESH_UNCHANGED',
    snapshot_id: 'a'.repeat(64),
    receipt_id: 'b'.repeat(64),
    current_attempt_id: null,
    recovery: null,
  };
  if (state === 'not_recorded')
    Object.assign(value, {
      last_attempt_at: null,
      last_finished_at: null,
      last_success_at: null,
      next_attempt_at: null,
      outcome: null,
      reason_code: null,
      snapshot_id: null,
      receipt_id: null,
    });
  if (state === 'in_progress' || state === 'unconfirmed' || state === 'retry_wait')
    Object.assign(value, {
      last_attempt_at: state === 'in_progress' ? '2026-10-23T05:59:10Z' : '2026-10-23T05:57:00Z',
      last_finished_at: state === 'retry_wait' ? '2026-10-23T05:57:30Z' : null,
      next_attempt_at: state === 'retry_wait' ? '2026-10-23T06:12:30Z' : null,
      consecutive_failures: state === 'retry_wait' ? 1 : 0,
      outcome: state === 'retry_wait' ? 'failed' : 'in_progress',
      reason_code:
        state === 'retry_wait'
          ? 'FUND_CASH_REFRESH_SOURCE_REJECTED'
          : 'FUND_CASH_REFRESH_IN_PROGRESS',
      expires_at: state === 'in_progress' ? '2026-10-23T06:00:40Z' : value.expires_at,
    });
  if (state === 'overdue')
    Object.assign(value, {
      checked_at: '2026-10-23T16:05:00Z',
      expires_at: '2026-10-23T16:06:00Z',
    });
  return value;
}

export function fundCashRecoveryFixture(
  state: FundCashRecovery['state'] = 'scheduled',
): FundCashRefresh {
  const value = fundCashRefreshFixture('unconfirmed');
  value.last_attempt_at = '2026-10-22T05:40:00Z';
  value.last_success_at = '2026-10-22T05:00:30Z';
  value.current_attempt_id = '1'.repeat(32);
  value.recovery = {
    contract: 'fund-cash-recovery-status/v1',
    state,
    request_id: '2'.repeat(32),
    original_attempt_id: value.current_attempt_id,
    original_attempt_at: value.last_attempt_at,
    approved_at: state === 'scheduled' ? '2026-10-23T05:50:00Z' : '2026-10-22T05:50:00Z',
    next_attempt_at: state === 'scheduled' ? '2026-10-23T16:05:00Z' : '2026-10-22T16:05:00Z',
    consumed_at: null,
    new_attempt_id: null,
  };
  if (state === 'consumed') {
    value.recovery.consumed_at = '2026-10-23T05:59:10Z';
    value.recovery.new_attempt_id = '3'.repeat(32);
    value.current_attempt_id = value.recovery.new_attempt_id;
    value.last_attempt_at = value.recovery.consumed_at;
    value.state = 'in_progress';
    value.expires_at = '2026-10-23T06:00:40Z';
  }
  return value;
}
