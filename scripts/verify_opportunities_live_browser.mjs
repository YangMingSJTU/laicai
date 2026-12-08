/** Real anonymous Pages reads. No route/fixture, local server, source call or model invocation. */
import assert from "node:assert/strict";
import { createHash } from "node:crypto";
import { lstat, mkdir, readFile, writeFile } from "node:fs/promises";
import { dirname, isAbsolute, relative, resolve } from "node:path";
import { fileURLToPath } from "node:url";
import {
  chromium,
  expect,
} from "../frontend/node_modules/@playwright/test/index.mjs";
import ts from "../frontend/node_modules/typescript/lib/typescript.js";
import {
  admitPublicMonitor,
  productionPublicParser,
  strictPublicJson,
} from "./public_monitor_contract.mjs";

const ROOT = resolve(dirname(fileURLToPath(import.meta.url)), "..");
const PAGES = "https://yangmingsjtu.github.io/laicai/";
const API_ORIGIN = "https://legion2022.tail01ae2e.ts.net";
const PAGES_ORIGIN = new URL(PAGES).origin;
const OPPORTUNITIES = `${API_ORIGIN}/api/v1/opportunities`;
const MONITOR = `${API_ORIGIN}/api/v1/monitor`;
const BASE = ["STOCK:SH.600519", "ETF:SH.510300"];
const sha = (raw) => createHash("sha256").update(raw).digest("hex");
const realStock = (value) =>
  typeof value === "string" && /^STOCK:SH\.6\d{5}$/.test(value);
const sameIds = (actual, expected) =>
  assert.deepEqual([...actual].sort(), [...expected].sort());

export function argumentsFrom(argv) {
  if (argv.length === 1 && argv[0] === "--help") return null;
  const args = {};
  for (let i = 0; i < argv.length; i += 2) {
    const key = argv[i];
    assert.ok(
      [
        "--publication",
        "--output",
        "--expected-analysis-id",
        "--expected-candidates",
        "--expected-state",
      ].includes(key),
    );
    assert.ok(argv[i + 1] && !Object.hasOwn(args, key));
    args[key] = argv[i + 1];
  }
  for (const key of [
    "--publication",
    "--output",
    "--expected-analysis-id",
    "--expected-candidates",
  ])
    assert.ok(args[key]);
  assert.ok(isAbsolute(args["--publication"]) && isAbsolute(args["--output"]));
  assert.match(args["--expected-analysis-id"], /^[a-f0-9]{64}$/);
  const candidates = args["--expected-candidates"].split(",");
  assert.ok(candidates.length === 5 && candidates.every(realStock));
  assert.equal(new Set(candidates).size, 5);
  assert.ok(
    args["--expected-state"] === undefined ||
      ["closed", "snapshot", "history"].includes(args["--expected-state"]),
  );
  const output = resolve(args["--output"]);
  const inside = relative(resolve(ROOT, "artifacts"), output);
  assert.ok(inside && !inside.startsWith("..") && !isAbsolute(inside));
  return {
    publication: resolve(args["--publication"]),
    output,
    analysisId: args["--expected-analysis-id"],
    candidates,
    instruments: [...new Set([...BASE, ...candidates])],
    expectedState: args["--expected-state"] ?? null,
  };
}

export function assertPublication(value) {
  assert.equal(value.contract, "public-pages-publication/v1");
  assert.equal(value.api_origin, API_ORIGIN);
  assert.equal(value.pages_url, PAGES);
  assert.ok(
    [
      "assets_pushed_pages_unconfirmed",
      "pages_configured_deployment_pending",
      "deployed",
      "published",
    ].includes(value.status),
  );
  assert.match(value.commit ?? "", /^[a-f0-9]{40}$/);
  assert.ok(
    value.files &&
      typeof value.files === "object" &&
      !Array.isArray(value.files),
  );
  for (const [file, hash] of Object.entries(value.files)) {
    assert.ok(
      ["index.html", ".nojekyll", "public-monitor-config.json"].includes(
        file,
      ) ||
        /^assets\/[A-Za-z0-9_.-]+\.(?:js|css|svg|png|webp|woff2|ico)$/.test(
          file,
        ),
    );
    assert.match(hash, /^[a-f0-9]{64}$/);
  }
  assert.ok(
    ["index.html", "public-monitor-config.json"].every((key) =>
      Object.hasOwn(value.files, key),
    ),
  );
  assert.ok(Object.keys(value.files).some((key) => key.endsWith(".js")));
  assert.ok(Object.keys(value.files).some((key) => key.endsWith(".css")));
  return value;
}

export async function productionOpportunitiesParser() {
  const file = resolve(ROOT, "frontend/src/opportunities/contract.ts");
  const before = await lstat(file);
  assert.ok(
    before.isFile() &&
      !before.isSymbolicLink() &&
      before.nlink === 1 &&
      before.size <= 128 * 1024,
  );
  const raw = await readFile(file);
  const after = await lstat(file);
  assert.equal(before.ino, after.ino);
  assert.equal(before.mtimeMs, after.mtimeMs);
  assert.equal(after.nlink, 1);
  assert.equal(raw.length, before.size);
  const tree = ts.createSourceFile(
    file,
    raw.toString("utf8"),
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
  );
  const compiled = ts.transpileModule(raw.toString("utf8"), {
    compilerOptions: {
      module: ts.ModuleKind.ESNext,
      target: ts.ScriptTarget.ES2022,
    },
    reportDiagnostics: true,
  });
  assert.ok(
    !(compiled.diagnostics ?? []).some(
      (item) => item.category === ts.DiagnosticCategory.Error,
    ),
  );
  const module = await import(
    `data:text/javascript;base64,${Buffer.from(compiled.outputText).toString("base64")}`
  );
  assert.equal(typeof module.parseOpportunities, "function");
  assert.equal(typeof module.parseOpportunityHistory, "function");
  return {
    parse: module.parseOpportunities,
    history: module.parseOpportunityHistory,
    sha256: sha(raw),
    typescript_version: ts.version,
  };
}

export function assertAnonymousRequest(row) {
  const url = new URL(row.url);
  assert.equal(row.method, "GET");
  assert.ok(
    [PAGES_ORIGIN, API_ORIGIN].includes(url.origin),
    "Unexpected network destination; local models must never be contacted automatically",
  );
  assert.equal(url.search, "");
  assert.equal(url.hash, "");
  assert.ok(Array.isArray(row.headers));
  if (url.origin === API_ORIGIN) {
    assert.ok(
      [
        "/api/v1/monitor",
        "/api/v1/opportunities",
        "/api/v1/opportunities/history",
      ].includes(url.pathname) ||
        /^\/api\/v1\/opportunities\/history\/[a-f0-9]{64}$/.test(url.pathname),
    );
    const names = row.headers.map(({ name }) => name.toLowerCase());
    assert.ok(
      !names.some((name) =>
        ["cookie", "authorization", "x-laicai-csrf"].includes(name),
      ),
    );
  }
}

export function admitOpportunities(raw, options, parser, observedAt) {
  const value = parser.parse(strictPublicJson(raw));
  assert.ok(["ready", "expired"].includes(value.status));
  assert.equal(value.analysis?.id, options.analysisId);
  assert.equal(value.analysis.public_eligible, true);
  assert.equal(value.analysis.universe_id, "sse50");
  assert.equal(value.analysis.coverage.universe_count, 50);
  assert.ok(Date.parse(value.checked_at) <= observedAt);
  assert.ok(
    value.status === "expired"
      ? Date.parse(value.analysis.valid_until) <= observedAt
      : observedAt < Date.parse(value.analysis.valid_until),
    "A formerly ready body cannot renew its analysis at the actual observation time",
  );
  sameIds(
    value.candidates.map((item) => item.instrument_id),
    options.candidates,
  );
  assert.ok(
    value.candidates.every(
      (item) => realStock(item.instrument_id) && !/TEST|DEMO/i.test(item.name),
    ),
  );
  for (const item of value.candidates) {
    if (item.quote)
      assert.equal(item.quote.source_id, "tencent-local-monitor-v1");
    if (["watch", "entry_condition_met"].includes(item.state))
      assert.ok(
        observedAt < Date.parse(item.state_valid_until),
        "An old response cannot retain current entry qualification",
      );
  }
  return value;
}

export function frozenRecommendation(value) {
  const criteria = [
    "id",
    "instrument_id",
    "name",
    "rank",
    "reference_close",
    "entry_low",
    "entry_high",
    "invalidation_below",
    "metrics",
    "reasons",
    "risk_flags",
  ];
  return structuredClone({
    analysis: value.analysis,
    candidates: value.candidates.map((item) =>
      Object.fromEntries(criteria.map((key) => [key, item[key]])),
    ),
  });
}

export function assertFrozenRecommendation(value, original) {
  assert.deepEqual(
    frozenRecommendation(value),
    original,
    "Original analysis and complete candidate criteria must remain unchanged",
  );
}

export function assertFrozenHistoryItem(value, original) {
  const { candidate_count: count, ...analysis } = value;
  assert.deepEqual(
    analysis,
    original.analysis,
    "History summary must bind every original analysis field",
  );
  assert.equal(count, original.candidates.length);
}

export async function admitMonitor(raw, options, parser, observedAt) {
  const { snapshot, receipt } = await admitPublicMonitor(raw, {
    requireV3: true,
    parser,
  });
  assert.equal(snapshot.source_id, "tencent-local-monitor-v1");
  sameIds(
    snapshot.instruments.map((item) => item.instrument_id),
    options.instruments,
  );
  assert.equal(snapshot.collection_interval_seconds, 300);
  assert.equal(snapshot.poll_interval_seconds, 60);
  assert.ok(Date.parse(snapshot.checked_at) <= observedAt);
  const current = snapshot.instruments.filter(
    (item) => item.availability === "snapshot" && item.last_price !== null,
  );
  const sourceFresh =
    current.length === options.instruments.length &&
    current.every(
      (item) =>
        Date.parse(item.fresh_until) > observedAt &&
        Date.parse(item.snapshot_expires_at) > observedAt,
    );
  if (options.expectedState === "snapshot") {
    assert.equal(snapshot.quote_status, "ready");
    assert.equal(snapshot.availability, "scheduled");
    assert.ok(
      sourceFresh,
      "Snapshot expectation requires original quote freshness, not only display retention",
    );
  } else if (options.expectedState === "closed") {
    assert.equal(snapshot.quote_status, "ready");
    assert.equal(snapshot.availability, "scheduled");
    assert.ok(
      snapshot.instruments.every(
        (item) => item.availability === "closed" && item.last_price === null,
      ),
    );
    assert.ok(Date.parse(snapshot.last_success_at) + 330_000 > observedAt);
  } else if (options.expectedState === "history") {
    assert.ok(["unavailable", "overdue"].includes(snapshot.availability));
    assert.ok(
      snapshot.instruments.some((item) => item.last_known_quote !== null),
    );
    assert.ok(snapshot.instruments.every((item) => item.last_price === null));
    assert.ok(snapshot.alerts.every((item) => item.active === false));
  }
  return { snapshot, receipt, source_quote_fresh_at_observation: sourceFresh };
}

async function assertHome(page, value) {
  await expect(
    page.getByRole("heading", { name: "先选对，再等机会。", exact: true }),
  ).toBeVisible();
  await expect(
    page.getByText(`上证50范围 · 依据 ${value.analysis.as_of} 日线`, {
      exact: false,
    }),
  ).toBeVisible();
  await expect(page.locator(".opp-card")).toHaveCount(5);
  for (const item of value.candidates) {
    const card = page.locator(
      `.opp-card[data-instrument="${item.instrument_id}"]`,
    );
    await expect(
      card.getByRole("heading", { name: item.name, exact: true }),
    ).toBeVisible();
    await expect(card.locator(".opp-entry")).toContainText(item.entry_low);
    await expect(card.locator(".opp-entry")).toContainText(item.entry_high);
    await expect(card.locator(".opp-entry")).toContainText(
      item.invalidation_below,
    );
    if (value.status === "expired") {
      await expect(card.locator(".opp-state")).toHaveText("历史推荐 · 已到期");
      await expect(card.locator(".opp-price > strong")).toHaveText("—");
    }
    const active =
      (await card.locator(".opp-state").getAttribute("data-active")) === "true";
    if (active) {
      assert.equal(item.state, "entry_condition_met");
      assert.ok(Date.now() < Date.parse(value.analysis.valid_until));
      assert.ok(Date.now() < Date.parse(item.state_valid_until));
    }
  }
  await expect(
    page.getByRole("button", { name: "更新结果", exact: true }),
  ).toBeVisible();
  assert.equal(
    await page.evaluate(
      () => document.documentElement.scrollWidth > innerWidth,
    ),
    false,
  );
}

export async function run(options) {
  const opportunityParser = await productionOpportunitiesParser();
  const monitorParser = await productionPublicParser();
  const publicationRaw = await readFile(options.publication);
  const publication = assertPublication(strictPublicJson(publicationRaw));
  await mkdir(options.output, { recursive: false });
  const runnerRaw = await readFile(fileURLToPath(import.meta.url));
  await writeFile(resolve(options.output, "runner.original.mjs"), runnerRaw, {
    flag: "wx",
  });
  await writeFile(
    resolve(options.output, "publication.original.json"),
    publicationRaw,
    { flag: "wx" },
  );
  const proof = {
    contract: "opportunities-live-pages-browser/v1",
    status: "unknown",
    started_at: new Date().toISOString(),
    pages_url: PAGES,
    api_origin: API_ORIGIN,
    network_mode: "normal_browser_transport_observed",
    forced_public_ip: null,
    expected_analysis_id: options.analysisId,
    expected_candidates: options.candidates,
    expected_instruments: options.instruments,
    expected_quote_state: options.expectedState,
    publication: {
      path: options.publication,
      sha256: sha(publicationRaw),
      commit: publication.commit,
    },
    runner_sha256: sha(runnerRaw),
    production_parsers: {
      opportunities: opportunityParser.sha256,
      monitor: monitorParser.parser_sha256,
      typescript: ts.version,
    },
    limitations:
      "Finite anonymous real HTTPS/DOM/IndexedDB reads only. Actual peer may be a local proxy; no public IP pin proof. No source, trading, AI inference, always-fresh quote, continuous uptime or provider redistribution permission claim.",
    widths: [],
    responses: [],
    requests: [],
    body_errors: [],
    page_errors: [],
    request_failures: [],
    browser_close_completed: false,
    browser_connected_after_close: null,
  };
  const save = () =>
    writeFile(
      resolve(options.output, "proof.json"),
      JSON.stringify(proof, null, 2) + "\n",
    );
  await save();
  let browser,
    completed = false;
  const pending = [];
  try {
    browser = await chromium.launch({ headless: true });
    proof.browser_version = browser.version();
    for (const width of [1440, 1024, 768, 390]) {
      const context = await browser.newContext({
        viewport: { width, height: 960 },
        locale: "zh-CN",
        reducedMotion: "reduce",
        serviceWorkers: "block",
        ignoreHTTPSErrors: false,
      });
      const page = await context.newPage();
      const cdp = await context.newCDPSession(page);
      await cdp.send("Network.enable");
      await cdp.send("Network.setCacheDisabled", { cacheDisabled: true });
      let phase = "home",
        ordinal = 0;
      const start = proof.responses.length;
      page.on("pageerror", (error) =>
        proof.page_errors.push({ width, phase, name: error.name }),
      );
      page.on("requestfailed", (request) =>
        proof.request_failures.push({
          width,
          phase,
          url: request.url(),
          error: request.failure()?.errorText,
        }),
      );
      page.on("request", (request) => {
        const row = {
          width,
          phase,
          url: request.url(),
          method: request.method(),
          resource_type: request.resourceType(),
          headers: null,
        };
        proof.requests.push(row);
        pending.push(
          request
            .headersArray()
            .then((headers) => {
              row.headers = headers;
            })
            .catch(() =>
              proof.body_errors.push({
                width,
                phase: row.phase,
                url: row.url,
                kind: "request_headers_uncollected",
              }),
            ),
        );
      });
      page.on("response", (response) => {
        const row = {
          width,
          phase,
          ordinal: ++ordinal,
          url: response.url(),
          status: response.status(),
          observed_at: new Date().toISOString(),
          headers: null,
          server_addr: null,
          security_details: null,
          body_semantics:
            "Actual Playwright decoded entity bytes; not raw TLS or compressed transfer bytes.",
          file: null,
          sha256: null,
          bytes: null,
        };
        proof.responses.push(row);
        pending.push(
          (async () => {
            row.headers = await response.headersArray();
            row.server_addr = await response.serverAddr();
            row.security_details = await response.securityDetails();
            const raw = await response.body();
            assert.ok(raw.length <= 8 * 1024 * 1024);
            row.file = `${width}-${String(row.ordinal).padStart(3, "0")}.body`;
            await writeFile(resolve(options.output, row.file), raw, {
              flag: "wx",
            });
            row.sha256 = sha(raw);
            row.bytes = raw.length;
          })().catch(() =>
            proof.body_errors.push({
              width,
              phase: row.phase,
              url: row.url,
              kind: "actual_body_or_metadata_uncollected",
            }),
          ),
        );
      });
      const opportunityResponse = () =>
        page.waitForResponse(
          (r) => r.url() === OPPORTUNITIES && r.request().method() === "GET",
        );
      const [initial, opened] = await Promise.all([
        opportunityResponse(),
        page.goto(PAGES, { waitUntil: "domcontentloaded" }),
      ]);
      assert.equal(opened?.status(), 200);
      assert.equal(page.url(), PAGES);
      const initialValue = admitOpportunities(
        await initial.body(),
        options,
        opportunityParser,
        Date.now(),
      );
      if (proof.frozen_recommendation)
        assertFrozenRecommendation(initialValue, proof.frozen_recommendation);
      else {
        proof.frozen_recommendation = frozenRecommendation(initialValue);
        proof.frozen_recommendation_sha256 = sha(
          Buffer.from(JSON.stringify(proof.frozen_recommendation)),
        );
        proof.first_snapshot_body_sha256 = sha(await initial.body());
      }
      await assertHome(page, initialValue);
      const selected = initialValue.candidates[0];
      const card = page.locator(
        `.opp-card[data-instrument="${selected.instrument_id}"]`,
      );
      await card.getByRole("button", { name: "加入观察", exact: true }).click();
      await expect(
        card.getByRole("button", { name: "已加入观察", exact: true }),
      ).toBeVisible();
      await page.screenshot({
        path: resolve(options.output, `home-${width}.png`),
        fullPage: true,
        animations: "disabled",
      });
      const firstDocument = await page.evaluate(() => performance.timeOrigin);
      phase = "reload_favorite";
      const [reload] = await Promise.all([
        opportunityResponse(),
        page.reload({ waitUntil: "domcontentloaded" }),
      ]);
      assert.notEqual(
        await page.evaluate(() => performance.timeOrigin),
        firstDocument,
      );
      const reloaded = admitOpportunities(
        await reload.body(),
        options,
        opportunityParser,
        Date.now(),
      );
      assertFrozenRecommendation(reloaded, proof.frozen_recommendation);
      await assertHome(page, reloaded);
      await expect(
        page
          .locator(`.opp-card[data-instrument="${selected.instrument_id}"]`)
          .getByRole("button", { name: "已加入观察", exact: true }),
      ).toBeVisible();
      await page.getByRole("button", { name: /我的观察/ }).click();
      await expect(
        page.getByRole("heading", { name: "我的观察", exact: true }),
      ).toBeVisible();
      await expect(
        page.getByRole("heading", { name: selected.name, exact: true }),
      ).toBeVisible();
      assert.equal(
        await page.evaluate(
          () => document.documentElement.scrollWidth > innerWidth,
        ),
        false,
      );
      phase = "history";
      const [history] = await Promise.all([
        page.waitForResponse((r) => r.url() === `${OPPORTUNITIES}/history`),
        page.getByRole("button", { name: "推荐记录", exact: true }).click(),
      ]);
      const historyValue = opportunityParser.history(
        strictPublicJson(await history.body()),
      );
      const row = historyValue.items.find(
        (item) => item.id === options.analysisId,
      );
      assert.ok(row && row.public_eligible && row.candidate_count === 5);
      assertFrozenHistoryItem(row, proof.frozen_recommendation);
      const historyButtons = page.locator(".opp-history-list > button");
      await expect(historyButtons).toHaveCount(historyValue.items.length);
      const historyButton = historyButtons.nth(
        historyValue.items.findIndex((item) => item.id === options.analysisId),
      );
      await expect(historyButton).toContainText(row.as_of);
      const [detail] = await Promise.all([
        page.waitForResponse(
          (r) => r.url() === `${OPPORTUNITIES}/history/${options.analysisId}`,
        ),
        historyButton.click(),
      ]);
      const originalDetail = admitOpportunities(
        await detail.body(),
        options,
        opportunityParser,
        Date.now(),
      );
      assertFrozenRecommendation(originalDetail, proof.frozen_recommendation);
      await expect(
        page.getByRole("heading", {
          name: `${row.as_of} 的原始推荐`,
          exact: true,
        }),
      ).toBeVisible();
      assert.equal(
        await page.evaluate(
          () => document.documentElement.scrollWidth > innerWidth,
        ),
        false,
      );
      phase = "local_ai_no_connection";
      await page.getByRole("button", { name: "本地 AI", exact: true }).click();
      await expect(
        page.getByRole("button", { name: "连接本机 Ollama", exact: true }),
      ).toBeVisible();
      assert.equal(
        await page.evaluate(
          () => document.documentElement.scrollWidth > innerWidth,
        ),
        false,
      );
      phase = "monitor";
      const [monitor] = await Promise.all([
        page.waitForResponse((r) => r.url() === MONITOR),
        page.getByRole("button", { name: "五分钟盯盘", exact: true }).click(),
      ]);
      const monitored = await admitMonitor(
        await monitor.body(),
        options,
        monitorParser,
        Date.now(),
      );
      await expect(page.locator(".public-quotes-list > li")).toHaveCount(
        options.instruments.length,
      );
      for (const instrument of monitored.snapshot.instruments) {
        const item = page.locator(
          `[data-instrument-id="${instrument.instrument_id}"]`,
        );
        await expect(item).toContainText(instrument.name);
        await expect(item.locator(".public-quote-price")).toContainText(
          instrument.last_price ?? instrument.last_known_quote?.price ?? "—",
        );
        if (instrument.last_price === null && instrument.last_known_quote) {
          await expect(item).toContainText("历史报价 · 当前未更新");
          await expect(item.locator(".public-quote-price")).toHaveAttribute(
            "data-price-kind",
            "historical",
          );
        }
      }
      await page.getByRole("button", { name: "数据详情", exact: true }).click();
      await expect(page.locator("#public-data-details")).toContainText(
        "每60秒",
      );
      await expect(page.locator(".public-intro")).toContainText("每5分钟");
      assert.equal(
        await page.evaluate(
          () => document.documentElement.scrollWidth > innerWidth,
        ),
        false,
      );
      await page.screenshot({
        path: resolve(options.output, `monitor-${width}.png`),
        fullPage: true,
        animations: "disabled",
      });
      phase = "public_config";
      await page.evaluate(async () => {
        const response = await fetch("/laicai/public-monitor-config.json", {
          cache: "no-store",
          credentials: "omit",
          redirect: "error",
        });
        if (!response.ok) throw new Error("CONFIG_READ_UNCONFIRMED");
        await response.arrayBuffer();
      });
      await Promise.all(pending);
      for (const record of proof.responses.slice(start))
        await verifySavedResponse(
          record,
          options,
          publication,
          opportunityParser,
          monitorParser,
          proof.frozen_recommendation,
        );
      for (const request of proof.requests.filter((r) => r.width === width))
        assertAnonymousRequest(request);
      proof.widths.push({
        width,
        status: "verified",
        analysis_id: initialValue.analysis.id,
        candidate_ids: initialValue.candidates.map(
          (item) => item.instrument_id,
        ),
        names: initialValue.candidates.map((item) => item.name),
        as_of: initialValue.analysis.as_of,
        favorite_instrument_id: selected.instrument_id,
        initial_document_time_origin: firstDocument,
        reload_document_time_origin: await page.evaluate(
          () => performance.timeOrigin,
        ),
        favorite_survived_actual_reload: true,
        history_read: true,
        automatic_ollama_calls: 0,
        monitor_instruments: monitored.snapshot.instruments.length,
        collection_interval_seconds: 300,
        poll_interval_seconds: 60,
        availability: monitored.snapshot.availability,
        quote_status: monitored.snapshot.quote_status,
        source_quote_fresh_at_observation:
          monitored.source_quote_fresh_at_observation,
        candidate_states: initialValue.candidates.map(
          ({ instrument_id, state, state_valid_until }) => ({
            instrument_id,
            state,
            state_valid_until,
          }),
        ),
        horizontal_overflow: false,
      });
      await context.close();
      await Promise.all(pending);
      const loaded = proof.responses.filter((row) => row.width === width);
      assert.ok(loaded.some((row) => row.url === PAGES));
      assert.ok(
        loaded.some((row) => new URL(row.url).pathname.endsWith(".js")),
      );
      assert.ok(
        loaded.some((row) => new URL(row.url).pathname.endsWith(".css")),
      );
      assert.ok(
        loaded.some((row) => row.url === `${PAGES}public-monitor-config.json`),
      );
      await save();
    }
    assert.deepEqual(proof.body_errors, []);
    assert.deepEqual(proof.page_errors, []);
    assert.deepEqual(proof.request_failures, []);
    completed = true;
  } catch (error) {
    proof.failure = {
      name: error?.name ?? "Error",
      message: String(error?.message ?? "VERIFICATION_UNCONFIRMED").slice(
        0,
        2000,
      ),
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
    await Promise.allSettled(pending);
    try {
      if (completed) {
        for (const record of proof.responses)
          await verifySavedResponse(
            record,
            options,
            publication,
            opportunityParser,
            monitorParser,
            proof.frozen_recommendation,
          );
        for (const request of proof.requests) assertAnonymousRequest(request);
        assert.deepEqual(proof.body_errors, []);
        assert.deepEqual(proof.page_errors, []);
        assert.deepEqual(proof.request_failures, []);
        assert.equal(proof.widths.length, 4);
      }
    } catch (error) {
      completed = false;
      proof.final_reopen_failure = {
        name: error?.name ?? "Error",
        message: String(error?.message ?? "FINAL_REOPEN_UNCONFIRMED").slice(
          0,
          2000,
        ),
      };
    }
    if (
      completed &&
      proof.browser_close_completed &&
      proof.browser_connected_after_close === false
    )
      proof.status = "verified";
    proof.finished_at = new Date().toISOString();
    await save();
  }
  console.log(
    JSON.stringify({
      status: proof.status,
      output: options.output,
      widths: proof.widths.length,
      responses: proof.responses.length,
    }),
  );
  if (proof.status !== "verified") process.exitCode = 1;
}

async function verifySavedResponse(
  record,
  options,
  publication,
  opportunityParser,
  monitorParser,
  frozen,
) {
  assert.ok(
    record.file &&
      record.headers &&
      record.server_addr?.ipAddress &&
      record.security_details?.subjectName,
  );
  const raw = await readFile(resolve(options.output, record.file));
  assert.equal(raw.length, record.bytes);
  assert.equal(sha(raw), record.sha256);
  const url = new URL(record.url);
  assert.equal(url.protocol, "https:");
  const headers = new Map(
    record.headers.map(({ name, value }) => [name.toLowerCase(), value]),
  );
  record.observed_transport = ["127.0.0.1", "::1"].includes(
    record.server_addr.ipAddress,
  )
    ? "local_proxy_peer"
    : "observed_peer_without_public_pin_proof";
  if (url.origin === API_ORIGIN) {
    assert.equal(record.status, 200);
    assert.deepEqual(
      record.headers
        .filter(
          ({ name }) => name.toLowerCase() === "access-control-allow-origin",
        )
        .map(({ value }) => value),
      [PAGES_ORIGIN],
    );
    assert.ok(
      !headers.has("access-control-allow-credentials") &&
        !headers.has("set-cookie"),
    );
    assert.ok(
      headers
        .get("cache-control")
        ?.split(",")
        .some((value) => value.trim().toLowerCase() === "no-store"),
    );
    assert.ok(
      headers.get("content-type")?.toLowerCase().includes("application/json"),
    );
    const observed = Date.parse(record.observed_at);
    if (record.url === MONITOR)
      record.admission = (
        await admitMonitor(raw, options, monitorParser, observed)
      ).receipt;
    else if (url.pathname === "/api/v1/opportunities/history") {
      const history = opportunityParser.history(strictPublicJson(raw));
      assert.ok(
        history.items.some(
          (item) => item.id === options.analysisId && item.public_eligible,
        ),
      );
      assertFrozenHistoryItem(
        history.items.find((item) => item.id === options.analysisId),
        frozen,
      );
    } else {
      const admitted = admitOpportunities(
        raw,
        options,
        opportunityParser,
        observed,
      );
      assertFrozenRecommendation(admitted, frozen);
    }
  } else {
    assert.equal(url.origin, PAGES_ORIGIN);
    if (
      ["/favicon.ico", "/laicai/favicon.ico"].includes(url.pathname) &&
      record.status === 404
    ) {
      record.optional_favicon_404 = true;
      return;
    }
    assert.equal(record.status, 200);
    assert.ok(url.pathname.startsWith("/laicai/"));
    const name =
      url.pathname === "/laicai/"
        ? "index.html"
        : url.pathname.slice("/laicai/".length);
    assert.ok(Object.hasOwn(publication.files, name));
    assert.equal(record.sha256, publication.files[name]);
    if (name === "public-monitor-config.json")
      assert.deepEqual(strictPublicJson(raw), {
        contract: "public-monitor-config/v1",
        public_api_origin: API_ORIGIN,
        expected_host: new URL(API_ORIGIN).hostname,
        base_path: "/laicai/",
      });
  }
}

if (
  process.argv[1] &&
  resolve(process.argv[1]) === fileURLToPath(import.meta.url)
) {
  const options = argumentsFrom(process.argv.slice(2));
  if (options) await run(options);
  else
    console.log(
      "node scripts/verify_opportunities_live_browser.mjs --publication <absolute original publication.json> --output <absolute fresh artifacts child> --expected-analysis-id <sha256> --expected-candidates <five STOCK:SH.codes comma-separated> [--expected-state closed|snapshot|history]",
    );
}
