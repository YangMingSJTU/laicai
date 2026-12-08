import { describe, expect, it } from 'vitest';
import {
  ALERT_COVERAGE,
  parseAlertItem,
  parseAlertsPage,
  type AlertsPage,
  type AlertAttentionItem,
  type SystemAlert,
} from './alerts-api';
import { testAttention, testAttentionItem, testDecisionRecord } from './alerts.test-support';
import { CHECKED, task } from './incident-api.test-support';

function page(items: SystemAlert[] = [testDecisionRecord()]): AlertsPage {
  return {
    scope: 'fixture',
    checked_at: CHECKED,
    coverage: [...ALERT_COVERAGE],
    counts: {
      active: items.filter((x) => x.state === 'active').length,
      waiting: items.filter((x) => x.state === 'waiting').length,
      recovered: 0,
      closed: 0,
    },
    attention: testAttention(items),
    filtered_count: items.length,
    items,
    next_cursor: null,
  };
}
function changed(change: (entry: AlertAttentionItem) => void, item = testDecisionRecord()) {
  const result = page([item]);
  change(result.attention.items[0]);
  result.attention.counts.active = Number(result.attention.items[0].state === 'active');
  result.attention.counts.waiting = Number(result.attention.items[0].state === 'waiting');
  return result;
}

describe('current attention is mandatory and independent of sealed task outcome', () => {
  it('keeps the original single-item contract without fabricated current evidence', () => {
    const original = task();
    expect(parseAlertItem(original, 'fixture', CHECKED)).toEqual(original);
    const old = { ...page([original]) } as Partial<AlertsPage>;
    delete old.attention;
    expect(() => parseAlertsPage(old, 'fixture', 'active')).toThrow('INVALID_RESPONSE');
    expect(original).not.toHaveProperty('attention');
  });
  it.each(['market_research', 'registered_observation', 'backtest'] as const)(
    'treats actual %s missed as history, not current or recovered',
    (kind) => {
      const item = { ...task(), kind, source_status: 'missed' };
      const value = page([item]);
      expect(parseAlertsPage(value, 'fixture', 'all').attention.counts).toEqual({
        active: 0,
        waiting: 0,
        historical_missed: 1,
      });
      expect(() => parseAlertsPage(value, 'fixture', 'active')).toThrow('INVALID_RESPONSE');
      expect(value.items[0].state).toBe('active');
    },
  );
  it.each(['queued', 'running', 'retry_wait'])(
    'keeps current %s with an old expired attempt in attention',
    (source_status) => {
      const item = {
        ...task(),
        source_status,
        reason_code: 'WINDOW_EXPIRED' as const,
        severity: 'error' as const,
      };
      expect(parseAlertsPage(page([item]), 'fixture', 'active').attention.items[0]).toMatchObject({
        state: 'active',
        historical_missed: false,
        reason_code: 'SOURCE_ACTIVE',
      });
    },
  );
  it('allows historical missed and current successor gap on the same record without adding dimensions', () => {
    const value = page([testDecisionRecord(0, true, true)]);
    expect(parseAlertsPage(value, 'fixture', 'active').attention.counts).toEqual({
      active: 1,
      waiting: 0,
      historical_missed: 1,
    });
    expect(value.filtered_count).toBe(1);
  });
  it.each(['paused', 'stopped', 'archived'] as const)(
    'excludes %s while preserving raw active and not inventing recovery',
    (state) => {
      const value = changed((entry) => {
        entry.state = null;
        entry.reason_code = 'ACCOUNT_INACTIVE';
        entry.evidence!.desired_state = state === 'archived' ? 'paused' : state;
        entry.evidence!.archived = state === 'archived';
      });
      expect(parseAlertsPage(value, 'fixture', 'all').items[0].state).toBe('active');
      expect(() => parseAlertsPage(value, 'fixture', 'active')).toThrow('INVALID_RESPONSE');
    },
  );
  it('does not label an old resume epoch as recovered or current', () => {
    const value = changed((entry) => {
      entry.state = null;
      entry.reason_code = 'OLD_RESUME_EPOCH';
      entry.evidence!.current_resume_fact_id = 'b'.repeat(64);
      entry.evidence!.frontier!.resume_fact_id = 'b'.repeat(64);
    });
    expect(parseAlertsPage(value, 'fixture', 'all').attention.items[0].state).toBeNull();
  });
  it('accepts a future normal successor registration but does not call it consumed', () => {
    const value = changed(
      (entry) => {
        entry.state = null;
        entry.reason_code = 'SUCCESSOR_REGISTERED';
        entry.evidence!.successor = {
          ...entry.evidence!.frontier!,
          window_id: 'f'.repeat(64),
          status: 'waiting',
          created_at: '2026-10-16T07:55:00Z',
          decision_close: '2026-10-17T07:00:00Z',
          window_start: '2026-10-17T07:30:00Z',
          window_end: '2026-10-17T08:30:00Z',
          next_check_at: '2026-10-17T07:30:00Z',
        };
        entry.evidence!.frontier = entry.evidence!.successor;
      },
      testDecisionRecord(0, true, true),
    );
    expect(parseAlertsPage(value, 'fixture', 'all').attention.items[0]).toMatchObject({
      state: null,
      historical_missed: true,
    });
    expect(value.items[0].source_status).toBe('missed');
  });
  it('keeps an unfinished original window current even when the frontier is newer', () => {
    const value = changed((entry) => {
      entry.evidence!.frontier = {
        ...entry.evidence!.frontier!,
        window_id: 'f'.repeat(64),
        status: 'waiting',
        decision_close: '2026-10-17T07:00:00Z',
        window_start: '2026-10-17T07:30:00Z',
        window_end: '2026-10-17T08:30:00Z',
        next_check_at: '2026-10-17T07:30:00Z',
      };
    });
    expect(parseAlertsPage(value, 'fixture', 'active').attention.items[0].state).toBe('active');
  });
  it.each([
    (e: AlertAttentionItem) => {
      e.alert_id = 'f'.repeat(64);
    },
    (e: AlertAttentionItem) => {
      e.historical_missed = true;
    },
    (e: AlertAttentionItem) => {
      e.reason_code = 'HISTORICAL_WINDOW';
      e.state = null;
    },
    (e: AlertAttentionItem) => {
      e.state = 'waiting';
    },
    (e: AlertAttentionItem) => {
      e.evidence = null;
    },
    (e: AlertAttentionItem) => {
      e.evidence!.account_id = 'b1234567-1234-1234-1234-123456789abc';
    },
    (e: AlertAttentionItem) => {
      e.evidence!.account_revision = 0;
    },
    (e: AlertAttentionItem) => {
      e.evidence!.head_fact_id = null;
    },
    (e: AlertAttentionItem) => {
      e.evidence!.head_state_hash = 'PRIVATE';
    },
    (e: AlertAttentionItem) => {
      e.evidence!.control_fact_id = null;
      e.evidence!.control_processed_at = null;
    },
    (e: AlertAttentionItem) => {
      e.evidence!.control_processed_at = '2026-10-16T08:00:00.000101Z';
    },
    (e: AlertAttentionItem) => {
      e.evidence!.control_processed_at = '2026-10-16T15:00:00+08:00';
    },
    (e: AlertAttentionItem) => {
      e.evidence!.original_window_id = 'f'.repeat(64);
    },
    (e: AlertAttentionItem) => {
      e.evidence!.original_resume_fact_id = 'f'.repeat(64);
    },
    (e: AlertAttentionItem) => {
      e.evidence!.frontier = null;
    },
    (e: AlertAttentionItem) => {
      e.evidence!.frontier!.resume_fact_id = 'f'.repeat(64);
    },
    (e: AlertAttentionItem) => {
      e.evidence!.frontier!.created_at = '2026-10-17T07:00:00Z';
    },
    (e: AlertAttentionItem) => {
      e.evidence!.frontier!.next_check_at = null;
    },
    (e: AlertAttentionItem) => {
      e.evidence!.frontier!.next_check_at = '2026-10-17T07:00:00Z';
    },
    (e: AlertAttentionItem) => {
      e.evidence!.archived = true;
    },
  ])('rejects mismatched subject, classification or unverified clock %#', (change) => {
    expect(() => parseAlertsPage(changed(change), 'fixture', 'all')).toThrow('INVALID_RESPONSE');
  });
  it('requires exact per-page order and identities in attention', () => {
    const value = page([task(), { ...task(1), occurred_at: '2026-10-16T06:59:00Z' }]);
    value.attention.items.reverse();
    expect(() => parseAlertsPage(value, 'fixture', 'all')).toThrow('INVALID_RESPONSE');
  });
  it('does not accept inflated attention counts in a complete all-records batch', () => {
    const value = changed((entry) => {
      entry.state = null;
      entry.reason_code = 'ACCOUNT_INACTIVE';
      entry.evidence!.desired_state = 'paused';
    });
    value.attention.counts.active = 1;
    expect(() => parseAlertsPage(value, 'fixture', 'all')).toThrow('INVALID_RESPONSE');
  });
  it('pins global historical counts across continuation even if raw counts stay the same', () => {
    const all = Array.from({ length: 21 }, (_, index) => ({
      ...task(index),
      occurred_at: new Date(Date.parse(task().occurred_at) - index * 1000).toISOString(),
    }));
    const first = page(all.slice(0, 20));
    first.counts.active = first.attention.counts.active = first.filtered_count = 21;
    first.next_cursor = 'cGFnZS0y';
    const next = page([all[20]]);
    next.counts = first.counts;
    next.attention.counts = { ...first.attention.counts, historical_missed: 1 };
    next.filtered_count = 21;
    expect(() =>
      parseAlertsPage(next, 'fixture', 'active', 20, {
        first,
        cursor: first.next_cursor!,
        previous: all[19],
        seenIds: all.slice(0, 20).map((x) => x.id),
      }),
    ).toThrow('INVALID_RESPONSE');
  });
  it('rejects future source control by one microsecond but permits future check plans', () => {
    const value = page();
    expect(
      parseAlertsPage(value, 'fixture', 'active').attention.items[0].evidence!.frontier!
        .next_check_at,
    ).toBe('2026-10-16T08:15:00Z');
    const entry = testAttentionItem(value.items[0]);
    entry.evidence!.control_processed_at = '2026-10-16T08:00:00.000101Z';
    value.attention.items = [entry];
    expect(() => parseAlertsPage(value, 'fixture', 'active')).toThrow('INVALID_RESPONSE');
  });
});
