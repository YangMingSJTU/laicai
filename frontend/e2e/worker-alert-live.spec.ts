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
  type TestInfo,
} from '@playwright/test';
import { parseAlertsPage, type AlertsPage, type SystemAlert } from '../src/platform/alerts-api';
import {
  parseIncidentPage,
  parseIncidentRow,
  type IncidentRow,
} from '../src/platform/incident-api';
import { parseTimelinePage, type TimelinePage } from '../src/platform/incident-timeline-api';

const enabled =
  process.env.LAICAI_WORKER_ALERT_LIVE_E2E === '1' &&
  process.env.LAICAI_E2E_DATABASE_ISOLATED === '1';
const origin = 'http://127.0.0.1:8044';
const repository = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '../..');
const artifacts = path.join(repository, 'artifacts') + path.sep;
const alertsPath = '/api/v1/system/alerts';
const incidentsPath = '/api/v1/system/incidents';
const hash = (bytes: Buffer | string) => createHash('sha256').update(bytes).digest('hex');
const hex = /^[a-f0-9]{64}$/;
const uuid = /^[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}$/;
const utc = /^\d{4}-\d\d-\d\dT(?:[01]\d|2[0-3]):[0-5]\d:[0-5]\d(?:\.\d{1,6})?(?:Z|[+]00:00)$/;
const micros = (value: string) =>
  BigInt(Date.parse(value)) * 1000n +
  BigInt((value.match(/\.(\d+)/)?.[1] ?? '').padEnd(6, '0').slice(3));
const now = () => new Date().toISOString();

test.skip(!enabled, 'Explicit isolated normal Worker/API/browser acceptance opt-in required');

type Manifest = {
  contract: 'worker-alert-browser/v1';
  schema_revision: '0046_forward_simulation';
  origin: typeof origin;
  created_at: string;
  assets: Record<string, string>;
  run_id: string;
  account_id: string;
  order_id: string;
  instrument_id: string;
  control_dir: string;
};
type Stage = {
  at: string;
  summary: AlertsPage;
  client_width: number;
};
type ServiceRecovery = {
  contract: 'worker-alert-service-recovery/v1';
  run_id: string;
  incident: IncidentRow;
  timeline: TimelinePage;
};
type Phase = 'baseline' | 'automatic_fault' | 'manual_fault' | 'automatic_recovery' | 'verified';
type Actual = {
  id: number;
  phase: Phase;
  method: string;
  url: string;
  path: string;
  query: string;
  status: number;
  headers: Record<string, string>;
  received_at: string;
  captured_at?: string;
  capture: 'pending' | 'actual_body_saved' | 'actual_body_failed';
  byte_length?: number;
  sha256?: string;
  body_file?: string;
};
type Captured = { actual: Actual; body?: unknown; alerts?: AlertsPage };

function keys(value: unknown, expected: string[]) {
  expect(value).not.toBeNull();
  expect(typeof value).toBe('object');
  expect(Array.isArray(value)).toBe(false);
  expect(Object.keys(value as object).sort()).toEqual([...expected].sort());
}
function owned(value: string) {
  expect(path.isAbsolute(value)).toBe(true);
  expect(path.resolve(value).startsWith(artifacts)).toBe(true);
}
function validateManifest(value: unknown): Manifest {
  keys(value, [
    'contract',
    'schema_revision',
    'origin',
    'created_at',
    'assets',
    'run_id',
    'account_id',
    'order_id',
    'instrument_id',
    'control_dir',
  ]);
  const wire = value as Manifest;
  expect(wire.contract).toBe('worker-alert-browser/v1');
  expect(wire.schema_revision).toBe('0046_forward_simulation');
  expect(wire.origin).toBe(origin);
  expect(wire.created_at).toMatch(utc);
  expect(Number.isFinite(Date.parse(wire.created_at))).toBe(true);
  expect(wire.run_id).toMatch(uuid);
  expect(wire.account_id).toMatch(uuid);
  expect(wire.order_id).toMatch(hex);
  expect(wire.instrument_id).toMatch(/^TEST:[A-Za-z0-9._-]{1,47}$/);
  owned(wire.control_dir);
  expect(Object.entries(wire.assets).length).toBeGreaterThan(0);
  expect(Object.entries(wire.assets).length).toBeLessThanOrEqual(200);
  expect(wire.assets['index.html']).toMatch(hex);
  for (const [name, digest] of Object.entries(wire.assets)) {
    expect(name).toMatch(/^(?:assets\/)?[A-Za-z0-9_.-]+$/);
    expect(name).not.toContain('..');
    expect(digest).toMatch(hex);
  }
  return wire;
}
function target(page: AlertsPage, wire: Manifest) {
  const values = page.items.filter(
    (row) => row.kind === 'order_confirmation' && row.object_id === wire.run_id,
  );
  expect(values.length).toBeLessThanOrEqual(1);
  const row = values[0];
  if (row) {
    expect(row.instrument_id).toBe(wire.instrument_id);
    expect(row.confirmation).toMatchObject({
      account_id: wire.account_id,
      account_role: 'strategy',
      order_id: wire.order_id,
    });
  }
  return row;
}
function isFault(page: AlertsPage, wire: Manifest) {
  const row = target(page, wire);
  return row?.state === 'active' && row.reason_code === 'SOURCE_TEMPORARILY_UNAVAILABLE';
}
function currentCount(page: AlertsPage) {
  return page.attention.counts.active + page.attention.counts.waiting;
}
function verifyIncident(row: IncidentRow, wire: Manifest) {
  expect(row.state).toBe('recovered');
  expect(row.binding).toMatchObject({
    source_scope: 'fixture',
    source_key: 'order_confirmation',
    instrument_id: wire.instrument_id,
  });
  const evidence = row.snapshot.confirmation_transition!;
  expect(evidence).toBeTruthy();
  expect(evidence.assessment).toBe('success_verified');
  expect(evidence.source_projection.run_id).toBe(wire.run_id);
  expect(evidence.source_projection.identity).toMatchObject({
    account_id: wire.account_id,
    account_role: 'strategy',
    instrument_id: wire.instrument_id,
    order_id: wire.order_id,
    data_mode: 'fixture',
  });
  expect(evidence.result).toMatchObject({
    status: 'verified',
    reason: 'VERIFIED',
    verification: 'immutable_command_and_replayed_prefix',
    command_key: `confirm:${wire.run_id}:2`,
  });
  expect(evidence.fault).toMatchObject({
    origin: 'source',
    reason_code: 'SOURCE_TEMPORARILY_UNAVAILABLE',
    attempt: 1,
  });
}
function validateRecovery(value: unknown, wire: Manifest): ServiceRecovery {
  keys(value, ['contract', 'run_id', 'incident', 'timeline']);
  const result = value as ServiceRecovery;
  expect(result.contract).toBe('worker-alert-service-recovery/v1');
  expect(result.run_id).toBe(wire.run_id);
  const row = parseIncidentRow(result.incident, 'fixture', result.timeline.checked_at);
  verifyIncident(row, wire);
  const timeline = parseTimelinePage(result.timeline, 'fixture', row, result.timeline.watermark);
  expect(timeline.next_cursor).toBeNull();
  expect(
    timeline.items.some((entry) => {
      const evidence = entry.record.snapshot.confirmation_transition;
      return (
        entry.event_type === 'observed' &&
        evidence?.assessment === 'fault' &&
        evidence.source_projection.run_id === wire.run_id &&
        evidence.fault?.reason_code === 'SOURCE_TEMPORARILY_UNAVAILABLE'
      );
    }),
  ).toBe(true);
  return { ...result, incident: row, timeline };
}

async function geometry(page: Page, subject: Locator) {
  await expect(subject).toBeVisible();
  const result = await subject.evaluate((root) => {
    const width = document.documentElement.clientWidth;
    const bad = [...root.querySelectorAll('button, summary, p, time, dt, dd, code')].filter(
      (node) => {
        const item = node as HTMLElement;
        if (!item.getClientRects().length) return false;
        const box = item.getBoundingClientRect();
        return (
          box.left < -1 ||
          box.right > width + 1 ||
          (item.clientWidth > 0 && item.scrollWidth > item.clientWidth + 1)
        );
      },
    );
    return { width, overflow: document.documentElement.scrollWidth > width + 1, bad: bad.length };
  });
  expect(result.overflow).toBe(false);
  expect(result.bad).toBe(0);
  return result.width;
}

async function capture(page: Page, info: TestInfo, wire: Manifest) {
  const actual: Actual[] = [],
    rows: Captured[] = [],
    rejected: string[] = [],
    errors: string[] = [];
  const failures: { url: string; phase: Phase; at: string; error: string }[] = [];
  const pending: Promise<Captured>[] = [];
  const responses = new Map<Response, Promise<Captured>>();
  const phases = new Map<Request, Phase>();
  let phase: Phase = 'baseline';
  page.on('request', (request) => phases.set(request, phase));
  page.on('pageerror', () => errors.push('pageerror'));
  page.on('requestfailed', (request) =>
    failures.push({
      url: request.url(),
      phase: phases.get(request) ?? phase,
      at: now(),
      error: request.failure()?.errorText ?? 'request_failed_without_detail',
    }),
  );
  page.on('response', (response) => {
    const request = response.request(),
      url = new URL(response.url());
    const row: Actual = {
      id: actual.length + 1,
      phase: phases.get(request) ?? phase,
      method: request.method(),
      url: response.url(),
      path: url.pathname,
      query: url.search,
      status: response.status(),
      headers: response.headers(),
      received_at: now(),
      capture: 'pending',
    };
    actual.push(row);
    const operation = (async (): Promise<Captured> => {
      const captured: Captured = { actual: row };
      try {
        const bytes = await response.body();
        expect(bytes.length).toBeLessThanOrEqual(16 * 1024 * 1024);
        row.byte_length = bytes.length;
        row.sha256 = hash(bytes);
        row.body_file = `actual-response-${String(row.id).padStart(3, '0')}.bin`;
        await fs.writeFile(info.outputPath(row.body_file), bytes, { flag: 'wx' });
        row.capture = 'actual_body_saved';
        row.captured_at = now();
        if (url.origin !== origin) errors.push('unexpected_response_origin');
        else if (url.pathname.startsWith('/api/')) {
          if (response.ok()) {
            expect(row.status).toBe(200);
            expect(row.headers['cache-control']).toBe('no-store');
            expect(row.headers['content-type']).toMatch(/^application\/json(?:;|$)/i);
            captured.body = JSON.parse(bytes.toString('utf8'));
            if (url.pathname === alertsPath) {
              captured.alerts = parseAlertsPage(
                captured.body,
                'fixture',
                url.searchParams.get('status') === 'all' ? 'all' : 'active',
              );
            }
          } else errors.push(`non_success_api:${url.pathname}:${row.status}`);
        } else {
          const asset = url.pathname === '/' ? 'index.html' : url.pathname.slice(1);
          expect(row.status).toBe(200);
          expect(row.sha256).toBe(wire.assets[asset]);
        }
      } catch {
        // Do not substitute planned bytes/hashes for an uncollected body.
        if (row.capture !== 'actual_body_saved') row.capture = 'actual_body_failed';
        errors.push(`actual_response_failed:${row.id}`);
      }
      rows.push(captured);
      return captured;
    })();
    pending.push(operation);
    responses.set(response, operation);
  });
  await page.routeWebSocket('**/*', (socket) => {
    rejected.push('WEBSOCKET');
    socket.close();
  });
  await page.route('**/*', async (route) => {
    const request = route.request(),
      url = new URL(request.url());
    let allowed = url.origin === origin && request.method() === 'GET';
    if (allowed && !url.pathname.startsWith('/api/')) {
      const asset = url.pathname === '/' ? 'index.html' : url.pathname.slice(1);
      allowed =
        Object.hasOwn(wire.assets, asset) &&
        (url.pathname === '/' ? url.search === '?page=market' : !url.search);
    } else if (allowed) {
      const names = [...url.searchParams.keys()];
      const unique = new Set(names).size === names.length;
      allowed = unique && url.searchParams.get('scope') === 'fixture';
      if (url.pathname === alertsPath)
        allowed &&=
          names.length === 3 &&
          url.searchParams.get('limit') === '20' &&
          ['active', 'all'].includes(url.searchParams.get('status') ?? '');
      else if (['/api/v1/system/scans', '/api/v1/system/incident-monitor'].includes(url.pathname))
        allowed &&= names.length === 1;
      else if (url.pathname === incidentsPath)
        allowed &&=
          names.length === 3 &&
          url.searchParams.get('limit') === '20' &&
          ['unacknowledged', 'all'].includes(url.searchParams.get('status') ?? '');
      else if (/^\/api\/v1\/system\/incidents\/[a-f0-9]{64}\/events$/.test(url.pathname))
        allowed &&=
          names.length === 4 &&
          url.searchParams.get('limit') === '20' &&
          hex.test(url.searchParams.get('head_event_id') ?? '') &&
          /^[1-9]\d*$/.test(url.searchParams.get('watermark') ?? '');
      else allowed = false;
    }
    if (!allowed) {
      rejected.push(`${request.method()} ${url.origin}${url.pathname}${url.search}`);
      await route.abort('blockedbyclient');
    } else await route.continue();
  });
  return {
    actual,
    rows,
    rejected,
    errors,
    failures,
    phase(value: Phase) {
      phase = value;
    },
    async response(response: Response) {
      const saved = responses.get(response);
      expect(saved).toBeTruthy();
      const row = await saved!;
      expect(row.actual.capture).toBe('actual_body_saved');
      expect(row.actual.status).toBe(200);
      return row;
    },
    async settle() {
      for (let previous = -1; previous !== pending.length; ) {
        previous = pending.length;
        await Promise.all(pending);
      }
    },
  };
}

test('a pre-opened page observes a natural confirmation fault and later verified recovery', async ({
  page,
}, info) => {
  const filename = process.env.LAICAI_WORKER_ALERT_BROWSER_MANIFEST!;
  owned(filename);
  expect((await fs.stat(filename)).size).toBeLessThanOrEqual(256 * 1024);
  const bytes = await fs.readFile(filename),
    manifestHash = hash(bytes);
  expect(manifestHash).toBe(process.env.LAICAI_WORKER_ALERT_BROWSER_MANIFEST_SHA256);
  const wire = validateManifest(JSON.parse(bytes.toString('utf8')));
  const started = now(),
    screenshots: Record<string, string> = {};
  const browser = await capture(page, info, wire);
  let completed = false;
  let baseline: Stage | undefined, fault: (Stage & { alert: SystemAlert }) | undefined;
  let recovery: Stage | undefined;
  let verified: unknown;
  const screenshot = async (name: string) => {
    screenshots[name] = hash(
      await page.screenshot({ path: info.outputPath(name), animations: 'disabled' }),
    );
  };
  const checkpoint = async (kind: 'baseline' | 'fault', value: Stage) => {
    const final = path.join(wire.control_dir, `browser-${info.project.name}-${kind}.json`);
    const temporary = `${final}.pending`;
    const handle = await fs.open(temporary, 'wx');
    try {
      await handle.writeFile(
        JSON.stringify({
          contract: `worker-alert-browser-${kind}/v1`,
          project: info.project.name,
          manifest_sha256: manifestHash,
          ...value,
        }) + '\n',
      );
      await handle.sync();
    } finally {
      await handle.close();
    }
    // Exclusive hard-link publication prevents partial reads and overwriting a
    // baseline from another run; both names are inside this new owned case.
    await fs.link(temporary, final);
    await fs.unlink(temporary);
  };
  try {
    await page.addInitScript(() => {
      localStorage.clear();
      sessionStorage.clear();
      sessionStorage.setItem('laicai.mode', '"demo"');
    });
    await page.goto('/?page=market', { waitUntil: 'domcontentloaded' });
    const trigger = page.getByRole('button', { name: /^运行提醒/ });
    await expect(trigger).toBeVisible();
    await trigger.click();
    const panel = page.getByRole('region', { name: '后台任务提醒' });
    const current = panel.getByRole('status', { name: '最近当前关注核对' });
    const cutoff = panel
      .locator('.sys-alert-read-times > p')
      .filter({ hasText: '以下固定读取截至' });
    const checkCurrent = async (summary: AlertsPage) => {
      await expect(current).toHaveAttribute('data-state', 'verified');
      await expect(current).toContainText(`最近核对的当前关注 ${currentCount(summary)}`);
      await expect(current.locator('time')).toHaveAttribute('datetime', summary.checked_at);
      await expect(trigger).toHaveAttribute(
        'aria-label',
        new RegExp(`^运行提醒 ${currentCount(summary)} · 测试范围`),
      );
    };
    await expect(current).toHaveAttribute('data-state', 'verified');
    await expect(cutoff.locator('time')).toHaveCount(1);
    const baselineClock = await current.locator('time').getAttribute('datetime');
    await expect
      .poll(() => browser.rows.some((row) => row.alerts?.checked_at === baselineClock))
      .toBe(true);
    const baselineSummary = browser.rows.find(
      (row) => row.alerts?.checked_at === baselineClock,
    )?.alerts;
    expect(baselineSummary).toBeTruthy();
    expect(micros(baselineSummary!.checked_at)).toBeGreaterThanOrEqual(micros(wire.created_at));
    expect(isFault(baselineSummary!, wire)).toBe(false);
    await checkCurrent(baselineSummary!);
    const fixedBaselineClock = await cutoff.locator('time').getAttribute('datetime');
    const fixedBaseline = await panel
      .locator('.sys-alert-records')
      .evaluateAll((nodes) => nodes.map((node) => node.outerHTML));
    await current.scrollIntoViewIfNeeded();
    baseline = { at: now(), summary: baselineSummary!, client_width: await geometry(page, panel) };
    await screenshot('baseline.png');
    expect(browser.rows.filter((row) => row.actual.path === incidentsPath)).toHaveLength(0);
    browser.phase('automatic_fault');
    await checkpoint('baseline', baseline);

    let faultResponse: Captured | undefined;
    await expect
      .poll(
        () => {
          faultResponse = browser.rows.find(
            (row) =>
              row.actual.phase === 'automatic_fault' && row.alerts && isFault(row.alerts, wire),
          );
          return !!faultResponse;
        },
        { timeout: 130_000, intervals: [100, 250, 500] },
      )
      .toBe(true);
    const faultSummary = faultResponse!.alerts!;
    expect(micros(faultSummary.checked_at)).toBeGreaterThan(micros(baseline.summary.checked_at));
    await checkCurrent(faultSummary);
    await expect(cutoff.locator('time')).toHaveAttribute('datetime', fixedBaselineClock!);
    expect(
      await panel
        .locator('.sys-alert-records')
        .evaluateAll((nodes) => nodes.map((node) => node.outerHTML)),
    ).toEqual(fixedBaseline);
    fault = {
      at: now(),
      summary: faultSummary,
      client_width: await geometry(page, panel),
      alert: target(faultSummary, wire)!,
    };
    await screenshot('fault.png');
    await checkpoint('fault', {
      at: fault.at,
      summary: fault.summary,
      client_width: fault.client_width,
    });

    browser.phase('manual_fault');
    const faultRead = page.waitForResponse((response) => {
      const url = new URL(response.url());
      return url.pathname === alertsPath && url.searchParams.get('status') === 'active';
    });
    await panel.getByRole('button', { name: '刷新提醒列表', exact: true }).click();
    const manualFault = await browser.response(await faultRead);
    expect(manualFault.actual.phase).toBe('manual_fault');
    expect(isFault(manualFault.alerts!, wire)).toBe(true);
    const faultRecord = panel
      .locator('.sys-alert-record')
      .filter({ has: page.getByText(wire.run_id, { exact: true }) });
    await expect(faultRecord).toHaveCount(1);
    await expect(faultRecord).toHaveAttribute('data-state', 'active');
    await expect(faultRecord).toContainText(fault.alert.message);
    await expect(faultRecord).toContainText(fault.alert.suggested_action);
    await faultRecord.locator(':scope > details > summary').click();
    await expect(
      faultRecord.getByText('SOURCE_TEMPORARILY_UNAVAILABLE', { exact: true }),
    ).toBeVisible();
    await expect(faultRecord.getByText(wire.order_id, { exact: true })).toBeVisible();
    await expect(panel.getByRole('button', { name: '刷新提醒列表', exact: true })).toBeEnabled();
    const faultListClock = await cutoff.locator('time').getAttribute('datetime');
    const faultList = await panel
      .locator('.sys-alert-records')
      .evaluateAll((nodes) => nodes.map((node) => node.outerHTML));
    await current.scrollIntoViewIfNeeded();
    browser.phase('automatic_recovery');
    let recoveryResponse: Captured | undefined;
    await expect
      .poll(
        () => {
          recoveryResponse = browser.rows.find(
            (row) =>
              row.actual.phase === 'automatic_recovery' &&
              row.alerts &&
              micros(row.alerts.checked_at) > micros(faultSummary.checked_at) &&
              !target(row.alerts, wire),
          );
          return !!recoveryResponse;
        },
        { timeout: 130_000, intervals: [100, 250, 500] },
      )
      .toBe(true);
    const recoverySummary = recoveryResponse!.alerts!;
    await checkCurrent(recoverySummary);
    await expect(cutoff.locator('time')).toHaveAttribute('datetime', faultListClock!);
    await expect(faultRecord).toHaveAttribute('data-state', 'active');
    expect(
      await panel
        .locator('.sys-alert-records')
        .evaluateAll((nodes) => nodes.map((node) => node.outerHTML)),
    ).toEqual(faultList);
    recovery = { at: now(), summary: recoverySummary, client_width: await geometry(page, panel) };
    await screenshot('frozen-recovery.png');

    const servicePath = path.join(wire.control_dir, 'service-recovery.json');
    await expect
      .poll(
        async () => {
          try {
            return (await fs.stat(servicePath)).isFile();
          } catch (error) {
            if ((error as NodeJS.ErrnoException).code === 'ENOENT') return false;
            throw error;
          }
        },
        { timeout: 50_000, intervals: [100, 250, 500] },
      )
      .toBe(true);
    expect((await fs.stat(servicePath)).size).toBeLessThanOrEqual(1024 * 1024);
    const serviceBytes = await fs.readFile(servicePath);
    const service = validateRecovery(JSON.parse(serviceBytes.toString('utf8')), wire);
    browser.phase('verified');
    const allResponse = page.waitForResponse((response) => {
      const url = new URL(response.url());
      return url.pathname === alertsPath && url.searchParams.get('status') === 'all';
    });
    await panel.getByRole('button', { name: '全部记录', exact: true }).click();
    const all = (await browser.response(await allResponse)).alerts!;
    const recovered = target(all, wire)!;
    expect(recovered).toMatchObject({ state: 'recovered', source_status: 'succeeded' });
    expect(recovered.recovery?.attempt).toBe(2);
    await expect(faultRecord).toHaveAttribute('data-state', 'recovered');
    await faultRecord.locator(':scope > details > summary').click();
    await expect(faultRecord).toContainText('同一任务第 2 次成功尝试');

    const historyResponse = page.waitForResponse(
      (response) => new URL(response.url()).pathname === incidentsPath,
    );
    await panel.getByRole('button', { name: '异常记录与知悉', exact: true }).click();
    const historyBody = (await browser.response(await historyResponse)).body;
    const history = parseIncidentPage(historyBody, 'fixture', 'unacknowledged');
    const incident = history.items.find((row) => row.incident_id === service.incident.incident_id)!;
    expect(incident).toEqual(service.incident);
    verifyIncident(incident, wire);
    const incidentRecord = panel
      .locator('.incident-record')
      .filter({ has: page.getByText(incident.incident_id, { exact: true }) });
    await expect(incidentRecord).toHaveCount(1);
    await expect(incidentRecord).toHaveAttribute('data-state', 'recovered');
    await incidentRecord.locator(':scope > details.incident-evidence > summary').click();
    await expect(incidentRecord).toContainText('已核对不可变命令与重演前缀');
    await expect(
      incidentRecord.getByText(`confirm:${wire.run_id}:2`, { exact: true }),
    ).toBeVisible();
    await expect(incidentRecord.getByText(wire.order_id, { exact: true })).toBeVisible();
    const timelinePath = `${incidentsPath}/${incident.incident_id}/events`;
    const timelineResponse = page.waitForResponse(
      (response) => new URL(response.url()).pathname === timelinePath,
    );
    await incidentRecord.getByRole('button', { name: '查看此记录的变化历史', exact: true }).click();
    const timelineBody = (await browser.response(await timelineResponse)).body;
    const timeline = parseTimelinePage(timelineBody, 'fixture', incident, history.watermark);
    expect(timeline.head_event_id).toBe(service.timeline.head_event_id);
    expect(timeline.total_events).toBe(service.timeline.total_events);
    expect(timeline.items).toEqual(service.timeline.items);
    expect(timeline.next_cursor).toBeNull();
    await expect(incidentRecord.getByRole('list', { name: '此记录已保留的事件' })).toBeVisible();
    await expect(incidentRecord).toContainText('来源暂不可读取');
    await geometry(page, panel);
    await incidentRecord.locator(':scope > details.incident-evidence').scrollIntoViewIfNeeded();
    await screenshot('verified-recovery.png');
    verified = {
      at: now(),
      list: all,
      alert: recovered,
      incidents: history,
      incident,
      timeline,
      service_recovery_sha256: hash(serviceBytes),
      fault_list_checked_at: faultListClock,
      baseline_list_checked_at: fixedBaselineClock,
      fault_summary_received_at: faultResponse!.actual.received_at,
      recovery_summary_received_at: recoveryResponse!.actual.received_at,
    };
    await browser.settle();
    expect(browser.rejected).toEqual([]);
    expect(browser.errors).toEqual([]);
    expect(browser.failures).toEqual([]);
    completed = true;
  } finally {
    await browser.settle();
    await fs.writeFile(
      info.outputPath('worker-alert-proof.json'),
      JSON.stringify(
        {
          contract: 'worker-alert-browser-proof/v1',
          project: info.project.name,
          manifest_sha256: manifestHash,
          run_id: wire.run_id,
          account_id: wire.account_id,
          order_id: wire.order_id,
          instrument_id: wire.instrument_id,
          client_width: baseline?.client_width ?? null,
          started_at: started,
          finished_at: now(),
          completed:
            completed &&
            !browser.errors.length &&
            !browser.rejected.length &&
            !browser.failures.length,
          baseline,
          fault,
          recovery,
          verified,
          http: browser.actual,
          screenshots,
          rejected: browser.rejected,
          errors: browser.errors,
          request_failures: browser.failures,
        },
        null,
        2,
      ) + '\n',
      { flag: 'wx' },
    );
  }
});
