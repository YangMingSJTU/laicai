/** Synthetic pure verifier checks only. No browser, server, source or publication. */
import assert from "node:assert/strict";
import path from "node:path";
import test from "node:test";
import { fileURLToPath } from "node:url";
import {
  argumentsFrom,
  assertAnonymousRequest,
  assertConfiguredMonitor,
} from "./verify_public_monitor_live_browser.mjs";
import { productionPublicParser } from "./public_monitor_contract.mjs";

const parser = await productionPublicParser();
const ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..");
const base = Date.parse("2026-12-07T02:00:00Z");
const at = (s) => new Date(base + s * 1000).toISOString();
const eventId = "a".repeat(64);
const options = () => ({
  state: "snapshot",
  sourceId: "fixture-browser-only",
  instruments: ["ETF:SH.510300"],
  events: [],
  eventState: null,
});
function sample() {
  const rule = {
    id: "00000000-0000-4000-8000-000000000001",
    version: 1,
    instrument_id: "ETF:SH.510300",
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
    source_id: "fixture-browser-only",
    last_error_code: null,
    instruments: [
      {
        instrument_id: rule.instrument_id,
        name: "Synthetic TEST fixture, never published",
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
        id: eventId,
        rule_id: rule.id,
        instrument_id: rule.instrument_id,
        name: "Synthetic TEST fixture, never published",
        side: "buy",
        direction: "cross_above",
        threshold: rule.threshold,
        price: "10.25000000",
        triggered_at: at(1),
        quote_at: at(0),
        valid_until: at(180),
        source_id: "fixture-browser-only",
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
const check = (v, o = options(), seconds = 3) =>
  assertConfiguredMonitor(
    Buffer.from(JSON.stringify(v)),
    o,
    base + seconds * 1000,
    parser,
  );

test("fresh display is admitted without forcing any rules or candidate", async () => {
  const v = sample();
  v.rules = [];
  v.alerts = [];
  const result = await check(v);
  assert.equal(result.source_quote_fresh_at_observation, true);
  assert.equal(result.snapshot.rules.length, 0);
});
test("closed mode admits null prices and original old quote clocks without claiming fresh prices", async () => {
  const v = sample();
  v.alerts = [];
  v.rules = [];
  v.fresh_until = null;
  v.snapshot_expires_at = null;
  Object.assign(v.instruments[0], {
    availability: "closed",
    last_price: null,
    previous_close: null,
    quote_at: at(-3600),
    received_at: at(-3599),
    fresh_until: at(-3420),
    reason: "MARKET_CLOSED",
  });
  const result = await check(v, { ...options(), state: "closed" });
  assert.equal(result.source_quote_fresh_at_observation, false);
  assert.equal(result.snapshot.instruments[0].quote_at, at(-3600));
});
test("a retained 240-second snapshot is display evidence rather than a fresh quote", async () => {
  const v = sample();
  v.checked_at = at(240);
  v.alerts[0].active = false;
  const result = await check(v, options(), 241);
  assert.equal(result.source_quote_fresh_at_observation, false);
});
test("explicit current candidate selection is optional and must still be active before its original deadline", async () => {
  const o = { ...options(), events: [eventId], eventState: "active" };
  assert.equal((await check(sample(), o)).snapshot.alerts[0].active, true);
  await assert.rejects(check(sample(), o, 180));
});
test("expired selection keeps all original fields and refuses renewed deadline/name", async () => {
  const v = sample();
  const prior = structuredClone(v.alerts[0]);
  v.checked_at = at(181);
  v.alerts[0].active = false;
  const o = {
    ...options(),
    events: [eventId],
    eventState: "expired",
    priorEvents: new Map([[eventId, prior]]),
  };
  await check(v, o, 182);
  v.alerts[0].name = "Changed history";
  await assert.rejects(check(v, o, 182));
});
for (const [label, change, o, seconds] of [
  [
    "wrong source",
    (v) => {
      v.source_id = "other";
      v.alerts = [];
    },
    options(),
    3,
  ],
  [
    "undeclared instrument",
    (_v) => {},
    { ...options(), instruments: ["STOCK:SH.600519"] },
    3,
  ],
  ["past snapshot deadline", (_v) => {}, options(), 332],
  [
    "future checked clock",
    (v) => {
      v.checked_at = at(4);
    },
    options(),
    3,
  ],
  [
    "missing expected event",
    (_v) => {},
    { ...options(), events: ["d".repeat(64)], eventState: "active" },
    3,
  ],
  [
    "closed claim for valued snapshot",
    (_v) => {},
    { ...options(), state: "closed" },
    3,
  ],
])
  test(`real stage rejects ${label}`, async () => {
    const v = sample();
    change(v);
    await assert.rejects(check(v, o, seconds));
  });

const args = () => [
  "--publication",
  path.join(ROOT, ".local/unused-manifest.json"),
  "--public-ip",
  "103.84.155.217",
  "--output",
  path.join(ROOT, "artifacts/unused-public-verifier"),
  "--expected-state",
  "closed",
  "--expected-source-id",
  "tencent-local-monitor-v1",
  "--expected-instruments",
  "ETF:SH.510300,STOCK:SH.600519",
];
test("closed arguments default to observed normal browser transport and do not require candidates", () => {
  const value = argumentsFrom(args());
  assert.equal(value.state, "closed");
  assert.equal(value.transport, "normal-browser");
  assert.deepEqual(value.events, []);
  assert.equal(argumentsFrom(["--help"]), null);
});
for (const [label, mutate] of [
  ["duplicate option", (a) => a.push("--expected-state", "closed")],
  [
    "synthetic identity",
    (a) => {
      a[a.length - 1] = "TEST:QUOTE";
    },
  ],
  [
    "duplicate identity",
    (a) => {
      a[a.length - 1] = "ETF:SH.510300,ETF:SH.510300";
    },
  ],
  [
    "private public-IP claim",
    (a) => {
      a[3] = "127.0.0.1";
    },
  ],
  [
    "expired without prior",
    (a) => a.push("--expected-events", eventId, "--event-state", "expired"),
  ],
  [
    "prior without events",
    (a) => a.push("--prior-proof", path.join(ROOT, "unused.json")),
  ],
])
  test(`arguments reject ${label}`, () => {
    const a = args();
    mutate(a);
    assert.throws(() => argumentsFrom(a));
  });

const request = () => ({
  url: "https://legion2022.tail01ae2e.ts.net/api/v1/monitor",
  method: "GET",
  headers: [{ name: "Accept", value: "application/json" }],
});
test("anonymous exact monitor GET is admitted", () =>
  assertAnonymousRequest(request()));
for (const name of ["Cookie", "Authorization", "X-Laicai-Csrf"])
  test(`request rejects ${name}`, () => {
    const r = request();
    r.headers.push({ name, value: "private" });
    assert.throws(() => assertAnonymousRequest(r));
  });
for (const [label, change] of [
  [
    "POST",
    (r) => {
      r.method = "POST";
    },
  ],
  [
    "private route",
    (r) => {
      r.url = "https://legion2022.tail01ae2e.ts.net/api/v1/runtime";
    },
  ],
  [
    "query auth",
    (r) => {
      r.url += "?token=private";
    },
  ],
  [
    "foreign origin",
    (r) => {
      r.url = "https://foreign.invalid/api/v1/monitor";
    },
  ],
])
  test(`request rejects ${label}`, () => {
    const r = request();
    change(r);
    assert.throws(() => assertAnonymousRequest(r));
  });
