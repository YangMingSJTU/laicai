import { createHash } from 'node:crypto';
import fs from 'node:fs/promises';
import {
  expect,
  test,
  type Locator,
  type Page,
  type Request,
  type Response,
} from '@playwright/test';
import { safeTest } from './auth-access-reporter.cjs';

test.skip(process.env.LAICAI_AUTH_ACCESS_E2E !== '1', 'New owned no-database API required');
const origin = 'http://127.0.0.1:8047';
const sha = (raw: Buffer) => createHash('sha256').update(raw).digest('hex');

async function geometry(page: Page, root: Locator) {
  const result = await root.evaluate((element) => {
    const width = document.documentElement.clientWidth;
    const bad: string[] = [];
    for (const node of [element, ...element.querySelectorAll('button,input,label,p,h1,h2,span')]) {
      const target = node as HTMLElement;
      if (!target.getClientRects().length) continue;
      const rect = target.getBoundingClientRect();
      if (rect.left < -1 || rect.right > width + 1 || target.scrollWidth > target.clientWidth + 1)
        bad.push(target.tagName);
      if (target instanceof HTMLInputElement || target instanceof HTMLButtonElement) {
        if (rect.height < 44) bad.push('small-control');
      } else {
        const range = document.createRange();
        range.selectNodeContents(target);
        for (const line of range.getClientRects())
          if (line.left < -1 || line.right > width + 1) bad.push('text-overflow');
      }
    }
    return { width, bad, overflow: document.documentElement.scrollWidth > width + 1 };
  });
  expect(result.bad).toEqual([]);
  expect(result.overflow).toBe(false);
  return result;
}

test('real password gate protects reads and revokes its own cookie without storing secrets', async ({
  page,
  context,
}, info) => {
  await safeTest(async () => {
    const checkpoint = async (phase: string) =>
      fs.writeFile(
        info.outputPath(`phase-${phase}.json`),
        JSON.stringify({ phase, at: new Date().toISOString() }),
        { flag: 'wx' },
      );
    await checkpoint('bootstrap');
    const password = process.env.LAICAI_AUTH_ACCESS_PASSWORD!;
    expect(typeof password === 'string' && password.length > 20).toBe(true);
    const started = new Date().toISOString();
    const requests: { method: string; path: string }[] = [];
    const evidence: { path: string; status: number; bytes: number; sha256: string }[] = [];
    const captures: Promise<void>[] = [];
    type Observation = {
      path: string;
      method: string;
      finished: boolean;
      requestFailed: boolean;
      body: 'pending' | 'captured' | 'uncollected' | 'failed' | 'non_success_uncollected';
      status: number | null;
      done: Promise<void>;
      settle: () => void;
    };
    const observations = new Map<Request, Observation>();
    const admitted = (entry: Observation) =>
      (entry.status !== null &&
        entry.status >= 200 &&
        entry.status < 300 &&
        entry.finished &&
        !entry.requestFailed &&
        entry.body === 'captured') ||
      (entry.status === 503 &&
        entry.body === 'non_success_uncollected' &&
        [
          '/api/v1/system/scans',
          '/api/v1/system/incident-monitor',
          '/api/v1/system/alerts',
        ].includes(entry.path));
    const rejected: string[] = [];
    const errors: string[] = [];
    const bodyErrors: { path: string; status: number; capture: 'uncollected' }[] = [];
    const nonSuccess: {
      path: string;
      status: number;
      capture: 'headers_received_body_uncollected';
    }[] = [];
    page.on('pageerror', () => errors.push('pageerror'));
    page.on('request', (request) => {
      requests.push({ method: request.method(), path: new URL(request.url()).pathname });
      let settle!: () => void;
      const done = new Promise<void>((resolve) => {
        settle = resolve;
      });
      observations.set(request, {
        path: new URL(request.url()).pathname,
        method: request.method(),
        finished: false,
        requestFailed: false,
        body: 'pending',
        status: null,
        done,
        settle,
      });
    });
    page.on('requestfinished', (request) => {
      const entry = observations.get(request)!;
      entry.finished = true;
      if (entry.body !== 'pending') entry.settle();
    });
    page.on('requestfailed', (request) => {
      const entry = observations.get(request)!;
      entry.requestFailed = true;
      // Preserve observed non-success headers without claiming its body finished.
      if (entry.body !== 'non_success_uncollected') entry.body = 'failed';
      entry.settle();
    });
    page.on('response', (response: Response) => {
      const entry = observations.get(response.request())!;
      entry.status = response.status();
      if (!response.ok()) {
        const path = new URL(response.url()).pathname;
        nonSuccess.push({
          path,
          status: response.status(),
          capture: 'headers_received_body_uncollected',
        });
        entry.body = 'non_success_uncollected';
        entry.settle();
        if (path === '/' || path.startsWith('/assets/')) errors.push('public-asset-http-failed');
        return;
      }
      captures.push(
        (async () => {
          let timer: ReturnType<typeof setTimeout> | undefined;
          let raw: Buffer;
          try {
            raw = await Promise.race([
              response.body(),
              new Promise<never>((_, reject) => {
                timer = setTimeout(() => reject(new Error('ACCESS_BODY_CAPTURE_EXPIRED')), 5_000);
              }),
            ]);
          } finally {
            clearTimeout(timer);
          }
          evidence.push({
            path: new URL(response.url()).pathname,
            status: response.status(),
            bytes: raw.length,
            sha256: sha(raw),
          });
          const entry = observations.get(response.request())!;
          if (entry.body !== 'failed') entry.body = 'captured';
          if (entry.finished || entry.body === 'failed') entry.settle();
        })().catch(() => {
          bodyErrors.push({
            path: new URL(response.url()).pathname,
            status: response.status(),
            capture: 'uncollected',
          });
          const entry = observations.get(response.request())!;
          if (entry.body !== 'failed') entry.body = 'uncollected';
          entry.settle();
        }),
      );
    });
    await page.route('**/*', async (route) => {
      const url = new URL(route.request().url());
      const method = route.request().method();
      const apiAllowed =
        (method === 'GET' && url.pathname === '/api/v1/auth/session' && !url.search) ||
        (method === 'POST' &&
          ['/api/v1/auth/login', '/api/v1/auth/logout'].includes(url.pathname) &&
          !url.search) ||
        (method === 'GET' &&
          ['/api/v1/system/scans', '/api/v1/system/incident-monitor'].includes(url.pathname) &&
          url.search === '?scope=fixture') ||
        (method === 'GET' &&
          url.pathname === '/api/v1/system/alerts' &&
          url.search === '?scope=fixture&status=active&limit=20');
      const allowed =
        url.origin === origin &&
        ((method === 'GET' && url.pathname === '/' && url.search === '?page=market') ||
          (method === 'GET' &&
            /^\/assets\/[A-Za-z0-9_-]+\.[A-Za-z0-9._-]+$/.test(url.pathname) &&
            !url.search) ||
          apiAllowed);
      if (!allowed) {
        rejected.push('unapproved-request');
        await route.abort('blockedbyclient');
      } else await route.continue();
    });
    await page.routeWebSocket('**/*', (socket) => {
      rejected.push('websocket');
      socket.close();
    });
    await page.addInitScript(() => sessionStorage.setItem('laicai.mode', '"demo"'));
    await page.goto('/?page=market', { waitUntil: 'domcontentloaded' });
    const passwordInput = page.getByLabel('访问口令', { exact: true });
    await expect(passwordInput).toBeVisible();
    const loginRoot = page.getByRole('main');
    const loginGeometry = await geometry(page, loginRoot);
    await checkpoint('entry');
    expect(requests.filter((row) => row.path.startsWith('/api/')).map((row) => row.path)).toEqual([
      '/api/v1/auth/session',
    ]);
    const screenshots: Record<string, string> = {};
    screenshots['login.png'] = sha(
      await page.screenshot({
        path: info.outputPath('login.png'),
        animations: 'disabled',
      }),
    );
    const denied = await page.request.get('/api/v1/health', { maxRedirects: 0 });
    expect(denied.status()).toBe(401);
    expect(denied.headers()['cache-control']).toBe('no-store');
    const deniedBody = await denied.body();
    evidence.push({
      path: '/api/v1/health',
      status: 401,
      bytes: deniedBody.length,
      sha256: sha(deniedBody),
    });
    // Do not put the private test password into Playwright action call logs.
    await passwordInput.evaluate((input, value) => {
      const setter = Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value')!.set!;
      setter.call(input, value);
      input.dispatchEvent(new Event('input', { bubbles: true }));
    }, password);
    const loginResponse = page.waitForResponse(
      (response) => new URL(response.url()).pathname === '/api/v1/auth/login',
    );
    await page.getByRole('button', { name: '进入观察台', exact: true }).click();
    const admittedResponse = await loginResponse;
    expect(admittedResponse.status()).toBe(200);
    const admittedSession = await admittedResponse.json();
    expect(
      admittedSession.state === 'authenticated' &&
        /^[0-9a-f]{64}$/.test(admittedSession.csrf_token),
    ).toBe(true);
    await expect(passwordInput).toHaveCount(0);
    await checkpoint('admitted');
    await expect(page.getByRole('button', { name: '预览设置', exact: true })).toBeVisible();
    const cookies = await context.cookies(origin);
    expect(cookies.length).toBe(1);
    const cookieAttributes = {
      name: cookies[0].name,
      httpOnly: cookies[0].httpOnly,
      secure: cookies[0].secure,
      sameSite: cookies[0].sameSite,
      path: cookies[0].path,
    };
    expect(cookieAttributes).toEqual({
      name: 'laicai-local-session',
      httpOnly: true,
      secure: false,
      sameSite: 'Strict',
      path: '/',
    });
    const protectedRead = await page.request.get('/api/v1/health', { maxRedirects: 0 });
    expect(protectedRead.status()).toBe(200);
    expect(protectedRead.headers()['cache-control']).toBe('no-store');
    const protectedBody = await protectedRead.body();
    await checkpoint('private-read');
    evidence.push({
      path: '/api/v1/health',
      status: 200,
      bytes: protectedBody.length,
      sha256: sha(protectedBody),
    });
    const storage = await page.evaluate(() => ({
      local: JSON.stringify(localStorage),
      session: JSON.stringify(sessionStorage),
      href: location.href,
    }));
    expect(
      Object.values(storage).every(
        (value) => !value.includes(password) && !value.includes(cookies[0].value),
      ),
    ).toBe(true);
    // Freeze original request identity. Successful bodies must finish; the three
    // no-database 503s are explicitly headers-only, never claimed as body capture.
    const admittedPrefix = [...observations.values()];
    let prefixTimer: ReturnType<typeof setTimeout> | undefined;
    let prefixExpired = false;
    try {
      await Promise.race([
        Promise.all(admittedPrefix.map((entry) => entry.done)),
        new Promise<void>((resolve) => {
          prefixTimer = setTimeout(() => {
            prefixExpired = true;
            resolve();
          }, 5_000);
        }),
      ]);
    } finally {
      clearTimeout(prefixTimer);
    }
    await fs.writeFile(
      info.outputPath('admitted-prefix.json'),
      JSON.stringify({
        expired: prefixExpired,
        requests: admittedPrefix.map(({ path, method, finished, body, status, requestFailed }) => ({
          path,
          method,
          finished,
          body,
          status,
          requestFailed,
        })),
      }),
      { flag: 'wx' },
    );
    expect(prefixExpired).toBe(false);
    expect(admittedPrefix.every(admitted)).toBe(true);
    await checkpoint('admitted-bodies');
    await page.getByRole('button', { name: '预览设置', exact: true }).click();
    const logout = page.getByRole('button', { name: '退出访问', exact: true });
    await expect(logout).toBeVisible();
    await logout.click();
    await expect(passwordInput).toBeVisible();
    const logoutGeometry = await geometry(page, page.getByRole('main'));
    expect((await context.cookies(origin)).length).toBe(0);
    await checkpoint('logout');
    const after = await page.request.get('/api/v1/health', { maxRedirects: 0 });
    expect(after.status()).toBe(401);
    await checkpoint('postlogout-rejected');
    const afterBody = await after.body();
    evidence.push({
      path: '/api/v1/health',
      status: 401,
      bytes: afterBody.length,
      sha256: sha(afterBody),
    });
    screenshots['logged-out.png'] = sha(
      await page.screenshot({
        path: info.outputPath('logged-out.png'),
        animations: 'disabled',
      }),
    );
    await checkpoint('screenshots');
    await Promise.all(captures);
    const finalPrefix = [...observations.values()];
    let finalTimer: ReturnType<typeof setTimeout> | undefined;
    let finalExpired = false;
    try {
      await Promise.race([
        Promise.all(finalPrefix.map((entry) => entry.done)),
        new Promise<void>((resolve) => {
          finalTimer = setTimeout(() => {
            finalExpired = true;
            resolve();
          }, 5_000);
        }),
      ]);
    } finally {
      clearTimeout(finalTimer);
    }
    const finalObservations = [...observations.values()].map(
      ({ path, method, finished, body, status, requestFailed }) => ({
        path,
        method,
        finished,
        body,
        status,
        requestFailed,
      }),
    );
    await fs.writeFile(
      info.outputPath('capture-diagnostic.json'),
      JSON.stringify({
        actual_body_hashes: evidence,
        requests,
        rejected,
        errors,
        body_errors: bodyErrors,
        non_success_headers: nonSuccess,
        observations: finalObservations,
      }),
      { flag: 'wx' },
    );
    expect(rejected).toEqual([]);
    expect(errors).toEqual([]);
    expect(bodyErrors).toEqual([]);
    expect(finalExpired).toBe(false);
    expect(observations.size).toBe(finalPrefix.length);
    expect([...observations.values()].every(admitted)).toBe(true);
    expect(
      evidence.filter((row) => row.status >= 200 && row.status < 300).every((row) => row.bytes > 0),
    ).toBe(true);
    await fs.writeFile(
      info.outputPath('proof.json'),
      JSON.stringify({
        contract: 'single-user-access-browser/v1',
        project: info.project.name,
        status: 'passed',
        started_at: started,
        finished_at: new Date().toISOString(),
        api_origin: origin,
        database_configured: false,
        actual_body_hashes: evidence,
        sensitive_bodies: 'hashed_only_not_retained',
        requests,
        screenshots,
        login_geometry: loginGeometry,
        logout_geometry: logoutGeometry,
        errors,
        rejected,
        body_errors: bodyErrors,
        non_success_headers: nonSuccess,
        observations: finalObservations,
        cookie_attributes: {
          name: cookies[0].name,
          http_only: true,
          secure: false,
          same_site: 'Strict',
        },
        private_read_statuses: [401, 200, 401],
      }),
    );
    const privateValues = [password, cookies[0].value, admittedSession.csrf_token];
    const files = await fs.readdir(info.outputPath('.'), { withFileTypes: true });
    expect(files.length <= 64 && files.every((entry) => entry.isFile())).toBe(true);
    let totalBytes = 0;
    for (const file of files) {
      const raw = await fs.readFile(info.outputPath(file.name));
      totalBytes += raw.length;
      expect(raw.length <= 4 * 1024 * 1024 && totalBytes <= 16 * 1024 * 1024).toBe(true);
      expect(privateValues.every((value) => !raw.includes(Buffer.from(value)))).toBe(true);
    }
    await fs.writeFile(
      info.outputPath('private-scan.json'),
      JSON.stringify({
        checked_private_values: 3,
        checked_files: files.length,
        matched_files: 0,
        scope: 'current_project_original_password_cookie_and_csrf',
      }),
      { flag: 'wx' },
    );
  });
});
