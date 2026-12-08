/** Closed synthetic DTO replay against explicitly selected built assets, never normal API/PG proof. */
import { createHash } from 'node:crypto';
import { readFile, readdir, writeFile } from 'node:fs/promises';
import path from 'node:path';
import { expect, test, type Page, type Request, type TestInfo } from '@playwright/test';
import { operationPage } from '../src/platform/operation-audit.test-support';
import type { OperationAuditKind, OperationAuditScope } from '../src/platform/operation-audit-api';

test.skip(
  process.env.LAICAI_OPERATION_AUDIT_OFFLINE_E2E !== '1',
  'Explicit isolated synthetic built-UI opt-in required',
);
const ORIGIN = process.env.LAICAI_OPERATION_AUDIT_ORIGIN ?? 'http://127.0.0.1:4174';
const DIST = process.env.LAICAI_OPERATION_AUDIT_DIST ?? '';
const TARGET = '/?page=market';
const AUDIT = '/api/v1/system/operation-audit';
const hash = (value: Buffer | string) => createHash('sha256').update(value).digest('hex');
const panel = (page: Page) => page.getByRole('region', { name: '操作记录', exact: true });
type Planned = { id: number; path: string; query: string; status: number; sha256: string };
type Received = {
  path: string;
  query: string;
  planned_id: number | null;
  status: number;
  headers: { name: string; value: string }[];
  capture: string;
  sha256?: string;
  bytes?: number;
  file?: string;
};

async function replay(page: Page, info: TestInfo) {
  const expectedAssets = new Map<string, string>([
    ['/', hash(await readFile(path.join(DIST, 'index.html')))],
  ]);
  for (const name of await readdir(path.join(DIST, 'assets')))
    expectedAssets.set(`/assets/${name}`, hash(await readFile(path.join(DIST, 'assets', name))));
  const chunks = [...expectedAssets.keys()].filter((name) =>
    /^\/assets\/OperationAuditHistory-[A-Za-z0-9_-]+\.js$/.test(name),
  );
  expect(chunks).toHaveLength(1);
  const plans: Planned[] = [],
    received: Received[] = [],
    assetRequests: string[] = [];
  const rejected: string[] = [],
    failures: string[] = [],
    pending: Promise<void>[] = [];
  const requests = new Map<Request, Planned>();
  page.on('pageerror', () => failures.push('pageerror'));
  page.on('requestfailed', (request) =>
    failures.push(`requestfailed:${new URL(request.url()).pathname}`),
  );
  page.on('response', (response) => {
    const url = new URL(response.url()),
      plan = requests.get(response.request());
    const expected = plan?.sha256 ?? expectedAssets.get(url.pathname);
    if (url.origin !== ORIGIN || !expected) return;
    const row: Received = {
      path: url.pathname,
      query: url.search,
      planned_id: plan?.id ?? null,
      status: response.status(),
      headers: [],
      capture: 'pending',
    };
    received.push(row);
    pending.push(
      (async () => {
        try {
          row.headers = await response.headersArray();
          expect(row.status).toBe(plan?.status ?? 200);
          const bytes = await response.body();
          row.sha256 = hash(bytes);
          row.bytes = bytes.length;
          row.file = `received-${String(received.indexOf(row) + 1).padStart(3, '0')}.body`;
          await writeFile(info.outputPath(row.file), bytes, { flag: 'wx' });
          row.capture = 'actual_received_body_saved';
          expect(row.sha256).toBe(expected);
        } catch {
          row.capture = 'actual_body_failed';
          failures.push(`body:${url.pathname}`);
        }
      })(),
    );
  });
  await page.addInitScript(() => {
    localStorage.clear();
    sessionStorage.clear();
    sessionStorage.setItem('laicai.mode', '"demo"');
    Reflect.set(window, '__operationAuditDocument', crypto.randomUUID());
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
    if (url.origin !== ORIGIN || request.method() !== 'GET') return reject();
    if (!url.pathname.startsWith('/api/')) {
      if (
        !expectedAssets.has(url.pathname) ||
        (url.pathname === '/' ? url.search !== '?page=market' : !!url.search)
      )
        return reject();
      assetRequests.push(url.pathname);
      await route.continue();
      return;
    }
    let body: unknown,
      status = 200;
    if (url.pathname === AUDIT) {
      const scope = url.searchParams.get('scope'),
        kind = url.searchParams.get('kind');
      const cursor = url.searchParams.get('cursor');
      if (
        !['real', 'fixture'].includes(scope ?? '') ||
        !['all', 'strategy', 'account'].includes(kind ?? '') ||
        url.searchParams.get('limit') !== '20' ||
        url.search !==
          `?scope=${scope}&kind=${kind}&limit=20${cursor ? `&cursor=${cursor}` : ''}` ||
        (cursor !== null && cursor !== `closed_cursor_${scope}_${kind}_20`)
      )
        return reject();
      body = operationPage(
        22,
        cursor ? 20 : 0,
        scope as OperationAuditScope,
        kind as OperationAuditKind,
      );
    } else if (
      (url.pathname === '/api/v1/system/alerts' &&
        url.search === '?scope=fixture&status=active&limit=20') ||
      (['/api/v1/system/scans', '/api/v1/system/incident-monitor'].includes(url.pathname) &&
        url.search === '?scope=fixture')
    ) {
      // Surrounding DEMO attention is deliberately unavailable, never financial or Worker proof.
      status = 503;
      body = { detail: { code: 'CLOSED_SYNTHETIC_SHELL_UNAVAILABLE' } };
    } else return reject();
    const raw = JSON.stringify(body),
      plan = {
        id: plans.length + 1,
        path: url.pathname,
        query: url.search,
        status,
        sha256: hash(raw),
      };
    plans.push(plan);
    requests.set(request, plan);
    await route.fulfill({
      status,
      contentType: 'application/json',
      headers: { 'Cache-Control': 'no-store', 'X-Content-Type-Options': 'nosniff' },
      body: raw,
    });
  });
  return {
    assetRequests,
    chunk: chunks[0],
    auditReads: () => plans.filter((row) => row.path === AUDIT),
    async finish(completed: boolean, geometry: unknown[], screenshots: unknown[]) {
      for (let count = -1; count !== pending.length; ) {
        count = pending.length;
        await Promise.all(pending);
      }
      const documentIdentity = await page.evaluate(() =>
        Reflect.get(window, '__operationAuditDocument'),
      );
      await writeFile(
        info.outputPath('closed-operation-audit-proof.json'),
        JSON.stringify(
          {
            contract: 'operation-audit-offline-browser/v1',
            evidence_kind: 'closed-synthetic-DTO-built-UI',
            normal_api_or_database_chain: false,
            source_or_worker_witness: false,
            clock_override: false,
            service_workers: 'blocked',
            document_identity: documentIdentity,
            project: info.project.name,
            browser: page.context().browser()!.version(),
            completed,
            expected_asset_hashes: Object.fromEntries(expectedAssets),
            lazy_chunk: chunks[0],
            planned_responses: plans,
            actual_received: received,
            asset_requests: assetRequests,
            rejected,
            failures,
            geometry,
            screenshots,
            verdict_authority: 'original Playwright terminal exit',
          },
          null,
          2,
        ) + '\n',
        { flag: 'wx' },
      );
      expect(rejected).toEqual([]);
      expect(failures).toEqual([]);
      for (const plan of plans) {
        const rows = received.filter((row) => row.planned_id === plan.id);
        expect(rows).toHaveLength(1);
        expect(rows[0].status).toBe(plan.status);
        expect(rows[0].capture).toBe('actual_received_body_saved');
        expect(rows[0].sha256).toBe(plan.sha256);
        expect(
          rows[0].headers.find((header) => header.name.toLowerCase() === 'cache-control')?.value,
        ).toBe('no-store');
        expect(
          rows[0].headers.find((header) => header.name.toLowerCase() === 'x-content-type-options')
            ?.value,
        ).toBe('nosniff');
      }
      for (const row of received) {
        expect(row.capture).toBe('actual_received_body_saved');
        const bytes = await readFile(info.outputPath(row.file!));
        expect(hash(bytes)).toBe(row.sha256);
        expect(bytes.length).toBe(row.bytes);
      }
      for (const target of ['/', chunks[0]])
        expect(received.some((row) => row.path === target)).toBe(true);
      expect(documentIdentity).toMatch(/^[0-9a-f-]{36}$/);
    },
  };
}

async function geometry(page: Page) {
  const result = await panel(page).evaluate((root) => {
    const width = document.documentElement.clientWidth;
    const nodes = [
      ...root.querySelectorAll('button, select, summary, p, strong, span, dt, dd, code, time'),
    ].filter((node) => {
      const rect = node.getBoundingClientRect();
      return rect.width > 0 && rect.height > 0;
    });
    return {
      client_width: width,
      inner_width: innerWidth,
      scroll_width: document.documentElement.scrollWidth,
      rectangles: nodes.map((node) => {
        const rect = node.getBoundingClientRect(),
          range = document.createRange();
        range.selectNodeContents(node);
        return {
          tag: node.tagName,
          text: node.textContent,
          left: rect.left,
          right: rect.right,
          width: rect.width,
          height: rect.height,
          client_width: node.clientWidth,
          scroll_width: node.scrollWidth,
          text_rectangles: [...range.getClientRects()].map((line) => ({
            left: line.left,
            right: line.right,
          })),
        };
      }),
    };
  });
  expect(result.scroll_width).toBeLessThanOrEqual(result.client_width);
  for (const rect of result.rectangles) {
    expect(rect.left).toBeGreaterThanOrEqual(-1);
    expect(rect.right).toBeLessThanOrEqual(result.client_width + 1);
    if (rect.client_width) expect(rect.scroll_width).toBeLessThanOrEqual(rect.client_width + 1);
    if (['BUTTON', 'SELECT', 'SUMMARY'].includes(rect.tag)) {
      expect(rect.height).toBeGreaterThanOrEqual(44);
      expect(rect.width).toBeGreaterThanOrEqual(44);
    }
    for (const text of rect.text_rectangles) {
      expect(text.left).toBeGreaterThanOrEqual(-1);
      expect(text.right).toBeLessThanOrEqual(result.client_width + 1);
    }
  }
  if (page.viewportSize()!.width === 320) {
    expect(result.inner_width).toBe(320);
    expect(result.client_width).toBeLessThanOrEqual(320);
    expect(result.client_width).toBeGreaterThanOrEqual(300);
  }
  return result;
}

test('explicit lazy operation audit reads22 same-page with independent scope/filter and expanded geometry', async ({
  page,
}, info) => {
  const replayed = await replay(page, info),
    measurements: unknown[] = [],
    screenshots: unknown[] = [];
  let completed = false;
  try {
    await page.goto(TARGET, { waitUntil: 'domcontentloaded' });
    await expect(page.getByRole('button', { name: '预览设置', exact: true })).toBeVisible();
    expect(replayed.auditReads()).toHaveLength(0);
    expect(replayed.assetRequests).not.toContain(replayed.chunk);
    await page.getByRole('button', { name: '预览设置', exact: true }).click();
    const toggle = page.getByRole('button', { name: '操作记录', exact: true });
    await expect(toggle).toHaveAttribute('aria-expanded', 'false');
    expect(replayed.auditReads()).toHaveLength(0);
    expect(replayed.assetRequests).not.toContain(replayed.chunk);
    await toggle.click();
    const audit = panel(page),
      rows = audit.locator('.operation-audit-record');
    await expect(rows).toHaveCount(20);
    expect(replayed.auditReads()).toHaveLength(1);
    const more = audit.locator('[data-operation-audit-append="history"]');
    await expect(more).toHaveText('再读取 20 条操作');
    await more.focus();
    await more.click();
    await expect(rows).toHaveCount(22);
    await expect(more).toHaveText('已读完本批操作记录');
    await expect(more).toBeFocused();
    await rows.first().getByText('查看前后版本与来源', { exact: true }).click();
    await expect(rows.first()).toContainText('未记录可核对的前版本；不推断为零');
    await audit.getByText('本次读取依据', { exact: true }).click();
    measurements.push({ stage: 'real22-expanded', result: await geometry(page) });
    const scope = audit.getByRole('combobox', { name: /^记录范围/ });
    const kind = audit.getByRole('combobox', { name: /^操作对象/ });
    await expect(scope).toHaveCount(1);
    await expect(kind).toHaveCount(1);
    await scope.selectOption('fixture');
    await expect(rows).toHaveCount(20);
    await expect(audit).toHaveAttribute('data-operation-audit-scope', 'fixture');
    await kind.selectOption('account');
    await expect(rows).toHaveCount(11);
    await expect(rows.first()).toContainText('登记账户启用或恢复');
    measurements.push({ stage: 'fixture-account11', result: await geometry(page) });
    await kind.selectOption('strategy');
    await expect(rows).toHaveCount(11);
    await kind.selectOption('all');
    await expect(rows).toHaveCount(20);
    const count = replayed.auditReads().length;
    await toggle.click();
    await expect(audit).toHaveCount(0);
    await toggle.click();
    await expect(rows).toHaveCount(20);
    expect(replayed.auditReads()).toHaveLength(count + 1);
    expect(replayed.auditReads().at(-1)!.query).toBe('?scope=real&kind=all&limit=20');
    expect(replayed.assetRequests.filter((name) => name === replayed.chunk)).toHaveLength(1);
    await rows.first().getByText('查看前后版本与来源', { exact: true }).click();
    await audit.getByText('本次读取依据', { exact: true }).click();
    await audit.evaluate((node) => {
      const header = document.querySelector('.site-header')!.getBoundingClientRect().bottom;
      scrollTo({
        top: scrollY + node.getBoundingClientRect().top - header - 8,
        behavior: 'instant',
      });
    });
    measurements.push({ stage: 'fresh-reopen-expanded', result: await geometry(page) });
    for (const [name, fullPage] of [
      ['expanded-viewport', false],
      ['expanded-full-page', true],
    ] as const) {
      const file = `${name}.png`,
        bytes = await page.screenshot({
          path: info.outputPath(file),
          fullPage,
          animations: 'disabled',
        });
      screenshots.push({ file, bytes: bytes.length, sha256: hash(bytes) });
    }
    expect(new URL(page.url()).pathname + new URL(page.url()).search).toBe(TARGET);
    expect(new URL(page.url()).hash).toBe('');
    completed = true;
  } finally {
    await replayed.finish(completed, measurements, screenshots);
  }
});
