import { createHash } from 'node:crypto';
import fs from 'node:fs/promises';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import {
  expect,
  test,
  type APIRequestContext,
  type Locator,
  type Page,
  type TestInfo,
} from '@playwright/test';
import { money, quantity, stamp } from '../src/execution/account-format';
import { parseAccount, parseAccounts, parseLedgerExport } from '../src/execution/accounts-api';
import { parseBenchmark } from '../src/execution/benchmark-api';
import { parseComparisonReport, parseComparisonReports } from '../src/execution/comparison-api';
import { returnText } from '../src/execution/comparison-format';
import { parseCorporateActions } from '../src/execution/corporate-api';
import { parseValuationReports } from '../src/execution/valuation-api';

const origin = 'http://127.0.0.1:8043';
const repository = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '../..');
const enabled =
  process.env.LAICAI_CURRENT_WORKER_UI_LIVE_E2E === '1' &&
  process.env.LAICAI_E2E_DATABASE_ISOLATED === '1';
const hash = (value: Buffer | string) => createHash('sha256').update(value).digest('hex');
const hexadecimal = /^[a-f0-9]{64}$/;
const allowed = (url: string, method: string) =>
  new URL(url).origin === origin && ['GET', 'HEAD'].includes(method);
type Hashes = { json: string; csv: string };
type Manifest = {
  contract: 'current-worker-ui/v1';
  schema_revision: '0046_forward_simulation';
  created_at: string;
  api_origin: typeof origin;
  identity: {
    database: string;
    oid: number;
    owner: string;
    marker: string;
    schema_revision: string;
    table_count: number;
    trigger_count: number;
    trigger_hash: string;
  };
  fixture: {
    variant: 'priced';
    database: string;
    context_hash: string;
    dividend: {
      instrument_id: string;
      strategy_account_id: string;
      benchmark_account_id: string;
      pair_id: string;
      action_terms: { action_id: string };
    };
    valuation: {
      supplied: {
        as_of: string;
        prices: {
          bar_id: string;
          snapshot_id: string;
          source_id: string;
          input_hash: string;
          price: { amount: string; basis: string; as_of: string };
        }[];
      };
    };
  };
  worker_started_after: string;
  final_snapshot_hash: string;
  assets: Record<string, string>;
  expected: {
    strategy_account_id: string;
    benchmark_account_id: string;
    pair_id: string;
    current: {
      valuation_report_ids: { strategy: string; benchmark: string };
      comparison_report_id: string;
      watermarks: { strategy: number; benchmark: number };
    };
    export_hashes: { strategy: Hashes; comparison: Hashes };
  };
  financial_environment: Record<string, unknown>;
  valuation_environment: Record<string, unknown>;
  comparison_environment: Record<string, unknown>;
};

function keys(value: unknown, expected: string[]) {
  expect(value).not.toBeNull();
  expect(typeof value).toBe('object');
  expect(Array.isArray(value)).toBe(false);
  expect(Object.keys(value as object).sort()).toEqual([...expected].sort());
}
function canonical(value: unknown): string {
  if (Array.isArray(value)) return `[${value.map(canonical).join(',')}]`;
  if (value !== null && typeof value === 'object')
    return `{${Object.entries(value)
      .sort(([a], [b]) => (a < b ? -1 : a > b ? 1 : 0))
      .map(([key, part]) => `${canonical(key)}:${canonical(part)}`)
      .join(',')}}`;
  return JSON.stringify(value).replace(
    /[\u007f-\uffff]/g,
    (character) => `\\u${character.charCodeAt(0).toString(16).padStart(4, '0')}`,
  );
}
function manifest(value: unknown): Manifest {
  keys(value, [
    'contract',
    'schema_revision',
    'created_at',
    'api_origin',
    'identity',
    'fixture',
    'worker_started_after',
    'final_snapshot_hash',
    'assets',
    'expected',
    'financial_environment',
    'valuation_environment',
    'comparison_environment',
  ]);
  const result = value as Manifest;
  expect(result.contract).toBe('current-worker-ui/v1');
  expect(result.api_origin).toBe(origin);
  expect(result.schema_revision).toBe('0046_forward_simulation');
  keys(result.identity, [
    'database',
    'oid',
    'owner',
    'marker',
    'schema_revision',
    'table_count',
    'trigger_count',
    'trigger_hash',
  ]);
  expect(result.identity).toMatchObject({
    owner: 'laicai',
    schema_revision: result.schema_revision,
    table_count: 65,
    trigger_count: 97,
  });
  expect(result.identity.database).toMatch(/^laicai_test_process_[a-f0-9]{32}$/);
  expect(result.identity.marker).toMatch(/^laicai-process-smoke-owner:[a-f0-9]{32}$/);
  expect(Number.isSafeInteger(result.identity.oid) && result.identity.oid > 0).toBe(true);
  expect(result.identity.trigger_hash).toMatch(hexadecimal);
  expect(result.final_snapshot_hash).toMatch(hexadecimal);
  expect(result.fixture.database).toBe(result.identity.database);
  expect(result.fixture.variant).toBe('priced');
  const { context_hash, ...fixture } = result.fixture;
  expect(hash(canonical(fixture))).toBe(context_hash);
  expect(result.fixture.dividend.instrument_id).toMatch(/^TEST:WORKER_DIV_[A-F0-9]{21}$/);
  keys(result.expected, [
    'strategy_account_id',
    'benchmark_account_id',
    'pair_id',
    'current',
    'export_hashes',
  ]);
  for (const field of ['strategy_account_id', 'benchmark_account_id', 'pair_id'] as const)
    expect(result.expected[field]).toBe(result.fixture.dividend[field]);
  expect(result.expected.strategy_account_id).not.toBe(result.expected.benchmark_account_id);
  keys(result.expected.current, ['valuation_report_ids', 'comparison_report_id', 'watermarks']);
  keys(result.expected.current.valuation_report_ids, ['strategy', 'benchmark']);
  keys(result.expected.current.watermarks, ['strategy', 'benchmark']);
  for (const role of ['strategy', 'benchmark'] as const) {
    expect(result.expected.current.valuation_report_ids[role]).toMatch(hexadecimal);
    expect(
      Number.isSafeInteger(result.expected.current.watermarks[role]) &&
        result.expected.current.watermarks[role] > 0,
    ).toBe(true);
  }
  expect(result.expected.current.comparison_report_id).toMatch(hexadecimal);
  keys(result.expected.export_hashes, ['strategy', 'comparison']);
  for (const pair of Object.values(result.expected.export_hashes)) {
    keys(pair, ['json', 'csv']);
    expect(pair.json).toMatch(hexadecimal);
    expect(pair.csv).toMatch(hexadecimal);
  }
  expect(result.financial_environment.contract).toBe('forward-account/v7');
  expect(result.valuation_environment.contract).toBe('valuation-runtime/v2');
  expect(result.comparison_environment.contract).toBe('comparison-runtime/v1');
  expect(result.fixture.valuation.supplied.prices).toHaveLength(1);
  expect(result.fixture.valuation.supplied.prices[0].price).toMatchObject({
    amount: '101',
    basis: 'raw',
    as_of: result.fixture.valuation.supplied.as_of,
  });
  for (const time of [result.created_at, result.worker_started_after]) {
    expect(time).toMatch(/(?:Z|[+]00:00)$/);
    expect(Number.isFinite(Date.parse(time))).toBe(true);
  }
  expect(Object.entries(result.assets).length).toBeGreaterThan(0);
  expect(Object.entries(result.assets).length).toBeLessThanOrEqual(200);
  for (const [asset, digest] of Object.entries(result.assets)) {
    expect(asset).toMatch(/^(?:assets\/)?[A-Za-z0-9_.-]+$/);
    expect(asset).not.toContain('..');
    expect(digest).toMatch(hexadecimal);
  }
  return result;
}

async function json(request: APIRequestContext, route: string) {
  const response = await request.get(origin + route, { maxRedirects: 0 });
  expect(response.status(), route.split('?')[0]).toBe(200);
  expect(response.url()).toBe(origin + route);
  expect(response.headers()['content-type']).toMatch(/^application\/json(?:;|$)/i);
  expect(response.headers()['cache-control']).toContain('no-store');
  return response.json() as Promise<unknown>;
}

async function read(request: APIRequestContext, value: Manifest) {
  const expected = value.expected;
  const endpoint = `/api/v1/simulations/accounts/${expected.strategy_account_id}`;
  const account = parseAccount(
    await json(request, `${endpoint}?scope=fixture`),
    'fixture',
    expected.strategy_account_id,
  );
  expect(account).toMatchObject({
    data_mode: 'fixture',
    currency: 'CNY',
    revision: 8,
    cash: '70240',
    fees: '30',
    frozen_cash: '0',
    available_cash: '70240',
    instrument_id: value.fixture.dividend.instrument_id,
  });
  expect(account.positions).toEqual([
    { instrument_id: account.instrument_id, quantity: '300', cost: '30030' },
  ]);
  expect(account.orders).toHaveLength(1);
  expect(account.orders[0]).toMatchObject({
    status: 'filled',
    filled_quantity: '300',
    execution_price: '100',
  });
  const pair = parseBenchmark(
    await json(request, `${endpoint}/benchmark?scope=fixture`),
    account,
    'fixture',
  );
  expect(pair.status).toBe('linked');
  if (pair.status !== 'linked') throw new Error('Pre-established independent benchmark required');
  expect(pair.pair.id).toBe(expected.pair_id);
  expect(pair.pair.account).toMatchObject({
    id: expected.benchmark_account_id,
    revision: 5,
    cash: '10720',
    fees: '90',
    corporate: { net_dividend_paid: '810', dividend_tax_paid: '90' },
  });
  expect(pair.pair.account.positions[0]).toMatchObject({ quantity: '900', cost: '90090' });
  const actions = parseCorporateActions(
    await json(request, `${endpoint}/corporate-actions?scope=fixture`),
    account,
    'fixture',
  );
  expect(actions.items).toHaveLength(1);
  expect(actions.items[0]).toMatchObject({
    action_id: value.fixture.dividend.action_terms.action_id,
    kind: 'cash_dividend',
    financial_stage: 'paid',
    dividend: { entitlement_quantity: '300', net_cash_paid: '270' },
  });
  expect(actions.items[0].stages.map((stage) => stage.stage)).toEqual(['record', 'accrue', 'pay']);
  expect(actions.totals).toEqual({
    receivables: '0',
    payables: '0',
    gross_dividend_accrued: '300',
    dividend_tax_accrued: '30',
    net_dividend_paid: '270',
    dividend_tax_paid: '30',
  });
  const valuations = parseValuationReports(
    await json(request, `${endpoint}/valuation-reports?scope=fixture&limit=20`),
    account,
    'fixture',
  );
  expect(valuations.latest_report_id).toBe(expected.current.valuation_report_ids.strategy);
  expect(valuations.has_more).toBe(false);
  const valuation = valuations.items.find((row) => row.report_id === valuations.latest_report_id)!;
  expect(valuation).toMatchObject({
    status: 'complete',
    account_revision: 8,
    as_of: value.fixture.valuation.supplied.as_of,
    components: { equity: '100540', held_market_value: '30300', cash: '70240', fees: '30' },
  });
  expect(valuation.sources).toHaveLength(1);
  expect(valuation.sources[0]).toMatchObject({
    bar_id: value.fixture.valuation.supplied.prices[0].bar_id,
    snapshot_id: value.fixture.valuation.supplied.prices[0].snapshot_id,
    input_hash: value.fixture.valuation.supplied.prices[0].input_hash,
  });
  const history = parseComparisonReports(
    await json(request, `${endpoint}/comparison-reports?scope=fixture&limit=20`),
    account,
    'fixture',
    expected.pair_id,
  );
  expect(history.current_status).toBe('incomplete');
  expect(history.current_report_id).toBe(expected.current.comparison_report_id);
  const comparison = parseComparisonReport(
    await json(
      request,
      `${endpoint}/comparison-reports/${expected.current.comparison_report_id}?scope=fixture`,
    ),
    account,
    'fixture',
    expected.pair_id,
    expected.current.comparison_report_id,
  );
  expect(comparison).toMatchObject({
    currency: 'CNY',
    data_mode: 'fixture',
    status: 'incomplete',
    summary: {
      point_count: 6,
      comparable_points: 2,
      excess_return: '-0.0108',
      strategy: { end_equity: '100540', end_nav: '1.0054', period_return: '0.0054' },
      benchmark: { end_equity: '101620', end_nav: '1.0162', period_return: '0.0162' },
    },
  });
  expect(comparison.points).toHaveLength(6);
  for (const point of comparison.points.slice(1, -1)) {
    expect(point.comparable).toBe(false);
    for (const role of ['strategy', 'benchmark'] as const)
      expect(point[role]).toMatchObject({
        status: 'missing',
        equity: null,
        nav: null,
        valuation_report_id: null,
      });
  }
  const last = comparison.points.at(-1)!;
  for (const role of ['strategy', 'benchmark'] as const)
    expect(last[role].valuation_report_id).toBe(expected.current.valuation_report_ids[role]);
  expect(last.comparable).toBe(true);
  // Global numeric watermarks are backend-snapshot evidence, not public DTO fields.
  return {
    endpoint,
    account,
    pair: pair.pair,
    actions,
    valuations,
    valuation,
    history,
    comparison,
  };
}

async function attachment(info: TestInfo, name: string, value: unknown) {
  const target = info.outputPath(`${name}.json`);
  await fs.writeFile(target, JSON.stringify(value, null, 2));
  await info.attach(name, { path: target, contentType: 'application/json' });
}
async function expand(panel: Locator, label: string | RegExp) {
  const summary = panel.locator('summary').filter({ hasText: label });
  await expect(summary).toHaveCount(1);
  if (!(await summary.evaluate((node) => (node.parentElement as HTMLDetailsElement).open)))
    await summary.click();
}
async function geometry(page: Page, info: TestInfo, name: string) {
  const result = await page.locator('.sa-account').evaluate((element) => {
    const root = document.documentElement;
    const body = document.body;
    const right = Math.min(root.clientWidth, body.getBoundingClientRect().right);
    const visible = (node: Element) =>
      node.getClientRects().length > 0 && getComputedStyle(node).visibility !== 'hidden';
    const bad = [element, ...element.querySelectorAll('*')].filter(visible).flatMap((node) => {
      if (node.closest('.ac-table-scroll') && !node.matches('.ac-table-scroll')) return [];
      const rect = node.getBoundingClientRect();
      const html = node as HTMLElement;
      const overflow =
        !node.matches('.ac-table-scroll') &&
        html.clientWidth > 0 &&
        html.scrollWidth > html.clientWidth + 1;
      return rect.left < -1 || rect.right > right + 1 || overflow
        ? [
            {
              tag: node.tagName,
              class: node.getAttribute('class'),
              left: rect.left,
              right: rect.right,
              client: html.clientWidth,
              scroll: html.scrollWidth,
            },
          ]
        : [];
    });
    const controls = [...element.querySelectorAll('button,summary')]
      .filter(visible)
      .flatMap((control) => {
        const box = control.getBoundingClientRect();
        const walker = document.createTreeWalker(control, NodeFilter.SHOW_TEXT);
        const texts: DOMRect[] = [];
        while (walker.nextNode()) {
          if (!walker.currentNode.textContent?.trim()) continue;
          const range = document.createRange();
          range.selectNodeContents(walker.currentNode);
          texts.push(...range.getClientRects());
        }
        const icons = [...control.querySelectorAll('svg')]
          .filter(visible)
          .map((icon) => icon.getBoundingClientRect());
        const overlap = texts.some((text) =>
          icons.some(
            (icon) =>
              Math.min(text.right, icon.right) - Math.max(text.left, icon.left) > 1 &&
              Math.min(text.bottom, icon.bottom) - Math.max(text.top, icon.top) > 1,
          ),
        );
        const clipped = texts.some(
          (text) =>
            text.left < box.left - 1 ||
            text.right > box.right + 1 ||
            text.top < box.top - 1 ||
            text.bottom > box.bottom + 1,
        );
        return overlap || clipped ? [{ text: control.textContent, overlap, clipped }] : [];
      });
    const amounts = [
      ...element.querySelectorAll(
        '.ac-returns dd,.ac-ending dd,.sa-metrics dd,.av-equity dd,.ba-metrics dd',
      ),
    ]
      .filter(visible)
      .flatMap((node) => {
        const range = document.createRange();
        range.selectNodeContents(node);
        const rects = [...range.getClientRects()];
        return new Set(rects.map((rect) => Math.round(rect.top))).size > 1
          ? [node.textContent]
          : [];
      });
    return {
      viewport: { width: innerWidth, height: innerHeight },
      client: root.clientWidth,
      scroll: root.scrollWidth,
      bodyClient: body.clientWidth,
      bodyScroll: body.scrollWidth,
      usableRight: right,
      bad,
      controls,
      amounts,
    };
  });
  await attachment(info, `${name}-geometry`, result);
  expect(result.scroll).toBeLessThanOrEqual(result.client + 1);
  expect(result.bodyScroll).toBeLessThanOrEqual(result.bodyClient + 1);
  expect(result.bad).toEqual([]);
  expect(result.controls).toEqual([]);
  expect(result.amounts).toEqual([]);
  return result.client;
}
async function screenshot(page: Page, info: TestInfo, name: string) {
  await page.evaluate(async () => {
    scrollTo({ top: 0, left: 0, behavior: 'instant' });
    await new Promise<void>((resolve) =>
      requestAnimationFrame(() => requestAnimationFrame(() => resolve())),
    );
  });
  const target = info.outputPath(`${name}.png`);
  await page.screenshot({ path: target, fullPage: true, animations: 'disabled' });
  await info.attach(name, { path: target, contentType: 'image/png' });
  const viewport = info.outputPath(`${name}-viewport.png`);
  await page.screenshot({ path: viewport, fullPage: false, animations: 'disabled' });
  await info.attach(`${name}-viewport`, { path: viewport, contentType: 'image/png' });
}
async function tableAmounts(table: Locator, info: TestInfo) {
  const readings = [];
  for (const cell of await table.locator('tbody td').all()) {
    const result = await cell.evaluate(async (node) => {
      const viewport = node.closest('.ac-table-scroll') as HTMLElement | null;
      if (!viewport) throw new Error('Intentional table viewport required');
      const initial = node.getBoundingClientRect();
      const visible = viewport.getBoundingClientRect();
      viewport.scrollLeft +=
        initial.left + initial.width / 2 - (visible.left + viewport.clientWidth / 2);
      await new Promise<void>((resolve) => requestAnimationFrame(() => resolve()));
      const box = node.getBoundingClientRect();
      const range = document.createRange();
      range.selectNodeContents(node);
      const text = [...range.getClientRects()];
      const left = Math.max(0, visible.left);
      const right = Math.min(
        document.documentElement.clientWidth,
        visible.left + viewport.clientWidth,
      );
      return {
        value: node.textContent,
        scrollLeft: viewport.scrollLeft,
        lines: new Set(text.map((part) => Math.round(part.top))).size,
        visible:
          text.length > 0 &&
          text.every(
            (part) =>
              part.left >= left - 1 &&
              part.right <= right + 1 &&
              part.left >= box.left - 1 &&
              part.right <= box.right + 1 &&
              part.top >= box.top - 1 &&
              part.bottom <= box.bottom + 1,
          ),
      };
    });
    readings.push(result);
    expect(result.visible).toBe(true);
    expect(result.lines).toBe(1);
  }
  expect(readings).toHaveLength(12);
  await attachment(info, 'table-amount-geometry', readings);
}
async function gapPixels(chart: Locator, info: TestInfo) {
  const reading = await chart.locator('canvas').evaluateAll((nodes) =>
    nodes.map((node) => {
      const canvas = node as HTMLCanvasElement;
      const context = canvas.getContext('2d');
      if (!context || !canvas.width || !canvas.height)
        throw new Error('Real comparison pixels required');
      const pixels = context.getImageData(0, 0, canvas.width, canvas.height).data;
      const counts = { blue: 0, grey: 0, middleBlue: 0, middleGrey: 0 };
      for (let index = 0; index < pixels.length; index += 4) {
        const x = (index / 4) % canvas.width;
        const blue =
          Math.abs(pixels[index] - 46) < 5 &&
          Math.abs(pixels[index + 1] - 99) < 5 &&
          Math.abs(pixels[index + 2] - 217) < 5;
        const grey =
          Math.abs(pixels[index] - 148) < 5 &&
          Math.abs(pixels[index + 1] - 163) < 5 &&
          Math.abs(pixels[index + 2] - 184) < 5;
        if (blue) counts.blue += 1;
        if (grey) counts.grey += 1;
        if (x > canvas.width * 0.4 && x < canvas.width * 0.6) {
          if (blue) counts.middleBlue += 1;
          if (grey) counts.middleGrey += 1;
        }
      }
      return { width: canvas.width, height: canvas.height, ...counts };
    }),
  );
  await attachment(info, 'chart-gap-pixels', reading);
  expect(reading.length).toBeGreaterThan(0);
  expect(reading.reduce((total, value) => total + value.blue, 0)).toBeGreaterThan(0);
  expect(reading.reduce((total, value) => total + value.grey, 0)).toBeGreaterThan(0);
  expect(reading.every((value) => value.middleBlue === 0 && value.middleGrey === 0)).toBe(true);
}

async function downloaded(
  page: Page,
  panel: Locator,
  format: 'json' | 'csv',
  kind: 'strategy' | 'comparison',
  state: Awaited<ReturnType<typeof read>>,
  info: TestInfo,
) {
  const endpoint =
    kind === 'strategy'
      ? `${state.endpoint}/export`
      : `${state.endpoint}/comparison-reports/${state.comparison.report_id}/export`;
  const responsePromise = page.waitForResponse((response) => {
    const url = new URL(response.url());
    return (
      url.origin === origin &&
      url.pathname === endpoint &&
      url.searchParams.get('format') === format
    );
  });
  const pending = page.waitForEvent('download');
  await panel.getByRole('button', { name: `导出 ${format.toUpperCase()}`, exact: true }).click();
  const [download, response] = await Promise.all([pending, responsePromise]);
  expect(await download.failure()).toBeNull();
  expect(response.status()).toBe(200);
  expect(response.headers()['content-type']).toMatch(
    format === 'json' ? /^application\/json/ : /^text\/csv/,
  );
  expect(response.headers()['cache-control']).toContain('no-store');
  expect(response.headers()['x-content-type-options']).toBe('nosniff');
  const target = info.outputPath(`${kind}.${format}`);
  await download.saveAs(target);
  const bytes = await fs.readFile(target);
  expect(bytes.length).toBeGreaterThan(0);
  expect(bytes.length).toBeLessThan(2 * 1024 * 1024);
  if (format === 'csv') expect([...bytes.subarray(0, 3)]).toEqual([0xef, 0xbb, 0xbf]);
  if (kind === 'strategy') {
    expect(response.headers()['x-laicai-account-revision']).toBe('8');
    expect(response.headers()['x-laicai-account-id']).toBe(state.account.id);
    if (format === 'json') {
      const statement = parseLedgerExport(
        JSON.parse(bytes.toString('utf8')) as unknown,
        state.account,
        'fixture',
      );
      expect(statement.ledger_id).toBe(response.headers()['x-laicai-ledger-id']);
    }
  } else {
    expect(response.headers()['x-laicai-report-id']).toBe(state.comparison.report_id);
    if (format === 'json')
      expect(JSON.parse(bytes.toString('utf8')) as unknown).toMatchObject({
        contract: 'account-comparison-export/v1',
        report_id: state.comparison.report_id,
        summary: state.comparison.summary,
        points: state.comparison.points,
      });
  }
  await info.attach(`${kind}-${format}`, {
    path: target,
    contentType: format === 'json' ? 'application/json' : 'text/csv',
  });
  return hash(bytes);
}

test.describe('current owned Worker facts through real API and built UI', () => {
  test.skip(!enabled, 'Explicit current Worker UI live + isolated gates required');
  test('same-page facts, gaps, references and four actual downloads', async ({
    page,
    context,
    request,
  }, info) => {
    const source = process.env.LAICAI_CURRENT_WORKER_UI_MANIFEST;
    if (
      !source ||
      !path.isAbsolute(source) ||
      !path.resolve(source).startsWith(path.join(repository, 'artifacts') + path.sep) ||
      path.basename(source) !== 'ui-manifest.json'
    )
      throw new Error('Owned public UI manifest required');
    const stats = await fs.lstat(source);
    expect(stats.isSymbolicLink()).toBe(false);
    expect(stats.size).toBeLessThanOrEqual(512 * 1024);
    const bytes = await fs.readFile(source);
    expect(bytes.toString('utf8')).not.toMatch(
      /postgres(?:ql)?(?:\+psycopg)?:\/\/|password\s*["':=]/i,
    );
    const frozen = manifest(JSON.parse(bytes.toString('utf8')) as unknown);
    // Pure rejection checks only, never a fabricated HTTP response or an external request.
    expect(() =>
      parseAccount(
        '<!doctype html><html>polluted</html>',
        'fixture',
        frozen.expected.strategy_account_id,
      ),
    ).toThrow();
    expect(allowed('https://example.invalid/api/v1/simulations/accounts', 'GET')).toBe(false);
    expect(allowed(`${origin}/api/v1/simulations/accounts`, 'POST')).toBe(false);
    const diagnostic = await json(request, '/__acceptance/current-worker-ui');
    keys(diagnostic, [
      'contract',
      'manifest_sha256',
      'database',
      'oid',
      'snapshot_hash',
      'write_attempts',
      'sql_statements',
    ]);
    expect(diagnostic).toMatchObject({
      contract: frozen.contract,
      manifest_sha256: hash(bytes),
      database: frozen.identity.database,
      oid: frozen.identity.oid,
      snapshot_hash: frozen.final_snapshot_hash,
      write_attempts: 0,
    });
    const sqlCount = (diagnostic as { sql_statements: unknown }).sql_statements;
    expect(Number.isSafeInteger(sqlCount) && Number(sqlCount) >= 0).toBe(true);
    for (const [asset, expected] of Object.entries(frozen.assets)) {
      const route = asset === 'index.html' ? '/' : `/${asset}`;
      const response = await request.get(origin + route, { maxRedirects: 0 });
      expect(response.status()).toBe(200);
      expect(response.url()).toBe(origin + route);
      expect(hash(await response.body())).toBe(expected);
    }
    expect((await request.get(`${origin}/api/v1/ready`, { maxRedirects: 0 })).status()).toBe(200);
    const accounts = parseAccounts(
      await json(request, '/api/v1/simulations/accounts?scope=fixture&limit=50'),
      'fixture',
    );
    expect(accounts.items.map((account) => account.id)).toEqual([
      frozen.expected.strategy_account_id,
    ]);
    const state = await read(request, frozen);
    const violations: string[] = [];
    const pageErrors: string[] = [];
    const requests: { method: string; path: string }[] = [];
    await context.route('**/*', async (route) => {
      const pending = route.request();
      const url = new URL(pending.url());
      if (!allowed(pending.url(), pending.method())) {
        violations.push('Non-read-only or foreign request blocked');
        await route.abort('blockedbyclient');
      } else {
        requests.push({ method: pending.method(), path: url.pathname });
        await route.continue();
      }
    });
    await context.routeWebSocket('**/*', (socket) => {
      violations.push('WebSocket blocked');
      socket.close();
    });
    page.on('pageerror', () => pageErrors.push('Page error'));
    page.on('response', (response) => {
      if (
        new URL(response.url()).pathname.startsWith('/api/') &&
        response.ok() &&
        !response.headers()['content-type']?.startsWith('application/json') &&
        !response.url().includes('/export?')
      )
        violations.push('Non-JSON API response rejected');
    });
    await page.goto(`/?page=simulation&simulation_scope=fixture&account=${state.account.id}`);
    await expect(page.getByText('TEST 隔离验收账户 · 合成数据', { exact: true })).toBeVisible();
    await expect(page.locator('.sa-summary h2')).toHaveText(state.account.name);
    await expect(page.locator('.sa-metrics dd')).toHaveText([
      '70,240.00',
      '70,240.00',
      '0.00',
      '30.00',
    ]);
    const performance = page.getByRole('region', { name: '收益与基准', exact: true });
    await expect(performance.locator('.ac-report')).toHaveAttribute(
      'data-report-id',
      state.comparison.report_id,
    );
    await expect(performance.locator('.ac-returns dd')).toHaveText([
      '+0.54%',
      '+1.62%',
      '-1.08 pp',
    ]);
    await expect(performance.locator('.ac-ending dd')).toHaveText(['100,540.00', '101,620.00']);
    await expect(performance.locator('.ac-ending p')).toHaveText([
      '期末 NAV 1.0054 · 自开户累计 +0.54%',
      '期末 NAV 1.0162 · 自开户累计 +1.62%',
    ]);
    await expect(
      performance.getByText('区间证据不完整 · 4 个时点不可比', { exact: true }),
    ).toBeVisible();
    const chart = performance.getByRole('img', { name: /^固定报告净值对比/ });
    await expect(chart).toHaveAttribute(
      'aria-label',
      new RegExp(`${state.comparison.report_id}.*缺失或不可比 4 个时点，不跨缺点连线`),
    );
    await expect(chart.locator('canvas').first()).toBeVisible();
    await expect(
      page.getByRole('region', { name: '资产估值', exact: true }).locator('.av-equity dd'),
    ).toHaveText('100,540.00');
    await expect(
      page.getByRole('region', { name: '公司行动', exact: true }).locator('.ca-metrics dd'),
    ).toHaveText(['0.00', '0.00', '270.00']);
    await expect(
      page.getByRole('region', { name: '独立基准账户', exact: true }).locator('.ba-metrics dd'),
    ).toHaveText(['10,720.00', '900', '0.00']);
    await gapPixels(chart, info);
    await geometry(page, info, 'normal');
    await screenshot(page, info, 'normal');
    const originalURL = page.url();
    const benchmark = page.getByRole('region', { name: '独立基准账户', exact: true });
    await expect(benchmark.locator('.ba-metrics dd')).toHaveText(['10,720.00', '900', '0.00']);
    await expand(benchmark, '展开基准成本与公司行动');
    await expect(benchmark.getByText('810.00', { exact: true })).toBeVisible();
    await expand(benchmark, '展开基准独立性与版本标识');
    await expect(
      benchmark.getByText(frozen.expected.benchmark_account_id, { exact: true }),
    ).toBeVisible();
    const corporate = page.getByRole('region', { name: '公司行动', exact: true });
    await expect(corporate.locator('.ca-metrics dd')).toHaveText(['0.00', '0.00', '270.00']);
    await expect(corporate.getByText('分红已到账', { exact: true })).toBeVisible();
    await expect(corporate.getByText('份额已调整', { exact: true })).toHaveCount(0);
    await expand(corporate, '展开分红阶段与依据');
    await expect(corporate.locator('.ca-timeline > li')).toHaveCount(3);
    for (const stage of state.actions.items[0].stages)
      await expect(
        corporate.getByText(`账本事件 ${stage.event_id}`, { exact: true }),
      ).toBeVisible();
    await expect(
      corporate.getByText(state.actions.items[0].terms_hash, { exact: true }),
    ).toBeVisible();
    const valuation = page.getByRole('region', { name: '资产估值', exact: true });
    await expect(valuation.locator('.av-equity dd')).toHaveText('100,540.00');
    await expand(valuation, '展开报告持仓与价格依据');
    await expect(
      valuation.getByText(state.valuation.sources[0].bar_id, { exact: false }).first(),
    ).toBeVisible();
    await expect(valuation.locator('.av-source')).toContainText(
      state.valuation.sources[0].input_hash,
    );
    await expand(valuation, '展开报告金额与版本标识');
    await expect(valuation.getByText(state.valuation.report_id, { exact: true })).toBeVisible();
    await expand(performance, /^费用与现金分红/);
    await expect(performance.locator('.ac-cost-table tbody tr').nth(3).locator('td')).toHaveText([
      '270.00',
      '810.00',
    ]);
    await expect(performance.locator('.ac-cost-table tbody tr').nth(5).locator('td')).toHaveText([
      '30.00',
      '90.00',
    ]);
    await tableAmounts(performance.locator('.ac-cost-table'), info);
    await expand(performance, /^逐点数据与估值依据/);
    await expect(performance.locator('.ac-points > article')).toHaveCount(6);
    for (const [index, point] of state.comparison.points.entries()) {
      const node = performance.locator('.ac-points > article').nth(index);
      await expect(node.locator('.ac-point-values')).toHaveText(
        `策略 NAV ${point.strategy.nav === null ? '—' : point.strategy.nav === '1' ? '1.0000' : '1.0054'}基准 NAV ${point.benchmark.nav === null ? '—' : point.benchmark.nav === '1' ? '1.0000' : '1.0162'}`,
      );
    }
    const finalPoint = performance.locator('.ac-points > article').last();
    await expand(finalPoint, '查看此点的权益与固定引用');
    await expect(finalPoint).toContainText(frozen.expected.current.valuation_report_ids.strategy);
    await expect(finalPoint).toContainText(frozen.expected.current.valuation_report_ids.benchmark);
    await expand(performance, /^报告版本与计算口径/);
    await page.getByText(new RegExp(`^展开 ${state.account.events.length} 条账本事实$`)).click();
    await expect(page.locator('.sa-ledger > article')).toHaveCount(state.account.events.length);
    for (const [index, event] of state.account.events.entries()) {
      const row = page.locator('.sa-ledger > article').nth(index);
      await expect(row.locator('.sa-row strong')).toHaveText(event.kind);
      await expand(row, '完整账本字段');
      for (const [field, value] of Object.entries(event)) {
        const fieldRow = row.locator('.sa-details > div').filter({
          has: page.locator('dt').filter({ hasText: new RegExp(`^${field}$`) }),
        });
        await expect(fieldRow.locator('dd')).toHaveText(
          typeof value === 'string' || typeof value === 'number'
            ? String(value)
            : JSON.stringify(value),
        );
      }
      if (event.kind === 'dividend_record') expect(event.quantity).toBe('0');
    }
    const frozenSources = page.locator('details').filter({
      has: page.locator('summary', { hasText: '展开输入快照与策略决策依据' }),
    });
    await expand(frozenSources, '展开输入快照与策略决策依据');
    expect(state.account.source_context.length).toBeGreaterThan(0);
    for (const source of state.account.source_context) {
      for (const reference of [
        source.order_id,
        source.snapshot_id,
        source.calendar_id,
        source.observation_id,
      ])
        await expect(frozenSources).toContainText(reference);
      if (source.registered_observation)
        await expect(frozenSources).toContainText(source.registered_observation.id);
    }
    const exports: { strategy: Hashes; comparison: Hashes } = {
      strategy: { json: '', csv: '' },
      comparison: { json: '', csv: '' },
    };
    const ledger = page.getByRole('group', { name: '导出账本', exact: true });
    for (const kind of ['strategy', 'comparison'] as const)
      for (const format of ['json', 'csv'] as const) {
        exports[kind][format] = await downloaded(
          page,
          kind === 'strategy' ? ledger : performance,
          format,
          kind,
          state,
          info,
        );
        expect(exports[kind][format]).toBe(frozen.expected.export_hashes[kind][format]);
      }
    const clientWidth = await geometry(page, info, 'expanded');
    await screenshot(page, info, 'expanded');
    expect(page.url()).toBe(originalURL);
    await expect(page.getByRole('alert')).toHaveCount(0);
    const after = await read(request, frozen);
    expect({ ...after.account, checked_at: null }).toEqual({ ...state.account, checked_at: null });
    expect(after.comparison).toEqual(state.comparison);
    expect(after.valuations).toEqual(state.valuations);
    expect(violations).toEqual([]);
    expect(pageErrors).toEqual([]);
    expect(requests.filter((entry) => entry.path.startsWith('/api/')).length).toBeGreaterThan(0);
    await attachment(info, 'ui-proof', {
      contract: 'current-worker-ui-browser-proof/v1',
      project: info.project.name,
      manifest_sha256: hash(bytes),
      account_id: frozen.expected.strategy_account_id,
      comparison_report_id: frozen.expected.current.comparison_report_id,
      export_hashes: exports,
      client_width: clientWidth,
      layout_checked: true,
    });
    if (info.project.name === 'engineering-305')
      info.annotations.push({
        type: 'engineering',
        description: '305px engineering companion, not a real 320px classic-scrollbar viewport',
      });
    // Compare formatting helpers with the independent fixed values, not a new calculation.
    expect(money(state.comparison.summary.strategy.end_equity)).toBe('100,540.00');
    expect(quantity(state.account.positions[0].quantity)).toBe('300');
    expect(returnText(state.comparison.summary.strategy.period_return)).toBe('+0.54%');
    expect(stamp(state.valuation.as_of)).toContain('UTC');
  });
});
