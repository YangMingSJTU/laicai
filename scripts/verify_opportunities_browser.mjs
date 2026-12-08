/** Built UI with closed TEST DTOs. Never a live-source or public-deployment acceptance. */
import { createServer } from 'node:http';
import { readFile, mkdir, writeFile } from 'node:fs/promises';
import { resolve, relative, extname, isAbsolute, dirname } from 'node:path';
import { createHash } from 'node:crypto';
import { createRequire } from 'node:module';
import { fileURLToPath } from 'node:url';

const require = createRequire(new URL('../frontend/package.json', import.meta.url));
const { chromium } = require('@playwright/test');
const [buildArg, outputArg] = process.argv.slice(2);
if (!buildArg || !outputArg) throw new Error('Usage: node script <new-built-directory> <new-artifacts-directory>');
const build = resolve(buildArg), output = resolve(outputArg);
await mkdir(dirname(output), { recursive: true });
await mkdir(output, { recursive: false });
const config = JSON.parse(await readFile(resolve(build, 'public-monitor-config.json'), 'utf8'));
const sha = (bytes) => createHash('sha256').update(bytes).digest('hex');
const runner = await readFile(fileURLToPath(import.meta.url));
await writeFile(resolve(output, 'runner.mjs'), runner);
const proof = { contract: 'opportunities-built-browser/v1', scope: 'closed_test_dtos_not_live_market', widths: [], responses: [], requests: [], screenshots: [], browser_closed: false, server_closed: false, status: 'unknown' };
proof.runner_sha256 = sha(runner);
const sockets = new Set();
const server = createServer(async (request, response) => {
  try {
    const pathname = new URL(request.url, 'http://local').pathname;
    if (!pathname.startsWith(config.base_path)) { response.writeHead(404).end(); return; }
    const suffix = decodeURIComponent(pathname.slice(config.base_path.length)) || 'index.html';
    const file = resolve(build, suffix), rel = relative(build, file);
    if (rel.startsWith('..') || isAbsolute(rel)) throw new Error('path');
    const bytes = await readFile(file);
    response.writeHead(200, { 'Content-Type': ({ '.html': 'text/html', '.js': 'text/javascript', '.css': 'text/css', '.json': 'application/json' })[extname(file)] ?? 'application/octet-stream', 'Cache-Control': 'no-store' });
    response.end(bytes);
  } catch { response.writeHead(404).end(); }
});
server.on('connection', (socket) => { sockets.add(socket); socket.on('close', () => sockets.delete(socket)); });
await new Promise((resolveReady, reject) => { server.once('error', reject); server.listen(0, '127.0.0.1', resolveReady); });
const origin = `http://127.0.0.1:${server.address().port}`;
let browser;
let counter = 0;
const allBodies = [];
function data(now = Date.now()) {
  const at = (delta) => new Date(now + delta).toISOString();
  const analysis = { id: 'a'.repeat(64), as_of: '2026-12-07', created_at: at(-60000), valid_until: at(3600000), universe_id: 'TEST-universe', universe_version: 'v1', strategy_id: 'trend-pullback/v1', input_hash: 'b'.repeat(64), public_eligible: true, coverage: { universe_count: 50, evaluated_count: 45, eligible_count: 3, insufficient_count: 5, excluded_count: 42 } };
  const candidates = ['TEST趋势甲', 'TEST趋势乙', 'TEST趋势丙'].map((name, index) => ({ id: String(index + 1).repeat(64), instrument_id: `STOCK:SH.60000${index + 1}`, name, rank: index + 1, reference_close: '10.25', entry_low: '9.8', entry_high: '10.2', invalidation_below: '9.1', metrics: { ma20: '9.95', ma60: '9.5', return20: '0.04', return60: '0.08', volatility20: '0.02', max_drawdown60: '0.03', average_amount20: '100000000' }, reasons: ['TREND_ABOVE_MA60', 'MA20_ABOVE_MA60', 'LIQUIDITY_SCREEN_PASSED'], risk_flags: ['RULE_BASED_NOT_PROBABILITY', 'SAMPLED_QUOTES_NOT_TICKS'], state: index ? 'waiting_quote' : 'entry_condition_met', state_reason: index ? 'QUOTE_UNAVAILABLE' : 'ENTRY_BAND_REACHED', quote: index ? null : { price: '10.1', quote_at: at(-1000), received_at: at(-1000), fresh_until: at(179000), snapshot_expires_at: at(329000), source_id: 'test-source', clock_policy: 'strict-source-clock/v1' }, state_valid_until: index ? null : at(179000) }));
  return { contract: 'opportunities/v1', checked_at: at(0), status: 'ready', reason_code: null, analysis, candidates };
}
try {
  browser = await chromium.launch({ headless: true });
  for (const width of [1440, 1024, 768, 390]) {
    const context = await browser.newContext({ viewport: { width, height: 960 }, reducedMotion: 'reduce' });
    const page = await context.newPage();
    const errors = [];
    let mode = 'ready';
    const sample = data();
    page.on('pageerror', (error) => errors.push(error.name));
    page.on('request', (request) => proof.requests.push({ width, url: request.url(), method: request.method() }));
    page.on('response', (response) => {
      if (!response.ok()) return;
      const work = (async () => {
        const bytes = await response.body();
        const name = `body-${++counter}.bin`;
        await writeFile(resolve(output, name), bytes);
        proof.responses.push({ width, url: response.url(), status: response.status(), bytes: bytes.length, sha256: sha(bytes), file: name, body_collected: true });
      })();
      allBodies.push(work);
    });
    await page.route(`${config.public_api_origin}/**`, async (route) => {
      const path = new URL(route.request().url()).pathname;
      let value;
      if (path === '/api/v1/opportunities/history') value = { contract: 'opportunities-history/v1', checked_at: new Date().toISOString(), items: [{ ...sample.analysis, candidate_count: 3 }], has_more: false };
      else if (path === `/api/v1/opportunities/history/${sample.analysis.id}`) value = sample;
      else if (path === '/api/v1/opportunities') value = mode === 'ready' ? sample : { contract: 'opportunities/v1', checked_at: new Date().toISOString(), status: 'not_ready', reason_code: 'UNCONFIGURED', analysis: null, candidates: [] };
      else { await route.fulfill({ status: 503, contentType: 'application/json', headers: { 'cache-control': 'no-store' }, body: '{"detail":{"code":"TEST_UNAVAILABLE"}}' }); return; }
      await route.fulfill({ status: 200, contentType: 'application/json', headers: { 'cache-control': 'no-store', 'access-control-allow-origin': origin }, body: JSON.stringify(value) });
    });
    await page.route('http://127.0.0.1:11434/**', async (route) => {
      const path = new URL(route.request().url()).pathname;
      const payload = path === '/api/tags' ? { models: [{ name: 'test-local:latest', digest: 'c'.repeat(64) }] }
        : path === '/api/show' ? { model_info: { 'general.architecture': 'llama' }, details: { format: 'gguf' } }
        : path === '/api/chat' ? { model: 'test-local:latest', done: true, message: { role: 'assistant', content: 'TEST：这是原始推荐依据的辅助解释，不能作为当前买入信号。' } } : null;
      if (!payload) throw new Error('Unexpected model endpoint');
      await route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify(payload) });
    });
    await page.goto(origin + config.base_path);
    await page.getByRole('heading', { name: 'TEST趋势甲' }).waitFor();
    await page.getByText('入手条件已满足', { exact: true }).waitFor();
    if (await page.evaluate(() => document.documentElement.scrollWidth > innerWidth)) throw new Error('Horizontal overflow');
    const shot = `home-${width}.png`; await page.screenshot({ path: resolve(output, shot), fullPage: true }); proof.screenshots.push(shot);
    await page.getByRole('button', { name: '加入观察', exact: true }).first().click();
    await page.getByRole('button', { name: '已加入观察', exact: true }).waitFor();
    await page.reload();
    await page.getByRole('button', { name: '已加入观察', exact: true }).waitFor();
    await page.getByRole('button', { name: /我的观察/ }).click();
    await page.getByRole('heading', { name: 'TEST趋势甲' }).waitFor();
    await page.getByRole('button', { name: '推荐记录', exact: true }).click();
    await page.getByRole('button', { name: /2026-12-07/ }).click();
    await page.getByRole('heading', { name: '2026-12-07 的原始推荐' }).waitFor();
    await page.getByRole('button', { name: '本地 AI', exact: true }).click();
    await page.getByRole('button', { name: '连接本机 Ollama', exact: true }).waitFor();
    if (proof.requests.some((r) => r.width === width && /:1143[45]/.test(r.url))) throw new Error('Automatic Ollama request');
    const aiShot = `local-ai-${width}.png`; await page.screenshot({ path: resolve(output, aiShot), fullPage: true }); proof.screenshots.push(aiShot);
    await page.getByRole('button', { name: '连接本机 Ollama', exact: true }).click();
    await page.getByText(/已连接，找到 1 个本地模型/).waitFor();
    await page.getByRole('button', { name: '解释这份推荐证据', exact: true }).click();
    await page.getByText('TEST：这是原始推荐依据的辅助解释，不能作为当前买入信号。', { exact: true }).first().waitFor();
    await page.getByText('本机 AI 历史（1）', { exact: true }).waitFor();
    const modelReads = proof.requests.filter((r) => r.width === width && /:11434/.test(r.url)).length;
    if (modelReads !== 4) throw new Error('Unexpected model calls');
    await page.reload();
    await page.getByRole('button', { name: '本地 AI', exact: true }).click();
    await page.getByText('本机 AI 历史（1）', { exact: true }).waitFor();
    if (proof.requests.filter((r) => r.width === width && /:11434/.test(r.url)).length !== modelReads) throw new Error('Cache reopened model request');
    await page.getByText('本机 AI 历史（1）', { exact: true }).click();
    await page.getByRole('button', { name: '清除 AI 历史（保留收藏）', exact: true }).click();
    await page.getByText('本机 AI 历史（0）', { exact: true }).waitFor();
    await page.getByRole('button', { name: /我的观察/ }).click();
    await page.getByRole('heading', { name: 'TEST趋势甲' }).waitFor();
    if (proof.requests.some((r) => r.width === width && r.url.startsWith(config.public_api_origin) && r.method !== 'GET')) throw new Error('Private data posted to backend');
    mode = 'not_ready';
    await page.reload();
    await page.getByRole('heading', { name: '选股数据尚未齐备' }).waitFor();
    if (await page.getByRole('heading', { name: 'TEST趋势甲' }).count()) throw new Error('Old candidate survived withdrawal');
    if (errors.length) throw new Error('Page runtime error');
    proof.widths.push({ width, candidate_cards: 3, favorite_survived_reload: true, frozen_history_read: true, no_auto_ollama: true, actual_indexeddb_analysis_reload: true, ai_clear_preserves_favorite: true, model_responses: 'closed_mock_not_real_inference', unavailable_withdrawal: true, overflow: false });
    await context.close();
  }
  await Promise.all(allBodies);
  for (const row of proof.responses) if (sha(await readFile(resolve(output, row.file))) !== row.sha256) throw new Error('Saved body hash mismatch');
  proof.status = 'passed';
} catch (error) {
  proof.error = { name: error.name, message: String(error.message).slice(0, 200) };
  process.exitCode = 1;
} finally {
  if (browser) { await browser.close(); proof.browser_closed = true; }
  await Promise.allSettled(allBodies);
  server.closeIdleConnections();
  await new Promise((done) => server.close(done)); proof.server_closed = !server.listening && sockets.size === 0;
  await writeFile(resolve(output, 'proof.json'), JSON.stringify(proof, null, 2));
  console.log(JSON.stringify({ status: proof.status, widths: proof.widths.length, bodies: proof.responses.length, browser_closed: proof.browser_closed, server_closed: proof.server_closed, output }));
}
