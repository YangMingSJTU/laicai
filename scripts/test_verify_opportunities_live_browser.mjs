/** Pure closed fixtures only. No browser, source, publication or actual finance data. */
import assert from "node:assert/strict";
import test from "node:test";
import { resolve } from "node:path";
import { fileURLToPath } from "node:url";
import {
  argumentsFrom,
  assertPublication,
  assertAnonymousRequest,
  productionOpportunitiesParser,
  admitOpportunities,
  admitMonitor,
  frozenRecommendation,
  assertFrozenRecommendation,
  assertFrozenHistoryItem,
} from "./verify_opportunities_live_browser.mjs";
import { productionPublicParser } from "./public_monitor_contract.mjs";

const ROOT = resolve(fileURLToPath(new URL("..", import.meta.url)));
const base = Date.parse("2026-12-08T02:00:00Z");
const at = (s) => new Date(base + s * 1000).toISOString();
const ids = [
  "STOCK:SH.601288",
  "STOCK:SH.601398",
  "STOCK:SH.601988",
  "STOCK:SH.601668",
  "STOCK:SH.600900",
];
const options = {
  analysisId: "a".repeat(64),
  candidates: ids,
  instruments: ["STOCK:SH.600519", "ETF:SH.510300", ...ids],
  expectedState: null,
};
const parser = await productionOpportunitiesParser();
const monitorParser = await productionPublicParser();
const encode = (value) => Buffer.from(JSON.stringify(value));

function opportunities() {
  return {
    contract: "opportunities/v1",
    checked_at: at(1),
    status: "ready",
    reason_code: null,
    analysis: {
      id: options.analysisId,
      as_of: "2026-12-07",
      created_at: at(-60),
      valid_until: at(3600),
      universe_id: "sse50",
      universe_version: "2026-12-07",
      strategy_id: "trend-pullback/v1",
      input_hash: "b".repeat(64),
      public_eligible: true,
      coverage: {
        universe_count: 50,
        evaluated_count: 50,
        eligible_count: 5,
        insufficient_count: 0,
        excluded_count: 45,
      },
    },
    candidates: ids.map((id, i) => ({
      id: String(i + 1).repeat(64),
      instrument_id: id,
      name: `纯夹具候选${i + 1}`,
      rank: i + 1,
      reference_close: "10.25",
      entry_low: "9.8",
      entry_high: "10.2",
      invalidation_below: "9.1",
      metrics: {
        ma20: "9.95",
        ma60: "9.5",
        return20: "0.04",
        return60: "0.08",
        volatility20: "0.02",
        max_drawdown60: "0.03",
        average_amount20: "100000000",
      },
      reasons: ["TREND_ABOVE_MA60"],
      risk_flags: ["RULE_BASED_NOT_PROBABILITY"],
      state: "waiting_quote",
      state_reason: "QUOTE_UNAVAILABLE",
      quote: null,
      state_valid_until: null,
    })),
  };
}
function monitor() {
  return {
    contract: "intraday-monitor/v3",
    checked_at: at(2),
    quote_status: "ready",
    fresh_until: at(180),
    poll_interval_seconds: 60,
    source_id: "tencent-local-monitor-v1",
    last_error_code: null,
    rules: [],
    alerts: [],
    alert_limit: 50,
    has_more_alerts: false,
    collection_interval_seconds: 300,
    time_policy: "five-minute-snapshot-skew60/v1",
    max_future_skew_seconds: 60,
    last_success_at: at(1),
    next_expected_check_at: at(301),
    snapshot_expires_at: at(331),
    availability: "scheduled",
    instruments: options.instruments.map((id) => ({
      instrument_id: id,
      name: "纯夹具证券",
      last_price: "10.100",
      previous_close: "10.000",
      quote_at: at(0),
      received_at: at(1),
      fresh_until: at(180),
      snapshot_expires_at: at(331),
      availability: "snapshot",
      reason: null,
      clock_policy: "source-clock-skew-60s/v1",
      last_known_quote: null,
    })),
  };
}

test("entry is inert on help and requires an exact real five-candidate intent", () => {
  assert.equal(argumentsFrom(["--help"]), null);
  const args = [
    "--publication",
    resolve(ROOT, ".local/original/publication.json"),
    "--output",
    resolve(ROOT, "artifacts/new-live-opportunities"),
    "--expected-analysis-id",
    options.analysisId,
    "--expected-candidates",
    ids.join(","),
  ];
  assert.deepEqual(argumentsFrom(args).instruments, options.instruments);
  assert.equal(argumentsFrom(args).expectedState, null);
  for (const state of ["closed", "snapshot", "history"])
    assert.equal(
      argumentsFrom([...args, "--expected-state", state]).expectedState,
      state,
    );
  for (const extra of [
    ["--public-ip", "1.2.3.4"],
    ["--expected-state", "ready"],
    ["--url", "http://localhost/"],
  ])
    assert.throws(() => argumentsFrom([...args, ...extra]));
  assert.throws(() =>
    argumentsFrom([...args, "--output", resolve(ROOT, "artifacts/other")]),
  );
  assert.throws(() =>
    argumentsFrom(
      args.map((v) => (v === ids.join(",") ? ids.slice(0, 4).join(",") : v)),
    ),
  );
  assert.throws(() =>
    argumentsFrom(
      args.map((v) =>
        v === ids.join(",") ? ["TEST:SH.600001", ...ids.slice(1)].join(",") : v,
      ),
    ),
  );
});

test("publication must bind pushed original static paths and the real fixed origins", () => {
  const value = {
    contract: "public-pages-publication/v1",
    api_origin: "https://legion2022.tail01ae2e.ts.net",
    pages_url: "https://yangmingsjtu.github.io/laicai/",
    status: "pages_configured_deployment_pending",
    commit: "a".repeat(40),
    files: {
      "index.html": "a".repeat(64),
      "public-monitor-config.json": "b".repeat(64),
      "assets/main.js": "c".repeat(64),
      "assets/main.css": "d".repeat(64),
    },
  };
  assert.equal(assertPublication(value), value);
  for (const change of [
    { status: "built_only" },
    { commit: null },
    { api_origin: "http://127.0.0.1:8064" },
    { files: { ...value.files, "../secret.txt": "a".repeat(64) } },
  ])
    assert.throws(() => assertPublication({ ...value, ...change }));
});

test("browser requests are GET-only and cannot contact Ollama private API or authenticated paths", () => {
  const value = {
    url: "https://legion2022.tail01ae2e.ts.net/api/v1/opportunities/history",
    method: "GET",
    headers: [{ name: "Accept", value: "application/json" }],
  };
  assertAnonymousRequest(value);
  for (const change of [
    { method: "POST" },
    { url: "http://127.0.0.1:11434/api/tags" },
    { url: "https://legion2022.tail01ae2e.ts.net/api/v1/runtime" },
    { url: value.url + "?secret=x" },
    { headers: [{ name: "Authorization", value: "fixture" }] },
    { headers: [{ name: "Cookie", value: "fixture" }] },
  ])
    assert.throws(() => assertAnonymousRequest({ ...value, ...change }));
});

test("original real identity membership and waiting state do not require a satisfied entry", () => {
  const value = admitOpportunities(
    encode(opportunities()),
    options,
    parser,
    base + 2000,
  );
  assert.equal(value.candidates.length, 5);
  assert.ok(
    value.candidates.every(
      (item) => item.state === "waiting_quote" && item.quote === null,
    ),
  );
});

for (const [name, mutate] of [
  [
    "wrong analysis",
    (v) => {
      v.analysis.id = "f".repeat(64);
    },
  ],
  [
    "test member",
    (v) => {
      v.candidates[0].instrument_id = "TEST:SH.601288";
    },
  ],
  [
    "nonpublic review",
    (v) => {
      v.analysis.public_eligible = false;
    },
  ],
  [
    "non-SSE50 scope",
    (v) => {
      v.analysis.universe_id = "other";
    },
  ],
  [
    "future checked time",
    (v) => {
      v.checked_at = at(3);
    },
  ],
  [
    "missing candidate",
    (v) => {
      v.candidates.pop();
    },
  ],
  [
    "private leak",
    (v) => {
      v.private_path = "fixture";
    },
  ],
])
  test(`opportunity admission rejects ${name}`, () => {
    const value = opportunities();
    mutate(value);
    assert.throws(() =>
      admitOpportunities(encode(value), options, parser, base + 2000),
    );
  });

test("expired recommendation is retained as expired evidence without inventing a current entry", () => {
  const value = opportunities();
  value.status = "expired";
  value.reason_code = "ANALYSIS_EXPIRED";
  value.analysis.valid_until = at(0);
  value.candidates.forEach((item) => {
    item.state = "expired";
    item.state_reason = "ANALYSIS_EXPIRED";
  });
  assert.equal(
    admitOpportunities(encode(value), options, parser, base + 2000).status,
    "expired",
  );
});

test("a former ready analysis cannot outlive its actual observation deadline even in quote history mode", () => {
  const value = opportunities();
  assert.throws(() =>
    admitOpportunities(
      encode(value),
      { ...options, expectedState: "history" },
      parser,
      base + 3600000,
    ),
  );
  assert.throws(() =>
    admitOpportunities(encode(value), options, parser, base + 3600001),
  );
});

test("current entry qualification cannot survive a delayed response past its original quote deadline", () => {
  const value = opportunities();
  value.candidates[0] = {
    ...value.candidates[0],
    state: "entry_condition_met",
    state_reason: "ENTRY_BAND_REACHED",
    quote: {
      price: "10.1",
      quote_at: at(0),
      received_at: at(1),
      fresh_until: at(180),
      snapshot_expires_at: at(331),
      source_id: "tencent-local-monitor-v1",
      clock_policy: "source-clock-skew-60s/v1",
    },
    state_valid_until: at(180),
  };
  assert.equal(
    admitOpportunities(encode(value), options, parser, base + 2000)
      .candidates[0].state,
    "entry_condition_met",
  );
  assert.throws(() =>
    admitOpportunities(encode(value), options, parser, base + 180000),
  );
});

for (const [field, change] of [
  [
    "input_hash",
    (v) => {
      v.analysis.input_hash = "e".repeat(64);
    },
  ],
  [
    "coverage",
    (v) => {
      v.analysis.coverage.eligible_count = 6;
      v.analysis.coverage.excluded_count = 44;
    },
  ],
  [
    "entry_low",
    (v) => {
      v.candidates[0].entry_low = "9.7";
    },
  ],
  [
    "metric",
    (v) => {
      v.candidates[0].metrics.ma20 = "9.96";
    },
  ],
  [
    "reason",
    (v) => {
      v.candidates[0].reasons = ["MA20_ABOVE_MA60"];
    },
  ],
  [
    "risk",
    (v) => {
      v.candidates[0].risk_flags = ["UNADJUSTED_PRICES"];
    },
  ],
  [
    "name",
    (v) => {
      v.candidates[0].name = "变更后的候选";
    },
  ],
])
  test(`same-id well-formed history cannot alter frozen ${field}`, () => {
    const original = frozenRecommendation(opportunities());
    const value = opportunities();
    change(value);
    const admitted = admitOpportunities(
      encode(value),
      options,
      parser,
      base + 2000,
    );
    assert.throws(() => assertFrozenRecommendation(admitted, original));
  });

test("history summary binds all original analysis fields and count while dynamic states may change", () => {
  const value = opportunities();
  const original = frozenRecommendation(value);
  const item = { ...value.analysis, candidate_count: 5 };
  assertFrozenHistoryItem(item, original);
  assert.throws(() =>
    assertFrozenHistoryItem({ ...item, input_hash: "e".repeat(64) }, original),
  );
  assert.throws(() =>
    assertFrozenHistoryItem({ ...item, candidate_count: 4 }, original),
  );
  value.checked_at = at(2);
  value.candidates[0].state = "invalidated";
  value.candidates[0].state_reason = "PREVIOUS_INVALIDATION";
  assertFrozenRecommendation(
    admitOpportunities(encode(value), options, parser, base + 3000),
    original,
  );
});

test("snapshot freshness is independent of the 330 second display retention", async () => {
  const value = monitor();
  assert.equal(
    (
      await admitMonitor(
        encode(value),
        { ...options, expectedState: "snapshot" },
        monitorParser,
        base + 3000,
      )
    ).source_quote_fresh_at_observation,
    true,
  );
  assert.equal(
    (await admitMonitor(encode(value), options, monitorParser, base + 181000))
      .source_quote_fresh_at_observation,
    false,
  );
  await assert.rejects(
    admitMonitor(
      encode(value),
      { ...options, expectedState: "snapshot" },
      monitorParser,
      base + 181000,
    ),
  );
});

test("one valid stale row cannot pass seven-instrument snapshot coverage", async () => {
  const value = monitor();
  value.instruments[0] = {
    ...value.instruments[0],
    quote_at: at(-178),
    fresh_until: at(2),
    availability: "stale",
    last_price: null,
    previous_close: null,
    reason: "INTRADAY_SOURCE_STALE",
  };
  const observed = await admitMonitor(
    encode(value),
    options,
    monitorParser,
    base + 3000,
  );
  assert.equal(
    observed.snapshot.instruments.filter(
      (item) => item.availability === "snapshot",
    ).length,
    6,
  );
  assert.equal(observed.source_quote_fresh_at_observation, false);
  await assert.rejects(
    admitMonitor(
      encode(value),
      { ...options, expectedState: "snapshot" },
      monitorParser,
      base + 3000,
    ),
  );
});

test("closed quotes are not treated as fresh price observations", async () => {
  const value = monitor();
  value.fresh_until = null;
  value.instruments.forEach((item) => {
    item.availability = "closed";
    item.last_price = item.previous_close = null;
    item.reason = "INTRADAY_MARKET_CLOSED";
  });
  const result = await admitMonitor(
    encode(value),
    { ...options, expectedState: "closed" },
    monitorParser,
    base + 3000,
  );
  assert.equal(result.source_quote_fresh_at_observation, false);
  await assert.rejects(
    admitMonitor(
      encode(value),
      { ...options, expectedState: "snapshot" },
      monitorParser,
      base + 3000,
    ),
  );
});

test("history expectation requires admitted old evidence and withdrawn current prices", async () => {
  const value = monitor();
  value.quote_status = "unavailable";
  value.availability = "unavailable";
  value.last_error_code = "INTRADAY_SOURCE_UNAVAILABLE";
  value.fresh_until = null;
  for (const item of value.instruments) {
    item.last_known_quote = {
      price: item.last_price,
      previous_close: item.previous_close,
      quote_at: item.quote_at,
      received_at: item.received_at,
      source_id: value.source_id,
      clock_policy: item.clock_policy,
      fresh_until: item.fresh_until,
      snapshot_expires_at: item.snapshot_expires_at,
    };
    item.last_price = item.previous_close = null;
    item.availability = "unavailable";
    item.reason = "INTRADAY_SOURCE_UNAVAILABLE";
  }
  const result = await admitMonitor(
    encode(value),
    { ...options, expectedState: "history" },
    monitorParser,
    base + 3000,
  );
  assert.equal(result.source_quote_fresh_at_observation, false);
  value.instruments.forEach((item) => {
    item.last_known_quote = null;
  });
  await assert.rejects(
    admitMonitor(
      encode(value),
      { ...options, expectedState: "history" },
      monitorParser,
      base + 3000,
    ),
  );
});

test("bad source membership and modified business polling are never accepted", async () => {
  for (const mutate of [
    (v) => {
      v.instruments.pop();
    },
    (v) => {
      v.source_id = "efinance-eastmoney-local-v1";
    },
    (v) => {
      v.collection_interval_seconds = 60;
    },
    (v) => {
      v.poll_interval_seconds = 1;
    },
  ]) {
    const value = monitor();
    mutate(value);
    await assert.rejects(
      admitMonitor(encode(value), options, monitorParser, base + 3000),
    );
  }
});
