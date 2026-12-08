/** Owner-supplied normal API stages only. No fixtures, source calls or API writes. */
import assert from "node:assert/strict";
import { createHash } from "node:crypto";
import { mkdir, readFile, stat, writeFile } from "node:fs/promises";
import path from "node:path";
import process from "node:process";
import { fileURLToPath } from "node:url";
import {
  chromium,
  expect,
} from "../frontend/node_modules/@playwright/test/index.mjs";
import {
  productionParser,
  expectedSourceFailureNotice,
} from "./verify_local_real_monitor_browser.mjs";

const ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..");
const hash = (value) => createHash("sha256").update(value).digest("hex");
const utc = (value) =>
  typeof value === "string" &&
  /^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d{1,7})?(?:Z|\+00:00)$/.test(
    value,
  ) &&
  Number.isFinite(Date.parse(value)) &&
  new Date(Date.parse(value)).toISOString().slice(0, 19) === value.slice(0, 19);
const realIdentity = (value) =>
  typeof value === "string" &&
  /^[A-Z][A-Z0-9_]{0,15}:[A-Za-z0-9._-]{1,47}$/.test(value) &&
  !/^(?:TEST|DEMO):/.test(value);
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

export function argumentsFrom(args) {
  if (args.length === 1 && args[0] === "--help") return null;
  assert.equal(args.length % 2, 0);
  const values = {};
  for (let index = 0; index < args.length; index += 2) {
    assert.ok(
      ["--manifest", "--prior-manifest", "--output", "--static-dir"].includes(
        args[index],
      ) &&
        args[index + 1] &&
        !Object.hasOwn(values, args[index]),
    );
    values[args[index]] = args[index + 1];
  }
  for (const key of ["--manifest", "--output", "--static-dir"])
    assert.ok(path.isAbsolute(values[key] ?? ""));
  if (values["--prior-manifest"])
    assert.ok(path.isAbsolute(values["--prior-manifest"]));
  const output = path.resolve(values["--output"]);
  const relative = path.relative(path.join(ROOT, "artifacts"), output);
  assert.ok(
    relative && !relative.startsWith("..") && !path.isAbsolute(relative),
  );
  return {
    manifest: path.resolve(values["--manifest"]),
    prior: values["--prior-manifest"]
      ? path.resolve(values["--prior-manifest"])
      : null,
    output,
    staticDir: path.resolve(values["--static-dir"]),
  };
}

export function validateManifest(value) {
  assert.ok(value && typeof value === "object" && !Array.isArray(value));
  assert.deepEqual(
    Object.keys(value).sort(),
    [
      "contract",
      "stage",
      "run_id",
      "local_url",
      "snapshot_file",
      "snapshot_sha256",
      "expected_source_id",
      "event_ids",
      "expected_instrument_ids",
      "created_at",
    ].sort(),
  );
  assert.equal(value.contract, "tencent-live-browser-stage/v1");
  assert.ok(["fresh", "candidate", "expired"].includes(value.stage));
  assert.match(value.run_id, /^[0-9a-f]{32}$/);
  const url = new URL(value.local_url);
  assert.equal(url.origin, value.local_url);
  assert.equal(url.protocol, "http:");
  assert.equal(url.hostname, "127.0.0.1");
  assert.ok(url.port && Number(url.port) <= 65535);
  assert.equal(value.expected_source_id, "tencent-local-monitor-v1");
  assert.ok(path.isAbsolute(value.snapshot_file));
  assert.match(value.snapshot_sha256, /^[0-9a-f]{64}$/);
  assert.ok(utc(value.created_at));
  assert.ok(
    Array.isArray(value.expected_instrument_ids) &&
      value.expected_instrument_ids.length > 0 &&
      value.expected_instrument_ids.length <= 32,
  );
  assert.ok(value.expected_instrument_ids.every(realIdentity));
  assert.equal(
    new Set(value.expected_instrument_ids).size,
    value.expected_instrument_ids.length,
  );
  assert.ok(Array.isArray(value.event_ids) && value.event_ids.length <= 50);
  assert.ok(
    value.event_ids.every(
      (id) => typeof id === "string" && /^[0-9a-f]{64}$/.test(id),
    ),
  );
  assert.equal(new Set(value.event_ids).size, value.event_ids.length);
  assert.equal(value.stage === "fresh", value.event_ids.length === 0);
  return value;
}

export async function loadStage(filename, parse) {
  const raw = await readFile(filename);
  assert.ok(raw.length <= 32 * 1024);
  const value = validateManifest(JSON.parse(raw.toString("utf8")));
  const snapshotRaw = await readFile(value.snapshot_file);
  assert.ok(snapshotRaw.length <= 1024 * 1024);
  assert.equal(hash(snapshotRaw), value.snapshot_sha256);
  const snapshot = parse(JSON.parse(snapshotRaw.toString("utf8")));
  assert.equal(snapshot.contract, "intraday-monitor/v2");
  assert.equal(snapshot.source_id, value.expected_source_id);
  assert.deepEqual(
    snapshot.instruments.map((item) => item.instrument_id).sort(),
    [...value.expected_instrument_ids].sort(),
  );
  assert.ok(Date.parse(value.created_at) >= Date.parse(snapshot.checked_at));
  if (value.stage !== "expired")
    assertFresh(snapshot, Date.parse(snapshot.checked_at));
  for (const id of value.event_ids) {
    const event = snapshot.alerts.find((item) => item.id === id);
    assert.ok(
      event,
      "The exact saved event must be present in the actual reference body",
    );
    assert.equal(event.source_id, value.expected_source_id);
    assert.ok(value.expected_instrument_ids.includes(event.instrument_id));
    assert.equal(event.time_policy, "five-minute-snapshot/v1");
    if (value.stage === "candidate") {
      assert.equal(event.active, true);
      assert.ok(
        Date.parse(event.valid_until) > Date.parse(snapshot.checked_at),
      );
    } else if (value.stage === "expired") {
      assert.equal(event.active, false);
      assert.ok(
        Date.parse(event.valid_until) <= Date.parse(snapshot.checked_at),
      );
    }
  }
  return { filename, raw, sha256: hash(raw), value, snapshotRaw, snapshot };
}

const immutableEvent = (event) =>
  Object.fromEntries(Object.entries(event).filter(([key]) => key !== "active"));
export function assertPriorCandidate(stage, prior) {
  assert.equal(stage.value.stage, "expired");
  assert.equal(prior.value.stage, "candidate");
  for (const key of ["run_id", "local_url", "expected_source_id"])
    assert.equal(stage.value[key], prior.value[key]);
  for (const key of ["event_ids", "expected_instrument_ids"])
    assert.deepEqual(
      [...stage.value[key]].sort(),
      [...prior.value[key]].sort(),
    );
  assert.ok(
    Date.parse(stage.snapshot.checked_at) >=
      Date.parse(prior.snapshot.checked_at),
  );
  for (const id of stage.value.event_ids) {
    const before = prior.snapshot.alerts.find((event) => event.id === id);
    const after = stage.snapshot.alerts.find((event) => event.id === id);
    assert.ok(before && after);
    assert.deepEqual(
      immutableEvent(after),
      immutableEvent(before),
      "The saved event and original deadline must never be renewed",
    );
  }
}

export function assertFresh(snapshot, now) {
  assert.equal(snapshot.availability, "scheduled");
  assert.equal(snapshot.quote_status, "ready");
  assert.ok(
    snapshot.last_success_at &&
      snapshot.next_expected_check_at &&
      snapshot.instruments.length,
  );
  assert.ok(Date.parse(snapshot.checked_at) <= now);
  for (const item of snapshot.instruments) {
    assert.equal(item.availability, "snapshot");
    assert.equal(typeof item.last_price, "string");
    assert.ok(
      Date.parse(item.quote_at) <= now,
      "A future source clock cannot be called fresh",
    );
    assert.ok(
      Date.parse(item.fresh_until) > Date.parse(snapshot.checked_at) &&
        Date.parse(item.fresh_until) > now,
      "Readable five-minute history alone is not a fresh quote",
    );
  }
}

export function assertFactClocks(before, after) {
  assert.ok(Date.parse(after.checked_at) >= Date.parse(before.checked_at));
  if (before.last_success_at && after.last_success_at)
    assert.ok(
      Date.parse(after.last_success_at) >= Date.parse(before.last_success_at),
    );
  for (const original of before.instruments) {
    const current = after.instruments.find(
      (item) => item.instrument_id === original.instrument_id,
    );
    assert.ok(current);
    assert.ok(Date.parse(current.quote_at) >= Date.parse(original.quote_at));
    if (current.quote_at !== original.quote_at) continue;
    assert.equal(current.received_at, original.received_at);
    assert.equal(current.snapshot_expires_at, original.snapshot_expires_at);
    if (current.last_price !== null && original.last_price !== null)
      assert.equal(current.last_price, original.last_price);
  }
  if (before.last_success_at === after.last_success_at) {
    assert.equal(after.snapshot_expires_at, before.snapshot_expires_at);
    if (
      before.availability === "unavailable" ||
      after.availability === "unavailable"
    )
      assert.ok(
        Date.parse(after.next_expected_check_at) >=
          Date.parse(before.next_expected_check_at),
      );
    else
      assert.equal(after.next_expected_check_at, before.next_expected_check_at);
  }
}

export function assertStageSnapshot(snapshot, stage, now) {
  const reference = stage.snapshot;
  assert.equal(snapshot.contract, "intraday-monitor/v2");
  assert.equal(snapshot.collection_interval_seconds, 300);
  assert.equal(snapshot.poll_interval_seconds, 60);
  assert.equal(snapshot.time_policy, "five-minute-snapshot/v1");
  assert.equal(snapshot.source_id, stage.value.expected_source_id);
  assert.deepEqual(
    snapshot.instruments.map((item) => item.instrument_id).sort(),
    [...stage.value.expected_instrument_ids].sort(),
  );
  assertFactClocks(reference, snapshot);
  if (stage.value.stage !== "expired") assertFresh(snapshot, now);
  else {
    assert.equal(snapshot.availability, reference.availability);
    assert.equal(snapshot.quote_status, reference.quote_status);
    assert.equal(snapshot.last_error_code, reference.last_error_code);
    assert.ok(
      ["scheduled", "overdue", "unavailable"].includes(snapshot.availability),
    );
    for (const item of snapshot.instruments) {
      const original = reference.instruments.find(
        (row) => row.instrument_id === item.instrument_id,
      );
      assert.equal(item.availability, original.availability);
      if (["stale", "unavailable", "closed"].includes(item.availability))
        assert.equal(item.last_price, null);
    }
    if (["overdue", "unavailable"].includes(snapshot.availability)) {
      assert.ok(
        snapshot.instruments.every(
          (item) => item.last_price === null && item.previous_close === null,
        ),
      );
      assert.ok(snapshot.alerts.every((event) => event.active === false));
    }
  }
  const events = [];
  for (const id of stage.value.event_ids) {
    const expected = reference.alerts.find((event) => event.id === id);
    const event = snapshot.alerts.find((item) => item.id === id);
    assert.ok(event, "Do not substitute a different or later reminder");
    assert.deepEqual(immutableEvent(event), immutableEvent(expected));
    const rule = snapshot.rules.find((item) => item.id === event.rule_id);
    const originalRule = reference.rules.find(
      (item) => item.id === event.rule_id,
    );
    assert.ok(rule && originalRule);
    for (const key of ["instrument_id", "side", "direction", "threshold"])
      assert.equal(rule[key], originalRule[key]);
    if (stage.value.stage === "candidate") {
      assert.equal(event.active, true);
      assert.equal(rule.enabled, true);
      assert.equal(rule.version, event.rule_version);
      assert.ok(
        Date.parse(event.valid_until) > Date.parse(snapshot.checked_at) &&
          Date.parse(event.valid_until) > now,
      );
    } else {
      assert.equal(event.active, false);
      assert.ok(
        Date.parse(event.valid_until) <= Date.parse(snapshot.checked_at) &&
          Date.parse(event.valid_until) <= now,
      );
    }
    events.push(event);
  }
  return events;
}

async function run(options) {
  assert.ok((await stat(options.staticDir)).isDirectory());
  await mkdir(options.output, { recursive: false });
  const proof = {
    contract: "live-monitor-stage-browser/v1",
    status: "unknown",
    started_at: new Date().toISOString(),
    manifest_file: options.manifest,
    prior_manifest_file: options.prior,
    static_dir: options.staticDir,
    requests: [],
    responses: [],
    widths: [],
    body_errors: [],
    page_errors: [],
    request_failures: [],
    browser_close_completed: false,
    browser_connected_after_close: null,
    limitations:
      "Actual normal API reading only. Source HTTP provenance, real crossing arithmetic, natural 300-second intervals, native service lifecycle and public permission require separate owner evidence. Local event rows show the original deadline and a historical disclaimer; they do not have a per-row active/expired badge. No fixture injection, permission grant, API write, source call or service control.",
  };
  const proofFile = path.join(options.output, "browser-proof.json");
  const save = () =>
    writeFile(proofFile, JSON.stringify(proof, null, 2) + "\n");
  const pending = [];
  const settle = async () => {
    for (let index = 0; index < pending.length; index++) await pending[index];
  };
  await save();
  let browser;
  let passed = false;
  try {
    const parser = await productionParser();
    const stage = await loadStage(options.manifest, parser.parse);
    if (stage.value.stage === "expired") {
      assert.ok(options.prior, "Expiry needs the original candidate manifest");
      const prior = await loadStage(options.prior, parser.parse);
      assertPriorCandidate(stage, prior);
      await writeFile(
        path.join(options.output, "prior-manifest.original.json"),
        prior.raw,
        { flag: "wx" },
      );
      await writeFile(
        path.join(options.output, "prior-snapshot.original.body"),
        prior.snapshotRaw,
        { flag: "wx" },
      );
      proof.prior_manifest_sha256 = prior.sha256;
    } else assert.equal(options.prior, null);
    await writeFile(
      path.join(options.output, "manifest.original.json"),
      stage.raw,
      { flag: "wx" },
    );
    await writeFile(
      path.join(options.output, "snapshot.original.body"),
      stage.snapshotRaw,
      { flag: "wx" },
    );
    Object.assign(proof, {
      stage: stage.value.stage,
      run_id: stage.value.run_id,
      base: stage.value.local_url,
      manifest_sha256: stage.sha256,
      reference_snapshot_sha256: stage.value.snapshot_sha256,
      expected_event_ids: stage.value.event_ids,
      expected_instrument_ids: stage.value.expected_instrument_ids,
      production_parser: {
        source_sha256: parser.source_sha256,
        typescript_version: parser.typescript_version,
      },
    });
    await save();
    browser = await chromium.launch({ headless: true });
    proof.browser_version = browser.version();
    for (const width of [1440, 1024, 390, 320]) {
      const context = await browser.newContext({
        viewport: { width, height: 1000 },
        locale: "zh-CN",
        reducedMotion: "reduce",
        serviceWorkers: "block",
      });
      const page = await context.newPage();
      const firstResponse = proof.responses.length;
      const firstRequest = proof.requests.length;
      let phase = "initial_document";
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
        const record = {
          width,
          phase,
          url: request.url(),
          method: request.method(),
          type: request.resourceType(),
          headers: null,
        };
        proof.requests.push(record);
        pending.push(
          request
            .headersArray()
            .then((headers) => {
              record.headers = headers;
            })
            .catch(() =>
              proof.body_errors.push({
                width,
                url: record.url,
                kind: "request_headers_uncollected",
              }),
            ),
        );
      });
      page.on("response", (response) => {
        const record = {
          width,
          phase,
          url: response.url(),
          status: response.status(),
          type: response.request().resourceType(),
          headers: null,
          file: `response-${String(proof.responses.length + 1).padStart(3, "0")}.body`,
          bytes: null,
          sha256: null,
          body_semantics:
            "Actual Playwright decoded entity bytes; never repaired or synthesized",
        };
        proof.responses.push(record);
        pending.push(
          (async () => {
            record.headers = await response.headersArray();
            const bytes = await response.body();
            assert.ok(bytes.length <= 8 * 1024 * 1024);
            await writeFile(path.join(options.output, record.file), bytes, {
              flag: "wx",
            });
            record.bytes = bytes.length;
            record.sha256 = hash(bytes);
          })().catch(() =>
            proof.body_errors.push({
              width,
              phase: record.phase,
              url: record.url,
              kind: "response_body_or_headers_uncollected",
            }),
          ),
        );
      });
      const monitorUrl = stage.value.local_url + "/api/v1/monitor";
      const observationTimes = new WeakMap();
      const matchesMonitor = (response) =>
        response.url() === monitorUrl && response.request().method() === "GET";
      const observed = async (response) => {
        assert.equal(response.status(), 200);
        const snapshot = parser.parse(
          JSON.parse((await response.body()).toString("utf8")),
        );
        const observedAt = Date.now();
        assertStageSnapshot(snapshot, stage, observedAt);
        observationTimes.set(snapshot, observedAt);
        return snapshot;
      };
      const checkUi = async (snapshot) => {
        const events = assertStageSnapshot(snapshot, stage, Date.now());
        await expect(
          page.locator('[data-monitor-mode="real"] [data-sampled="true"]'),
        ).toBeVisible();
        await expect(
          page.getByText("每5分钟检查最新价格", { exact: true }),
        ).toBeVisible();
        const allClosed =
          snapshot.instruments.length > 0 &&
          snapshot.instruments.every((item) => item.availability === "closed");
        const status =
          snapshot.availability === "unavailable"
            ? "最新价格采集未完成"
            : snapshot.availability === "overdue"
              ? "已超过预计采集窗口"
              : allClosed
                ? "当前为非交易时段"
                : "截至上次采集的价格快照";
        await expect(page.getByText(status, { exact: true })).toBeVisible();
        await expect(page.locator(".monitor-status dd")).toHaveText([
          stamp(snapshot.last_success_at),
          stamp(
            snapshot.instruments
              .map((item) => item.quote_at)
              .sort()
              .at(-1),
          ),
          stamp(snapshot.next_expected_check_at),
        ]);
        await expect(page.getByText(/刷新监控不会触发价格采集/)).toBeVisible();
        if (snapshot.availability === "unavailable")
          await expect(
            page.getByText(
              expectedSourceFailureNotice(snapshot.last_error_code),
              { exact: true },
            ),
          ).toBeVisible();
        const rows = page.locator(".monitor-instrument");
        await expect(rows).toHaveCount(snapshot.instruments.length);
        for (let index = 0; index < snapshot.instruments.length; index++) {
          const item = snapshot.instruments[index];
          const row = rows.nth(index);
          const readable =
            snapshot.availability === "scheduled" &&
            snapshot.quote_status === "ready" &&
            item.availability === "snapshot";
          await expect(row).toContainText(item.name);
          await expect(row).toContainText(item.instrument_id);
          await expect
            .poll(() =>
              row
                .locator(".monitor-price")
                .evaluate((node) => node.childNodes[0].textContent.trim()),
            )
            .toBe(readable ? item.last_price : "—");
          const label = readable
            ? "截至上次采集"
            : item.availability === "closed"
              ? "非交易时段"
              : item.availability === "stale"
                ? "报价过期"
                : "报价不可用";
          await expect(row.getByText(label, { exact: true })).toBeVisible();
          await expect(row.locator(".monitor-instrument-time")).toContainText(
            stamp(item.quote_at),
          );
        }
        for (const event of events) {
          const title = `${event.name} · ${event.side === "buy" ? "买入候选" : "卖出候选"}`;
          const body = `本次检查发现越过 ${event.threshold}（${event.direction === "cross_above" ? "上穿" : "下穿"}）· 采样价 ${event.price}`;
          const matching = page
            .locator(`.monitor-event[data-side="${event.side}"]`)
            .filter({
              has: page.locator(`time[datetime="${event.triggered_at}"]`),
            })
            .filter({ hasText: title })
            .filter({ hasText: body });
          const signatureCount = snapshot.alerts.filter(
            (item) =>
              item.side === event.side &&
              item.name === event.name &&
              item.triggered_at === event.triggered_at &&
              item.threshold === event.threshold &&
              item.direction === event.direction &&
              item.price === event.price,
          ).length;
          await expect(matching).toHaveCount(signatureCount);
          await expect(matching.first()).toContainText(
            `样本 ${stamp(event.quote_at)}`,
          );
          await expect(matching.first()).toContainText(
            `候选原有效期至 ${stamp(event.valid_until)}`,
          );
          await expect(matching.first()).toContainText(
            "采样间实际突破时间未知，请核对当前行情",
          );
          await expect(matching.first().locator("time")).toContainText(
            `发现于 ${stamp(event.triggered_at)}`,
          );
        }
        if (events.length)
          await expect(
            page.getByText(
              "最多展示最近 50 条。历史触发记录不代表当前仍满足条件。",
              { exact: true },
            ),
          ).toBeVisible();
        await expect(
          page.getByRole("button", { name: "刷新监控", exact: true }),
        ).toBeEnabled();
        assert.equal(
          await page.evaluate(
            () => document.documentElement.scrollWidth <= innerWidth,
          ),
          true,
        );
        assertStageSnapshot(snapshot, stage, Date.now());
      };
      const [initialResponse, documentResponse] = await Promise.all([
        page.waitForResponse(matchesMonitor),
        page.goto(stage.value.local_url + "/?page=monitor", {
          waitUntil: "domcontentloaded",
        }),
      ]);
      assert.equal(documentResponse?.status(), 200);
      const initial = await observed(initialResponse);
      await checkUi(initial);
      const document = await page.evaluate(() => ({
        href: location.href,
        time_origin: performance.timeOrigin,
      }));
      const nav = page.getByRole("navigation", { name: "主导航", exact: true });
      assert.equal(
        await nav
          .getByRole("button", { name: "策略", exact: true })
          .isVisible(),
        false,
      );
      await nav.getByText("高级工具", { exact: true }).click();
      await expect(
        nav.getByRole("button", { name: "策略", exact: true }),
      ).toBeVisible();
      await nav.getByText("高级工具", { exact: true }).click();
      assert.equal(
        await nav
          .getByRole("button", { name: "策略", exact: true })
          .isVisible(),
        false,
      );
      phase = "explicit_refresh";
      const [refreshedResponse] = await Promise.all([
        page.waitForResponse(matchesMonitor),
        page.getByRole("button", { name: "刷新监控", exact: true }).click(),
      ]);
      const refreshed = await observed(refreshedResponse);
      assertFactClocks(initial, refreshed);
      await checkUi(refreshed);
      await page.screenshot({
        path: path.join(
          options.output,
          `live-monitor-${stage.value.stage}-${width}.png`,
        ),
        fullPage: true,
        animations: "disabled",
      });
      await settle();
      const responses = proof.responses.slice(firstResponse);
      const requests = proof.requests.slice(firstRequest);
      assert.equal(
        responses.filter((record) => record.url === monitorUrl).length,
        2,
      );
      for (const record of responses) {
        const url = new URL(record.url);
        assert.equal(url.origin, stage.value.local_url);
        assert.equal(record.status, 200);
        assert.ok(record.headers && record.bytes !== null && record.sha256);
        const raw = await readFile(path.join(options.output, record.file));
        assert.equal(raw.length, record.bytes);
        assert.equal(hash(raw), record.sha256);
        if (record.url === monitorUrl) {
          assert.ok(
            record.headers.some(
              (header) =>
                header.name.toLowerCase() === "cache-control" &&
                header.value
                  .split(",")
                  .some((value) => value.trim().toLowerCase() === "no-store"),
            ),
          );
          const snapshot = parser.parse(JSON.parse(raw.toString("utf8")));
          const observedSnapshot =
            record.phase === "initial_document" ? initial : refreshed;
          assert.deepEqual(snapshot, observedSnapshot);
          record.ui_observation_at = new Date(
            observationTimes.get(observedSnapshot),
          ).toISOString();
          assertStageSnapshot(
            snapshot,
            stage,
            observationTimes.get(observedSnapshot),
          );
        } else if (!url.pathname.startsWith("/api/")) {
          const filename =
            decodeURIComponent(url.pathname.slice(1)) || "index.html";
          assert.ok(
            filename
              .split("/")
              .every(
                (part) =>
                  /^[A-Za-z0-9_.-]+$/.test(part) && ![".", ".."].includes(part),
              ),
          );
          assert.equal(
            record.sha256,
            hash(await readFile(path.join(options.staticDir, filename))),
          );
          record.static_relative_path = filename;
        }
        assert.equal(
          /\/assets\/(?:StrategyWorkspace|SimulationWorkspace|ReleaseFocus|PredictionFocus|MarketRuleFocus)-[^/]+\.js$/.test(
            url.pathname,
          ),
          false,
        );
      }
      const allowedApi = new Set([
        "/api/v1/monitor",
        "/api/v1/system/alerts?scope=real&status=active&limit=20",
        "/api/v1/system/incident-monitor?scope=real",
        "/api/v1/system/scans?scope=real",
      ]);
      for (const request of requests) {
        const url = new URL(request.url);
        assert.equal(request.method, "GET");
        assert.equal(url.origin, stage.value.local_url);
        assert.ok(request.headers);
        if (url.pathname.startsWith("/api/"))
          assert.ok(allowedApi.has(url.pathname + url.search));
        assert.ok(
          !request.headers.some((header) =>
            ["cookie", "authorization", "x-laicai-csrf"].includes(
              header.name.toLowerCase(),
            ),
          ),
        );
      }
      assert.ok(
        responses.some((record) => record.type === "script") &&
          responses.some((record) => record.type === "stylesheet"),
      );
      proof.widths.push({
        width,
        status: "verified",
        no_horizontal_overflow: true,
        document,
        monitor_reads: 2,
        initial_observed_at: new Date(
          observationTimes.get(initial),
        ).toISOString(),
        refreshed_observed_at: new Date(
          observationTimes.get(refreshed),
        ).toISOString(),
        initial_snapshot: initial,
        refreshed_snapshot: refreshed,
      });
      await context.close();
      await settle();
      await save();
    }
    assert.deepEqual(proof.body_errors, []);
    assert.deepEqual(proof.page_errors, []);
    assert.deepEqual(proof.request_failures, []);
    passed = true;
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
    await settle();
    if (
      passed &&
      proof.browser_close_completed &&
      proof.browser_connected_after_close === false &&
      proof.body_errors.length === 0
    )
      proof.status = "verified";
    proof.finished_at = new Date().toISOString();
    await save();
  }
  process.stdout.write(
    JSON.stringify({
      contract: proof.contract,
      stage: proof.stage ?? null,
      status: proof.status,
      proof: proofFile,
      widths: proof.widths.map((item) => item.width),
    }) + "\n",
  );
  if (proof.status !== "verified") process.exitCode = 1;
}

if (
  process.argv[1] &&
  path.resolve(process.argv[1]) === fileURLToPath(import.meta.url)
) {
  const options = argumentsFrom(process.argv.slice(2));
  if (options) await run(options);
  else
    process.stdout.write(
      "node scripts/verify_live_monitor_stage_browser.mjs --manifest <absolute-stage-manifest.json> --output <fresh-absolute-artifacts-directory> --static-dir <frozen-normal-build> [--prior-manifest <original-candidate-manifest-for-expired-stage>]\n",
    );
}
