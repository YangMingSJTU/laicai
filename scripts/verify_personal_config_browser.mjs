/** Isolated built browser migration: real local storage/downloads, closed TEST market DTOs. */
import assert from 'node:assert/strict';
import { createHash } from 'node:crypto';
import { createServer } from 'node:http';
import { lstat, mkdir, readFile, readdir, writeFile } from 'node:fs/promises';
import { dirname, extname, isAbsolute, relative, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';
import { chromium, expect } from '../frontend/node_modules/@playwright/test/index.mjs';
import ts from '../frontend/node_modules/typescript/lib/typescript.js';
import { argumentsFrom, admitFixtures } from './verify_public_theme_browser.mjs';
import { fixtures } from './verify_charts_connection_browser.mjs';

export { argumentsFrom };
const ROOT = resolve(dirname(fileURLToPath(import.meta.url)), '..');
const THEME_KEY = 'laicai.appearance.theme.v1';
const SESSION_KEY = 'laicai.ai-connection.v1';
const RUNTIME_KEY = 'laicai.ai-runtime-preference.v1';
const sha = (raw) => createHash('sha256').update(raw).digest('hex');
const normalized = (rows) => structuredClone(rows).sort((a, b) => a.instrument_id.localeCompare(b.instrument_id));
const SOURCE_ROWS = [
  { instrument_id: 'STOCK:SH.600001', name: 'TEST 文件甲', added_at: '2026-12-01T01:00:00.000Z' },
  { instrument_id: 'STOCK:SH.600002', name: 'TEST 文件乙', added_at: '2026-12-02T01:00:00.000Z' },
];
const TARGET_ROWS = [
  { instrument_id: 'STOCK:SH.600001', name: 'TEST 本机原甲', added_at: '2026-11-01T01:00:00.000Z' },
  { instrument_id: 'ETF:SH.510300', name: 'TEST 本机原观察', added_at: '2026-11-03T01:00:00.000Z' },
];
const MERGED_ROWS = normalized([...TARGET_ROWS, SOURCE_ROWS[1]]);

async function sealFiles(build, sealFile) {
  const raw = await readFile(sealFile);
  const seal = JSON.parse(raw);
  assert.ok(seal.files && typeof seal.files === 'object' && !Array.isArray(seal.files));
  const files = {};
  for (const [name, metadata] of Object.entries(seal.files)) {
    const digest = typeof metadata === 'string' ? metadata : metadata.sha256;
    assert.match(digest, /^[a-f0-9]{64}$/);
    assert.ok(!isAbsolute(name) && !relative(build, resolve(build, name)).startsWith('..'));
    const info = await lstat(resolve(build, name));
    assert.ok(info.isFile() && !info.isSymbolicLink() && info.nlink === 1);
    const bytes = await readFile(resolve(build, name));
    assert.equal(sha(bytes), digest);
    files[name] = { bytes, sha256: digest };
  }
  async function walk(directory, prefix = '') {
    const result = [];
    for (const entry of await readdir(directory, { withFileTypes: true })) {
      assert.ok(!entry.isSymbolicLink());
      const name = prefix + entry.name;
      if (entry.isDirectory()) result.push(...await walk(resolve(directory, entry.name), name + '/'));
      else { assert.ok(entry.isFile()); result.push(name); }
    }
    return result;
  }
  assert.deepEqual((await walk(build)).sort(), Object.keys(files).sort());
  assert.ok(files['index.html'] && files['public-monitor-config.json']);
  return { raw, files };
}

async function pureModule(name) {
  const path = resolve(ROOT, name);
  const original = await readFile(path);
  const compiled = ts.transpileModule(original.toString('utf8'), {
    compilerOptions: { module: ts.ModuleKind.ESNext, target: ts.ScriptTarget.ES2022 }, reportDiagnostics: true,
  });
  assert.ok(!(compiled.diagnostics ?? []).some((entry) => entry.category === ts.DiagnosticCategory.Error));
  assert.ok(!/\bimport\s/.test(compiled.outputText));
  return { original, path, sha256: sha(original), implementation: await import(`data:text/javascript;base64,${Buffer.from(compiled.outputText).toString('base64')}`) };
}

async function seedLocal(page, values) {
  await page.evaluate(async ({ favorites, analysis, session, theme, runtime, themeKey, sessionKey, runtimeKey }) => {
    await new Promise((done, fail) => {
      const request = indexedDB.open('laicai-local-ai', 1);
      request.onerror = () => fail(Error('TEST_SEED_OPEN_FAILED'));
      request.onupgradeneeded = () => {
        request.result.createObjectStore('favorites', { keyPath: 'instrument_id' });
        request.result.createObjectStore('analyses', { keyPath: 'id' });
      };
      request.onsuccess = () => {
        const db = request.result;
        const tx = db.transaction(['favorites', 'analyses'], 'readwrite');
        tx.objectStore('favorites').clear();
        tx.objectStore('analyses').clear();
        for (const row of favorites) tx.objectStore('favorites').put(row);
        tx.objectStore('analyses').put(analysis);
        tx.oncomplete = () => { db.close(); done(); };
        tx.onabort = () => { db.close(); fail(Error('TEST_SEED_ABORTED')); };
      };
    });
    localStorage.setItem(themeKey, theme);
    localStorage.setItem(runtimeKey, runtime);
    localStorage.setItem(sessionKey, JSON.stringify(session));
  }, { ...values, themeKey: THEME_KEY, sessionKey: SESSION_KEY, runtimeKey: RUNTIME_KEY });
}

async function localSnapshot(page) {
  return page.evaluate(async ({ themeKey, sessionKey, runtimeKey }) => {
    const rows = await new Promise((done, fail) => {
      const request = indexedDB.open('laicai-local-ai', 1);
      request.onerror = () => fail(Error('TEST_READ_OPEN_FAILED'));
      request.onupgradeneeded = () => { request.transaction.abort(); fail(Error('TEST_MISSING_STORAGE')); };
      request.onsuccess = () => {
        const db = request.result;
        const tx = db.transaction(['favorites', 'analyses'], 'readonly');
        const favorites = tx.objectStore('favorites').getAll();
        const analyses = tx.objectStore('analyses').getAll();
        tx.oncomplete = () => { db.close(); done({ favorites: favorites.result, analyses: analyses.result }); };
        tx.onabort = () => { db.close(); fail(Error('TEST_READ_ABORTED')); };
      };
    });
    return { ...rows, runtime: localStorage.getItem(runtimeKey), theme: localStorage.getItem(themeKey), session: localStorage.getItem(sessionKey) };
  }, { themeKey: THEME_KEY, sessionKey: SESSION_KEY, runtimeKey: RUNTIME_KEY });
}

function assertExport(value, rows, theme) {
  assert.deepEqual(Object.keys(value).sort(), ['ai', 'appearance', 'exported_at', 'format', 'version', 'watchlist']);
  assert.equal(value.format, 'laicai-personal-config');
  assert.equal(value.version, 2);
  assert.deepEqual(value.ai, { runtime: 'qoder' });
  assert.match(value.exported_at, /^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d{1,6})?Z$/);
  assert.ok(Number.isFinite(Date.parse(value.exported_at)));
  assert.deepEqual(value.appearance, { theme });
  assert.deepEqual(normalized(value.watchlist), normalized(rows));
}

export async function run(options) {
  const sealed = await sealFiles(options.build, options.seal);
  const config = JSON.parse(sealed.files['public-monitor-config.json'].bytes);
  assert.equal(config.contract, 'public-monitor-config/v1');
  assert.equal(config.base_path, '/laicai/');
  assert.match(config.public_api_origin, /^https:\/\/[a-z0-9.-]+\.ts\.net$/);
  const charts = await pureModule('frontend/src/opportunities/charts-contract.ts');
  const local = await pureModule('frontend/src/local-ai/contract.ts');
  const privateAnalysis = await local.implementation.makeAnalysis({
    contract: 'local-ai-evidence/v1', as_of: '2026-12-08T02:00:00Z', scope: 'TEST:config-isolation', rule_version: 'TEST:v1',
    items: [{ instrument_id: 'STOCK:SH.600519', name: 'TEST 缓存隔离', facts: [{ label: 'TEST 字段', value: 'TEST 数据' }], reasons: ['TEST 原因'], risks: ['TEST 风险'] }],
  }, { name: 'TEST-local-model', digest: 'a'.repeat(64) }, 'TEST_PRIVATE_CACHE_NOT_FOR_EXPORT');
  assert.equal(await local.implementation.validAnalysis(privateAnalysis), true);
  await mkdir(dirname(options.output), { recursive: true });
  await mkdir(options.output, { recursive: false });
  const runner = await readFile(fileURLToPath(import.meta.url));
  await writeFile(resolve(options.output, 'runner.original.mjs'), runner);
  await writeFile(resolve(options.output, 'build-seal.original.json'), sealed.raw);
  await writeFile(resolve(options.output, 'local-contract.original.ts'), local.original);
  await writeFile(resolve(options.output, 'charts-contract.original.ts'), charts.original);
  const proof = {
    contract: 'personal-config-built-browser/v1', status: 'unknown', scope: 'isolated_TEST_browser_storage_and_closed_market_fixtures',
    runner_sha256: sha(runner), build_seal_sha256: sha(sealed.raw), charts_parser_sha256: charts.sha256, local_contract_sha256: local.sha256,
    widths: [], requests: [], responses: [], planned_fixture_responses: [], downloads: [], screenshots: [], blocked_requests: [], errors: [],
    browser_close_completed: false, browser_connected_after_close: null, server_closed: false,
    limits: [
      'All contexts and IndexedDB rows are newly owned TEST data; no user browser profile is opened.',
      'Market responses are closed fixtures, never real quote or collection evidence.',
      'Analysis data is a valid synthetic isolation sentinel; no model invocation or real credential is used.',
      'Downloaded config bytes are collected from an actual browser download, never reconstructed from expected values.',
    ],
  };
  let browser, server, sequence = 0, pageSequence = 0;
  const sockets = new Set(), contexts = new Set(), bodies = [], activeRequests = new Map();
  const finishRequest = (request) => {
    const state = activeRequests.get(request);
    if (state?.networkFinished && state?.bodyFinished) activeRequests.delete(request);
  };
  async function drainBodies() {
    // A snapshot of the promises array alone could miss a registered request whose
    // response callback has not arrived. Both network completion and collected body
    // completion must occur for every original request before navigating or closing.
    await expect.poll(() => activeRequests.size, { timeout: 5000 }).toBe(0);
    await Promise.all(bodies);
  }
  try {
    server = createServer((request, response) => {
      const url = new URL(request.url, 'http://localhost');
      const name = url.pathname === config.base_path ? 'index.html' : url.pathname.slice(config.base_path.length);
      const file = url.pathname.startsWith(config.base_path) ? sealed.files[name] : undefined;
      if (request.method !== 'GET' || !file) { response.writeHead(404).end(); return; }
      response.writeHead(200, { 'content-type': ({ '.html': 'text/html; charset=utf-8', '.js': 'text/javascript', '.css': 'text/css', '.json': 'application/json' })[extname(name)] ?? 'application/octet-stream', 'cache-control': 'no-store' });
      response.end(file.bytes);
    });
    server.on('connection', (socket) => { sockets.add(socket); socket.on('close', () => sockets.delete(socket)); });
    await new Promise((done, fail) => { server.once('error', fail); server.listen(0, '127.0.0.1', done); });
    const origin = `http://127.0.0.1:${server.address().port}`;
    proof.static_origin = origin;
    browser = await chromium.launch({ headless: true });
    for (const width of [1440, 641, 390, 320]) {
      const sample = fixtures(Date.now());
      proof.fixture_parsers = await admitFixtures(sample);
      charts.implementation.bindOpportunityCharts(charts.implementation.parseOpportunityCharts(sample.charts), sample.opportunities.analysis, sample.opportunities.candidates);
      await writeFile(resolve(options.output, `planned-fixtures-${width}.json`), JSON.stringify(sample, null, 2));
      const row = { width, purpose: width === 641 ? 'breakpoint_layout_only' : 'complete_migration', status: 'unknown', deadline_seconds: 30, geometry: [], scenarios: [], downloads: [], context_close_completed: [] };
      proof.widths.push(row);
      let businessRequests = 0;
      async function context(label) {
        const value = await browser.newContext({ viewport: { width, height: 960 }, colorScheme: 'light', reducedMotion: 'reduce', acceptDownloads: true });
        contexts.add(value);
        value.on('page', (page) => {
          const pageId = `${label}-${++pageSequence}`;
          page.setDefaultTimeout(5000); page.setDefaultNavigationTimeout(10000);
          page.on('pageerror', (error) => proof.errors.push({ width, page: pageId, kind: 'pageerror', message: error.message }));
          page.on('request', (request) => {
            activeRequests.set(request, { networkFinished: false, bodyFinished: false });
            proof.requests.push({ width, page: pageId, method: request.method(), url: request.url() });
            if (request.url().startsWith(config.public_api_origin)) businessRequests++;
          });
          page.on('requestfinished', (request) => {
            const state = activeRequests.get(request);
            if (state) state.networkFinished = true;
            finishRequest(request);
          });
          page.on('requestfailed', (request) => {
            activeRequests.delete(request);
            proof.errors.push({ width, page: pageId, kind: 'requestfailed', url: request.url(), message: request.failure()?.errorText });
          });
          page.on('response', (response) => {
            const request = response.request(), state = activeRequests.get(request);
            const record = { width, page: pageId, url: response.url(), status: response.status(), headers: response.headers(), body_collected: false };
            proof.responses.push(record);
            if (!response.ok()) {
              record.body_not_collected_reason = 'Non-success headers alone do not prove body bytes.';
              if (state) state.bodyFinished = true;
              finishRequest(request); return;
            }
            bodies.push((async () => {
              try {
                const completionError = await response.finished();
                assert.equal(completionError, null, 'Successful response did not finish normally');
                const bytes = await response.body(), file = `body-${String(++sequence).padStart(4, '0')}.bin`;
                await writeFile(resolve(options.output, file), bytes);
                Object.assign(record, { file, body_collected: true, bytes: bytes.length, sha256: sha(bytes) });
                const url = new URL(response.url());
                if (url.origin === origin) {
                  const name = url.pathname === config.base_path ? 'index.html' : url.pathname.slice(config.base_path.length);
                  assert.equal(record.sha256, sealed.files[name]?.sha256);
                } else {
                  record.response_scope = 'received_closed_fixture_not_live';
                  assert.ok(proof.planned_fixture_responses.some((planned) => planned.width === width && planned.url === record.url && planned.sha256 === record.sha256));
                }
              } catch (error) { proof.errors.push({ width, page: pageId, kind: 'body', message: error.message }); }
              finally { if (state) state.bodyFinished = true; finishRequest(request); }
            })());
          });
        });
        await value.route('**/*', async (route) => {
          const request = route.request(), url = new URL(request.url());
          const name = url.pathname === config.base_path ? 'index.html' : url.pathname.slice(config.base_path.length);
          if (request.method() === 'GET' && url.origin === origin && url.pathname.startsWith(config.base_path) && !url.search && Object.hasOwn(sealed.files, name)) { await route.continue(); return; }
          let dto;
          if (request.method() === 'GET' && url.origin === config.public_api_origin && !url.search) {
            if (url.pathname === '/api/v1/opportunities') dto = sample.opportunities;
            else if (url.pathname === `/api/v1/opportunities/${sample.charts.analysis_id}/charts`) dto = sample.charts;
            else if (url.pathname === '/api/v1/monitor') dto = sample.monitor;
          }
          if (dto) {
            const body = JSON.stringify(dto);
            proof.planned_fixture_responses.push({ width, url: request.url(), status: 200, bytes: Buffer.byteLength(body), sha256: sha(body), scope: 'planned_fixture_not_received_body' });
            await route.fulfill({ status: 200, contentType: 'application/json', headers: { 'cache-control': 'no-store', 'access-control-allow-origin': origin }, body }); return;
          }
          proof.blocked_requests.push({ width, url: request.url(), method: request.method() });
          await route.abort('blockedbyclient');
        });
        return value;
      }
      const session = (letter, id) => ({ session: { instance_id: id, token: letter.repeat(43) }, ticket: { request_id: id, config_revision: letter.toLowerCase().repeat(64) } });
      const sourceSession = session('A', '11111111-1111-4111-8111-111111111111');
      const targetSession = session('B', '22222222-2222-4222-8222-222222222222');
      let sourceContext, targetContext;
      async function ready(page) {
        await expect(page.locator('.opp-sparkline')).toHaveCount(3);
        await expect(page.getByRole('button', { name: '个人配置', exact: true })).toBeVisible();
      }
      async function openSettings(page) {
        await page.getByRole('button', { name: '个人配置', exact: true }).click();
        const dialog = page.getByRole('dialog', { name: '个人配置', exact: true });
        await expect(dialog).toBeVisible(); return dialog;
      }
      async function geometry(page, label) {
        const actual = await page.evaluate(() => ({ width: innerWidth, document: document.documentElement.scrollWidth, dialogs: [...document.querySelectorAll('dialog[open]')].map((item) => ({ client: item.clientWidth, scroll: item.scrollWidth })) }));
        assert.ok(actual.document <= actual.width, `${label}: document overflow`);
        for (const dialog of actual.dialogs) assert.ok(dialog.scroll <= dialog.client, `${label}: dialog overflow`);
        row.geometry.push({ label, ...actual });
      }
      async function screenshot(page, dialog, label) {
        await geometry(page, label);
        const file = `${label}-${width}.png`;
        await dialog.screenshot({ path: resolve(options.output, file) }); proof.screenshots.push(file);
      }
      async function download(page, dialog, label, rows, theme) {
        const waiting = page.waitForEvent('download');
        await dialog.getByRole('button', { name: '导出配置', exact: true }).click();
        const item = await waiting;
        assert.match(item.suggestedFilename(), /^laicai-personal-config-\d{4}-\d{2}-\d{2}\.json$/);
        const file = `actual-download-${label}-${width}.json`;
        await item.saveAs(resolve(options.output, file));
        assert.equal(await item.failure(), null);
        const raw = await readFile(resolve(options.output, file));
        assert.ok(raw.length <= 128 * 1024);
        const value = JSON.parse(raw.toString('utf8'));
        assertExport(value, rows, theme);
        for (const forbidden of [sourceSession.session.token, targetSession.session.token, privateAnalysis.text, privateAnalysis.id, 'instance_id', 'config_revision']) assert.ok(!raw.toString('utf8').includes(forbidden));
        const record = { width, file, suggested_filename: item.suggestedFilename(), bytes: raw.length, sha256: sha(raw), source: 'actual_browser_download', theme, favorites: value.watchlist.length };
        proof.downloads.push(record); row.downloads.push(file); return { raw, value };
      }
      const preservePrivate = (actual, baseline) => {
        assert.equal(actual.session, baseline.session);
        assert.deepEqual(actual.analyses, baseline.analyses);
      };
      const execute = async () => {
        if (width === 641) {
          sourceContext = await context('breakpoint');
          const page = await sourceContext.newPage();
          await page.goto(origin + config.base_path); await ready(page);
          await geometry(page, '641-header');
          const header = page.locator('.opp-header');
          const controls = await header.locator('button').evaluateAll((items) => items.map((item) => {
            const rect = item.getBoundingClientRect();
            return { label: item.getAttribute('aria-label') || item.textContent, x: rect.x, y: rect.y, right: rect.right, bottom: rect.bottom, width: rect.width, height: rect.height };
          }));
          for (const control of controls) assert.ok(control.width >= 44 && control.height >= 44 && control.x >= 0 && control.right <= width, '641 header control is clipped or too small');
          for (let index = 0; index < controls.length; index++) for (const other of controls.slice(index + 1)) {
            const control = controls[index];
            assert.ok(control.right <= other.x || other.right <= control.x || control.bottom <= other.y || other.bottom <= control.y, '641 header controls overlap');
          }
          row.header_controls = controls;
          const headerFile = 'header-breakpoint-641.png';
          await header.screenshot({ path: resolve(options.output, headerFile) }); proof.screenshots.push(headerFile);
          await screenshot(page, await openSettings(page), 'personal-config-breakpoint-light');
          row.scenarios.push('641_breakpoint_header_controls_fit_and_do_not_overlap');
          await drainBodies();
          return;
        }
        sourceContext = await context('source'); targetContext = await context('target');
        const source = await sourceContext.newPage(), target = await targetContext.newPage();
        // Keep independent context navigations sequential while collecting each original
        // document's finished response bodies; no prior document's body is substituted.
        await source.goto(origin + config.base_path); await ready(source); await drainBodies();
        await target.goto(origin + config.base_path); await ready(target); await drainBodies();
        await seedLocal(source, { favorites: SOURCE_ROWS, analysis: privateAnalysis, session: sourceSession, theme: 'dark', runtime: 'qoder' });
        await seedLocal(target, { favorites: TARGET_ROWS, analysis: privateAnalysis, session: targetSession, theme: 'light', runtime: 'antigravity' });
        // A rendered chart may precede CDP finishing its independent response-body read.
        // Drain original body promises before navigation invalidates their resource IDs.
        await drainBodies();
        await source.reload(); await ready(source); await drainBodies();
        await target.reload(); await ready(target); await drainBodies();
        const sourceBefore = await localSnapshot(source), targetBefore = await localSnapshot(target);
        const beforeSettings = businessRequests;
        const sourceDialog = await openSettings(source);
        await expect(source.locator('html')).toHaveAttribute('data-theme', 'dark');
        await screenshot(source, sourceDialog, 'source-personal-config-dark');
        const exported = await download(source, sourceDialog, 'source', SOURCE_ROWS, 'dark');
        assert.deepEqual(await localSnapshot(source), sourceBefore);
        assert.equal(businessRequests, beforeSettings, 'Opening/exporting settings reread market APIs');
        row.scenarios.push('actual_download_excludes_AI_and_cache_and_does_not_mutate_source');
        await drainBodies();
        await sourceContext.close(); contexts.delete(sourceContext); row.context_close_completed.push('source'); sourceContext = undefined;
        const targetDialog = await openSettings(target);
        await targetDialog.getByLabel('选择配置文件', { exact: true }).setInputFiles({ name: 'laicai-personal-config.json', mimeType: 'application/json', buffer: exported.raw });
        await expect(targetDialog.getByRole('button', { name: '确认导入', exact: true })).toBeEnabled();
        await expect(targetDialog.getByLabel('合并观察列表（推荐）', { exact: true })).toBeChecked();
        assert.deepEqual(await localSnapshot(target), targetBefore, 'Preview wrote personal storage');
        await screenshot(target, targetDialog, 'merge-preview-light');
        const beforeMerge = businessRequests;
        await targetDialog.getByRole('button', { name: '确认导入', exact: true }).click();
        await expect(targetDialog.getByText('个人配置已导入', { exact: true })).toBeVisible();
        const merged = await localSnapshot(target);
        assert.deepEqual(normalized(merged.favorites), MERGED_ROWS); preservePrivate(merged, targetBefore);
        assert.equal(merged.theme, 'dark'); assert.equal(merged.runtime, 'qoder');
        await expect(target.locator('html')).toHaveAttribute('data-theme', 'dark');
        await expect(target.getByRole('navigation', { name: '主要导航' }).getByRole('button', { name: /我的观察/ }).locator('small')).toHaveText('3');
        assert.equal(businessRequests, beforeMerge, 'Import reread market APIs');
        row.scenarios.push('merge_preserves_existing_name_and_time_adds_only_new_ids');
        await targetDialog.getByRole('button', { name: '关闭个人配置', exact: true }).click();
        await drainBodies();
        await target.reload(); await ready(target);
        const afterReload = await localSnapshot(target);
        assert.deepEqual(afterReload, merged);
        await expect(target.locator('html')).toHaveAttribute('data-theme', 'dark');
        row.scenarios.push('migrated_preferences_survive_document_reload');
        const beforeAppearance = businessRequests;
        const dialog = await openSettings(target);
        await dialog.getByRole('combobox', { name: /^外观主题/ }).selectOption('system');
        await expect(target.locator('html')).toHaveAttribute('data-theme', 'light');
        await expect.poll(async () => (await localSnapshot(target)).theme).toBeNull();
        await download(target, dialog, 'system', MERGED_ROWS, 'system');
        assert.equal(businessRequests, beforeAppearance, 'Changing or exporting theme reread market APIs');
        row.scenarios.push('system_preference_roundtrips_without_resolved_color_substitution');
        const beforeInvalid = await localSnapshot(target);
        for (const [label, buffer] of [
          ['unknown-version', Buffer.from(JSON.stringify({ ...exported.value, version: 999 }))],
          ['unknown-secret-field', Buffer.from(JSON.stringify({ ...exported.value, api_key: 'TEST_INVALID_SECRET_FIELD' }))],
          ['oversize', Buffer.alloc(128 * 1024 + 1, 32)],
        ]) {
          await dialog.getByLabel('选择配置文件', { exact: true }).setInputFiles({ name: `${label}.json`, mimeType: 'application/json', buffer });
          await expect(dialog.getByRole('alert')).toBeVisible();
          await expect(dialog.getByRole('button', { name: '确认导入', exact: true })).toHaveCount(0);
          assert.deepEqual(await localSnapshot(target), beforeInvalid);
          row.scenarios.push(`${label}_rejected_without_mutation`);
        }
        assert.equal(businessRequests, beforeAppearance, 'Invalid local config validation reread market APIs');
        await screenshot(target, dialog, 'invalid-import-light');
        const observer = await targetContext.newPage();
        await observer.goto(origin + config.base_path); await ready(observer);
        await expect(observer.getByRole('navigation', { name: '主要导航' }).getByRole('button', { name: /我的观察/ }).locator('small')).toHaveText('3');
        await dialog.getByLabel('选择配置文件', { exact: true }).setInputFiles({ name: 'stale-preview.json', mimeType: 'application/json', buffer: exported.raw });
        await expect(dialog.getByRole('button', { name: '确认导入', exact: true })).toBeEnabled();
        const observerDialog = await openSettings(observer);
        const concurrentRow = { instrument_id: 'STOCK:SH.600004', name: 'TEST 并发新增', added_at: '2026-12-03T01:00:00.000Z' };
        await observerDialog.getByLabel('选择配置文件', { exact: true }).setInputFiles({ name: 'concurrent-config.json', mimeType: 'application/json', buffer: Buffer.from(JSON.stringify({ ...exported.value, appearance: { theme: 'system' }, watchlist: [concurrentRow] })) });
        await observerDialog.getByRole('button', { name: '确认导入', exact: true }).click();
        await expect(observerDialog.getByText('个人配置已导入', { exact: true })).toBeVisible();
        const concurrent = await localSnapshot(target);
        assert.deepEqual(normalized(concurrent.favorites), normalized([...MERGED_ROWS, concurrentRow]));
        assert.equal(concurrent.theme, null); preservePrivate(concurrent, targetBefore);
        await observerDialog.getByRole('button', { name: '关闭个人配置', exact: true }).click();
        await dialog.getByRole('button', { name: '确认导入', exact: true }).click();
        await expect(dialog.getByRole('alert')).toContainText('观察列表已在其他操作中变化');
        await expect(dialog.getByRole('button', { name: '确认导入', exact: true })).toHaveCount(0);
        assert.deepEqual(await localSnapshot(target), concurrent, 'A stale preview changed newer personal configuration');
        row.scenarios.push('stale_preview_rejects_actual_cross_tab_commit_without_applying_theme');
        await dialog.getByLabel('选择配置文件', { exact: true }).setInputFiles({ name: 'replace.json', mimeType: 'application/json', buffer: exported.raw });
        await expect(dialog.getByRole('button', { name: '确认导入', exact: true })).toBeEnabled();
        await dialog.getByLabel('替换观察列表', { exact: true }).check();
        await expect(dialog.getByRole('button', { name: '确认导入', exact: true })).toBeDisabled();
        await dialog.getByRole('checkbox', { name: /^我确认用文件中的/ }).check();
        assert.deepEqual(await localSnapshot(target), concurrent, 'Selecting replace wrote before confirmation');
        const beforeReplace = businessRequests;
        await dialog.getByRole('button', { name: '确认导入', exact: true }).click();
        await expect(dialog.getByText('个人配置已导入', { exact: true })).toBeVisible();
        const replaced = await localSnapshot(target);
        assert.deepEqual(normalized(replaced.favorites), normalized(SOURCE_ROWS));
        assert.equal(replaced.theme, 'dark'); preservePrivate(replaced, targetBefore);
        await expect(observer.getByRole('navigation', { name: '主要导航' }).getByRole('button', { name: /我的观察/ }).locator('small')).toHaveText('2');
        await expect(observer.locator('html')).toHaveAttribute('data-theme', 'dark');
        assert.equal(businessRequests, beforeReplace, 'Cross-tab preference import reread market APIs');
        row.scenarios.push('explicit_replace_and_cross_tab_observers_reconcile_committed_local_rows');
        await screenshot(target, dialog, 'import-complete-dark');
        await dialog.getByRole('button', { name: '关闭个人配置', exact: true }).click();
        await drainBodies();
        await target.reload(); await ready(target);
        assert.deepEqual(await localSnapshot(target), replaced);
        await drainBodies();
      };
      let timer;
      try {
        await Promise.race([execute(), new Promise((_, fail) => { timer = setTimeout(() => fail(Error('WIDTH_DEADLINE_30_SECONDS')), 30000); })]);
        row.status = 'passed';
      } finally {
        clearTimeout(timer);
        for (const [label, value] of [['source', sourceContext], ['target', targetContext]]) if (value) { await value.close(); contexts.delete(value); row.context_close_completed.push(label); }
      }
    }
    await drainBodies();
    proof.original_requests_drained = activeRequests.size === 0;
    assert.deepEqual(proof.blocked_requests, []); assert.deepEqual(proof.errors, []);
    assert.ok(proof.requests.every((record) => record.method === 'GET'), 'An import/export operation made a write request');
    assert.ok(proof.requests.every((record) => { const url = new URL(record.url); return url.origin === origin || url.origin === config.public_api_origin; }), 'Unexpected connector or external request');
    for (const record of [...proof.responses.filter((entry) => entry.body_collected), ...proof.downloads]) assert.equal(sha(await readFile(resolve(options.output, record.file))), record.sha256);
    assert.equal(sha(await readFile(charts.path)), charts.sha256); assert.equal(sha(await readFile(local.path)), local.sha256);
    proof.status = 'passed';
  } catch (error) { proof.errors.push({ kind: 'runner', name: error.name, message: error.message }); process.exitCode = 1; }
  finally {
    for (const value of contexts) { try { await value.close(); } catch (error) { proof.errors.push({ kind: 'context-close', message: error.message }); } }
    if (browser) {
      try { await browser.close(); proof.browser_close_completed = true; proof.browser_connected_after_close = browser.isConnected(); }
      catch (error) { proof.errors.push({ kind: 'browser-close', message: error.message }); }
    }
    await Promise.allSettled(bodies);
    if (server) { server.closeIdleConnections(); await new Promise((done) => server.close(done)); proof.server_closed = !server.listening && sockets.size === 0; }
    if (!proof.browser_close_completed || proof.browser_connected_after_close !== false || !proof.server_closed || proof.errors.length) proof.status = 'unknown';
    await writeFile(resolve(options.output, 'proof.json'), JSON.stringify(proof, null, 2));
    console.log(JSON.stringify({ status: proof.status, widths: proof.widths.length, responses: proof.responses.length, downloads: proof.downloads.length, browser_closed: proof.browser_close_completed, server_closed: proof.server_closed, output: options.output }));
    if (proof.status !== 'passed') process.exitCode = 1;
  }
}

if (process.argv[1] && resolve(process.argv[1]) === fileURLToPath(import.meta.url)) {
  const options = argumentsFrom(process.argv.slice(2));
  if (options) await run(options);
  else console.log('node scripts/verify_personal_config_browser.mjs --build <absolute build> --seal <absolute publication.json> --output <absolute fresh artifacts directory>');
}
