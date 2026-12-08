import { createHash } from 'node:crypto';
import fs from 'node:fs/promises';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { expect, test, type Locator, type Page } from '@playwright/test';
import {
  parseIncidentPage,
  parseIncidentRow,
  type IncidentRow,
} from '../src/platform/incident-api';
import {
  parseIncidentMonitor,
  type IncidentMonitorStatus,
} from '../src/platform/incident-monitor-api';
import { parseTimelinePage } from '../src/platform/incident-timeline-api';

const enabled =
  process.env.LAICAI_API_MONITOR_LIVE_E2E === '1' &&
  process.env.LAICAI_E2E_DATABASE_ISOLATED === '1';
const origin = 'http://127.0.0.1:8044';
const repository = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '../..');
const hash = (value: Buffer | string) => createHash('sha256').update(value).digest('hex');
const hex = /^[a-f0-9]{64}$/;
const states = ['recorded', 'source_unavailable', 'delivery_pending'];
const incidentsPath = '/api/v1/system/incidents';
const monitorPath = '/api/v1/system/incident-monitor';
test.skip(!enabled, 'Explicit isolated normal-API browser opt-in required');
type Manifest = {
  contract: 'current-api-monitor-browser/v1';
  schema_revision: '0046_forward_simulation';
  api_origin: typeof origin;
  created_at: string;
  assets: Record<string, string>;
  source: { id: number; source_fingerprint: string; captured_at: string };
  incident: IncidentRow;
  monitor: IncidentMonitorStatus;
};
const keys = (value: object, names: string[]) =>
  expect(Object.keys(value).sort()).toEqual([...names].sort());
const micros = (v: string) =>
  BigInt(Date.parse(v)) * 1000n + BigInt((v.match(/\.(\d+)/)?.[1] ?? '').padEnd(6, '0').slice(3));

function validate(value: unknown): Manifest {
  expect(value).not.toBeNull();
  expect(typeof value).toBe('object');
  expect(Array.isArray(value)).toBe(false);
  const wire = value as Manifest;
  keys(wire, [
    'contract',
    'schema_revision',
    'api_origin',
    'created_at',
    'assets',
    'source',
    'incident',
    'monitor',
  ]);
  expect(wire.contract).toBe('current-api-monitor-browser/v1');
  expect(wire.schema_revision).toBe('0046_forward_simulation');
  expect(wire.api_origin).toBe(origin);
  expect(wire.created_at).toMatch(/^\d{4}-\d\d-\d\dT.*(?:Z|\+00:00)$/);
  keys(wire.source, ['id', 'source_fingerprint', 'captured_at']);
  expect(Number.isSafeInteger(wire.source.id) && wire.source.id > 0).toBe(true);
  expect(wire.source.source_fingerprint).toMatch(hex);
  const row = parseIncidentRow(wire.incident, 'fixture', wire.created_at);
  const status = parseIncidentMonitor(wire.monitor, 'fixture');
  const evidence = row.snapshot.task_transition!;
  expect(row.snapshot.contract).toBe('platform-task-transition/v1');
  expect(row.binding.source_scope).toBe('fixture');
  expect(row.binding.source_key).toBe('market_research');
  expect(row.binding.instrument_id).toMatch(/^TEST:/);
  expect(row.state).toBe('open');
  expect(row.acknowledgement).toBeNull();
  expect(evidence.assessment).toBe('fault');
  expect(evidence.source).toMatchObject({
    id: wire.source.id,
    operation: 'insert',
    source_relation: 'research_runs',
    before: null,
    after: { status: 'blocked', reason_code: 'SOURCE_NOT_VERIFIED', data_mode: 'fixture' },
  });
  expect(evidence.source_fingerprint).toBe(wire.source.source_fingerprint);
  expect(micros(evidence.source.captured_at)).toBe(micros(wire.source.captured_at));
  expect(status.enabled).toBe(true);
  expect(states).toContain(status.state);
  expect(status.attempt!.cycle).toBe(status.last_commit!.cycle);
  expect(status.last_commit!.cycle).toBeGreaterThanOrEqual(2);
  expect(status.attempt!.outcome).toBe(status.state);
  expect(micros(wire.source.captured_at)).toBeLessThanOrEqual(micros(status.attempt!.started_at!));
  expect(micros(status.attempt!.started_at!)).toBeLessThanOrEqual(micros(row.detected_at));
  expect(micros(row.recorded_at)).toBeLessThanOrEqual(micros(status.attempt!.finished_at!));
  expect(micros(status.checked_at)).toBeLessThanOrEqual(micros(wire.created_at));
  expect(Object.keys(wire.assets).length).toBeGreaterThan(0);
  expect(Object.keys(wire.assets).length).toBeLessThanOrEqual(128);
  expect(wire.assets['index.html']).toMatch(hex);
  for (const [name, digest] of Object.entries(wire.assets)) {
    expect(name).toMatch(/^(?:assets\/[A-Za-z0-9._-]+|index\.html|[A-Za-z0-9._-]+)$/);
    expect(name).not.toContain('..');
    expect(digest).toMatch(hex);
  }
  return wire;
}

async function geometry(page: Page, subject: Locator) {
  await expect(subject).toBeVisible();
  const result = await subject.evaluate((root) => {
    const width = document.documentElement.clientWidth;
    const bad = [...root.querySelectorAll('button, summary, dt, dd, code, p, time')].filter(
      (node) => {
        const element = node as HTMLElement;
        if (!element.getClientRects().length) return false;
        const rect = element.getBoundingClientRect();
        return (
          rect.left < -1 ||
          rect.right > width + 1 ||
          (element.clientWidth > 0 && element.scrollWidth > element.clientWidth + 1)
        );
      },
    );
    return { width, overflow: document.documentElement.scrollWidth > width + 1, bad: bad.length };
  });
  expect(result.overflow).toBe(false);
  expect(result.bad).toBe(0);
  return result.width;
}

test('normal API natural delivery is visible on first opening TEST history', async ({
  page,
}, info) => {
  // No manifest reads, route setup, navigation or sockets happen on the disabled branch.
  const filename = process.env.LAICAI_API_MONITOR_BROWSER_MANIFEST!;
  expect(path.isAbsolute(filename)).toBe(true);
  expect(path.resolve(filename).startsWith(path.join(repository, 'artifacts') + path.sep)).toBe(
    true,
  );
  expect((await fs.stat(filename)).size).toBeLessThanOrEqual(256 * 1024);
  const raw = await fs.readFile(filename);
  const manifestHash = hash(raw);
  expect(manifestHash).toBe(process.env.LAICAI_API_MONITOR_BROWSER_MANIFEST_SHA256);
  const wire = validate(JSON.parse(raw.toString('utf8')));
  const started = new Date().toISOString();
  const rejected: string[] = [],
    errors: string[] = [];
  page.on('pageerror', () => errors.push('pageerror'));
  const timelinePath = `${incidentsPath}/${wire.incident.incident_id}/events`;
  const apiPaths = new Set([
    '/api/v1/system/alerts',
    '/api/v1/system/scans',
    monitorPath,
    incidentsPath,
    timelinePath,
  ]);
  await page.route('**/*', async (route) => {
    const request = route.request(),
      url = new URL(request.url());
    const asset = url.pathname === '/' ? 'index.html' : url.pathname.slice(1);
    const allowed =
      url.origin === origin &&
      ['GET', 'HEAD'].includes(request.method()) &&
      (url.pathname.startsWith('/api/')
        ? apiPaths.has(url.pathname) && url.searchParams.getAll('scope').join() === 'fixture'
        : Object.hasOwn(wire.assets, asset));
    if (!allowed) {
      rejected.push(`${request.method()} ${url.pathname}`);
      await route.abort('blockedbyclient');
    } else await route.continue();
  });
  await page.addInitScript(() => sessionStorage.setItem('laicai.mode', '"demo"'));
  const monitorResponse = page.waitForResponse(
    (response) => new URL(response.url()).pathname === monitorPath,
  );
  await page.goto('/?page=market', { waitUntil: 'networkidle' });
  const statusResponse = await monitorResponse;
  expect(statusResponse.ok()).toBe(true);
  expect(statusResponse.headers()['cache-control']).toBe('no-store');
  const monitorBody: unknown = await statusResponse.json();
  const monitor = parseIncidentMonitor(monitorBody, 'fixture');
  expect(monitor.observer_context).toBe(wire.monitor.observer_context);
  expect(monitor.process_started_at).toBe(wire.monitor.process_started_at);
  expect(monitor.enabled).toBe(true);
  expect(states).toContain(monitor.state);
  expect(monitor.attempt!.cycle).toBe(monitor.last_commit!.cycle);
  expect(monitor.attempt!.outcome).toBe(monitor.state);
  expect(monitor.last_commit!.cycle).toBeGreaterThanOrEqual(wire.monitor.last_commit!.cycle);
  expect(micros(monitor.last_commit!.confirmed_at)).toBeGreaterThanOrEqual(
    micros(wire.monitor.last_commit!.confirmed_at),
  );
  for (const [name, digest] of Object.entries(wire.assets)) {
    const response = await page.request.get(`${origin}/${name === 'index.html' ? '' : name}`, {
      maxRedirects: 0,
      timeout: 5_000,
    });
    expect(response.status()).toBe(200);
    expect(hash(await response.body())).toBe(digest);
  }
  await page.getByRole('button', { name: /^运行提醒/ }).click();
  const panel = page.getByRole('region', { name: '后台任务提醒' });
  await expect(panel.getByText('当前为 TEST 合成任务范围，不代表真实市场运行。')).toBeVisible();
  await expect(panel.locator('.incident-record')).toHaveCount(0);
  const historyResponse = page.waitForResponse(
    (response) => new URL(response.url()).pathname === incidentsPath,
  );
  await panel.getByRole('button', { name: '异常记录与知悉', exact: true }).click();
  const incidentResponse = await historyResponse;
  expect(incidentResponse.ok()).toBe(true);
  expect(incidentResponse.headers()['cache-control']).toBe('no-store');
  const incidentBody: unknown = await incidentResponse.json();
  const incidentPage = parseIncidentPage(incidentBody, 'fixture', 'unacknowledged');
  const target = incidentPage.items.find((row) => row.incident_id === wire.incident.incident_id);
  expect(target).toEqual(wire.incident);
  const record = panel.locator('.incident-record').filter({
    has: page.getByRole('heading', {
      name: `行情研究 · ${wire.incident.binding.instrument_id}`,
      exact: true,
    }),
  });
  await expect(record).toHaveCount(1);
  await expect(record.getByLabel('当时来源转换')).toContainText('首次保留行 → 受阻');
  await expect(record).toContainText('来源尚未核验');
  await expect(
    record
      .getByLabel('当时来源转换')
      .locator(`time[datetime="${wire.incident.source_occurred_at}"]`)
      .first(),
  ).toBeVisible();
  await expect(
    record
      .getByLabel('当时来源转换')
      .locator(`time[datetime="${wire.incident.recorded_at}"]`)
      .first(),
  ).toBeVisible();
  await record.scrollIntoViewIfNeeded();
  const width = await geometry(page, record);
  const screenshots: Record<string, string> = {};
  const screenshot = async (name: string) => {
    const bytes = await page.screenshot({ path: info.outputPath(name), animations: 'disabled' });
    screenshots[name] = hash(bytes);
  };
  await screenshot('summary.png');
  await record.locator(':scope > details > summary').click();
  await expect(record.getByText(wire.source.source_fingerprint, { exact: true })).toBeVisible();
  await expect(record).toContainText('NEW 自己的行 · 原因代码');
  await expect(record).toContainText('SOURCE_NOT_VERIFIED');
  await geometry(page, record);
  await record.locator(':scope > details').scrollIntoViewIfNeeded();
  await screenshot('details.png');
  const timelineResponse = page.waitForResponse(
    (response) => new URL(response.url()).pathname === timelinePath,
  );
  await record.getByRole('button', { name: '查看此记录的变化历史' }).click();
  const eventResponse = await timelineResponse;
  expect(eventResponse.ok()).toBe(true);
  expect(eventResponse.headers()['cache-control']).toBe('no-store');
  const timelineBody: unknown = await eventResponse.json();
  const timeline = parseTimelinePage(
    timelineBody,
    'fixture',
    wire.incident,
    incidentPage.watermark,
  );
  expect(timeline.total_events).toBe(1);
  expect(timeline.items[0].record).toEqual(wire.incident);
  expect(timeline.next_cursor).toBeNull();
  const events = record.getByRole('list', { name: '此记录已保留的事件' });
  await expect(events.getByRole('heading', { name: 'v1 · 来源转换记录' })).toBeVisible();
  await events.locator('summary').click();
  await expect(events.getByText(wire.incident.event_id, { exact: true })).toBeVisible();
  await expect(events.getByText(wire.source.source_fingerprint, { exact: true })).toBeVisible();
  await geometry(page, record);
  await events.scrollIntoViewIfNeeded();
  await screenshot('timeline.png');
  expect(rejected).toEqual([]);
  expect(errors).toEqual([]);
  const http = Buffer.from(
    JSON.stringify({
      contract: 'current-api-monitor-browser-http/v1',
      monitor: monitorBody,
      incidents: incidentBody,
      timeline: timelineBody,
    }) + '\n',
  );
  await fs.writeFile(info.outputPath('http-proof.json'), http, { flag: 'wx' });
  await fs.writeFile(
    info.outputPath('monitor-proof.json'),
    JSON.stringify({
      contract: 'current-api-monitor-browser-proof/v1',
      project: info.project.name,
      manifest_sha256: manifestHash,
      incident_id: wire.incident.incident_id,
      event_id: wire.incident.event_id,
      source_id: wire.source.id,
      source_fingerprint: wire.source.source_fingerprint,
      observer_context: monitor.observer_context,
      monitor_cycle: monitor.last_commit!.cycle,
      client_width: width,
      layout_checked: true,
      started_at: started,
      finished_at: new Date().toISOString(),
      http_sha256: hash(http),
      screenshots,
    }) + '\n',
    { flag: 'wx' },
  );
});
