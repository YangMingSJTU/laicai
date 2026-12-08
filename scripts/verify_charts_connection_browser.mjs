/** Built UI only: closed TEST charts, simulated quote polls and zero model requests. */
import assert from 'node:assert/strict';
import { createHash } from 'node:crypto';
import { createServer } from 'node:http';
import { lstat, mkdir, readFile, readdir, writeFile } from 'node:fs/promises';
import { dirname, extname, isAbsolute, relative, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';
import { chromium, expect } from '../frontend/node_modules/@playwright/test/index.mjs';
import ts from '../frontend/node_modules/typescript/lib/typescript.js';
import { argumentsFrom, fixtures as themeFixtures, admitFixtures } from './verify_public_theme_browser.mjs';
export { argumentsFrom };
const ROOT = resolve(dirname(fileURLToPath(import.meta.url)), '..');
const sha = (raw) => createHash('sha256').update(raw).digest('hex');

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

export function fixtures(now = Date.now(), revision = 0) {
  const sample = themeFixtures(now);
  const analysis = sample.opportunities.analysis;
  if (revision) { analysis.id = 'd'.repeat(64); analysis.input_hash = 'e'.repeat(64); }
  const bars = Array.from({ length: 61 }, (_, index) => ({
    trading_date: new Date(Date.UTC(2026, 9, 8 + index)).toISOString().slice(0, 10),
    close: ((1000 + index) / 100).toFixed(2), amount: String(100000000 + index * 10000),
    ma20: index < 19 ? null : ((2000 + 2 * index - 19) / 200).toFixed(3),
  }));
  for (const [index, item] of sample.opportunities.candidates.entries()) {
    item.reference_close = '10.60'; item.metrics.ma20 = '10.505'; item.metrics.ma60 = '10.305';
    if (revision) { item.id = String(index + 4).repeat(64); item.name = item.name.replace('主题', '新版'); }
  }
  sample.charts = {
    contract: 'opportunity-charts/v1', checked_at: new Date(now).toISOString(), analysis_id: analysis.id,
    input_hash: analysis.input_hash, as_of: analysis.as_of, input_cutoff: '2026-12-08T00:00:00Z',
    source_id: 'TEST-closed-chart-browser-source', price_basis: 'unadjusted', public_eligible: true,
    items: sample.opportunities.candidates.map((item) => ({ candidate_id: item.id, instrument_id: item.instrument_id, name: item.name, reference_close: item.reference_close, ma20: item.metrics.ma20, ma60: item.metrics.ma60, bars: structuredClone(bars) })),
  };
  return sample;
}

async function chartParser() {
  const path = resolve(ROOT, 'frontend/src/opportunities/charts-contract.ts');
  const original = await readFile(path);
  const compiled = ts.transpileModule(original.toString('utf8'), { compilerOptions: { module: ts.ModuleKind.ESNext, target: ts.ScriptTarget.ES2022 }, reportDiagnostics: true });
  assert.ok(!(compiled.diagnostics ?? []).some((entry) => entry.category === ts.DiagnosticCategory.Error));
  assert.ok(!/\bimport\s/.test(compiled.outputText));
  const implementation = await import(`data:text/javascript;base64,${Buffer.from(compiled.outputText).toString('base64')}`);
  return { original, path, sha256: sha(original), parse: implementation.parseOpportunityCharts, bind: implementation.bindOpportunityCharts };
}

export async function run(options) {
  const sealed = await sealFiles(options.build, options.seal);
  const config = JSON.parse(sealed.files['public-monitor-config.json'].bytes);
  assert.equal(config.contract, 'public-monitor-config/v1');
  assert.equal(config.base_path, '/laicai/');
  assert.match(config.public_api_origin, /^https:\/\/[a-z0-9.-]+\.ts\.net$/);
  const parser = await chartParser();
  await mkdir(dirname(options.output), { recursive: true });
  await mkdir(options.output, { recursive: false });
  const runner = await readFile(fileURLToPath(import.meta.url));
  await writeFile(resolve(options.output, 'runner.original.mjs'), runner);
  await writeFile(resolve(options.output, 'build-seal.original.json'), sealed.raw);
  await writeFile(resolve(options.output, 'charts-parser.original.ts'), parser.original);
  const proof = {
    contract: 'charts-connection-built-browser/v1', scope: 'closed_TEST_charts_not_live_source_or_inference', status: 'unknown',
    runner_sha256: sha(runner), build_seal_sha256: sha(sealed.raw), chart_parser_sha256: parser.sha256,
    widths: [], requests: [], responses: [], planned_fixture_responses: [], screenshots: [], blocked_requests: [], errors: [],
    browser_close_completed: false, browser_connected_after_close: null, server_closed: false,
    limits: ['All API DTOs are closed TEST fulfill. Actual static and successful fixture bodies are collected separately.', 'Quote polls use an explicitly controlled browser clock at the unchanged 60 second interval; not natural collection or multi-day evidence.', 'AI connection settings only. No loopback connector request, authentication, model invocation or credential access.'],
  };
  const sockets = new Set();
  const bodies = [];
  let sequence = 0;
  let browser;
  let server;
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
    await new Promise((done, reject) => { server.once('error', reject); server.listen(0, '127.0.0.1', done); });
    const origin = `http://127.0.0.1:${server.address().port}`;
    proof.static_origin = origin;
    browser = await chromium.launch({ headless: true });
    for (const width of [1440, 390, 320]) {
      const context = await browser.newContext({ viewport: { width, height: 960 }, colorScheme: 'light', reducedMotion: 'reduce' });
      const page = await context.newPage();
      page.setDefaultTimeout(5000);
      page.setDefaultNavigationTimeout(10000);
      const now = Date.now();
      const original = fixtures(now);
      const next = fixtures(now + 120002, 1);
      const deniedNext = fixtures(now + 180003, 1);
      deniedNext.opportunities.analysis.id = 'f'.repeat(64);
      deniedNext.charts.analysis_id = deniedNext.opportunities.analysis.id;
      for (const sample of [original, next, deniedNext]) {
        proof.fixture_parsers = await admitFixtures(sample);
        parser.bind(parser.parse(sample.charts), sample.opportunities.analysis, sample.opportunities.candidates);
      }
      await writeFile(resolve(options.output, `planned-fixtures-${width}.json`), JSON.stringify({ original, next, deniedNext }, null, 2));
      const row = { width, deadline_seconds: 30, geometry: [], theme_switches: [], chart_requests: [], controlled_poll_advances_ms: [] };
      let revision = 0;
      let chartDenied = false;
      let businessRequests = 0;
      let chartRequests = 0;
      let recommendationRequests = 0;
      const requests = [];
      page.on('pageerror', (error) => proof.errors.push({ width, kind: 'pageerror', message: error.message }));
      page.on('request', (request) => {
        const record = { width, method: request.method(), url: request.url() };
        requests.push(record); proof.requests.push(record);
        if (request.url().startsWith(config.public_api_origin)) businessRequests++;
        if (request.url().endsWith('/charts')) chartRequests++;
        if (request.url() === config.public_api_origin + '/api/v1/opportunities') recommendationRequests++;
      });
      page.on('response', (response) => {
        const record = { width, url: response.url(), status: response.status(), headers: response.headers(), body_collected: false };
        proof.responses.push(record);
        if (!response.ok()) { record.body_not_collected_reason = 'Consumer may cancel non-success body; headers do not prove received bytes.'; return; }
        const work = (async () => {
          try {
            const raw = await response.body();
            const file = `body-${String(++sequence).padStart(4, '0')}.bin`;
            await writeFile(resolve(options.output, file), raw);
            Object.assign(record, { body_collected: true, file, bytes: raw.length, sha256: sha(raw) });
            const url = new URL(response.url());
            if (url.origin === origin) {
              const name = url.pathname === config.base_path ? 'index.html' : url.pathname.slice(config.base_path.length);
              assert.equal(record.sha256, sealed.files[name]?.sha256);
            } else {
              record.response_scope = 'received_closed_fixture_not_live';
              assert.ok(proof.planned_fixture_responses.some((planned) => planned.width === width && planned.url === record.url && planned.status === record.status && planned.sha256 === record.sha256));
              if (url.pathname.endsWith('/charts')) parser.parse(JSON.parse(raw.toString('utf8')));
            }
          } catch (error) { proof.errors.push({ width, kind: 'body', url: record.url, message: error.message }); }
        })();
        bodies.push(work);
      });
      await page.route('**/*', async (route) => {
        const request = route.request();
        const url = new URL(request.url());
        const name = url.pathname === config.base_path ? 'index.html' : url.pathname.slice(config.base_path.length);
        if (request.method() === 'GET' && url.origin === origin && url.pathname.startsWith(config.base_path) && Object.hasOwn(sealed.files, name) && !url.search) { await route.continue(); return; }
        const sample = revision === 2 ? deniedNext : revision ? next : original;
        let value;
        if (request.method() === 'GET' && url.origin === config.public_api_origin && !url.search) {
          if (url.pathname === '/api/v1/opportunities') value = sample.opportunities;
          else if (url.pathname === `/api/v1/opportunities/${sample.charts.analysis_id}/charts`) value = sample.charts;
          else if (url.pathname === '/api/v1/monitor') value = sample.monitor;
        }
        if (value) {
          const denied = chartDenied && url.pathname.endsWith('/charts');
          const body = JSON.stringify(denied ? { detail: { code: 'TEST_CHARTS_WITHDRAWN' } } : value);
          const status = denied ? 403 : 200;
          proof.planned_fixture_responses.push({ width, url: request.url(), status, bytes: Buffer.byteLength(body), sha256: sha(body), scope: 'planned_fixture_not_received_body' });
          await route.fulfill({ status, contentType: 'application/json', headers: { 'cache-control': 'no-store', 'access-control-allow-origin': origin }, body });
          return;
        }
        proof.blocked_requests.push({ width, url: request.url(), method: request.method() });
        await route.abort('blockedbyclient');
      });
      async function geometry(label) {
        const value = await page.evaluate(() => ({ width: innerWidth, document: document.documentElement.scrollWidth, dialog: document.querySelector('dialog[open]') ? { client: document.querySelector('dialog[open]').clientWidth, scroll: document.querySelector('dialog[open]').scrollWidth } : null }));
        assert.ok(value.document <= value.width, `${label}: page overflow`);
        if (value.dialog) assert.ok(value.dialog.scroll <= value.dialog.client, `${label}: dialog overflow`);
        row.geometry.push({ label, ...value });
      }
      async function screenshot(label, dialog = false) {
        await geometry(label);
        const file = `${label}-${width}.png`;
        if (dialog) await page.getByRole('dialog').screenshot({ path: resolve(options.output, file) });
        else await page.screenshot({ path: resolve(options.output, file), fullPage: true });
        proof.screenshots.push(file);
      }
      async function axisTextColors(theme, amount) {
        const actual = await page.locator('.opp-price-chart').evaluate((node) => ({
          expected: getComputedStyle(document.querySelector('.opp-detail-caption')).color,
          background: getComputedStyle(document.querySelector('.opp-detail-dialog')).backgroundColor,
          texts: [...node.querySelectorAll('svg text')].map((element) => ({ text: element.textContent, fill: getComputedStyle(element).fill })),
        }));
        assert.ok(actual.texts.some((entry) => /^\d{2}-\d{2}$/.test(entry.text)), 'Date axis has no rendered labels');
        assert.ok(actual.texts.filter((entry) => /^[\d,.]+$/.test(entry.text)).length >= 3, 'Numeric axis has too few rendered labels');
        assert.ok(actual.texts.some((entry) => entry.text === '价格（元）'));
        if (amount) assert.ok(actual.texts.some((entry) => entry.text === '成交额（亿元）'));
        for (const entry of actual.texts) assert.equal(entry.fill, actual.expected, `${theme} SVG axis text did not use the theme's muted color: ${entry.text}`);
        const luminance = (value) => {
          const numbers = value.match(/^rgb\((\d+), (\d+), (\d+)\)$/)?.slice(1).map(Number);
          assert.ok(numbers);
          const linear = numbers.map((channel) => channel / 255 <= 0.04045 ? channel / 255 / 12.92 : ((channel / 255 + 0.055) / 1.055) ** 2.4);
          return linear[0] * 0.2126 + linear[1] * 0.7152 + linear[2] * 0.0722;
        };
        const foreground = luminance(actual.expected); const background = luminance(actual.background);
        const contrast = (Math.max(foreground, background) + 0.05) / (Math.min(foreground, background) + 0.05);
        assert.ok(contrast >= 4.5, `${theme} axis text contrast below 4.5`);
        row.axis_text_colors ??= [];
        row.axis_text_colors.push({ theme, amount, ...actual, contrast });
        const opposite = row.axis_text_colors.find((entry) => entry.theme !== theme);
        if (opposite) assert.notEqual(actual.expected, opposite.expected, 'Light/dark SVG labels did not change color');
      }
      async function switchTheme(expected) {
        const before = businessRequests;
        await page.getByRole('button', { name: expected === 'dark' ? '切换到深色模式' : '切换到浅色模式', exact: true }).click();
        await expect(page.locator('html')).toHaveAttribute('data-theme', expected);
        assert.equal(businessRequests, before);
        row.theme_switches.push({ expected, before, after: businessRequests });
      }
      const execute = async () => {
        await page.clock.install({ time: new Date(now) });
        await page.goto(origin + config.base_path);
        await expect(page.locator('.opp-sparkline')).toHaveCount(3);
        assert.equal(chartRequests, 1);
        assert.ok(!requests.some((request) => /OpportunityPriceChart.*\.js/.test(request.url)), 'Price chart chunk loaded eagerly');
        row.initial_lazy_chunk_absent = true;
        await screenshot('home-light');
        await switchTheme('dark');
        await screenshot('home-dark');
        const button = page.getByRole('button', { name: '走势与依据', exact: true }).first();
        await button.scrollIntoViewIfNeeded();
        const scrollBefore = await page.evaluate(() => scrollY);
        await button.click();
        const dialog = page.getByRole('dialog');
        await expect(dialog).toBeVisible();
        await expect(dialog.locator('.opp-price-chart svg')).toHaveCount(1);
        assert.ok(requests.some((request) => /OpportunityPriceChart.*\.js/.test(request.url)), 'Lazy chunk was not observed after opening');
        row.lazy_chunk_after_open = true;
        await axisTextColors('dark', false);
        await screenshot('detail-dark', true);
        await dialog.getByRole('button', { name: '近20日', exact: true }).click();
        await expect(dialog.getByRole('button', { name: '近20日', exact: true })).toHaveAttribute('aria-pressed', 'true');
        await dialog.getByLabel('显示 MA20', { exact: true }).uncheck();
        await dialog.getByLabel('显示成交额', { exact: true }).check();
        await expect(dialog.locator('.opp-price-chart')).toHaveAttribute('data-amount', 'true');
        await dialog.getByText('查看 20 日明细与来源', { exact: true }).click();
        await expect(dialog.getByRole('table').getByRole('row')).toHaveCount(21);
        await expect(dialog.getByRole('table')).not.toContainText('窗口不足');
        await axisTextColors('dark', true);
        await screenshot('detail-amount-table-dark', true);
        await dialog.getByRole('button', { name: '关闭股票详情', exact: true }).click();
        await expect(button).toBeFocused();
        assert.equal(await page.evaluate(() => scrollY), scrollBefore);
        row.close_restores_focus_and_scroll = true;
        await page.evaluate(() => scrollTo({ top: 0, behavior: 'instant' }));
        await switchTheme('light');
        await button.click();
        await expect(dialog.locator('.opp-price-chart svg')).toHaveCount(1);
        await axisTextColors('light', false);
        await dialog.getByLabel('显示成交额', { exact: true }).check();
        await expect(dialog.locator('.opp-price-chart')).toHaveAttribute('data-amount', 'true');
        await axisTextColors('light', true);
        await dialog.getByLabel('显示成交额', { exact: true }).uncheck();
        await screenshot('detail-light', true);
        const beforeSame = chartRequests;
        await page.clock.fastForward(60001);
        await expect.poll(() => recommendationRequests).toBe(2);
        assert.equal(chartRequests, beforeSame, 'Same-analysis quote poll reread daily charts');
        row.controlled_poll_advances_ms.push(60001);
        revision = 1;
        await page.clock.fastForward(60001);
        await expect(dialog.getByText(/首页资料已更新或暂不可用/)).toBeVisible();
        await expect(dialog.getByRole('heading', { name: /TEST主题甲/ })).toBeVisible();
        await expect(dialog.getByRole('heading', { name: /TEST新版甲/ })).toHaveCount(0);
        await expect(page.locator('.opp-sparkline')).toHaveCount(3);
        await expect(dialog.locator('.opp-price-chart svg')).toHaveCount(1);
        await dialog.getByText('查看 60 日明细与来源', { exact: true }).click();
        await expect(dialog.getByRole('table').getByRole('row')).toHaveCount(61);
        row.controlled_poll_advances_ms.push(60001);
        row.new_analysis_preserves_original_selection = true;
        row.new_analysis_preserves_original_chart = true;
        chartDenied = true;
        revision = 2;
        await page.clock.fastForward(60001);
        await expect(dialog.locator('.opp-price-chart svg')).toHaveCount(0);
        await expect(dialog.getByRole('table')).toHaveCount(0);
        await expect(dialog.getByText(/这份日线走势尚未读取成功/)).toBeVisible();
        await expect(dialog.getByRole('heading', { name: /TEST主题甲/ })).toBeVisible();
        row.controlled_poll_advances_ms.push(60001);
        row.open_detail_withdrawal_clears_chart_and_rows = true;
        await dialog.getByRole('button', { name: '关闭股票详情', exact: true }).click();
        chartDenied = false;
        await page.getByRole('button', { name: '重新读取日线', exact: true }).click();
        await expect(page.locator('.opp-sparkline')).toHaveCount(3);
        const noAutoBefore = businessRequests;
        await page.getByRole('navigation', { name: '主要导航' }).getByRole('button', { name: 'AI 连接', exact: true }).click();
        await expect(page.locator('.ai-connection')).toBeVisible();
        assert.equal(businessRequests, noAutoBefore);
        assert.ok(!requests.some((request) => { const url = new URL(request.url); return url.hostname === '127.0.0.1' && url.origin !== origin; }));
        row.ai_no_automatic_connector_request = true;
        await page.getByLabel('本机配对码', { exact: true }).fill('TEST-DRAFT');
        await switchTheme('dark');
        await expect(page.getByLabel('本机配对码', { exact: true })).toHaveValue('TEST-DRAFT');
        await switchTheme('light');
        await expect(page.getByLabel('本机配对码', { exact: true })).toHaveValue('TEST-DRAFT');
        row.ai_pair_draft_preserved_by_theme = true;
        await screenshot('ai-connection-light');
        await page.getByRole('navigation', { name: '主要导航' }).getByRole('button', { name: '今日机会', exact: true }).click();
        chartDenied = true;
        await page.getByRole('button', { name: '更新结果', exact: true }).click();
        await expect(page.locator('.opp-sparkline')).toHaveCount(0);
        await expect(page.locator('.opp-card')).toHaveCount(3);
        await expect(page.getByRole('button', { name: '重新读取日线', exact: true })).toBeVisible();
        row.chart_withdrawal_keeps_recommendations = true;
        await screenshot('charts-withdrawn');
        row.chart_requests.push(chartRequests);
        await Promise.all(bodies);
      };
      let timer;
      try {
        await Promise.race([execute(), new Promise((_, reject) => { timer = setTimeout(() => reject(Error('WIDTH_DEADLINE_30_SECONDS')), 30000); })]);
        proof.widths.push(row);
      } finally { clearTimeout(timer); await context.close(); }
    }
    await Promise.all(bodies);
    assert.deepEqual(proof.blocked_requests, []);
    assert.deepEqual(proof.errors, []);
    for (const record of proof.responses) if (record.body_collected) assert.equal(sha(await readFile(resolve(options.output, record.file))), record.sha256);
    assert.equal(sha(await readFile(parser.path)), parser.sha256);
    proof.status = 'passed';
  } catch (error) { proof.errors.push({ kind: 'runner', name: error.name, message: error.message }); process.exitCode = 1; }
  finally {
    if (browser) {
      try { await browser.close(); proof.browser_close_completed = true; proof.browser_connected_after_close = browser.isConnected(); }
      catch (error) { proof.errors.push({ kind: 'close', message: error.message }); }
    }
    await Promise.allSettled(bodies);
    if (server) { server.closeIdleConnections(); await new Promise((done) => server.close(done)); proof.server_closed = !server.listening && sockets.size === 0; }
    if (!proof.browser_close_completed || proof.browser_connected_after_close !== false || !proof.server_closed || proof.errors.length) proof.status = 'unknown';
    await writeFile(resolve(options.output, 'proof.json'), JSON.stringify(proof, null, 2));
    console.log(JSON.stringify({ status: proof.status, widths: proof.widths.length, responses: proof.responses.length, browser_closed: proof.browser_close_completed, server_closed: proof.server_closed, output: options.output }));
    if (proof.status !== 'passed') process.exitCode = 1;
  }
}

if (process.argv[1] && resolve(process.argv[1]) === fileURLToPath(import.meta.url)) {
  const options = argumentsFrom(process.argv.slice(2));
  if (options) await run(options);
  else console.log('node scripts/verify_charts_connection_browser.mjs --build <absolute build> --seal <absolute publication.json> --output <absolute fresh artifacts directory>');
}
