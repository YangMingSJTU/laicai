/** Finite normal-API TEST sampling checks. No browser routing or injected fixtures. */
import assert from "node:assert/strict";
import {
  chromium,
  expect,
} from "../frontend/node_modules/@playwright/test/index.mjs";
import { mkdir, writeFile } from "node:fs/promises";
import { createHash } from "node:crypto";
import path from "node:path";
import process from "node:process";

const args = process.argv.slice(2);
const options = Object.fromEntries(
  Array.from({ length: args.length / 2 }, (_, index) => [
    args[index * 2],
    args[index * 2 + 1],
  ]),
);
assert.equal(args.length, 4);
assert.deepEqual(Object.keys(options).sort(), ["--output", "--url"]);
const base = options["--url"];
const output = options["--output"];
assert.match(base ?? "", /^http:\/\/127\.0\.0\.1:[1-9]\d{0,4}$/);
assert.ok(path.isAbsolute(output ?? ""));
await mkdir(output, { recursive: false });
const proof = {
  contract: "five-minute-monitor-browser-test/v1",
  status: "unknown",
  syntheticTestSource: true,
  started_at: new Date().toISOString(),
  base,
  widths: [],
  body_errors: [],
  request_failures: [],
  browser_close_completed: false,
  browser_connected_after_close: null,
  limitations:
    "Owned TEST HTTP/UI reading only; this does not grant or prove a real public source, real行情, minute bars/MA/volume analysis, continuous operation or trading.",
};
const save = () =>
  writeFile(
    path.join(output, "browser-proof.json"),
    JSON.stringify(proof, null, 2) + "\n",
  );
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
    const pending = [];
    const resources = [];
    const requests = [];
    const errors = [];
    page.on("pageerror", (error) => errors.push(error.message));
    page.on("requestfailed", (request) =>
      proof.request_failures.push({
        width,
        url: request.url(),
        failure: request.failure()?.errorText ?? "unknown",
      }),
    );
    page.on("request", (request) =>
      requests.push({
        url: request.url(),
        method: request.method(),
        resource_type: request.resourceType(),
      }),
    );
    page.on("response", (response) => {
      const record = {
        url: response.url(),
        status: response.status(),
        type: response.request().resourceType(),
        headers: null,
        bytes: null,
        sha256: null,
        file: `resource-${width}-${resources.length + 1}.body`,
      };
      resources.push(record);
      pending.push(
        (async () => {
          record.headers = await response.headersArray();
          const bytes = await response.body();
          assert.ok(bytes.length <= 8 * 1024 * 1024);
          record.bytes = bytes.length;
          record.sha256 = createHash("sha256").update(bytes).digest("hex");
          await writeFile(path.join(output, record.file), bytes, {
            flag: "wx",
          });
        })().catch(() =>
          proof.body_errors.push({
            width,
            url: record.url,
            kind: "actual_body_or_headers_uncollected",
          }),
        ),
      );
    });
    const [initialResponse] = await Promise.all([
      page.waitForResponse(
        (response) => response.url() === `${base}/api/v1/monitor`,
      ),
      page.goto(`${base}/?page=monitor`, { waitUntil: "domcontentloaded" }),
    ]);
    assert.equal(initialResponse.status(), 200);
    const initial = await initialResponse.json();
    assert.equal(initial.contract, "intraday-monitor/v2");
    assert.equal(initial.collection_interval_seconds, 300);
    assert.equal(initial.poll_interval_seconds, 60);
    assert.equal(initial.time_policy, "five-minute-snapshot/v1");
    assert.equal(initial.availability, "scheduled");
    assert.ok(
      initial.instruments.length > 0 &&
        initial.instruments.every((item) =>
          item.instrument_id.startsWith("TEST:"),
        ),
    );
    assert.ok(
      initial.alerts.some(
        (alert) => alert.time_policy === "five-minute-snapshot/v1",
      ),
    );
    await expect(
      page.locator('[data-monitor-mode="real"] [data-sampled="true"]'),
    ).toBeVisible();
    await expect(
      page.getByText("每5分钟检查最新价格", { exact: true }),
    ).toBeVisible();
    await expect(
      page.getByText("上次采集 · 上海", { exact: true }),
    ).toBeVisible();
    await expect(
      page.getByText("预计下轮 · 上海", { exact: true }),
    ).toBeVisible();
    await expect(
      page.getByRole("heading", { name: "价格提醒", exact: true }),
    ).toBeVisible();
    await expect(page.getByText(/本次检查发现越过/).first()).toBeVisible();
    const rows = page.locator(".monitor-instrument");
    await expect(rows).toHaveCount(initial.instruments.length);
    for (let index = 0; index < initial.instruments.length; index++) {
      const item = initial.instruments[index];
      await expect(rows.nth(index)).toContainText(item.name);
      if (item.availability === "snapshot") {
        assert.equal(
          await rows
            .nth(index)
            .locator(".monitor-price")
            .evaluate((node) => node.childNodes[0].textContent.trim()),
          item.last_price,
        );
        await expect(
          rows.nth(index).getByText("截至上次采集", { exact: true }),
        ).toBeVisible();
      }
    }
    const nav = page.getByRole("navigation", { name: "主导航", exact: true });
    assert.equal(
      await nav.getByRole("button", { name: "策略", exact: true }).isVisible(),
      false,
    );
    await nav.getByText("高级工具", { exact: true }).click();
    await expect(
      nav.getByRole("button", { name: "策略", exact: true }),
    ).toBeVisible();
    await nav.getByText("高级工具", { exact: true }).click();
    assert.equal(
      await nav.getByRole("button", { name: "策略", exact: true }).isVisible(),
      false,
    );
    const [refreshedResponse] = await Promise.all([
      page.waitForResponse(
        (response) => response.url() === `${base}/api/v1/monitor`,
      ),
      page.getByRole("button", { name: "刷新监控", exact: true }).click(),
    ]);
    assert.equal(refreshedResponse.status(), 200);
    const refreshed = await refreshedResponse.json();
    assert.equal(refreshed.contract, "intraday-monitor/v2");
    assert.equal(refreshed.last_success_at, initial.last_success_at);
    assert.equal(
      refreshed.next_expected_check_at,
      initial.next_expected_check_at,
    );
    assert.equal(refreshed.snapshot_expires_at, initial.snapshot_expires_at);
    assert.deepEqual(refreshed.instruments, initial.instruments);
    await expect(
      page.getByRole("button", { name: "刷新监控", exact: true }),
    ).toBeEnabled();
    const noOverflow = await page.evaluate(
      () => document.documentElement.scrollWidth <= innerWidth,
    );
    assert.equal(noOverflow, true);
    await page.screenshot({
      path: path.join(output, `monitor-five-minute-${width}.png`),
      fullPage: true,
      animations: "disabled",
    });
    await Promise.all(pending);
    assert.deepEqual(errors, []);
    assert.ok(
      resources.some((record) => new URL(record.url).pathname.endsWith(".js")),
    );
    assert.ok(
      resources.some((record) => new URL(record.url).pathname.endsWith(".css")),
    );
    for (const record of resources) {
      assert.equal(new URL(record.url).origin, base);
      assert.ok(record.file && record.sha256 && record.headers);
      if (
        ["document", "script", "stylesheet"].includes(record.type) ||
        record.url === `${base}/api/v1/monitor`
      )
        assert.equal(record.status, 200);
      if (record.url === `${base}/api/v1/monitor`)
        assert.ok(
          record.headers.some(
            (header) =>
              header.name.toLowerCase() === "cache-control" &&
              header.value
                .split(",")
                .some((value) => value.trim() === "no-store"),
          ),
        );
      assert.equal(
        /\/assets\/(?:StrategyWorkspace|SimulationWorkspace|ReleaseFocus|PredictionFocus|MarketRuleFocus)-[^/]+\.js$/.test(
          new URL(record.url).pathname,
        ),
        false,
      );
    }
    assert.ok(requests.every((request) => request.method === "GET"));
    assert.equal(
      requests.some((request) =>
        /\/api\/v1\/(?:accounts|strategies|backtests)/.test(request.url),
      ),
      false,
    );
    proof.widths.push({
      width,
      noOverflow,
      status: "verified",
      requests,
      resources,
      source_quote_times: initial.instruments.map((item) => ({
        instrument_id: item.instrument_id,
        quote_at: item.quote_at,
        received_at: item.received_at,
      })),
      last_success_at: initial.last_success_at,
      next_expected_check_at: initial.next_expected_check_at,
    });
    await context.close();
    await Promise.all(pending);
    await save();
  }
  assert.deepEqual(proof.body_errors, []);
  assert.deepEqual(proof.request_failures, []);
  passed = true;
} catch (error) {
  proof.failure = {
    name: error.name,
    message: String(error.message).slice(0, 4000),
  };
} finally {
  if (browser) {
    try {
      await browser.close();
      proof.browser_close_completed = true;
      proof.browser_connected_after_close = browser.isConnected();
    } catch {
      proof.browser_close_error = "unconfirmed";
    }
  }
  proof.finished_at = new Date().toISOString();
  if (
    passed &&
    proof.browser_close_completed &&
    !proof.browser_connected_after_close
  )
    proof.status = "verified";
  await save();
}
process.stdout.write(
  JSON.stringify({
    status: proof.status,
    proof: path.join(output, "browser-proof.json"),
    widths: proof.widths.map((item) => item.width),
  }) + "\n",
);
if (proof.status !== "verified") process.exitCode = 1;
