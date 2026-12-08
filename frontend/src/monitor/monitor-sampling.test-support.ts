import type { MonitorSnapshotV2 } from './monitor-contract';
import { monitorDemo } from './monitor-demo';

/** Explicit synthetic TEST clocks. Never imported by a production entry. */
export function sampledMonitorFixture(now = Date.now(), collectionAgeMs = 0): MonitorSnapshotV2 {
  const collected = now - collectionAgeMs;
  const at = (offset: number) => new Date(collected + offset).toISOString();
  const original = monitorDemo(collected);
  const visible = collectionAgeMs < 330_000;
  return {
    ...original,
    contract: 'intraday-monitor/v2',
    checked_at: new Date(now).toISOString(),
    collection_interval_seconds: 300,
    time_policy: 'five-minute-snapshot/v1',
    last_success_at: at(0),
    next_expected_check_at: at(300_000),
    snapshot_expires_at: at(330_000),
    availability: visible ? 'scheduled' : 'overdue',
    quote_status: visible ? 'ready' : 'stale',
    fresh_until: visible ? at(175_000) : null,
    source_id: 'TEST-sampled-monitor',
    instruments: original.instruments.map((item) => ({
      ...item,
      quote_at: at(-5_000),
      received_at: at(0),
      fresh_until: at(175_000),
      snapshot_expires_at: at(330_000),
      availability: visible ? 'snapshot' : 'stale',
      last_price: visible ? item.last_price : null,
      previous_close: visible ? item.previous_close : null,
      reason: visible ? null : 'INTRADAY_STALE',
    })),
    alerts: original.alerts.map((alert) => ({
      ...alert,
      active: collectionAgeMs < 175_000,
      source_id: 'TEST-sampled-monitor',
      quote_at: at(-5_000),
      triggered_at: at(0),
      valid_until: at(175_000),
      time_policy: 'five-minute-snapshot/v1',
    })),
  };
}
