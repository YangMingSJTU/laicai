/** Two-width anonymous live Pages theme smoke. No fixtures, routes, source calls or model UI. */
import assert from 'node:assert/strict';
import { createHash } from 'node:crypto';
import { mkdir, readFile, writeFile } from 'node:fs/promises';
import { dirname, isAbsolute, relative, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';
import { chromium, expect } from '../frontend/node_modules/@playwright/test/index.mjs';
import { assertPublication, productionOpportunitiesParser } from './verify_opportunities_live_browser.mjs';

const ROOT = resolve(dirname(fileURLToPath(import.meta.url)), '..');
const PAGES = 'https://yangmingsjtu.github.io/laicai/';
const API = 'https://legion2022.tail01ae2e.ts.net/api/v1/opportunities';
const sha = (raw) => createHash('sha256').update(raw).digest('hex');

export function argumentsFrom(argv) {
  if (argv.length === 1 && argv[0] === '--help') return null;
  const values = {};
  for (let i = 0; i < argv.length; i += 2) {
    assert.ok(['--publication', '--output'].includes(argv[i]));
    assert.ok(argv[i + 1] && !Object.hasOwn(values, argv[i]));
    values[argv[i]] = argv[i + 1];
  }
  for (const key of ['--publication', '--output']) assert.ok(isAbsolute(values[key] ?? ''));
  const output = resolve(values['--output']);
  const child = relative(resolve(ROOT, 'artifacts'), output);
  assert.ok(child && !child.startsWith('..') && !isAbsolute(child));
  return { publication: resolve(values['--publication']), output };
}

export async function run(options) {
  const publicationRaw = await readFile(options.publication);
  const publication = assertPublication(JSON.parse(publicationRaw));
  const parser = await productionOpportunitiesParser();
  await mkdir(dirname(options.output), { recursive: true });
  await mkdir(options.output, { recursive: false });
  const runner = await readFile(fileURLToPath(import.meta.url));
  await writeFile(resolve(options.output, 'runner.original.mjs'), runner);
  await writeFile(resolve(options.output, 'publication.original.json'), publicationRaw);
  const proof = {
    contract: 'public-theme-live-browser/v1', status: 'unknown',
    scope: 'two_width_real_https_theme_only_normal_browser_not_forced_public_ip',
    publication_sha256: sha(publicationRaw), commit: publication.commit, runner_sha256: sha(runner),
    parser_sha256: parser.sha256, widths: [], requests: [], responses: [], screenshots: [], errors: [],
    browser_close_completed: false, browser_connected_after_close: null,
    limits: ['Normal browser transport; actual peers recorded separately, no forced public-IP or DNS claim.', 'No fixture/route/model invocation/source collection/business write. Theme preference is isolated browser storage.', 'This finite smoke does not revalidate full trading logic, multi-day stability or every external network.'],
  };
  const bodies = [];
  let browser;
  let sequence = 0;
  try {
    browser = await chromium.launch({ headless: true });
    for (const width of [1440, 390]) {
      const context = await browser.newContext({ viewport: { width, height: 960 }, colorScheme: 'dark', reducedMotion: 'reduce' });
      const page = await context.newPage();
      page.setDefaultTimeout(5000);
      page.setDefaultNavigationTimeout(10_000);
      let apiRequests = 0;
      const row = { width, system_dark: false, click_light: false, reload_light: false, theme_no_api_reread: false, deadline_seconds: 30 };
      page.on('pageerror', (error) => proof.errors.push({ width, kind: 'pageerror', message: error.message }));
      page.on('request', (request) => {
        const url = new URL(request.url());
        const name = url.pathname === '/laicai/' ? 'index.html' : url.pathname.slice('/laicai/'.length);
        const permitted = request.method() === 'GET' && (request.url() === API || (url.origin === new URL(PAGES).origin && url.pathname.startsWith('/laicai/') && Object.hasOwn(publication.files, name) && !url.search));
        const headers = request.headers();
        if (!permitted || ['authorization', 'proxy-authorization', 'cookie'].some((key) => Object.hasOwn(headers, key))) proof.errors.push({ width, kind: 'request_boundary', url: request.url(), method: request.method() });
        proof.requests.push({ width, url: request.url(), method: request.method() });
        if (request.url() === API) apiRequests++;
      });
      page.on('response', (response) => {
        const record = { width, url: response.url(), status: response.status(), headers: response.headers(), body_collected: false };
        proof.responses.push(record);
        const work = (async () => {
          try {
            record.actual_peer = await response.serverAddr();
            if (!response.ok()) { record.body_not_collected_reason = 'Non-success body not collected; status/headers are not received bytes.'; return; }
            const bytes = await response.body();
            const file = `body-${String(++sequence).padStart(4, '0')}.bin`;
            await writeFile(resolve(options.output, file), bytes);
            Object.assign(record, { file, bytes: bytes.length, sha256: sha(bytes), body_collected: true });
            if (response.url() === API) {
              const value = parser.parse(JSON.parse(bytes.toString('utf8')));
              assert.ok(!value.analysis || value.analysis.public_eligible);
              assert.ok(value.candidates.every((item) => item.instrument_id.startsWith('STOCK:')));
              assert.equal(record.headers['access-control-allow-origin'], new URL(PAGES).origin);
              assert.ok(record.headers['cache-control'].split(',').some((part) => part.trim() === 'no-store'));
              assert.ok(!record.headers['set-cookie'] && !record.headers['access-control-allow-credentials']);
              Object.assign(record, { contract: value.contract, checked_at: value.checked_at, state: value.status, candidate_count: value.candidates.length });
            } else {
              const url = new URL(response.url());
              const name = url.pathname === '/laicai/' ? 'index.html' : url.pathname.slice('/laicai/'.length);
              assert.equal(record.sha256, publication.files[name]);
            }
          } catch (error) { proof.errors.push({ width, kind: 'response', url: response.url(), message: error.message }); }
        })();
        bodies.push(work);
      });
      const execute = async () => {
        await page.goto(PAGES);
        await expect(page.locator('html')).toHaveAttribute('data-theme', 'dark');
        await page.getByRole('navigation', { name: '主要导航' }).waitFor();
        await expect(page.locator('.opp-card').first()).toBeVisible();
        row.system_dark = true;
        await page.evaluate(() => scrollTo({ top: 0, left: 0, behavior: 'instant' }));
        assert.equal(await page.evaluate(() => scrollY), 0);
        assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth));
        const darkImage = `dark-home-${width}.png`;
        await page.screenshot({ path: resolve(options.output, darkImage), fullPage: true });
        proof.screenshots.push(darkImage);
        const before = apiRequests;
        const documentBefore = await page.evaluate(() => performance.timeOrigin);
        await page.getByRole('button', { name: '切换到浅色模式', exact: true }).click();
        await expect(page.locator('html')).toHaveAttribute('data-theme', 'light');
        await page.evaluate(() => new Promise((done) => requestAnimationFrame(() => requestAnimationFrame(done))));
        assert.equal(apiRequests, before);
        assert.equal(await page.evaluate(() => performance.timeOrigin), documentBefore);
        assert.equal(await page.evaluate(() => localStorage.getItem('laicai.appearance.theme.v1')), 'light');
        Object.assign(row, { click_light: true, theme_no_api_reread: true, api_requests_before_theme: before, api_requests_after_theme: apiRequests });
        await page.reload();
        await expect(page.locator('html')).toHaveAttribute('data-theme', 'light');
        await expect(page.locator('.opp-card').first()).toBeVisible();
        assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth));
        row.reload_light = true;
        row.document_after_reload = await page.evaluate(() => performance.timeOrigin);
        assert.notEqual(row.document_after_reload, documentBefore);
        await page.evaluate(() => scrollTo({ top: 0, left: 0, behavior: 'instant' }));
        assert.equal(await page.evaluate(() => scrollY), 0);
        const lightImage = `light-reload-${width}.png`;
        await page.screenshot({ path: resolve(options.output, lightImage), fullPage: true });
        proof.screenshots.push(lightImage);
      };
      let timer;
      try {
        await Promise.race([execute(), new Promise((_, reject) => { timer = setTimeout(() => reject(Error('WIDTH_DEADLINE_30_SECONDS')), 30_000); })]);
        proof.widths.push(row);
      } finally { clearTimeout(timer); await context.close(); }
    }
    await Promise.all(bodies);
    assert.deepEqual(proof.errors, []);
    for (const width of [1440, 390]) assert.ok(proof.responses.filter((row) => row.width === width && row.url === API && row.status === 200 && row.body_collected).length >= 2);
    for (const record of proof.responses) if (record.body_collected) assert.equal(sha(await readFile(resolve(options.output, record.file))), record.sha256);
    proof.status = 'verified';
  } catch (error) { proof.errors.push({ kind: 'runner', name: error.name, message: error.message }); process.exitCode = 1; }
  finally {
    if (browser) {
      try { await browser.close(); proof.browser_close_completed = true; proof.browser_connected_after_close = browser.isConnected(); }
      catch (error) { proof.errors.push({ kind: 'browser_close', message: error.message }); }
    }
    await Promise.allSettled(bodies);
    if (!proof.browser_close_completed || proof.browser_connected_after_close !== false || proof.errors.length) proof.status = 'unknown';
    await writeFile(resolve(options.output, 'proof.json'), JSON.stringify(proof, null, 2));
    console.log(JSON.stringify({ status: proof.status, widths: proof.widths.length, responses: proof.responses.length, browser_closed: proof.browser_close_completed, output: options.output }));
    if (proof.status !== 'verified') process.exitCode = 1;
  }
}

if (process.argv[1] && resolve(process.argv[1]) === fileURLToPath(import.meta.url)) {
  const options = argumentsFrom(process.argv.slice(2));
  if (options) await run(options);
  else console.log('node scripts/verify_public_theme_live_browser.mjs --publication <absolute publication.json> --output <absolute fresh artifacts directory>');
}
