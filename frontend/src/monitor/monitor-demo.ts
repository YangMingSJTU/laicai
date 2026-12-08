import type { MonitorSnapshotV1 } from './monitor-api';

/** Display-only synthetic data. It never enters an API cache or a real command. */
export function monitorDemo(now = Date.now()): MonitorSnapshotV1 {
  const at = (offset = 0) => new Date(now + offset).toISOString();
  const rule = {
    id: '00000000-0000-4000-8000-000000000001',
    version: 1,
    instrument_id: 'TEST:510300',
    side: 'buy' as const,
    direction: 'cross_above' as const,
    threshold: '4.000',
    enabled: true,
    created_at: at(-3_600_000),
    updated_at: at(-3_600_000),
  };
  return {
    contract: 'intraday-monitor/v1',
    checked_at: at(),
    quote_status: 'ready',
    fresh_until: at(120_000),
    poll_interval_seconds: 60,
    source_id: 'DEMO:synthetic-monitor',
    last_error_code: null,
    instruments: [
      {
        instrument_id: 'TEST:510300',
        name: '沪深300ETF · 演示',
        last_price: '4.012',
        previous_close: '3.986',
        quote_at: at(-10_000),
        received_at: at(-8_000),
        fresh_until: at(120_000),
        availability: 'ready',
        reason: null,
      },
      {
        instrument_id: 'TEST:600519',
        name: '示例股票 · 演示',
        last_price: '1335.00',
        previous_close: '1348.00',
        quote_at: at(-10_000),
        received_at: at(-8_000),
        fresh_until: at(120_000),
        availability: 'ready',
        reason: null,
      },
    ],
    rules: [rule],
    alerts: [
      {
        active: false,
        id: 'a'.repeat(64),
        rule_id: rule.id,
        instrument_id: rule.instrument_id,
        name: '沪深300ETF · 演示',
        side: 'buy',
        direction: 'cross_above',
        threshold: rule.threshold,
        price: '4.002',
        triggered_at: at(-120_000),
        quote_at: at(-120_000),
        valid_until: at(-30_000),
        source_id: 'demo-synthetic-monitor',
        quote_id: 'b'.repeat(64),
        previous_quote_id: 'c'.repeat(64),
        rule_version: 1,
      },
    ],
    alert_limit: 50,
    has_more_alerts: false,
  };
}
