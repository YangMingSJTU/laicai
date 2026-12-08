import type { AlertScope } from '../src/platform/alerts-api';
import {
  SCAN_COVERAGE,
  FINANCIAL_SCANS,
  SCAN_SCOPES,
  type ScanItem,
  type ScansResponse,
} from '../src/platform/scans-api';

// Synthetic GET-only browser readings. Never evidence of a live Worker or jobs.
export function scanFixture(
  scope: AlertScope,
  checkedAt: string,
  behavior = 'fresh',
): ScansResponse {
  const checked = Date.parse(checkedAt);
  const mixed = behavior === 'mixed';
  const at = (seconds: number) => new Date(checked - seconds * 1000).toISOString();
  const body: ScansResponse = {
    scope,
    checked_at: at(0),
    expires_at: new Date(checked + (behavior === 'expired' ? 0 : 60_000)).toISOString(),
    threshold_seconds: 180,
    coverage: [...SCAN_COVERAGE],
    worker_mode: mixed || scope === 'real' ? 'full' : 'research_only',
    configuration_match: 'matched',
    cycle_started_at: at(mixed ? 60 : 600),
    items: [],
  };
  body.items = SCAN_COVERAGE.map((key): ScanItem => {
    const executionScope = SCAN_SCOPES[key];
    const item: ScanItem = {
      key,
      execution_scope: executionScope,
      state: 'fresh',
      reason_code: 'RECENT_SCAN',
      started_at: at(40),
      last_scan: at(30),
      outcome: 'returned',
    };
    const skip =
      scope === 'fixture' && executionScope === 'real'
        ? 'COMPONENT_OTHER_SCOPE'
        : body.worker_mode === 'research_only' && FINANCIAL_SCANS.includes(key)
          ? 'RESEARCH_ONLY_NOT_SCHEDULED'
          : null;
    if (skip)
      return {
        ...item,
        state: 'not_scheduled',
        reason_code: skip,
        started_at: null,
        last_scan: null,
        outcome: null,
      };
    if (mixed) {
      if (key === 'market_research') item.outcome = 'dispatch_errors';
      if (key === 'backtest')
        Object.assign(item, {
          state: 'pending',
          reason_code: 'SCAN_PENDING',
          started_at: null,
          last_scan: null,
          outcome: null,
        });
      if (key === 'prediction')
        Object.assign(item, {
          state: 'running',
          reason_code: 'SCAN_RUNNING',
          started_at: at(15),
          last_scan: null,
          outcome: null,
        });
      if (key === 'corporate_action')
        Object.assign(item, {
          state: 'failed',
          reason_code: 'SCAN_RAISED',
          outcome: 'raised',
        });
      if (key === 'account_comparison' || key === 'decision_window')
        Object.assign(item, {
          state: key === 'account_comparison' ? 'missing' : 'invalid',
          reason_code: key === 'account_comparison' ? 'SCAN_NOT_RECORDED' : 'SCAN_RECORD_INVALID',
          started_at: null,
          last_scan: null,
          outcome: null,
        });
      return item;
    }
    if (behavior === 'late')
      return {
        ...item,
        state: 'late',
        reason_code: 'SCAN_OVERDUE',
        started_at: at(250),
        last_scan: at(240),
      };
    if (behavior === 'invalid')
      return {
        ...item,
        state: 'invalid',
        reason_code: 'SCAN_RECORD_INVALID',
        started_at: null,
        last_scan: null,
        outcome: null,
      };
    if (behavior === 'expired') return { ...item, started_at: at(190), last_scan: at(180) };
    return item;
  });
  return body;
}
