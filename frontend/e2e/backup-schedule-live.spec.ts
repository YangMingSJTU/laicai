/** Actual normal API and assets; native fetch admission and observed original GETs, no routing. */
import { createHash } from 'node:crypto';
import { lstat, mkdir, readFile, readdir, writeFile } from 'node:fs/promises';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { expect, test, type Locator, type Request } from '@playwright/test';
import {
  parseBackupScheduleStatus,
  type BackupScheduleStatus,
} from '../src/platform/backup-schedule-api';
import {
  installBackupScheduleNativeReader,
  type BackupResponseCopy,
} from './backup-schedule-native-reader';

const enabled =
  process.env.LAICAI_BACKUP_SCHEDULE_LIVE_E2E === '1' &&
  process.env.LAICAI_E2E_DATABASE_ISOLATED === '1';
test.skip(!enabled, 'Explicit normal owned TEST backup schedule browser opt-ins required');
const ORIGIN = 'http://127.0.0.1:8054';
const ENDPOINT = '/api/v1/backup-schedule';
const ARTIFACTS = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '../../artifacts');
const DIST = new URL('../dist/', import.meta.url);
const PROJECTS = ['desktop', 'tablet', 'mobile', 'narrow320'] as const;
const sha = (value: Uint8Array | string) => createHash('sha256').update(value).digest('hex');
const CLOCK_QUANTIZATION_MICROS = 31_250n; // Existing fixed TEST-only Python/Node clock observation bound.
type Manifest = {
  contract: 'local-backup-schedule-browser/v1';
  schema_revision: '0046_forward_simulation';
  origin: typeof ORIGIN;
  created_at: string;
  identity: {
    database: string;
    oid: number;
    owner: string;
    owner_oid: number;
    marker: string;
    system_identifier: string;
  };
  status: BackupScheduleStatus;
  assets: Record<string, string>;
};
type Http = {
  id: number;
  phase: string;
  resource_type: string;
  method: string;
  url: string;
  started_at: string;
  received_at: string | null;
  finished_at: string | null;
  status: number | null;
  failure: string | null;
  headers: {
    content_type: string | null;
    cache_control: string | null;
    nosniff: string | null;
    content_length: string | null;
  };
  capture: 'pending' | 'actual_bytes' | 'failed' | 'non_success_headers_only_not_collected';
  body_file: string | null;
  body_sha256: string | null;
  body_bytes: number | null;
};
type Shot = { file: string; sha256: string; bytes: number; width: number; height: number };
function exact(value: object, names: string[]) {
  expect(Object.keys(value).sort()).toEqual([...names].sort());
}
function owned(value: string | undefined) {
  expect(typeof value).toBe('string');
  expect(path.isAbsolute(value!)).toBe(true);
  const resolved = path.resolve(value!);
  expect(resolved.startsWith(ARTIFACTS + path.sep)).toBe(true);
  return resolved;
}
function micros(value: string) {
  const match =
    /^(\d{4}-\d\d-\d\dT(?:[01]\d|2[0-3]):[0-5]\d:[0-5]\d)(?:\.(\d{1,6}))?(?:Z|\+00:00)$/.exec(
      value,
    );
  expect(match).not.toBeNull();
  expect(value.startsWith('0000')).toBe(false);
  const seconds = Date.parse(match![1] + 'Z');
  expect(new Date(seconds).toISOString().slice(0, 19)).toBe(match![1]);
  return BigInt(seconds) * 1000n + BigInt((match![2] ?? '').padEnd(6, '0'));
}
const fixed = (value: BackupScheduleStatus) => {
  const { checked_at, ...rest } = value;
  micros(checked_at);
  return rest;
};
const queryIs = (url: URL, values: Record<string, string>) =>
  [...url.searchParams].length === Object.keys(values).length &&
  Object.entries(values).every(
    ([key, value]) =>
      url.searchParams.getAll(key).length === 1 && url.searchParams.get(key) === value,
  );
function allowedApi(url: URL) {
  if (url.pathname === ENDPOINT) return queryIs(url, {});
  if (['/api/v1/system/scans', '/api/v1/system/incident-monitor'].includes(url.pathname))
    return queryIs(url, { scope: 'fixture' });
  return (
    url.pathname === '/api/v1/system/alerts' &&
    queryIs(url, { scope: 'fixture', status: 'active', limit: '20' })
  );
}
async function loadManifest() {
  const filename = owned(process.env.LAICAI_BACKUP_SCHEDULE_BROWSER_MANIFEST);
  const metadata = await lstat(filename);
  expect(metadata.isFile() && !metadata.isSymbolicLink() && metadata.nlink === 1).toBe(true);
  expect(metadata.size).toBeGreaterThan(0);
  expect(metadata.size).toBeLessThanOrEqual(256 * 1024);
  const bytes = await readFile(filename);
  const value = JSON.parse(bytes.toString('utf8')) as Manifest;
  exact(value, [
    'contract',
    'schema_revision',
    'origin',
    'created_at',
    'identity',
    'status',
    'assets',
  ]);
  expect(value.contract).toBe('local-backup-schedule-browser/v1');
  expect(value.schema_revision).toBe('0046_forward_simulation');
  expect(value.origin).toBe(ORIGIN);
  expect(parseBackupScheduleStatus(value.status)).toEqual(value.status);
  expect(value.status.state).toBe('available');
  if (value.status.state !== 'available') throw new Error('EXPECTED_AVAILABLE_STATUS');
  expect(value.status.plan.task_state).toBe('ready');
  expect(value.status.last_run?.status).toBe('not_due');
  expect(value.status.last_archive?.verification).toBe('toc_only');
  expect(micros(value.status.checked_at)).toBeLessThanOrEqual(micros(value.created_at));
  exact(value.identity, ['database', 'oid', 'owner', 'owner_oid', 'marker', 'system_identifier']);
  expect(value.identity.database).toMatch(/^laicai_test_process_[0-9a-f]{32}$/);
  expect(Number.isSafeInteger(value.identity.oid) && value.identity.oid > 0).toBe(true);
  expect(value.identity.owner).toBe('laicai');
  expect(value.identity.owner_oid).toBe(10);
  expect(value.identity.marker).toMatch(/^laicai-process-smoke-owner:[0-9a-f]{32}$/);
  expect(value.identity.system_identifier).toMatch(/^[1-9][0-9]{0,19}$/);
  const current: Record<string, string> = {
    'index.html': sha(await readFile(new URL('index.html', DIST))),
  };
  for (const filename of (await readdir(new URL('assets/', DIST))).sort()) {
    expect(filename).toMatch(/^[A-Za-z0-9_-][A-Za-z0-9._-]*$/);
    current['assets/' + filename] = sha(await readFile(new URL('assets/' + filename, DIST)));
  }
  expect(Object.keys(current).length).toBeLessThanOrEqual(128);
  expect(value.assets).toEqual(current);
  return { value, hash: sha(bytes) };
}
async function geometry(subject: Locator) {
  const value = await subject.evaluate((node) => {
    const width = document.documentElement.clientWidth;
    const inside = (rect: DOMRect) => rect.left >= -0.5 && rect.right <= width + 0.5;
    const controls = [...node.querySelectorAll('button,summary')]
      .filter((element) => element.getClientRects().length > 0)
      .map((element) => {
        const r = element.getBoundingClientRect();
        return {
          width: r.width,
          height: r.height,
          left: r.left,
          right: r.right,
          inside: inside(r),
        };
      });
    const text: { left: number; right: number }[] = [];
    const walker = document.createTreeWalker(node, NodeFilter.SHOW_TEXT);
    while (walker.nextNode()) {
      const item = walker.currentNode;
      if (!item.textContent?.trim() || !item.parentElement?.getClientRects().length) continue;
      const range = document.createRange();
      range.selectNodeContents(item);
      for (const r of range.getClientRects())
        if (r.width) text.push({ left: r.left, right: r.right });
    }
    return {
      client_width: width,
      scroll_width: document.documentElement.scrollWidth,
      controls,
      text,
    };
  });
  expect(value.scroll_width).toBe(value.client_width);
  expect(value.controls.length).toBe(2);
  for (const control of value.controls) {
    expect(control.width).toBeGreaterThanOrEqual(44);
    expect(control.height).toBeGreaterThanOrEqual(44);
    expect(control.inside).toBe(true);
  }
  for (const text of value.text) {
    expect(text.left).toBeGreaterThanOrEqual(-0.5);
    expect(text.right).toBeLessThanOrEqual(value.client_width + 0.5);
  }
  return value;
}
async function summary(output: string, manifestHash: string) {
  const proofs: { project: string; file: string; sha256: string }[] = [];
  let bodies = 0,
    screenshots = 0,
    documents = 0;
  const assets = new Set<string>();
  for (const project of PROJECTS) {
    let bytes: Buffer;
    try {
      bytes = await readFile(path.join(output, project, 'proof.json'));
    } catch (error) {
      if ((error as NodeJS.ErrnoException).code === 'ENOENT') return;
      throw error;
    }
    const proof = JSON.parse(bytes.toString('utf8'));
    expect(proof.project).toBe(project);
    expect(proof.manifest_sha256).toBe(manifestHash);
    expect(proof.completed && proof.context_closed).toBe(true);
    expect(proof.errors).toEqual([]);
    expect(proof.rejected).toEqual([]);
    bodies += proof.requests.filter((row: Http) => row.capture === 'actual_bytes').length;
    screenshots += proof.screenshots.length;
    for (const row of proof.requests as Http[]) {
      if (row.resource_type === 'document') documents++;
      if (!new URL(row.url).pathname.startsWith('/api/')) assets.add(new URL(row.url).pathname);
    }
    proofs.push({ project, file: project + '/proof.json', sha256: sha(bytes) });
  }
  // The parent's original runner exit/result and descendants proof remain separate authority.
  await writeFile(
    path.join(output, 'summary.json'),
    JSON.stringify(
      {
        contract: 'local-backup-schedule-browser-summary/v1',
        manifest_sha256: manifestHash,
        cases: proofs.length,
        captured_bodies: bodies,
        screenshots,
        documents,
        assets: assets.size,
        proofs,
      },
      null,
      2,
    ),
    { flag: 'wx' },
  );
}

test('normal backup schedule card stays explicit, read-only and complete at each width', async ({
  browser,
}, info) => {
  const loaded = await loadManifest();
  const expected = loaded.value.status;
  if (expected.state !== 'available') throw new Error('EXPECTED_AVAILABLE_STATUS');
  const output = owned(process.env.LAICAI_BACKUP_SCHEDULE_BROWSER_OUTPUT);
  const directory = path.join(output, info.project.name);
  await mkdir(directory, { recursive: false });
  const relative = (file: string) => `${info.project.name}/${file}`;
  const context = await browser.newContext({
    viewport: info.project.use.viewport,
    locale: 'zh-CN',
    reducedMotion: 'reduce',
    serviceWorkers: 'block',
  });
  const page = await context.newPage();
  const startedAt = new Date().toISOString();
  const requests: Http[] = [],
    screenshots: Shot[] = [],
    rejected: string[] = [],
    errors: string[] = [];
  const rows = new Map<Request, Http>();
  let phase = 'initial',
    completed = false,
    closed = false;
  let received: BackupScheduleStatus | null = null;
  const measurements: Record<string, unknown> = {};
  const observations: Record<string, unknown> = {};
  let guardRejections: string[] = [];
  let responseCopy: {
    url: string;
    bytes: number;
    sha256: string;
    error: null;
    body_file: string;
    started_at: string;
    finished_at: string;
  } | null = null;
  page.on('pageerror', () => errors.push('page_error'));
  page.on('request', (request) => {
    const url = new URL(request.url());
    const allowed =
      request.method() === 'GET' &&
      url.origin === ORIGIN &&
      (url.pathname.startsWith('/api/')
        ? allowedApi(url)
        : url.pathname === '/'
          ? queryIs(url, { page: 'market' })
          : !url.search && Object.hasOwn(loaded.value.assets, url.pathname.slice(1)));
    if (!allowed) rejected.push('unknown_request');
    const row: Http = {
      id: requests.length + 1,
      phase,
      resource_type: request.resourceType(),
      method: request.method(),
      url: request.url(),
      started_at: new Date().toISOString(),
      received_at: null,
      finished_at: null,
      status: null,
      failure: null,
      headers: { content_type: null, cache_control: null, nosniff: null, content_length: null },
      capture: 'pending',
      body_file: null,
      body_sha256: null,
      body_bytes: null,
    };
    requests.push(row);
    rows.set(request, row);
  });
  page.on('response', (response) => {
    const row = rows.get(response.request());
    if (!row) {
      errors.push('unbound_response');
      return;
    }
    row.status = response.status();
    row.received_at = new Date().toISOString();
    const headers = response.headers();
    row.headers = {
      content_type: headers['content-type'] ?? null,
      cache_control: headers['cache-control'] ?? null,
      nosniff: headers['x-content-type-options'] ?? null,
      content_length: headers['content-length'] ?? null,
    };
    void capture(response.request(), response).catch(() => {
      const current = rows.get(response.request());
      if (current) {
        current.capture = 'failed';
        current.finished_at = new Date().toISOString();
      }
      errors.push('body_capture_or_validation_failed');
    });
  });
  page.on('requestfailed', (request) => {
    const row = rows.get(request);
    if (row) {
      row.failure = 'request_failed';
      row.capture = 'failed';
      row.finished_at = new Date().toISOString();
    }
    errors.push('request_failed');
  });
  // Start the original Playwright capture on headers, without route or trace interception.
  async function capture(request: Request, response: Awaited<ReturnType<Request['response']>>) {
    const row = rows.get(request);
    if (!row) throw new Error('UNBOUND_REQUEST');
    if (!response) throw new Error('MISSING_RESPONSE');
    if (response.status() !== 200) {
      row.capture = 'non_success_headers_only_not_collected';
      row.finished_at = new Date().toISOString();
      errors.push('non_success_response');
      return;
    }
    const bytes = await response.body();
    expect(bytes.length).toBeGreaterThan(0);
    expect(bytes.length).toBeLessThanOrEqual(8 * 1024 * 1024);
    row.finished_at = new Date().toISOString();
    const url = new URL(row.url);
    if (url.pathname === ENDPOINT) {
      expect(bytes.length).toBeLessThanOrEqual(64 * 1024);
      expect(row.headers.cache_control).toBe('no-store');
      expect(row.headers.content_type).toMatch(/^application\/json(?:;\s*charset=utf-8)?$/i);
      const value = parseBackupScheduleStatus(
        JSON.parse(new TextDecoder('utf-8', { fatal: true }).decode(bytes)),
      );
      expect(fixed(value)).toEqual(fixed(expected));
      expect(micros(value.checked_at)).toBeGreaterThanOrEqual(
        micros(row.started_at) - CLOCK_QUANTIZATION_MICROS,
      );
      expect(micros(value.checked_at)).toBeLessThanOrEqual(
        micros(row.finished_at) + CLOCK_QUANTIZATION_MICROS,
      );
      received = value;
    } else if (!url.pathname.startsWith('/api/'))
      expect(sha(bytes)).toBe(
        loaded.value.assets[url.pathname === '/' ? 'index.html' : url.pathname.slice(1)],
      );
    const filename = `http-${String(row.id).padStart(4, '0')}.bin`;
    await writeFile(path.join(directory, filename), bytes, { flag: 'wx' });
    row.body_file = relative(filename);
    row.body_bytes = bytes.length;
    row.body_sha256 = sha(bytes);
    row.capture = 'actual_bytes';
  }
  async function settle() {
    await expect.poll(() => requests.every((row) => row.capture !== 'pending')).toBe(true);
    expect(errors).toEqual([]);
    expect(rejected).toEqual([]);
    expect(
      requests.every(
        (row) =>
          row.method === 'GET' &&
          row.status === 200 &&
          row.capture === 'actual_bytes' &&
          row.failure === null,
      ),
    ).toBe(true);
  }
  const backupReads = () => requests.filter((row) => new URL(row.url).pathname === ENDPOINT).length;
  async function screenshot(card: Locator, name: string) {
    await expect(card).toBeVisible();
    // Full-document capture at the original top avoids a sticky header covering a tall card.
    await page.evaluate(() => scrollTo({ top: 0, behavior: 'instant' }));
    const bytes = await page.screenshot({
      path: path.join(directory, name),
      fullPage: true,
      animations: 'disabled',
    });
    expect(bytes.subarray(0, 8).equals(Buffer.from([137, 80, 78, 71, 13, 10, 26, 10]))).toBe(true);
    screenshots.push({
      file: relative(name),
      sha256: sha(bytes),
      bytes: bytes.length,
      width: bytes.readUInt32BE(16),
      height: bytes.readUInt32BE(20),
    });
  }
  let primary: unknown = null;
  try {
    await installBackupScheduleNativeReader(page);
    await page.addInitScript(() => {
      localStorage.clear();
      sessionStorage.clear();
      sessionStorage.setItem('laicai.mode', '"demo"');
      Reflect.set(window, '__backupScheduleDocument', crypto.randomUUID());
    });
    await page.goto(ORIGIN + '/?page=market', { waitUntil: 'domcontentloaded' });
    await expect(page.getByRole('button', { name: '预览设置' })).toBeVisible();
    await page.getByRole('button', { name: '预览设置' }).click();
    const card = page.getByRole('region', { name: '每日备份状态', exact: true });
    await expect(card.getByRole('status')).toHaveText('尚未核对');
    await settle();
    expect(backupReads()).toBe(0);
    observations.initial_backup_reads = backupReads();
    phase = 'explicit-check';
    await card.getByRole('button', { name: '核对备份状态' }).click();
    await expect(card.getByRole('status')).toHaveText('已取得计划记录');
    await settle();
    expect(backupReads()).toBe(1);
    expect(received).not.toBeNull();
    await expect(card.getByText('已计划', { exact: true })).toBeVisible();
    await expect(card.getByText('本周期无需新增归档', { exact: true })).toBeVisible();
    await expect(card.getByText('每日03:00 · 北京时间 · 保留30天', { exact: true })).toBeVisible();
    await expect(card.getByText(/需要当前用户登录/)).toBeVisible();
    await expect(card.getByText(/本次未重验归档；恢复另验/)).toBeVisible();
    const next = card.getByText('下次计划', { exact: true }).locator('..');
    if (expected.plan.next_run_at)
      await expect(next.locator('time')).toHaveAttribute('datetime', expected.plan.next_run_at);
    else await expect(next.getByText('—', { exact: true })).toBeVisible();
    await expect(
      card.getByText('最近归档记录', { exact: true }).locator('..').locator('time'),
    ).toHaveAttribute('datetime', expected.last_archive!.completed_at);
    measurements.core = await geometry(card);
    await screenshot(card, 'core.png');
    phase = 'expanded-evidence';
    await card.getByText('查看计划与归档依据', { exact: true }).click();
    const evidence = card.locator('details');
    await expect(evidence).toHaveAttribute('open', '');
    await expect(evidence.getByText(expected.plan.id, { exact: true })).toBeVisible();
    await expect(evidence.getByText(expected.last_run!.id, { exact: true })).toBeVisible();
    await expect(evidence.getByText(expected.last_archive!.id, { exact: true })).toBeVisible();
    for (const clock of [
      expected.plan.created_at,
      expected.last_run!.started_at,
      expected.last_run!.finished_at!,
      expected.last_archive!.completed_at,
    ])
      await expect(evidence.locator(`time[datetime="${clock}"]`).first()).toBeVisible();
    measurements.expanded = await geometry(card);
    await screenshot(card, 'evidence.png');
    observations.explicit_backup_reads = backupReads();
    phase = 'closed-reopened';
    await page.getByRole('button', { name: '预览设置' }).click();
    await expect(card).toHaveCount(0);
    await page.getByRole('button', { name: '预览设置' }).click();
    await expect(card.getByRole('status')).toHaveText('尚未核对');
    await expect(card.getByText('最近归档记录', { exact: true })).toHaveCount(0);
    await settle();
    expect(backupReads()).toBe(1);
    observations.reopened_backup_reads = backupReads();
    observations.mode = await page.getByLabel('数据模式', { exact: true }).inputValue();
    expect(observations.mode).toBe('demo');
    observations.document_id = await page.evaluate(() =>
      Reflect.get(window, '__backupScheduleDocument'),
    );
    expect(
      requests.some((row) => row.resource_type === 'document' && row.capture === 'actual_bytes'),
    ).toBe(true);
    expect(
      requests.some(
        (row) => new URL(row.url).pathname.endsWith('.js') && row.capture === 'actual_bytes',
      ),
    ).toBe(true);
    expect(
      requests.some(
        (row) => new URL(row.url).pathname.endsWith('.css') && row.capture === 'actual_bytes',
      ),
    ).toBe(true);
    guardRejections = await page.evaluate(() =>
      Reflect.get(window, '__laicaiBackupGuardRejections'),
    );
    expect(guardRejections).toEqual([]);
    let copies: BackupResponseCopy[] = [];
    await expect
      .poll(async () => {
        copies = await page.evaluate(() => Reflect.get(window, '__laicaiBackupResponseCopies'));
        return (
          copies.length === 1 &&
          copies[0].finished_at !== null &&
          copies[0].error === null &&
          /^[0-9a-f]{64}$/.test(copies[0].sha256 ?? '') &&
          typeof copies[0].raw_base64 === 'string'
        );
      })
      .toBe(true);
    const original = requests.filter((row) => new URL(row.url).pathname === ENDPOINT);
    expect(original).toHaveLength(1);
    const copy = copies[0],
      bytes = Buffer.from(copy.raw_base64!, 'base64');
    expect(bytes.length).toBeGreaterThan(0);
    expect(bytes.length).toBeLessThanOrEqual(65536);
    expect(bytes.toString('base64')).toBe(copy.raw_base64);
    expect(bytes.length).toBe(copy.bytes);
    expect(sha(bytes)).toBe(copy.sha256);
    expect(copy.url).toBe(original[0].url);
    expect(copy.bytes).toBe(original[0].body_bytes);
    expect(copy.sha256).toBe(original[0].body_sha256);
    expect(bytes.equals(await readFile(path.join(output, original[0].body_file!)))).toBe(true);
    const copyFile = relative('backup-response-copy.bin');
    await writeFile(path.join(output, copyFile), bytes, { flag: 'wx' });
    responseCopy = {
      url: copy.url,
      bytes: copy.bytes,
      sha256: copy.sha256!,
      error: null,
      body_file: copyFile,
      started_at: copy.started_at,
      finished_at: copy.finished_at!,
    };
    completed = true;
  } catch (error) {
    primary = error;
  } finally {
    try {
      await context.close();
      closed = true;
    } catch {
      errors.push('context_close_failed');
    }
    const proof = {
      contract: 'local-backup-schedule-browser-proof/v1',
      project: info.project.name,
      manifest_sha256: loaded.hash,
      started_at: startedAt,
      finished_at: new Date().toISOString(),
      viewport: info.project.use.viewport,
      completed: completed && errors.length === 0,
      context_closed: closed,
      request_guard: 'native-fetch-parameter-guard/v1',
      guard_rejections: guardRejections,
      response_copy_observer: 'single-native-backup-summary-copy/v1',
      response_copy: responseCopy,
      requests,
      screenshots,
      measurements,
      observations,
      rejected,
      errors,
    };
    await writeFile(path.join(directory, 'proof.json'), JSON.stringify(proof, null, 2), {
      flag: 'wx',
    });
  }
  if (primary) throw primary;
  expect(completed && closed).toBe(true);
  expect(errors).toEqual([]);
  await summary(output, loaded.hash);
});
