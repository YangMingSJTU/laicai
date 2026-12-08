import { createHash } from 'node:crypto';
import { readFile, writeFile } from 'node:fs/promises';
import { extname, resolve, sep } from 'node:path';
import { expect, test, type Page, type TestInfo } from '@playwright/test';
import { clockSkewFixture } from '../src/monitor/monitor-clock-skew.test-support';
import { parseMonitorSnapshot, type MonitorSnapshotV3 } from '../src/monitor/monitor-contract';

const ORIGIN = 'https://laicai-clock-skew.invalid';
const BASE = Date.parse('2026-12-08T02:00:00Z');
const mime: Record<string, string> = {
  '.html': 'text/html',
  '.js': 'text/javascript',
  '.css': 'text/css',
  '.svg': 'image/svg+xml',
  '.woff2': 'font/woff2',
  '.png': 'image/png',
};
const hash = (raw: Buffer) => createHash('sha256').update(raw).digest('hex');

function initial() {
  return parseMonitorSnapshot(clockSkewFixture(BASE)) as MonitorSnapshotV3;
}

async function setup(page: Page, info: TestInfo, surface: 'public' | 'local') {
  const build = resolve(
    process.env[
      surface === 'public' ? 'LAICAI_CLOCK_SKEW_PUBLIC_BUILD' : 'LAICAI_CLOCK_SKEW_LOCAL_BUILD'
    ]!,
  );
  const publicConfig =
    surface === 'public'
      ? JSON.parse(await readFile(resolve(build, 'public-monitor-config.json'), 'utf8'))
      : null;
  const apiOrigin = publicConfig?.public_api_origin ?? ORIGIN;
  const basePath = publicConfig?.base_path ?? '/';
  const state = {
    snapshot: initial(),
    httpStatus: 200,
    hold: false,
    release: undefined as (() => void) | undefined,
    requests: [] as { method: string; url: string }[],
    rejected: [] as string[],
    errors: [] as string[],
    responses: [] as { url: string; status: number; file: string; bytes: number; sha256: string }[],
    uncollectedNonSuccess: [] as { url: string; status: number; body_collected: false }[],
    bodyErrors: [] as string[],
    pending: [] as Promise<void>[],
  };
  await page.clock.install({ time: new Date(BASE) });
  await page.addInitScript(() => sessionStorage.setItem('laicai.mode', '"real"'));
  page.on('pageerror', (e) => state.errors.push(e.message));
  page.on('response', (response) => {
    if (response.status() >= 400) {
      // The application can reject a non-success response without consuming its body.
      // Keep received headers/status distinct from uncollected bodies and planned fixtures.
      state.uncollectedNonSuccess.push({
        url: response.url(),
        status: response.status(),
        body_collected: false,
      });
      return;
    }
    const ordinal = state.pending.length;
    state.pending.push(
      (async () => {
        const raw = await response.body();
        const file = `received-${ordinal}.body`;
        await writeFile(info.outputPath(file), raw);
        state.responses.push({
          url: response.url(),
          status: response.status(),
          file,
          bytes: raw.length,
          sha256: hash(raw),
        });
      })().catch(() => {
        state.bodyErrors.push(response.url());
      }),
    );
  });
  await page.route('**/*', async (route) => {
    const request = route.request();
    const url = new URL(request.url());
    state.requests.push({ method: request.method(), url: request.url() });
    if (
      request.method() === 'GET' &&
      url.origin === apiOrigin &&
      url.pathname === '/api/v1/monitor' &&
      !url.search
    ) {
      if (state.hold)
        await new Promise<void>((done) => {
          state.release = done;
        });
      await route.fulfill({
        status: state.httpStatus,
        headers: {
          'Content-Type': 'application/json',
          'Cache-Control': 'no-store',
          'Access-Control-Allow-Origin': ORIGIN,
        },
        body: JSON.stringify(
          state.httpStatus >= 400
            ? { detail: 'TEST_UNAVAILABLE' }
            : parseMonitorSnapshot(state.snapshot),
        ),
      });
      return;
    }
    // Independent application-shell diagnostics are unavailable closed fixtures;
    // no diagnostic panel is opened, and no source/DB requests are forwarded.
    if (
      surface === 'local' &&
      request.method() === 'GET' &&
      url.origin === ORIGIN &&
      ['/api/v1/system/alerts', '/api/v1/system/scans', '/api/v1/system/incident-monitor'].includes(
        url.pathname,
      )
    ) {
      await route.fulfill({
        status: 503,
        contentType: 'application/json',
        headers: { 'Cache-Control': 'no-store' },
        body: '{"detail":"TEST_UNAVAILABLE"}',
      });
      return;
    }
    if (request.method() === 'GET' && url.origin === ORIGIN) {
      if (url.pathname === '/favicon.ico') {
        await route.fulfill({ status: 204, body: '' });
        return;
      }
      const rel =
        url.pathname === basePath
          ? 'index.html'
          : url.pathname.startsWith(basePath)
            ? url.pathname.slice(basePath.length)
            : '';
      const file = resolve(build, rel);
      if (
        (rel === 'index.html' || /^assets\/[A-Za-z0-9._-]+$/.test(rel)) &&
        file.startsWith(build + sep) &&
        mime[extname(file)]
      ) {
        await route.fulfill({
          status: 200,
          contentType: mime[extname(file)],
          body: await readFile(file),
        });
        return;
      }
    }
    state.rejected.push(`${request.method()} ${url.origin}${url.pathname}`);
    await route.abort('blockedbyclient');
  });
  const open = () => page.goto(`${ORIGIN}${basePath}${surface === 'local' ? '?page=monitor' : ''}`);
  const finish = async () => {
    await Promise.all(state.pending);
    expect(state.rejected).toEqual([]);
    expect(state.errors).toEqual([]);
    expect(state.bodyErrors).toEqual([]);
    expect(state.requests.every((r) => r.method === 'GET')).toBe(true);
    await writeFile(
      info.outputPath('evidence.json'),
      JSON.stringify(
        {
          contract: 'monitor-clock-skew-closed-browser/v1',
          surface,
          limitation:
            'Closed TEST responses; not a source, TCP API, collector, database or public deployment proof.',
          requests: state.requests,
          responses: state.responses,
          uncollected_non_success: state.uncollectedNonSuccess,
          body_errors: state.bodyErrors,
          rejected: state.rejected,
          page_errors: state.errors,
        },
        null,
        2,
      ),
    );
  };
  return { state, open, finish };
}

async function geometry(page: Page, info: TestInfo, name: string) {
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true);
  const shortButtons = await page
    .locator('main button:visible, main summary:visible')
    .evaluateAll((elements) =>
      elements
        .filter((element) => element.getBoundingClientRect().height < 43.5)
        .map((element) => element.textContent),
    );
  expect(shortButtons).toEqual([]);
  // Full-page capture must start at the document top so sticky/fixed controls
  // are recorded at their actual top-of-page positions after form auto-scroll.
  await page.evaluate(() => scrollTo({ top: 0, left: 0, behavior: 'instant' }));
  await expect.poll(() => page.evaluate(() => scrollY)).toBe(0);
  await page.screenshot({
    path: info.outputPath(`${name}.png`),
    fullPage: true,
    animations: 'disabled',
  });
}

for (const surface of ['public', 'local'] as const)
  for (const width of [1440, 1024, 390, 320]) {
    test(`${surface} ${width}: small clock skew, original expiry, historical quote and withdrawal`, async ({
      page,
    }, info) => {
      await page.setViewportSize({ width, height: width < 500 ? 844 : 900 });
      const { state, open, finish } = await setup(page, info, surface);
      await open();
      const root =
        surface === 'public'
          ? page.locator('.public-main')
          : page.locator('[data-monitor-mode="real"]');
      const card = root.locator('[data-instrument-id="TEST:510300"]').first();
      await expect(card).toBeVisible();
      await expect(card).toContainText('4.012');
      await expect(root.locator('[data-alert-id][data-active="true"]')).toHaveCount(1);
      await expect(card).toContainText('10:00:04');
      await geometry(page, info, `${surface}-${width}-skew-admitted`);

      // The source clock leads by 4.4s, but a candidate still expires 180s
      // after its original receipt, not 184.4s after it.
      state.snapshot = parseMonitorSnapshot(
        clockSkewFixture(BASE + 180_000, 180_000),
      ) as MonitorSnapshotV3;
      await page.clock.fastForward(180_000);
      await expect(root.locator('[data-alert-id][data-active="true"]')).toHaveCount(0);
      await expect(card).toContainText('4.012');

      state.snapshot = parseMonitorSnapshot({
        ...state.snapshot,
        quote_status: 'unavailable',
        availability: 'unavailable',
        fresh_until: null,
        last_error_code: 'INTRADAY_SOURCE_CLOCK_INVALID',
        instruments: state.snapshot.instruments.map((row) => ({
          ...row,
          last_price: null,
          previous_close: null,
          availability: 'unavailable',
          reason: 'INTRADAY_UNAVAILABLE',
        })),
        alerts: state.snapshot.alerts.map((alert) => ({ ...alert, active: false })),
      }) as MonitorSnapshotV3;
      const update = root.getByRole('button', {
        name: surface === 'public' ? '更新页面' : '刷新监控',
        exact: true,
      });
      await update.click();
      await expect(card).toContainText('历史报价 · 当前未更新');
      await expect(card).toContainText('4.012');
      await expect(root.locator('[data-alert-id][data-active="true"]')).toHaveCount(0);
      await geometry(page, info, `${surface}-${width}-historical`);

      // Withdrawal clears the entire read; a browser-cached price must not
      // survive a forbidden response, even when the previous DTO had history.
      state.httpStatus = 403;
      await update.click();
      await expect(
        root.getByText(surface === 'public' ? '公开行情暂不可用' : '监控读取未完成', {
          exact: true,
        }),
      ).toBeVisible();
      await expect(root.getByText('历史报价 · 当前未更新', { exact: true })).toHaveCount(0);
      await expect(root.getByText('4.012', { exact: true })).toHaveCount(0);
      await expect(root.locator('[data-alert-id]')).toHaveCount(0);
      await finish();
    });
  }
