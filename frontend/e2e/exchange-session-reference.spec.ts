import { createHash } from 'node:crypto';
import { readFile, readdir, writeFile } from 'node:fs/promises';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { expect, test, type Page, type Request, type TestInfo } from '@playwright/test';
import { accountList } from '../src/execution/accounts.test-support';
import {
  exchangeSessionReferenceFixture,
  SESSION_REFERENCE_ETF,
  SESSION_REFERENCE_STOCK,
} from '../src/execution/exchange-session-reference.test-support';
import { readinessFixture } from '../src/execution/readiness.test-support';
import { sourceInventoryFixture } from '../src/execution/source-inventory.test-support';
import { ALERT_COVERAGE } from '../src/platform/alerts-api';
import { testAttention } from '../src/platform/alerts.test-support';
import { monitorFixture } from '../src/platform/incident-monitor.test-support';
import { OFFLINE_ORIGIN } from './offline-origin';
import { scanFixture } from './scan-fixtures';

test.skip(
  process.env.LAICAI_EXCHANGE_SESSION_REFERENCE_E2E !== '1',
  'Explicit closed synthetic exchange session reference browser opt-in required',
);
const DIST = fileURLToPath(new URL('../dist/', import.meta.url));
const TARGET = '/?page=simulation';
const REFERENCE = '/api/v1/simulations/session-reference';
const hash = (value: Buffer | string) => createHash('sha256').update(value).digest('hex');
type Scenario = 'ready' | 'empty' | 'invalid' | '503' | '403';
type Plan = {
  id: number;
  path: string;
  query: string;
  status: number;
  scenario: string;
  sha256: string;
};
type Actual = {
  id: number | null;
  path: string;
  status: number;
  headers: Record<string, string>;
  capture: 'pending' | 'actual_body_saved' | 'actual_body_failed';
  size?: number;
  sha256?: string;
  body_file?: string;
};

async function fixture(page: Page, info: TestInfo) {
  const assets = new Map<string, string>([
    ['/', hash(await readFile(path.join(DIST, 'index.html')))],
  ]);
  for (const name of await readdir(path.join(DIST, 'assets')))
    assets.set(`/assets/${name}`, hash(await readFile(path.join(DIST, 'assets', name))));
  const plans: Plan[] = [],
    actual: Actual[] = [],
    errors: string[] = [],
    rejected: string[] = [],
    pending: Promise<void>[] = [];
  const requests = new Map<Request, Plan>();
  const state: { scenario: Scenario } = { scenario: 'ready' };
  page.on('pageerror', () => errors.push('pageerror'));
  page.on('response', (response) => {
    const url = new URL(response.url());
    if (url.origin !== OFFLINE_ORIGIN) return;
    const plan = requests.get(response.request());
    const expected = plan?.sha256 ?? assets.get(url.pathname);
    if (!expected) return;
    const row: Actual = {
      id: plan?.id ?? null,
      path: url.pathname,
      status: response.status(),
      headers: response.headers(),
      capture: 'pending',
    };
    actual.push(row);
    const index = actual.length;
    pending.push(
      (async () => {
        try {
          const bytes = await response.body();
          row.size = bytes.length;
          row.sha256 = hash(bytes);
          row.body_file = `actual-${String(index).padStart(3, '0')}.${plan ? 'json' : 'bin'}`;
          await writeFile(info.outputPath(row.body_file), bytes, { flag: 'wx' });
          row.capture = 'actual_body_saved';
          expect(row.sha256).toBe(expected);
          expect(row.status).toBe(plan?.status ?? 200);
        } catch {
          row.capture = 'actual_body_failed';
          errors.push(`body:${url.pathname}`);
        }
      })(),
    );
  });
  await page.addInitScript(() => {
    localStorage.clear();
    sessionStorage.clear();
    sessionStorage.setItem('laicai.mode', '"real"');
    const style = document.createElement('style');
    style.textContent = 'html{scrollbar-gutter:stable!important}';
    if (document.documentElement) document.documentElement.append(style);
    else
      document.addEventListener('DOMContentLoaded', () => document.documentElement.append(style), {
        once: true,
      });
  });
  await page.routeWebSocket('**/*', (socket) => {
    rejected.push('WEBSOCKET');
    socket.close();
  });
  await page.route('**/*', async (route) => {
    const request = route.request();
    const url = new URL(request.url());
    const reject = async () => {
      rejected.push(`${request.method()} ${url.origin}${url.pathname}${url.search}`);
      await route.abort('blockedbyclient');
    };
    if (request.method() !== 'GET' || url.origin !== OFFLINE_ORIGIN) return reject();
    if (!url.pathname.startsWith('/api/')) {
      if (
        !assets.has(url.pathname) ||
        (url.pathname === '/' ? url.search !== '?page=simulation' : !!url.search)
      )
        return reject();
      return route.continue();
    }
    const now = new Date().toISOString();
    const instrument = [SESSION_REFERENCE_ETF, SESSION_REFERENCE_STOCK].find(
      (item) => item.id === url.searchParams.get('instrument_id'),
    );
    let body: unknown,
      status = 200,
      scenario = 'shell';
    if (url.pathname === '/api/v1/instruments' && url.search === '')
      body = {
        items: [SESSION_REFERENCE_ETF, SESSION_REFERENCE_STOCK],
        catalog_source: 'registered_catalog',
      };
    else if (
      url.pathname === '/api/v1/simulations/accounts' &&
      url.search === '?scope=real&include_archived=false&limit=50'
    )
      body = accountList([], 'real');
    else if (
      url.pathname === '/api/v1/system/alerts' &&
      url.search === '?scope=real&status=active&limit=20'
    )
      body = {
        scope: 'real',
        checked_at: now,
        coverage: [...ALERT_COVERAGE],
        counts: { active: 0, waiting: 0, recovered: 0, closed: 0 },
        attention: testAttention([]),
        filtered_count: 0,
        items: [],
        next_cursor: null,
      };
    else if (url.pathname === '/api/v1/system/scans' && url.search === '?scope=real')
      body = scanFixture('real', now);
    else if (url.pathname === '/api/v1/system/incident-monitor' && url.search === '?scope=real')
      body = monitorFixture('real', now, 'disabled');
    else if (instrument && url.search === `?instrument_id=${encodeURIComponent(instrument.id)}`) {
      if (url.pathname === '/api/v1/simulations/readiness') body = readinessFixture(instrument);
      else if (url.pathname === '/api/v1/simulations/sources')
        body = sourceInventoryFixture(instrument);
      else if (url.pathname === REFERENCE) {
        scenario = state.scenario;
        if (scenario === '503' || scenario === '403') {
          status = Number(scenario);
          body = { detail: { code: 'SYNTHETIC_UNAVAILABLE', private: 'CLOSED_SYNTHETIC_CANARY' } };
        } else {
          const value = exchangeSessionReferenceFixture(instrument);
          if (scenario === 'empty') value.reference = null;
          if (scenario === 'invalid') value.reference!.simulation_enabled = true as false;
          body = value;
        }
      } else return reject();
    } else return reject();
    const raw = JSON.stringify(body);
    const plan: Plan = {
      id: plans.length + 1,
      path: url.pathname,
      query: url.search,
      status,
      scenario,
      sha256: hash(raw),
    };
    plans.push(plan);
    requests.set(request, plan);
    await route.fulfill({
      status,
      contentType: 'application/json',
      headers: { 'Cache-Control': 'no-store' },
      body: raw,
    });
  });
  return {
    state,
    reads: () => plans.filter((entry) => entry.path === REFERENCE),
    async finish(completed: boolean, observations: unknown[], screenshots: unknown[]) {
      for (let prior = -1; prior !== pending.length; ) {
        prior = pending.length;
        await Promise.all(pending);
      }
      await writeFile(
        info.outputPath('closed-replay-proof.json'),
        JSON.stringify(
          {
            contract: 'exchange-session-reference-offline-browser/v1',
            evidence_kind: 'closed-synthetic-DTO-built-UI',
            normal_api_database_or_source_chain: false,
            worker_or_financial_permission_witness: false,
            project: info.project.name,
            viewport: info.project.use.viewport,
            browser_version: page.context().browser()!.version(),
            assertions_completed: completed,
            verdict_authority: 'terminal Playwright runner result, not this proof',
            plans,
            actual,
            current_dist_hashes: Object.fromEntries(assets),
            errors,
            rejected,
            observations,
            screenshots,
          },
          null,
          2,
        ) + '\n',
        { flag: 'wx' },
      );
      if (!completed) return;
      expect(errors).toEqual([]);
      expect(rejected).toEqual([]);
      for (const plan of plans) {
        const received = actual.filter((row) => row.id === plan.id);
        expect(received).toHaveLength(1);
        expect(received[0].status).toBe(plan.status);
        expect(received[0].headers['cache-control']).toBe('no-store');
        expect(received[0].capture).toBe('actual_body_saved');
        expect(received[0].sha256).toBe(plan.sha256);
      }
      expect(actual.some((row) => row.path === '/' && row.capture === 'actual_body_saved')).toBe(
        true,
      );
      expect(
        actual.some(
          (row) =>
            /\/assets\/SimulationWorkspace-.*\.js$/.test(row.path) &&
            row.capture === 'actual_body_saved',
        ),
      ).toBe(true);
    },
  };
}

async function geometry(page: Page) {
  const result = await page.locator('.esr-reference').evaluate((root) => {
    const width = document.documentElement.clientWidth;
    const elements = [...root.querySelectorAll('summary, button, p, dt, dd, a')].filter((node) =>
      node.checkVisibility(),
    );
    const overflows: string[] = [];
    const controls: { text: string; height: number }[] = [];
    for (const node of elements) {
      const rect = node.getBoundingClientRect();
      if (rect.left < -0.5 || rect.right > width + 0.5)
        overflows.push(node.textContent!.slice(0, 60));
      const walker = document.createTreeWalker(node, NodeFilter.SHOW_TEXT);
      for (let text = walker.nextNode(); text; text = walker.nextNode()) {
        const range = document.createRange();
        range.selectNodeContents(text);
        if (
          [...range.getClientRects()].some((item) => item.left < -0.5 || item.right > width + 0.5)
        )
          overflows.push(text.textContent!.slice(0, 60));
      }
      if (node.matches('summary, button'))
        controls.push({ text: node.textContent!.trim(), height: rect.height });
    }
    return {
      inner_width: innerWidth,
      client_width: width,
      gutter: innerWidth - width,
      scroll_width: document.documentElement.scrollWidth,
      overflows,
      controls,
    };
  });
  expect(result.scroll_width).toBeLessThanOrEqual(result.client_width);
  expect(result.overflows).toEqual([]);
  for (const control of result.controls) expect(control.height).toBeGreaterThanOrEqual(44);
  return result;
}

test('independent regular-session evidence opens only on explicit same-page intent', async ({
  page,
}, info) => {
  const service = await fixture(page, info);
  const observations: unknown[] = [],
    screenshots: unknown[] = [];
  let completed = false;
  const capture = async (name: string) => {
    await page.locator('.esr-reference').evaluate((node) => {
      const header = document.querySelector('.site-header')!.getBoundingClientRect().bottom;
      scrollTo({
        top: scrollY + node.getBoundingClientRect().top - header - 12,
        behavior: 'instant',
      });
    });
    const png = await page.screenshot({ path: info.outputPath(`${name}.png`), fullPage: true });
    screenshots.push({ name: `${name}.png`, sha256: hash(png), bytes: png.length });
  };
  try {
    await page.goto(TARGET);
    await expect(page.getByText('日线行情 183 条 · 交易日历 242 条')).toBeVisible();
    await expect(page.getByText('0 / 4 项数据前置通过')).toBeVisible();
    expect(service.reads()).toHaveLength(0);
    await page.getByText('展开来源库存明细').click();
    await expect(page.getByText('查看交易所常规时段参考')).toBeVisible();
    expect(service.reads()).toHaveLength(0);
    const disclosure = page.getByText('查看交易所常规时段参考');
    await disclosure.click();
    await expect(page.getByText('上交所常规竞价时段')).toBeVisible();
    expect(service.reads()).toHaveLength(1);
    for (const text of ['09:15–09:25', '09:30–11:30', '13:00–14:57', '14:57–15:00'])
      await expect(page.getByText(text, { exact: true })).toBeVisible();
    await expect(page.getByText(/北京时间 · 2026-07-06 起适用/)).toBeVisible();
    await expect(page.getByText(/全年计划天数，不表示全年均使用7月6日起的规则/)).toBeVisible();
    await expect(page.getByText(/不是实际开盘记录/)).toBeVisible();
    observations.push({
      stage: 'ready',
      geometry: await geometry(page),
      reference_reads: service.reads().length,
    });
    await capture('ready');
    await page.getByText('查看4份官方原件与记录').click();
    await expect(page.locator('.esr-sources a')).toHaveCount(4);
    observations.push({ stage: 'evidence', geometry: await geometry(page) });
    await capture('evidence');
    await disclosure.click();
    expect(service.reads()).toHaveLength(1);
    await disclosure.click();
    await expect(page.getByText('上交所常规竞价时段')).toBeVisible();
    expect(service.reads()).toHaveLength(2);
    for (const scenario of ['503', 'ready', '403', 'ready', 'invalid', 'empty'] as const) {
      service.state.scenario = scenario;
      await page.getByRole('button', { name: '重新读取时段参考' }).click();
      if (scenario === 'ready') await expect(page.getByText('上交所常规竞价时段')).toBeVisible();
      else {
        await expect(page.getByText('09:15–09:25', { exact: true })).toHaveCount(0);
        if (scenario === 'empty') await expect(page.getByText(/尚未保存已核验/)).toBeVisible();
        else await expect(page.locator('.esr-reference [role="alert"]')).toBeVisible();
      }
      await expect(page.getByText('0 / 4 项数据前置通过')).toBeVisible();
      expect(await page.getByText('CLOSED_SYNTHETIC_CANARY', { exact: false }).count()).toBe(0);
      observations.push({
        stage: scenario,
        geometry: await geometry(page),
        reference_reads: service.reads().length,
      });
      if (scenario === 'invalid') await capture('invalid');
    }
    expect(service.reads()).toHaveLength(8);
    await page.getByText('展开来源库存明细').click();
    await page.getByText('展开来源库存明细').click();
    await expect(page.getByText('查看交易所常规时段参考')).toBeVisible();
    expect(service.reads()).toHaveLength(8);
    expect(await page.locator('.esr-body').count()).toBe(0);
    await page.getByRole('combobox', { name: '核验品种' }).selectOption(SESSION_REFERENCE_STOCK.id);
    await expect(page.getByText('日线行情 183 条 · 交易日历 242 条')).toBeVisible();
    await page.getByText('展开来源库存明细').click();
    expect(service.reads()).toHaveLength(8);
    service.state.scenario = 'ready';
    await page.getByText('查看交易所常规时段参考').click();
    await expect(page.getByText('上交所常规竞价时段')).toBeVisible();
    expect(service.reads()).toHaveLength(9);
    expect(service.reads().at(-1)!.query).toBe('?instrument_id=XSHG%3A600519');
    observations.push({ stage: 'stock', geometry: await geometry(page) });
    completed = true;
  } finally {
    await service.finish(completed, observations, screenshots);
  }
});
