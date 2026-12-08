/** Synthetic contract-only data. Never imported by an application or live runner. */
export function skewSample() {
  const zero = Date.parse("2026-12-08T02:00:00Z");
  const at = (seconds) => new Date(zero + seconds * 1000).toISOString();
  const instrument = "ETF:SH.510300";
  const rule = {
    id: "00000000-0000-4000-8000-000000000001",
    version: 1,
    instrument_id: instrument,
    side: "buy",
    direction: "cross_above",
    threshold: "10",
    enabled: true,
    created_at: at(-60),
    updated_at: at(-60),
  };
  const history = {
    price: "11",
    previous_close: "9",
    quote_at: at(60),
    received_at: at(0),
    source_id: "synthetic-contract-case",
    clock_policy: "source-clock-skew-60s/v1",
    fresh_until: at(180),
    snapshot_expires_at: at(330),
  };
  return {
    contract: "intraday-monitor/v3",
    checked_at: at(1),
    quote_status: "ready",
    fresh_until: at(180),
    poll_interval_seconds: 60,
    source_id: history.source_id,
    last_error_code: null,
    instruments: [
      {
        instrument_id: instrument,
        name: "合成合同案例",
        last_price: "11",
        previous_close: "9",
        quote_at: history.quote_at,
        received_at: history.received_at,
        fresh_until: history.fresh_until,
        snapshot_expires_at: history.snapshot_expires_at,
        availability: "snapshot",
        reason: null,
        clock_policy: history.clock_policy,
        last_known_quote: history,
      },
    ],
    rules: [rule],
    alerts: [
      {
        active: true,
        id: "a".repeat(64),
        rule_id: rule.id,
        instrument_id: instrument,
        name: "合成合同案例",
        side: rule.side,
        direction: rule.direction,
        threshold: rule.threshold,
        price: "11",
        triggered_at: at(0),
        quote_at: at(60),
        valid_until: at(180),
        source_id: history.source_id,
        quote_id: "b".repeat(64),
        previous_quote_id: "c".repeat(64),
        rule_version: 1,
        time_policy: "five-minute-snapshot-skew60/v1",
      },
    ],
    alert_limit: 50,
    has_more_alerts: false,
    collection_interval_seconds: 300,
    time_policy: "five-minute-snapshot-skew60/v1",
    max_future_skew_seconds: 60,
    last_success_at: at(0),
    next_expected_check_at: at(300),
    snapshot_expires_at: at(330),
    availability: "scheduled",
  };
}
