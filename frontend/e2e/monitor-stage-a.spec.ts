import { createHash } from 'node:crypto';
import { readFile, writeFile } from 'node:fs/promises';
import { extname, resolve, sep } from 'node:path';
import { expect, test, type Page, type TestInfo } from '@playwright/test';
import { sampledMonitorFixture } from '../src/monitor/monitor-sampling.test-support';
import { parseMonitorSnapshot, type MonitorSnapshotV2 } from '../src/monitor/monitor-contract';
import { assertStageAPublicUi } from '../../scripts/verify_public_monitor_live_browser.mjs';

const ORIGIN = 'https://laicai-stage-a.invalid';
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
  const value = sampledMonitorFixture(BASE);
  const original = value.alerts[0];
  value.alerts = Array.from({ length: 5 }, (_, i) => ({
    ...original,
    id: (i + 10).toString(16).repeat(64),
    active: i === 0,
    triggered_at: new Date(BASE - i * 300_000).toISOString(),
    quote_at: new Date(BASE - i * 300_000 - 5_000).toISOString(),
    valid_until: new Date(BASE - i * 300_000 + 175_000).toISOString(),
  }));
  value.rules.push({
    ...value.rules[0],
    id: '00000000-0000-4000-8000-000000000002',
    instrument_id: 'TEST:NOT_IN_CURRENT_SOURCE',
    side: 'sell',
    direction: 'cross_above',
    enabled: false,
  });
  return parseMonitorSnapshot(value) as MonitorSnapshotV2;
}

async function setup(page: Page, info: TestInfo, surface: 'public' | 'local') {
  const build = resolve(
    process.env[
      surface === 'public'
        ? 'LAICAI_MONITOR_STAGE_A_PUBLIC_BUILD'
        : 'LAICAI_MONITOR_STAGE_A_LOCAL_BUILD'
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
    failure: false,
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
        status: state.failure ? 503 : 200,
        headers: {
          'Content-Type': 'application/json',
          'Cache-Control': 'no-store',
          'Access-Control-Allow-Origin': ORIGIN,
        },
        body: JSON.stringify(
          state.failure ? { detail: 'TEST_UNAVAILABLE' } : parseMonitorSnapshot(state.snapshot),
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
          contract: 'monitor-stage-a-closed-browser/v1',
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
    test(`${surface} ${width}: grouped conditions, original evidence, collapse and failed-read state`, async ({
      page,
    }, info) => {
      await page.setViewportSize({ width, height: width < 500 ? 844 : 900 });
      const { state, open, finish } = await setup(page, info, surface);
      await open();
      const root =
        surface === 'public'
          ? page.locator('.public-main')
          : page.locator('[data-monitor-mode="real"]');
      await expect(root.locator('[data-instrument-id="TEST:510300"]')).toBeVisible();
      const card = root.locator('[data-instrument-id="TEST:510300"]').first();
      await expect(card).toContainText('4.012');
      await expect(card).toContainText('4.000');
      await expect(root.getByRole('heading', { name: /近期记录/ })).toBeVisible();
      const records = root.locator('[data-alert-id]');
      await expect(records).toHaveCount(3);
      await geometry(page, info, `${surface}-${width}-initial`);
      await root
        .getByText(/其他已保存条件/, { exact: false })
        .first()
        .click();
      await expect(root.getByText(/^TEST:NOT_IN_CURRENT_SOURCE ·/)).toBeVisible();
      await root
        .getByRole('button', { name: surface === 'public' ? /展开其余/ : '显示更多记录' })
        .click();
      await expect(records).toHaveCount(5);
      const first = root.locator(`[data-alert-id="${'a'.repeat(64)}"]`);
      await first.getByRole('button', { name: /查看依据/ }).click();
      await expect(first).toContainText('4.002');
      await expect(first).toContainText('4.000');
      await expect(first).toContainText('10:02:55');
      await geometry(page, info, `${surface}-${width}-expanded`);
      if (surface === 'local') {
        await page.getByRole('button', { name: '设置价格条件', exact: true }).click();
        const form = page.getByRole('region', { name: '价格条件设置', exact: true });
        await form.getByLabel('候选类型', { exact: true }).selectOption('sell');
        await form.getByLabel('触发方式', { exact: true }).selectOption('cross_above');
        await form.getByLabel('目标价格', { exact: true }).fill('4.250');
        await expect(form).toContainText('上穿');
        await expect(form).toContainText('4.250');
        await expect(form).toContainText(/卖出/);
        await geometry(page, info, `${surface}-${width}-form`);
        // Preview only; no rule is submitted even to a fixture.
      } else {
        await assertStageAPublicUi(page, state.snapshot, {
          state: 'snapshot',
          events: ['a'.repeat(64)],
          eventState: 'active',
        });
        expect(await root.getByRole('textbox').count()).toBe(0);
        expect(await root.getByRole('combobox').count()).toBe(0);
        expect(
          await root.getByRole('button', { name: /登录|添加价格|停用|设置价格/ }).count(),
        ).toBe(0);
      }
      state.failure = true;
      await root
        .getByRole('button', { name: surface === 'public' ? '更新页面' : '刷新监控', exact: true })
        .click();
      await expect(
        root.getByText(surface === 'public' ? '公开行情暂不可用' : '监控读取未完成', {
          exact: true,
        }),
      ).toBeVisible();
      await expect(root.getByText('尚未配置提醒条件', { exact: true })).toHaveCount(0);
      await expect(root.locator('[data-alert-id]')).toHaveCount(0);
      await expect(
        root
          .locator(surface === 'public' ? '.public-quote-price' : '.monitor-price')
          .filter({ hasText: '4.012' }),
      ).toHaveCount(0);
      await geometry(page, info, `${surface}-${width}-failed`);
      await finish();
    });
  }

for (const surface of ['public', 'local'] as const) {
  test(`${surface}: unconfirmed load and failed load never become confirmed zero conditions`, async ({
    page,
  }, info) => {
    const { state, open, finish } = await setup(page, info, surface);
    state.hold = true;
    await open();
    const root =
      surface === 'public'
        ? page.locator('.public-main')
        : page.locator('[data-monitor-mode="real"]');
    await expect(
      root.getByText(surface === 'public' ? '正在核对行情' : '正在连接监控', { exact: true }),
    ).toBeVisible();
    await expect(root.getByText(/尚未配置提醒条件|已保存条件全部停用/)).toHaveCount(0);
    await expect(root.locator('[data-instrument-id], [data-alert-id], [data-rule-id]')).toHaveCount(
      0,
    );
    state.failure = true;
    state.hold = false;
    await expect.poll(() => typeof state.release).toBe('function');
    state.release!();
    await expect(
      root.getByText(surface === 'public' ? '公开行情暂不可用' : '监控读取未完成', { exact: true }),
    ).toBeVisible();
    await expect(root.getByText(/尚未配置提醒条件|已保存条件全部停用/)).toHaveCount(0);
    state.failure = false;
    state.snapshot.rules = [];
    state.snapshot.alerts = [];
    await root
      .getByRole('button', { name: surface === 'public' ? '更新页面' : '刷新监控', exact: true })
      .click();
    await expect(root.locator('[data-instrument-id="TEST:510300"]')).toBeVisible();
    await expect(root.getByText(/尚未配置|暂无价格条件|尚未设置/).first()).toBeVisible();
    await finish();
  });
}
