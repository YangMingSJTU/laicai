import fs from 'node:fs/promises';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { expect, test, type APIRequestContext } from '@playwright/test';
import { parseAccount, type AccountDetail } from '../src/execution/accounts-api';
import { parseDecisions, type DecisionHistory } from '../src/execution/decisions-api';
import { captureComparisonViewport } from './comparison-screenshots';

// Retained real HTTP/PG TEST facts, never real-security performance or approval.
// This suite neither creates accounts nor supplies prices, fixtures or process clocks.
const root = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '../..');
const origin = 'http://127.0.0.1:8036';
const database = 'laicai_test_decision_receipts_accepted20261011';
const enabled =
  process.env.LAICAI_DECISION_RECEIPTS_READONLY_E2E === '1' &&
  process.env.LAICAI_E2E_DATABASE_ISOLATED === '1';
type Item = {
  kind: 'target_met' | 'submitted' | 'below_lot';
  account_id: string;
  release_id: string;
  instrument_id: string;
  revision: number;
  state_hash: string;
  receipt_ids: string[];
};
type Manifest = {
  contract: 'decision-receipts-test-acceptance/v1';
  database: string;
  data_mode: 'fixture';
  historical_fixture_clock: true;
  worker_started: false;
  api_origin: string;
  items: Item[];
};
let manifest: Manifest;
const accounts = new Map<string, AccountDetail>();
const histories = new Map<string, DecisionHistory>();
function isolation() {
  const url = new URL(process.env.LAICAI_DECISION_RECEIPTS_DATABASE_URL ?? '');
  if (
    !['postgresql:', 'postgresql+psycopg:'].includes(url.protocol) ||
    url.hostname !== '127.0.0.1' ||
    url.port !== '15432' ||
    url.pathname !== `/${database}` ||
    url.search ||
    url.hash
  )
    throw new Error('Exact isolated decision receipt database required; this suite never seeds');
}
async function json(request: APIRequestContext, endpoint: string) {
  const response = await request.get(endpoint);
  expect(response.ok(), endpoint.split('?')[0]).toBe(true);
  expect(response.headers()['cache-control']).toBe('no-store');
  return response.json();
}
const accountPath = (item: Item) => `/api/v1/simulations/accounts/${item.account_id}`;
test.describe('已消费决策真实服务只读验收（TEST 工程事实）', () => {
  test.skip(!enabled, 'Requires explicit decision receipts and isolated database flags');
  test.beforeAll(async ({ request }) => {
    isolation();
    manifest = JSON.parse(
      await fs.readFile(
        path.join(root, 'artifacts/decision-receipts-manifest-20261011.json'),
        'utf-8',
      ),
    ) as Manifest;
    expect(manifest).toMatchObject({
      contract: 'decision-receipts-test-acceptance/v1',
      database,
      data_mode: 'fixture',
      historical_fixture_clock: true,
      worker_started: false,
      api_origin: origin,
    });
    expect(manifest.items.map((item) => item.kind).sort()).toEqual([
      'below_lot',
      'submitted',
      'target_met',
    ]);
    for (const item of manifest.items) {
      const account = parseAccount(
        await json(request, `${accountPath(item)}?scope=fixture`),
        'fixture',
        item.account_id,
      );
      expect(account).toMatchObject({
        revision: item.revision,
        state_hash: item.state_hash,
        instrument_id: item.instrument_id,
      });
      const history = parseDecisions(
        await json(request, `${accountPath(item)}/decisions?scope=fixture&limit=10`),
        account,
        'fixture',
      );
      expect(history.current_schedule?.status).toBe('waiting');
      expect(history.watermarks.account_revision).toBe(item.revision);
      if (item.kind === 'target_met') {
        expect(history.items).toHaveLength(3);
        expect(history.watermarks.receipt_sequence).toBe(3);
        expect(new Set(history.items.map((record) => record.account_revision))).toEqual(
          new Set([item.revision]),
        );
        expect(history.items.map((record) => record.id).sort()).toEqual(
          item.receipt_ids.slice().sort(),
        );
        expect(
          history.items.every(
            (record) =>
              record.kind === 'no_trade' &&
              record.reason_code === 'TARGET_ALREADY_MET' &&
              record.order_id === null &&
              /^0(?:\.0+)?$/.test(record.source.target_weight),
          ),
        ).toBe(true);
        expect(account.orders).toHaveLength(0);
        expect(account.frozen_cash).toBe('0');
      } else if (item.kind === 'below_lot') {
        expect(history.items).toHaveLength(1);
        expect(history.items[0]).toMatchObject({
          kind: 'no_trade',
          reason_code: 'BELOW_LOT_SIZE',
          order_id: null,
        });
        expect(account.orders).toHaveLength(0);
        expect(account.frozen_cash).toBe('0');
      } else {
        expect(history.items).toHaveLength(1);
        expect(history.items[0]).toMatchObject({
          kind: 'submitted',
          order_id: account.orders[0].id,
          reason_code: null,
        });
        expect(account.frozen_cash).toBe('90000');
      }
      accounts.set(item.kind, account);
      histories.set(item.kind, history);
    }
  });
  for (const viewport of [
    { width: 1440, height: 900 },
    { width: 1024, height: 768 },
    { width: 390, height: 844 },
  ]) {
    test(`completed result, frozen evidence and same-page layout ${viewport.width}`, async ({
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
      for (const item of manifest.items) {
        const source = histories.get(item.kind)!;
        await page.goto(`/?page=simulation&simulation_scope=fixture&account=${item.account_id}`);
        await expect(page.getByText('TEST 隔离验收账户 · 合成数据', { exact: true })).toBeVisible();
        const panel = page.getByRole('region', { name: '决策活动', exact: true });
        const latest = panel.getByRole('article', { name: '最近完成决策' });
        await expect(
          latest.getByRole('heading', {
            name: item.kind === 'submitted' ? '已提交订单' : '本次无需下单',
            exact: true,
          }),
        ).toBeVisible();
        await expect(
          latest.getByText(
            item.kind === 'target_met'
              ? '目标仓位已满足'
              : item.kind === 'below_lot'
                ? '不足最小交易单位'
                : '已生成并提交订单，尚不代表成交',
            { exact: true },
          ),
        ).toBeVisible();
        await expect(panel.getByText('等待后台检查', { exact: true })).toBeVisible();
        await expect(latest.getByText('实际消费时间', { exact: true })).toBeVisible();
        await expect(panel.getByText(/不代表后台持续在线/)).toBeVisible();
        await expect(panel.getByRole('alert')).toHaveCount(0);
        if (item.kind === 'target_met')
          await captureComparisonViewport(
            page,
            panel,
            path.join(root, `docs/assets/decision-receipts-core-${viewport.width}.png`),
          );
        const beforeUrl = page.url();
        await latest.getByText('展开本次消费依据', { exact: true }).click();
        await expect(
          latest.getByText(source.items[0].source.observation_id, { exact: true }),
        ).toBeVisible();
        await expect(
          latest.getByText(source.items[0].source.registered_observation!.id, { exact: true }),
        ).toBeVisible();
        await expect(
          latest.getByText(source.items[0].source.registered_observation!.contract_hash, {
            exact: true,
          }),
        ).toBeVisible();
        await expect(latest.getByRole('link')).toHaveCount(0);
        expect(page.url()).toBe(beforeUrl);
        if (item.kind === 'target_met') {
          await captureComparisonViewport(
            page,
            latest.locator('.da-evidence'),
            path.join(root, `docs/assets/decision-receipts-source-${viewport.width}.png`),
          );
          await panel.getByText('展开已完成决策历史 · 已读取 3 条', { exact: true }).click();
          await expect(panel.locator('.da-records > li')).toHaveCount(3);
        }
        expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(
          true,
        );
        const accountAfter = parseAccount(
          await json(request, `${accountPath(item)}?scope=fixture`),
          'fixture',
          item.account_id,
        );
        const historyAfter = parseDecisions(
          await json(request, `${accountPath(item)}/decisions?scope=fixture&limit=10`),
          accountAfter,
          'fixture',
        );
        expect(historyAfter.items).toEqual(source.items);
        expect(historyAfter.watermarks).toEqual(source.watermarks);
        const beforeAccount = accounts.get(item.kind)!;
        for (const field of [
          'revision',
          'cash',
          'frozen_cash',
          'available_cash',
          'state_hash',
          'orders',
          'events',
        ] as const)
          expect(accountAfter[field]).toEqual(beforeAccount[field]);
      }
      expect(errors).toEqual([]);
      expect(requests.length).toBeGreaterThan(0);
      expect(
        requests.every((request) => request.method === 'GET' && request.origin === origin),
      ).toBe(true);
    });
  }
});
