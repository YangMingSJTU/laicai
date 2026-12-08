/** Real anonymous Pages classification checks. No fixture, source call, model call or business write. */
import assert from 'node:assert/strict';
import { createHash } from 'node:crypto';
import { lstat, mkdir, readFile, writeFile } from 'node:fs/promises';
import { dirname, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';
import { chromium, expect } from '../frontend/node_modules/@playwright/test/index.mjs';
import ts from '../frontend/node_modules/typescript/lib/typescript.js';
import { argumentsFrom } from './verify_public_theme_live_browser.mjs';
import { assertPublication, productionOpportunitiesParser } from './verify_opportunities_live_browser.mjs';
import { productionPublicParser, strictPublicJson } from './public_monitor_contract.mjs';

export { argumentsFrom };
const ROOT = resolve(dirname(fileURLToPath(import.meta.url)), '..');
const PAGES = 'https://yangmingsjtu.github.io/laicai/';
const API_ORIGIN = 'https://legion2022.tail01ae2e.ts.net';
const OPPORTUNITIES = `${API_ORIGIN}/api/v1/opportunities`;
const MONITOR = `${API_ORIGIN}/api/v1/monitor`;
const sha = (value) => createHash('sha256').update(value).digest('hex');
const CONCEPT_NOTE = '概念按东方财富板块口径收录，不含指数、交易资格及估值等分类；不代表主营业务认定或完整概念清单。';
const SNAPSHOT_NOTE = '分类为资料快照，未随五分钟行情刷新。';

function shanghaiReceipt(value) {
  // Independent from the UI Intl formatter; these modern source receipts use UTC+08.
  return new Date(Date.parse(value) + 8 * 60 * 60 * 1000).toISOString().slice(0, 19).replace('T', ' ') + '（上海时间）';
}

async function classificationCatalog() {
  const sourcePath = resolve(ROOT, 'frontend/src/stock-tags/catalog.ts');
  const snapshotPath = resolve(ROOT, 'frontend/src/stock-tags/snapshot.json');
  const sources = {};
  for (const [name, file] of [['catalog', sourcePath], ['snapshot', snapshotPath]]) {
    const before = await lstat(file);
    assert.ok(before.isFile() && !before.isSymbolicLink() && before.nlink === 1 && before.size <= 1024 * 1024);
    const raw = await readFile(file);
    const after = await lstat(file);
    assert.equal(before.ino, after.ino);
    assert.equal(before.mtimeMs, after.mtimeMs);
    assert.equal(raw.length, before.size);
    sources[name] = { file, raw, sha256: sha(raw) };
  }
  const snapshot = strictPublicJson(sources.snapshot.raw);
  const source = sources.catalog.raw.toString('utf8');
  const tree = ts.createSourceFile(sourcePath, source, ts.ScriptTarget.ES2022, true);
  const imports = tree.statements.filter(ts.isImportDeclaration);
  assert.equal(imports.length, 1);
  assert.equal(imports[0].moduleSpecifier.text, './snapshot.json');
  assert.equal(imports[0].importClause?.name?.text, 'snapshot');
  const text = source.slice(0, imports[0].getStart(tree)) + `const snapshot = ${JSON.stringify(snapshot)};` + source.slice(imports[0].end);
  const compiled = ts.transpileModule(text, { compilerOptions: { module: ts.ModuleKind.ESNext, target: ts.ScriptTarget.ES2022 }, reportDiagnostics: true });
  assert.ok(!(compiled.diagnostics ?? []).some((item) => item.category === ts.DiagnosticCategory.Error));
  const module = await import(`data:text/javascript;base64,${Buffer.from(compiled.outputText).toString('base64')}`);
  assert.equal(typeof module.parseStockClassifications, 'function');
  const rows = module.parseStockClassifications(snapshot);
  assert.ok(rows.length > 0, 'Snapshot contains no admitted classification records');
  return { sources, rows, byId: new Map(rows.map((row) => [row.instrumentId, row])) };
}

async function assertField(region, label, value, receipt = false) {
  const field = region.locator('dt').filter({ hasText: new RegExp(`^${label}$`) }).locator('..').locator('dd');
  if (value === null) {
    await expect(field).toHaveText('来源未提供');
    await expect(field.locator('time')).toHaveCount(0);
  } else {
    await expect(field.locator('time')).toHaveAttribute('datetime', value);
    await expect(field.locator('time')).toHaveText(receipt ? shanghaiReceipt(value) : value);
  }
}

async function assertSource(region, source) {
  await expect(region.locator('.stock-tags-source > span').first()).toHaveText(`来源：${source.sourceLabel || '未提供'}`);
  if (source.sourceUrl) {
    await expect(region.locator('.stock-tags-source a')).toHaveCount(1);
    await expect(region.locator('.stock-tags-source a')).toHaveAttribute('href', new URL(source.sourceUrl).href);
    await expect(region.locator('.stock-tags-source a')).toHaveAttribute('target', '_blank');
    const box = await region.locator('.stock-tags-source a').boundingBox();
    assert.ok(box && Number.isFinite(box.height) && box.height >= 44, 'Source link below44px');
  } else await expect(region.locator('.stock-tags-source a')).toHaveCount(0);
}

async function checkTags(host, item, catalog) {
  if (!item.instrument_id.startsWith('STOCK:')) {
    await expect(host.locator('.stock-tags')).toHaveCount(0);
    return { instrument_id: item.instrument_id, non_stock_no_tags: true };
  }
  const expected = catalog.byId.get(item.instrument_id);
  assert.ok(expected && expected.name === item.name, 'Actual stock has no exact id/name classification in the bound snapshot');
  const tags = host.locator(`.stock-tags[data-stock-tags-instrument="${item.instrument_id}"]`);
  await expect(tags).toHaveCount(1);
  if (expected.industry) await expect(tags.locator('.stock-tags-preview [data-tag-kind="industry"]')).toHaveText(expected.industry.name);
  else await expect(tags.locator('.stock-tags-preview')).toContainText('行业待补充');
  const concepts = expected.concepts.status === 'available' ? expected.concepts.items : [];
  assert.deepEqual(await tags.locator('.stock-tags-preview [data-tag-kind="concept"]').allTextContents(), concepts.slice(0, 2).map((row) => row.name));
  if (expected.concepts.status === 'unavailable') await expect(tags.locator('.stock-tags-preview')).toContainText('概念待核实');
  if (expected.concepts.status === 'not_reported') await expect(tags.locator('.stock-tags-preview')).toContainText('概念未报告');
  const details = tags.locator('details');
  const summary = details.locator(':scope > summary');
  const box = await summary.boundingBox();
  assert.ok(box && Number.isFinite(box.height) && box.height >= 44, 'Classification summary below44px');
  if (concepts.length > 2) await expect(summary).toContainText(`另 ${concepts.length - 2} 项概念`);
  await summary.click();
  await expect(details).toHaveAttribute('open', '');
  const industry = tags.getByRole('region', { name: '行业分类依据' });
  if (expected.industry) {
    const field = industry.locator('dt').filter({ hasText: /^行业$/ }).locator('..').locator('dd');
    await expect(field).toHaveText(expected.industry.name);
    await expect(industry.locator('dt').filter({ hasText: /^分类标准$/ }).locator('..').locator('dd')).toHaveText(expected.industry.standard || '来源未提供');
    await assertField(industry, '来源日期', expected.industry.updatedOn);
    await assertField(industry, '抓取时间', expected.industry.receivedAt, true);
    await assertSource(industry, expected.industry);
  }
  const conceptRegion = tags.getByRole('region', { name: '概念分类依据' });
  await expect(conceptRegion.getByRole('heading', { name: '已收录主题概念' })).toBeVisible();
  await expect(conceptRegion.getByText(CONCEPT_NOTE, { exact: true })).toBeVisible();
  assert.deepEqual(await tags.locator('.stock-tags-all-concepts li').allTextContents(), concepts.map((row) => row.name));
  await assertField(conceptRegion, '来源日期', expected.concepts.updatedOn);
  await assertField(conceptRegion, '抓取时间', expected.concepts.receivedAt, true);
  await assertSource(conceptRegion, expected.concepts);
  await expect(tags.getByText(SNAPSHOT_NOTE, { exact: true })).toBeVisible();
  await summary.click();
  await expect(details).not.toHaveAttribute('open');
  return { instrument_id: item.instrument_id, name: item.name, industry: expected.industry?.name ?? null, preview: concepts.slice(0, 2), all_concept_count: concepts.length, original_source_dates_and_receipts_verified: true, summary_height: box.height };
}

export async function run(options) {
  await mkdir(dirname(options.output), { recursive: true });
  await mkdir(options.output, { recursive: false });
  const runner = await readFile(fileURLToPath(import.meta.url));
  const proof = {
    contract: 'stock-tags-live-browser/v1', status: 'unknown', runner_sha256: sha(runner),
    scope: 'three_width_real_pages_static_classification_not_a_new_source_collection',
    widths: [], requests: [], responses: [], screenshots: [], errors: [],
    browser_close_completed: false, browser_connected_after_close: null,
    network_guard: 'Only unchanged continue/abort allowlist routes; never fulfill, redirect or inject data.',
    limits: ['Normal browser transport; actual response peers are recorded, not forced public-IP/DNS evidence.', 'Static checks cover actually received HTML/JS/CSS, not unfetched config or .nojekyll files.', 'Classification source facts are the bound saved snapshot; this browser does not recollect or independently verify provider truth.', 'Local favorite/theme writes occur only in fresh isolated browser contexts; no business write/model invocation.', 'Expired real candidates are acceptable historical cards, but empty actual candidates/instruments leave this UI chain unknown.'],
  };
  await writeFile(resolve(options.output, 'runner.original.mjs'), runner);
  let browser;
  let catalog;
  const bodies = [];
  let sequence = 0;
  try {
    const publicationRaw = await readFile(options.publication);
    const publication = assertPublication(strictPublicJson(publicationRaw));
    proof.commit = publication.commit;
    proof.publication_sha256 = sha(publicationRaw);
    await writeFile(resolve(options.output, 'publication.original.json'), publicationRaw);
    catalog = await classificationCatalog();
    for (const [name, source] of Object.entries(catalog.sources)) await writeFile(resolve(options.output, `${name}.original.${name === 'snapshot' ? 'json' : 'ts'}`), source.raw);
    proof.snapshot_sha256 = catalog.sources.snapshot.sha256;
    proof.catalog_sha256 = catalog.sources.catalog.sha256;
    proof.catalog_record_count = catalog.rows.length;
    const oppParser = await productionOpportunitiesParser();
    const monitorParser = await productionPublicParser();
    proof.opportunities_parser_sha256 = oppParser.sha256;
    proof.monitor_parser_sha256 = monitorParser.parser_sha256;
    browser = await chromium.launch({ headless: true });
    for (const width of [1440, 390, 320]) {
      const context = await browser.newContext({ viewport: { width, height: 960 }, colorScheme: 'light', reducedMotion: 'reduce' });
      const page = await context.newPage();
      page.setDefaultTimeout(5000);
      page.setDefaultNavigationTimeout(10_000);
      const current = { opportunities: null, monitor: null };
      let businessReads = 0;
      const row = { width, deadline_seconds: 30, candidates: [], watch: [], instruments: [], geometry: [], theme_switches: [] };
      function permitted(request) {
        const url = new URL(request.url());
        const name = url.pathname === '/laicai/' ? 'index.html' : url.pathname.slice('/laicai/'.length);
        if (['authorization', 'proxy-authorization', 'cookie'].some((key) => Object.hasOwn(request.headers(), key))) return false;
        return request.method() === 'GET' && !url.search && !url.hash && (request.url() === OPPORTUNITIES || request.url() === MONITOR || (url.origin === new URL(PAGES).origin && url.pathname.startsWith('/laicai/') && Object.hasOwn(publication.files, name)));
      }
      await context.route('**/*', async (route) => {
        const request = route.request();
        if (permitted(request)) await route.continue();
        else { proof.errors.push({ width, kind: 'blocked_request', url: request.url(), method: request.method() }); await route.abort('blockedbyclient'); }
      });
      page.on('pageerror', (error) => proof.errors.push({ width, kind: 'pageerror', message: error.message }));
      page.on('request', (request) => {
        const headers = request.headers();
        if (!permitted(request) || ['authorization', 'proxy-authorization', 'cookie'].some((name) => Object.hasOwn(headers, name))) proof.errors.push({ width, kind: 'request_boundary', url: request.url(), method: request.method() });
        proof.requests.push({ width, url: request.url(), method: request.method() });
        if ([OPPORTUNITIES, MONITOR].includes(request.url())) businessReads++;
      });
      page.on('response', (response) => {
        const record = { width, url: response.url(), status: response.status(), headers: response.headers(), body_collected: false };
        proof.responses.push(record);
        const work = (async () => {
          try {
            record.actual_peer = await response.serverAddr();
            if (!response.ok()) { record.body_not_collected_reason = 'Non-success body not collected; saved status/headers are not received bytes.'; return; }
            const raw = await response.body();
            assert.ok(raw.length <= 2 * 1024 * 1024);
            const file = `body-${String(++sequence).padStart(4, '0')}.bin`;
            await writeFile(resolve(options.output, file), raw);
            Object.assign(record, { file, bytes: raw.length, sha256: sha(raw), body_collected: true });
            if ([OPPORTUNITIES, MONITOR].includes(response.url())) {
              assert.equal(record.headers['access-control-allow-origin'], new URL(PAGES).origin);
              assert.ok(record.headers['cache-control'].split(',').some((part) => part.trim().toLowerCase() === 'no-store'));
              assert.ok(!record.headers['set-cookie'] && !record.headers['access-control-allow-credentials']);
              const value = response.url() === OPPORTUNITIES ? oppParser.parse(strictPublicJson(raw)) : monitorParser.parse(strictPublicJson(raw));
              if (response.url() === OPPORTUNITIES) {
                assert.ok(value.analysis?.public_eligible, 'Actual opportunity result is empty or not publicly eligible');
                assert.ok(value.candidates.length > 0 && value.candidates.every((item) => item.instrument_id.startsWith('STOCK:')));
                current.opportunities = { value, record };
              } else {
                assert.ok(value.instruments.length > 0, 'Actual monitor contains no instruments');
                assert.ok(value.instruments.every((item) => /^(?:STOCK|ETF):/.test(item.instrument_id)));
                current.monitor = { value, record };
              }
              Object.assign(record, { contract: value.contract, checked_at: value.checked_at });
            } else {
              const url = new URL(response.url());
              const name = url.pathname === '/laicai/' ? 'index.html' : url.pathname.slice('/laicai/'.length);
              assert.equal(record.sha256, publication.files[name]);
            }
          } catch (error) { proof.errors.push({ width, kind: 'response_admission', url: response.url(), message: error.message }); }
        })();
        bodies.push(work);
      });
      async function geometry(stage) {
        const value = await page.evaluate(() => ({ width: innerWidth, scroll_width: document.documentElement.scrollWidth }));
        assert.ok(value.scroll_width <= value.width, `${stage}: horizontal overflow`);
        row.geometry.push({ stage, ...value });
      }
      async function screenshot(stage) {
        await page.evaluate(() => scrollTo({ top: 0, left: 0, behavior: 'instant' }));
        assert.equal(await page.evaluate(() => scrollY), 0);
        await geometry(stage);
        const file = `${stage}-${width}.png`;
        await page.screenshot({ path: resolve(options.output, file), fullPage: true });
        proof.screenshots.push(file);
      }
      async function theme(expected) {
        const before = businessReads;
        const documentBefore = await page.evaluate(() => performance.timeOrigin);
        await page.getByRole('button', { name: expected === 'dark' ? '切换到深色模式' : '切换到浅色模式', exact: true }).click();
        await expect(page.locator('html')).toHaveAttribute('data-theme', expected);
        await page.evaluate(() => new Promise((done) => requestAnimationFrame(() => requestAnimationFrame(done))));
        assert.equal(businessReads, before, 'Theme switch caused a business reread');
        assert.equal(await page.evaluate(() => performance.timeOrigin), documentBefore, 'Theme switch navigated');
        row.theme_switches.push({ expected, before, after: businessReads, document_time_origin: documentBefore });
      }
      const execute = async () => {
        await page.goto(PAGES);
        await expect(page.locator('html')).toHaveAttribute('data-theme', 'light');
        await expect.poll(() => current.opportunities?.value.candidates.length ?? 0).toBeGreaterThan(0);
        const opportunities = current.opportunities.value;
        row.opportunities_body = { file: current.opportunities.record.file, sha256: current.opportunities.record.sha256 };
        await expect(page.locator('.opp-card')).toHaveCount(opportunities.candidates.length);
        for (const item of opportunities.candidates) {
          const card = page.locator(`.opp-card[data-instrument="${item.instrument_id}"]`);
          await expect(card.getByRole('heading', { name: item.name, exact: true })).toBeVisible();
          row.candidates.push(await checkTags(card, item, catalog));
        }
        await screenshot('home-light');
        await theme('dark');
        await screenshot('home-dark');
        if (width === 390) {
          const longest = [...opportunities.candidates].sort((left, right) => (catalog.byId.get(right.instrument_id)?.industry?.name.length ?? 0) - (catalog.byId.get(left.instrument_id)?.industry?.name.length ?? 0))[0];
          const details = page.locator(`.opp-card[data-instrument="${longest.instrument_id}"] .stock-tags-details`);
          await details.locator(':scope > summary').click();
          await expect(details).toHaveAttribute('open', '');
          row.long_details_instrument = longest.instrument_id;
          await geometry('long-details-dark');
          const file = 'long-classification-details-390.png';
          await details.screenshot({ path: resolve(options.output, file) });
          proof.screenshots.push(file);
          await details.locator(':scope > summary').click();
        }
        const first = opportunities.candidates[0];
        const firstCard = page.locator(`.opp-card[data-instrument="${first.instrument_id}"]`);
        await firstCard.getByRole('button', { name: '加入观察', exact: true }).click();
        await firstCard.getByRole('button', { name: '已加入观察', exact: true }).waitFor();
        await page.getByRole('navigation', { name: '主要导航' }).getByRole('button', { name: /我的观察/ }).click();
        const watchCard = page.locator(`.opp-card[data-instrument="${first.instrument_id}"]`);
        await expect(watchCard).toHaveCount(1);
        row.watch.push(await checkTags(watchCard, first, catalog));
        await screenshot('watch-dark');
        await page.getByRole('navigation', { name: '主要导航' }).getByRole('button', { name: '五分钟盯盘', exact: true }).click();
        await expect.poll(() => current.monitor?.value.instruments.length ?? 0).toBeGreaterThan(0);
        const monitor = current.monitor.value;
        row.monitor_body = { file: current.monitor.record.file, sha256: current.monitor.record.sha256 };
        await expect(page.locator('.public-instrument-card')).toHaveCount(monitor.instruments.length);
        for (const item of monitor.instruments) row.instruments.push(await checkTags(page.locator(`.public-instrument-card[data-instrument-id="${item.instrument_id}"]`), item, catalog));
        await screenshot('monitor-dark');
      };
      let timer;
      try {
        await Promise.race([execute(), new Promise((_, reject) => { timer = setTimeout(() => reject(Error('WIDTH_DEADLINE_30_SECONDS')), 30_000); })]);
        proof.widths.push(row);
      } finally { clearTimeout(timer); await context.close(); }
    }
    await Promise.all(bodies);
    assert.deepEqual(proof.errors, []);
    for (const width of [1440, 390, 320]) {
      const staticResponses = proof.responses.filter((row) => row.width === width && row.body_collected && new URL(row.url).origin === new URL(PAGES).origin);
      assert.ok(staticResponses.some((row) => row.url === PAGES));
      assert.ok(staticResponses.some((row) => new URL(row.url).pathname.endsWith('.js')));
      assert.ok(staticResponses.some((row) => new URL(row.url).pathname.endsWith('.css')));
    }
    for (const record of proof.responses) if (record.body_collected) assert.equal(sha(await readFile(resolve(options.output, record.file))), record.sha256);
    for (const source of Object.values(catalog.sources)) assert.equal(sha(await readFile(source.file)), source.sha256, 'Classification source changed during run');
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
  else console.log('node scripts/verify_stock_tags_live_browser.mjs --publication <absolute publication.json> --output <absolute fresh artifacts directory>');
}
