/** Normal owned API and built UI. No response replay, source IO or browser clock patch. */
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
import { parseApiRuntime, type ApiRuntime } from '../src/platform/api-runtime';
import type { Draft } from '../src/strategies/api';
import {
  normalizeOverviewOptions,
  OVERVIEW_DEFAULTS,
  overviewMicros,
  parseStrategyOverview,
  type OverviewFilters,
  type OverviewOptions,
  type StrategyOverviewResponse,
} from '../src/strategies/overview-api';
import { parseFocusedRelease } from '../src/strategies/release-focus-api';
import { strategyTargetUrl } from '../src/strategies/strategy-links';

const enabled =
  process.env.LAICAI_STRATEGY_OVERVIEW_SERVICE_E2E === '1' &&
  process.env.LAICAI_E2E_DATABASE_ISOLATED === '1';
// A clean checkout does not read ignored files, open a browser or connect to a service.
test.skip(!enabled, 'Explicit isolated normal strategy service browser opt-ins required');
const ORIGIN = 'http://127.0.0.1:8046';
const REAL = '/?page=strategies';
const FIXTURE = '/?page=strategies&strategy_scope=fixture';
const OVERVIEW = '/api/v1/strategies/overview';
const CONTROL = 'strategy-overview-live-control/v1';
const repository = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '../..');
const hash = (value: Buffer | string) => createHash('sha256').update(value).digest('hex');
const exact = (value: object, keys: string[]) =>
  expect(Object.keys(value).sort()).toEqual([...keys].sort());
const stamp = () => new Date().toISOString();
const uuid = /^[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}$/;
type Manifest = {
  contract: 'strategy-overview-live/v1';
  api_origin: typeof ORIGIN;
  created_at: string;
  runtime: ApiRuntime;
  assets: Record<string, string>;
  expected: {
    overview: StrategyOverviewResponse;
    editor: Draft;
    targets: {
      first_release_id: string;
      second_release_id: string;
      momentum_release_id: string;
      archived_release_id: string;
    };
  };
  control_nonce: string;
};
type Control = {
  contract: typeof CONTROL;
  phase: 'stopped' | 'restarted';
  nonce: string;
  manifest_sha256: string;
  stopped_at?: string;
  runtime?: ApiRuntime;
};
type Call = {
  method: string;
  path: string;
  query: string;
  started_at: string;
  finished_at: string | null;
  status: number | null;
  failed: boolean;
};

function validate(value: unknown): Manifest {
  expect(value !== null && typeof value === 'object' && !Array.isArray(value)).toBe(true);
  const wire = value as Manifest;
  exact(wire, [
    'contract',
    'api_origin',
    'created_at',
    'runtime',
    'assets',
    'expected',
    'control_nonce',
  ]);
  expect(wire.contract).toBe('strategy-overview-live/v1');
  expect(wire.api_origin).toBe(ORIGIN);
  expect(overviewMicros(wire.created_at)).not.toBeNull();
  expect(parseApiRuntime(wire.runtime)).toEqual(wire.runtime);
  expect(wire.runtime.schema_revision).toBe('0046_forward_simulation');
  expect(overviewMicros(wire.runtime.started_at)!).toBeLessThanOrEqual(
    overviewMicros(wire.created_at)!,
  );
  expect(wire.control_nonce).toMatch(/^[A-Za-z0-9_-]{16,128}$/);
  exact(wire.expected, ['overview', 'editor', 'targets']);
  const source = parseStrategyOverview(wire.expected.overview, {
    scope: 'fixture',
    include_archived: true,
  });
  expect(overviewMicros(source.checked_at)!).toBeLessThanOrEqual(overviewMicros(wire.created_at)!);
  exact(wire.expected.targets, [
    'first_release_id',
    'second_release_id',
    'momentum_release_id',
    'archived_release_id',
  ]);
  const targets = Object.values(wire.expected.targets);
  expect(new Set(targets).size).toBe(4);
  for (const id of targets) {
    expect(id).toMatch(uuid);
    expect(source.items.some((item) => item.release.id === id)).toBe(true);
  }
  const first = source.items.find(
    (item) => item.release.id === wire.expected.targets.first_release_id,
  )!;
  const second = source.items.find(
    (item) => item.release.id === wire.expected.targets.second_release_id,
  )!;
  expect(first.release.draft_id).toBe(second.release.draft_id);
  expect(first.release.version).toBe(1);
  expect(second.release.version).toBe(2);
  expect(first.release.archived).toBe(false);
  expect(
    source.items.find((item) => item.release.id === wire.expected.targets.momentum_release_id)!
      .release.config.algorithm_id,
  ).toBe('price-momentum');
  expect(
    source.items.find((item) => item.release.id === wire.expected.targets.archived_release_id)!
      .release.archived,
  ).toBe(true);
  const editor = wire.expected.editor;
  exact(editor, [
    'id',
    'revision',
    'status',
    'config',
    'validation',
    'created_at',
    'updated_at',
    'origin_release_id',
  ]);
  expect(editor.id).toMatch(uuid);
  expect(editor.status).toBe('draft');
  expect(editor.validation).toBeNull();
  expect(editor.origin_release_id).toBeNull();
  expect(editor.config.name.length).toBeGreaterThan(0);
  expect(source.items.every((item) => item.release.draft_id !== editor.id)).toBe(true);
  for (const value of [editor.created_at, editor.updated_at]) {
    expect(overviewMicros(value)).not.toBeNull();
    expect(overviewMicros(value)!).toBeLessThanOrEqual(overviewMicros(wire.created_at)!);
  }
  expect(
    wire.assets !== null && typeof wire.assets === 'object' && !Array.isArray(wire.assets),
  ).toBe(true);
  expect(Object.keys(wire.assets).length).toBeGreaterThan(0);
  expect(Object.keys(wire.assets).length).toBeLessThanOrEqual(128);
  expect(wire.assets['index.html']).toMatch(/^[a-f0-9]{64}$/);
  for (const [name, digest] of Object.entries(wire.assets)) {
    expect(name).toMatch(/^(?:index\.html|assets\/[A-Za-z0-9_-][A-Za-z0-9._-]*)$/);
    expect(name).not.toContain('..');
    expect(digest).toMatch(/^[a-f0-9]{64}$/);
  }
  return wire;
}
function queryOptions(url: URL): OverviewOptions {
  const entries = [...url.searchParams];
  expect(new Set(entries.map(([key]) => key)).size).toBe(entries.length);
  expect(entries.every(([key]) => ['scope', ...Object.keys(OVERVIEW_DEFAULTS)].includes(key))).toBe(
    true,
  );
  expect(['false', 'true']).toContain(url.searchParams.get('include_archived'));
  const value = {
    ...Object.fromEntries(entries),
    include_archived: url.searchParams.get('include_archived') === 'true',
  } as OverviewOptions;
  normalizeOverviewOptions(value);
  return value;
}
function marketSpecific(name: string) {
  return (
    name.startsWith('/api/v1/instruments/') ||
    name.startsWith('/api/v1/market-') ||
    ['/api/v1/watchlist', '/api/v1/research/collection-status'].includes(name)
  );
}
// The visible editor's shared instrument directory is not a hidden market read.
for (const name of [
  '/api/v1/instruments/XSHG:510300/bars',
  '/api/v1/market-categories',
  '/api/v1/watchlist',
  '/api/v1/research/collection-status',
])
  expect(marketSpecific(name)).toBe(true);
for (const name of ['/api/v1/instruments', OVERVIEW, '/api/v1/system/alerts'])
  expect(marketSpecific(name)).toBe(false);
function windowsSharedRead(error: unknown, platform: string = process.platform) {
  return (
    platform === 'win32' &&
    error instanceof Error &&
    'code' in error &&
    ['EACCES', 'EPERM'].includes(String(error.code))
  );
}
function sharingRetryAvailable(startedAt: number, now: number) {
  return (
    Number.isFinite(startedAt) && Number.isFinite(now) && now >= startedAt && now - startedAt < 2000
  );
}
// Only these Windows file-sharing errors get a short monotonic retry, never malformed controls.
for (const code of ['EACCES', 'EPERM']) {
  const error = Object.assign(new Error('CONTROL_READ'), { code });
  expect(windowsSharedRead(error, 'win32')).toBe(true);
  expect(windowsSharedRead(error, 'linux')).toBe(false);
}
for (const code of ['ENOENT', 'EIO', 'EINVAL'])
  expect(windowsSharedRead(Object.assign(new Error('CONTROL_READ'), { code }), 'win32')).toBe(
    false,
  );
expect(windowsSharedRead(new SyntaxError('INVALID_CONTROL_JSON'), 'win32')).toBe(false);
expect(sharingRetryAvailable(100, 100)).toBe(true);
expect(sharingRetryAvailable(100, 2099)).toBe(true);
expect(sharingRetryAvailable(100, 2100)).toBe(false);
expect(sharingRetryAvailable(100, 99)).toBe(false);
function allowedApi(url: URL, wire: Manifest) {
  const name = decodeURIComponent(url.pathname),
    query = url.searchParams;
  if (name === OVERVIEW) {
    queryOptions(url);
    return true;
  }
  if (
    [
      '/api/v1/runtime',
      '/api/v1/strategies/templates',
      '/api/v1/strategies/drafts',
      '/api/v1/instruments',
    ].includes(name)
  )
    return url.search === '';
  if (name === `/api/v1/strategies/drafts/${wire.expected.editor.id}`) return url.search === '';
  if (name === '/api/v1/strategies/releases')
    return (
      [...query].length === 2 &&
      query.getAll('draft_id').length === 1 &&
      query.get('draft_id') === wire.expected.editor.id &&
      query.getAll('include_archived').length === 1 &&
      query.get('include_archived') === 'true'
    );
  if (
    wire.expected.overview.items.some(
      (item) => name === `/api/v1/strategies/releases/${item.release.id}`,
    )
  )
    return url.search === '';
  // The current exact-release page also mounts independent readonly readers.
  // Admit only this test's explicitly opened version; responses still come
  // from the owned normal API and remain subject to the original HTTP audit.
  const focused = wire.expected.overview.items.find(
    (item) => item.release.id === wire.expected.targets.first_release_id,
  )!;
  const prefix = `/api/v1/strategies/releases/${focused.release.id}`;
  if (name === `${prefix}/runtime`) return url.search === '';
  if (name === `${prefix}/observations`)
    return (
      [...query].length === 1 && query.getAll('limit').length === 1 && query.get('limit') === '20'
    );
  if (name === `${prefix}/accounts` || name === `${prefix}/backtests`) {
    const expected = {
      scope: 'fixture',
      instrument_id: focused.instrument.id,
      limit: '20',
      ...(name === `${prefix}/accounts` ? { include_archived: 'true' } : {}),
    };
    return (
      [...query].length === Object.keys(expected).length &&
      Object.entries(expected).every(
        ([key, value]) => query.getAll(key).length === 1 && query.get(key) === value,
      )
    );
  }
  if (['/api/v1/system/scans', '/api/v1/system/incident-monitor'].includes(name))
    return url.search === '?scope=real';
  if (name === '/api/v1/system/alerts') return url.search === '?scope=real&status=active&limit=20';
  return false;
}
function selected(source: StrategyOverviewResponse, filters: OverviewFilters) {
  return source.items.filter(
    ({ release, instrument, category_ids, runtime }) =>
      (filters.include_archived || !release.archived) &&
      (!filters.category_id || category_ids.includes(filters.category_id)) &&
      (!filters.asset_type || instrument.asset_type === filters.asset_type) &&
      (!filters.algorithm_id || release.config.algorithm_id === filters.algorithm_id) &&
      (!filters.desired_state || runtime.instance.desired_state === filters.desired_state) &&
      (!filters.actual_state || runtime.instance.actual_state === filters.actual_state) &&
      (!filters.q ||
        [release.config.name, release.config.hypothesis, instrument.name, instrument.id].some(
          (value) => value.toLowerCase().includes(filters.q.toLowerCase()),
        )),
  );
}
async function geometry(page: Page, subject: Locator) {
  const result = await subject.evaluate((root) => {
    const width = document.documentElement.clientWidth;
    const bad = [root, ...root.querySelectorAll('*')].flatMap((node) => {
      const element = node as HTMLElement;
      if (!element.getClientRects().length || getComputedStyle(element).visibility === 'hidden')
        return [];
      const rect = element.getBoundingClientRect();
      return rect.left < -1 ||
        rect.right > width + 1 ||
        (element.clientWidth > 0 && element.scrollWidth > element.clientWidth + 1)
        ? [{ tag: element.tagName, left: rect.left, right: rect.right }]
        : [];
    });
    return { client_width: width, scroll_width: document.documentElement.scrollWidth, bad };
  });
  expect(result.bad).toEqual([]);
  expect(result.scroll_width).toBeLessThanOrEqual(result.client_width + 1);
  return result;
}

test('normal API versions, dirty editing, actual service stop and distinct restart', async ({
  page,
  browser,
}, info) => {
  const filename = process.env.LAICAI_STRATEGY_OVERVIEW_SERVICE_MANIFEST!;
  expect(path.isAbsolute(filename)).toBe(true);
  expect(path.resolve(filename).startsWith(path.join(repository, 'artifacts') + path.sep)).toBe(
    true,
  );
  expect((await fs.stat(filename)).size).toBeLessThanOrEqual(4 * 1024 * 1024);
  const bytes = await fs.readFile(filename),
    manifestHash = hash(bytes);
  expect(manifestHash).toBe(process.env.LAICAI_STRATEGY_OVERVIEW_SERVICE_MANIFEST_SHA256);
  const wire = validate(JSON.parse(bytes.toString('utf8'))),
    controlDirectory = path.dirname(filename);
  const started = stamp();
  expect(overviewMicros(wire.created_at)!).toBeLessThanOrEqual(overviewMicros(started)!);
  const calls: Call[] = [],
    rejected: string[] = [],
    pageErrors: string[] = [],
    responseErrors: string[] = [];
  const requests = new WeakMap<Request, Call>();
  const assets: Record<string, string> = {},
    http: {
      path: string;
      query: string;
      status: number;
      received_at: string;
      sha256: string;
      raw_base64: string;
      body: unknown;
    }[] = [];
  const pending: Promise<void>[] = [];
  const stages: Record<string, string> = { started };
  let rawBytes = 0;
  page.on('request', (request) => {
    const url = new URL(request.url());
    const call: Call = {
      method: request.method(),
      path: decodeURIComponent(url.pathname),
      query: url.search,
      started_at: stamp(),
      finished_at: null,
      status: null,
      failed: false,
    };
    calls.push(call);
    requests.set(request, call);
  });
  page.on('requestfailed', (request) => {
    const call = requests.get(request);
    if (call) {
      call.failed = true;
      call.finished_at = stamp();
    }
  });
  page.on('response', (response) => {
    const call = requests.get(response.request());
    if (call) {
      call.status = response.status();
      call.finished_at = stamp();
    }
    const task = (async () => {
      const url = new URL(response.url());
      if (url.origin !== ORIGIN) return;
      const body = await response.body();
      if (!url.pathname.startsWith('/api/')) {
        const name = url.pathname === '/' ? 'index.html' : url.pathname.slice(1);
        expect(response.status()).toBe(200);
        expect(hash(body)).toBe(wire.assets[name]);
        assets[name] = hash(body);
      } else {
        rawBytes += body.length;
        expect(rawBytes).toBeLessThanOrEqual(4 * 1024 * 1024);
        expect(response.status()).toBe(200);
        let parsed: unknown = null;
        try {
          parsed = JSON.parse(body.toString('utf8'));
        } catch {
          throw new Error('NON_JSON_PUBLIC_HTTP');
        }
        http.push({
          path: decodeURIComponent(url.pathname),
          query: url.search,
          status: response.status(),
          received_at: stamp(),
          sha256: hash(body),
          raw_base64: body.toString('base64'),
          body: parsed,
        });
      }
    })().catch(() => {
      responseErrors.push('HTTP_RESPONSE_VERIFICATION_FAILED');
    });
    pending.push(task);
  });
  page.on('pageerror', () => pageErrors.push('PAGE_ERROR'));
  await page.routeWebSocket('**/*', (socket) => {
    rejected.push('WEBSOCKET');
    socket.close();
  });
  await page.route('**/*', async (route) => {
    const request = route.request(),
      url = new URL(request.url());
    const name = url.pathname === '/' ? 'index.html' : url.pathname.slice(1);
    const documentTarget =
      url.pathname === '/' &&
      (url.search === '' ||
        url.search === new URL(REAL, ORIGIN).search ||
        url.search === new URL(FIXTURE, ORIGIN).search ||
        (() => {
          const params = url.searchParams;
          return (
            params.get('page') === 'strategies' &&
            params.get('strategy_scope') === 'fixture' &&
            params.get('release_scope') === 'fixture' &&
            params.get('strategy_from') === 'strategies' &&
            wire.expected.overview.items.some(
              (item) =>
                params.get('release') === item.release.id &&
                params.get('release_instrument') === item.instrument.id,
            ) &&
            [...params.keys()].every((key) =>
              [
                'page',
                'strategy_scope',
                'release',
                'release_scope',
                'release_instrument',
                'strategy_from',
              ].includes(key),
            ) &&
            [...params.keys()].length === 6
          );
        })());
    const allowed =
      url.origin === ORIGIN &&
      request.method() === 'GET' &&
      (url.pathname.startsWith('/api/')
        ? (() => {
            try {
              return allowedApi(url, wire);
            } catch {
              return false;
            }
          })()
        : Object.hasOwn(wire.assets, name) &&
          (url.pathname === '/' ? documentTarget : url.search === ''));
    if (!allowed) {
      rejected.push(`${request.method()} ${decodeURIComponent(url.pathname)}${url.search}`);
      await route.abort('blockedbyclient');
    } else await route.continue();
  });
  await page.addInitScript(() => {
    sessionStorage.clear();
    localStorage.clear();
    sessionStorage.setItem('laicai.mode', '"real"');
  });
  const overview = page.getByTestId('strategy-overview');
  async function overviewResponse(response: Response, options: OverviewOptions) {
    expect(response.status()).toBe(200);
    expect(response.headers()['cache-control']).toBe('no-store');
    expect(response.headers()['content-type']).toMatch(/^application\/json(?:;|$)/i);
    const body = parseStrategyOverview(await response.json(), options);
    expect(overviewMicros(body.checked_at)!).toBeLessThanOrEqual(BigInt(Date.now()) * 1000n + 999n);
    const normalized = normalizeOverviewOptions(options);
    const expected =
      normalized.scope === 'real' ? [] : selected(wire.expected.overview, normalized.filters);
    expect(body.items.map((item) => item.release.id).sort()).toEqual(
      expected.map((item) => item.release.id).sort(),
    );
    for (const item of body.items) {
      const original = expected.find((row) => row.release.id === item.release.id)!;
      expect(item.release).toEqual(original.release);
      expect(item.instrument).toEqual(original.instrument);
      expect(item.category_ids).toEqual(original.category_ids);
      expect(item.visible_account_count).toBe(original.visible_account_count);
      expect({ ...item.runtime, checked_at: original.runtime.checked_at }).toEqual(
        original.runtime,
      );
    }
    return body;
  }
  async function readOverview(action: () => Promise<unknown>, options: OverviewOptions) {
    const response = page.waitForResponse((item) => {
      const url = new URL(item.url());
      return (
        url.pathname === OVERVIEW &&
        JSON.stringify(normalizeOverviewOptions(queryOptions(url))) ===
          JSON.stringify(normalizeOverviewOptions(options))
      );
    });
    await action();
    const body = await overviewResponse(await response, options);
    await expect(overview).toHaveAttribute('data-current', 'true');
    return body;
  }
  async function runtime(expected: ApiRuntime) {
    await page.getByRole('button', { name: '预览设置', exact: true }).click();
    const diagnostic = page.getByRole('region', { name: 'API连接诊断', exact: true });
    const response = page.waitForResponse(
      (item) => new URL(item.url()).pathname === '/api/v1/runtime',
    );
    await diagnostic.getByRole('button', { name: '核对API版本', exact: true }).click();
    const actual = await response;
    expect(actual.status()).toBe(200);
    expect(actual.headers()['cache-control']).toBe('no-store');
    const value = parseApiRuntime(await actual.json());
    expect(value).toEqual(expected);
    await expect(diagnostic.getByRole('status')).toHaveText('API结构版本一致');
    await page.getByRole('button', { name: '预览设置', exact: true }).click();
    return value;
  }
  async function signal(phase: 'ready' | 'offline') {
    const filename = path.join(controlDirectory, `browser-${phase}-${info.project.name}.json`);
    await expect(fs.stat(filename)).rejects.toMatchObject({ code: 'ENOENT' });
    const pendingFile = filename + '.pending';
    await fs.writeFile(
      pendingFile,
      JSON.stringify({
        contract: CONTROL,
        phase,
        project: info.project.name,
        nonce: wire.control_nonce,
        manifest_sha256: manifestHash,
      }) + '\n',
      { flag: 'wx' },
    );
    await fs.rename(pendingFile, filename);
  }
  async function waitControl(phase: 'stopped' | 'restarted') {
    const target = path.join(controlDirectory, `server-${phase}.json`);
    let result: Control | undefined;
    const deadline = performance.now() + 40_000;
    let sharingStarted: number | undefined;
    while (result === undefined) {
      const now = performance.now();
      if (now >= deadline) throw new Error('CONTROL_FILE_WAIT_TIMEOUT');
      if (sharingStarted !== undefined && !sharingRetryAvailable(sharingStarted, now))
        throw new Error('CONTROL_SHARED_READ_TIMEOUT');
      let raw: string;
      try {
        const stat = await fs.stat(target);
        expect(stat.size).toBeLessThanOrEqual(8192);
        raw = await fs.readFile(target, 'utf8');
      } catch (error) {
        if ((error as NodeJS.ErrnoException).code !== 'ENOENT') {
          if (!windowsSharedRead(error)) throw error;
          sharingStarted ??= performance.now();
        }
        const remaining = Math.min(
          deadline - performance.now(),
          sharingStarted === undefined ? 100 : 2000 - (performance.now() - sharingStarted),
        );
        if (remaining > 0)
          await new Promise((resolve) => setTimeout(resolve, Math.min(100, remaining)));
        continue;
      }
      if (performance.now() >= deadline) throw new Error('CONTROL_FILE_WAIT_TIMEOUT');
      if (sharingStarted !== undefined && !sharingRetryAvailable(sharingStarted, performance.now()))
        throw new Error('CONTROL_SHARED_READ_TIMEOUT');
      // Parsing and identity validation are outside the retry boundary: never retry bad contents.
      result = JSON.parse(raw) as Control;
    }
    exact(result!, [
      'contract',
      'phase',
      'nonce',
      'manifest_sha256',
      phase === 'stopped' ? 'stopped_at' : 'runtime',
    ]);
    expect(result!.contract).toBe(CONTROL);
    expect(result!.phase).toBe(phase);
    expect(result!.nonce).toBe(wire.control_nonce);
    expect(result!.manifest_sha256).toBe(manifestHash);
    return result!;
  }
  const screenshots: Record<string, string> = {};
  const layouts: Record<string, Awaited<ReturnType<typeof geometry>>> = {};
  async function screenshot(name: string, top = true) {
    if (top) {
      await page.evaluate(() => window.scrollTo(0, 0));
      await expect.poll(() => page.evaluate(() => window.scrollY)).toBe(0);
    }
    layouts[name] = await geometry(page, overview);
    if (name === 'normal' && [1440, 390].includes(page.viewportSize()!.width)) {
      const core = await overview
        .locator('.strategy-overview-row')
        .first()
        .locator('.sov-summary > div')
        .evaluateAll((nodes) =>
          nodes.slice(0, 3).map((node) => {
            const rect = node.getBoundingClientRect();
            const header = document.querySelector('.site-header')!.getBoundingClientRect();
            const hit = document.elementFromPoint(
              rect.left + rect.width / 2,
              rect.top + rect.height / 2,
            );
            return {
              top: rect.top,
              bottom: rect.bottom,
              header_bottom: header.bottom,
              viewport_height: document.documentElement.clientHeight,
              uncovered: hit !== null && node.contains(hit),
            };
          }),
        );
      await fs.writeFile(
        info.outputPath('core-geometry.json'),
        JSON.stringify(core, null, 2) + '\n',
        { flag: 'wx' },
      );
      expect(core).toHaveLength(3);
      expect(
        core.filter(
          (rect) =>
            rect.top < rect.header_bottom || rect.bottom > rect.viewport_height || !rect.uncovered,
        ),
      ).toEqual([]);
    }
    screenshots[name + '.png'] = hash(
      await page.screenshot({ path: info.outputPath(name + '.png'), animations: 'disabled' }),
    );
  }

  const defaultReal = await readOverview(() => page.goto(REAL, { waitUntil: 'networkidle' }), {
    scope: 'real',
  });
  expect(defaultReal.total).toBe(0);
  await expect(overview.locator('[data-release-id]')).toHaveCount(0);
  await readOverview(() => page.goto(FIXTURE, { waitUntil: 'networkidle' }), { scope: 'fixture' });
  await expect(
    page.getByText('显式 TEST 夹具范围 · 非真实运行或业绩', { exact: true }),
  ).toBeVisible();
  const initialRuntime = await runtime(wire.runtime);
  await screenshot('normal');
  const firstId = wire.expected.targets.first_release_id;
  const original = wire.expected.overview.items.find((item) => item.release.id === firstId)!;
  const more = overview.getByRole('button', { name: /^展开更多发布版本/ });
  while (await more.count()) await more.click();
  const first = overview.locator(`[data-release-id="${firstId}"]`);
  await first.locator('summary').click();
  await expect(first.locator('details[open]')).toContainText(original.release.id);
  await expect(first.locator('details[open]')).toContainText(original.release.config_hash);
  await first.locator('summary').scrollIntoViewIfNeeded();
  await screenshot('details', false);
  const link = first.getByRole('link', { name: '查看固定版本', exact: true });
  expect(await link.getAttribute('href')).toBe(
    strategyTargetUrl(
      {
        kind: 'release',
        releaseId: firstId,
        scope: 'fixture',
        instrumentId: original.instrument.id,
      },
      ORIGIN + FIXTURE,
    ),
  );
  const focusResponse = page.waitForResponse(
    (response) =>
      decodeURIComponent(new URL(response.url()).pathname) ===
      `/api/v1/strategies/releases/${firstId}`,
  );
  await link.click();
  const focus = await focusResponse;
  expect(focus.status()).toBe(200);
  const focused = parseFocusedRelease(await focus.json(), {
    releaseId: firstId,
    scope: 'fixture',
    instrumentId: original.instrument.id,
  });
  expect(focused.config).toEqual(original.release.config);
  expect(focused.config_hash).toBe(original.release.config_hash);
  expect(focused.strategy_version_id).toBe(original.release.strategy_version_id);
  await expect(
    page.getByRole('heading', { level: 1, name: original.release.config.name, exact: true }),
  ).toBeVisible();
  await expect(page.getByRole('region', { name: '精确发布概览' })).toContainText('只读发布');
  await expect(page.getByRole('textbox')).toHaveCount(0);
  await readOverview(() => page.getByRole('button', { name: '返回上一页', exact: true }).click(), {
    scope: 'fixture',
  });
  expect(new URL(page.url()).searchParams.get('strategy_scope')).toBe('fixture');
  expect(new URL(page.url()).searchParams.has('release')).toBe(false);
  const input = page.getByLabel('策略名称', { exact: true });
  await expect(input).toHaveValue(wire.expected.editor.config.name);
  const dirty = `本地未提交修改 · ${info.project.name}`;
  await input.fill(dirty);
  const editorNode = await input.elementHandle();
  const sameEditor = async () => {
    expect(
      await editorNode!.evaluate(
        (node, value) => node.isConnected && (node as HTMLInputElement).value === value,
        dirty,
      ),
    ).toBe(true);
    await expect(input).toHaveValue(dirty);
  };
  const panel = overview.locator('.sov-filter-panel');
  await panel.locator(':scope > summary').focus();
  await page.keyboard.press('Enter');
  await expect(panel).toHaveAttribute('open');
  await overview.locator('.sov-more-filters > summary').click();
  expect(wire.expected.overview.categories.length).toBeGreaterThan(0);
  const cases: Partial<OverviewFilters>[] = [
    { q: original.release.config.name },
    { algorithm_id: 'price-momentum' },
    { actual_state: original.runtime.instance.actual_state },
    { category_id: wire.expected.overview.categories[0].id },
    { asset_type: original.instrument.asset_type },
    { desired_state: 'paused' },
    { include_archived: true },
    { sort: 'name' },
    {},
  ];
  let baseline!: StrategyOverviewResponse;
  for (const value of cases) {
    const filters = { ...OVERVIEW_DEFAULTS, ...value };
    await overview.getByLabel('搜索策略或品种', { exact: true }).fill(filters.q);
    for (const [label, key] of [
      ['总览算法类型', 'algorithm_id'],
      ['总览核验状态', 'actual_state'],
      ['总览市场分类', 'category_id'],
      ['总览工具类型', 'asset_type'],
      ['总览配置意图', 'desired_state'],
      ['总览排序', 'sort'],
    ] as const)
      await overview.getByLabel(label, { exact: true }).selectOption(filters[key] ?? '');
    await overview.getByLabel('含已归档', { exact: true }).setChecked(filters.include_archived);
    baseline = await readOverview(
      () => overview.getByRole('button', { name: '应用筛选', exact: true }).click(),
      { scope: 'fixture', ...filters },
    );
    await sameEditor();
    await expect(overview.getByRole('link', { name: '查看固定版本', exact: true })).toHaveCount(0);
    for (const button of await overview
      .getByRole('button', { name: '查看固定版本', exact: true })
      .all())
      await expect(button).toBeDisabled();
  }
  await panel.locator(':scope > summary').click();
  await expect(panel).not.toHaveAttribute('open');
  stages.ready = stamp();
  await Promise.all(pending);
  expect(rejected).toEqual([]);
  expect(responseErrors).toEqual([]);
  expect(calls.filter((call) => marketSpecific(call.path))).toEqual([]);
  expect(calls.some((call) => call.path === '/api/v1/instruments' && call.status === 200)).toBe(
    true,
  );
  await signal('ready');
  const stopped = await waitControl('stopped');
  expect(overviewMicros(stopped.stopped_at)).not.toBeNull();
  expect(overviewMicros(stopped.stopped_at)!).toBeGreaterThanOrEqual(overviewMicros(stages.ready)!);
  stages.stopped = stopped.stopped_at!;
  stages.offline_attempt = stamp();
  await overview.getByRole('button', { name: '刷新运行总览', exact: true }).click();
  await expect(overview).toHaveAttribute('data-current', 'false');
  await expect(overview.getByRole('alert')).toContainText('总览读取未完成');
  const rows = overview.locator('[data-release-id]');
  await expect(rows).toHaveCount(Math.min(4, baseline.total));
  for (const row of await rows.all()) {
    await expect(row).toContainText('当前状态待核对');
    await expect(row).toContainText('数量待核对');
    await expect(row).toHaveAttribute('data-current', 'false');
  }
  await expect(overview.locator('.sov-context')).toContainText('原快照');
  await sameEditor();
  await expect
    .poll(() =>
      calls.some(
        (call) =>
          call.path === OVERVIEW && call.failed && call.started_at >= stages.offline_attempt,
      ),
    )
    .toBe(true);
  await screenshot('offline');
  stages.offline = stamp();
  await signal('offline');
  const restarted = await waitControl('restarted');
  const expectedRuntime = parseApiRuntime(restarted.runtime);
  expect(expectedRuntime.api_instance_id).not.toBe(initialRuntime.api_instance_id);
  for (const key of [
    'schema_revision',
    'source_fingerprint',
    'database_target_fingerprint',
    'scope',
  ] as const)
    expect(expectedRuntime[key]).toBe(initialRuntime[key]);
  expect(overviewMicros(expectedRuntime.started_at)!).toBeGreaterThanOrEqual(
    overviewMicros(stages.stopped)!,
  );
  const restartedRuntime = await runtime(expectedRuntime);
  const recovered = await readOverview(
    () => overview.getByRole('button', { name: '刷新运行总览', exact: true }).click(),
    { scope: 'fixture' },
  );
  expect(recovered.items.map((item) => [item.release.id, item.visible_account_count])).toEqual(
    baseline.items.map((item) => [item.release.id, item.visible_account_count]),
  );
  await sameEditor();
  stages.recovered = stamp();
  await screenshot('recovered');
  await Promise.all(pending);
  expect(rejected).toEqual([]);
  expect(pageErrors).toEqual([]);
  expect(responseErrors).toEqual([]);
  expect(calls.every((call) => call.method === 'GET')).toBe(true);
  expect(calls.filter((call) => marketSpecific(call.path))).toEqual([]);
  expect(assets['index.html']).toBe(wire.assets['index.html']);
  expect(Object.keys(assets).some((name) => name.endsWith('.js'))).toBe(true);
  expect(Object.keys(assets).some((name) => name.endsWith('.css'))).toBe(true);
  const httpBytes = Buffer.from(
    JSON.stringify({ contract: 'strategy-overview-live-http/v1', calls, responses: http }) + '\n',
  );
  expect(httpBytes.length).toBeLessThanOrEqual(4 * 1024 * 1024);
  await fs.writeFile(info.outputPath('http-proof.json'), httpBytes, { flag: 'wx' });
  await fs.writeFile(
    info.outputPath('strategy-overview-service-proof.json'),
    JSON.stringify(
      {
        contract: 'strategy-overview-live-proof/v1',
        project: info.project.name,
        manifest_sha256: manifestHash,
        initial_runtime: initialRuntime,
        restarted_runtime: restartedRuntime,
        started_at: started,
        finished_at: stamp(),
        browser_version: browser.version(),
        viewport: page.viewportSize(),
        assets,
        http_sha256: hash(httpBytes),
        screenshots,
        layout: layouts,
        stages,
        rejected,
        page_errors: pageErrors,
        write_requests: calls.filter((call) => call.method !== 'GET'),
        dirty_same_node: true,
        no_clock_patch: true,
      },
      null,
      2,
    ) + '\n',
    { flag: 'wx' },
  );
});
