import { describe, expect, it } from 'vitest';
import { parseIncidentPage, validScanEvidence } from './incident-api';
import { hashId, incident, page } from './incident-api.test-support';
import { parseScansResponse, SCAN_COVERAGE, type ScansResponse } from './scans-api';

const FINANCIAL = [
  'corporate_action',
  'account_valuation',
  'account_comparison',
  'decision_window',
  'order_confirmation',
] as const;
const REAL = [
  'market_collection',
  'registered_observation',
  'fund_distributions',
  'fund_profiles',
  'fund_cash_sources',
  'stock_profiles',
  'stock_daily',
];
const CHECKED = '2026-10-16T07:02:00Z';
function current(scope: 'real' | 'fixture', mode: 'full' | 'research_only'): ScansResponse {
  return {
    scope,
    checked_at: CHECKED,
    expires_at: '2026-10-16T07:03:00Z',
    threshold_seconds: 180,
    worker_mode: mode,
    configuration_match: 'matched',
    cycle_started_at: '2026-10-16T07:00:00Z',
    coverage: [...SCAN_COVERAGE],
    items: SCAN_COVERAGE.map((key) => {
      const execution_scope = REAL.includes(key) ? 'real' : 'shared';
      const reason =
        scope === 'fixture' && execution_scope === 'real'
          ? 'COMPONENT_OTHER_SCOPE'
          : mode === 'research_only' && FINANCIAL.some((financial) => financial === key)
            ? 'RESEARCH_ONLY_NOT_SCHEDULED'
            : null;
      return {
        key,
        execution_scope,
        state: reason ? 'not_scheduled' : 'fresh',
        reason_code: reason ?? 'RECENT_SCAN',
        started_at: reason ? null : '2026-10-16T07:00:00Z',
        last_scan: reason ? null : '2026-10-16T07:01:00Z',
        outcome: reason ? null : 'returned',
      };
    }),
  };
}
function captured(key: (typeof FINANCIAL)[number], scope: 'shared' | 'fixture', skip: boolean) {
  return {
    record_fingerprint: hashId(7000),
    worker_mode: skip ? 'research_only' : 'full',
    configuration_match: 'matched',
    cycle_started_at: '2026-10-16T07:00:00Z',
    item: {
      key,
      execution_scope: scope,
      state: skip ? 'not_scheduled' : 'fresh',
      reason_code: skip ? 'RESEARCH_ONLY_NOT_SCHEDULED' : 'RECENT_SCAN',
      started_at: skip ? null : '2026-10-16T07:00:00Z',
      last_scan: skip ? null : '2026-10-16T07:01:00Z',
      outcome: skip ? null : 'returned',
    },
  };
}

describe('current financial scan scope and immutable historical scope', () => {
  it.each(['real', 'fixture'] as const)(
    'admits the five shared full-mode scans in the %s reader',
    (scope) => {
      const value = current(scope, 'full');
      expect(parseScansResponse(value, scope)).toBe(value);
      expect(value.items.filter((item) => item.execution_scope === 'shared')).toHaveLength(8);
      expect(value.items.filter((item) => item.state === 'fresh')).toHaveLength(
        scope === 'real' ? 15 : 8,
      );
    },
  );
  it.each(['real', 'fixture'] as const)(
    'skips exactly the five financial keys for a research-only %s reader',
    (scope) => {
      const value = current(scope, 'research_only');
      expect(parseScansResponse(value, scope)).toBe(value);
      expect(
        value.items
          .filter((item) => item.reason_code === 'RESEARCH_ONLY_NOT_SCHEDULED')
          .map((item) => item.key),
      ).toEqual(FINANCIAL);
      expect(value.items.filter((item) => item.state === 'fresh')).toHaveLength(
        scope === 'real' ? 10 : 3,
      );
    },
  );
  it.each(FINANCIAL)('rejects old fixture scope in the current %s reading', (key) => {
    const value = current('fixture', 'full');
    value.items.find((item) => item.key === key)!.execution_scope = 'fixture';
    expect(() => parseScansResponse(value, 'fixture')).toThrow('INVALID_RESPONSE');
  });
  it.each(FINANCIAL)('does not hide full-mode %s behind a research-only skip', (key) => {
    const value = current('real', 'full');
    const skip = captured(key, 'shared', true);
    Object.assign(value.items.find((item) => item.key === key)!, skip.item);
    expect(() => parseScansResponse(value, 'real')).toThrow('INVALID_RESPONSE');
    expect(validScanEvidence({ ...skip, worker_mode: 'full' }, CHECKED)).toBe(false);
    const fresh = captured(key, 'shared', false);
    expect(validScanEvidence({ ...fresh, worker_mode: 'research_only' }, CHECKED)).toBe(false);
  });
  it.each(['market_research', 'backtest', 'prediction'] as const)(
    'does not let shared %s borrow the research-only financial skip',
    (key) => {
      const value = current('real', 'research_only');
      Object.assign(value.items.find((item) => item.key === key)!, {
        state: 'not_scheduled',
        reason_code: 'RESEARCH_ONLY_NOT_SCHEDULED',
        started_at: null,
        last_scan: null,
        outcome: null,
      });
      expect(() => parseScansResponse(value, 'real')).toThrow('INVALID_RESPONSE');
      const evidence = {
        ...captured('order_confirmation', 'shared', true),
        item: value.items.find((item) => item.key === key)!,
      };
      expect(validScanEvidence(evidence, CHECKED)).toBe(false);
    },
  );
  it.each(FINANCIAL)('preserves original fixture and new shared %s evidence', (key) => {
    for (const scope of ['fixture', 'shared'] as const)
      for (const skip of [false, true])
        expect(validScanEvidence(captured(key, scope, skip), CHECKED)).toBe(true);
  });
  it.each(['fixture', 'shared'] as const)(
    'projects a frozen %s financial event only with its original binding scope',
    (scope) => {
      const row = incident();
      row.state = 'unverified';
      row.source_occurred_at = null;
      row.binding = {
        source_scope: scope,
        source_type: 'scan',
        source_key: 'order_confirmation',
        source_id: 'f648f6cd085325e5ba54045f43feab8b933296fd7c0be91f5a67256da36adf50',
        instrument_id: null,
      };
      row.snapshot = {
        task: null,
        monitor: null,
        scan: captured('order_confirmation', scope, true) as NonNullable<typeof row.snapshot.scan>,
      };
      const value = page([row]);
      expect(parseIncidentPage(value, 'fixture', 'all')).toBe(value);
      row.binding.source_scope = scope === 'fixture' ? 'shared' : 'fixture';
      expect(() => parseIncidentPage(value, 'fixture', 'all')).toThrow('INVALID_RESPONSE');
    },
  );
});
