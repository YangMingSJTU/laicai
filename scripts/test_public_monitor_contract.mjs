/** Synthetic contract-only cases. No server, source, browser or publication. */
import assert from "node:assert/strict";
import test from "node:test";
import { Readable, Writable } from "node:stream";
import {
  admitPublicMonitor,
  productionPublicParser,
  strictPublicJson,
} from "./public_monitor_contract.mjs";
import { main } from "./validate_public_monitor_snapshot.mjs";

const parser = await productionPublicParser();
const zero = Date.parse("2026-12-07T02:00:00Z");
const at = (seconds) => new Date(zero + seconds * 1000).toISOString();
export function sample() {
  const instrument = "ETF:SH.510300";
  const rule = {
    id: "00000000-0000-4000-8000-000000000001",
    version: 1,
    instrument_id: instrument,
    side: "buy",
    direction: "cross_above",
    threshold: "10.00000000",
    enabled: true,
    created_at: at(-60),
    updated_at: at(-60),
  };
  return {
    contract: "intraday-monitor/v2",
    checked_at: at(2),
    quote_status: "ready",
    fresh_until: at(180),
    poll_interval_seconds: 60,
    source_id: "fixture-contract-only",
    last_error_code: null,
    instruments: [
      {
        instrument_id: instrument,
        name: "Synthetic contract fixture, never published",
        last_price: "10.25000000",
        previous_close: "9.25000000",
        quote_at: at(0),
        received_at: at(1),
        fresh_until: at(180),
        snapshot_expires_at: at(331),
        availability: "snapshot",
        reason: null,
      },
    ],
    rules: [rule],
    alerts: [
      {
        id: "a".repeat(64),
        rule_id: rule.id,
        instrument_id: instrument,
        name: "Synthetic contract fixture, never published",
        side: "buy",
        direction: "cross_above",
        threshold: rule.threshold,
        price: "10.25000000",
        triggered_at: at(1),
        quote_at: at(0),
        valid_until: at(180),
        source_id: "fixture-contract-only",
        quote_id: "b".repeat(64),
        previous_quote_id: "c".repeat(64),
        rule_version: 1,
        active: true,
        time_policy: "five-minute-snapshot/v1",
      },
    ],
    alert_limit: 50,
    has_more_alerts: false,
    collection_interval_seconds: 300,
    time_policy: "five-minute-snapshot/v1",
    last_success_at: at(1),
    next_expected_check_at: at(301),
    snapshot_expires_at: at(331),
    availability: "scheduled",
  };
}
const admit = (value, options = {}) =>
  admitPublicMonitor(Buffer.from(JSON.stringify(value)), {
    parser,
    ...options,
  });

test("the exact production parser admits complete nonempty v2 and returns only bounded metadata", async () => {
  const { snapshot, receipt } = await admit(sample(), { requireV2: true });
  assert.equal(snapshot.instruments[0].last_price, "10.25000000");
  assert.equal(receipt.instrument_count, 1);
  assert.equal(receipt.earliest_active_until, at(180));
  assert.equal(receipt.earliest_snapshot_expires_at, at(331));
  assert.match(receipt.parser_sha256, /^[0-9a-f]{64}$/);
  assert.equal(Object.hasOwn(receipt, "instruments"), false);
});
test("zero configured rules and zero alerts are a valid public snapshot", async () => {
  const v = sample();
  v.rules = [];
  v.alerts = [];
  assert.equal((await admit(v)).receipt.rule_count, 0);
});
for (const [label, change] of Object.entries({
  extra_top: (v) => {
    v.private = true;
  },
  extra_quote: (v) => {
    v.instruments[0].account = "private";
  },
  extra_rule: (v) => {
    v.rules[0].secret = "private";
  },
  extra_alert: (v) => {
    v.alerts[0].rule_snapshot = {};
  },
  float_price: (v) => {
    v.instruments[0].last_price = 10.25;
  },
  negative_price: (v) => {
    v.instruments[0].last_price = "-1";
  },
  long_decimal: (v) => {
    v.rules[0].threshold = "10.000000001";
  },
  invalid_utc: (v) => {
    v.checked_at = "2026-12-07T02:00:02+08:00";
  },
  new_cadence: (v) => {
    v.collection_interval_seconds = 60;
  },
  renewed_snapshot: (v) => {
    v.snapshot_expires_at = at(332);
  },
  renewed_alert: (v) => {
    v.alerts[0].valid_until = at(181);
  },
  disabled_active: (v) => {
    v.rules[0].enabled = false;
  },
  version_mismatch: (v) => {
    v.rules[0].version = 2;
  },
  source_mismatch: (v) => {
    v.alerts[0].source_id = "other";
  },
  threshold_side: (v) => {
    v.instruments[0].last_price = "9.000";
  },
  duplicate_identity: (v) => {
    v.instruments.push(structuredClone(v.instruments[0]));
  },
  synthetic_identity: (v) => {
    for (const family of [v.instruments, v.rules, v.alerts])
      family.forEach((r) => {
        r.instrument_id = "TEST:QUOTE";
      });
  },
}))
  test(`public admission rejects ${label}`, async () => {
    const v = sample();
    change(v);
    await assert.rejects(admit(v));
  });
for (const raw of [
  '{"x":1,"x":2}',
  '{"x":{"a":1,"\\u0061":2}}',
  '{"x":[{"a":1,"a":2}]}',
  "NaN",
  "{} {}",
])
  test(`strict raw JSON rejects ${raw}`, () =>
    assert.throws(() => strictPublicJson(Buffer.from(raw))));
test("strict JSON handles escaped punctuation and rejects invalid UTF-8 and depth/cap", () => {
  assert.deepEqual(
    strictPublicJson(Buffer.from('{"a":["x\\\"}:",true,null,1]}')),
    { a: ['x"}:', true, null, 1] },
  );
  assert.throws(() => strictPublicJson(Buffer.from([0xff])));
  assert.throws(() => strictPublicJson(Buffer.alloc(1024 * 1024 + 1, 32)));
  assert.throws(() =>
    strictPublicJson(Buffer.from("[".repeat(65) + "0" + "]".repeat(65))),
  );
});
test("CLI help is inert and stdin produces one closed receipt without body", async () => {
  let output = "";
  const sink = new Writable({
    write(chunk, _encoding, done) {
      output += chunk;
      done();
    },
  });
  assert.equal(
    await main(
      ["--help"],
      {
        [Symbol.asyncIterator]() {
          assert.fail("Help read stdin");
        },
      },
      sink,
    ),
    0,
  );
  output = "";
  assert.equal(
    await main(
      ["--stdin", "--require-v2"],
      Readable.from([Buffer.from(JSON.stringify(sample()))]),
      sink,
    ),
    0,
  );
  assert.equal(output.trim().split("\n").length, 1);
  assert.equal(JSON.parse(output).contract, "public-monitor-admission/v1");
  assert.ok(!output.includes("Synthetic"));
});
