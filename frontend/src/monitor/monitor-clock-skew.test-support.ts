import type { MonitorSnapshotV3 } from './monitor-contract';
import { sampledMonitorFixture } from './monitor-sampling.test-support';

/** Explicit synthetic TEST facts; never imported by a production entry. */
export function clockSkewFixture(
  now = Date.now(),
  collectionAgeMs = 0,
  futureSkewMs = 4_400,
): MonitorSnapshotV3 {
  const base = sampledMonitorFixture(now, collectionAgeMs);
  const received = now - collectionAgeMs;
  const at = (offset: number) => new Date(received + offset).toISOString();
  const fresh = at(Math.min(futureSkewMs, 0) + 180_000);
  return {
    ...base,
    contract: 'intraday-monitor/v3',
    time_policy: 'five-minute-snapshot-skew60/v1',
    max_future_skew_seconds: 60,
    fresh_until: base.quote_status === 'ready' ? fresh : null,
    instruments: base.instruments.map((row) => ({
      ...row,
      quote_at: at(futureSkewMs),
      fresh_until: fresh,
      clock_policy: 'source-clock-skew-60s/v1',
      last_known_quote: {
        price: row.instrument_id === 'TEST:510300' ? '4.012' : '1335.00',
        previous_close: row.instrument_id === 'TEST:510300' ? '3.986' : '1348.00',
        quote_at: at(futureSkewMs),
        received_at: at(0),
        source_id: base.source_id!,
        clock_policy: 'source-clock-skew-60s/v1',
        fresh_until: fresh,
        snapshot_expires_at: at(330_000),
      },
    })),
    alerts: base.alerts.map((alert) => ({
      ...alert,
      quote_at: at(futureSkewMs),
      triggered_at: at(0),
      valid_until: fresh,
      active: now < Date.parse(fresh),
      time_policy: 'five-minute-snapshot-skew60/v1',
    })),
  };
}
