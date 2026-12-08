/** Real Pages/Funnel browser reads only. No route, fixture, local HTTP service or database. */
import assert from "node:assert/strict";
import { createHash } from "node:crypto";
import { isIP } from "node:net";
import { mkdir, readFile, writeFile } from "node:fs/promises";
import { dirname, isAbsolute, relative, resolve } from "node:path";
import process from "node:process";
import { fileURLToPath } from "node:url";
import {
  chromium,
  expect,
} from "../frontend/node_modules/@playwright/test/index.mjs";

import {
  admitPublicMonitor,
  productionPublicParser,
  strictPublicJson,
} from "./public_monitor_contract.mjs";

const PAGES = "https://yangmingsjtu.github.io/laicai/";
const PAGES_ORIGIN = "https://yangmingsjtu.github.io";
const API_ORIGIN = "https://legion2022.tail01ae2e.ts.net";
const API = `${API_ORIGIN}/api/v1/monitor`;
const HOST = "legion2022.tail01ae2e.ts.net";
const ROOT = resolve(dirname(fileURLToPath(import.meta.url)), "..");
const hash = (bytes) => createHash("sha256").update(bytes).digest("hex");

const stamp = (value) =>
  value
    ? new Date(value).toLocaleString("zh-CN", {
        timeZone: "Asia/Shanghai",
        month: "2-digit",
        day: "2-digit",
        hour: "2-digit",
        minute: "2-digit",
        second: "2-digit",
        hour12: false,
      })
    : "尚无数据";
const realIdentity = (value) =>
  typeof value === "string" &&
  /^[A-Z][A-Z0-9_]{0,15}:[A-Za-z0-9._-]{1,47}$/.test(value) &&
  !/^(TEST|DEMO):/.test(value);
const immutableEvent = ({ active: _active, ...rest }) => rest;

export async function assertConfiguredMonitor(
  raw,
  options,
  observedAt,
  parser,
) {
  const { snapshot, receipt } = await admitPublicMonitor(raw, {
    requireV2: options.monitorContract !== "intraday-monitor/v3",
    requireV3: options.monitorContract === "intraday-monitor/v3",
    parser,
  });
  assert.equal(snapshot.source_id, options.sourceId);
  assert.deepEqual(
    snapshot.instruments.map((row) => row.instrument_id).sort(),
    [...options.instruments].sort(),
  );
  assert.ok(snapshot.instruments.length > 0);
  if (options.state === "history") {
    assert.equal(snapshot.contract, "intraday-monitor/v3");
    assert.ok(["unavailable", "overdue"].includes(snapshot.availability));
    assert.ok(["unavailable", "stale"].includes(snapshot.quote_status));
    assert.ok(
      snapshot.instruments.some((row) => row.last_known_quote !== null),
    );
    assert.ok(snapshot.alerts.every((row) => !row.active));
  } else {
    assert.equal(snapshot.quote_status, "ready");
    assert.equal(snapshot.availability, "scheduled");
  }
  assert.ok(
    Date.parse(snapshot.checked_at) <= observedAt,
    "Original checked_at cannot be in the observer's future",
  );
  const displayUntil =
    snapshot.snapshot_expires_at === null
      ? Date.parse(snapshot.last_success_at) + 330_000
      : Date.parse(snapshot.snapshot_expires_at);
  assert.ok(
    options.state === "history" || displayUntil > observedAt,
    "A past display deadline is not current data",
  );
  if (options.state === "closed") {
    assert.ok(
      snapshot.instruments.every(
        (row) =>
          row.availability === "closed" &&
          row.last_price === null &&
          row.previous_close === null,
      ),
    );
  } else if (options.state !== "history") {
    assert.equal(options.state, "snapshot");
    assert.ok(
      snapshot.instruments.some(
        (row) => row.availability === "snapshot" && row.last_price !== null,
      ),
    );
    for (const row of snapshot.instruments.filter(
      (item) => item.availability === "snapshot",
    ))
      assert.ok(Date.parse(row.snapshot_expires_at) > observedAt);
  }
  for (const id of options.events ?? []) {
    const event = snapshot.alerts.find((row) => row.id === id);
    assert.ok(event, "The declared actual event must exist");
    if (options.eventState === "active") {
      assert.equal(event.active, true);
      assert.ok(Date.parse(event.valid_until) > observedAt);
      if (event.time_policy === "five-minute-snapshot-skew60/v1") {
        assert.ok(Date.parse(event.triggered_at) <= observedAt);
        assert.ok(observedAt - Date.parse(event.triggered_at) < 180_000);
      } else {
        assert.ok(Date.parse(event.quote_at) <= observedAt);
        assert.ok(observedAt - Date.parse(event.quote_at) < 180_000);
      }
    } else {
      assert.equal(options.eventState, "expired");
      assert.equal(event.active, false);
      assert.ok(Date.parse(event.valid_until) <= observedAt);
      assert.deepEqual(
        immutableEvent(event),
        immutableEvent(options.priorEvents.get(id)),
        "Original candidate fields must not renew/change",
      );
    }
  }
  return {
    snapshot,
    receipt,
    source_quote_fresh_at_observation:
      options.state === "snapshot" &&
      snapshot.instruments
        .filter((row) => row.availability === "snapshot")
        .every((row) => Date.parse(row.fresh_until) > observedAt),
  };
}

export function assertAnonymousRequest(request) {
  const url = new URL(request.url);
  assert.equal(request.method, "GET");
  assert.ok([API_ORIGIN, PAGES_ORIGIN].includes(url.origin));
  assert.ok(Array.isArray(request.headers));
  if (url.origin === API_ORIGIN) {
    assert.equal(request.url, API);
    const names = request.headers.map((header) => header.name.toLowerCase());
    for (const name of ["cookie", "authorization", "x-laicai-csrf"])
      assert.ok(!names.includes(name));
  }
}

/** Stage-A presentation admission only; the caller first admits the original DTO. */
export async function assertStageAPublicUi(page, snapshot, options) {
  await expect(page.getByRole("status")).toHaveText(
    options.state === "closed"
      ? "当前为非交易时段"
      : options.state === "history"
        ? snapshot.availability === "unavailable"
          ? "最新价格采集未完成"
          : "已超过预计采集窗口"
        : "截至上次采集的价格快照",
  );
  const details = page.getByRole("button", { name: "数据详情", exact: true });
  if ((await details.getAttribute("aria-expanded")) !== "true")
    await details.click();
  await expect(page.locator('[data-monitor-field="last-success"]')).toHaveText(
    stamp(snapshot.last_success_at),
  );
  await expect(page.locator('[data-monitor-field="next-check"]')).toHaveText(
    stamp(snapshot.next_expected_check_at),
  );
  await expect(page.locator('[data-monitor-field="checked-at"]')).toHaveText(
    stamp(snapshot.checked_at),
  );
  await expect(page.locator("#public-data-details")).toContainText(
    "不触发采集",
  );
  await details.click();
  await expect(page.locator(".public-quotes-list > li")).toHaveCount(
    snapshot.instruments.length,
  );
  for (const item of snapshot.instruments) {
    const row = page.locator(`[data-instrument-id="${item.instrument_id}"]`);
    await expect(row).toHaveCount(1);
    await expect(row).toContainText(item.name);
    await expect(row).toContainText(stamp(item.quote_at));
    await expect(row.locator(".public-quote-price")).toContainText(
      item.last_price ?? item.last_known_quote?.price ?? "—",
    );
    if (item.last_price === null && item.last_known_quote) {
      await expect(row).toContainText("历史报价 · 当前未更新");
      await expect(row.locator(".public-quote-price")).toHaveAttribute(
        "data-price-kind",
        "historical",
      );
    }
    if (item.availability === "closed")
      await expect(row).toContainText("非交易时段");
  }
  for (const detail of await page.locator("details").all()) {
    if (!(await detail.getAttribute("open"))) {
      // Native open="" is truthy as an attribute presence, not as a JS string.
      if (!(await detail.evaluate((node) => node.open)))
        await detail.locator("summary").click();
    }
  }
  await expect(page.locator(".public-rules-list > li")).toHaveCount(
    snapshot.rules.length,
  );
  for (const rule of snapshot.rules) {
    const row = page.locator(`[data-rule-id="${rule.id}"]`);
    await expect(row).toHaveCount(1);
    await expect(row).toContainText(rule.instrument_id);
    await expect(row).toContainText(rule.threshold);
    await expect(row).toContainText(rule.enabled ? "已启用" : "已停用");
  }
  const more = page.getByRole("button", { name: /^展开其余/ });
  if (await more.count()) await more.click();
  await expect(page.locator(".public-events-list > li")).toHaveCount(
    snapshot.alerts.length,
  );
  for (const id of options.events) {
    const alert = snapshot.alerts.find((row) => row.id === id);
    assert.ok(alert);
    const row = page.locator(`[data-alert-id="${id}"]`);
    await expect(row).toHaveCount(1);
    await expect(row).toContainText(alert.name);
    await expect(row).toContainText(alert.threshold);
    await expect(row).toContainText(alert.price);
    const evidence = row.getByRole("button", { name: "查看依据", exact: true });
    if (await evidence.count()) await evidence.click();
    await expect(row).toContainText(stamp(alert.valid_until));
    await expect(row).toHaveAttribute(
      "data-active",
      options.eventState === "active" ? "true" : "false",
    );
  }
  await expect(
    page.getByRole("button", { name: "更新页面", exact: true }),
  ).toBeEnabled();
  assert.equal(await page.getByRole("textbox").count(), 0);
  assert.equal(await page.getByRole("combobox").count(), 0);
  assert.equal(
    await page
      .getByRole("button", {
        name: /登录|添加价格|设置价格|停用规则|启用规则|高级工具|账户管理|审计/,
      })
      .count(),
    0,
  );
  assert.equal(
    await page.evaluate(
      () => document.documentElement.scrollWidth <= innerWidth,
    ),
    true,
  );
}

async function loadPriorEvents(file, options, parser) {
  const raw = await readFile(file);
  assert.ok(raw.length <= 4 * 1024 * 1024);
  const proof = JSON.parse(raw.toString("utf8"));
  assert.equal(proof.contract, "public-monitor-live-pages-browser/v1");
  assert.equal(proof.status, "verified");
  assert.equal(proof.api_origin, API_ORIGIN);
  assert.equal(proof.expected_source_id, options.sourceId);
  assert.equal(proof.expected_event_state, "active");
  assert.deepEqual(
    [...proof.expected_event_ids].sort(),
    [...options.events].sort(),
  );
  for (const record of proof.responses.filter((row) => row.url === API)) {
    assert.equal(pathSafeBasename(record.body_file), record.body_file);
    const body = await readFile(resolve(file, "..", record.body_file));
    assert.equal(hash(body), record.body_sha256);
    assert.equal(body.length, record.body_bytes);
    const { snapshot } = await admitPublicMonitor(body, {
      requireV2: options.monitorContract !== "intraday-monitor/v3",
      requireV3: options.monitorContract === "intraday-monitor/v3",
      parser,
    });
    const selected = new Map(
      snapshot.alerts
        .filter((row) => options.events.includes(row.id))
        .map((row) => [row.id, row]),
    );
    if (
      selected.size === options.events.length &&
      [...selected.values()].every((row) => row.active)
    )
      return { raw, events: selected };
  }
  assert.fail(
    "No original active candidate body was collected by the prior verified browser",
  );
}
function pathSafeBasename(value) {
  assert.equal(typeof value, "string");
  assert.match(value, /^[A-Za-z0-9_.-]+\.body$/);
  return value;
}

export function argumentsFrom(argv) {
  if (argv.length === 1 && argv[0] === "--help") return null;
  const result = {};
  for (let i = 0; i < argv.length; i += 2) {
    const key = argv[i];
    assert.ok(
      [
        "--publication",
        "--public-ip",
        "--output",
        "--transport",
        "--independent-tcp-proof",
        "--expected-state",
        "--expected-contract",
        "--expected-source-id",
        "--expected-instruments",
        "--expected-events",
        "--event-state",
        "--prior-proof",
      ].includes(key) &&
        argv[i + 1] &&
        !Object.hasOwn(result, key),
      "Explicit publication, public IP and fresh output are required",
    );
    result[key] = argv[i + 1];
  }
  assert.ok(
    result["--publication"] && result["--public-ip"] && result["--output"],
  );
  const transport = result["--transport"] ?? "normal-browser";
  assert.ok(["forced-public-ip", "normal-browser"].includes(transport));
  const ip = result["--public-ip"];
  assert.equal(isIP(ip), 4, "This verifier pins an explicit public IPv4 only");
  const [a, b] = ip.split(".").map(Number);
  assert.ok(
    a > 0 &&
      a < 224 &&
      a !== 10 &&
      a !== 127 &&
      !(a === 100 && b >= 64 && b <= 127) &&
      !(a === 169 && b === 254) &&
      !(a === 172 && b >= 16 && b <= 31) &&
      !(a === 192 && b === 168),
    "A public address is required; tailnet and private addresses are rejected",
  );
  const output = resolve(result["--output"]);
  const inside = relative(resolve(ROOT, "artifacts"), output);
  assert.ok(
    inside && !inside.startsWith("..") && !isAbsolute(inside),
    "A fresh artifact directory inside artifacts is required",
  );
  assert.ok(
    ["snapshot", "closed", "history"].includes(result["--expected-state"]),
  );
  assert.match(
    result["--expected-source-id"] ?? "",
    /^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$/,
  );
  const instruments = (result["--expected-instruments"] ?? "").split(",");
  assert.ok(
    instruments.length > 0 &&
      instruments.length <= 32 &&
      instruments.every(realIdentity),
  );
  assert.equal(new Set(instruments).size, instruments.length);
  const events = result["--expected-events"]
    ? result["--expected-events"].split(",")
    : [];
  assert.ok(
    events.length <= 50 && events.every((id) => /^[0-9a-f]{64}$/.test(id)),
  );
  assert.equal(new Set(events).size, events.length);
  assert.equal(events.length > 0, !!result["--event-state"]);
  if (events.length)
    assert.ok(["active", "expired"].includes(result["--event-state"]));
  assert.equal(
    result["--event-state"] === "expired",
    !!result["--prior-proof"],
  );
  if (result["--prior-proof"]) assert.ok(isAbsolute(result["--prior-proof"]));
  assert.ok(
    ["intraday-monitor/v2", "intraday-monitor/v3"].includes(
      result["--expected-contract"] ?? "intraday-monitor/v2",
    ),
  );
  return {
    monitorContract: result["--expected-contract"] ?? "intraday-monitor/v2",
    state: result["--expected-state"],
    sourceId: result["--expected-source-id"],
    instruments,
    events,
    eventState: result["--event-state"] ?? null,
    priorProof: result["--prior-proof"] ?? null,
    publication: resolve(result["--publication"]),
    ip,
    output,
    transport,
    independentTcpProof: result["--independent-tcp-proof"]
      ? resolve(result["--independent-tcp-proof"])
      : null,
  };
}

export async function run(options) {
  const parser = await productionPublicParser();
  const prior = options.priorProof
    ? await loadPriorEvents(options.priorProof, options, parser)
    : null;
  options.priorEvents = prior?.events;
  const publicationBytes = await readFile(options.publication);
  const publication = strictPublicJson(publicationBytes);
  assert.equal(publication.contract, "public-pages-publication/v1");
  assert.equal(publication.api_origin, API_ORIGIN);
  assert.equal(publication.pages_url, PAGES);
  assert.ok(
    [
      "assets_pushed_pages_unconfirmed",
      "pages_configured_deployment_pending",
      "deployed",
      "published",
    ].includes(publication.status),
    "An original pushed-assets receipt and independently confirmed Pages deployment are required",
  );
  assert.match(publication.commit ?? "", /^[0-9a-f]{40}$/);
  assert.ok(publication.files && Object.keys(publication.files).length >= 4);
  for (const [name, digest] of Object.entries(publication.files)) {
    assert.ok(
      ["index.html", ".nojekyll", "public-monitor-config.json"].includes(
        name,
      ) ||
        /^assets\/[A-Za-z0-9_.-]+\.(?:js|css|svg|png|webp|woff2|ico)$/.test(
          name,
        ),
    );
    assert.match(digest, /^[0-9a-f]{64}$/);
  }
  await mkdir(options.output, { recursive: false });
  const proof = {
    contract: "public-monitor-live-pages-browser/v1",
    expected_state: options.state,
    expected_monitor_contract: options.monitorContract ?? "intraday-monitor/v2",
    expected_source_id: options.sourceId,
    expected_instruments: options.instruments,
    expected_event_ids: options.events,
    expected_event_state: options.eventState,
    production_parser: {
      sha256: parser.parser_sha256,
      typescript_version: parser.typescript_version,
    },
    status: "unknown",
    started_at: new Date().toISOString(),
    pages_url: PAGES,
    api_origin: API_ORIGIN,
    forced_public_ip:
      options.transport === "forced-public-ip" ? options.ip : null,
    public_ip_argument_note:
      options.transport === "forced-public-ip"
        ? "Explicit requested public IPv4 pin; acceptance separately requires the actual API peer to match."
        : `Legacy required CLI value ${options.ip} is a routing reference only. It does not pin this browser, verify current DNS or prove a fresh independent public TCP connection. Actual response peers are recorded separately.`,
    network_mode:
      options.transport === "forced-public-ip"
        ? "direct_no_proxy_explicit_host_resolver_rule"
        : "normal_browser_transport_observed",
    publication: {
      path: options.publication,
      sha256: hash(publicationBytes),
      commit: publication.commit,
      status: publication.status,
    },
    limitations: `Finite anonymous HTTPS reading of existing ${options.monitorContract ?? "intraday-monitor/v2"} data only. Closed mode proves original source clocks and null current prices, not fresh intraday prices. Snapshot mode distinguishes display deadline from original quote freshness; separately labelled historical references are not current quotes. Zero rules/alerts is valid. No source call, rule creation, account, trade, closed-browser notification, collector uniqueness, continuous uptime or source redistribution permission proof. Normal-browser routing records its actual peer; separate TCP evidence is not merged into browser routing.`,
    viewports: [],
    responses: [],
    requests: [],
    body_errors: [],
    page_errors: [],
    request_failures: [],
    browser_close_completed: false,
    browser_connected_after_close: null,
  };
  const proofFile = resolve(options.output, "proof.json");
  if (options.independentTcpProof) {
    const bytes = await readFile(options.independentTcpProof);
    proof.independent_public_tcp_reference = {
      path: options.independentTcpProof,
      sha256: hash(bytes),
      scope:
        "Separate original evidence; not merged into browser routing verification.",
    };
  }
  if (prior) {
    proof.prior_candidate = {
      path: options.priorProof,
      sha256: hash(prior.raw),
    };
    await writeFile(
      resolve(options.output, "prior-candidate.original.json"),
      prior.raw,
      { flag: "wx" },
    );
  }
  const save = () =>
    writeFile(proofFile, JSON.stringify(proof, null, 2) + "\n");
  await writeFile(
    resolve(options.output, "publication.original.json"),
    publicationBytes,
    { flag: "wx" },
  );
  await save();
  let browser;
  let succeeded = false;
  try {
    browser = await chromium.launch({
      headless: true,
      ...(options.transport === "forced-public-ip"
        ? {
            args: [
              "--no-proxy-server",
              "--disable-quic",
              `--host-resolver-rules=MAP ${HOST} ${options.ip}, EXCLUDE localhost`,
            ],
          }
        : {}),
    });
    proof.browser_version = browser.version();
    for (const width of [1440, 1024, 390, 320]) {
      const context = await browser.newContext({
        viewport: { width, height: width === 1440 ? 900 : 844 },
        locale: "zh-CN",
        reducedMotion: "reduce",
        serviceWorkers: "block",
        ignoreHTTPSErrors: false,
      });
      const page = await context.newPage();
      const cdp = await context.newCDPSession(page);
      await cdp.send("Network.enable");
      await cdp.send("Network.setCacheDisabled", { cacheDisabled: true });
      const pending = [];
      const firstResponse = proof.responses.length;
      const firstRequest = proof.requests.length;
      let phase = "initial_document";
      let responseOrdinal = 0;
      page.on("pageerror", (error) =>
        proof.page_errors.push({ width, phase, message: error.message }),
      );
      page.on("requestfailed", (request) =>
        proof.request_failures.push({
          width,
          phase,
          url: request.url(),
          failure: request.failure()?.errorText ?? "unknown",
        }),
      );
      page.on("request", (request) => {
        const item = {
          width,
          phase,
          url: request.url(),
          method: request.method(),
          resource_type: request.resourceType(),
          navigation: request.isNavigationRequest(),
          headers: null,
        };
        proof.requests.push(item);
        pending.push(
          request
            .headersArray()
            .then((headers) => {
              item.headers = headers;
            })
            .catch(() =>
              proof.body_errors.push({
                width,
                phase: item.phase,
                url: item.url,
                kind: "request_headers_uncollected",
              }),
            ),
        );
      });
      page.on("response", (response) => {
        const record = {
          width,
          phase,
          ordinal: ++responseOrdinal,
          url: response.url(),
          status: response.status(),
          headers: null,
          server_addr: null,
          security_details: null,
          body_file: null,
          body_sha256: null,
          body_bytes: null,
          body_semantics:
            "Actual Playwright decoded entity bytes; never synthesized or repaired.",
        };
        proof.responses.push(record);
        pending.push(
          (async () => {
            record.headers = await response.headersArray();
            record.server_addr = await response.serverAddr();
            record.security_details = await response.securityDetails();
            const bytes = await response.body();
            assert.ok(
              bytes.length <= 8 * 1024 * 1024,
              "Actual body exceeds the evidence cap",
            );
            const file = `${width}-${String(record.ordinal).padStart(3, "0")}.body`;
            await writeFile(resolve(options.output, file), bytes, {
              flag: "wx",
            });
            record.body_file = file;
            record.body_sha256 = hash(bytes);
            record.body_bytes = bytes.length;
          })().catch(() => {
            proof.body_errors.push({
              width,
              phase: record.phase,
              url: record.url,
              kind: "response_body_or_metadata_uncollected",
            });
          }),
        );
      });
      const monitorResponse = (response) =>
        response.url() === API && response.request().method() === "GET";
      const uiContracts = [];
      const assertUi = async (response) => {
        assert.equal(response.status(), 200);
        const observedAt = Date.now();
        const result = await assertConfiguredMonitor(
          await response.body(),
          options,
          observedAt,
          parser,
        );
        const snapshot = result.snapshot;
        const record = proof.responses.findLast(
          (row) =>
            row.width === width && row.phase === phase && row.url === API,
        );
        assert.ok(record);
        record.ui_observation_at = new Date(observedAt).toISOString();
        record.source_quote_fresh_at_observation =
          result.source_quote_fresh_at_observation;
        await assertStageAPublicUi(page, snapshot, options);
        uiContracts.push({
          contract: snapshot.contract,
          observed_at: record.ui_observation_at,
          instrument_count: snapshot.instruments.length,
          rule_count: snapshot.rules.length,
          alert_count: snapshot.alerts.length,
          source_quote_fresh_at_observation:
            result.source_quote_fresh_at_observation,
        });
      };
      const [initialMonitor, opened] = await Promise.all([
        page.waitForResponse(monitorResponse),
        page.goto(PAGES, { waitUntil: "domcontentloaded" }),
      ]);
      assert.equal(opened?.status(), 200);
      assert.equal(page.url(), PAGES);
      await assertUi(initialMonitor);
      const firstDocument = await page.evaluate(() => ({
        href: location.href,
        time_origin: performance.timeOrigin,
      }));
      await page.screenshot({
        path: resolve(options.output, `${width}-initial.png`),
        fullPage: true,
        animations: "disabled",
      });
      phase = "reload_document";
      const [reloadMonitor, reloaded] = await Promise.all([
        page.waitForResponse(monitorResponse),
        page.reload({ waitUntil: "domcontentloaded" }),
      ]);
      assert.equal(reloaded?.status(), 200);
      assert.equal(page.url(), PAGES);
      await assertUi(reloadMonitor);
      const secondDocument = await page.evaluate(() => ({
        href: location.href,
        time_origin: performance.timeOrigin,
      }));
      assert.notEqual(secondDocument.time_origin, firstDocument.time_origin);
      phase = "explicit_refresh";
      const [refreshed] = await Promise.all([
        page.waitForResponse(monitorResponse),
        page.getByRole("button", { name: "更新页面", exact: true }).click(),
      ]);
      assert.equal(refreshed.status(), 200);
      await assertUi(refreshed);
      await page.screenshot({
        path: resolve(options.output, `${width}-refreshed.png`),
        fullPage: true,
        animations: "disabled",
      });
      phase = "public_manifest_read";
      const publicConfig = await page.evaluate(async () => {
        const response = await fetch("/laicai/public-monitor-config.json", {
          cache: "no-store",
          credentials: "omit",
          redirect: "error",
        });
        return {
          status: response.status,
          url: response.url,
          payload: await response.json(),
        };
      });
      assert.equal(publicConfig.status, 200);
      assert.deepEqual(publicConfig.payload, {
        contract: "public-monitor-config/v1",
        public_api_origin: API_ORIGIN,
        expected_host: HOST,
        base_path: "/laicai/",
      });
      await Promise.all(pending);
      const responses = proof.responses.slice(firstResponse);
      const requests = proof.requests.slice(firstRequest);
      const apiResponses = responses.filter((record) => record.url === API);
      assert.equal(
        apiResponses.length,
        3,
        "Initial document, real reload and explicit refresh each need a collected monitor body",
      );
      for (const record of responses) {
        const url = new URL(record.url);
        assert.equal(url.protocol, "https:");
        assert.ok(
          record.body_file &&
            record.body_sha256 &&
            record.headers &&
            record.security_details,
        );
        assert.equal(record.security_details.subjectName.length > 0, true);
        const headers = new Map(
          record.headers.map(({ name, value }) => [name.toLowerCase(), value]),
        );
        if (
          url.origin === PAGES_ORIGIN &&
          ["/favicon.ico", "/laicai/favicon.ico"].includes(url.pathname) &&
          record.status === 404
        ) {
          record.auxiliary_status =
            "Actual optional browser favicon 404; outside the publication manifest and not counted as an admitted app asset.";
          continue;
        }
        assert.equal(record.status, 200);
        if (record.url === API) {
          if (options.transport === "forced-public-ip") {
            assert.equal(
              record.server_addr?.ipAddress,
              options.ip,
              "The API TCP peer must be the explicit public address, not MagicDNS/tailnet",
            );
          } else {
            assert.ok(
              record.server_addr?.ipAddress,
              "The normal browser transport peer must be observed",
            );
            record.observed_transport = ["127.0.0.1", "::1"].includes(
              record.server_addr.ipAddress,
            )
              ? "local_proxy_peer"
              : record.server_addr.ipAddress === options.ip
                ? "unpinned_public_peer"
                : "other_observed_peer_not_public_pin_proof";
          }
          assert.equal(
            headers.get("access-control-allow-origin"),
            PAGES_ORIGIN,
          );
          assert.deepEqual(
            record.headers
              .filter(
                ({ name }) =>
                  name.toLowerCase() === "access-control-allow-origin",
              )
              .map(({ value }) => value),
            [PAGES_ORIGIN],
          );
          assert.equal(headers.has("access-control-allow-credentials"), false);
          assert.equal(headers.has("set-cookie"), false);
          assert.ok(
            headers
              .get("cache-control")
              ?.split(",")
              .some((value) => value.trim().toLowerCase() === "no-store"),
          );
          assert.ok(
            headers
              .get("content-type")
              ?.toLowerCase()
              .includes("application/json"),
          );
          const raw = await readFile(resolve(options.output, record.body_file));
          assert.equal(hash(raw), record.body_sha256);
          assert.equal(raw.length, record.body_bytes);
          const admitted = await assertConfiguredMonitor(
            raw,
            options,
            Date.parse(record.ui_observation_at),
            parser,
          );
          const body = admitted.snapshot;
          record.monitor_contract = body.contract;
          if (
            ["intraday-monitor/v2", "intraday-monitor/v3"].includes(
              body.contract,
            )
          ) {
            record.collection_interval_seconds =
              body.collection_interval_seconds;
            record.poll_interval_seconds = body.poll_interval_seconds;
            record.time_policy = body.time_policy;
          }
        } else {
          assert.equal(url.origin, PAGES_ORIGIN);
          assert.ok(url.pathname.startsWith("/laicai/"));
          const name =
            url.pathname === "/laicai/"
              ? "index.html"
              : url.pathname.slice("/laicai/".length);
          assert.ok(
            Object.hasOwn(publication.files, name),
            `Actual published file is not in the original manifest: ${name}`,
          );
          assert.equal(
            record.body_sha256,
            publication.files[name],
            `Actual published file does not match its original bytes: ${name}`,
          );
        }
      }
      for (const request of requests) assertAnonymousRequest(request);
      assert.equal(
        requests.filter(
          (request) => request.navigation && request.url === PAGES,
        ).length,
        2,
      );
      assert.ok(
        responses.some((record) =>
          new URL(record.url).pathname.endsWith(".js"),
        ),
      );
      assert.ok(
        responses.some((record) =>
          new URL(record.url).pathname.endsWith(".css"),
        ),
      );
      proof.viewports.push({
        width,
        first_document: firstDocument,
        reload_document: secondDocument,
        monitor_reads: apiResponses.length,
        ui_monitor_contracts: uiContracts,
        status: "verified",
      });
      await context.close();
      await Promise.all(pending);
      await save();
    }
    assert.deepEqual(proof.body_errors, []);
    assert.deepEqual(proof.page_errors, []);
    assert.deepEqual(proof.request_failures, []);
    succeeded = true;
  } catch (error) {
    proof.failure = {
      name: error?.name ?? "Error",
      message: String(error?.message ?? error).slice(0, 4000),
    };
  } finally {
    if (browser) {
      try {
        await browser.close();
        proof.browser_close_completed = true;
        proof.browser_connected_after_close = browser.isConnected();
      } catch {
        proof.browser_close_error = "BROWSER_CLOSE_UNCONFIRMED";
      }
    }
    if (
      succeeded &&
      proof.browser_close_completed &&
      proof.browser_connected_after_close === false
    )
      proof.status = "verified";
    proof.finished_at = new Date().toISOString();
    await save();
  }
  process.stdout.write(
    JSON.stringify({
      status: proof.status,
      proof: proofFile,
      viewports: proof.viewports.length,
    }) + "\n",
  );
  if (proof.status !== "verified") process.exitCode = 1;
}

if (
  process.argv[1] &&
  resolve(process.argv[1]) === fileURLToPath(import.meta.url)
) {
  const options = argumentsFrom(process.argv.slice(2));
  if (options) await run(options);
  else
    process.stdout.write(
      "node scripts/verify_public_monitor_live_browser.mjs --publication <original-publication.json> --public-ip <verified-public-IPv4> --output <new-artifacts-directory> --expected-state closed|snapshot|history --expected-contract intraday-monitor/v2|intraday-monitor/v3 --expected-source-id <source> --expected-instruments <ids> [--expected-events <ids> --event-state active|expired] [--prior-proof <candidate-proof.json>] [--transport normal-browser|forced-public-ip] [--independent-tcp-proof <original-proof.json>]\n",
    );
}
