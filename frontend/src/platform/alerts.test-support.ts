/** Explicit synthetic attention fixtures, never a production legacy fallback. */
import type {
  AlertAttention,
  AlertAttentionItem,
  AlertsPage,
  AttentionWindow,
  SystemAlert,
} from './alerts-api';

export function testAttentionItem(item: SystemAlert): AlertAttentionItem {
  const historical_missed = item.source_status === 'missed';
  if (!item.decision_window)
    return {
      alert_id: item.id,
      state: historical_missed
        ? null
        : item.state === 'active' || item.state === 'waiting'
          ? item.state
          : null,
      historical_missed,
      reason_code: historical_missed
        ? 'HISTORICAL_MISSED'
        : item.state === 'active'
          ? 'SOURCE_ACTIVE'
          : item.state === 'waiting'
            ? 'SOURCE_WAITING'
            : 'SOURCE_TERMINAL',
      evidence: null,
    };
  const w = item.decision_window;
  const gap = w.successor_missing;
  const created = new Date(
    Math.min(Date.parse(w.decision_close), Date.parse(item.occurred_at)) - 60_000,
  ).toISOString();
  return {
    alert_id: item.id,
    state: gap
      ? 'active'
      : historical_missed
        ? null
        : item.state === 'waiting'
          ? 'waiting'
          : 'active',
    historical_missed,
    reason_code: gap
      ? 'CURRENT_SUCCESSOR_GAP'
      : historical_missed
        ? 'HISTORICAL_WINDOW'
        : item.reason_code === 'DECISION_WINDOW_OVERDUE'
          ? 'CURRENT_WINDOW_OVERDUE'
          : item.state === 'waiting'
            ? 'CURRENT_WINDOW_WAITING'
            : 'CURRENT_WINDOW_ACTIVE',
    evidence: {
      account_id: w.account_id,
      account_revision: 2,
      head_fact_id: 'c'.repeat(64),
      head_state_hash: 'd'.repeat(64),
      control_fact_id: w.resume_fact_id,
      control_processed_at: created,
      desired_state: 'running',
      archived: false,
      current_resume_fact_id: w.resume_fact_id,
      original_window_id: w.window_id,
      original_resume_fact_id: w.resume_fact_id,
      frontier: {
        window_id: w.window_id,
        resume_fact_id: w.resume_fact_id,
        created_at: created,
        decision_close: w.decision_close,
        window_start: w.window_start,
        window_end: w.window_end,
        status: item.source_status as AttentionWindow['status'],
        next_check_at: w.next_check_at,
      },
      successor: null,
      context_fingerprint: 'e'.repeat(64),
    },
  };
}

export function testAttention(
  items: SystemAlert[],
  raw?: AlertsPage['counts'],
  counts?: Partial<AlertAttention['counts']>,
): AlertAttention {
  const entries = items.map(testAttentionItem);
  const historical_missed = entries.filter((entry) => entry.historical_missed).length;
  return {
    contract: 'platform-alert-attention/v1',
    counts: {
      active: raw
        ? raw.active -
          entries.filter((entry) => entry.state === null && entry.historical_missed).length
        : entries.filter((entry) => entry.state === 'active').length,
      waiting: raw ? raw.waiting : entries.filter((entry) => entry.state === 'waiting').length,
      historical_missed,
      ...counts,
    },
    items: entries,
  };
}

export function testDecisionRecord(index = 0, missed = false, gap = false): SystemAlert {
  return {
    id: (5000 - index).toString(16).padStart(64, '0'),
    kind: 'decision_window',
    object_id: 'a1234567-1234-1234-1234-123456789abc',
    instrument_id: 'TEST:attention',
    occurred_at: missed ? '2026-10-16T07:45:00Z' : '2026-10-16T07:50:00Z',
    severity: 'error',
    state: 'active',
    reason_code: missed ? 'DECISION_WINDOW_MISSED' : 'DECISION_CHECK_BLOCKED',
    message: `TEST 原窗口诊断 ${index}`,
    suggested_action: '核对原始记录，不补单，不把新登记视为成交。',
    attempt: null,
    source_status: missed ? 'missed' : 'blocked',
    recovery: null,
    confirmation: null,
    account_job: null,
    comparison_job: null,
    prediction: null,
    decision_window: {
      account_id: 'a1234567-1234-1234-1234-123456789abc',
      window_id: (6000 - index).toString(16).padStart(64, '0'),
      resume_fact_id: 'a'.repeat(64),
      release_id: 'b1234567-1234-1234-1234-123456789abc',
      decision_close: '2026-10-16T07:00:00Z',
      window_start: '2026-10-16T07:30:00Z',
      window_end: missed ? '2026-10-16T07:40:00Z' : '2026-10-16T08:30:00Z',
      opens_at: '2026-10-17T01:30:00Z',
      execution_closes_at: '2026-10-17T07:00:00Z',
      last_checked_at: missed ? '2026-10-16T07:45:00Z' : '2026-10-16T07:50:00Z',
      next_check_at: missed ? null : '2026-10-16T08:15:00Z',
      successor_missing: gap,
    },
  };
}
