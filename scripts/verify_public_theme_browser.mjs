/** Isolated built-UI theme checks with closed synthetic DTOs; never live-market evidence. */
import assert from 'node:assert/strict';
import { createHash } from 'node:crypto';
import { createServer } from 'node:http';
import { lstat, mkdir, readFile, readdir, writeFile } from 'node:fs/promises';
import { dirname, extname, isAbsolute, relative, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';
import { chromium, expect } from '../frontend/node_modules/@playwright/test/index.mjs';
import { productionPublicParser } from './public_monitor_contract.mjs';
import { productionOpportunitiesParser } from './verify_opportunities_live_browser.mjs';

const ROOT = resolve(dirname(fileURLToPath(import.meta.url)), '..');
const THEME_KEY = 'laicai.appearance.theme.v1';
const sha = (raw) => createHash('sha256').update(raw).digest('hex');

export function argumentsFrom(argv) {
  if (argv.length === 1 && argv[0] === '--help') return null;
  const args = {};
  for (let i = 0; i < argv.length; i += 2) {
    assert.ok(['--build', '--seal', '--output'].includes(argv[i]));
    assert.ok(argv[i + 1] && !Object.hasOwn(args, argv[i]));
    args[argv[i]] = argv[i + 1];
  }
  for (const key of ['--build', '--seal', '--output']) assert.ok(isAbsolute(args[key] ?? ''));
  const inside = relative(resolve(ROOT, 'artifacts'), resolve(args['--output']));
  assert.ok(inside && !inside.startsWith('..') && !isAbsolute(inside));
  return { build: resolve(args['--build']), seal: resolve(args['--seal']), output: resolve(args['--output']) };
}

/** All names and source IDs mark this as synthetic. Stock-shaped IDs exercise the public UI guard. */
export function fixtures(now = Date.now()) {
  const at = (delta) => new Date(now + delta).toISOString();
  const analysis = {
    id: 'a'.repeat(64), as_of: '2026-12-07', created_at: at(-60_000), valid_until: at(3_600_000),
    universe_id: 'TEST-theme-universe', universe_version: 'v1', strategy_id: 'trend-pullback/v1',
    input_hash: 'b'.repeat(64), public_eligible: true,
    coverage: { universe_count: 50, evaluated_count: 45, eligible_count: 3, insufficient_count: 5, excluded_count: 42 },
  };
  const candidates = ['TEST主题甲', 'TEST主题乙', 'TEST主题丙'].map((name, index) => ({
    id: String(index + 1).repeat(64), instrument_id: `STOCK:SH.60000${index + 1}`, name, rank: index + 1,
    reference_close: '10.25', entry_low: '9.8', entry_high: '10.2', invalidation_below: '9.1',
    metrics: { ma20: '9.95', ma60: '9.5', return20: '0.04', return60: '0.08', volatility20: '0.02', max_drawdown60: '0.03', average_amount20: '100000000' },
    reasons: ['TREND_ABOVE_MA60', 'MA20_ABOVE_MA60', 'LIQUIDITY_SCREEN_PASSED'],
    risk_flags: ['RULE_BASED_NOT_PROBABILITY', 'SAMPLED_QUOTES_NOT_TICKS'],
    state: index ? 'waiting_quote' : 'entry_condition_met',
    state_reason: index ? 'QUOTE_UNAVAILABLE' : 'ENTRY_BAND_REACHED',
    quote: index ? null : { price: '10.1', quote_at: at(-1000), received_at: at(0), fresh_until: at(179_000), snapshot_expires_at: at(330_000), source_id: 'TEST-theme-source', clock_policy: 'strict-source-clock/v1' },
    state_valid_until: index ? null : at(179_000),
  }));
  const instruments = candidates.slice(0, 2).map((candidate, index) => ({
    instrument_id: candidate.instrument_id, name: candidate.name,
    last_price: index ? '9.9' : '10.1', previous_close: '10.0', quote_at: at(-1000), received_at: at(0),
    fresh_until: at(179_000), snapshot_expires_at: at(330_000), availability: 'snapshot', reason: null,
    clock_policy: 'strict-source-clock/v1', last_known_quote: null,
  }));
  const rules = instruments.map((row, index) => ({
    id: `00000000-0000-4000-8000-00000000000${index + 1}`, version: 1, instrument_id: row.instrument_id,
    side: index ? 'sell' : 'buy', direction: index ? 'cross_below' : 'cross_above', threshold: '10.0',
    enabled: true, created_at: at(-3_600_000), updated_at: at(-3_600_000),
  }));
  const alerts = instruments.map((row, index) => ({
    active: true, id: (index ? 'e' : 'd').repeat(64), rule_id: rules[index].id,
    instrument_id: row.instrument_id, name: row.name, side: rules[index].side, direction: rules[index].direction,
    threshold: '10.0', price: row.last_price, triggered_at: at(0), quote_at: at(-1000), valid_until: at(179_000),
    source_id: 'TEST-theme-source', quote_id: (index ? '7' : '6').repeat(64), previous_quote_id: (index ? '9' : '8').repeat(64),
    rule_version: 1, time_policy: 'five-minute-snapshot-skew60/v1',
  }));
  return {
    opportunities: { contract: 'opportunities/v1', checked_at: at(0), status: 'ready', reason_code: null, analysis, candidates },
    history: { contract: 'opportunities-history/v1', checked_at: at(0), items: [{ ...analysis, candidate_count: candidates.length }], has_more: false },
    empty: { contract: 'opportunities/v1', checked_at: at(0), status: 'not_ready', reason_code: 'UNCONFIGURED', analysis: null, candidates: [] },
    monitor: {
      contract: 'intraday-monitor/v3', checked_at: at(0), quote_status: 'ready', fresh_until: at(179_000),
      poll_interval_seconds: 60, source_id: 'TEST-theme-source', last_error_code: null, instruments, rules, alerts,
      alert_limit: 50, has_more_alerts: false, collection_interval_seconds: 300,
      time_policy: 'five-minute-snapshot-skew60/v1', last_success_at: at(0), next_expected_check_at: at(300_000),
      snapshot_expires_at: at(330_000), availability: 'scheduled', max_future_skew_seconds: 60,
    },
  };
}

export async function admitFixtures(value) {
  const monitor = await productionPublicParser();
  const opportunities = await productionOpportunitiesParser();
  monitor.parse(value.monitor);
  opportunities.parse(value.opportunities);
  opportunities.parse(value.empty);
  opportunities.history(value.history);
  return { monitor_parser_sha256: monitor.parser_sha256, opportunities_parser_sha256: opportunities.sha256 };
}

export function assertDarkSurfaces(rows) {
  assert.ok(rows.length >= 3, 'Missing visible surfaces');
  for (const row of rows) {
    const values = /^rgba?\(([^)]+)\)$/.exec(row.background)?.[1].split(',').map(Number);
    if (!values || values[3] === 0) continue;
    const brightness = (values[0] * 0.2126 + values[1] * 0.7152 + values[2] * 0.0722) / 255;
    assert.ok(Number.isFinite(brightness) && brightness < 0.75, `${row.selector}: retained a light opaque surface in dark mode`);
  }
}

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

export async function run(options) {
  const sealed = await sealFiles(options.build, options.seal);
  const config = JSON.parse(sealed.files['public-monitor-config.json'].bytes);
  assert.equal(config.contract, 'public-monitor-config/v1');
  assert.equal(config.base_path, '/laicai/');
  assert.match(config.public_api_origin, /^https:\/\/[a-z0-9.-]+\.ts\.net$/);
  await mkdir(dirname(options.output), { recursive: true });
  await mkdir(options.output, { recursive: false });
  const runner = await readFile(fileURLToPath(import.meta.url));
  await writeFile(resolve(options.output, 'runner.original.mjs'), runner);
  await writeFile(resolve(options.output, 'build-seal.original.json'), sealed.raw);
  const proof = {
    contract: 'public-theme-built-browser/v1', scope: 'closed_synthetic_theme_ui_not_live_market',
    runner_sha256: sha(runner), build_seal_sha256: sha(sealed.raw), status: 'unknown',
    widths: [], requests: [], responses: [], planned_fixture_responses: [], screenshots: [], blocked_requests: [], body_errors: [], page_errors: [],
    browser_close_completed: false, browser_connected_after_close: null, server_closed: false,
    limits: ['No actual public API or Ollama requests; only loopback build bytes and closed fixture fulfill.', 'AI draft selection is checked across theme switches only, not across tab unmount or reload.', 'This does not prove public deployment, real quotes, model inference or user-profile migration.'],
  };
  let browser;
  let server;
  const sockets = new Set();
  const bodies = [];
  let responseSequence = 0;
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
    for (const width of [1440, 390]) {
      const context = await browser.newContext({ viewport: { width, height: 960 }, colorScheme: 'dark', reducedMotion: 'reduce' });
      const page = await context.newPage();
      page.setDefaultTimeout(5000);
      page.setDefaultNavigationTimeout(10_000);
      let mode = 'ready';
      const sample = fixtures();
      proof.fixture_parsers = await admitFixtures(sample);
      await writeFile(resolve(options.output, `planned-fixtures-${width}.json`), JSON.stringify(sample, null, 2));
      const row = { width, initial_system_dark: false, explicit_light_reload: false, favorite_retained: false, ai_draft_retained: false, tabs: [], theme_switches: [], deadline_seconds: 30 };
      let businessRequests = 0;
      page.on('pageerror', (error) => proof.page_errors.push({ width, name: error.name, message: error.message }));
      page.on('request', (request) => {
        proof.requests.push({ width, method: request.method(), url: request.url() });
        if (request.url().startsWith(config.public_api_origin)) businessRequests++;
      });
      page.on('response', (response) => {
        const record = { width, url: response.url(), status: response.status(), headers: response.headers(), body_collected: false };
        proof.responses.push(record);
        if (!response.ok()) { record.body_not_collected_reason = 'Non-success consumer may cancel its body; headers do not prove received bytes.'; return; }
        const work = (async () => {
          try {
            const bytes = await response.body();
            const name = `body-${String(++responseSequence).padStart(4, '0')}.bin`;
            await writeFile(resolve(options.output, name), bytes);
            Object.assign(record, { body_collected: true, file: name, bytes: bytes.length, sha256: sha(bytes) });
            const url = new URL(response.url());
            if (url.origin === origin) {
              const file = url.pathname === config.base_path ? 'index.html' : url.pathname.slice(config.base_path.length);
              assert.equal(record.sha256, sealed.files[file]?.sha256);
            } else {
              record.response_scope = 'received_closed_fixture_not_live';
              assert.ok(proof.planned_fixture_responses.some((planned) => planned.width === width && planned.url === response.url() && planned.status === response.status() && planned.sha256 === record.sha256));
            }
          } catch (error) { proof.body_errors.push({ width, url: response.url(), message: error.message }); }
        })();
        bodies.push(work);
      });
      await page.route('**/*', async (route) => {
        const request = route.request();
        const url = new URL(request.url());
        const staticName = url.pathname === config.base_path ? 'index.html' : url.pathname.slice(config.base_path.length);
        if (request.method() === 'GET' && url.origin === origin && url.pathname.startsWith(config.base_path) && Object.hasOwn(sealed.files, staticName)) { await route.continue(); return; }
        let value;
        if (request.method() === 'GET' && url.origin === config.public_api_origin) {
          if (url.pathname === '/api/v1/opportunities') value = mode === 'empty' ? sample.empty : sample.opportunities;
          else if (url.pathname === '/api/v1/opportunities/history') value = sample.history;
          else if (url.pathname === `/api/v1/opportunities/history/${sample.opportunities.analysis.id}`) value = sample.opportunities;
          else if (url.pathname === '/api/v1/monitor') value = sample.monitor;
        }
        if (value && !url.search) {
          const failing = mode === 'error' && url.pathname === '/api/v1/opportunities';
          const body = JSON.stringify(failing ? { detail: { code: 'TEST_THEME_UNAVAILABLE' } } : value);
          const status = failing ? 503 : 200;
          proof.planned_fixture_responses.push({ width, url: request.url(), status, bytes: Buffer.byteLength(body), sha256: sha(body), scope: 'planned_closed_fixture_not_received_body' });
          await route.fulfill({ status, contentType: 'application/json', headers: { 'cache-control': 'no-store', 'access-control-allow-origin': origin }, body });
          return;
        }
        proof.blocked_requests.push({ width, url: request.url(), method: request.method() });
        await route.abort('blockedbyclient');
      });
      const stable = () => page.evaluate(() => new Promise((done) => requestAnimationFrame(() => requestAnimationFrame(done))));
      const theme = async (expected) => { await expect(page.locator('html')).toHaveAttribute('data-theme', expected); };
      const switchTheme = async (expected) => {
        const count = businessRequests;
        const before = await page.evaluate(() => performance.timeOrigin);
        await page.getByRole('button', { name: expected === 'dark' ? '切换到深色模式' : '切换到浅色模式', exact: true }).click();
        await theme(expected);
        await stable();
        assert.equal(businessRequests, count, 'Theme switch triggered a business API read');
        assert.equal(await page.evaluate(() => performance.timeOrigin), before, 'Theme switch navigated the document');
        row.theme_switches.push({ expected, business_requests_before: count, business_requests_after: businessRequests, document_time_origin: before });
      };
      const screenshot = async (label) => {
        await page.evaluate(() => scrollTo({ top: 0, left: 0, behavior: 'instant' }));
        assert.equal(await page.evaluate(() => scrollY), 0);
        const geometry = await page.evaluate(() => ({ width: innerWidth, scroll_width: document.documentElement.scrollWidth, theme: document.documentElement.dataset.theme }));
        assert.ok(geometry.scroll_width <= geometry.width, `${label}: horizontal overflow`);
        const file = `${label}-${width}.png`;
        await page.screenshot({ path: resolve(options.output, file), fullPage: true });
        proof.screenshots.push(file);
        return geometry;
      };
      const surfaces = async () => page.evaluate(() => {
        const selectors = ['.opp-shell', '.opp-header', '.opp-hero', '.opp-card', '.opp-entry', '.opp-empty', '.opp-history-list button', '.opp-history-detail', '.local-ai-panel', '.local-ai-controls select', '.public-status-banner', '.public-instrument-card', '.public-events'];
        return selectors.flatMap((selector) => {
          const element = document.querySelector(selector);
          if (!element || !element.getClientRects().length) return [];
          const style = getComputedStyle(element);
          return [{ selector, color: style.color, background: style.backgroundColor, background_image: style.backgroundImage, color_scheme: style.colorScheme }];
        });
      });
      const execute = async () => {
        await page.goto(origin + config.base_path);
        await page.getByRole('heading', { name: 'TEST主题甲', exact: true }).waitFor();
        await theme('dark');
        assert.equal(await page.evaluate((key) => localStorage.getItem(key), THEME_KEY), null);
        row.initial_system_dark = true;
        await screenshot('initial-system-dark');
        await page.getByRole('button', { name: '加入观察', exact: true }).first().click();
        await page.getByRole('button', { name: '已加入观察', exact: true }).waitFor();
        await switchTheme('light');
        assert.equal(await page.evaluate((key) => localStorage.getItem(key), THEME_KEY), 'light');
        await screenshot('explicit-light');
        await page.reload();
        await theme('light');
        await page.getByRole('button', { name: '已加入观察', exact: true }).waitFor();
        row.explicit_light_reload = true;
        row.favorite_retained = true;
        await switchTheme('dark');
        for (const [tab, name] of [['today', '今日机会'], ['watch', '我的观察'], ['monitor', '五分钟盯盘'], ['history', '推荐记录'], ['ai', '本地 AI']]) {
          await page.getByRole('navigation', { name: '主要导航' }).getByRole('button', { name: new RegExp(name) }).click();
          if (tab === 'today' || tab === 'watch') await page.getByRole('heading', { name: 'TEST主题甲', exact: true }).waitFor();
          if (tab === 'monitor') {
            await page.locator('.public-instrument-card').first().waitFor();
            await expect(page.locator('.public-events-list > li')).toHaveCount(2);
            row.quote_direction_colors = await page.locator('.public-quote-change').evaluateAll((elements) => elements.map((element) => ({ direction: element.dataset.direction, color: getComputedStyle(element).color, text: element.textContent })));
            assert.deepEqual(row.quote_direction_colors.map((item) => item.direction).sort(), ['down', 'up']);
            assert.notEqual(row.quote_direction_colors[0].color, row.quote_direction_colors[1].color);
          }
          if (tab === 'history') {
            await page.getByRole('button', { name: /2026-12-07/ }).click();
            await page.getByRole('heading', { name: '2026-12-07 的原始推荐', exact: true }).waitFor();
          }
          if (tab === 'ai') {
            await page.getByRole('combobox', { name: /^本机接口/ }).selectOption('http://127.0.0.1:11435');
          }
          await stable();
          await switchTheme('light');
          if (tab === 'ai') await expect(page.getByRole('combobox', { name: /^本机接口/ })).toHaveValue('http://127.0.0.1:11435');
          await switchTheme('dark');
          if (tab === 'ai') {
            await expect(page.getByRole('combobox', { name: /^本机接口/ })).toHaveValue('http://127.0.0.1:11435');
            row.ai_draft_retained = true;
          }
          const visibleSurfaces = await surfaces();
          assertDarkSurfaces(visibleSurfaces);
          row.tabs.push({ tab, geometry: await screenshot(`dark-${tab}`), surfaces: visibleSurfaces });
        }
        mode = 'empty';
        await page.reload();
        await page.getByRole('heading', { name: '选股数据尚未齐备', exact: true }).waitFor();
        await theme('dark');
        row.empty_geometry = await screenshot('dark-empty');
        row.empty_surfaces = await surfaces();
        assertDarkSurfaces(row.empty_surfaces);
        mode = 'error';
        await page.reload();
        await page.getByRole('heading', { name: '推荐结果暂时无法读取', exact: true }).waitFor();
        await theme('dark');
        row.error_geometry = await screenshot('dark-error');
        row.error_surfaces = await surfaces();
        assertDarkSurfaces(row.error_surfaces);
        assert.equal(await page.locator('.opp-card').count(), 0);
      };
      let timer;
      try {
        await Promise.race([execute(), new Promise((_, reject) => { timer = setTimeout(() => reject(Error('WIDTH_DEADLINE_30_SECONDS')), 30_000); })]);
        proof.widths.push(row);
      } finally { clearTimeout(timer); await context.close(); }
    }
    await Promise.all(bodies);
    assert.deepEqual(proof.blocked_requests, []);
    assert.deepEqual(proof.body_errors, []);
    assert.deepEqual(proof.page_errors, []);
    for (const record of proof.responses) if (record.body_collected) assert.equal(sha(await readFile(resolve(options.output, record.file))), record.sha256);
    proof.status = 'passed';
  } catch (error) {
    proof.error = { name: error.name, message: error.message };
    process.exitCode = 1;
  } finally {
    if (browser) {
      try { await browser.close(); proof.browser_close_completed = true; proof.browser_connected_after_close = browser.isConnected(); }
      catch (error) { proof.browser_close_error = error.message; process.exitCode = 1; }
    }
    await Promise.allSettled(bodies);
    if (server) { server.closeIdleConnections(); await new Promise((done) => server.close(done)); proof.server_closed = !server.listening && sockets.size === 0; }
    if (!proof.browser_close_completed || proof.browser_connected_after_close !== false || !proof.server_closed) proof.status = 'unknown';
    await writeFile(resolve(options.output, 'proof.json'), JSON.stringify(proof, null, 2));
    console.log(JSON.stringify({ status: proof.status, widths: proof.widths.length, responses: proof.responses.length, browser_closed: proof.browser_close_completed, server_closed: proof.server_closed, output: options.output }));
    if (proof.status !== 'passed') process.exitCode = 1;
  }
}

if (process.argv[1] && resolve(process.argv[1]) === fileURLToPath(import.meta.url)) {
  const options = argumentsFrom(process.argv.slice(2));
  if (options) await run(options);
  else console.log('node scripts/verify_public_theme_browser.mjs --build <absolute sealed public build> --seal <absolute JSON with exact files map> --output <absolute fresh artifacts directory>');
}
