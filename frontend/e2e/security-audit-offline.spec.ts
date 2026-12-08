import { createHash } from 'node:crypto';
import { readFile, readdir, writeFile } from 'node:fs/promises';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import {
  expect,
  test,
  type Locator,
  type Page,
  type Request,
  type TestInfo,
} from '@playwright/test';
import { ALERT_COVERAGE } from '../src/platform/alerts-api';
import { testAttention } from '../src/platform/alerts.test-support';
import { monitorFixture } from '../src/platform/incident-monitor.test-support';
import { auditPage, auditRecord } from '../src/platform/security-audit.test-support';
import type { SecurityAuditPage, SecurityAuditRecord } from '../src/platform/security-audit-api';
import { OFFLINE_ORIGIN } from './offline-origin';
import { scanFixture } from './scan-fixtures';

test.skip(
  process.env.LAICAI_SECURITY_AUDIT_E2E !== '1',
  'Explicit closed synthetic security-audit browser opt-in required',
);
test.use({ serviceWorkers: 'block' });
const DIST = fileURLToPath(new URL('../dist/', import.meta.url));
const TARGET = '/?page=market';
const AUDIT = '/api/v1/system/security-audit';
const FIXED = '2026-10-24T01:00:00.123456+00:00';
const PRIVATE = 'SYNTHETIC_PRIVATE_REQUEST_COOKIE_PASSWORD_CANARY';
const hash = (bytes: Buffer | string) => createHash('sha256').update(bytes).digest('hex');
const panel = (page: Page) => page.getByRole('region', { name: '本机安全记录', exact: true });

function canonical(value: unknown): string {
  if (Array.isArray(value)) return `[${value.map(canonical).join(',')}]`;
  if (value !== null && typeof value === 'object') {
    const item = value as Record<string, unknown>;
    return `{${Object.keys(item)
      .sort()
      .map((key) => `${JSON.stringify(key)}:${canonical(item[key])}`)
      .join(',')}}`;
  }
  return JSON.stringify(value);
}

// Independently hashed synthetic ledger; not copied or collected backend facts.
function ledgerPage(total = 23, from = total): SecurityAuditPage {
  const records: SecurityAuditRecord[] = [];
  for (let ordinal = 1; ordinal <= total; ordinal++) {
    const entry = auditRecord(ordinal);
    entry.previous_id = records.at(-1)?.id ?? null;
    entry.event.reason = (
      ['WRITE_HOST_REJECTED', 'CROSS_SITE_WRITE_REJECTED', 'WRITE_ORIGIN_REJECTED'] as const
    )[(ordinal - 1) % 3];
    const envelope = {
      contract: entry.contract,
      ordinal: entry.ordinal,
      previous_id: entry.previous_id,
      event: entry.event,
      recorded_at: entry.recorded_at,
    };
    entry.id = hash(canonical(envelope));
    records.push(entry);
  }
  return {
    ...auditPage(total, from),
    watermark: { ordinal: total, head_id: records.at(-1)?.id ?? null },
    items: records.slice(Math.max(0, from - 20), from).reverse(),
  };
}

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
  capture: string;
  size?: number;
  sha256?: string;
  body_file?: string;
};
type Scenario = 'ready' | '503' | '403' | 'invalid' | 'near-expiry' | 'empty' | 'one';

async function fixture(page: Page, info: TestInfo) {
  const assetHashes = new Map<string, string>([
    ['/', hash(await readFile(path.join(DIST, 'index.html')))],
  ]);
  for (const name of await readdir(path.join(DIST, 'assets'))) {
    expect(name).toMatch(/^[A-Za-z0-9_-][A-Za-z0-9._-]*$/);
    assetHashes.set(`/assets/${name}`, hash(await readFile(path.join(DIST, 'assets', name))));
  }
  const auditChunks = [...assetHashes.keys()].filter((name) =>
    /^\/assets\/SecurityAuditHistoryContent-[A-Za-z0-9_-]+\.js$/.test(name),
  );
  expect(auditChunks).toHaveLength(1);
  const plans: Plan[] = [],
    actual: Actual[] = [],
    rejected: string[] = [],
    errors: string[] = [],
    pending: Promise<void>[] = [];
  const requests = new Map<Request, Plan>();
  const assetRequests: string[] = [];
  const state: { first: Scenario; append: 'ready' | '503' } = { first: 'ready', append: 'ready' };
  page.on('pageerror', () => errors.push('pageerror'));
  page.on('response', (response) => {
    const url = new URL(response.url());
    if (url.origin !== OFFLINE_ORIGIN) return;
    const plan = requests.get(response.request()),
      expected = plan?.sha256 ?? assetHashes.get(url.pathname);
    if (!expected) return;
    const row: Actual = {
      id: plan?.id ?? null,
      path: url.pathname,
      status: response.status(),
      headers: response.headers(),
      capture: 'pending',
    };
    actual.push(row);
    if (!response.ok()) {
      row.capture = 'non_success_headers_only_not_collected';
      return;
    }
    pending.push(
      (async () => {
        try {
          const bytes = await response.body();
          row.size = bytes.length;
          row.sha256 = hash(bytes);
          row.capture = 'actual_body_saved_or_asset_hashed';
          expect(row.sha256).toBe(expected);
          expect(row.status).toBe(plan?.status ?? 200);
          if (plan) {
            row.body_file = `actual-response-${String(plan.id).padStart(3, '0')}.json`;
            await writeFile(info.outputPath(row.body_file), bytes, { flag: 'wx' });
          }
        } catch {
          row.capture = 'actual_body_failed';
          errors.push(`body:${row.path}`);
        }
      })(),
    );
  });
  await page.addInitScript(() => {
    localStorage.clear();
    sessionStorage.clear();
    sessionStorage.setItem('laicai.mode', '"demo"');
    // Native scrollbar reservation only. No fixed-width body/viewport substitution.
    const style = document.createElement('style');
    style.textContent = 'html{scrollbar-gutter:stable!important}';
    const install = () => document.documentElement.append(style);
    if (document.documentElement) install();
    else document.addEventListener('DOMContentLoaded', install, { once: true });
  });
  await page.routeWebSocket('**/*', (socket) => {
    rejected.push('WEBSOCKET');
    socket.close();
  });
  await page.route('**/*', async (route) => {
    const request = route.request(),
      url = new URL(request.url());
    const reject = async () => {
      rejected.push(`${request.method()} ${url.origin}${url.pathname}${url.search}`);
      await route.abort('blockedbyclient');
    };
    if (url.origin !== OFFLINE_ORIGIN || request.method() !== 'GET') return reject();
    if (!url.pathname.startsWith('/api/')) {
      if (
        !assetHashes.has(url.pathname) ||
        (url.pathname === '/' ? url.search !== '?page=market' : !!url.search)
      )
        return reject();
      assetRequests.push(url.pathname);
      return route.continue();
    }
    let body: unknown,
      status = 200,
      scenario = 'shell';
    if (
      url.pathname === '/api/v1/system/alerts' &&
      url.search === '?scope=fixture&status=active&limit=20'
    ) {
      body = {
        scope: 'fixture',
        checked_at: FIXED,
        coverage: [...ALERT_COVERAGE],
        counts: { active: 0, waiting: 0, recovered: 0, closed: 0 },
        attention: testAttention([]),
        filtered_count: 0,
        items: [],
        next_cursor: null,
      };
    } else if (url.pathname === '/api/v1/system/scans' && url.search === '?scope=fixture')
      body = scanFixture('fixture', FIXED);
    else if (url.pathname === '/api/v1/system/incident-monitor' && url.search === '?scope=fixture')
      body = monitorFixture('fixture', FIXED, 'disabled');
    else if (
      url.pathname === AUDIT &&
      ['?limit=20', '?limit=20&cursor=opaque_3'].includes(url.search)
    ) {
      const append = url.searchParams.has('cursor');
      scenario = append ? `append-${state.append}` : state.first;
      if (scenario === 'append-503' || scenario === '503') {
        status = 503;
        body = { detail: { code: 'SYNTHETIC_UNAVAILABLE', private: PRIVATE } };
      } else if (scenario === '403') {
        status = 403;
        body = { detail: { code: 'SYNTHETIC_FORBIDDEN', private: PRIVATE } };
      } else if (scenario === 'invalid') body = { ...ledgerPage(), private_request: PRIVATE };
      else {
        const value = ledgerPage(
          scenario === 'empty' ? 0 : scenario === 'one' ? 1 : 23,
          append ? 3 : scenario === 'empty' ? 0 : scenario === 'one' ? 1 : 23,
        );
        if (scenario === 'near-expiry') value.checked_at = '2026-10-24T01:14:59.123456+00:00';
        if (append) value.checked_at = '2026-10-24T01:00:01.123456+00:00';
        body = value;
      }
    } else return reject();
    const raw = JSON.stringify(body),
      plan = {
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
    plans,
    actual,
    assetRequests,
    auditChunks,
    auditReads: () => plans.filter((row) => row.path === AUDIT),
    async finish(completed: boolean, observations: unknown[], screenshots: unknown[]) {
      for (let prior = -1; prior !== pending.length; ) {
        prior = pending.length;
        await Promise.all(pending);
      }
      await writeFile(
        info.outputPath('closed-replay-proof.json'),
        JSON.stringify(
          {
            contract: 'security-audit-offline-browser/v1',
            evidence_kind: 'closed-synthetic-DTO-built-UI',
            normal_api_or_database_chain: false,
            source_or_worker_witness: false,
            independent_browser_record_hash_verification: false,
            accelerated_clock: false,
            synthetic_near_expiry_checked_at: '2026-10-24T01:14:59.123456+00:00',
            project: info.project.name,
            viewport: info.project.use.viewport,
            browser_version: page.context().browser()!.version(),
            assertions_completed: completed,
            plans,
            actual,
            current_dist_hashes: Object.fromEntries(assetHashes),
            audit_chunk: auditChunks[0],
            asset_requests: assetRequests,
            rejected,
            errors,
            observations,
            screenshots,
            verdict_authority: 'terminal Playwright runner result, not this proof',
          },
          null,
          2,
        ) + '\n',
        { flag: 'wx' },
      );
      expect(rejected).toEqual([]);
      expect(errors).toEqual([]);
      for (const plan of plans) {
        const received = actual.filter((row) => row.id === plan.id);
        expect(received).toHaveLength(1);
        expect(received[0].status).toBe(plan.status);
        expect(received[0].headers['cache-control']).toBe('no-store');
        expect(received[0].capture).toBe(
          plan.status === 200
            ? 'actual_body_saved_or_asset_hashed'
            : 'non_success_headers_only_not_collected',
        );
        if (plan.status === 200) {
          expect(received[0].sha256).toBe(plan.sha256);
          const bytes = await readFile(info.outputPath(received[0].body_file!));
          expect(bytes.length).toBe(received[0].size);
          expect(hash(bytes)).toBe(received[0].sha256);
        } else {
          expect(received[0].sha256).toBeUndefined();
          expect(received[0].body_file).toBeUndefined();
        }
      }
      expect(
        actual.some(
          (row) => row.path === '/' && row.capture === 'actual_body_saved_or_asset_hashed',
        ),
      ).toBe(true);
      expect(
        actual.some(
          (row) =>
            row.path === auditChunks[0] && row.capture === 'actual_body_saved_or_asset_hashed',
        ),
      ).toBe(true);
    },
  };
}

async function belowHeader(target: Locator) {
  await target.evaluate((node) => {
    const bottom = document.querySelector('.site-header')!.getBoundingClientRect().bottom;
    scrollTo({
      top: scrollY + node.getBoundingClientRect().top - bottom - 12,
      behavior: 'instant',
    });
  });
  await target
    .page()
    .evaluate(
      () =>
        new Promise<void>((resolve) =>
          requestAnimationFrame(() => requestAnimationFrame(() => resolve())),
        ),
    );
}

async function geometry(page: Page) {
  const result = await panel(page).evaluate((root) => {
    const width = document.documentElement.clientWidth;
    const nodes = [
      ...root.querySelectorAll('button, summary, p, strong, span, dt, dd, code, time'),
    ].filter((node) => {
      const rect = node.getBoundingClientRect();
      return rect.width > 0 && rect.height > 0;
    });
    return {
      inner_width: innerWidth,
      client_width: width,
      gutter: innerWidth - width,
      scroll_width: document.documentElement.scrollWidth,
      scrollbar_gutter: getComputedStyle(document.documentElement).scrollbarGutter,
      root_scroll_height: document.documentElement.scrollHeight,
      viewport_height: innerHeight,
      nested_scrollers: [...root.querySelectorAll('*')]
        .filter(
          (node) =>
            ['auto', 'scroll'].includes(getComputedStyle(node).overflowY) &&
            node.scrollHeight > node.clientHeight + 1,
        )
        .map((node) => node.tagName),
      rectangles: nodes.map((node) => {
        const rect = node.getBoundingClientRect(),
          range = document.createRange();
        range.selectNodeContents(node);
        return {
          tag: node.tagName,
          text: node.textContent,
          left: rect.left,
          right: rect.right,
          height: rect.height,
          client_width: node.clientWidth,
          scroll_width: node.scrollWidth,
          font_size: getComputedStyle(node).fontSize,
          text_rects: [...range.getClientRects()].map((line) => ({
            left: line.left,
            right: line.right,
          })),
        };
      }),
    };
  });
  expect(result.scroll_width).toBeLessThanOrEqual(result.client_width);
  expect(result.nested_scrollers).toEqual([]);
  expect(result.root_scroll_height).toBeGreaterThan(result.viewport_height);
  for (const rect of result.rectangles) {
    expect(rect.left).toBeGreaterThanOrEqual(-1);
    expect(rect.right).toBeLessThanOrEqual(result.client_width + 1);
    if (rect.client_width > 0) expect(rect.scroll_width).toBeLessThanOrEqual(rect.client_width + 1);
    if (['BUTTON', 'SUMMARY'].includes(rect.tag)) expect(rect.height).toBeGreaterThanOrEqual(44);
    for (const line of rect.text_rects) {
      expect(line.left).toBeGreaterThanOrEqual(-1);
      expect(line.right).toBeLessThanOrEqual(result.client_width + 1);
    }
  }
  if (page.viewportSize()!.width === 320) {
    expect(result.inner_width).toBe(320);
    expect(result.client_width).toBeLessThan(320);
    expect(result.client_width).toBeGreaterThanOrEqual(300);
    expect(result.gutter).toBeGreaterThan(0);
  }
  return result;
}

async function capture(
  page: Page,
  info: TestInfo,
  name: string,
  target?: Locator,
  fullPage = false,
) {
  const file = `${name}.png`,
    output = info.outputPath(file);
  const bytes = target
    ? await target.screenshot({ path: output, animations: 'disabled' })
    : await page.screenshot({ path: output, fullPage, animations: 'disabled' });
  await info.attach(name, { path: output, contentType: 'image/png' });
  return { file, bytes: bytes.length, sha256: hash(bytes) };
}

test('settings-only audit preserves same-page evidence, fixed20 pagination, private boundaries and explicit expiry reread', async ({
  page,
}, info) => {
  const value = await fixture(page, info),
    observations: unknown[] = [],
    screenshots: unknown[] = [];
  let completed = false;
  const audit = panel(page),
    rows = audit.locator('.security-audit-record');
  const refresh = () => audit.getByRole('button', { name: '重新读取', exact: true }).click();
  try {
    await page.goto(TARGET, { waitUntil: 'domcontentloaded' });
    await expect(page.getByRole('button', { name: '预览设置', exact: true })).toBeVisible();
    expect(value.auditReads()).toHaveLength(0);
    expect(value.assetRequests).not.toContain(value.auditChunks[0]);
    await page.getByRole('button', { name: '预览设置', exact: true }).click();
    await expect(audit.getByRole('button', { name: '本机安全记录', exact: true })).toHaveAttribute(
      'aria-expanded',
      'false',
    );
    expect(value.auditReads()).toHaveLength(0);
    expect(value.assetRequests).not.toContain(value.auditChunks[0]);
    observations.push({ stage: 'settings-folded', geometry: await geometry(page) });
    screenshots.push(await capture(page, info, '01-settings-folded'));
    await audit.getByRole('button', { name: '本机安全记录', exact: true }).click();
    await expect(audit.getByRole('status')).toHaveText('已读取 20 条，尚有更早记录');
    await expect(rows).toHaveCount(20);
    expect(value.auditReads()).toHaveLength(1);
    await belowHeader(audit);
    observations.push({ stage: 'first20-compact', geometry: await geometry(page) });
    screenshots.push(await capture(page, info, '02-first20-compact'));
    value.state.append = '503';
    await audit.getByRole('button', { name: '加载更早记录', exact: true }).click();
    await expect(audit.getByRole('alert')).toContainText('加载更早记录未获确认');
    await expect(rows).toHaveCount(20);
    await expect(audit.getByRole('status')).toContainText('后续记录尚未确认');
    await belowHeader(audit.getByRole('alert'));
    observations.push({ stage: 'append503-retained', geometry: await geometry(page) });
    screenshots.push(await capture(page, info, '03-append503-retained'));
    value.state.append = 'ready';
    await audit.getByRole('button', { name: '重试加载更早记录', exact: true }).click();
    await expect(audit.getByRole('status')).toHaveText('已读取 23 条，已到本次快照起点');
    await expect(rows).toHaveCount(23);
    await expect(audit.getByRole('button', { name: /加载更早记录/ })).toHaveCount(0);
    const expected = [...ledgerPage().items, ...ledgerPage(23, 3).items];
    for (let index = 0; index < expected.length; index++) {
      const row = rows.nth(index),
        record = expected[index];
      await row.getByText('查看记录依据', { exact: true }).click();
      await expect(row.getByText(record.id, { exact: true })).toBeVisible();
      await expect(row.getByText(record.event.occurrence_id, { exact: true })).toBeVisible();
      await expect(row).toContainText('未识别的请求（未认证身份）');
      await expect(row).toContainText('未读取业务对象，版本不适用');
      await expect(
        row.getByText(record.previous_id ?? '无（首条记录）', { exact: true }),
      ).toBeVisible();
    }
    await audit.getByText('本次读取依据', { exact: true }).click();
    await expect(audit).toContainText('不代表全历史独立认证');
    await expect(audit).toContainText('不等同于判定攻击');
    observations.push({ stage: 'all23-fully-expanded', geometry: await geometry(page) });
    screenshots.push(await capture(page, info, '04-expanded-first-record', rows.first()));
    screenshots.push(await capture(page, info, '05-all23-expanded-full-page', undefined, true));
    screenshots.push(
      await capture(
        page,
        info,
        '06-expanded-tail-and-snapshot',
        audit.locator('.security-audit-evidence'),
      ),
    );
    expect(value.auditReads().map((row) => row.query)).toEqual([
      '?limit=20',
      '?limit=20&cursor=opaque_3',
      '?limit=20&cursor=opaque_3',
    ]);
    value.state.first = '503';
    await refresh();
    await expect(audit.getByRole('alert')).toHaveText(
      '本机安全记录尚未确认，不能据此判断没有记录。',
    );
    await expect(rows).toHaveCount(0);
    await expect(audit.locator('.security-audit-evidence')).toHaveCount(0);
    await belowHeader(audit);
    observations.push({ stage: 'reread503-withdrawn', geometry: await geometry(page) });
    screenshots.push(await capture(page, info, '07-reread503-unconfirmed'));
    value.state.first = 'one';
    await refresh();
    await expect(rows).toHaveCount(1);
    value.state.first = 'invalid';
    await refresh();
    await expect(audit.getByRole('alert')).toContainText('未通过协议核对');
    await expect(rows).toHaveCount(0);
    observations.push({ stage: 'invalid-withdrawn', geometry: await geometry(page) });
    value.state.first = 'ready';
    await refresh();
    await expect(rows).toHaveCount(20);
    value.state.first = '403';
    await refresh();
    await expect(audit.getByRole('alert')).toContainText('当前不允许读取');
    await expect(rows).toHaveCount(0);
    observations.push({ stage: 'forbidden-withdrawn', geometry: await geometry(page) });
    value.state.first = 'near-expiry';
    await refresh();
    await expect(rows).toHaveCount(20);
    const beforeExpiry = value.auditReads().length;
    await expect(audit.getByRole('alert')).toContainText('本次读取已过期');
    await expect(rows).toHaveCount(0);
    expect(value.auditReads()).toHaveLength(beforeExpiry);
    await belowHeader(audit);
    observations.push({
      stage: 'original-deadline-expired-no-poll',
      geometry: await geometry(page),
    });
    screenshots.push(await capture(page, info, '08-expired-explicit-reread'));
    value.state.first = 'empty';
    await refresh();
    await expect(audit).toContainText('本次快照内没有安全记录；不代表没有风险');
    await expect(rows).toHaveCount(0);
    observations.push({ stage: 'verified-empty-not-risk-free', geometry: await geometry(page) });
    screenshots.push(await capture(page, info, '09-empty-not-risk-free'));
    await expect(page.getByText(PRIVATE, { exact: false })).toHaveCount(0);
    await audit.getByRole('button', { name: '本机安全记录', exact: true }).click();
    value.state.first = 'ready';
    const beforeReopen = value.auditReads().length;
    await audit.getByRole('button', { name: '本机安全记录', exact: true }).click();
    await expect(rows).toHaveCount(20);
    expect(value.auditReads()).toHaveLength(beforeReopen + 1);
    expect(value.auditReads().at(-1)!.query).toBe('?limit=20');
    expect(value.assetRequests.filter((name) => name === value.auditChunks[0])).toHaveLength(1);
    expect(new URL(page.url()).pathname + new URL(page.url()).search).toBe(TARGET);
    expect(new URL(page.url()).hash).toBe('');
    completed = true;
  } finally {
    await value.finish(completed, observations, screenshots);
  }
});
