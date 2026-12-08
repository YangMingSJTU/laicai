import assert from "node:assert/strict";
import test from "node:test";
import { Readable, Writable } from "node:stream";
import { admitPublicMonitor } from "./public_monitor_contract.mjs";
import { main } from "./validate_public_monitor_snapshot.mjs";
import { assertConfiguredMonitor } from "./verify_public_monitor_live_browser.mjs";
import { skewSample } from "./public_monitor_v3_test_support.mjs";

const raw = (value) => Buffer.from(JSON.stringify(value));
test("explicit v3 admits original future clocks while v2 binding rejects it", async () => {
  const v = skewSample();
  const original = JSON.stringify(v);
  const a = await admitPublicMonitor(raw(v), { requireV3: true });
  assert.equal(a.receipt.monitor_contract, "intraday-monitor/v3");
  assert.equal(a.receipt.earliest_active_until, v.alerts[0].valid_until);
  assert.equal(JSON.stringify(a.snapshot), original);
  await assert.rejects(admitPublicMonitor(raw(v), { requireV2: true }));
  await assert.rejects(
    admitPublicMonitor(raw(v), { requireV2: true, requireV3: true }),
  );
});
test("stdin v3 option is closed and incompatible with old require-v2", async () => {
  const sink = new Writable({
    write(_chunk, _encoding, done) {
      done();
    },
  });
  assert.equal(
    await main(
      ["--stdin", "--require-v3"],
      Readable.from([raw(skewSample())]),
      sink,
    ),
    0,
  );
  await assert.rejects(
    main(["--stdin", "--require-v2"], Readable.from([raw(skewSample())]), sink),
  );
  await assert.rejects(
    main(
      ["--stdin", "--require-v2", "--require-v3"],
      Readable.from([raw(skewSample())]),
      sink,
    ),
  );
});
for (const [label, edit] of [
  [
    "more than 60 seconds",
    (v) => {
      v.instruments[0].quote_at = new Date(
        Date.parse(v.instruments[0].received_at) + 60001,
      ).toISOString();
    },
  ],
  [
    "legacy alert policy with a future quote",
    (v) => {
      v.alerts[0].time_policy = "five-minute-snapshot/v1";
    },
  ],
  [
    "extended deadline",
    (v) => {
      v.alerts[0].valid_until = new Date(
        Date.parse(v.alerts[0].quote_at) + 180000,
      ).toISOString();
    },
  ],
  [
    "denied history",
    (v) => {
      v.last_error_code = "INTRADAY_SOURCE_DENIED";
    },
  ],
])
  test("v3 rejects " + label, async () => {
    const v = skewSample();
    edit(v);
    await assert.rejects(admitPublicMonitor(raw(v), { requireV3: true }));
  });
test("v3 browser active admission uses original receipt without pretending future source time is current wall time", async () => {
  const v = skewSample();
  const result = await assertConfiguredMonitor(
    raw(v),
    {
      monitorContract: "intraday-monitor/v3",
      state: "snapshot",
      sourceId: v.source_id,
      instruments: [v.instruments[0].instrument_id],
      events: [v.alerts[0].id],
      eventState: "active",
    },
    Date.parse(v.checked_at) + 1000,
  );
  assert.equal(result.snapshot.alerts[0].quote_at, v.alerts[0].quote_at);
  assert.equal(result.source_quote_fresh_at_observation, true);
});
test("v3 browser history admission retains only separately marked prices without active candidates", async () => {
  const v = skewSample();
  v.availability = "unavailable";
  v.quote_status = "unavailable";
  v.last_error_code = "INTRADAY_SOURCE_CLOCK_INVALID";
  v.fresh_until = null;
  v.instruments[0].last_price = null;
  v.instruments[0].previous_close = null;
  v.instruments[0].availability = "unavailable";
  v.instruments[0].reason = "INTRADAY_UNAVAILABLE";
  v.alerts[0].active = false;
  const result = await assertConfiguredMonitor(
    raw(v),
    {
      monitorContract: "intraday-monitor/v3",
      state: "history",
      sourceId: v.source_id,
      instruments: [v.instruments[0].instrument_id],
      events: [],
    },
    Date.parse(v.checked_at) + 1000,
  );
  assert.equal(result.snapshot.instruments[0].last_known_quote.price, "11");
  assert.equal(result.source_quote_fresh_at_observation, false);
});
