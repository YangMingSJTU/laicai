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

const PAGES = "https://yangmingsjtu.github.io/laicai/";
const PAGES_ORIGIN = "https://yangmingsjtu.github.io";
const API_ORIGIN = "https://legion2022.tail01ae2e.ts.net";
const API = `${API_ORIGIN}/api/v1/monitor`;
const HOST = "legion2022.tail01ae2e.ts.net";
const ROOT = resolve(dirname(fileURLToPath(import.meta.url)), "..");
const hash = (bytes) => createHash("sha256").update(bytes).digest("hex");

/** Only the actual, unconfigured public response is admitted by this acceptance. */
export function assertUnconfiguredMonitor(body) {
  assert.ok(body && typeof body === "object" && !Array.isArray(body));
  assert.ok(
    ["intraday-monitor/v1", "intraday-monitor/v2"].includes(body.contract),
    "A known monitor contract is required",
  );
  const sampled = body.contract === "intraday-monitor/v2";
  const keys = [
    "contract",
    "checked_at",
    "quote_status",
    "fresh_until",
    "poll_interval_seconds",
    "source_id",
    "last_error_code",
    "instruments",
    "rules",
    "alerts",
    "alert_limit",
    "has_more_alerts",
    ...(sampled
      ? [
          "collection_interval_seconds",
          "time_policy",
          "last_success_at",
          "next_expected_check_at",
          "snapshot_expires_at",
          "availability",
        ]
      : []),
  ];
  assert.deepEqual(
    Object.keys(body).sort(),
    keys.sort(),
    "Closed monitor keys",
  );
  assert.equal(typeof body.checked_at, "string");
  assert.match(
    body.checked_at,
    /^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d{1,7})?(?:Z|\+00:00)$/,
  );
  assert.ok(Number.isFinite(Date.parse(body.checked_at)));
  assert.equal(
    new Date(Date.parse(body.checked_at)).toISOString().slice(0, 19),
    body.checked_at.slice(0, 19),
    "The checked clock must be a valid UTC calendar time",
  );
  assert.equal(body.quote_status, "unconfigured");
  assert.equal(body.poll_interval_seconds, 60);
  assert.equal(body.fresh_until, null);
  assert.equal(body.source_id, null);
  assert.equal(body.last_error_code, null);
  assert.equal(body.alert_limit, 50);
  assert.equal(body.has_more_alerts, false);
  for (const key of ["instruments", "rules", "alerts"])
    assert.deepEqual(body[key], []);
  if (sampled) {
    assert.equal(body.collection_interval_seconds, 300);
    assert.equal(body.time_policy, "five-minute-snapshot/v1");
    assert.equal(body.availability, "unconfigured");
    for (const key of [
      "last_success_at",
      "next_expected_check_at",
      "snapshot_expires_at",
    ])
      assert.equal(body[key], null, `Unconfigured ${key} must be null`);
  }
  return sampled ? "价格采集尚未配置" : "分钟行情尚未配置";
}

function argumentsFrom(argv) {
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
  const transport = result["--transport"] ?? "forced-public-ip";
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
  return {
    publication: resolve(result["--publication"]),
    ip,
    output,
    transport,
    independentTcpProof: result["--independent-tcp-proof"]
      ? resolve(result["--independent-tcp-proof"])
      : null,
  };
}

async function run(options) {
  const publicationBytes = await readFile(options.publication);
  const publication = JSON.parse(publicationBytes.toString("utf8"));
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
    contract: "public-monitor-pages-browser/v1",
    status: "unknown",
    started_at: new Date().toISOString(),
    pages_url: PAGES,
    api_origin: API_ORIGIN,
    forced_public_ip:
      options.transport === "forced-public-ip" ? options.ip : null,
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
    limitations:
      "Finite HTTPS reading with no configured database or price source; no nonempty行情, collector, notification delivery, continuous uptime or trading proof. A v2 300-second collection policy is distinct from 60-second saved-state reads. Normal-browser mode records actual proxy/remote peers and does not prove forced public-IP routing. A separate TCP proof never changes this browser transport claim.",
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
    for (const width of [1440, 390]) {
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
        const snapshot = JSON.parse((await response.body()).toString("utf8"));
        const status = assertUnconfiguredMonitor(snapshot);
        await expect(page.getByText(status, { exact: true })).toBeVisible();
        if (snapshot.contract === "intraday-monitor/v2") {
          await expect(
            page.getByText("每5分钟检查最新价格", { exact: true }),
          ).toBeVisible();
          await expect(page.locator(".public-status dt")).toHaveText([
            "上次采集 · 上海",
            "行情时间 · 上海",
            "预计下轮 · 上海",
          ]);
          await expect(page.locator(".public-status dd")).toHaveText([
            "尚无数据",
            "尚无数据",
            "尚无数据",
          ]);
        } else {
          await expect(
            page.getByText("每5分钟检查最新价格", { exact: true }),
          ).toHaveCount(0);
        }
        await expect(
          page.getByRole("button", { name: "刷新行情", exact: true }),
        ).toBeEnabled();
        assert.equal(await page.getByRole("textbox").count(), 0);
        assert.equal(await page.getByRole("combobox").count(), 0);
        assert.equal(
          await page
            .getByRole("button", { name: /登录|添加|启用|停用|高级|账户|审计/ })
            .count(),
          0,
        );
        assert.equal(await page.locator(".public-quote-price").count(), 0);
        assert.equal(
          await page
            .locator(".public-rules-list li, .public-events-list li")
            .count(),
          0,
        );
        assert.equal(
          await page.evaluate(
            () => document.documentElement.scrollWidth <= innerWidth,
          ),
          true,
        );
        uiContracts.push(snapshot.contract);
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
        page.getByRole("button", { name: "刷新行情", exact: true }).click(),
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
          const body = JSON.parse(
            (
              await readFile(resolve(options.output, record.body_file))
            ).toString("utf8"),
          );
          assertUnconfiguredMonitor(body);
          record.monitor_contract = body.contract;
          if (body.contract === "intraday-monitor/v2") {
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
      for (const request of requests) {
        const url = new URL(request.url);
        assert.equal(request.method, "GET");
        if (url.origin === API_ORIGIN) {
          assert.equal(request.url, API);
          const names = request.headers.map((header) =>
            header.name.toLowerCase(),
          );
          assert.equal(names.includes("cookie"), false);
          assert.equal(names.includes("authorization"), false);
          assert.equal(names.includes("x-laicai-csrf"), false);
        } else assert.equal(url.origin, PAGES_ORIGIN);
      }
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
      "node scripts/verify_public_monitor_browser.mjs --publication <original-publication.json> --public-ip <verified-public-IPv4> --output <new-artifacts-directory> [--transport forced-public-ip|normal-browser] [--independent-tcp-proof <original-proof.json>]\n",
    );
}
