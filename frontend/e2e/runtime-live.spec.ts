import { createHash } from 'node:crypto';
import fs from 'node:fs/promises';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { expect, test, type Locator, type Page, type Request } from '@playwright/test';
import { EXPECTED_API_SCHEMA, parseApiRuntime, type ApiRuntime } from '../src/platform/api-runtime';

const enabled =
  process.env.LAICAI_RUNTIME_LIVE_E2E === '1' && process.env.LAICAI_E2E_DATABASE_ISOLATED === '1';
// Static skip precedes fixture setup: no browser, manifest read or service connection by default.
test.skip(!enabled, 'Explicit owned runtime API browser opt-ins required');
const origin = 'http://127.0.0.1:8045';
const repository = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '../..');
const hash = (value: Buffer | string) => createHash('sha256').update(value).digest('hex');
const runtimePath = '/api/v1/runtime';
const hex = /^[0-9a-f]{64}$/;

type Manifest = {
  contract: 'local-runtime-browser/v1';
  schema_revision: typeof EXPECTED_API_SCHEMA;
  api_origin: typeof origin;
  created_at: string;
  identity: ApiRuntime;
  assets: Record<string, string>;
};
type RequestEvidence = { method: string; path: string; query: string; status: number | null };
const exact = (value: object, keys: string[]) =>
  expect(Object.keys(value).sort()).toEqual([...keys].sort());
const micros = (value: string) =>
  BigInt(Date.parse(value)) * 1000n +
  BigInt((value.match(/\.(\d+)/)?.[1] ?? '').padEnd(6, '0').slice(3));

function validate(value: unknown): Manifest {
  expect(value !== null && typeof value === 'object' && !Array.isArray(value)).toBe(true);
  const wire = value as Manifest;
  exact(wire, ['contract', 'schema_revision', 'api_origin', 'created_at', 'identity', 'assets']);
  expect(wire.contract).toBe('local-runtime-browser/v1');
  expect(wire.schema_revision).toBe(EXPECTED_API_SCHEMA);
  expect(wire.api_origin).toBe(origin);
  expect(parseApiRuntime(wire.identity)).toEqual(wire.identity);
  expect(wire.identity.schema_revision).toBe(wire.schema_revision);
  // Reuse the same strict UTC/date validator without inventing another public field.
  parseApiRuntime({ ...wire.identity, started_at: wire.created_at });
  expect(micros(wire.identity.started_at)).toBeLessThanOrEqual(micros(wire.created_at));
  expect(
    wire.assets !== null && typeof wire.assets === 'object' && !Array.isArray(wire.assets),
  ).toBe(true);
  expect(Object.keys(wire.assets).length).toBeGreaterThan(0);
  expect(Object.keys(wire.assets).length).toBeLessThanOrEqual(128);
  expect(wire.assets['index.html']).toMatch(hex);
  for (const [name, digest] of Object.entries(wire.assets)) {
    expect(name).toMatch(/^(?:index\.html|assets\/[A-Za-z0-9_-][A-Za-z0-9._-]*)$/);
    expect(name).not.toContain('..');
    expect(digest).toHaveLength(64);
    expect(digest).toMatch(hex);
  }
  return wire;
}

function allowedApi(url: URL) {
  if (url.pathname === runtimePath) return url.search === '';
  if (['/api/v1/system/scans', '/api/v1/system/incident-monitor'].includes(url.pathname))
    return url.search === '?scope=fixture';
  return (
    url.pathname === '/api/v1/system/alerts' &&
    url.search === '?scope=fixture&status=active&limit=20'
  );
}

async function geometry(page: Page, subject: Locator) {
  await expect(subject).toBeVisible();
  const result = await subject.evaluate((root) => {
    const width = document.documentElement.clientWidth;
    let bad = 0;
    for (const node of root.querySelectorAll(
      'button, summary, strong, span, dt, dd, code, p, time',
    )) {
      const element = node as HTMLElement;
      if (!element.getClientRects().length) continue;
      const rect = element.getBoundingClientRect();
      if (
        rect.left < -1 ||
        rect.right > width + 1 ||
        (element.clientWidth > 0 && element.scrollWidth > element.clientWidth + 1)
      )
        bad++;
      const range = document.createRange();
      range.selectNodeContents(element);
      for (const line of range.getClientRects())
        if (line.left < -1 || line.right > width + 1) bad++;
    }
    return { width, bad, overflow: document.documentElement.scrollWidth > width + 1 };
  });
  expect(result.overflow).toBe(false);
  expect(result.bad).toBe(0);
  return result.width;
}

test('explicit settings check reads the actual API process and keeps its limits visible', async ({
  page,
  browser,
}, info) => {
  const filename = process.env.LAICAI_RUNTIME_BROWSER_MANIFEST!;
  expect(path.isAbsolute(filename)).toBe(true);
  expect(path.resolve(filename).startsWith(path.join(repository, 'artifacts') + path.sep)).toBe(
    true,
  );
  expect((await fs.stat(filename)).size).toBeLessThanOrEqual(256 * 1024);
  const raw = await fs.readFile(filename);
  const manifestHash = hash(raw);
  expect(manifestHash).toBe(process.env.LAICAI_RUNTIME_BROWSER_MANIFEST_SHA256);
  const wire = validate(JSON.parse(raw.toString('utf8')));
  const started = new Date().toISOString();
  expect(micros(wire.created_at)).toBeLessThanOrEqual(micros(started));
  const requests: RequestEvidence[] = [],
    rejected: string[] = [],
    errors: string[] = [];
  const byRequest = new WeakMap<Request, RequestEvidence>();
  page.on('request', (request) => {
    const url = new URL(request.url());
    const entry = { method: request.method(), path: url.pathname, query: url.search, status: null };
    requests.push(entry);
    byRequest.set(request, entry);
  });
  page.on('response', (response) => {
    const entry = byRequest.get(response.request());
    if (entry) entry.status = response.status();
  });
  page.on('pageerror', () => errors.push('pageerror'));
  await page.routeWebSocket('**/*', (socket) => {
    rejected.push('WEBSOCKET');
    socket.close();
  });
  await page.route('**/*', async (route) => {
    const request = route.request(),
      url = new URL(request.url());
    const asset = url.pathname === '/' ? 'index.html' : url.pathname.slice(1);
    const allowed =
      url.origin === origin &&
      ['GET', 'HEAD'].includes(request.method()) &&
      (url.pathname.startsWith('/api/')
        ? allowedApi(url)
        : Object.hasOwn(wire.assets, asset) &&
          (url.pathname === '/' ? ['', '?page=market'].includes(url.search) : url.search === ''));
    if (!allowed) {
      rejected.push(`${request.method()} ${url.pathname}`);
      await route.abort('blockedbyclient');
    } else await route.continue();
  });
  await page.addInitScript(() => sessionStorage.setItem('laicai.mode', '"demo"'));
  const runtimeRequests = () => requests.filter((entry) => entry.path === runtimePath);
  await page.goto('/?page=market', { waitUntil: 'networkidle' });
  await expect(page.getByText('视觉预览 · 演示数据', { exact: true })).toBeVisible();
  await expect(page.getByText('42.60', { exact: true })).toBeVisible();
  expect(runtimeRequests()).toHaveLength(0);
  expect(await page.getByRole('region', { name: 'API连接诊断' }).count()).toBe(0);
  await page.getByRole('button', { name: '预览设置', exact: true }).click();
  const diagnostic = page.getByRole('region', { name: 'API连接诊断', exact: true });
  await expect(diagnostic.getByRole('status')).toHaveText('尚未核对');
  expect(runtimeRequests()).toHaveLength(0);
  const runtimeResponse = page.waitForResponse(
    (response) => new URL(response.url()).pathname === runtimePath,
  );
  await diagnostic.getByRole('button', { name: '核对API版本', exact: true }).click();
  const response = await runtimeResponse;
  expect(response.status()).toBe(200);
  expect(new URL(response.url()).origin).toBe(origin);
  expect(new URL(response.url()).search).toBe('');
  expect(response.headers()['cache-control']).toBe('no-store');
  expect(response.headers()['content-type']).toMatch(/^application\/json(?:;|$)/i);
  const runtime: unknown = await response.json();
  expect(parseApiRuntime(runtime)).toEqual(wire.identity);
  await expect(diagnostic.getByRole('status')).toHaveText('API结构版本一致');
  await expect(
    diagnostic.getByText(
      '源文件与配置目标由启动脚本比较；这里不证明实际数据库身份、Worker版本或权限。',
      { exact: true },
    ),
  ).toBeVisible();
  await expect(page.getByLabel('数据模式', { exact: true })).toHaveValue('demo');
  expect(runtimeRequests()).toEqual([{ method: 'GET', path: runtimePath, query: '', status: 200 }]);
  const width = await geometry(page, diagnostic);
  const screenshots: Record<string, string> = {};
  screenshots['summary.png'] = hash(
    await page.screenshot({ path: info.outputPath('summary.png'), animations: 'disabled' }),
  );
  await diagnostic.getByText('查看API进程依据', { exact: true }).click();
  const details = diagnostic.locator('details');
  for (const value of [
    wire.identity.source_fingerprint,
    wire.identity.database_target_fingerprint,
    wire.identity.api_instance_id,
    wire.identity.started_at,
  ])
    await expect(details.getByText(value, { exact: true })).toBeVisible();
  await expect(details.locator(`time[datetime="${wire.identity.started_at}"]`)).toHaveText(
    wire.identity.started_at,
  );
  await geometry(page, diagnostic);
  screenshots['details.png'] = hash(
    await diagnostic.screenshot({ path: info.outputPath('details.png'), animations: 'disabled' }),
  );

  const assets: Record<string, string> = {};
  for (const [name, digest] of Object.entries(wire.assets)) {
    const assetPath = name === 'index.html' ? '/' : `/${name}`;
    // APIRequestContext is not covered by page.route: targets are fixed and redirects forbidden.
    const assetResponse = await page.request.get(`${origin}${assetPath}`, {
      maxRedirects: 0,
      timeout: 5_000,
    });
    requests.push({ method: 'GET', path: assetPath, query: '', status: assetResponse.status() });
    expect(assetResponse.status()).toBe(200);
    assets[name] = hash(await assetResponse.body());
    expect(assets[name]).toBe(digest);
  }
  expect(assets).toEqual(wire.assets);
  expect(runtimeRequests()).toHaveLength(1);
  expect(
    requests.every((entry) => ['GET', 'HEAD'].includes(entry.method) && entry.status === 200),
  ).toBe(true);
  expect(rejected).toEqual([]);
  expect(errors).toEqual([]);
  await fs.writeFile(
    info.outputPath('runtime-proof.json'),
    JSON.stringify({
      contract: 'local-runtime-browser-proof/v1',
      project: info.project.name,
      manifest_sha256: manifestHash,
      started_at: started,
      finished_at: new Date().toISOString(),
      browser_version: browser.version(),
      viewport: page.viewportSize(),
      client_width: width,
      layout_checked: true,
      initial_runtime_gets: 0,
      settings_runtime_gets: 0,
      clicked_runtime_gets: 1,
      runtime,
      requests,
      assets,
      screenshots,
      rejected,
      page_errors: errors,
    }) + '\n',
    { flag: 'wx' },
  );
});
