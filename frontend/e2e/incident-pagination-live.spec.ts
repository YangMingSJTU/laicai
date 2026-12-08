import { createHash } from 'node:crypto';
import fs from 'node:fs/promises';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import {
  expect,
  test,
  type Locator,
  type Page,
  type Request,
  type Response,
} from '@playwright/test';
import { EXPECTED_API_SCHEMA, parseApiRuntime, type ApiRuntime } from '../src/platform/api-runtime';
import {
  parseIncidentPage,
  parseIncidentRow,
  type IncidentPage,
  type IncidentRow,
} from '../src/platform/incident-api';
import {
  parseTimelinePage,
  type TimelineEntry,
  type TimelinePage,
} from '../src/platform/incident-timeline-api';
import {
  CHECKED,
  acknowledged,
  hashId,
  incident,
  page as incidentFixturePage,
} from '../src/platform/incident-api.test-support';
import { timelineEntries } from '../src/platform/incident-timeline.test-support';

const enabled =
  process.env.LAICAI_INCIDENT_PAGINATION_LIVE_E2E === '1' &&
  process.env.LAICAI_E2E_DATABASE_ISOLATED === '1';
// Static opt-in precedes page setup and every ignored-manifest read.
test.skip(!enabled, 'Explicit owned current incident-pagination service opt-ins required');
test.use({ serviceWorkers: 'block' });
const origin = 'http://127.0.0.1:8046';
const repository = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '../..');
const incidentsPath = '/api/v1/system/incidents',
  runtimePath = '/api/v1/runtime';
const hex = /^[a-f0-9]{64}$/,
  MAX_BYTES = 4 * 1024 * 1024;
const hash = (value: Buffer | string) => createHash('sha256').update(value).digest('hex');
const micros = (value: string) =>
  BigInt(Date.parse(value)) * 1000n +
  BigInt((value.match(/\.(\d+)/)?.[1] ?? '').padEnd(6, '0').slice(3));
const keys = (value: object, names: string[]) =>
  expect(Object.keys(value).sort()).toEqual([...names].sort());
const object = (value: unknown): value is Record<string, unknown> =>
  typeof value === 'object' && value !== null && !Array.isArray(value);
type Manifest = {
  contract: 'incident-pagination-live/v1';
  api_origin: typeof origin;
  created_at: string;
  runtime: ApiRuntime;
  assets: Record<string, string>;
  incidents: IncidentPage;
  target: IncidentRow;
  expected: {
    incident_count: number;
    incident_ids: string[];
    target_event_count: number;
    target_event_ids: string[];
  };
};
function validateManifest(value: unknown): Manifest {
  expect(object(value)).toBe(true);
  const wire = value as Manifest;
  keys(wire, [
    'contract',
    'api_origin',
    'created_at',
    'runtime',
    'assets',
    'incidents',
    'target',
    'expected',
  ]);
  expect(wire.contract).toBe('incident-pagination-live/v1');
  expect(wire.api_origin).toBe(origin);
  expect(parseApiRuntime(wire.runtime)).toEqual(wire.runtime);
  expect(wire.runtime.schema_revision).toBe(EXPECTED_API_SCHEMA);
  parseApiRuntime({ ...wire.runtime, started_at: wire.created_at });
  expect(micros(wire.runtime.started_at)).toBeLessThanOrEqual(micros(wire.created_at));
  const first = parseIncidentPage(wire.incidents, 'fixture', 'all');
  expect(micros(first.checked_at)).toBeLessThanOrEqual(micros(wire.created_at));
  const target = parseIncidentRow(wire.target, 'fixture', first.checked_at);
  expect(target.binding.source_scope).toBe('fixture');
  expect(target.binding.source_key).toBe('market_research');
  expect(target.binding.instrument_id).toMatch(/^TEST:/);
  expect(target.acknowledgement).not.toBeNull();
  expect(first.items).toHaveLength(20);
  expect(first.next_cursor).not.toBeNull();
  expect(first.items.some((row) => row.incident_id === target.incident_id)).toBe(false);
  expect(object(wire.expected)).toBe(true);
  keys(wire.expected, ['incident_count', 'incident_ids', 'target_event_count', 'target_event_ids']);
  for (const [count, ids] of [
    [wire.expected.incident_count, wire.expected.incident_ids],
    [wire.expected.target_event_count, wire.expected.target_event_ids],
  ] as const) {
    expect(Number.isSafeInteger(count)).toBe(true);
    expect(count).toBeGreaterThan(20);
    expect(count).toBeLessThanOrEqual(80);
    expect(Array.isArray(ids)).toBe(true);
    expect(ids).toHaveLength(count);
    expect(new Set(ids).size).toBe(count);
    for (const id of ids) expect(id).toMatch(hex);
  }
  expect(wire.expected.incident_count).toBe(first.filtered_count);
  expect(wire.expected.incident_ids.slice(0, 20)).toEqual(
    first.items.map((row) => row.incident_id),
  );
  expect(wire.expected.incident_ids.indexOf(target.incident_id)).toBeGreaterThanOrEqual(20);
  expect(wire.expected.target_event_count).toBe(target.version);
  expect(wire.expected.target_event_ids[0]).toBe(target.event_id);
  expect(object(wire.assets)).toBe(true);
  expect(Object.keys(wire.assets).length).toBeGreaterThan(0);
  expect(Object.keys(wire.assets).length).toBeLessThanOrEqual(128);
  expect(wire.assets['index.html']).toMatch(hex);
  for (const [name, digest] of Object.entries(wire.assets)) {
    expect(name).toMatch(/^(?:index\.html|assets\/[A-Za-z0-9_-][A-Za-z0-9._-]*)$/);
    expect(name).not.toContain('..');
    expect(digest).toMatch(hex);
  }
  return wire;
}
function exactQuery(url: URL, expected: Record<string, string>) {
  return (
    [...url.searchParams].length === Object.keys(expected).length &&
    Object.entries(expected).every(
      ([key, value]) =>
        url.searchParams.getAll(key).length === 1 && url.searchParams.get(key) === value,
    )
  );
}
function allowedApi(
  url: URL,
  wire: Manifest,
  listCursors: Set<string>,
  timelineCursors: Set<string>,
  watermark: number | null,
) {
  if (url.pathname === runtimePath) return exactQuery(url, {});
  if (['/api/v1/system/scans', '/api/v1/system/incident-monitor'].includes(url.pathname))
    return exactQuery(url, { scope: 'fixture' });
  if (url.pathname === '/api/v1/system/alerts')
    return exactQuery(url, { scope: 'fixture', status: 'active', limit: '20' });
  const cursor = url.searchParams.get('cursor');
  if (url.pathname === incidentsPath) {
    const status = url.searchParams.get('status');
    return (
      (status === 'all' || status === 'unacknowledged') &&
      (cursor === null || (status === 'all' && listCursors.has(cursor))) &&
      exactQuery(url, {
        scope: 'fixture',
        status,
        limit: '20',
        ...(cursor === null ? {} : { cursor }),
      })
    );
  }
  if (url.pathname === `${incidentsPath}/${wire.target.incident_id}/events` && watermark !== null)
    return (
      (cursor === null || timelineCursors.has(cursor)) &&
      exactQuery(url, {
        scope: 'fixture',
        head_event_id: wire.target.event_id,
        watermark: String(watermark),
        limit: '20',
        ...(cursor === null ? {} : { cursor }),
      })
    );
  return false;
}

// Explicit, pure test-support validation only. No artifact input, browser, socket or source IO.
if (process.env.LAICAI_INCIDENT_PAGINATION_VALIDATE_ONLY === '1') {
  const old = timelineEntries(22),
    target = acknowledged(old[0].record),
    others = Array.from({ length: 21 }, (_, i) => incident(i + 1));
  const all = incidentFixturePage([...others, target]),
    first = { ...all, items: others.slice(0, 20), next_cursor: 'cGFnZS0y' };
  const wire = validateManifest({
    contract: 'incident-pagination-live/v1',
    api_origin: origin,
    created_at: CHECKED,
    runtime: {
      contract: 'local-runtime/v2',
      schema_revision: EXPECTED_API_SCHEMA,
      source_fingerprint: 'a'.repeat(64),
      database_target_fingerprint: 'b'.repeat(64),
      access_policy_fingerprint: 'd'.repeat(64),
      api_instance_id: '10000000-0000-4000-8000-000000000001',
      started_at: '2026-10-16T07:00:00Z',
      scope: 'api_process',
    },
    assets: { 'index.html': 'c'.repeat(64) },
    incidents: first,
    target,
    expected: {
      incident_count: all.filtered_count,
      incident_ids: [...others, target].map((row) => row.incident_id),
      target_event_count: target.version,
      target_event_ids: [target.event_id, ...old.map((row) => row.record.event_id)],
    },
  });
  const tail = { ...all, items: [others[20], target] };
  parseIncidentPage(tail, 'fixture', 'all', {
    first,
    cursor: first.next_cursor,
    previous: first.items.at(-1)!,
    seenIds: first.items.map((row) => row.incident_id),
  });
  const events: TimelineEntry[] = [
    {
      sequence: old[0].sequence + 1,
      event_type: 'acknowledged',
      previous_event_id: old[0].record.event_id,
      record: target,
    },
    ...old,
  ];
  const head: TimelinePage = {
    scope: 'fixture',
    incident_id: target.incident_id,
    head_event_id: target.event_id,
    checked_at: CHECKED,
    watermark: first.watermark,
    total_events: target.version,
    items: events.slice(0, 20),
    next_cursor: 'dGltZWxpbmUtMg',
  };
  parseTimelinePage(head, 'fixture', target, first.watermark);
  parseTimelinePage(
    { ...head, items: events.slice(20), next_cursor: null },
    'fixture',
    target,
    first.watermark,
    {
      first: head,
      cursor: head.next_cursor!,
      previous: head.items.at(-1)!,
      seenEventIds: head.items.map((entry) => entry.record.event_id),
      loadedEntries: head.items,
    },
  );
  const list = new Set(['cGFnZS0y']),
    timeline = new Set(['dGltZWxpbmUtMg']);
  expect(
    allowedApi(
      new URL(`${incidentsPath}?scope=fixture&status=all&limit=20&cursor=cGFnZS0y`, origin),
      wire,
      list,
      timeline,
      100,
    ),
  ).toBe(true);
  for (const query of [
    'scope=real&status=all&limit=20',
    'scope=fixture&scope=fixture&status=all&limit=20',
    'scope=fixture&status=all&limit=1',
    'scope=fixture&status=all&limit=20&cursor=dW5rbm93bg',
    'scope=fixture&status=all&limit=20&extra=1',
  ])
    expect(
      allowedApi(new URL(`${incidentsPath}?${query}`, origin), wire, list, timeline, 100),
    ).toBe(false);
  expect(
    allowedApi(
      new URL(
        `${incidentsPath}/${hashId(77)}/events?scope=fixture&head_event_id=${target.event_id}&watermark=100&limit=20`,
        origin,
      ),
      wire,
      list,
      timeline,
      100,
    ),
  ).toBe(false);
  expect(() =>
    validateManifest({
      ...wire,
      expected: {
        ...wire.expected,
        incident_ids: [...wire.expected.incident_ids.slice(0, -1), wire.expected.incident_ids[0]],
      },
    }),
  ).toThrow();
}

type Http = {
  path: string;
  query: string;
  status: number;
  requested_at: string;
  received_at: string;
  headers: { cache_control: string | null; content_type: string | null };
  sha256: string | null;
  raw_base64: string | null;
  body: unknown;
};
type RequestProof = { method: string; path: string; query: string; status: number | null };
async function body(response: Response) {
  expect(response.status()).toBe(200);
  expect(response.headers()['cache-control']).toMatch(/(?:^|,)\s*no-store\s*(?:,|$)/i);
  expect(response.headers()['content-type']).toMatch(/^application\/json(?:;|$)/i);
  const raw = await response.body();
  expect(raw.length).toBeLessThanOrEqual(MAX_BYTES);
  return JSON.parse(raw.toString('utf8')) as unknown;
}
async function geometry(page: Page, subject: Locator, name: string) {
  const result = await subject.evaluate((root) => {
    const width = document.documentElement.clientWidth,
      bad: string[] = [];
    for (const node of root.querySelectorAll<HTMLElement>(
      'button, summary, h4, h5, dt, dd, code, p, time',
    )) {
      if (!node.getClientRects().length) continue;
      const rect = node.getBoundingClientRect();
      if (
        rect.left < -1 ||
        rect.right > width + 1 ||
        (node.clientWidth > 0 && node.scrollWidth > node.clientWidth + 1)
      )
        bad.push(node.tagName);
      const text = document.createRange();
      text.selectNodeContents(node);
      for (const line of text.getClientRects())
        if (line.left < -1 || line.right > width + 1) bad.push(`${node.tagName}:text`);
    }
    return { client_width: width, scroll_width: document.documentElement.scrollWidth, bad };
  });
  expect(result.scroll_width).toBeLessThanOrEqual(result.client_width + 1);
  expect(result.bad).toEqual([]);
  return { name, ...result };
}

test('actual normal API pages TEST incidents and the acknowledged source timeline through the fixed twenty boundary', async ({
  page,
}, info) => {
  const filename = process.env.LAICAI_INCIDENT_PAGINATION_BROWSER_MANIFEST!;
  expect(
    path.isAbsolute(filename) &&
      path.resolve(filename).startsWith(path.join(repository, 'artifacts') + path.sep),
  ).toBe(true);
  expect((await fs.stat(filename)).size).toBeLessThanOrEqual(MAX_BYTES);
  const raw = await fs.readFile(filename),
    manifestHash = hash(raw);
  expect(manifestHash).toBe(process.env.LAICAI_INCIDENT_PAGINATION_BROWSER_MANIFEST_SHA256);
  const wire = validateManifest(JSON.parse(raw.toString('utf8'))),
    started = new Date().toISOString();
  expect(micros(wire.created_at)).toBeLessThanOrEqual(micros(started));
  const requests: RequestProof[] = [],
    http: Http[] = [],
    tasks: Promise<void>[] = [],
    errors: string[] = [],
    rejected: string[] = [],
    downloads: { path: string; sha256: string; size: number }[] = [],
    shots: { name: string; sha256: string; width: number; height: number }[] = [],
    layout: Awaited<ReturnType<typeof geometry>>[] = [];
  const requested = new WeakMap<Request, { proof: RequestProof; at: string }>();
  const listCursors = new Set<string>(),
    timelineCursors = new Set<string>();
  let watermark: number | null = null,
    runtime: ApiRuntime | null = null,
    completed = false;
  const incidentPages: IncidentPage[] = [],
    timelinePages: TimelinePage[] = [];
  page.on('pageerror', () => errors.push('PAGE_ERROR'));
  page.on('request', (request) => {
    const url = new URL(request.url()),
      proof = {
        method: request.method(),
        path: url.pathname,
        query: url.search,
        status: null as number | null,
      };
    requests.push(proof);
    requested.set(request, { proof, at: new Date().toISOString() });
  });
  page.on('response', (response) => {
    const request = requested.get(response.request());
    if (request) request.proof.status = response.status();
    const url = new URL(response.url()),
      asset = url.pathname === '/' ? 'index.html' : url.pathname.slice(1);
    if (url.origin !== origin) return;
    if (Object.hasOwn(wire.assets, asset))
      tasks.push(
        (async () => {
          try {
            expect(response.status()).toBe(200);
            const bytes = await response.body();
            expect(hash(bytes)).toBe(wire.assets[asset]);
            downloads.push({ path: url.pathname, sha256: hash(bytes), size: bytes.length });
          } catch {
            errors.push(`ASSET_READ_FAILED:${url.pathname}`);
          }
        })(),
      );
    else if (url.pathname.startsWith('/api/')) {
      const entry: Http = {
        path: url.pathname,
        query: url.search,
        status: response.status(),
        requested_at: request?.at ?? '',
        received_at: new Date().toISOString(),
        headers: {
          cache_control: response.headers()['cache-control'] ?? null,
          content_type: response.headers()['content-type'] ?? null,
        },
        sha256: null,
        raw_base64: null,
        body: null,
      };
      http.push(entry);
      // Never wait on an unsuccessful body or substitute a planned response.
      if (response.status() !== 200) {
        errors.push(`HTTP_STATUS:${url.pathname}:${response.status()}`);
        return;
      }
      tasks.push(
        (async () => {
          try {
            const bytes = await response.body();
            expect(bytes.length).toBeLessThanOrEqual(MAX_BYTES);
            expect(entry.headers.cache_control).toMatch(/(?:^|,)\s*no-store\s*(?:,|$)/i);
            expect(entry.headers.content_type).toMatch(/^application\/json(?:;|$)/i);
            entry.body = JSON.parse(bytes.toString('utf8'));
            entry.sha256 = hash(bytes);
            entry.raw_base64 = bytes.toString('base64');
            entry.received_at = new Date().toISOString();
          } catch {
            errors.push(`BODY_READ_FAILED:${url.pathname}`);
          }
        })(),
      );
    }
  });
  await page.routeWebSocket('**/*', (socket) => {
    rejected.push('WEBSOCKET');
    socket.close();
  });
  await page.route('**/*', async (route) => {
    const request = route.request(),
      url = new URL(request.url()),
      asset = url.pathname === '/' ? 'index.html' : url.pathname.slice(1);
    const allowed =
      url.origin === origin &&
      ['GET', 'HEAD'].includes(request.method()) &&
      (url.pathname.startsWith('/api/')
        ? allowedApi(url, wire, listCursors, timelineCursors, watermark)
        : Object.hasOwn(wire.assets, asset) &&
          (url.pathname === '/' ? exactQuery(url, { page: 'market' }) : exactQuery(url, {})));
    if (!allowed) {
      rejected.push(`${request.method()} ${url.pathname}${url.search}`);
      await route.abort('blockedbyclient');
    } else await route.continue();
  });
  // TEST reminder scope follows the existing explicit DEMO mode. No API body or clock is replaced.
  await page.addInitScript(() => {
    sessionStorage.clear();
    localStorage.clear();
    sessionStorage.setItem('laicai.mode', '"demo"');
  });
  const responseFor = (path: string, params: Record<string, string>) =>
    page.waitForResponse((response) => {
      const url = new URL(response.url());
      return url.origin === origin && url.pathname === path && exactQuery(url, params);
    });
  const capture = async (name: string, subject: Locator) => {
    await subject.evaluate((element) => {
      element.scrollIntoView({ block: 'start', behavior: 'instant' });
      scrollBy(
        0,
        -(document.querySelector('.site-header')?.getBoundingClientRect().bottom ?? 0) - 12,
      );
    });
    await page.evaluate(
      () =>
        new Promise<void>((resolve) =>
          requestAnimationFrame(() => requestAnimationFrame(() => resolve())),
        ),
    );
    layout.push(
      await geometry(page, page.getByRole('region', { name: '异常记录与知悉', exact: true }), name),
    );
    const bytes = await page.screenshot({ path: info.outputPath(name), animations: 'disabled' });
    shots.push({
      name,
      sha256: hash(bytes),
      width: bytes.readUInt32BE(16),
      height: bytes.readUInt32BE(20),
    });
  };
  try {
    await page.goto('/?page=market', { waitUntil: 'domcontentloaded' });
    await expect(page.getByText('视觉预览 · 演示数据', { exact: true })).toBeVisible();
    expect(requests.filter((request) => request.path === incidentsPath)).toHaveLength(0);
    await page.getByRole('button', { name: '预览设置', exact: true }).click();
    const diagnostic = page.getByRole('region', { name: 'API连接诊断', exact: true });
    const runtimeResponse = responseFor(runtimePath, {});
    await diagnostic.getByRole('button', { name: '核对API版本', exact: true }).click();
    runtime = parseApiRuntime(await body(await runtimeResponse));
    expect(runtime).toEqual(wire.runtime);
    await expect(diagnostic.getByRole('status')).toHaveText('API结构版本一致');
    await page.getByRole('button', { name: '预览设置', exact: true }).click();
    await page.getByRole('button', { name: /^运行提醒/ }).click();
    const panel = page.getByRole('region', { name: '后台任务提醒', exact: true });
    await expect(
      panel.getByText('当前为 TEST 合成任务范围，不代表真实市场运行。', { exact: true }),
    ).toBeVisible();
    const initialResponse = responseFor(incidentsPath, {
      scope: 'fixture',
      status: 'unacknowledged',
      limit: '20',
    });
    await panel.getByRole('button', { name: '异常记录与知悉', exact: true }).click();
    const initial = parseIncidentPage(
      await body(await initialResponse),
      'fixture',
      'unacknowledged',
    );
    const history = panel.getByRole('region', { name: '异常记录与知悉', exact: true }),
      records = history.locator('.incident-record');
    const target = records.filter({
      has: page.getByText(wire.target.incident_id, { exact: true }),
    });
    await expect(records).toHaveCount(initial.items.length);
    await expect(target).toHaveCount(0);
    const allResponse = responseFor(incidentsPath, {
      scope: 'fixture',
      status: 'all',
      limit: '20',
    });
    await history.getByRole('button', { name: '全部异常记录', exact: true }).click();
    const first = parseIncidentPage(await body(await allResponse), 'fixture', 'all');
    incidentPages.push(first);
    watermark = first.watermark;
    expect(first.items).toEqual(wire.incidents.items);
    expect(first.counts).toEqual(wire.incidents.counts);
    expect(first.watermark).toBe(wire.incidents.watermark);
    expect(first.filtered_count).toBe(wire.expected.incident_count);
    await expect(records).toHaveCount(20);
    await expect(target).toHaveCount(0);
    await expect(history.locator('.incident-pagination')).toContainText(
      `已显示 20 / ${first.filtered_count} 条`,
    );
    await capture('list-first-twenty.png', history.locator('.incident-pagination'));
    const allItems = [...first.items];
    let previous = first;
    while (previous.next_cursor) {
      expect(incidentPages.length).toBeLessThan(4);
      const cursor = previous.next_cursor;
      listCursors.add(cursor);
      const nextResponse = responseFor(incidentsPath, {
        scope: 'fixture',
        status: 'all',
        limit: '20',
        cursor,
      });
      await history.getByRole('button', { name: '再加载 20 条异常记录', exact: true }).click();
      const next = parseIncidentPage(await body(await nextResponse), 'fixture', 'all', {
        first,
        cursor,
        previous: allItems.at(-1)!,
        seenIds: allItems.map((row) => row.incident_id),
      });
      incidentPages.push(next);
      allItems.push(...next.items);
      previous = next;
      await expect(records).toHaveCount(allItems.length);
    }
    expect(allItems.map((row) => row.incident_id)).toEqual(wire.expected.incident_ids);
    expect(allItems).toHaveLength(wire.expected.incident_count);
    expect(allItems.find((row) => row.incident_id === wire.target.incident_id)).toEqual(
      wire.target,
    );
    await expect(
      history.getByRole('button', { name: '再加载 20 条异常记录', exact: true }),
    ).toHaveCount(0);
    const displayed = await records.evaluateAll((nodes) =>
      nodes.map((node) => {
        const fields = node.querySelector(':scope > details > dl')!;
        const read = (label: string) =>
          [...fields.children]
            .find((field) => field.querySelector(':scope > dt')?.textContent?.trim() === label)
            ?.querySelector(':scope > dd code')
            ?.textContent?.trim();
        return { incident_id: read('异常记录'), event_id: read('当前事件') };
      }),
    );
    expect(displayed).toEqual(
      allItems.map((row) => ({ incident_id: row.incident_id, event_id: row.event_id })),
    );
    await expect(target).toHaveCount(1);
    await expect(target.getByText('已知悉此版本', { exact: true })).toBeVisible();
    await expect(target.getByText('已知悉；不表示问题恢复。', { exact: true })).toBeVisible();
    const evidence = target.locator(':scope > details.incident-evidence');
    await evidence.locator(':scope > summary').click();
    for (const [label, value] of [
      ['异常记录', wire.target.incident_id],
      ['当前事件', wire.target.event_id],
      ['原来源记录', wire.target.binding.source_id],
    ] as const) {
      const field = evidence
        .locator('dl > div')
        .filter({ has: page.getByText(label, { exact: true }) });
      await expect(field).toHaveCount(1);
      await expect(field.locator('dd')).toHaveText(value);
    }
    await capture('acknowledged-target-evidence.png', evidence);
    const timelinePath = `${incidentsPath}/${wire.target.incident_id}/events`,
      params = {
        scope: 'fixture',
        head_event_id: wire.target.event_id,
        watermark: String(first.watermark),
        limit: '20',
      };
    const timelineResponse = responseFor(timelinePath, params);
    await target.getByRole('button', { name: '查看此记录的变化历史', exact: true }).click();
    const timelineFirst = parseTimelinePage(
      await body(await timelineResponse),
      'fixture',
      wire.target,
      first.watermark,
    );
    timelinePages.push(timelineFirst);
    expect(timelineFirst.items).toHaveLength(20);
    expect(timelineFirst.next_cursor).not.toBeNull();
    expect(timelineFirst.total_events).toBe(wire.expected.target_event_count);
    const timeline = target.getByRole('region', { name: '此记录的变化历史', exact: true }),
      events = timeline
        .getByRole('list', { name: '此记录已保留的事件', exact: true })
        .locator(':scope > li');
    await expect(events).toHaveCount(20);
    await expect(timeline.locator('.incident-timeline-pagination')).toContainText(
      `已显示 20 / ${timelineFirst.total_events} 个事件`,
    );
    expect(timelineFirst.items[0].event_type).toBe('acknowledged');
    await capture('timeline-first-twenty.png', timeline.locator('.incident-timeline-pagination'));
    const loaded = [...timelineFirst.items];
    let last = timelineFirst;
    while (last.next_cursor) {
      expect(timelinePages.length).toBeLessThan(4);
      const cursor = last.next_cursor;
      timelineCursors.add(cursor);
      const nextResponse = responseFor(timelinePath, { ...params, cursor });
      await timeline.getByRole('button', { name: '再加载 20 个更早事件', exact: true }).click();
      const next = parseTimelinePage(
        await body(await nextResponse),
        'fixture',
        wire.target,
        first.watermark,
        {
          first: timelineFirst,
          cursor,
          previous: loaded.at(-1)!,
          seenEventIds: loaded.map((entry) => entry.record.event_id),
          loadedEntries: loaded,
        },
      );
      timelinePages.push(next);
      loaded.push(...next.items);
      last = next;
      await expect(events).toHaveCount(loaded.length);
    }
    expect(loaded.map((entry) => entry.record.event_id)).toEqual(wire.expected.target_event_ids);
    expect(loaded).toHaveLength(wire.expected.target_event_count);
    expect(loaded.at(-1)!.record.version).toBe(1);
    await expect(
      timeline.getByRole('button', { name: '再加载 20 个更早事件', exact: true }),
    ).toHaveCount(0);
    const shown = await events.evaluateAll((nodes) =>
      nodes.map((node) => ({
        heading: node.querySelector('h5')?.textContent?.trim(),
        clocks: [...node.querySelectorAll('.incident-timeline-time time')].map((time) =>
          time.getAttribute('datetime'),
        ),
      })),
    );
    for (const [i, entry] of loaded.entries()) {
      expect(shown[i].heading).toMatch(new RegExp(`^v${entry.record.version} · `));
      expect(shown[i].clocks).toEqual([entry.record.recorded_at, entry.record.detected_at]);
    }
    const tail = events.last(),
      tailEvidence = tail.locator('details.incident-evidence');
    await tailEvidence.locator(':scope > summary').click();
    await expect(
      tailEvidence.getByText(loaded.at(-1)!.record.event_id, { exact: true }),
    ).toBeVisible();
    await capture('timeline-complete-original-tail-evidence.png', tailEvidence);
    expect(requests.every((request) => ['GET', 'HEAD'].includes(request.method))).toBe(true);
    expect(requests.filter((request) => request.path === incidentsPath)).toHaveLength(
      1 + incidentPages.length,
    );
    expect(requests.filter((request) => request.path === timelinePath)).toHaveLength(
      timelinePages.length,
    );
    expect(rejected).toEqual([]);
    expect(errors).toEqual([]);
    completed = true;
  } finally {
    await Promise.all(tasks);
    const httpBytes = Buffer.from(
      JSON.stringify({ contract: 'incident-pagination-live-http/v1', responses: http }) + '\n',
    );
    expect(httpBytes.length).toBeLessThanOrEqual(MAX_BYTES);
    await fs.writeFile(info.outputPath('http-proof.json'), httpBytes, { flag: 'wx' });
    const proof = {
      contract: 'incident-pagination-live-proof/v1',
      project: info.project.name,
      manifest_sha256: manifestHash,
      started_at: started,
      finished_at: new Date().toISOString(),
      browser_version: page.context().browser()?.version(),
      viewport: page.viewportSize(),
      client_width: await page.evaluate(() => document.documentElement.clientWidth),
      runtime,
      target: wire.target,
      incidents: incidentPages,
      timeline: timelinePages,
      assets: downloads,
      requests,
      screenshots: shots,
      http_sha256: hash(httpBytes),
      layout,
      rejected,
      page_errors: errors,
      seal: { status: info.status, error_count: info.errors.length },
      status:
        completed &&
        info.status === 'passed' &&
        !info.errors.length &&
        !errors.length &&
        !rejected.length
          ? 'passed'
          : 'incomplete',
    };
    const bytes = Buffer.from(JSON.stringify(proof, null, 2) + '\n');
    expect(bytes.length).toBeLessThanOrEqual(MAX_BYTES);
    await fs.writeFile(info.outputPath('incident-pagination-proof.json'), bytes, { flag: 'wx' });
    expect(rejected).toEqual([]);
    expect(errors).toEqual([]);
  }
});
