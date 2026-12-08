/** Pure boundary tests with synthetic TEST identities. Never sent to a browser/API. */
import assert from "node:assert/strict";
import { createHash } from "node:crypto";
import { mkdtemp, rmdir, unlink, writeFile } from "node:fs/promises";
import { tmpdir } from "node:os";
import path from "node:path";
import test from "node:test";
import {
  argumentsFrom,
  validateManifest,
  loadStage,
  assertFresh,
  assertFactClocks,
  assertPriorCandidate,
  assertStageSnapshot,
} from "./verify_live_monitor_stage_browser.mjs";
import { productionParser } from "./verify_local_real_monitor_browser.mjs";

const { parse } = await productionParser();
const base = Date.parse("2026-12-07T02:00:00Z");
const at = (seconds) => new Date(base + seconds * 1000).toISOString();
function sample() {
  return {
    contract: "intraday-monitor/v2",
    checked_at: at(2),
    quote_status: "ready",
    fresh_until: at(180),
    poll_interval_seconds: 60,
    source_id: "TEST-stage-source",
    last_error_code: null,
    instruments: [
      {
        instrument_id: "TEST:STAGE",
        name: "Synthetic TEST stage",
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
    rules: [
      {
        id: "00000000-0000-4000-8000-000000000001",
        version: 1,
        instrument_id: "TEST:STAGE",
        side: "buy",
        direction: "cross_above",
        threshold: "10.00000000",
        enabled: true,
        created_at: at(-60),
        updated_at: at(-60),
      },
    ],
    alerts: [
      {
        id: "a".repeat(64),
        rule_id: "00000000-0000-4000-8000-000000000001",
        instrument_id: "TEST:STAGE",
        name: "Synthetic TEST stage",
        side: "buy",
        direction: "cross_above",
        threshold: "10.00000000",
        price: "10.25000000",
        triggered_at: at(1),
        quote_at: at(0),
        valid_until: at(180),
        source_id: "TEST-stage-source",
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
function stage(snapshot = sample(), phase = "candidate") {
  return {
    value: {
      stage: phase,
      run_id: "1".repeat(32),
      local_url: "http://127.0.0.1:19451",
      expected_source_id: snapshot.source_id,
      expected_instrument_ids: snapshot.instruments.map(
        (item) => item.instrument_id,
      ),
      event_ids: phase === "fresh" ? [] : [snapshot.alerts[0].id],
    },
    snapshot,
  };
}
function expired() {
  const value = sample();
  value.checked_at = at(181);
  value.alerts[0].active = false;
  return value;
}
function manifest() {
  // Identity-only metadata; this is not a synthetic real-market quote body.
  return {
    contract: "tencent-live-browser-stage/v1",
    stage: "fresh",
    run_id: "1".repeat(32),
    local_url: "http://127.0.0.1:19451",
    snapshot_file: path.resolve("unused-reference.body"),
    snapshot_sha256: "a".repeat(64),
    expected_source_id: "tencent-local-monitor-v1",
    event_ids: [],
    expected_instrument_ids: ["STOCK:SH.600519", "ETF:SH.510300"],
    created_at: at(2),
  };
}

test("accepts fresh TEST boundary data without changing original decimal strings or clocks", () => {
  const value = sample();
  const original = JSON.stringify(value);
  parse(value);
  assertFresh(value, base + 2000);
  assertStageSnapshot(value, stage(value), base + 2000);
  assert.equal(JSON.stringify(value), original);
});
test("does not call a readable 180-330 second history snapshot fresh", () => {
  const value = expired();
  value.checked_at = at(240);
  parse(value);
  assert.throws(() => assertFresh(value, base + 240000));
});
test("rejects future clocks without adding clock skew tolerance", () => {
  const value = sample();
  value.checked_at = at(4);
  parse(value);
  assert.throws(() => assertFresh(value, base + 2000));
});
test("binds the exact saved event instead of another or renewed candidate", () => {
  const original = stage();
  for (const edit of [
    (value) => {
      value.alerts[0].id = "d".repeat(64);
    },
    (value) => {
      value.alerts[0].price = "10.3";
    },
    (value) => {
      value.alerts[0].valid_until = at(179);
    },
    (value) => {
      value.alerts[0].quote_id = "e".repeat(64);
    },
    (value) => {
      value.rules[0].threshold = "10.1";
    },
  ]) {
    const value = sample();
    edit(value);
    assert.throws(() => assertStageSnapshot(value, original, base + 2000));
  }
});
test("does not keep an active candidate past its original wall-clock deadline", () => {
  const value = sample();
  assert.throws(() => assertStageSnapshot(value, stage(value), base + 180000));
});
test("admits an actually expired event while the original historical quote is still readable", () => {
  const value = expired();
  parse(value);
  assertPriorCandidate(stage(value, "expired"), stage());
  assertStageSnapshot(value, stage(value, "expired"), base + 181000);
});
test("rejects premature expiry and expiry references from a different run or renewed deadline", () => {
  const tooSoon = expired();
  tooSoon.checked_at = at(179);
  assert.throws(() =>
    assertStageSnapshot(tooSoon, stage(tooSoon, "expired"), base + 179000),
  );
  const value = stage(expired(), "expired");
  value.value.run_id = "2".repeat(32);
  assert.throws(() => assertPriorCandidate(value, stage()));
  const renewed = stage(expired(), "expired");
  renewed.snapshot.alerts[0].valid_until = at(181);
  assert.throws(() => assertPriorCandidate(renewed, stage()));
});
test("accepts a natural history-bearing source failure with all quotes and current alerts withdrawn", () => {
  const value = expired();
  value.checked_at = at(302);
  value.availability = "unavailable";
  value.quote_status = "unavailable";
  value.last_error_code = "INTRADAY_SOURCE_UNAVAILABLE";
  value.fresh_until = null;
  value.next_expected_check_at = at(601);
  Object.assign(value.instruments[0], {
    availability: "unavailable",
    last_price: null,
    previous_close: null,
    reason: "INTRADAY_UNAVAILABLE",
  });
  parse(value);
  assertPriorCandidate(stage(value, "expired"), stage());
  assertStageSnapshot(value, stage(value, "expired"), base + 302000);
  const renewed = structuredClone(value);
  renewed.instruments[0].last_price = "10.25000000";
  assert.throws(() =>
    assertStageSnapshot(renewed, stage(value, "expired"), base + 302000),
  );
});
test("accepts the fixed-deadline withdrawal shape without reviving prices or active events", () => {
  const value = expired();
  value.checked_at = at(332);
  value.availability = "overdue";
  value.quote_status = "stale";
  value.fresh_until = null;
  Object.assign(value.instruments[0], {
    availability: "stale",
    last_price: null,
    previous_close: null,
    reason: "INTRADAY_STALE",
  });
  parse(value);
  assertStageSnapshot(value, stage(value, "expired"), base + 332000);
  const active = structuredClone(value);
  active.alerts[0].active = true;
  assert.throws(() =>
    assertStageSnapshot(active, stage(value, "expired"), base + 332000),
  );
});
test("repeated facts never gain a new receipt or fixed deadline", () => {
  const before = sample();
  const after = sample();
  after.checked_at = at(3);
  assertFactClocks(before, after);
  for (const field of ["received_at", "snapshot_expires_at"]) {
    const value = structuredClone(after);
    value.instruments[0][field] = at(400);
    assert.throws(() => assertFactClocks(before, value));
  }
  const price = structuredClone(after);
  price.instruments[0].last_price = "10.3";
  assert.throws(() => assertFactClocks(before, price));
});
test("a failed natural attempt may advance its plan but cannot renew retained facts", () => {
  const before = expired();
  before.availability = "unavailable";
  before.next_expected_check_at = at(601);
  const after = structuredClone(before);
  after.checked_at = at(602);
  after.next_expected_check_at = at(901);
  assertFactClocks(before, after);
  after.instruments[0].snapshot_expires_at = at(931);
  assert.throws(() => assertFactClocks(before, after));
});
test("manifest metadata is closed and cannot use synthetic identities or wrong stages as live evidence", () => {
  const value = manifest();
  assert.equal(validateManifest(value), value);
  for (const edit of [
    (v) => {
      v.extra = true;
    },
    (v) => {
      v.run_id = "bad";
    },
    (v) => {
      v.local_url = "https://example.com";
    },
    (v) => {
      v.local_url += "/private";
    },
    (v) => {
      v.expected_source_id = "other-source";
    },
    (v) => {
      v.expected_instrument_ids = ["TEST:STAGE"];
    },
    (v) => {
      v.expected_instrument_ids = [];
    },
    (v) => {
      v.expected_instrument_ids.push(v.expected_instrument_ids[0]);
    },
    (v) => {
      v.event_ids = ["a".repeat(64)];
    },
    (v) => {
      v.stage = "candidate";
    },
    (v) => {
      v.created_at = "2026-02-30T02:00:00Z";
    },
    (v) => {
      v.snapshot_sha256 = "bad";
    },
    (v) => {
      v.snapshot_file = "relative.body";
    },
  ]) {
    const bad = structuredClone(value);
    edit(bad);
    assert.throws(() => validateManifest(bad));
  }
  for (const key of Object.keys(value)) {
    const bad = structuredClone(value);
    delete bad[key];
    assert.throws(() => validateManifest(bad));
  }
});
test("rejects reference bytes that do not match their original digest before parsing them", async (t) => {
  const directory = await mkdtemp(
    path.join(tmpdir(), "laicai-stage-boundary-"),
  );
  const body = path.join(directory, "reference.body");
  const file = path.join(directory, "stage.json");
  t.after(async () => {
    for (const entry of [body, file]) {
      assert.equal(path.dirname(path.resolve(entry)), path.resolve(directory));
      await unlink(entry);
    }
    await rmdir(directory);
  });
  await writeFile(body, "not an admitted snapshot");
  const value = manifest();
  value.snapshot_file = body;
  await writeFile(file, JSON.stringify(value));
  let parsed = false;
  await assert.rejects(() =>
    loadStage(file, () => {
      parsed = true;
    }),
  );
  assert.equal(parsed, false);
  value.snapshot_sha256 = createHash("sha256")
    .update("not an admitted snapshot")
    .digest("hex");
  await writeFile(file, JSON.stringify(value));
  await assert.rejects(() => loadStage(file, parse));
});
test("CLI only accepts explicit absolute local evidence paths and a fresh artifact target", () => {
  const args = [
    "--manifest",
    path.resolve("stage.json"),
    "--output",
    path.resolve("artifacts/offline-stage-unused"),
    "--static-dir",
    path.resolve("unused-build"),
  ];
  assert.equal(argumentsFrom(args).prior, null);
  assert.equal(argumentsFrom(["--help"]), null);
  assert.throws(() => argumentsFrom([...args, "--url", "http://127.0.0.1:1"]));
  assert.throws(() =>
    argumentsFrom([...args, "--manifest", path.resolve("stage.json")]),
  );
  assert.throws(() =>
    argumentsFrom(["--manifest", "relative.json", ...args.slice(2)]),
  );
  const outside = [...args];
  outside[3] = path.resolve(".local/not-browser-evidence");
  assert.throws(() => argumentsFrom(outside));
});
