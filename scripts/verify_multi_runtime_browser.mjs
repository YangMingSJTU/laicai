/** Actual built UI -> owned connector TCP; all runtime adapters and market facts are TEST-only. */
import assert from 'node:assert/strict';
import { createHash } from 'node:crypto';
import { createServer } from 'node:http';
import { lstat, mkdir, readFile, readdir, writeFile } from 'node:fs/promises';
import { dirname, extname, isAbsolute, relative, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';
import { chromium, expect } from '../frontend/node_modules/@playwright/test/index.mjs';
import { createConnector } from '../ai-connector/src/server.mjs';
import { argumentsFrom, admitFixtures } from './verify_public_theme_browser.mjs';
import { fixtures } from './verify_charts_connection_browser.mjs';

const SESSION_KEY = 'laicai.ai-connection.v1';
const PREFERENCE_KEY = 'laicai.ai-runtime-preference.v1';
const CONNECTOR = 'http://127.0.0.1:11436';
const sha = (bytes) => createHash('sha256').update(bytes).digest('hex');
const names = { codex: 'Codex', antigravity: 'Antigravity', qoder: 'Qoder' };
const kind = (runtime) => runtime === 'codex' ? 'model' : 'connection';

async function sealFiles(build, path) {
  const raw = await readFile(path), seal = JSON.parse(raw), files = {};
  assert.ok(seal.files && typeof seal.files === 'object');
  for (const [name, metadata] of Object.entries(seal.files)) {
    const digest = typeof metadata === 'string' ? metadata : metadata.sha256;
    assert.match(digest, /^[a-f0-9]{64}$/);
    assert.ok(!isAbsolute(name) && !relative(build, resolve(build, name)).startsWith('..'));
    const stat = await lstat(resolve(build, name));
    assert.ok(stat.isFile() && !stat.isSymbolicLink() && stat.nlink === 1);
    const bytes = await readFile(resolve(build, name));
    assert.equal(sha(bytes), digest); files[name] = { bytes, sha256: digest };
  }
  async function walk(path, prefix = '') {
    const found = [];
    for (const item of await readdir(path, { withFileTypes: true })) {
      assert.ok(!item.isSymbolicLink());
      if (item.isDirectory()) found.push(...await walk(resolve(path, item.name), prefix + item.name + '/'));
      else { assert.ok(item.isFile()); found.push(prefix + item.name); }
    }
    return found;
  }
  assert.deepEqual((await walk(build)).sort(), Object.keys(files).sort());
  return { raw, files };
}

export async function run(options) {
  const sealed = await sealFiles(options.build, options.seal);
  const config = JSON.parse(sealed.files['public-monitor-config.json'].bytes);
  assert.equal(config.base_path, '/laicai/');
  const runner = await readFile(fileURLToPath(import.meta.url));
  await mkdir(dirname(options.output), { recursive: true });
  await mkdir(options.output, { recursive: false });
  await writeFile(resolve(options.output, 'runner.original.mjs'), runner);
  await writeFile(resolve(options.output, 'build-seal.original.json'), sealed.raw);
  const proof = {
    contract: 'multi-runtime-built-browser/v1', status: 'unknown', scope: 'TEST_adapters_actual_owned_TCP_and_isolated_browser',
    runner_sha256: sha(runner), build_seal_sha256: sha(sealed.raw), widths: [], requests: [], responses: [], planned_market: [],
    downloads: [], screenshots: [], errors: [], blocked: [], browser_closed: false, server_closed: false, connector_closed: false,
    limits: ['No real model process, account or model API is used.', 'Market data is closed TEST fixtures.',
      'Connector replies and local session credentials come from the real owned HTTP service using TEST adapters.',
      'Actual response/download bytes are retained; a missing body fails acceptance rather than using planned bytes.'],
  };
  let server, connector, browser, sequence = 0, currentWidth = null;
  const sockets = new Set(), contexts = new Set(), bodies = [], pending = new Map();
  const adapterState = Object.fromEntries(Object.keys(names).map((id) => [id, { inspections: 0, calls: 0, held: false, finish: null, cancels: 0 }]));
  const registry = Object.fromEntries(Object.keys(names).map((runtime, index) => [runtime, {
    async inspect() {
      adapterState[runtime].inspections++;
      return { status: { runtime, test_kind: kind(runtime), detected: true, version: 'TEST-1.0.0', provider: 'TEST-owned-adapter', model: 'TEST-' + runtime,
        config_revision: String(index + 1).repeat(64), test_allowed: true, reason_code: null } };
    },
    async start() {
      const state = adapterState[runtime]; state.calls++;
      let finish;
      const result = state.held ? new Promise((done) => { finish = done; state.finish = done; }) : Promise.resolve({ state: 'completed', reply: '连接成功', error_code: null });
      return { result, cancel() { state.cancels++; finish?.({ state: 'cancelled', reply: null, error_code: 'LOCAL_TASK_STOPPED_REMOTE_UNCONFIRMED' }); } };
    },
  }]));
  const allCalls = () => Object.fromEntries(Object.entries(adapterState).map(([id, value]) => [id, value.calls]));
  function finishRequest(request) {
    const item = pending.get(request);
    if (item?.network && item?.body) pending.delete(request);
  }
  async function drain() {
    await expect.poll(() => pending.size, { timeout: 5000 }).toBe(0);
    await Promise.all(bodies);
  }
  try {
    server = createServer((request, response) => {
      const url = new URL(request.url, 'http://localhost');
      const name = url.pathname === config.base_path ? 'index.html' : url.pathname.slice(config.base_path.length);
      const item = url.pathname.startsWith(config.base_path) ? sealed.files[name] : undefined;
      if (request.method !== 'GET' || !item || url.search) { response.writeHead(404).end(); return; }
      response.writeHead(200, { 'content-type': ({ '.html': 'text/html;charset=utf-8', '.js': 'text/javascript', '.css': 'text/css', '.json': 'application/json' })[extname(name)] ?? 'application/octet-stream', 'cache-control': 'no-store' });
      response.end(item.bytes);
    });
    server.on('connection', (socket) => { sockets.add(socket); socket.on('close', () => sockets.delete(socket)); });
    await new Promise((done, fail) => { server.once('error', fail); server.listen(0, '127.0.0.1', done); });
    const origin = `http://127.0.0.1:${server.address().port}`;
    proof.static_origin = origin;
    connector = createConnector({ runtimes: registry, allowedOrigins: [origin], port: 11436 });
    await connector.listen();
    proof.connector_origin = CONNECTOR;
    browser = await chromium.launch();
    for (const width of [1440, 390]) {
      currentWidth = width;
      const sample = fixtures(Date.now());
      await admitFixtures(sample);
      await writeFile(resolve(options.output, `planned-market-${width}.json`), JSON.stringify(sample));
      const row = { width, status: 'unknown', deadline_seconds: 30, scenarios: [], screenshots: [], original_ticket: null };
      proof.widths.push(row);
      const context = await browser.newContext({ viewport: { width, height: 960 }, colorScheme: 'light', reducedMotion: 'reduce', acceptDownloads: true });
      contexts.add(context);
      context.on('page', (page) => {
        page.setDefaultTimeout(5000); page.setDefaultNavigationTimeout(10000);
        page.on('pageerror', (error) => proof.errors.push({ width, kind: 'pageerror', message: error.message }));
        page.on('request', (request) => {
          pending.set(request, { network: false, body: false });
          proof.requests.push({ width, method: request.method(), url: request.url(), body_sha256: request.postDataBuffer() ? sha(request.postDataBuffer()) : null });
        });
        page.on('requestfinished', (request) => { const item = pending.get(request); if (item) item.network = true; finishRequest(request); });
        page.on('requestfailed', (request) => { pending.delete(request); proof.errors.push({ width, kind: 'requestfailed', url: request.url(), message: request.failure()?.errorText }); });
        page.on('response', (response) => {
          const request = response.request(), item = pending.get(request);
          const record = { width, url: response.url(), status: response.status(), headers: response.headers(), body_collected: false };
          proof.responses.push(record);
          bodies.push((async () => {
            try {
              assert.equal(await response.finished(), null);
              const bytes = await response.body(), file = `body-${String(++sequence).padStart(4, '0')}.bin`;
              await writeFile(resolve(options.output, file), bytes);
              Object.assign(record, { file, bytes: bytes.length, sha256: sha(bytes), body_collected: true });
              const url = new URL(record.url);
              if (url.origin === origin) {
                const name = url.pathname === config.base_path ? 'index.html' : url.pathname.slice(config.base_path.length);
                assert.equal(record.sha256, sealed.files[name]?.sha256);
              } else if (url.origin === config.public_api_origin) {
                record.scope = 'received_TEST_market';
                assert.ok(proof.planned_market.some((planned) => planned.width === width && planned.url === record.url && planned.sha256 === record.sha256));
              } else { assert.equal(url.origin, CONNECTOR); record.scope = 'actual_owned_connector_TEST_adapters'; }
            } catch (error) { proof.errors.push({ width, kind: 'body', message: error.message }); }
            finally { if (item) item.body = true; finishRequest(request); }
          })());
        });
      });
      await context.route('**/*', async (route) => {
        const request = route.request(), url = new URL(request.url());
        const name = url.pathname === config.base_path ? 'index.html' : url.pathname.slice(config.base_path.length);
        if (url.origin === origin && request.method() === 'GET' && !url.search && Object.hasOwn(sealed.files, name)) { await route.continue(); return; }
        if (url.origin === CONNECTOR && !url.search && (
          (request.method() === 'OPTIONS' && /^\/(health|v1\/(pair|session|runtimes\/(codex|antigravity|qoder)\/(status|tests(?:\/[a-f0-9-]{36}(?:\/cancel)?)?)))$/.test(url.pathname)) ||
          (url.pathname === '/health' && request.method() === 'GET') ||
          (url.pathname === '/v1/pair' && request.method() === 'POST') ||
          (url.pathname === '/v1/session' && request.method() === 'DELETE') ||
          (/^\/v1\/runtimes\/(codex|antigravity|qoder)\/(status|tests(?:\/[a-f0-9-]{36}(?:\/cancel)?)?)$/.test(url.pathname) && ['GET', 'POST'].includes(request.method()))
        )) { await route.continue(); return; }
        let dto;
        if (url.origin === config.public_api_origin && request.method() === 'GET' && !url.search) {
          if (url.pathname === '/api/v1/opportunities') dto = sample.opportunities;
          else if (url.pathname === `/api/v1/opportunities/${sample.charts.analysis_id}/charts`) dto = sample.charts;
          else if (url.pathname === '/api/v1/monitor') dto = sample.monitor;
        }
        if (dto) {
          const body = JSON.stringify(dto);
          proof.planned_market.push({ width, url: request.url(), sha256: sha(body), scope: 'planned_fixture_not_body' });
          await route.fulfill({ status: 200, contentType: 'application/json', headers: { 'cache-control': 'no-store', 'access-control-allow-origin': origin }, body }); return;
        }
        proof.blocked.push({ width, method: request.method(), url: request.url() }); await route.abort('blockedbyclient');
      });
      const page = await context.newPage();
      const readSaved = () => page.evaluate((key) => JSON.parse(localStorage.getItem(key) ?? 'null'), SESSION_KEY);
      const select = () => page.getByRole('combobox', { name: '本机 AI 工具', exact: true });
      const screenshot = async (label) => {
        const bounds = await page.evaluate(() => ({ viewport: innerWidth, document: document.documentElement.scrollWidth }));
        assert.ok(bounds.document <= bounds.viewport);
        const file = `${label}-${width}.png`; await page.locator('.ai-connection').screenshot({ path: resolve(options.output, file) });
        proof.screenshots.push(file); row.screenshots.push(file);
      };
      const detect = async (runtime) => {
        await page.getByRole('button', { name: /^(检测本机连接器|重新检测配置)$/ }).click();
        await page.getByText('TEST-' + runtime, { exact: true }).waitFor();
      };
      const execute = async () => {
        await page.goto(origin + config.base_path);
        await expect(page.locator('.opp-sparkline')).toHaveCount(3); await drain();
        await page.getByRole('button', { name: 'AI 连接', exact: true }).click();
        const original = allCalls();
        for (const id of Object.keys(names)) { await select().selectOption(id); assert.deepEqual(allCalls(), original); }
        await select().selectOption('codex');
        assert.equal(proof.requests.filter((item) => item.width === width && item.url.startsWith(CONNECTOR)).length, 0);
        await page.getByRole('button', { name: '检测本机连接器', exact: true }).click();
        await page.getByText('已找到连接器 · 等待本机配对', { exact: true }).waitFor();
        await page.getByLabel('本机配对码', { exact: true }).fill(connector.newPairingCode());
        await page.getByRole('button', { name: '连接 Codex', exact: true }).click();
        await page.getByText('TEST-codex', { exact: true }).waitFor();
        for (const runtime of Object.keys(names)) {
          if (runtime !== 'codex') { await select().selectOption(runtime); await detect(runtime); }
          assert.deepEqual(allCalls(), { ...original, ...Object.fromEntries(Object.keys(names).slice(0, Object.keys(names).indexOf(runtime)).map((id) => [id, original[id] + 1])) });
          await page.getByRole('button', { name: runtime === 'codex' ? '发送测试消息' : '验证连接', exact: true }).click();
          await page.getByText(runtime === 'codex' ? '测试成功：连接成功' : '本机运行时连接已验证，尚未验证模型响应', { exact: true }).waitFor();
          assert.equal(adapterState[runtime].calls, original[runtime] + 1);
          await screenshot(`completed-${runtime}`); await drain();
        }
        row.scenarios.push('three_runtime_selection_and_detection_never_start_adapters', 'explicit_model_vs_connection_test_labels_match_actual_owned_runtime_routes');
        adapterState.qoder.held = true;
        await page.getByRole('button', { name: '验证连接', exact: true }).click();
        await page.getByText('正在测试连接…', { exact: true }).waitFor(); await drain();
        await page.getByRole('button', { name: '停止本页等待', exact: true }).click();
        const saved = await readSaved();
        assert.equal(saved.ticket.runtime, 'qoder'); assert.equal(saved.ticket.protocol, 'v2'); assert.equal(saved.ticket.test_kind, 'connection');
        row.original_ticket = saved.ticket;
        await expect(select()).toBeDisabled();
        await page.getByRole('button', { name: '个人配置', exact: true }).click();
        const dialog = page.getByRole('dialog', { name: '个人配置', exact: true });
        const imported = { format: 'laicai-personal-config', version: 2, exported_at: '2026-12-08T00:00:00Z', appearance: { theme: 'light' }, watchlist: [], ai: { runtime: 'antigravity' } };
        await dialog.getByLabel('选择配置文件', { exact: true }).setInputFiles({ name: 'TEST-runtime-preference.json', mimeType: 'application/json', buffer: Buffer.from(JSON.stringify(imported)) });
        await dialog.getByText('导入预览', { exact: true }).waitFor();
        assert.deepEqual(await readSaved(), saved);
        await dialog.getByRole('button', { name: '确认导入', exact: true }).click(); await dialog.getByText('个人配置已导入', { exact: true }).waitFor();
        await dialog.getByRole('button', { name: '关闭个人配置', exact: true }).click();
        assert.deepEqual(await readSaved(), saved);
        await expect(select()).toHaveValue('qoder'); await expect(select()).toBeDisabled();
        assert.equal(await page.evaluate((key) => localStorage.getItem(key), PREFERENCE_KEY), 'antigravity');
        await screenshot('pending-original-runtime'); await drain();
        const callsBeforeReload = allCalls();
        const connectorReads = proof.requests.filter((item) => item.url.startsWith(CONNECTOR)).length;
        await page.reload(); await expect(page.locator('.opp-sparkline')).toHaveCount(3); await drain();
        await page.getByRole('button', { name: 'AI 连接', exact: true }).click();
        await expect(select()).toHaveValue('qoder'); await expect(select()).toBeDisabled();
        assert.equal(proof.requests.filter((item) => item.url.startsWith(CONNECTOR)).length, connectorReads);
        assert.deepEqual(allCalls(), callsBeforeReload);
        adapterState.qoder.finish({ state: 'unknown', reply: null, error_code: 'TEST_OUTCOME_UNKNOWN' });
        await new Promise(setImmediate);
        await page.getByRole('button', { name: '核对上次测试', exact: true }).click(); await page.getByText('测试结果未确认', { exact: true }).waitFor();
        assert.deepEqual(await readSaved(), saved); assert.deepEqual(allCalls(), callsBeforeReload);
        await page.getByRole('button', { name: '撤销授权并请求停止', exact: true }).click();
        await page.getByText(/已撤销本机授权并请求停止原任务/).waitFor();
        assert.equal(await readSaved(), null); await expect(select()).toHaveValue('antigravity'); await expect(select()).toBeEnabled();
        row.scenarios.push('unresolved_ticket_pins_original_runtime_through_preference_import_and_document_reload', 'original_GET_reconciliation_does_not_resubmit', 'explicit_revocation_preserves_remote_unknown_notice');
        await page.getByLabel('本机配对码', { exact: true }).fill(connector.newPairingCode());
        await page.getByRole('button', { name: '连接 Antigravity', exact: true }).click(); await page.getByText('TEST-antigravity', { exact: true }).waitFor();
        await page.getByRole('button', { name: '断开并撤销授权', exact: true }).click(); await page.getByText('已撤销当前浏览器的本机授权。', { exact: true }).waitFor();
        assert.deepEqual(allCalls(), callsBeforeReload);
        await page.getByRole('button', { name: '个人配置', exact: true }).click();
        const exportDialog = page.getByRole('dialog', { name: '个人配置', exact: true });
        const waiting = page.waitForEvent('download'); await exportDialog.getByRole('button', { name: '导出配置', exact: true }).click();
        const downloaded = await waiting, file = `actual-config-${width}.json`;
        await downloaded.saveAs(resolve(options.output, file)); assert.equal(await downloaded.failure(), null);
        const bytes = await readFile(resolve(options.output, file)), value = JSON.parse(bytes);
        assert.equal(value.version, 2); assert.deepEqual(value.ai, { runtime: 'antigravity' });
        assert.deepEqual(Object.keys(value).sort(), ['format', 'version', 'exported_at', 'appearance', 'watchlist', 'ai'].sort());
        assert.ok(!bytes.toString('utf8').includes(saved.session.token) && !bytes.toString('utf8').includes(saved.ticket.request_id));
        proof.downloads.push({ width, file, bytes: bytes.length, sha256: sha(bytes), scope: 'actual_browser_download' });
        await exportDialog.getByRole('button', { name: '关闭个人配置', exact: true }).click();
        await drain(); row.status = 'passed';
      };
      let timer;
      try { await Promise.race([execute(), new Promise((_, reject) => { timer = setTimeout(() => reject(Error('WIDTH_DEADLINE_30_SECONDS')), 30_000); })]); }
      finally { clearTimeout(timer); adapterState.qoder.held = false; adapterState.qoder.finish = null; await context.close(); contexts.delete(context); }
    }
    await drain(); proof.requests_drained = true;
    assert.deepEqual(proof.errors, []); assert.deepEqual(proof.blocked, []);
    for (const record of [...proof.responses, ...proof.downloads]) {
      assert.ok(record.file && (record.body_collected || record.scope === 'actual_browser_download'));
      assert.equal(sha(await readFile(resolve(options.output, record.file))), record.sha256);
    }
    proof.adapter_counts = Object.fromEntries(Object.entries(adapterState).map(([id, entry]) => [id, { calls: entry.calls, inspections: entry.inspections, cancels: entry.cancels }]));
    assert.deepEqual(allCalls(), { codex: 2, antigravity: 2, qoder: 4 });
    proof.status = 'passed';
  } catch (error) { proof.errors.push({ width: currentWidth, kind: 'runner', name: error.name, message: error.message }); }
  finally {
    for (const context of contexts) await context.close().catch(() => {});
    if (browser) { await browser.close(); proof.browser_closed = !browser.isConnected(); }
    await Promise.allSettled(bodies);
    if (connector) { await connector.close(); proof.connector_closed = !connector.server.listening; }
    if (server) { server.closeIdleConnections(); await new Promise((done) => server.close(done)); proof.server_closed = !server.listening && sockets.size === 0; }
    if (proof.errors.length || !proof.browser_closed || !proof.connector_closed || !proof.server_closed) proof.status = 'unknown';
    await writeFile(resolve(options.output, 'proof.json'), JSON.stringify(proof, null, 2));
    console.log(JSON.stringify({ status: proof.status, widths: proof.widths.length, responses: proof.responses.length, downloads: proof.downloads.length, output: options.output }));
    if (proof.status !== 'passed') process.exitCode = 1;
  }
}

if (process.argv[1] && resolve(process.argv[1]) === fileURLToPath(import.meta.url)) {
  const options = argumentsFrom(process.argv.slice(2));
  if (options) await run(options);
  else console.log('node scripts/verify_multi_runtime_browser.mjs --build <absolute sealed public build> --seal <absolute build receipt> --output <absolute fresh artifacts directory>');
}
