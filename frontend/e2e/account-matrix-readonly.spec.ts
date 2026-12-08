import fs from 'node:fs/promises';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { expect, test, type APIRequestContext, type Locator, type Page } from '@playwright/test';
import { money } from '../src/execution/account-format';
import { parseAccount, parseAccounts, type AccountDetail } from '../src/execution/accounts-api';
import { parseBenchmark, type BenchmarkPair } from '../src/execution/benchmark-api';
import {
  parseComparisonReport,
  parseComparisonReports,
  type ComparisonReport,
} from '../src/execution/comparison-api';
import { returnText } from '../src/execution/comparison-format';
import { captureComparisonViewport } from './comparison-screenshots';

// Actual stored TEST facts only: no route fulfillment, seeding, price injection,
// financial recalculation, provider registration or process startup in this suite.
const root = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '../..');
const origin = 'http://127.0.0.1:8033';
const databaseName = 'laicai_test_account_matrix20261011';
const enabled =
  process.env.LAICAI_ACCOUNT_MATRIX_LIVE_E2E === '1' &&
  process.env.LAICAI_E2E_DATABASE_ISOLATED === '1';
const algorithms = { 'dual-ma': '双均线趋势', 'price-momentum': '价格动量' } as const;
type Item = {
  key: string;
  strategy_account_id: string;
  benchmark_account_id: string;
  pair_id: string;
  release_id: string;
  release_version: number;
  algorithm_id: keyof typeof algorithms;
  currency: 'CNY' | 'USD';
  instrument_id: string;
  current_report_id: string;
  ledger_id: string;
  cash: string;
  equity: string;
  state_hash: string;
  binding_hash: string;
};
type Manifest = {
  contract: 'account-matrix-fixture/v1';
  database: string;
  data_mode: 'fixture';
  api_origin: string;
  historical_fixture_clock: true;
  system_clock: true;
  account_count: number;
  visible_account_count: number;
  items: Item[];
};
let manifest: Manifest;
const accounts = new Map<string, AccountDetail>();
const benchmarks = new Map<string, BenchmarkPair>();
const reports = new Map<string, ComparisonReport>();
const accountPath = (item: Item) => `/api/v1/simulations/accounts/${item.strategy_account_id}`;

function isolation() {
  const database = new URL(process.env.LAICAI_DATABASE_URL ?? '');
  if (
    !['postgresql:', 'postgresql+psycopg:'].includes(database.protocol) ||
    database.hostname !== '127.0.0.1' ||
    database.port !== '15432' ||
    database.pathname !== `/${databaseName}` ||
    database.search !== ''
  )
    throw new Error('Exact isolated account-matrix database required; this suite never seeds');
}

async function json(request: APIRequestContext, endpoint: string) {
  const response = await request.get(endpoint);
  expect(response.ok(), endpoint.split('?')[0]).toBe(true);
  expect(response.headers()['cache-control']).toBe('no-store');
  return response.json();
}

async function readAccount(request: APIRequestContext, item: Item) {
  return parseAccount(
    await json(request, `${accountPath(item)}?scope=fixture`),
    'fixture',
    item.strategy_account_id,
  );
}

// Lexical decoding only; preserve exact decimal strings, not binary floats.
function csvRows(text: string): Record<string, string>[] {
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
      rows.push([...row, field.replace(/\r$/, '')]);
      row = [];
      field = '';
    } else field += char;
  }
  expect(quoted).toBe(false);
  if (field || row.length) rows.push([...row, field]);
  const [columns, ...values] = rows;
  expect(new Set(columns).size).toBe(columns.length);
  return values.map((cells) => {
    expect(cells).toHaveLength(columns.length);
    return Object.fromEntries(columns.map((column, index) => [column, cells[index]]));
  });
}

async function download(page: Page, group: Locator, format: 'json' | 'csv') {
  const event = page.waitForEvent('download');
  await group.getByRole('button', { name: `导出 ${format.toUpperCase()}`, exact: true }).click();
  const result = await event;
  expect(await result.failure()).toBeNull();
  expect(result.suggestedFilename()).toMatch(new RegExp(`\\.${format}$`));
  return fs.readFile((await result.path())!);
}

async function verifyDownloads(page: Page, item: Item) {
  const account = accounts.get(item.key)!;
  const report = reports.get(item.key)!;
  const ledger = page.getByRole('group', { name: '导出账本', exact: true });
  const comparison = page.getByRole('region', { name: '收益与基准', exact: true });
  const ledgerJson = JSON.parse((await download(page, ledger, 'json')).toString('utf8'));
  expect(ledgerJson.contract).toBe('account-ledger-export/v1');
  expect(ledgerJson.ledger_id).toBe(item.ledger_id);
  expect(ledgerJson.account).toMatchObject({
    id: item.strategy_account_id,
    release_id: item.release_id,
    currency: item.currency,
    data_mode: 'fixture',
    revision: account.revision,
    state_hash: item.state_hash,
    binding_hash: item.binding_hash,
  });
  expect(ledgerJson.balances.cash).toBe(item.cash);
  expect(ledgerJson.facts).toHaveLength(account.revision!);
  expect(ledgerJson).not.toHaveProperty('strategy_release');
  const ledgerCsv = await download(page, ledger, 'csv');
  expect([...ledgerCsv.subarray(0, 3)]).toEqual([0xef, 0xbb, 0xbf]);
  const ledgerRows = csvRows(ledgerCsv.subarray(3).toString('utf8'));
  expect(ledgerRows.length).toBeGreaterThan(0);
  for (const row of ledgerRows) {
    expect(row.account_id).toBe(item.strategy_account_id);
    expect(row.account_release_id).toBe(item.release_id);
    expect(row.account_currency).toBe(item.currency);
    expect(row.ledger_id).toBe(item.ledger_id);
  }
  expect(ledgerRows.find((row) => row.record_type === 'account')?.cash).toBe(item.cash);

  const comparisonJson = JSON.parse((await download(page, comparison, 'json')).toString('utf8'));
  expect(comparisonJson).toMatchObject({
    contract: 'account-comparison-export/v1',
    pair_id: item.pair_id,
    report_id: item.current_report_id,
    currency: item.currency,
    summary: report.summary,
    points: report.points,
  });
  const comparisonCsv = await download(page, comparison, 'csv');
  expect([...comparisonCsv.subarray(0, 3)]).toEqual([0xef, 0xbb, 0xbf]);
  const comparisonRows = csvRows(comparisonCsv.subarray(3).toString('utf8'));
  expect(comparisonRows).toHaveLength(report.points.length);
  for (const row of comparisonRows) {
    expect(row.pair_id).toBe(item.pair_id);
    expect(row.report_id).toBe(item.current_report_id);
    expect(row.currency).toBe(item.currency);
  }
}

test.describe('独立策略与币种真实只读验收（TEST合成数据）', () => {
  test.use({ baseURL: origin });
  test.skip(!enabled, 'Requires both explicit account-matrix TEST isolation flags');
  test.beforeAll(async ({ request }) => {
    isolation();
    manifest = JSON.parse(
      await fs.readFile(path.join(root, 'artifacts/account-matrix-manifest-20261011.json'), 'utf8'),
    ) as Manifest;
    expect(manifest).toMatchObject({
      contract: 'account-matrix-fixture/v1',
      database: databaseName,
      data_mode: 'fixture',
      api_origin: origin,
      historical_fixture_clock: true,
      system_clock: true,
      account_count: 8,
      visible_account_count: 4,
    });
    expect(manifest.items.map((item) => item.key).sort()).toEqual([
      'CNY-dual-ma',
      'CNY-price-momentum',
      'USD-dual-ma',
      'USD-price-momentum',
    ]);
    expect(manifest.items.map((item) => `${item.currency}-${item.algorithm_id}`).sort()).toEqual(
      manifest.items.map((item) => item.key).sort(),
    );
    for (const item of manifest.items)
      expect(item.key).toBe(`${item.currency}-${item.algorithm_id}`);
    expect(new Set(manifest.items.map((item) => item.instrument_id)).size).toBe(2);
    for (const currency of ['CNY', 'USD'])
      expect(
        new Set(
          manifest.items
            .filter((item) => item.currency === currency)
            .map((item) => item.instrument_id),
        ).size,
      ).toBe(1);
    expect(
      new Set(
        manifest.items.flatMap((item) => [item.strategy_account_id, item.benchmark_account_id]),
      ).size,
    ).toBe(8);
    expect(new Set(manifest.items.map((item) => item.pair_id)).size).toBe(4);
    expect((await request.get('/api/v1/ready')).ok()).toBe(true);
    const list = parseAccounts(
      await json(request, '/api/v1/simulations/accounts?scope=fixture&limit=50'),
      'fixture',
    );
    expect(list.items.map((item) => item.id).sort()).toEqual(
      manifest.items.map((item) => item.strategy_account_id).sort(),
    );
    expect(list.has_more).toBe(false);
    for (const item of manifest.items) {
      expect(item.instrument_id).toMatch(/^TEST:/);
      const account = await readAccount(request, item);
      expect(account).toMatchObject({
        currency: item.currency,
        instrument_id: item.instrument_id,
        cash: item.cash,
        release_id: item.release_id,
        state_hash: item.state_hash,
        binding_hash: item.binding_hash,
        strategy_release: {
          id: item.release_id,
          version: item.release_version,
          algorithm_id: item.algorithm_id,
        },
      });
      accounts.set(item.key, account);
      const benchmark = parseBenchmark(
        await json(request, `${accountPath(item)}/benchmark?scope=fixture`),
        account,
        'fixture',
      );
      expect(benchmark.status).toBe('linked');
      if (benchmark.status !== 'linked') throw new Error('Independent benchmark required');
      expect(benchmark.pair.id).toBe(item.pair_id);
      expect(benchmark.pair.account.id).toBe(item.benchmark_account_id);
      benchmarks.set(item.key, benchmark.pair);
      const history = parseComparisonReports(
        await json(request, `${accountPath(item)}/comparison-reports?scope=fixture&limit=20`),
        account,
        'fixture',
        item.pair_id,
      );
      expect(history.current_report_id).toBe(item.current_report_id);
      const report = parseComparisonReport(
        await json(
          request,
          `${accountPath(item)}/comparison-reports/${item.current_report_id}?scope=fixture`,
        ),
        account,
        'fixture',
        item.pair_id,
        item.current_report_id,
      );
      expect(report.currency).toBe(item.currency);
      expect(report.status).toBe('complete');
      expect(report.summary.strategy.end_equity).toBe(item.equity);
      reports.set(item.key, report);
    }
  });

  for (const viewport of [
    { width: 1440, height: 900 },
    { width: 1024, height: 768 },
    { width: 390, height: 844 },
  ]) {
    test(`same-page four-account switching and original exports ${viewport.width}`, async ({
      page,
      request,
    }) => {
      await page.setViewportSize(viewport);
      const requests: { method: string; origin: string }[] = [];
      const errors: string[] = [];
      page.on('pageerror', (error) => errors.push(error.message));
      page.on('request', (request) => {
        const url = new URL(request.url());
        if (url.pathname.startsWith('/api/'))
          requests.push({ method: request.method(), origin: url.origin });
      });
      await page.goto('/?page=simulation&simulation_scope=fixture');
      await expect(page.getByText('TEST 隔离验收账户 · 合成数据', { exact: true })).toBeVisible();
      const picker = page.getByRole('combobox', { name: '查看账户', exact: true });
      await expect(picker.locator('option')).toHaveCount(4);
      for (const item of manifest.items) {
        await picker.selectOption(item.strategy_account_id);
        await expect(page.locator('.sa-summary h2')).toHaveText(accounts.get(item.key)!.name);
        await expect(page.locator('.sa-frozen-release')).toHaveText(
          `冻结策略：${algorithms[item.algorithm_id]} · 发布 v${item.release_version}`,
        );
        await expect(page.locator('.sa-metrics dt').first()).toContainText(item.currency);
        await expect(page.locator('.sa-metrics dd').first()).toHaveText(money(item.cash));
        const panel = page.getByRole('region', { name: '收益与基准', exact: true });
        const report = reports.get(item.key)!;
        await expect(panel.locator('.ac-report')).toHaveAttribute(
          'data-report-id',
          report.report_id,
        );
        await expect(panel.locator('.ac-returns dd')).toHaveText([
          returnText(report.summary.strategy.period_return),
          returnText(report.summary.benchmark.period_return),
          returnText(report.summary.excess_return, ' pp'),
        ]);
        await expect(panel.locator('canvas')).toHaveCount(1);
        const benchmark = page.getByRole('region', { name: '独立基准账户', exact: true });
        await expect(benchmark.locator('.ba-linked')).toBeVisible();
        await expect(benchmark.locator('.ba-metrics dd').first()).toHaveText(
          money(benchmarks.get(item.key)!.account.cash),
        );
        await expect(benchmark).toContainText(`与策略分别核算 · ${item.currency}`);
        const independence = benchmark.locator('details').filter({
          has: page.getByText('展开基准独立性与版本标识', { exact: true }),
        });
        await independence.locator('summary').click();
        await expect(
          independence.getByText(item.benchmark_account_id, { exact: true }),
        ).toBeVisible();
        await expect(independence.getByText(item.pair_id, { exact: true })).toBeVisible();
        await independence.locator('summary').click();
        const releaseDetails = page.locator('details').filter({
          has: page.getByText('查看费用、执行约束与版本标识', { exact: true }),
        });
        await releaseDetails.locator('summary').click();
        await expect(
          releaseDetails.getByText(accounts.get(item.key)!.strategy_release.config_hash, {
            exact: true,
          }),
        ).toBeVisible();
        await expect(
          releaseDetails.getByText(accounts.get(item.key)!.strategy_release.code_hash, {
            exact: true,
          }),
        ).toBeVisible();
        await expect(releaseDetails.getByText('账户对象修订号', { exact: true })).toBeVisible();
        await expect(page.getByRole('link', { name: '查看策略', exact: true })).toHaveAttribute(
          'href',
          `?page=strategies&release=${item.release_id}`,
        );
        await releaseDetails.locator('summary').click();
        await verifyDownloads(page, item);
        await page.goto(
          `/?page=simulation&simulation_scope=fixture&account=${item.strategy_account_id}`,
        );
        await page.reload();
        await expect(picker).toHaveValue(item.strategy_account_id);
        await expect(page.locator('.sa-frozen-release')).toContainText(
          algorithms[item.algorithm_id],
        );
        await expect(panel.locator('.ac-report')).toHaveAttribute(
          'data-report-id',
          item.current_report_id,
        );
        // A fresh document reload also reloads the lazy chart chunk. Report
        // metadata alone must not count as a fully drawn acceptance screenshot.
        await expect(panel.getByRole('img', { name: /^固定报告净值对比/ })).toBeVisible();
        await expect(panel.locator('canvas')).toBeVisible();
        await expect(panel.getByText('正在绘制固定报告…', { exact: true })).toHaveCount(0);
        expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(
          true,
        );
        const current = await readAccount(request, item);
        expect({ ...current, checked_at: null }).toEqual({
          ...accounts.get(item.key)!,
          checked_at: null,
        });
      }
      await page.evaluate(() => scrollTo(0, 0));
      await page.screenshot({
        path: path.join(root, `docs/assets/account-matrix-${viewport.width}.png`),
      });
      await captureComparisonViewport(
        page,
        page.getByRole('region', { name: '收益与基准', exact: true }).locator('.ac-returns'),
        path.join(root, `docs/assets/account-matrix-comparison-${viewport.width}.png`),
      );
      expect(errors).toEqual([]);
      expect(requests.length).toBeGreaterThan(0);
      expect(requests.every((entry) => entry.method === 'GET' && entry.origin === origin)).toBe(
        true,
      );
    });
  }
});
