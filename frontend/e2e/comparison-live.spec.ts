import { readFile } from 'node:fs/promises';
import { expect, test, type APIRequestContext, type Locator, type Page } from '@playwright/test';
import { parseAccount, parseAccounts, type AccountDetail } from '../src/execution/accounts-api';
import { parseBenchmark } from '../src/execution/benchmark-api';
import {
  parseComparisonReport,
  parseComparisonReports,
  type ComparisonRange,
  type ComparisonReport,
} from '../src/execution/comparison-api';
import { returnText } from '../src/execution/comparison-format';
import { captureComparisonPage, captureComparisonViewport } from './comparison-screenshots';

// Only GETs against an explicitly prepared synthetic database. No seeding, route mocks,
// subprocesses, current-data approval, financial calculations, or normal service startup.
const enabled =
  process.env.LAICAI_COMPARISON_LIVE_E2E === '1' &&
  process.env.LAICAI_E2E_DATABASE_ISOLATED === '1';
const databaseName = 'laicai_test_comparison_ui20260922';
const origin = 'http://127.0.0.1:8022';
const modes = ['complete', 'missing'] as const;
type Mode = (typeof modes)[number];
type FixtureItem = {
  mode: Mode;
  strategy_account_id: string;
  strategy_account_name: string;
  benchmark_account_id: string;
  pair_id: string;
  instrument_id: string;
  current_report_id: string;
  payload: unknown;
};
type Manifest = {
  contract: 'comparison-ui-fixture/v1';
  database: string;
  marker: string;
  data_mode: 'fixture';
  system_clock: true;
  api_origin: string;
  prepared_at_utc: string;
  items: FixtureItem[];
};
let manifest: Manifest;
const accounts = {} as Record<Mode, AccountDetail>;
const reports = {} as Record<Mode, ComparisonReport>;
const baselines = {} as Record<Mode, unknown>;
const fixture = (mode: Mode) => manifest.items.find((item) => item.mode === mode)!;
const accountPath = (mode: Mode) =>
  `/api/v1/simulations/accounts/${fixture(mode).strategy_account_id}`;

function isolation() {
  let database: URL;
  try {
    database = new URL(process.env.LAICAI_DATABASE_URL ?? '');
  } catch {
    throw new Error('Explicit isolated comparison database configuration required');
  }
  if (
    !['postgresql:', 'postgresql+psycopg:'].includes(database.protocol) ||
    !['127.0.0.1', 'localhost'].includes(database.hostname) ||
    database.port !== '15434' ||
    database.pathname !== `/${databaseName}`
  )
    throw new Error('Exact local comparison UI acceptance database required');
  if (!process.env.LAICAI_COMPARISON_E2E_MANIFEST)
    throw new Error('Explicit comparison acceptance manifest required; this suite never seeds');
}

async function json(request: APIRequestContext, path: string) {
  const response = await request.get(path);
  expect(response.ok(), `Read-only endpoint ${path.split('?')[0]}`).toBe(true);
  expect(response.headers()['cache-control']).toBe('no-store');
  return response.json();
}

async function readAccount(request: APIRequestContext, mode: Mode) {
  return parseAccount(
    await json(request, `${accountPath(mode)}?scope=fixture`),
    'fixture',
    fixture(mode).strategy_account_id,
  );
}

async function readReport(request: APIRequestContext, mode: Mode, range?: ComparisonRange) {
  const params = new URLSearchParams({ scope: 'fixture', ...range });
  const raw = await json(
    request,
    `${accountPath(mode)}/comparison-reports/${fixture(mode).current_report_id}?${params}`,
  );
  return parseComparisonReport(
    raw,
    accounts[mode],
    'fixture',
    fixture(mode).pair_id,
    fixture(mode).current_report_id,
    range,
    range ? reports[mode] : undefined,
  );
}

async function readState(request: APIRequestContext, mode: Mode) {
  const account = await readAccount(request, mode);
  const benchmark = parseBenchmark(
    await json(request, `${accountPath(mode)}/benchmark?scope=fixture`),
    account,
    'fixture',
  );
  expect(benchmark.status).toBe('linked');
  if (benchmark.status !== 'linked') throw new Error('Prepared independent benchmark required');
  expect(benchmark.pair.id).toBe(fixture(mode).pair_id);
  expect(benchmark.pair.account.id).toBe(fixture(mode).benchmark_account_id);
  const history = parseComparisonReports(
    await json(request, `${accountPath(mode)}/comparison-reports?scope=fixture&limit=20`),
    account,
    'fixture',
    fixture(mode).pair_id,
  );
  expect(history.current_report_id).toBe(fixture(mode).current_report_id);
  return {
    // checked_at is the read clock, not a persisted financial fact.
    account: { ...account, checked_at: null },
    benchmark: { ...benchmark, checked_at: null },
    history,
    report: await readReport(request, mode),
  };
}

async function openAccount(page: Page, mode: Mode) {
  expect((await page.goto('/?page=simulation&simulation_scope=fixture'))?.ok()).toBe(true);
  await expect(page.getByText('TEST 隔离验收账户 · 合成数据', { exact: true })).toBeVisible();
  const picker = page.getByRole('combobox', { name: '查看账户', exact: true });
  await picker.selectOption(fixture(mode).strategy_account_id);
  const panel = page.getByRole('region', { name: '收益与基准', exact: true });
  await expect(panel.locator('.ac-report')).toHaveAttribute(
    'data-report-id',
    reports[mode].report_id,
  );
  await expect(panel.locator('canvas')).toHaveCount(1);
  return panel;
}

async function expectView(panel: Locator, report: ComparisonReport) {
  await expect(panel.locator('.ac-report')).toHaveAttribute('data-report-id', report.report_id);
  await expect(panel.locator('.ac-report')).toHaveAttribute('data-range-start', report.start_at);
  await expect(panel.locator('.ac-report')).toHaveAttribute('data-range-end', report.end_at);
  await expect(panel.locator('.ac-returns dd')).toHaveText([
    returnText(report.summary.strategy.period_return),
    returnText(report.summary.benchmark.period_return),
    returnText(report.summary.excess_return, ' pp'),
  ]);
  await expect(panel.getByRole('img')).toHaveAttribute('aria-label', new RegExp(report.report_id));
}

async function selectRange(panel: Locator, range: ComparisonRange) {
  const details = panel.locator('.ac-custom-range');
  if (!(await details.evaluate((element) => (element as HTMLDetailsElement).open)))
    await details.locator('summary').click();
  await panel.getByRole('combobox', { name: '收益区间起点' }).selectOption(range.start_at);
  await panel.getByRole('combobox', { name: '收益区间终点' }).selectOption(range.end_at);
  await panel.getByRole('button', { name: '应用区间', exact: true }).click();
  await expect(panel.locator('.ac-report')).toHaveAttribute('data-range-start', range.start_at);
  await expect(panel.locator('.ac-report')).toHaveAttribute('data-range-end', range.end_at);
}

// Lexical CSV decoding only: compare original strings, never recalculate financial values.
function csvRows(text: string): string[][] {
  const rows: string[][] = [];
  let row: string[] = [];
  let field = '';
  let quoted = false;
  for (let index = 0; index < text.length; index += 1) {
    const char = text[index];
    if (char === '"') {
      if (quoted && text[index + 1] === '"') {
        field += '"';
        index += 1;
      } else quoted = !quoted;
    } else if (char === ',' && !quoted) {
      row.push(field);
      field = '';
    } else if (char === '\n' && !quoted) {
      row.push(field.replace(/\r$/, ''));
      rows.push(row);
      row = [];
      field = '';
    } else field += char;
  }
  expect(quoted).toBe(false);
  if (field || row.length) rows.push([...row, field]);
  return rows;
}

function flatten(value: Record<string, unknown>, prefix = ''): Record<string, string> {
  return Object.fromEntries(
    Object.entries(value).flatMap(([key, item]) => {
      const name = `${prefix}${key}`;
      if (item !== null && typeof item === 'object' && !Array.isArray(item))
        return Object.entries(flatten(item as Record<string, unknown>, `${name}_`));
      return [[name, item === null ? '' : Array.isArray(item) ? item.join(' | ') : String(item)]];
    }),
  );
}

async function downloadPair(page: Page, panel: Locator, mode: Mode, report: ComparisonReport) {
  let document: Record<string, unknown> | undefined;
  for (const format of ['json', 'csv'] as const) {
    const responseEvent = page.waitForResponse(
      (response) =>
        response.request().method() === 'GET' &&
        new URL(response.url()).pathname ===
          `${accountPath(mode)}/comparison-reports/${report.report_id}/export` &&
        new URL(response.url()).searchParams.get('format') === format,
    );
    const downloadEvent = page.waitForEvent('download');
    await panel.getByRole('button', { name: `导出 ${format.toUpperCase()}`, exact: true }).click();
    const [response, download] = await Promise.all([responseEvent, downloadEvent]);
    expect(response.ok()).toBe(true);
    expect(await download.failure()).toBeNull();
    expect(download.suggestedFilename()).toContain(report.report_id.slice(0, 12));
    const headers = response.headers();
    for (const [name, value] of Object.entries({
      'report-id': report.report_id,
      'pair-id': report.pair_id,
      'range-start': report.start_at,
      'range-end': report.end_at,
      'known-at': report.known_at,
      'published-at': report.published_at,
    }))
      expect(headers[`x-laicai-${name}`]).toBe(value);
    expect(headers['cache-control']).toBe('no-store');
    expect(headers['x-content-type-options']).toBe('nosniff');
    const bytes = await readFile((await download.path())!);
    await test.info().attach(`${mode}-${report.points.length}points.${format}`, {
      body: bytes,
      contentType: format === 'json' ? 'application/json' : 'text/csv',
    });
    if (format === 'json') {
      document = JSON.parse(bytes.toString('utf8')) as Record<string, unknown>;
      expect(document.contract).toBe('account-comparison-export/v1');
      expect(document.source_contract).toBe('account-comparison/v1');
      expect(document.export_kind).toBe('fixed-report-derivative');
      expect(Array.isArray(document.notes)).toBe(true);
      const payload: Record<string, unknown> = { ...document, contract: document.source_contract };
      delete payload.source_contract;
      delete payload.export_kind;
      delete payload.notes;
      const range = { start_at: report.start_at, end_at: report.end_at };
      expect(
        parseComparisonReport(
          payload,
          accounts[mode],
          'fixture',
          fixture(mode).pair_id,
          report.report_id,
          range,
          reports[mode],
        ),
      ).toEqual(report);
    } else {
      expect(headers['content-type']).toContain('text/csv');
      expect([...bytes.subarray(0, 3)]).toEqual([0xef, 0xbb, 0xbf]);
      const [columns, ...rows] = csvRows(bytes.subarray(3).toString('utf8'));
      expect(new Set(columns).size).toBe(columns.length);
      expect(rows).toHaveLength(report.points.length);
      const fixed = flatten(
        Object.fromEntries(Object.entries(document!).filter(([key]) => key !== 'points')),
      );
      for (const [index, values] of rows.entries()) {
        expect(values).toHaveLength(columns.length);
        expect(Object.fromEntries(columns.map((column, cell) => [column, values[cell]]))).toEqual({
          ...fixed,
          ...flatten(report.points[index] as unknown as Record<string, unknown>, 'point_'),
        });
      }
    }
  }
}

test.describe('统一收益固定报告真实只读验收（TEST合成数据）', () => {
  test.describe.configure({ mode: 'serial' });
  // Keep every relative request on the dedicated read-only endpoint even if
  // someone collects this spec under a different Playwright configuration.
  test.use({ baseURL: origin });
  test.skip(!enabled, '需要显式比较验收与测试数据库隔离双旗标');
  test.beforeAll(async ({ request }, testInfo) => {
    isolation();
    manifest = JSON.parse(
      await readFile(process.env.LAICAI_COMPARISON_E2E_MANIFEST!, 'utf8'),
    ) as Manifest;
    expect(manifest.contract).toBe('comparison-ui-fixture/v1');
    expect(manifest.database).toBe(databaseName);
    expect(manifest.api_origin).toBe(origin);
    expect(manifest.data_mode).toBe('fixture');
    expect(manifest.system_clock).toBe(true);
    expect(manifest.marker).toMatch(/^synthetic:/);
    expect(manifest.items.map((item) => item.mode).sort()).toEqual([...modes].sort());
    expect(new Set(manifest.items.map((item) => item.strategy_account_id)).size).toBe(2);
    expect((await request.get('/api/v1/ready')).ok()).toBe(true);
    const list = parseAccounts(
      await json(
        request,
        '/api/v1/simulations/accounts?scope=fixture&include_archived=true&limit=50',
      ),
      'fixture',
    );
    for (const mode of modes) {
      const item = fixture(mode);
      expect(item.instrument_id).toMatch(/^TEST:/);
      expect(item.pair_id).toMatch(/^[a-f0-9]{64}$/);
      expect(item.current_report_id).toMatch(/^[a-f0-9]{64}$/);
      expect(list.items.some((account) => account.id === item.strategy_account_id)).toBe(true);
      expect(list.items.some((account) => account.id === item.benchmark_account_id)).toBe(false);
      accounts[mode] = await readAccount(request, mode);
      expect(accounts[mode].instrument_id).toBe(item.instrument_id);
      expect(accounts[mode].name).toBe(item.strategy_account_name);
      reports[mode] = await readReport(request, mode);
      expect(reports[mode]).toEqual(
        parseComparisonReport(
          item.payload,
          accounts[mode],
          'fixture',
          item.pair_id,
          item.current_report_id,
        ),
      );
      expect(reports[mode].points).toHaveLength(4);
      expect(reports[mode].status).toBe(mode === 'complete' ? 'complete' : 'incomplete');
      expect(reports[mode].points.map((point) => point.comparable)).toEqual(
        mode === 'complete' ? [true, true, true, true] : [true, true, false, true],
      );
      expect(reports[mode].summary.strategy.period_return).not.toBeNull();
      expect(reports[mode].summary.benchmark.period_return).not.toBeNull();
      baselines[mode] = await readState(request, mode);
    }
    await testInfo.attach('prepared-manifest-and-read-baseline.json', {
      body: JSON.stringify({ manifest, baselines }, null, 2),
      contentType: 'application/json',
    });
  });
  test.beforeEach(async ({ page }) => {
    const calls: { method: string; path: string }[] = [];
    const errors: string[] = [];
    page.on('request', (request) => {
      const url = new URL(request.url());
      if (url.pathname.startsWith('/api/'))
        calls.push({ method: request.method(), path: url.pathname });
    });
    page.on('pageerror', (error) => errors.push(error.message));
    page.on('console', (message) => {
      if (message.type() === 'error') errors.push(message.text());
    });
    await test.info().attach('synthetic-read-only-scope.txt', {
      body: 'Explicit TEST data, pre-generated by independent workers. Browser only reads fixed reports; no live securities coverage is claimed.',
      contentType: 'text/plain',
    });
    // Assertions run after browser interactions without changing network behavior.
    test.info().annotations.push({ type: 'isolation', description: databaseName });
    (page as Page & { evidence?: { calls: typeof calls; errors: string[] } }).evidence = {
      calls,
      errors,
    };
  });
  test.afterEach(async ({ page }, testInfo) => {
    const evidence = (
      page as Page & { evidence?: { calls: { method: string; path: string }[]; errors: string[] } }
    ).evidence;
    if (!evidence) return;
    await testInfo.attach('browser-read-evidence.json', {
      body: JSON.stringify(evidence, null, 2),
      contentType: 'application/json',
    });
    expect(evidence.calls.length).toBeGreaterThan(0);
    expect(evidence.calls.every((call) => call.method === 'GET')).toBe(true);
    expect(evidence.errors).toEqual([]);
  });
  test.afterAll(async ({ request }, testInfo) => {
    if (!manifest || !baselines.complete || !baselines.missing) return;
    const after = {} as Record<Mode, unknown>;
    for (const mode of modes) after[mode] = await readState(request, mode);
    await testInfo.attach('read-only-after.json', {
      body: JSON.stringify(after, null, 2),
      contentType: 'application/json',
    });
    expect(after).toEqual(baselines);
  });

  for (const viewport of [
    { width: 1440, height: 900 },
    { width: 1024, height: 768 },
    { width: 390, height: 844 },
  ]) {
    test(`完整与中间缺日，响应式真实截图 ${viewport.width}`, async ({ page }, testInfo) => {
      await page.setViewportSize(viewport);
      for (const mode of modes) {
        const panel = await openAccount(page, mode);
        const report = reports[mode];
        await expectView(panel, report);
        await expect(panel.getByRole('img')).toHaveAttribute(
          'aria-label',
          new RegExp(`缺失或不可比 ${mode === 'complete' ? 0 : 1} 个时点`),
        );
        if (mode === 'missing')
          await expect(
            panel.getByText('区间证据不完整 · 1 个时点不可比', { exact: true }),
          ).toBeVisible();
        expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(
          true,
        );
        await captureComparisonPage(
          page,
          testInfo.outputPath(`comparison-${mode}-${viewport.width}-page.png`),
        );
        await captureComparisonViewport(
          page,
          panel.locator('.ac-selection'),
          testInfo.outputPath(`comparison-${mode}-${viewport.width}.png`),
        );
        await captureComparisonViewport(
          page,
          panel.locator('.ac-chart-heading'),
          testInfo.outputPath(`comparison-${mode}-${viewport.width}-chart.png`),
        );
        await panel.getByText('费用与现金分红', { exact: false }).click();
        await expect(panel.getByRole('table')).toBeVisible();
        await panel.getByText('逐点数据与估值依据', { exact: false }).click();
        await expect(panel.locator('.ac-points > article')).toHaveCount(4);
        await expect(panel.getByText('开户原点', { exact: true })).toBeVisible();
        if (mode === 'missing') {
          const gap = panel.locator('.ac-points > article').nth(2);
          await expect(gap).toContainText('策略 NAV —');
          await expect(gap).toContainText('基准 NAV —');
        }
        await panel.getByText('报告版本与计算口径', { exact: false }).click();
        await expect(panel.getByText(report.pair_id, { exact: true })).toBeVisible();
        expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(
          true,
        );
        await captureComparisonViewport(
          page,
          panel.locator('.ac-detail-stack > details').first(),
          testInfo.outputPath(`comparison-${mode}-${viewport.width}-expanded.png`),
        );
        await captureComparisonPage(
          page,
          testInfo.outputPath(`comparison-${mode}-${viewport.width}-expanded-page.png`),
        );
      }
    });
  }

  test('精确区间、单点与真实 CSV/JSON 衍生下载一致', async ({ page, request }) => {
    const mode = 'complete';
    const panel = await openAccount(page, mode);
    await downloadPair(page, panel, mode, reports[mode]);
    const range = { start_at: reports[mode].points[1].as_of, end_at: reports[mode].end_at };
    await selectRange(panel, range);
    const ranged = await readReport(request, mode, range);
    expect(ranged.points).toEqual(reports[mode].points.slice(1));
    await expectView(panel, ranged);
    await downloadPair(page, panel, mode, ranged);
    const one = { start_at: range.start_at, end_at: range.start_at };
    await selectRange(panel, one);
    const single = await readReport(request, mode, one);
    expect(single.points).toEqual([reports[mode].points[1]]);
    await expectView(panel, single);
    await expect(panel.locator('canvas')).toHaveCount(1);
    await downloadPair(page, panel, mode, single);
    await panel.getByRole('button', { name: '全部', exact: true }).click();
    await expectView(panel, reports[mode]);
  });

  test('缺日保留空值，端点缺失不回退，历史与刷新不写入', async ({ page, request }) => {
    const mode = 'missing';
    const panel = await openAccount(page, mode);
    await downloadPair(page, panel, mode, reports[mode]);
    const range = { start_at: reports[mode].start_at, end_at: reports[mode].points[2].as_of };
    await selectRange(panel, range);
    const gapEnd = await readReport(request, mode, range);
    expect(gapEnd.summary.strategy.period_return).toBeNull();
    expect(gapEnd.summary.benchmark.period_return).toBeNull();
    await expectView(panel, gapEnd);
    await expect(panel.locator('.ac-returns dd')).toHaveText(['—', '—', '—']);
    await downloadPair(page, panel, mode, gapEnd);
    await panel.locator('.ac-history > summary').click();
    await panel
      .locator('.ac-history-list button')
      .filter({ hasText: reports[mode].report_id.slice(0, 12) })
      .click();
    await expect(panel.getByText('历史固定报告 · 非当前结果', { exact: true })).toBeVisible();
    await expectView(panel, reports[mode]);
    await panel.getByRole('button', { name: '返回当前结果', exact: true }).click();
    await panel.getByRole('button', { name: '刷新收益报告', exact: true }).click();
    await expectView(panel, reports[mode]);
    await page.reload();
    await page
      .getByRole('combobox', { name: '查看账户', exact: true })
      .selectOption(fixture(mode).strategy_account_id);
    await expectView(panel, reports[mode]);
  });

  test('账户快速切换与真实 scope 不串用历史报告', async ({ page }) => {
    const panel = await openAccount(page, 'complete');
    const documentOrigin = await page.evaluate(() => performance.timeOrigin);
    const picker = page.getByRole('combobox', { name: '查看账户', exact: true });
    await picker.selectOption(fixture('missing').strategy_account_id);
    await expectView(panel, reports.missing);
    await picker.selectOption(fixture('complete').strategy_account_id);
    await picker.selectOption(fixture('missing').strategy_account_id);
    await picker.selectOption(fixture('complete').strategy_account_id);
    await expectView(panel, reports.complete);
    await expect(panel.locator(`[data-report-id="${reports.missing.report_id}"]`)).toHaveCount(0);
    // Preserve this document and its QueryClient: a navigation reload would hide
    // scope-key cache leaks by discarding the entire previous cache first.
    await page.evaluate(() => {
      window.history.pushState(null, '', '/?page=simulation');
      window.dispatchEvent(new PopStateEvent('popstate'));
    });
    await expect(page).toHaveURL('http://127.0.0.1:8022/?page=simulation');
    await expect(page.getByText('真实前瞻模拟尚未开放', { exact: true })).toBeVisible();
    await expect(page.locator('.ac-report')).toHaveCount(0);
    await expect(page.getByText('TEST 隔离验收账户 · 合成数据', { exact: true })).toHaveCount(0);
    await page.goBack();
    await expect(page).toHaveURL('http://127.0.0.1:8022/?page=simulation&simulation_scope=fixture');
    await expect(page.getByText('TEST 隔离验收账户 · 合成数据', { exact: true })).toBeVisible();
    await picker.selectOption(fixture('missing').strategy_account_id);
    await expectView(panel, reports.missing);
    expect(await page.evaluate(() => performance.timeOrigin)).toBe(documentOrigin);
  });
});
