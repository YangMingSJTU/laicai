import fs from 'node:fs/promises';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { expect, test, type APIRequestContext, type Locator, type Page } from '@playwright/test';
import { decimalText, money, stamp } from '../src/execution/account-format';
import {
  parseAccount,
  parseAccounts,
  parseLedgerExport,
  type AccountDetail,
} from '../src/execution/accounts-api';
import { parseBenchmark, type BenchmarkPair } from '../src/execution/benchmark-api';
import {
  parseComparisonReport,
  parseComparisonReports,
  type ComparisonReport,
} from '../src/execution/comparison-api';
import { returnText } from '../src/execution/comparison-format';
import { captureComparisonViewport } from './comparison-screenshots';

// Stored TEST facts only. No routes/mocks, seeding, provider changes or process startup.
const root = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '../..');
const origin = 'http://127.0.0.1:8034';
const databaseName = 'laicai_test_registered_bridge_accepted20261011';
const enabled =
  process.env.LAICAI_REGISTERED_BRIDGE_ACCEPTANCE === '1' &&
  process.env.LAICAI_E2E_DATABASE_ISOLATED === '1';
const algorithms = { 'dual-ma': '双均线趋势', 'price-momentum': '价格动量' } as const;
type Item = {
  key: string;
  algorithm_id: keyof typeof algorithms;
  currency: 'CNY' | 'USD';
  instrument_id: string;
  release_id: string;
  release_version: number;
  strategy_account_id: string;
  benchmark_account_id: string;
  pair_id: string;
  strategy_order_id: string;
  registered_observation_id: string;
  window_id: string;
  current_report_id: string;
  ledger_id: string;
  cash: string;
  equity: string;
  revision: number;
  state_hash: string;
  binding_hash: string;
};
type Manifest = {
  contract: 'registered-account-bridge-fixture/v1';
  database: string;
  data_mode: 'fixture';
  historical_fixture_clock: true;
  historical_initial_valuations: true;
  system_clock_confirmation_and_reports: true;
  worker_started: false;
  api_origin: string;
  items: Item[];
};
let manifest: Manifest;
const accounts = new Map<string, AccountDetail>();
const benchmarks = new Map<string, BenchmarkPair>();
const reports = new Map<string, ComparisonReport>();
const endpoint = (item: Item) => `/api/v1/simulations/accounts/${item.strategy_account_id}`;
const registeredColumns = {
  registered_observation_id: 'id',
  registered_run_id: 'run_id',
  registered_attempt: 'attempt',
  registered_instance_revision: 'instance_revision',
  registered_input_hash: 'input_hash',
  registered_result_hash: 'result_hash',
  registered_contract_hash: 'contract_hash',
  registered_generated_at: 'generated_at',
  registered_recorded_at: 'recorded_at',
  registered_valid_until: 'valid_until',
} as const;
const normalized = (value: string | null) =>
  value?.includes('.') ? value.replace(/0+$/, '').replace(/\.$/, '') : value;

function isolation() {
  const url = new URL(process.env.LAICAI_DATABASE_URL ?? '');
  if (
    !['postgresql:', 'postgresql+psycopg:'].includes(url.protocol) ||
    url.hostname !== '127.0.0.1' ||
    url.port !== '15432' ||
    url.pathname !== `/${databaseName}` ||
    url.search !== ''
  )
    throw new Error('Exact isolated registered-bridge database required; this suite never seeds');
}
async function json(request: APIRequestContext, url: string) {
  const response = await request.get(url);
  expect(response.ok(), url.split('?')[0]).toBe(true);
  expect(response.headers()['cache-control']).toBe('no-store');
  return response.json();
}
async function readAccount(request: APIRequestContext, item: Item) {
  return parseAccount(
    await json(request, `${endpoint(item)}?scope=fixture`),
    'fixture',
    item.strategy_account_id,
  );
}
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
  const pending = page.waitForEvent('download');
  await group.getByRole('button', { name: `导出 ${format.toUpperCase()}`, exact: true }).click();
  const result = await pending;
  expect(await result.failure()).toBeNull();
  expect(result.suggestedFilename()).toMatch(new RegExp(`\\.${format}$`));
  return fs.readFile((await result.path())!);
}
function noFullProof(text: string) {
  // Full frozen publication and source inputs are not a distributable statement.
  for (const privateField of [
    'publication',
    'input_refs',
    'release_config',
    'provider_payload',
    'attempt_token',
    'queue_job_id',
  ])
    expect(text).not.toContain(privateField);
}
async function verifyDownloads(page: Page, item: Item) {
  const account = accounts.get(item.key)!;
  const context = account.source_context[0];
  const frozen = context.registered_observation!;
  const ledger = page.getByRole('group', { name: '导出账本', exact: true });
  const jsonBytes = await download(page, ledger, 'json');
  noFullProof(jsonBytes.toString('utf8'));
  const body = JSON.parse(jsonBytes.toString('utf8'));
  parseLedgerExport(body, account, 'fixture');
  expect(body.ledger_id).toBe(item.ledger_id);
  expect(body.account.currency).toBe(item.currency);
  expect(body.balances.cash).toBe(item.cash);
  expect(body.facts).toHaveLength(item.revision);
  const decision = body.source_refs.filter((ref: { kind: string }) => ref.kind === 'decision');
  expect(decision).toHaveLength(1);
  expect(decision[0].observation_id).toBe(context.observation_id);
  expect(decision[0].received_at).toBeNull();
  for (const [column, key] of Object.entries(registeredColumns))
    expect(decision[0][column]).toBe(frozen[key as keyof typeof frozen]);
  const csvBytes = await download(page, ledger, 'csv');
  expect([...csvBytes.subarray(0, 3)]).toEqual([0xef, 0xbb, 0xbf]);
  const csvText = csvBytes.subarray(3).toString('utf8');
  noFullProof(csvText);
  const rows = csvRows(csvText);
  for (const row of rows) {
    expect(row.account_id).toBe(item.strategy_account_id);
    expect(row.account_currency).toBe(item.currency);
    expect(row.account_release_id).toBe(item.release_id);
    expect(row.ledger_id).toBe(item.ledger_id);
  }
  const source = rows.filter((row) => row.record_type === 'source_ref' && row.kind === 'decision');
  expect(source).toHaveLength(1);
  expect(source[0].observation_id).toBe(context.observation_id);
  for (const [column, key] of Object.entries(registeredColumns))
    expect(source[0][column]).toBe(String(frozen[key as keyof typeof frozen]));
  expect(rows.find((row) => row.record_type === 'account')?.cash).toBe(item.cash);
  const panel = page.getByRole('region', { name: '收益与基准', exact: true });
  const report = reports.get(item.key)!;
  const comparisonBytes = await download(page, panel, 'json');
  noFullProof(comparisonBytes.toString('utf8'));
  expect(JSON.parse(comparisonBytes.toString('utf8'))).toMatchObject({
    contract: 'account-comparison-export/v1',
    pair_id: item.pair_id,
    report_id: item.current_report_id,
    currency: item.currency,
    summary: report.summary,
    points: report.points,
  });
  const comparisonCsv = await download(page, panel, 'csv');
  expect([...comparisonCsv.subarray(0, 3)]).toEqual([0xef, 0xbb, 0xbf]);
  const comparisonRows = csvRows(comparisonCsv.subarray(3).toString('utf8'));
  expect(comparisonRows).toHaveLength(3);
  for (const row of comparisonRows) {
    expect(row.pair_id).toBe(item.pair_id);
    expect(row.report_id).toBe(item.current_report_id);
    expect(row.currency).toBe(item.currency);
  }
}

test.describe('精确注册观察到账户闭环真实只读验收（TEST合成数据）', () => {
  test.skip(!enabled, 'Requires both explicit registered-bridge TEST isolation flags');
  test.beforeAll(async ({ request }) => {
    isolation();
    manifest = JSON.parse(
      await fs.readFile(
        path.join(root, 'artifacts/registered-account-bridge-manifest-20261011.json'),
        'utf8',
      ),
    ) as Manifest;
    expect(manifest).toMatchObject({
      contract: 'registered-account-bridge-fixture/v1',
      database: databaseName,
      data_mode: 'fixture',
      historical_fixture_clock: true,
      historical_initial_valuations: true,
      system_clock_confirmation_and_reports: true,
      worker_started: false,
      api_origin: origin,
    });
    expect(manifest.items.map((item) => item.key).sort()).toEqual([
      'CNY-dual-ma',
      'CNY-price-momentum',
      'USD-dual-ma',
      'USD-price-momentum',
    ]);
    expect(
      new Set(
        manifest.items.flatMap((item) => [item.strategy_account_id, item.benchmark_account_id]),
      ).size,
    ).toBe(8);
    expect(new Set(manifest.items.map((item) => item.registered_observation_id)).size).toBe(4);
    expect(new Set(manifest.items.map((item) => item.pair_id)).size).toBe(4);
    const listing = parseAccounts(
      await json(request, '/api/v1/simulations/accounts?scope=fixture&limit=50'),
      'fixture',
    );
    expect(listing.items.map((item) => item.id).sort()).toEqual(
      manifest.items.map((item) => item.strategy_account_id).sort(),
    );
    expect(listing.has_more).toBe(false);
    for (const item of manifest.items) {
      expect(item.key).toBe(`${item.currency}-${item.algorithm_id}`);
      expect(item.instrument_id).toMatch(/^TEST:/);
      const account = await readAccount(request, item);
      expect(account).toMatchObject({
        currency: item.currency,
        instrument_id: item.instrument_id,
        cash: item.cash,
        revision: item.revision,
        state_hash: item.state_hash,
        binding_hash: item.binding_hash,
        strategy_release: {
          id: item.release_id,
          version: item.release_version,
          algorithm_id: item.algorithm_id,
        },
      });
      expect(account.orders).toHaveLength(1);
      expect(account.orders[0]).toMatchObject({ id: item.strategy_order_id, status: 'filled' });
      expect(account.source_context).toHaveLength(1);
      expect(account.source_context[0]).toMatchObject({
        order_id: item.strategy_order_id,
        registered_observation: { id: item.registered_observation_id },
      });
      expect(account.source_context[0].registered_observation).not.toBeNull();
      expect(account.source_context[0].registered_observation!.instance_revision).toBeGreaterThan(
        0,
      );
      accounts.set(item.key, account);
      const benchmark = parseBenchmark(
        await json(request, `${endpoint(item)}/benchmark?scope=fixture`),
        account,
        'fixture',
      );
      expect(benchmark.status).toBe('linked');
      if (benchmark.status !== 'linked') throw new Error('Independent benchmark required');
      expect(benchmark.pair.id).toBe(item.pair_id);
      expect(benchmark.pair.account.id).toBe(item.benchmark_account_id);
      benchmarks.set(item.key, benchmark.pair);
      const history = parseComparisonReports(
        await json(request, `${endpoint(item)}/comparison-reports?scope=fixture&limit=20`),
        account,
        'fixture',
        item.pair_id,
      );
      expect(history.current_report_id).toBe(item.current_report_id);
      const report = parseComparisonReport(
        await json(
          request,
          `${endpoint(item)}/comparison-reports/${item.current_report_id}?scope=fixture`,
        ),
        account,
        'fixture',
        item.pair_id,
        item.current_report_id,
      );
      expect(report.currency).toBe(item.currency);
      expect(report.status).toBe('complete');
      expect(report.points).toHaveLength(3);
      expect(report.points.map((point) => point.kind)).toEqual([
        'inception',
        'valuation',
        'valuation',
      ]);
      expect(
        report.points.every(
          (point) =>
            point.comparable &&
            point.strategy.status === 'complete' &&
            point.benchmark.status === 'complete',
        ),
      ).toBe(true);
      expect(report.summary.point_count).toBe(3);
      expect(report.summary.comparable_points).toBe(3);
      expect(normalized(report.summary.strategy.start_equity)).toBe(
        item.currency === 'CNY' ? '100000' : '20000',
      );
      expect(normalized(report.summary.strategy.end_equity)).toBe(item.equity);
      expect(normalized(report.summary.benchmark.end_equity)).toBe(
        item.currency === 'CNY' ? '119920' : '21782.6',
      );
      expect(normalized(report.summary.strategy.period_return)).toBe(
        (
          {
            'CNY-dual-ma': '0.1743',
            'CNY-price-momentum': '0.0747',
            'USD-dual-ma': '0.074275',
            'USD-price-momentum': '0.02971',
          } as Record<string, string>
        )[item.key],
      );
      reports.set(item.key, report);
    }
  });

  for (const viewport of [
    { width: 1440, height: 900 },
    { width: 1024, height: 768 },
    { width: 390, height: 844 },
  ]) {
    test(`four frozen sources and original downloads ${viewport.width}`, async ({
      page,
      request,
    }) => {
      await page.setViewportSize(viewport);
      const apiRequests: { method: string; origin: string }[] = [];
      const pageErrors: string[] = [];
      page.on('pageerror', (error) => pageErrors.push(error.message));
      page.on('request', (request) => {
        const url = new URL(request.url());
        if (url.pathname.startsWith('/api/'))
          apiRequests.push({ method: request.method(), origin: url.origin });
      });
      await page.goto('/?page=simulation&simulation_scope=fixture');
      await expect(page.getByText('TEST 隔离验收账户 · 合成数据', { exact: true })).toBeVisible();
      const picker = page.getByRole('combobox', { name: '查看账户', exact: true });
      await expect(picker.locator('option')).toHaveCount(4);
      for (const item of manifest.items) {
        await picker.selectOption(item.strategy_account_id);
        const account = accounts.get(item.key)!;
        const frozen = account.source_context[0].registered_observation!;
        await expect(page.locator('.sa-summary h2')).toHaveText(account.name);
        await expect(page.locator('.sa-frozen-release')).toHaveText(
          `冻结策略：${algorithms[item.algorithm_id]} · 发布 v${item.release_version}`,
        );
        await expect(page.locator('.sa-metrics dt').first()).toContainText(item.currency);
        await expect(page.locator('.sa-metrics dd').first()).toHaveText(money(item.cash));
        const panel = page.getByRole('region', { name: '收益与基准', exact: true });
        const report = reports.get(item.key)!;
        await expect(panel.locator('.ac-report')).toHaveAttribute(
          'data-report-id',
          item.current_report_id,
        );
        await expect(panel.locator('.ac-returns dd')).toHaveText([
          returnText(report.summary.strategy.period_return),
          returnText(report.summary.benchmark.period_return),
          returnText(report.summary.excess_return, ' pp'),
        ]);
        await expect(panel.getByRole('img', { name: /^固定报告净值对比/ })).toBeVisible();
        await expect(panel.locator('canvas')).toBeVisible();
        const points = panel.locator('details').filter({
          has: page.locator('summary').filter({ hasText: '逐点数据与估值依据' }),
        });
        await points.locator('summary').first().click();
        await expect(points.locator('.ac-points > article')).toHaveCount(3);
        for (let index = 0; index < 3; index += 1) {
          const point = report.points[index];
          const article = points.locator('.ac-points > article').nth(index);
          await expect(article).toContainText(`策略 NAV ${decimalText(point.strategy.nav, 4)}`);
          await expect(article).toContainText(`基准 NAV ${decimalText(point.benchmark.nav, 4)}`);
        }
        await points.locator('summary').first().click();
        const benchmark = page.getByRole('region', { name: '独立基准账户', exact: true });
        await expect(benchmark).toContainText(`与策略分别核算 · ${item.currency}`);
        await expect(benchmark.locator('.ba-metrics dd').first()).toHaveText(
          money(benchmarks.get(item.key)!.account.cash),
        );
        const sources = page
          .locator('details')
          .filter({ has: page.getByText('展开输入快照与策略决策依据', { exact: true }) });
        await sources.locator('summary').click();
        await expect(
          sources.getByText(item.registered_observation_id, { exact: true }),
        ).toBeVisible();
        await expect(sources.getByText(frozen.result_hash, { exact: true })).toBeVisible();
        await expect(sources.getByText(frozen.input_hash, { exact: true })).toBeVisible();
        await expect(sources.getByText('冻结消费证据指纹', { exact: true })).toBeVisible();
        await expect(
          sources.getByText('研究实例修订号（非账户修订号）', { exact: true }).locator('..'),
        ).toContainText(String(frozen.instance_revision));
        await expect(
          sources.getByText('观察生成 / 登记时间', { exact: true }).locator('..'),
        ).toContainText(stamp(frozen.generated_at));
        await expect(
          sources.getByText('观察生成 / 登记时间', { exact: true }).locator('..'),
        ).toContainText(stamp(frozen.recorded_at));
        await expect(sources.getByText(/不代表当前最新观察/)).toBeVisible();
        await expect(sources.getByText(/不是订单截止或执行日期/)).toBeVisible();
        expect(page.url()).toContain('page=simulation');
        await verifyDownloads(page, item);
        await sources.locator('summary').click();
        const current = await readAccount(request, item);
        expect({ ...current, checked_at: null }).toEqual({ ...account, checked_at: null });
        expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(
          true,
        );
      }
      // Last account is USD momentum; screenshot attribution remains explicit.
      await captureComparisonViewport(
        page,
        page.locator('.sa-summary'),
        path.join(root, `docs/assets/registered-bridge-core-${viewport.width}.png`),
      );
      const sourceDetails = page
        .locator('details')
        .filter({ has: page.getByText('展开输入快照与策略决策依据', { exact: true }) });
      await sourceDetails.locator('summary').click();
      await captureComparisonViewport(
        page,
        sourceDetails.getByText('本订单冻结的注册观察', { exact: true }).locator('..'),
        path.join(root, `docs/assets/registered-bridge-source-${viewport.width}.png`),
      );
      expect(pageErrors).toEqual([]);
      expect(apiRequests.length).toBeGreaterThan(0);
      expect(
        apiRequests.every((request) => request.method === 'GET' && request.origin === origin),
      ).toBe(true);
    });
  }
});
