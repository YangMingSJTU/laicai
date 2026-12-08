import { createHash } from 'node:crypto';
import fs from 'node:fs/promises';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { expect, test, type APIRequestContext, type Locator, type Page } from '@playwright/test';
import { decimalText, money, quantity, stamp } from '../src/execution/account-format';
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
import { parseCorporateActions, type CorporateActionsReport } from '../src/execution/corporate-api';
import { parseDecisions, type DecisionHistory } from '../src/execution/decisions-api';
import { parseValuationReports, type ValuationReports } from '../src/execution/valuation-api';
import { captureComparisonViewport } from './comparison-screenshots';

// Stored current-version TEST engineering facts, not real-security performance.
// Only HTTP GETs and local artifact reads: no seed, mock, database or process access.
const root = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '../..');
const origin = 'http://127.0.0.1:8037';
const database = 'laicai_test_current_chain_accepted20261011';
const enabled =
  process.env.LAICAI_CURRENT_CHAIN_READONLY_E2E === '1' &&
  process.env.LAICAI_E2E_DATABASE_ISOLATED === '1';
const stageNames = ['formal', 'confirmed', 'record', 'accrue', 'pay', 'split', 'final'] as const;
type StageAmounts = {
  cash: string;
  quantity: string;
  cost: string;
  fees: string;
  receivables: string;
  payables: string;
  equity: string;
  nav: string;
};
type Stage = {
  stage: (typeof stageNames)[number];
  as_of: string;
  strategy_valuation_report_id: string;
  benchmark_valuation_report_id: string;
  strategy: StageAmounts;
  benchmark: StageAmounts;
};
type Item = {
  key: 'CNY-price-momentum';
  algorithm_id: 'price-momentum';
  currency: 'CNY';
  instrument_id: string;
  release_id: string;
  release_version: number;
  strategy_account_id: string;
  benchmark_account_id: string;
  pair_id: string;
  strategy_order_id: string;
  benchmark_order_id: string;
  registered_observation_id: string;
  window_id: string;
  current_report_id: string;
  ledger_id: string;
  cash: string;
  quantity: string;
  equity: string;
  fees: string;
  revision: number;
  state_hash: string;
  binding_hash: string;
  benchmark: {
    cash: string;
    quantity: string;
    equity: string;
    fees: string;
    revision: number;
    state_hash: string;
    binding_hash: string;
  };
  action_ids: { dividend: string; split: string };
  stages: Stage[];
  export_hashes: {
    strategy: { json: string; csv: string };
    comparison: { json: string; csv: string };
  };
};
type Manifest = {
  contract: 'current-account-chain-fixture/v1';
  database: string;
  data_mode: 'fixture';
  historical_fixture_clock: true;
  system_clock_final_reports: true;
  system_clock_confirmation: false;
  api_origin: string;
  worker_started: false;
  fingerprint: string;
  items: Item[];
};
let item: Item;
let account: AccountDetail;
let benchmark: BenchmarkPair;
let comparison: ComparisonReport;
let actions: CorporateActionsReport;
let valuations: ValuationReports;
let decisions: DecisionHistory;
const endpoint = () => `/api/v1/simulations/accounts/${item.strategy_account_id}`;
const normalized = (value: string | null) =>
  value?.includes('.') ? value.replace(/0+$/, '').replace(/\.$/, '') : value;
const sha256 = (bytes: Buffer) => createHash('sha256').update(bytes).digest('hex');

function isolation() {
  let url: URL;
  try {
    url = new URL(process.env.LAICAI_CURRENT_CHAIN_DATABASE_URL ?? '');
  } catch {
    throw new Error('Exact isolated current-chain database scope required');
  }
  if (
    !['postgresql:', 'postgresql+psycopg:'].includes(url.protocol) ||
    url.hostname !== '127.0.0.1' ||
    url.port !== '15432' ||
    url.username !== 'laicai' ||
    url.pathname !== `/${database}` ||
    url.search ||
    url.hash
  )
    throw new Error('Exact isolated current-chain database required; this suite never connects');
}
async function json(request: APIRequestContext, url: string) {
  const response = await request.get(url);
  expect(response.ok(), url.split('?')[0]).toBe(true);
  expect(response.headers()['cache-control']).toBe('no-store');
  return response.json();
}
async function readAccount(request: APIRequestContext) {
  return parseAccount(
    await json(request, `${endpoint()}?scope=fixture`),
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
    const character = text[index];
    if (character === '"') {
      if (quoted && text[index + 1] === '"') {
        field += '"';
        index += 1;
      } else quoted = !quoted;
    } else if (character === ',' && !quoted) {
      row.push(field);
      field = '';
    } else if (character === '\n' && !quoted) {
      rows.push([...row, field.replace(/\r$/, '')]);
      row = [];
      field = '';
    } else field += character;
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
async function download(page: Page, panel: Locator, format: 'json' | 'csv') {
  const pending = page.waitForEvent('download');
  await panel.getByRole('button', { name: `导出 ${format.toUpperCase()}`, exact: true }).click();
  const result = await pending;
  expect(await result.failure()).toBeNull();
  expect(result.suggestedFilename()).toMatch(new RegExp(`\\.${format}$`));
  return fs.readFile((await result.path())!);
}
async function verifyDownloads(page: Page) {
  const ledger = page.getByRole('group', { name: '导出账本', exact: true });
  const ledgerJson = await download(page, ledger, 'json');
  expect(sha256(ledgerJson)).toBe(item.export_hashes.strategy.json);
  const statement = parseLedgerExport(JSON.parse(ledgerJson.toString('utf8')), account, 'fixture');
  expect(statement.ledger_id).toBe(item.ledger_id);
  const body = JSON.parse(ledgerJson.toString('utf8')) as {
    source_refs: { registered_observation_id: string | null; kind: string; receipt_id: string }[];
    events: { event_id: string; kind: string; cash: string; quantity: string }[];
    facts: { operation: string }[];
    balances: { positions: { quantity: string; cost: string }[]; trading_fees: string };
  };
  expect(body.facts).toHaveLength(account.revision!);
  expect(body.facts.filter((fact) => fact.operation === 'action')).toHaveLength(4);
  expect(body.balances.positions).toEqual(account.positions);
  expect(body.balances.trading_fees).toBe(item.fees);
  expect(body.source_refs.filter((ref) => ref.kind === 'company_action')).toHaveLength(4);
  expect(
    body.source_refs.filter(
      (ref) => ref.registered_observation_id === item.registered_observation_id,
    ),
  ).toHaveLength(1);
  for (const action of actions.items)
    for (const stage of action.stages)
      expect(body.events.filter((event) => event.event_id === stage.event_id)).toHaveLength(1);
  const ledgerCsv = await download(page, ledger, 'csv');
  expect(sha256(ledgerCsv)).toBe(item.export_hashes.strategy.csv);
  expect([...ledgerCsv.subarray(0, 3)]).toEqual([0xef, 0xbb, 0xbf]);
  const ledgerRows = csvRows(ledgerCsv.subarray(3).toString('utf8'));
  for (const row of ledgerRows) {
    expect(row.ledger_id).toBe(item.ledger_id);
    expect(row.account_id).toBe(item.strategy_account_id);
    expect(row.account_revision).toBe(String(account.revision));
    expect(row.account_currency).toBe('CNY');
  }
  expect(ledgerRows.find((row) => row.record_type === 'account')?.cash).toBe(item.cash);
  expect(ledgerRows.find((row) => row.record_type === 'position')?.quantity).toBe(item.quantity);
  for (const event of body.events) {
    const exported = ledgerRows.find(
      (row) => row.record_type === 'event' && row.event_id === event.event_id,
    );
    expect(exported).toMatchObject({
      kind: event.kind,
      cash: event.cash,
      quantity: event.quantity,
    });
  }
  const panel = page.getByRole('region', { name: '收益与基准', exact: true });
  const reportJsonBytes = await download(page, panel, 'json');
  expect(sha256(reportJsonBytes)).toBe(item.export_hashes.comparison.json);
  const reportJson = JSON.parse(reportJsonBytes.toString('utf8'));
  expect(reportJson).toMatchObject({
    contract: 'account-comparison-export/v1',
    report_id: comparison.report_id,
    pair_id: item.pair_id,
    currency: 'CNY',
    data_mode: 'fixture',
    summary: comparison.summary,
    points: comparison.points,
  });
  const reportCsv = await download(page, panel, 'csv');
  expect(sha256(reportCsv)).toBe(item.export_hashes.comparison.csv);
  expect([...reportCsv.subarray(0, 3)]).toEqual([0xef, 0xbb, 0xbf]);
  const reportRows = csvRows(reportCsv.subarray(3).toString('utf8'));
  expect(reportRows).toHaveLength(comparison.points.length);
  for (const [index, point] of comparison.points.entries()) {
    const row = reportRows[index];
    expect(row).toMatchObject({
      report_id: item.current_report_id,
      pair_id: item.pair_id,
      currency: 'CNY',
      point_as_of: point.as_of,
      summary_strategy_cumulative_dividend_net_paid: '270',
      summary_benchmark_cumulative_dividend_net_paid: '810',
    });
    for (const role of ['strategy', 'benchmark'] as const)
      for (const field of [
        'equity',
        'nav',
        'fees',
        'dividend_net_paid',
        'dividend_tax_paid',
      ] as const)
        expect(row[`point_${role}_${field}`]).toBe(point[role][field] ?? '');
  }
}

test.describe('当前金融版本完整账户链只读验收（TEST 工程事实）', () => {
  test.skip(!enabled, 'Requires current-chain and isolated database opt-in flags');
  test.beforeAll(async ({ request }) => {
    isolation();
    const manifest = JSON.parse(
      await fs.readFile(
        path.join(root, 'artifacts/current-account-chain-manifest-20261011.json'),
        'utf8',
      ),
    ) as Manifest;
    expect(manifest).toMatchObject({
      contract: 'current-account-chain-fixture/v1',
      database,
      data_mode: 'fixture',
      historical_fixture_clock: true,
      system_clock_final_reports: true,
      system_clock_confirmation: false,
      api_origin: origin,
      worker_started: false,
    });
    expect(manifest.fingerprint).toMatch(/^[a-f0-9]{64}$/);
    expect(manifest.items).toHaveLength(1);
    item = manifest.items[0];
    expect(item).toMatchObject({
      key: 'CNY-price-momentum',
      algorithm_id: 'price-momentum',
      currency: 'CNY',
      cash: '70240',
      quantity: '600',
      equity: '103240',
      fees: '30',
      benchmark: { cash: '10720', quantity: '1800', equity: '109720', fees: '90' },
      action_ids: { dividend: 'current-chain-dividend', split: 'current-chain-split' },
    });
    expect(item.instrument_id).toMatch(/^TEST:CHAIN_[A-F0-9]{20}$/);
    expect(item.strategy_account_id).not.toBe(item.benchmark_account_id);
    expect(item.stages.map((stage) => stage.stage)).toEqual(stageNames);
    expect(Object.keys(item.export_hashes).sort()).toEqual(['comparison', 'strategy']);
    for (const hashes of Object.values(item.export_hashes)) {
      expect(Object.keys(hashes).sort()).toEqual(['csv', 'json']);
      for (const value of Object.values(hashes)) expect(value).toMatch(/^[a-f0-9]{64}$/);
    }
    expect(item.benchmark).not.toHaveProperty('ledger_id');
    expect((await request.get('/api/v1/ready')).ok()).toBe(true);
    const list = parseAccounts(
      await json(request, '/api/v1/simulations/accounts?scope=fixture&limit=50'),
      'fixture',
    );
    expect(list.items.map((row) => row.id)).toEqual([item.strategy_account_id]);
    expect(list.has_more).toBe(false);
    account = await readAccount(request);
    expect(account).toMatchObject({
      cash: item.cash,
      frozen_cash: '0',
      available_cash: item.cash,
      fees: item.fees,
      revision: item.revision,
      state_hash: item.state_hash,
      binding_hash: item.binding_hash,
      strategy_release: {
        id: item.release_id,
        version: item.release_version,
        algorithm_id: 'price-momentum',
      },
    });
    expect(account.positions).toHaveLength(1);
    expect(account.desired_state).toBe('paused');
    expect(account.positions[0].quantity).toBe(item.quantity);
    expect(account.orders).toHaveLength(1);
    expect(account.orders[0]).toMatchObject({
      id: item.strategy_order_id,
      status: 'filled',
      filled_quantity: '300',
    });
    const pair = parseBenchmark(
      await json(request, `${endpoint()}/benchmark?scope=fixture`),
      account,
      'fixture',
    );
    if (pair.status !== 'linked') throw new Error('Independent pre-established benchmark required');
    benchmark = pair.pair;
    expect(benchmark.id).toBe(item.pair_id);
    expect(benchmark.account).toMatchObject({
      id: item.benchmark_account_id,
      cash: item.benchmark.cash,
      frozen_cash: '0',
      fees: item.benchmark.fees,
      revision: item.benchmark.revision,
      state_hash: item.benchmark.state_hash,
      binding_hash: item.benchmark.binding_hash,
      corporate: {
        receivables: '0',
        payables: '0',
        net_dividend_paid: '810',
        dividend_tax_paid: '90',
      },
    });
    expect(benchmark.account.positions[0].quantity).toBe(item.benchmark.quantity);
    expect(benchmark.account.orders[0]).toMatchObject({
      id: item.benchmark_order_id,
      status: 'filled',
      filled_quantity: '900',
    });
    // The paired benchmark is an independent ledger, not a public account-export scope.
    // A correct denial must not be worked around through an internal route or payload.
    for (const format of ['json', 'csv']) {
      const denied = await request.get(
        `/api/v1/simulations/accounts/${item.benchmark_account_id}/export?scope=fixture&format=${format}&expected_revision=${item.benchmark.revision}`,
      );
      expect(denied.status()).toBe(403);
      expect(await denied.json()).toMatchObject({
        detail: { code: 'BENCHMARK_ACCOUNT_READ_ONLY' },
      });
    }
    actions = parseCorporateActions(
      await json(request, `${endpoint()}/corporate-actions?scope=fixture`),
      account,
      'fixture',
    );
    expect(actions.coverage.status).toBe('ready');
    expect(actions.items).toHaveLength(2);
    expect(actions.totals).toEqual({
      receivables: '0',
      payables: '0',
      gross_dividend_accrued: '300',
      dividend_tax_accrued: '30',
      net_dividend_paid: '270',
      dividend_tax_paid: '30',
    });
    const dividend = actions.items.find((action) => action.action_id === item.action_ids.dividend)!;
    expect(dividend).toMatchObject({
      kind: 'cash_dividend',
      financial_stage: 'paid',
      reason_code: null,
      dividend: {
        entitlement_quantity: '300',
        gross_receivable: '0',
        tax_payable: '0',
        net_cash_paid: '270',
      },
    });
    expect(dividend.stages.map((stage) => stage.stage)).toEqual(['record', 'accrue', 'pay']);
    const split = actions.items.find((action) => action.action_id === item.action_ids.split)!;
    expect(split).toMatchObject({
      kind: 'split',
      financial_stage: 'applied',
      reason_code: null,
      split: {
        ratio: '2',
        quantity_before: '300',
        quantity_after: '600',
        fractional_status: 'none',
      },
    });
    expect(split.split!.cost_after).toBe(split.split!.cost_before);
    expect(split.split!.cost_after).toBe(account.positions[0].cost);
    for (const action of actions.items)
      for (const stage of action.stages) {
        expect(stage.event_id).toBe(
          action.kind === 'cash_dividend'
            ? `dividend:${action.action_id}:${stage.stage}`
            : `split:${action.action_id}`,
        );
        expect(stage.booked_at).not.toBeNull();
        expect(account.events.filter((event) => event.event_id === stage.event_id)).toHaveLength(1);
      }
    valuations = parseValuationReports(
      await json(request, `${endpoint()}/valuation-reports?scope=fixture&limit=20`),
      account,
      'fixture',
    );
    expect(valuations.has_more).toBe(false);
    expect(valuations.items).toHaveLength(7);
    const history = parseComparisonReports(
      await json(request, `${endpoint()}/comparison-reports?scope=fixture&limit=20`),
      account,
      'fixture',
      item.pair_id,
    );
    expect(history.current_status).toBe('ready');
    expect(history.current_report_id).toBe(item.current_report_id);
    comparison = parseComparisonReport(
      await json(
        request,
        `${endpoint()}/comparison-reports/${item.current_report_id}?scope=fixture`,
      ),
      account,
      'fixture',
      item.pair_id,
      item.current_report_id,
    );
    expect(comparison.status).toBe('complete');
    expect(comparison.points).toHaveLength(8);
    expect(comparison.summary.strategy).toMatchObject({
      end_equity: item.equity,
      end_nav: '1.0324',
      cumulative_fees: '30',
      cumulative_dividend_net_paid: '270',
      cumulative_dividend_tax_paid: '30',
    });
    expect(comparison.summary.benchmark).toMatchObject({
      end_equity: item.benchmark.equity,
      end_nav: '1.0972',
      cumulative_fees: '90',
      cumulative_dividend_net_paid: '810',
      cumulative_dividend_tax_paid: '90',
    });
    for (const stage of item.stages) {
      const report = valuations.items.find(
        (report) => report.report_id === stage.strategy_valuation_report_id,
      )!;
      expect(report).toBeDefined();
      expect(report.as_of).toBe(stage.as_of);
      expect(report.status).toBe('complete');
      for (const field of ['cash', 'fees', 'receivables', 'payables', 'equity'] as const)
        expect(normalized(report.components[field])).toBe(normalized(stage.strategy[field]));
      expect(normalized(report.positions[0]?.quantity ?? '0')).toBe(
        normalized(stage.strategy.quantity),
      );
      expect(normalized(report.positions[0]?.cost ?? '0')).toBe(normalized(stage.strategy.cost));
      const point = comparison.points.find((point) => point.as_of === stage.as_of)!;
      expect(point).toBeDefined();
      expect(point.comparable).toBe(true);
      for (const role of ['strategy', 'benchmark'] as const) {
        expect(point[role].valuation_report_id).toBe(stage[`${role}_valuation_report_id`]);
        expect(normalized(point[role].equity)).toBe(normalized(stage[role].equity));
        expect(normalized(point[role].nav)).toBe(normalized(stage[role].nav));
      }
    }
    expect(valuations.latest_report_id).toBe(item.stages.at(-1)!.strategy_valuation_report_id);
    decisions = parseDecisions(
      await json(request, `${endpoint()}/decisions?scope=fixture&limit=10`),
      account,
      'fixture',
    );
    expect(decisions.items).toHaveLength(1);
    expect(decisions.items[0]).toMatchObject({
      kind: 'submitted',
      order_id: item.strategy_order_id,
      window_id: item.window_id,
      source: { registered_observation: { id: item.registered_observation_id } },
    });
    expect(account.source_context[0].registered_observation?.id).toBe(
      item.registered_observation_id,
    );
  });

  for (const viewport of [
    { width: 1440, height: 900 },
    { width: 1024, height: 768 },
    { width: 390, height: 844 },
  ]) {
    test(`dividend, split, valuations and original exports ${viewport.width}`, async ({
      page,
      request,
    }) => {
      await page.setViewportSize(viewport);
      const errors: string[] = [];
      const requests: { method: string; origin: string }[] = [];
      page.on('pageerror', (error) => errors.push(error.message));
      page.on('request', (request) => {
        const url = new URL(request.url());
        if (url.pathname.startsWith('/api/'))
          requests.push({ method: request.method(), origin: url.origin });
      });
      await page.goto(
        `/?page=simulation&simulation_scope=fixture&account=${item.strategy_account_id}`,
      );
      await expect(page.getByText('TEST 隔离验收账户 · 合成数据', { exact: true })).toBeVisible();
      await expect(page.locator('.sa-summary h2')).toHaveText(account.name);
      await expect(page.locator('.sa-frozen-release')).toHaveText(
        `冻结策略：价格动量 · 发布 v${item.release_version}`,
      );
      await expect(page.locator('.sa-metrics dd')).toHaveText([
        money(item.cash),
        money(item.cash),
        '0.00',
        money(item.fees),
      ]);
      const performance = page.getByRole('region', { name: '收益与基准', exact: true });
      await expect(performance.locator('.ac-report')).toHaveAttribute(
        'data-report-id',
        item.current_report_id,
      );
      await expect(performance.locator('.ac-returns dd')).toHaveText([
        returnText(comparison.summary.strategy.period_return),
        returnText(comparison.summary.benchmark.period_return),
        returnText(comparison.summary.excess_return, ' pp'),
      ]);
      await expect(performance.locator('.ac-ending dd')).toHaveText([
        money(item.equity),
        money(item.benchmark.equity),
      ]);
      await expect(performance.getByRole('img', { name: /^固定报告净值对比/ })).toBeVisible();
      await expect(performance.locator('canvas')).toBeVisible();
      await captureComparisonViewport(
        page,
        performance.locator('.ac-returns'),
        path.join(root, `docs/assets/current-account-chain-core-${viewport.width}.png`),
      );
      const activity = page.getByRole('region', { name: '决策活动', exact: true });
      const latest = activity.getByRole('article', { name: '最近完成决策' });
      await expect(latest.getByRole('heading', { name: '已提交订单', exact: true })).toBeVisible();
      if (decisions.current_schedule)
        await expect(activity.getByText(/账户已暂停，已登记窗口不会产生新订单/)).toBeVisible();
      const beforeUrl = page.url();
      await latest.getByText('展开本次消费依据', { exact: true }).click();
      await expect(latest.getByText(item.registered_observation_id, { exact: true })).toBeVisible();
      await expect(
        latest.getByText(decisions.items[0].source.observation_id, { exact: true }),
      ).toBeVisible();
      await expect(latest.getByText(item.window_id, { exact: true })).toBeVisible();
      const independent = page.getByRole('region', { name: '独立基准账户', exact: true });
      await expect(independent.locator('.ba-metrics dd')).toHaveText([
        money(item.benchmark.cash),
        quantity(item.benchmark.quantity),
        '0.00',
      ]);
      await independent.getByText('展开基准成本与公司行动', { exact: true }).click();
      await expect(independent).toContainText('已付净分红包含在基准现金中，不重复相加');
      await expect(independent.getByText('810.00', { exact: true })).toBeVisible();
      await independent.getByText('展开基准独立性与版本标识', { exact: true }).click();
      await expect(independent.getByText(item.benchmark_account_id, { exact: true })).toBeVisible();
      const corporate = page.getByRole('region', { name: '公司行动', exact: true });
      await expect(corporate.locator('.ca-metrics dd')).toHaveText(['0.00', '0.00', '270.00']);
      await expect(corporate.getByText('分红已到账', { exact: true })).toBeVisible();
      await expect(corporate.getByText('份额已调整', { exact: true })).toBeVisible();
      await corporate.getByText('展开分红阶段与依据', { exact: true }).click();
      await corporate.getByText('展开拆合股详情与依据', { exact: true }).click();
      await expect(corporate.locator('.ca-timeline > li')).toHaveCount(4);
      for (const action of actions.items) {
        await expect(corporate.getByText(action.action_id, { exact: true })).toBeVisible();
        await expect(corporate.getByText(action.terms_hash, { exact: true })).toBeVisible();
        for (const stage of action.stages)
          await expect(
            corporate.getByText(`账本事件 ${stage.event_id}`, { exact: true }),
          ).toBeVisible();
      }
      await expect(corporate).toContainText('只改变份额，不改变总成本；不视为买卖或收益');
      await captureComparisonViewport(
        page,
        corporate,
        path.join(root, `docs/assets/current-account-chain-actions-${viewport.width}.png`),
      );
      const valuation = page.getByRole('region', { name: '资产估值', exact: true });
      await expect(valuation.locator('.av-equity dd')).toHaveText(money(item.equity));
      await valuation.getByText('展开历史估值报告 · 已载入 7 份', { exact: true }).click();
      for (const stage of item.stages) {
        await valuation
          .locator('.av-report-list > button')
          .filter({ hasText: stamp(stage.as_of) })
          .click();
        await expect(valuation.locator('.av-report h3')).toHaveText(
          `估值时点 ${stamp(stage.as_of)}`,
        );
        await expect(valuation.locator('.av-metrics dd')).toHaveText([
          money(stage.strategy.equity),
          money(stage.strategy.cash),
          money(
            valuations.items.find(
              (report) => report.report_id === stage.strategy_valuation_report_id,
            )!.components.held_market_value,
          ),
          money(stage.strategy.receivables),
          money(stage.strategy.payables),
        ]);
        const details = valuation
          .locator('.av-report details')
          .filter({ has: page.getByText('展开报告持仓与价格依据', { exact: true }) });
        if (!(await details.evaluate((element) => (element as HTMLDetailsElement).open)))
          await details.locator('summary').click();
        if (normalized(stage.strategy.quantity) === '0')
          await expect(details.getByText('报告时点无持仓。', { exact: true })).toBeVisible();
        else {
          await expect(
            details.getByText(`${quantity(stage.strategy.quantity)} 份`, { exact: true }),
          ).toBeVisible();
          await expect(
            details.getByText(money(stage.strategy.cost), { exact: true }),
          ).toBeVisible();
        }
      }
      await performance.getByText('费用与现金分红', { exact: false }).click();
      await expect(performance.locator('.ac-cost-table tbody tr').nth(3).locator('td')).toHaveText([
        '270.00',
        '810.00',
      ]);
      await expect(performance.locator('.ac-cost-table tbody tr').nth(5).locator('td')).toHaveText([
        '30.00',
        '90.00',
      ]);
      await performance.getByText('逐点数据与估值依据', { exact: false }).click();
      await expect(performance.locator('.ac-points > article')).toHaveCount(8);
      await expect(performance.locator('.ac-point-values').last()).toHaveText(
        `策略 NAV ${decimalText('1.0324', 4)}基准 NAV ${decimalText('1.0972', 4)}`,
      );
      await verifyDownloads(page);
      expect(page.url()).toBe(beforeUrl);
      await expect(page.getByRole('alert')).toHaveCount(0);
      expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(
        true,
      );
      const after = await readAccount(request);
      expect({ ...after, checked_at: null }).toEqual({ ...account, checked_at: null });
      const afterPair = parseBenchmark(
        await json(request, `${endpoint()}/benchmark?scope=fixture`),
        after,
        'fixture',
      );
      expect(afterPair.status).toBe('linked');
      if (afterPair.status === 'linked') expect(afterPair.pair).toEqual(benchmark);
      const afterActions = parseCorporateActions(
        await json(request, `${endpoint()}/corporate-actions?scope=fixture`),
        after,
        'fixture',
      );
      expect(afterActions).toEqual(actions);
      const afterValuations = parseValuationReports(
        await json(request, `${endpoint()}/valuation-reports?scope=fixture&limit=20`),
        after,
        'fixture',
      );
      expect(afterValuations).toEqual(valuations);
      const afterDecisions = parseDecisions(
        await json(request, `${endpoint()}/decisions?scope=fixture&limit=10`),
        after,
        'fixture',
      );
      expect(afterDecisions.items).toEqual(decisions.items);
      expect(afterDecisions.watermarks).toEqual(decisions.watermarks);
      expect(
        parseComparisonReport(
          await json(
            request,
            `${endpoint()}/comparison-reports/${item.current_report_id}?scope=fixture`,
          ),
          after,
          'fixture',
          item.pair_id,
          item.current_report_id,
        ),
      ).toEqual(comparison);
      expect(errors).toEqual([]);
      expect(requests.length).toBeGreaterThan(0);
      expect(requests.every((entry) => entry.method === 'GET' && entry.origin === origin)).toBe(
        true,
      );
    });
  }
});
