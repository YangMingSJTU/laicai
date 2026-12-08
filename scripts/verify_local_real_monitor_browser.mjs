/** Read-only local normal-API checks. No routes, fixtures, source calls or writes. */
import assert from "node:assert/strict";
import { createHash } from "node:crypto";
import { mkdir, readFile, stat, writeFile } from "node:fs/promises";
import path from "node:path";
import process from "node:process";
import { fileURLToPath } from "node:url";
import ts from "../frontend/node_modules/typescript/lib/typescript.js";
import {
  chromium,
  expect,
} from "../frontend/node_modules/@playwright/test/index.mjs";

const ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..");
const digest = (bytes) => createHash("sha256").update(bytes).digest("hex");
const identity = (value) =>
  /^[A-Z][A-Z0-9_]{0,15}:[A-Za-z0-9._-]{1,47}$/.test(value);
const sourceFailures = [
  "INTRADAY_SOURCE_INVALID",
  "INTRADAY_SOURCE_UNAVAILABLE",
  "INTRADAY_SOURCE_CLOCK_INVALID",
  "INTRADAY_SOURCE_CLOCK_CONFLICT",
  "INTRADAY_RECEIPT_EXPIRED",
  "INTRADAY_SOURCE_STALE",
  "INTRADAY_SOURCE_DENIED",
  "INTRADAY_SOURCE_RATE_LIMITED",
  "INTRADAY_UNAVAILABLE",
];
const sourceFailureNotices = {
  INTRADAY_SOURCE_UNAVAILABLE:
    "行情来源连接或响应失败。请检查本机行情中继是否运行及网络连接，再等待下一轮自动采集。",
  INTRADAY_SOURCE_INVALID:
    "行情来源返回的数据格式异常，本次报价未采用。请检查本机行情中继返回的数据。",
  INTRADAY_SOURCE_CLOCK_INVALID:
    "来源行情时间异常，本次报价未采用。请检查来源时间与本机时钟。",
  INTRADAY_SOURCE_CLOCK_CONFLICT:
    "来源在同一行情时间返回了不同内容，本次报价未采用。请检查来源时间与报价是否一致。",
  INTRADAY_SOURCE_STALE:
    "来源行情已过旧，本次报价未采用。请等待来源提供新报价；页面刷新不会更新来源行情。",
  INTRADAY_RECEIPT_EXPIRED:
    "采集结果已超过接收有效期，本次报价未采用。请等待下一轮自动采集。",
  INTRADAY_SOURCE_DENIED:
    "行情来源拒绝访问，本次未取得报价。请确认来源访问权限后再恢复采集。",
  INTRADAY_SOURCE_RATE_LIMITED:
    "行情来源暂时限流，本次未取得报价。请等待后台按来源要求重试，页面刷新不会加快行情获取。",
};
export function expectedSourceFailureNotice(code) {
  return Object.hasOwn(sourceFailureNotices, code)
    ? sourceFailureNotices[code]
    : "当前价格采集未就绪或已超过快照保留期限。旧提醒仅供复查，不代表当前机会。";
}

export function argumentsFrom(args) {
  if (args.length === 1 && args[0] === "--help") return null;
  const common = ["--url", "--output", "--static-dir", "--expected-state"];
  const allowed = [
    ...common,
    "--expected-source-id",
    "--expected-instruments",
    "--expected-error-code",
  ];
  assert.equal(args.length % 2, 0);
  const options = {};
  for (let index = 0; index < args.length; index += 2) {
    assert.ok(
      allowed.includes(args[index]) &&
        args[index + 1] &&
        !Object.hasOwn(options, args[index]),
    );
    options[args[index]] = args[index + 1];
  }
  assert.ok(
    ["snapshot", "closed", "unavailable"].includes(options["--expected-state"]),
  );
  const unavailable = options["--expected-state"] === "unavailable";
  const expected = [
    ...common,
    ...(unavailable
      ? ["--expected-error-code"]
      : ["--expected-source-id", "--expected-instruments"]),
  ];
  assert.deepEqual(Object.keys(options).sort(), expected.sort());
  const url = new URL(options["--url"]);
  assert.equal(url.origin, options["--url"]);
  assert.equal(url.protocol, "http:");
  assert.equal(url.hostname, "127.0.0.1");
  assert.ok(url.port && Number(url.port) <= 65535);
  assert.ok(
    path.isAbsolute(options["--output"]) &&
      path.isAbsolute(options["--static-dir"]),
  );
  const output = path.resolve(options["--output"]);
  const relative = path.relative(path.join(ROOT, "artifacts"), output);
  assert.ok(
    relative && !relative.startsWith("..") && !path.isAbsolute(relative),
    "Use a fresh directory inside artifacts",
  );
  const instruments = unavailable
    ? []
    : options["--expected-instruments"].split(",");
  if (unavailable)
    assert.ok(sourceFailures.includes(options["--expected-error-code"]));
  else {
    assert.match(
      options["--expected-source-id"],
      /^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$/,
    );
    assert.ok(instruments.length > 0 && instruments.length <= 32);
    assert.equal(new Set(instruments).size, instruments.length);
    assert.ok(
      instruments.every(
        (value) => identity(value) && !/^(?:TEST|DEMO):/.test(value),
      ),
      "Real identities must be explicit and must not be TEST/DEMO",
    );
  }
  return {
    base: url.origin,
    output,
    staticDir: path.resolve(options["--static-dir"]),
    sourceId: unavailable ? null : options["--expected-source-id"],
    instruments,
    state: options["--expected-state"],
    errorCode: unavailable ? options["--expected-error-code"] : null,
  };
}

/** Reuse the complete production boundary without importing the application. */
export async function productionParser() {
  const filename = path.join(ROOT, "frontend/src/monitor/monitor-contract.ts");
  const bytes = await readFile(filename);
  const source = bytes.toString("utf8");
  const tree = ts.createSourceFile(
    filename,
    source,
    ts.ScriptTarget.ES2022,
    true,
  );
  assert.ok(
    !tree.statements.some(
      (node) =>
        ts.isImportDeclaration(node) ||
        ts.isImportEqualsDeclaration(node) ||
        (ts.isExportDeclaration(node) && node.moduleSpecifier),
    ),
    "The monitor contract must remain an independent pure module",
  );
  const compiled = ts.transpileModule(source, {
    fileName: filename,
    compilerOptions: {
      module: ts.ModuleKind.ESNext,
      target: ts.ScriptTarget.ES2022,
    },
    reportDiagnostics: true,
  });
  assert.deepEqual(
    compiled.diagnostics?.filter(
      (item) => item.category === ts.DiagnosticCategory.Error,
    ),
    [],
  );
  const module = await import(
    `data:text/javascript;base64,${Buffer.from(compiled.outputText).toString("base64")}`
  );
  return {
    parse: module.parseMonitorSnapshot,
    source_sha256: digest(bytes),
    typescript_version: ts.version,
  };
}

export function assertObservedSnapshot(value, options, parse) {
  const snapshot = parse(value);
  assert.equal(snapshot.contract, "intraday-monitor/v2");
  assert.equal(snapshot.collection_interval_seconds, 300);
  assert.equal(snapshot.poll_interval_seconds, 60);
  assert.equal(snapshot.time_policy, "five-minute-snapshot/v1");
  if (options.state === "unavailable") {
    assert.equal(snapshot.availability, "unavailable");
    assert.equal(snapshot.quote_status, "unavailable");
    assert.equal(snapshot.last_error_code, options.errorCode);
    for (const key of [
      "source_id",
      "last_success_at",
      "snapshot_expires_at",
      "fresh_until",
    ])
      assert.equal(
        snapshot[key],
        null,
        `No successful sample: ${key} must be null`,
      );
    assert.ok(
      snapshot.next_expected_check_at,
      "A failed collection still has a planned next check",
    );
    for (const key of ["instruments", "rules", "alerts"])
      assert.deepEqual(snapshot[key], []);
    assert.equal(snapshot.has_more_alerts, false);
    return snapshot;
  }
  assert.equal(snapshot.source_id, options.sourceId);
  assert.equal(snapshot.availability, "scheduled");
  assert.equal(snapshot.quote_status, "ready");
  assert.ok(snapshot.last_success_at && snapshot.next_expected_check_at);
  assert.deepEqual(
    snapshot.instruments.map((item) => item.instrument_id).sort(),
    [...options.instruments].sort(),
  );
  assert.ok(snapshot.instruments.length > 0);
  for (const item of snapshot.instruments) {
    assert.ok(
      identity(item.instrument_id) &&
        !/^(?:TEST|DEMO):/.test(item.instrument_id),
    );
    assert.equal(item.availability, options.state);
    if (options.state === "snapshot")
      assert.equal(typeof item.last_price, "string");
    else {
      assert.equal(item.last_price, null);
      assert.equal(item.previous_close, null);
    }
  }
  if (options.state === "closed") {
    assert.equal(snapshot.fresh_until, null);
    assert.equal(snapshot.snapshot_expires_at, null);
    assert.ok(snapshot.alerts.every((item) => item.active === false));
  }
  return snapshot;
}

/** Reads may overlap a natural collection; unchanged facts must never be renewed. */
export function assertNoFactRenewal(before, after) {
  assert.ok(Date.parse(after.checked_at) >= Date.parse(before.checked_at));
  if (
    before.availability === "unavailable" &&
    after.availability === "unavailable" &&
    before.last_success_at === null &&
    after.last_success_at === null &&
    before.instruments.length === 0 &&
    after.instruments.length === 0
  ) {
    assert.ok(
      Date.parse(after.next_expected_check_at) >=
        Date.parse(before.next_expected_check_at),
      "A later failed attempt may advance, but never reverse, its next-check plan",
    );
    return;
  }
  for (const original of before.instruments) {
    const current = after.instruments.find(
      (item) => item.instrument_id === original.instrument_id,
    );
    if (!current || current.quote_at !== original.quote_at) continue;
    assert.equal(
      current.received_at,
      original.received_at,
      "A repeated quote must retain its original receipt",
    );
    assert.equal(
      current.snapshot_expires_at,
      original.snapshot_expires_at,
      "A repeated quote must retain its fixed deadline",
    );
    if (current.last_price !== null && original.last_price !== null)
      assert.equal(current.last_price, original.last_price);
  }
  if (before.last_success_at === after.last_success_at) {
    assert.equal(after.next_expected_check_at, before.next_expected_check_at);
    assert.equal(after.snapshot_expires_at, before.snapshot_expires_at);
  }
}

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

async function run(options) {
  assert.ok((await stat(options.staticDir)).isDirectory());
  const parser = await productionParser();
  await mkdir(options.output, { recursive: false });
  const unavailable = options.state === "unavailable";
  const proof = {
    contract: unavailable
      ? "local-monitor-unavailable-browser/v1"
      : "local-real-monitor-browser/v1",
    acceptance_scope: unavailable
      ? "collection_failure_no_data"
      : options.state === "closed"
        ? "read_only_real_market_closed_state"
        : "read_only_real_quote_snapshot",
    status: "unknown",
    started_at: new Date().toISOString(),
    base: options.base,
    expected_source_id: options.sourceId,
    expected_instruments: options.instruments,
    expected_state: options.state,
    expected_error_code: options.errorCode,
    production_parser: {
      source_sha256: parser.source_sha256,
      typescript_version: parser.typescript_version,
    },
    static_dir: options.staticDir,
    requests: [],
    responses: [],
    widths: [],
    body_errors: [],
    page_errors: [],
    request_failures: [],
    browser_close_completed: false,
    browser_connected_after_close: null,
    limitations: unavailable
      ? "Collection-failure UI/API observation only. No market quote, successful source admission, real trading/closed quote, threshold crossing, natural collection interval or native service/Task lifecycle is proved. A planned next check is not a successful collection or evidence that the collector is still running. No write, source request or public data deployment is performed."
      : "Read-only UI/API observation. Source provenance, natural 300-second collection intervals, TEST threshold crossing, native service/Task lifecycle and public redistribution permission require separate original evidence. Closed rows prove identity/time and withdrawn prices, not visible trading quotes. The page refresh does not prove a new source fetch; it may overlap natural collection.",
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
      let phase = "initial_document";
      const firstResponse = proof.responses.length;
      const firstRequest = proof.requests.length;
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
          bytes: null,
          sha256: null,
          file: `response-${String(proof.responses.length + 1).padStart(3, "0")}.body`,
          body_semantics:
            "Actual Playwright decoded entity bytes; never synthesized or repaired",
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
            record.sha256 = digest(bytes);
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
      const monitorUrl = `${options.base}/api/v1/monitor`;
      const matchesMonitor = (response) =>
        response.url() === monitorUrl && response.request().method() === "GET";
      const observed = async (response) => {
        assert.equal(response.status(), 200);
        const value = JSON.parse((await response.body()).toString("utf8"));
        return assertObservedSnapshot(value, options, parser.parse);
      };
      const checkUi = async (snapshot) => {
        await expect(
          page.locator('[data-monitor-mode="real"] [data-sampled="true"]'),
        ).toBeVisible();
        await expect(
          page.getByText("每5分钟检查最新价格", { exact: true }),
        ).toBeVisible();
        await expect(page.locator(".monitor-status dt")).toHaveText([
          "上次采集 · 上海",
          "行情时间 · 上海",
          "预计下轮 · 上海",
        ]);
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
        await expect(
          page.getByText(/页面每60秒读取已存状态，刷新监控不会触发价格采集/),
        ).toBeVisible();
        if (unavailable) {
          await expect(
            page.getByText("最新价格采集未完成", { exact: true }),
          ).toBeVisible();
          await expect(
            page.getByText(/预计下轮不代表采集已成功/),
          ).toBeVisible();
          await expect(
            page.locator(".monitor-price, .monitor-event, .monitor-rule"),
          ).toHaveCount(0);
          await expect(
            page.getByRole("combobox", { name: "监控标的", exact: true }),
          ).toBeDisabled();
          await expect(
            page.getByText(expectedSourceFailureNotice(options.errorCode), {
              exact: true,
            }),
          ).toBeVisible();
        }
        if (options.state === "closed") {
          await expect(
            page.getByText("当前为非交易时段", { exact: true }),
          ).toBeVisible();
          await expect(
            page.locator(".monitor-instruments").getByText(/采集时样本延迟/),
          ).toHaveCount(0);
        }
        const rows = page.locator(".monitor-instrument");
        await expect(rows).toHaveCount(snapshot.instruments.length);
        for (let index = 0; index < snapshot.instruments.length; index++) {
          const item = snapshot.instruments[index];
          const row = rows.nth(index);
          await expect(row).toContainText(item.instrument_id);
          await expect(row).toContainText(item.name);
          await expect
            .poll(() =>
              row
                .locator(".monitor-price")
                .evaluate((node) => node.childNodes[0].textContent.trim()),
            )
            .toBe(options.state === "snapshot" ? item.last_price : "—");
          await expect(
            row.getByText(
              options.state === "snapshot" ? "截至上次采集" : "非交易时段",
              { exact: true },
            ),
          ).toBeVisible();
          await expect(row.locator(".monitor-instrument-time")).toContainText(
            stamp(item.quote_at),
          );
        }
        await expect(
          page.getByRole("button", { name: "刷新监控", exact: true }),
        ).toBeEnabled();
        assert.equal(
          await page.evaluate(
            () => document.documentElement.scrollWidth <= innerWidth,
          ),
          true,
        );
      };
      const [initialResponse, documentResponse] = await Promise.all([
        page.waitForResponse(matchesMonitor),
        page.goto(`${options.base}/?page=monitor`, {
          waitUntil: "domcontentloaded",
        }),
      ]);
      assert.equal(documentResponse?.status(), 200);
      const initial = await observed(initialResponse);
      await checkUi(initial);
      const documentIdentity = await page.evaluate(() => ({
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
      assertNoFactRenewal(initial, refreshed);
      await checkUi(refreshed);
      await page.screenshot({
        path: path.join(
          options.output,
          `${unavailable ? "local-monitor-unavailable" : "local-real-monitor"}-${width}.png`,
        ),
        fullPage: true,
        animations: "disabled",
      });
      await settle();
      const responses = proof.responses.slice(firstResponse);
      const requests = proof.requests.slice(firstRequest);
      assert.equal(
        responses.filter((item) => item.url === monitorUrl).length,
        2,
      );
      for (const record of responses) {
        const url = new URL(record.url);
        assert.equal(url.origin, options.base);
        assert.ok(record.sha256 && record.bytes !== null && record.headers);
        const raw = await readFile(path.join(options.output, record.file));
        assert.equal(raw.length, record.bytes);
        assert.equal(digest(raw), record.sha256);
        assert.equal(record.status, 200);
        if (url.pathname.startsWith("/api/")) {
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
            assertObservedSnapshot(
              JSON.parse(raw.toString("utf8")),
              options,
              parser.parse,
            );
          }
        } else {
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
          const local = await readFile(path.join(options.staticDir, filename));
          assert.equal(
            record.sha256,
            digest(local),
            `Actual static asset differs from the frozen build: ${filename}`,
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
        assert.equal(request.method, "GET");
        const url = new URL(request.url);
        assert.equal(url.origin, options.base);
        if (url.pathname.startsWith("/api/"))
          assert.ok(
            allowedApi.has(url.pathname + url.search),
            `Unexpected API read: ${url.pathname + url.search}`,
          );
        assert.ok(request.headers);
        assert.ok(
          !request.headers.some((header) =>
            ["cookie", "authorization", "x-laicai-csrf"].includes(
              header.name.toLowerCase(),
            ),
          ),
        );
      }
      assert.ok(
        responses.some((item) => item.type === "script") &&
          responses.some((item) => item.type === "stylesheet"),
      );
      proof.widths.push({
        width,
        status: "verified",
        no_horizontal_overflow: true,
        document: documentIdentity,
        monitor_reads: 2,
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
      acceptance_scope: proof.acceptance_scope,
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
      "node scripts/verify_local_real_monitor_browser.mjs --url http://127.0.0.1:<owned-port> --output <new-absolute-artifacts-directory> --static-dir <frozen-normal-build> --expected-source-id <exact-id> --expected-instruments <comma-separated-real-ids> --expected-state snapshot|closed\n",
    );
  if (!options)
    process.stdout.write(
      "Failure UI only: same --url/--output/--static-dir with --expected-state unavailable --expected-error-code <exact-source-failure-code>; source and instrument arguments are forbidden\n",
    );
}
