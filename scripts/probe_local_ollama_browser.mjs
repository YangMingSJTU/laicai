/** Metadata probe by default; temporary-instance opt-in performs one authorized local chat. */
import assert from "node:assert/strict";
import { createHash } from "node:crypto";
import { execFile } from "node:child_process";
import { promisify } from "node:util";
import http from "node:http";
import path from "node:path";
import { fileURLToPath } from "node:url";
import { mkdir, readFile, writeFile } from "node:fs/promises";
import { chromium } from "../frontend/node_modules/@playwright/test/index.mjs";

const ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..");
const PAGES = "https://yangmingsjtu.github.io/laicai/";
const ORIGIN = new URL(PAGES).origin;
const LOCAL = "http://127.0.0.1:11434";
const CAP = 512 * 1024;
const sha = (raw) => createHash("sha256").update(raw).digest("hex");
const execute = promisify(execFile);

export function argumentsFrom(argv) {
  if (argv.length === 0) return null;
  assert.deepEqual(argv.slice(0, 2), ["--run", "--output"]);
  assert.equal(argv.length, 3);
  assert.ok(path.isAbsolute(argv[2]));
  const output = path.resolve(argv[2]);
  const relative = path.relative(path.join(ROOT, "artifacts"), output);
  assert.ok(
    relative && !relative.startsWith("..") && !path.isAbsolute(relative),
  );
  return { output };
}

export function allowed(method, address) {
  const u = new URL(address);
  if (u.username || u.password || u.hash) return false;
  if (u.origin === LOCAL)
    return (
      ["GET", "OPTIONS"].includes(method) &&
      ["/api/version", "/api/tags"].includes(u.pathname) &&
      !u.search
    );
  if (method !== "GET" || u.search) return false;
  if (u.origin === ORIGIN)
    return (
      u.pathname === "/laicai/" ||
      u.pathname === "/laicai/public-monitor-config.json" ||
      /^\/laicai\/assets\/[A-Za-z0-9_.-]+\.(?:js|css|svg|png|woff2)$/.test(
        u.pathname,
      )
    );
  return u.href === "https://legion2022.tail01ae2e.ts.net/api/v1/monitor";
}

function nativeRead(method, relative, headers = {}, origin = LOCAL) {
  assert.ok([LOCAL, "http://127.0.0.1:11435"].includes(origin));
  assert.ok(
    (method === "GET" && ["/api/version", "/api/tags"].includes(relative)) ||
      (method === "OPTIONS" && relative === "/api/chat"),
  );
  return new Promise((resolve) => {
    const record = {
      method,
      url: origin + relative,
      request_headers: headers,
      body_collected: false,
    };
    let ended = false;
    const done = (value) => {
      if (!ended) {
        ended = true;
        resolve({ ...record, ...value });
      }
    };
    const request = http.request(
      origin + relative,
      { method, headers, timeout: 3000 },
      (response) => {
        Object.assign(record, {
          status: response.statusCode,
          headers: response.rawHeaders,
          peer: {
            address: response.socket.remoteAddress,
            port: response.socket.remotePort,
          },
        });
        const chunks = [];
        let bytes = 0;
        response.on("data", (chunk) => {
          bytes += chunk.length;
          if (bytes > CAP) request.destroy(new Error("BODY_CAP"));
          else chunks.push(chunk);
        });
        response.on("end", () =>
          done({ raw: Buffer.concat(chunks), body_collected: true }),
        );
        response.on("error", (error) =>
          done({ error_code: error.code ?? error.message }),
        );
      },
    );
    request.on("timeout", () => request.destroy(new Error("READ_TIMEOUT")));
    request.on("error", (error) =>
      done({ error_code: error.code ?? error.message }),
    );
    request.end();
  });
}

async function discover() {
  const ps = `$command=Get-Command ollama -ErrorAction SilentlyContinue
$processes=@(Get-Process -Name 'ollama','ollama app','ollama_llama_server' -ErrorAction SilentlyContinue|Select-Object ProcessName,Id,Path)
$listeners=@(Get-NetTCPConnection -State Listen -LocalPort 11434 -ErrorAction SilentlyContinue|ForEach-Object{$p=Get-Process -Id $_.OwningProcess -ErrorAction SilentlyContinue;@{address=$_.LocalAddress;port=$_.LocalPort;owner_pid=$_.OwningProcess;owner_name=$p.ProcessName;owner_image=$p.Path}})
@{command=$(if($command){$command.Source}else{$null});ollama_processes=$processes;listeners=$listeners}|ConvertTo-Json -Depth 6 -Compress`;
  const { stdout, stderr } = await execute(
    "pwsh",
    ["-NoLogo", "-NoProfile", "-NonInteractive", "-Command", ps],
    {
      windowsHide: true,
      timeout: 8000,
      maxBuffer: 64 * 1024,
      encoding: "utf8",
    },
  );
  assert.equal(stderr, "");
  return JSON.parse(stdout);
}

export function blockersFrom(proof) {
  const reasons = [];
  const version = proof.native_reads.find((r) => r.label === "version");
  const tags = proof.native_reads.find((r) => r.label === "tags");
  const origin = proof.native_reads.find(
    (r) => r.label === "pages_origin_tags",
  );
  if (version?.status !== 200) reasons.push("local_service_not_confirmed");
  if (tags?.status === 200 && proof.model_names?.length === 0)
    reasons.push("no_local_models");
  if (origin?.status === 403) reasons.push("ollama_rejected_pages_origin");
  if (proof.browser.fetch?.javascript_readable !== true)
    reasons.push("browser_read_not_confirmed");
  if (
    proof.browser.console.some((r) =>
      /permission was denied|loopback address space|local network access|local network permission/i.test(
        r.text,
      ),
    )
  )
    reasons.push("browser_local_network_permission_block");
  return reasons;
}

async function run(options) {
  await mkdir(options.output, { recursive: false });
  const proof = {
    contract: "local-ollama-pages-readonly-probe/v1",
    status: "unknown",
    started_at: new Date().toISOString(),
    pages_url: PAGES,
    local_api_origin: LOCAL,
    script_sha256: sha(await readFile(fileURLToPath(import.meta.url))),
    discovery: null,
    native_reads: [],
    model_names: null,
    browser: {
      requests: [],
      responses: [],
      console: [],
      network_failures: [],
      cors_issues: [],
      denied_requests: [],
      permission_grants_used: false,
      security_bypass_flags_used: false,
      close_completed: false,
      connected_after_close: null,
    },
    blockers: [],
    limits:
      "Finite metadata GET/OPTIONS only. No chat/generate, model load/pull/install, source/SQL/Task controls, environment/CORS edits, service restart or personal browser changes. A temporary clearly labelled probe button is inserted only in this owned browser document; it is not a deployed product feature.",
  };
  const save = () =>
    writeFile(
      path.join(options.output, "proof.json"),
      JSON.stringify(proof, null, 2) + "\n",
    );
  await save();
  try {
    proof.discovery = await discover();
  } catch (error) {
    proof.discovery_error = error.code ?? error.name;
  }
  for (const [label, method, url, headers] of [
    ["version", "GET", "/api/version", {}],
    ["tags", "GET", "/api/tags", {}],
    ["pages_origin_tags", "GET", "/api/tags", { Origin: ORIGIN }],
    [
      "pages_origin_chat_preflight",
      "OPTIONS",
      "/api/chat",
      {
        Origin: ORIGIN,
        "Access-Control-Request-Method": "POST",
        "Access-Control-Request-Headers": "content-type",
      },
    ],
  ]) {
    const { raw, ...record } = await nativeRead(method, url, headers);
    record.label = label;
    if (raw) {
      record.body_file = "native-" + label + ".body";
      record.body_bytes = raw.length;
      record.body_sha256 = sha(raw);
      await writeFile(path.join(options.output, record.body_file), raw, {
        flag: "wx",
      });
      if (label === "version" && record.status === 200)
        proof.ollama_version = JSON.parse(raw).version;
      if (label === "tags" && record.status === 200) {
        const tags = JSON.parse(raw);
        assert.ok(Array.isArray(tags.models));
        proof.model_names = tags.models.map((m) => m.name);
        proof.models = tags.models.map((m) => ({
          name: m.name,
          size_bytes: m.size,
          parameter_size: m.details?.parameter_size,
          quantization_level: m.details?.quantization_level,
        }));
      }
    }
    proof.native_reads.push(record);
  }
  await save();
  let browser, context;
  const pending = [];
  const deadline = performance.now() + 45000;
  const remaining = () => Math.max(1, Math.ceil(deadline - performance.now()));
  async function bounded(promise, label, cap = remaining()) {
    let timer;
    try {
      return await Promise.race([
        promise,
        new Promise((_, reject) => {
          timer = setTimeout(
            () => reject(new Error("PROBE_TIMEOUT:" + label)),
            Math.min(cap, remaining()),
          );
        }),
      ]);
    } finally {
      clearTimeout(timer);
    }
  }
  try {
    browser = await bounded(
      chromium.launch({ headless: true, timeout: remaining() }),
      "launch",
    );
    proof.browser.version = browser.version();
    context = await browser.newContext({
      viewport: { width: 1440, height: 1000 },
      locale: "zh-CN",
      serviceWorkers: "block",
    });
    const page = await context.newPage();
    await context.route("**/*", async (route) => {
      const r = route.request();
      if (allowed(r.method(), r.url())) await route.continue();
      else {
        proof.browser.denied_requests.push({
          method: r.method(),
          url: r.url(),
        });
        await route.abort("blockedbyclient");
      }
    });
    const client = await context.newCDPSession(page);
    await client.send("Network.enable");
    await client.send("Audits.enable");
    client.on("Network.loadingFailed", (event) => {
      if (
        event.corsErrorStatus ||
        /local|loopback|address|cors/i.test(JSON.stringify(event))
      )
        proof.browser.cors_issues.push(event);
    });
    client.on("Audits.issueAdded", (event) => {
      if (
        /local|loopback|address|cors|mixedcontent/i.test(JSON.stringify(event))
      )
        proof.browser.cors_issues.push(event);
    });
    page.on("console", (message) => {
      if (
        /11434|cors|local network|loopback|mixed content/i.test(message.text())
      )
        proof.browser.console.push({
          type: message.type(),
          text: message.text().slice(0, 2000),
        });
    });
    page.on("requestfailed", (r) => {
      if (r.url().startsWith(LOCAL))
        proof.browser.network_failures.push({
          method: r.method(),
          url: r.url(),
          error: r.failure()?.errorText,
        });
    });
    page.on("request", (r) => {
      if (r.url().startsWith(LOCAL))
        pending.push(
          r.headersArray().then((headers) => {
            proof.browser.requests.push({
              method: r.method(),
              url: r.url(),
              headers,
            });
            assert.ok(
              !headers.some((h) =>
                ["cookie", "authorization"].includes(h.name.toLowerCase()),
              ),
            );
          }),
        );
    });
    page.on("response", (response) => {
      if (!response.url().startsWith(LOCAL)) return;
      const row = {
        url: response.url(),
        status: response.status(),
        body_collected: false,
      };
      proof.browser.responses.push(row);
      pending.push(
        (async () => {
          row.headers = await response.headersArray();
          row.server_addr = await response.serverAddr();
          try {
            const body = await bounded(
              response.body(),
              "browser-local-response-body",
              2000,
            );
            assert.ok(body.length <= CAP);
            row.body_file =
              "browser-response-" +
              proof.browser.responses.indexOf(row) +
              ".body";
            row.body_sha256 = sha(body);
            row.body_bytes = body.length;
            await writeFile(path.join(options.output, row.body_file), body, {
              flag: "wx",
            });
            row.body_collected = true;
          } catch (error) {
            row.body_error = error.name;
          }
        })(),
      );
    });
    const document = await bounded(
      page.goto(PAGES, { waitUntil: "domcontentloaded", timeout: remaining() }),
      "Pages document",
    );
    assert.equal(document.status(), 200);
    assert.equal(page.url(), PAGES);
    const html = await bounded(document.body(), "Pages HTML");
    await writeFile(path.join(options.output, "pages-document.body"), html, {
      flag: "wx",
    });
    proof.browser.document = {
      url: document.url(),
      status: document.status(),
      headers: await document.headersArray(),
      server_addr: await document.serverAddr(),
      body_file: "pages-document.body",
      body_bytes: html.length,
      body_sha256: sha(html),
    };
    proof.browser.page_context = await page.evaluate(async () => {
      const permissions = {};
      for (const name of [
        "loopback-network",
        "local-network",
        "local-network-access",
      ]) {
        try {
          permissions[name] = (
            await navigator.permissions.query({ name })
          ).state;
        } catch (error) {
          permissions[name] = "unsupported:" + error.name;
        }
      }
      return {
        href: location.href,
        origin: location.origin,
        is_secure_context: isSecureContext,
        permissions,
      };
    });
    assert.equal(proof.browser.page_context.origin, ORIGIN);
    assert.equal(proof.browser.page_context.is_secure_context, true);
    await page.evaluate(
      ({ url, cap }) => {
        const panel = document.createElement("section");
        panel.id = "ollama-connectivity-probe";
        panel.style.cssText =
          "position:fixed;z-index:99999;right:20px;top:20px;max-width:420px;padding:18px;border:2px solid #2765ad;background:white;color:#17324d;border-radius:12px;font:16px sans-serif;box-shadow:0 5px 25px #0002";
        const label = document.createElement("p");
        label.textContent = "独立只读连接探测 · 临时本页控件 · 非已上线功能";
        const button = document.createElement("button");
        button.id = "ollama-readonly-connect";
        button.textContent = "连接本机 Ollama（仅列模型）";
        button.style.cssText =
          "min-height:44px;padding:8px 12px;background:#e9f1fc;border:1px solid #8babd1;border-radius:7px;color:#17324d";
        const status = document.createElement("p");
        status.id = "ollama-readonly-result";
        status.textContent = "不会生成内容、加载模型或修改配置。";
        button.addEventListener("click", async () => {
          button.disabled = true;
          const controller = new AbortController();
          const timer = setTimeout(() => controller.abort(), 8000);
          try {
            const response = await fetch(url, {
              method: "GET",
              mode: "cors",
              credentials: "omit",
              cache: "no-store",
              redirect: "error",
              targetAddressSpace: "loopback",
              signal: controller.signal,
            });
            const raw = await response.arrayBuffer();
            if (raw.byteLength > cap) throw new Error("BODY_CAP");
            window.__ollamaReadonlyProbe = {
              javascript_readable: true,
              status: response.status,
              url: response.url,
              headers: [...response.headers],
              body_bytes_array: [...new Uint8Array(raw)],
            };
            status.textContent =
              "浏览器实际读到HTTP " + response.status + "（仍未做推理）。";
          } catch (error) {
            window.__ollamaReadonlyProbe = {
              javascript_readable: false,
              error_name: error.name,
              error_message: String(error.message).slice(0, 300),
            };
            status.textContent =
              "浏览器未读到本地API：" +
              error.name +
              "。详见保存的CORS／权限证据。";
          } finally {
            clearTimeout(timer);
          }
        });
        panel.append(label, button, status);
        document.body.appendChild(panel);
      },
      { url: LOCAL + "/api/tags", cap: CAP },
    );
    await page
      .locator("#ollama-readonly-connect")
      .click({ timeout: Math.min(remaining(), 5000) });
    await page.waitForFunction(
      () => window.__ollamaReadonlyProbe !== undefined,
      {},
      { timeout: Math.min(remaining(), 12000) },
    );
    const fetched = await page.evaluate(() => window.__ollamaReadonlyProbe);
    if (fetched.body_bytes_array) {
      const raw = Buffer.from(fetched.body_bytes_array);
      delete fetched.body_bytes_array;
      fetched.body_file = "browser-javascript-readable.body";
      fetched.body_bytes = raw.length;
      fetched.body_sha256 = sha(raw);
      await writeFile(path.join(options.output, fetched.body_file), raw, {
        flag: "wx",
      });
      if (fetched.status === 200)
        fetched.model_names = JSON.parse(raw).models.map((m) => m.name);
    }
    proof.browser.fetch = fetched;
    proof.browser.permission_after = await page.evaluate(async () => {
      const p = {};
      for (const name of [
        "loopback-network",
        "local-network",
        "local-network-access",
      ])
        try {
          p[name] = (await navigator.permissions.query({ name })).state;
        } catch (error) {
          p[name] = "unsupported:" + error.name;
        }
      return p;
    });
    await bounded(
      page.screenshot({
        path: path.join(options.output, "pages-local-probe.png"),
        fullPage: false,
        timeout: remaining(),
      }),
      "screenshot",
    );
    await Promise.all(pending);
  } catch (error) {
    proof.browser.execution_error = {
      name: error.name,
      message: String(error.message).slice(0, 500),
    };
  } finally {
    if (context)
      try {
        await bounded(context.close(), "context close", 5000);
      } catch {
        proof.browser.context_close_unconfirmed = true;
      }
    if (browser)
      try {
        await bounded(browser.close(), "browser close", 5000);
        proof.browser.close_completed = true;
        proof.browser.connected_after_close = browser.isConnected();
      } catch {
        proof.browser.close_unconfirmed = true;
      }
    const settled = await Promise.allSettled(pending);
    proof.browser.evidence_errors = settled
      .filter((x) => x.status === "rejected")
      .map((x) => x.reason?.name ?? "Error");
    proof.blockers = blockersFrom(proof);
    proof.finished_at = new Date().toISOString();
    if (
      proof.browser.close_completed &&
      proof.browser.connected_after_close === false &&
      !proof.browser.execution_error &&
      !proof.browser.context_close_unconfirmed &&
      !proof.browser.evidence_errors.length
    )
      proof.status =
        proof.browser.fetch?.javascript_readable &&
        proof.browser.fetch.status === 200
          ? "browser_metadata_connected"
          : "browser_connection_blocked";
    await save();
  }
  console.log(
    JSON.stringify({
      status: proof.status,
      proof: path.join(options.output, "proof.json"),
      ollama_version: proof.ollama_version,
      model_names: proof.model_names,
      native_pages_origin_status: proof.native_reads.find(
        (r) => r.label === "pages_origin_tags",
      )?.status,
      browser_fetch: proof.browser.fetch?.javascript_readable,
      blockers: proof.blockers,
      browser_close_completed: proof.browser.close_completed,
    }),
  );
  return proof.status === "unknown" ? 2 : 0;
}

export function allowedTemporary(method, address) {
  const u = new URL(address);
  if (u.origin !== "http://127.0.0.1:11435") return allowed(method, address);
  if (u.username || u.password || u.hash || u.search) return false;
  return (
    (method === "GET" && ["/api/version", "/api/tags"].includes(u.pathname)) ||
    (["POST", "OPTIONS"].includes(method) &&
      ["/api/show", "/api/chat"].includes(u.pathname))
  );
}

async function runTemporary(options, instanceFile) {
  const target = "http://127.0.0.1:11435",
    instanceRaw = await readFile(instanceFile);
  assert.ok(instanceRaw.length < 32768);
  const instance = JSON.parse(instanceRaw);
  assert.equal(instance.contract, "temporary-ollama-browser-instance/v1");
  assert.equal(instance.api_origin, target);
  assert.equal(instance.model, "llama3:latest");
  assert.deepEqual(instance.environment, {
    OLLAMA_HOST: "127.0.0.1:11435",
    OLLAMA_ORIGINS: ORIGIN,
    OLLAMA_NO_CLOUD: "1",
  });
  assert.equal(instance.cloud_disabled_log_confirmed, true);
  const ticks = /"created_at_ticks"\s*:\s*(\d+)/.exec(
    instanceRaw.toString("utf8"),
  )?.[1];
  assert.ok(ticks);
  const { stdout } = await execute(
    "pwsh",
    [
      "-NoLogo",
      "-NoProfile",
      "-NonInteractive",
      "-Command",
      "$l=@(Get-NetTCPConnection -State Listen -LocalPort 11435 -ErrorAction Stop);if($l.Count -ne 1){throw 'Port ownership unknown'};$p=Get-Process -Id $l[0].OwningProcess -ErrorAction Stop;@{address=$l[0].LocalAddress;pid=$p.Id;image=$p.Path;created_at_ticks=$p.StartTime.ToFileTimeUtc().ToString()}|ConvertTo-Json -Compress",
    ],
    { windowsHide: true, timeout: 5000, maxBuffer: 8192, encoding: "utf8" },
  );
  const owner = JSON.parse(stdout);
  assert.equal(owner.address, "127.0.0.1");
  assert.equal(owner.pid, instance.native.pid);
  assert.equal(owner.image.toLowerCase(), instance.native.image.toLowerCase());
  assert.equal(owner.created_at_ticks, ticks);
  await mkdir(options.output, { recursive: false });
  await writeFile(
    path.join(options.output, "temporary-instance.original.json"),
    instanceRaw,
    { flag: "wx" },
  );
  const bodies = {
    "/api/show": { model: instance.model },
    "/api/chat": {
      model: instance.model,
      messages: [
        {
          role: "user",
          content:
            "这是离线连接测试。请只回复“连接成功”，不要分析证券或调用工具。",
        },
      ],
      stream: false,
      keep_alive: 0,
      options: { num_predict: 32, temperature: 0 },
    },
  };
  const proof = {
    contract: "local-ollama-pages-authorized-chat-probe/v1",
    status: "unknown",
    started_at: new Date().toISOString(),
    pages_url: PAGES,
    local_api_origin: target,
    script_sha256: sha(await readFile(fileURLToPath(import.meta.url))),
    instance: {
      file: instanceFile,
      sha256: sha(instanceRaw),
      owner,
      environment: instance.environment,
      cloud_disabled_log_confirmed: true,
      cloud_disabled_log: instance.cloud_disabled_log,
    },
    native_reads: [],
    browser: {
      requests: [],
      responses: [],
      console: [],
      network_failures: [],
      denied_requests: [],
      test_permission_granted: true,
      permission_scope: ORIGIN,
      permission_name: "local-network-access",
      explicit_security_bypass_flags_used: false,
      close_completed: false,
      connected_after_close: null,
    },
    limits:
      "Dedicated 11435 and explicitly authorized isolated test context only. Test grant is not user default. Normal proxy may classify the document address as loopback; not public-address-space LNA coverage. Real local llama3 inference uses public synthetic text and 32 token cap, no source data/trading advice. No 11434 restart, cloud model, model download, global environment or CORS edits.",
  };
  const save = () =>
    writeFile(
      path.join(options.output, "proof.json"),
      JSON.stringify(proof, null, 2) + "\n",
    );
  await save();
  for (const [label, method, url, headers] of [
    ["tags_with_pages_origin", "GET", "/api/tags", { Origin: ORIGIN }],
    [
      "chat_preflight",
      "OPTIONS",
      "/api/chat",
      {
        Origin: ORIGIN,
        "Access-Control-Request-Method": "POST",
        "Access-Control-Request-Headers": "content-type",
      },
    ],
  ]) {
    const { raw, ...record } = await nativeRead(method, url, headers, target);
    record.label = label;
    if (raw) {
      record.body_file = "native-" + label + ".body";
      record.body_bytes = raw.length;
      record.body_sha256 = sha(raw);
      await writeFile(path.join(options.output, record.body_file), raw, {
        flag: "wx",
      });
    }
    proof.native_reads.push(record);
    assert.ok([200, 204].includes(record.status));
  }
  const pending = [];
  let browser, context;
  const end = performance.now() + 105000,
    remaining = () => Math.max(1, Math.ceil(end - performance.now()));
  async function bounded(promise, label, cap = remaining()) {
    let t;
    try {
      return await Promise.race([
        promise,
        new Promise((_, reject) => {
          t = setTimeout(
            () => reject(new Error("PROBE_TIMEOUT:" + label)),
            Math.min(cap, remaining()),
          );
        }),
      ]);
    } finally {
      clearTimeout(t);
    }
  }
  try {
    browser = await chromium.launch({ headless: true, timeout: remaining() });
    proof.browser.version = browser.version();
    context = await browser.newContext({
      viewport: { width: 1440, height: 1000 },
      locale: "zh-CN",
      serviceWorkers: "block",
    });
    await context.grantPermissions(["local-network-access"], {
      origin: ORIGIN,
    });
    const page = await context.newPage();
    await context.route("**/*", async (route) => {
      const r = route.request();
      let permit = allowedTemporary(r.method(), r.url());
      if (permit && r.method() === "POST")
        try {
          assert.deepEqual(r.postDataJSON(), bodies[new URL(r.url()).pathname]);
        } catch {
          permit = false;
        }
      if (permit) await route.continue();
      else {
        proof.browser.denied_requests.push({
          url: r.url(),
          method: r.method(),
        });
        await route.abort("blockedbyclient");
      }
    });
    page.on("console", (m) => {
      if (/11435|cors|local network|loopback|mixed content/i.test(m.text()))
        proof.browser.console.push({
          type: m.type(),
          text: m.text().slice(0, 1500),
        });
    });
    page.on("requestfailed", (r) => {
      if (r.url().startsWith(target))
        proof.browser.network_failures.push({
          url: r.url(),
          error: r.failure()?.errorText,
        });
    });
    page.on("request", (r) => {
      if (r.url().startsWith(target))
        pending.push(
          r.headersArray().then((headers) => {
            assert.ok(
              !headers.some((h) =>
                ["cookie", "authorization"].includes(h.name.toLowerCase()),
              ),
            );
            proof.browser.requests.push({
              url: r.url(),
              method: r.method(),
              headers,
              body: r.method() === "POST" ? r.postDataJSON() : null,
            });
          }),
        );
    });
    page.on("response", (response) => {
      if (!response.url().startsWith(target)) return;
      const row = {
        url: response.url(),
        status: response.status(),
        body_collected: false,
      };
      proof.browser.responses.push(row);
      pending.push(
        (async () => {
          row.headers = await response.headersArray();
          row.server_addr = await response.serverAddr();
          if (response.request().method() === "OPTIONS") {
            row.body_semantics = "Preflight headers only; no body claim";
            return;
          }
          const raw = await bounded(
            response.body(),
            "independent browser body",
          );
          assert.ok(raw.length <= CAP);
          row.body_file =
            "response-" + proof.browser.responses.indexOf(row) + ".body";
          row.body_bytes = raw.length;
          row.body_sha256 = sha(raw);
          await writeFile(path.join(options.output, row.body_file), raw, {
            flag: "wx",
          });
          row.body_collected = true;
        })(),
      );
    });
    const document = await page.goto(PAGES, {
      waitUntil: "domcontentloaded",
      timeout: remaining(),
    });
    assert.equal(document.status(), 200);
    assert.equal(page.url(), PAGES);
    const html = await document.body();
    await writeFile(path.join(options.output, "pages-document.body"), html, {
      flag: "wx",
    });
    proof.browser.document = {
      url: document.url(),
      status: 200,
      headers: await document.headersArray(),
      server_addr: await document.serverAddr(),
      body_file: "pages-document.body",
      body_bytes: html.length,
      body_sha256: sha(html),
    };
    proof.browser.permissions = await page.evaluate(async () => {
      const result = {
        href: location.href,
        secure: isSecureContext,
        states: {},
      };
      for (const name of [
        "loopback-network",
        "local-network",
        "local-network-access",
      ])
        try {
          result.states[name] = (
            await navigator.permissions.query({ name })
          ).state;
        } catch (e) {
          result.states[name] = "unsupported:" + e.name;
        }
      return result;
    });
    assert.equal(proof.browser.permissions.secure, true);
    assert.equal(
      proof.browser.permissions.states["loopback-network"],
      "granted",
    );
    await page.evaluate(
      ({ target, bodies, cap }) => {
        const p = document.createElement("section");
        p.style.cssText =
          "position:fixed;z-index:99999;right:20px;top:20px;padding:18px;max-width:440px;background:white;color:#17324d;border:2px solid #2765ad;border-radius:12px;font:16px sans-serif";
        const label = document.createElement("p");
        label.textContent = "本次隔离授权测试 · 临时11435 · 非已上线功能";
        const b = document.createElement("button");
        b.id = "ollama-test-chat";
        b.textContent = "连接本机模型并运行合成短测试";
        b.style.cssText = "min-height:44px;padding:8px 14px";
        const status = document.createElement("p");
        status.textContent = "仅已下载本地模型，不含真实行情或交易建议。";
        b.addEventListener("click", async () => {
          b.disabled = true;
          window.__ollamaAuthorizedResults = [];
          try {
            for (const endpoint of ["/api/tags", "/api/show", "/api/chat"]) {
              const c = new AbortController(),
                timer = setTimeout(
                  () => c.abort(),
                  endpoint === "/api/chat" ? 80000 : 10000,
                );
              try {
                const response = await fetch(target + endpoint, {
                  method: bodies[endpoint] ? "POST" : "GET",
                  body: bodies[endpoint]
                    ? JSON.stringify(bodies[endpoint])
                    : undefined,
                  headers: bodies[endpoint]
                    ? { "Content-Type": "application/json" }
                    : undefined,
                  mode: "cors",
                  credentials: "omit",
                  cache: "no-store",
                  redirect: "error",
                  targetAddressSpace: "loopback",
                  signal: c.signal,
                });
                const raw = await response.arrayBuffer();
                if (raw.byteLength > cap) throw new Error("BODY_CAP");
                window.__ollamaAuthorizedResults.push({
                  endpoint,
                  status: response.status,
                  url: response.url,
                  headers: [...response.headers],
                  bytes: [...new Uint8Array(raw)],
                });
                if (!response.ok) throw new Error("HTTP_" + response.status);
              } finally {
                clearTimeout(timer);
              }
            }
            status.textContent = "真实本机模型短测试完成（非证券分析）。";
            window.__ollamaAuthorizedDone = true;
          } catch (e) {
            window.__ollamaAuthorizedError = {
              name: e.name,
              message: String(e.message).slice(0, 300),
            };
            status.textContent = "本次未完成：" + e.name;
            window.__ollamaAuthorizedDone = true;
          }
        });
        p.append(label, b, status);
        document.body.appendChild(p);
      },
      { target, bodies, cap: CAP },
    );
    await page.locator("#ollama-test-chat").click({ timeout: 5000 });
    await page.waitForFunction(
      () => window.__ollamaAuthorizedDone === true,
      {},
      { timeout: remaining() },
    );
    const output = await page.evaluate(() => ({
      responses: window.__ollamaAuthorizedResults,
      error: window.__ollamaAuthorizedError ?? null,
    }));
    proof.browser.javascript = [];
    for (const r of output.responses) {
      const raw = Buffer.from(r.bytes);
      delete r.bytes;
      r.body_file = "javascript-" + r.endpoint.split("/").pop() + ".body";
      r.body_bytes = raw.length;
      r.body_sha256 = sha(raw);
      await writeFile(path.join(options.output, r.body_file), raw, {
        flag: "wx",
      });
      r.parsed = JSON.parse(raw);
      proof.browser.javascript.push(r);
    }
    proof.browser.javascript_error = output.error;
    assert.equal(output.error, null);
    assert.equal(proof.browser.javascript.length, 3);
    const chat = proof.browser.javascript.find(
      (r) => r.endpoint === "/api/chat",
    );
    assert.equal(chat.status, 200);
    assert.equal(chat.parsed.done, true);
    assert.ok(chat.parsed.message.content.length > 0);
    assert.ok(chat.parsed.eval_count > 0 && chat.parsed.eval_count <= 32);
    await bounded(
      page.screenshot({
        path: path.join(options.output, "pages-authorized-chat.png"),
        fullPage: false,
        timeout: remaining(),
      }),
      "screenshot",
    );
    await Promise.all(pending);
    assert.deepEqual(proof.browser.network_failures, []);
    assert.deepEqual(proof.browser.denied_requests, []);
    for (const r of proof.browser.responses.filter((r) => r.body_collected)) {
      assert.equal(r.status, 200);
      assert.equal(r.server_addr.ipAddress, "127.0.0.1");
      assert.equal(r.server_addr.port, 11435);
      assert.deepEqual(
        r.headers
          .filter((h) => h.name.toLowerCase() === "access-control-allow-origin")
          .map((h) => h.value),
        [ORIGIN],
      );
      const js = proof.browser.javascript.find(
        (x) => target + x.endpoint === r.url,
      );
      assert.ok(js);
      assert.equal(r.body_sha256, js.body_sha256);
    }
    assert.equal(
      proof.browser.responses.filter((r) => r.body_collected).length,
      3,
    );
    proof.status = "actual_local_chat_verified_after_test_authorization";
  } catch (error) {
    proof.browser.execution_error = {
      name: error.name,
      message: String(error.message).slice(0, 500),
    };
  } finally {
    if (context)
      try {
        await bounded(context.close(), "context close", 5000);
      } catch {
        proof.browser.context_close_unknown = true;
      }
    if (browser)
      try {
        await bounded(browser.close(), "browser close", 5000);
        proof.browser.close_completed = true;
        proof.browser.connected_after_close = browser.isConnected();
      } catch {
        proof.browser.close_unknown = true;
      }
    const settled = await Promise.allSettled(pending);
    proof.browser.evidence_errors = settled
      .filter((x) => x.status === "rejected")
      .map((x) => x.reason?.name ?? "Error");
    if (
      !proof.browser.close_completed ||
      proof.browser.connected_after_close !== false ||
      proof.browser.evidence_errors.length ||
      proof.browser.context_close_unknown
    )
      proof.status = "unknown";
    proof.finished_at = new Date().toISOString();
    await save();
  }
  console.log(
    JSON.stringify({
      status: proof.status,
      proof: path.join(options.output, "proof.json"),
      chat: proof.browser.javascript?.find((r) => r.endpoint === "/api/chat")
        ?.parsed?.message?.content,
      browser_close_completed: proof.browser.close_completed,
    }),
  );
  return proof.status === "actual_local_chat_verified_after_test_authorization"
    ? 0
    : 2;
}

function selfTest() {
  argumentsFrom([
    "--run",
    "--output",
    path.join(ROOT, "artifacts", "never-created-self-test"),
  ]);
  for (const args of [
    [],
    ["--run", "--output", ROOT],
    [
      "--run",
      "--output",
      path.join(ROOT, "artifacts", "x"),
      "--grant-permissions",
    ],
  ]) {
    if (args.length) assert.throws(() => argumentsFrom(args));
  }
  for (const [method, address] of [
    ["POST", LOCAL + "/api/chat"],
    ["POST", LOCAL + "/api/pull"],
    ["DELETE", LOCAL + "/api/delete"],
    ["GET", "http://192.168.1.1/api/tags"],
    ["GET", LOCAL + "/api/tags?x=1"],
    ["GET", ORIGIN + "/laicai/private"],
    ["GET", "https://evil.example/"],
  ])
    assert.equal(allowed(method, address), false);
  assert.ok(allowed("GET", LOCAL + "/api/tags"));
  assert.ok(allowed("GET", PAGES));
  assert.ok(allowedTemporary("POST", "http://127.0.0.1:11435/api/chat"));
  assert.ok(allowedTemporary("POST", "http://127.0.0.1:11435/api/show"));
  assert.equal(allowedTemporary("POST", LOCAL + "/api/chat"), false);
  assert.equal(
    allowedTemporary("POST", "http://127.0.0.1:11435/api/pull"),
    false,
  );
  assert.equal(
    allowedTemporary("POST", "http://0.0.0.0:11435/api/chat"),
    false,
  );
  const base = {
    native_reads: [
      { label: "version", status: 200 },
      { label: "tags", status: 200 },
      { label: "pages_origin_tags", status: 403 },
    ],
    model_names: ["local-example"],
    browser: { fetch: { javascript_readable: false }, console: [] },
  };
  assert.deepEqual(blockersFrom(base), [
    "ollama_rejected_pages_origin",
    "browser_read_not_confirmed",
  ]);
  assert.ok(
    blockersFrom({ ...base, model_names: [] }).includes("no_local_models"),
  );
  assert.ok(
    blockersFrom({
      ...base,
      browser: {
        ...base.browser,
        console: [
          {
            text: "Permission was denied for this request to access the loopback address space.",
          },
        ],
      },
    }).includes("browser_local_network_permission_block"),
  );
  console.log(
    "Self-test passed: fixed read-only targets, mutation/private URL rejection, exact origin and independent CORS/LNA/no-model classifications; no network or browser.",
  );
}
if (
  process.argv[1] &&
  path.resolve(process.argv[1]) === fileURLToPath(import.meta.url)
) {
  const argv = process.argv.slice(2);
  if (argv.length === 1 && argv[0] === "--self-test") selfTest();
  else if (argv.length === 0 || (argv.length === 1 && argv[0] === "--help"))
    console.log(
      "Inert by default. node scripts/probe_local_ollama_browser.mjs --run --output <fresh absolute artifacts directory>\nDefault: actual 11434 metadata/CORS and deployed Pages browser probe; no grants or inference. Explicit --temporary-instance <owned ready.json> admits only the separately approved 11435 instance, test-context permission grant and fixed synthetic 32-token chat. No downloads, global settings edits, personal browser changes or service controls in this script.",
    );
  else if (argv.length === 5 && argv[3] === "--temporary-instance") {
    assert.ok(path.isAbsolute(argv[4]));
    process.exitCode = await runTemporary(
      argumentsFrom(argv.slice(0, 3)),
      argv[4],
    );
  } else process.exitCode = await run(argumentsFrom(argv));
}
