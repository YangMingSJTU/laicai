// Synthetic operational DTOs; no running Worker or real source coverage is implied.
import { STOCK_DAILY_ID } from './stock-daily-api';
import type { StockDailyRefresh } from './stock-daily-refresh-api';
export function stockDailyRefreshFixture(
  state: StockDailyRefresh['state'] = 'scheduled',
): StockDailyRefresh {
  const value: StockDailyRefresh = {
    contract: 'stock-daily-refresh/v1',
    instrument_id: STOCK_DAILY_ID,
    checked_at: '2026-10-20T12:00:00Z',
    expires_at: '2026-10-20T12:01:00Z',
    collection_enabled: state !== 'disabled',
    state,
    last_attempt_at: '2026-10-20T11:00:00Z',
    last_finished_at: '2026-10-20T11:00:30Z',
    last_success_at: '2026-10-20T11:00:30Z',
    next_attempt_at: '2026-10-21T09:35:00Z',
    consecutive_failures: 0,
    outcome: 'unchanged',
    reason_code: 'STOCK_DAILY_REFRESH_UNCHANGED',
    snapshot_id: 'a'.repeat(64),
    receipt_id: 'b'.repeat(64),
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
  if (['in_progress', 'unconfirmed', 'retry_wait'].includes(state)) {
    value.last_attempt_at =
      state === 'in_progress' ? '2026-10-20T11:59:30Z' : '2026-10-20T11:57:00Z';
    value.next_attempt_at =
      state === 'in_progress' ? '2026-10-20T12:14:30Z' : '2026-10-20T12:12:00Z';
    value.last_finished_at = state === 'retry_wait' ? '2026-10-20T11:57:30Z' : null;
    value.last_success_at = '2026-10-20T11:00:30Z';
    value.consecutive_failures = state === 'retry_wait' ? 1 : 0;
    value.outcome = state === 'retry_wait' ? 'failed' : 'in_progress';
    value.reason_code =
      state === 'retry_wait'
        ? 'STOCK_DAILY_REFRESH_SOURCE_REJECTED'
        : 'STOCK_DAILY_REFRESH_IN_PROGRESS';
  }
  if (state === 'overdue') {
    value.checked_at = '2026-10-21T09:35:00Z';
    value.expires_at = '2026-10-21T09:36:00Z';
  }
  return value;
}
export function stockDailyRefreshResponse(
  value: unknown = stockDailyRefreshFixture(),
  status = 200,
) {
  return new Response(JSON.stringify(value), {
    status,
    headers: { 'Content-Type': 'application/json', 'Cache-Control': 'no-store' },
  });
}
