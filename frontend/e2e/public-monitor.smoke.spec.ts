import { createHash } from 'node:crypto';
import { readFile, writeFile } from 'node:fs/promises';
import { resolve } from 'node:path';
import { expect, test } from '@playwright/test';
import { monitorDemo } from '../src/monitor/monitor-demo';
import { parseMonitorSnapshot } from '../src/monitor/monitor-contract';

const ORIGIN = 'http://127.0.0.1:4186';
const API = 'https://test-monitor.tailfixture.ts.net';
const hash = (value: Buffer) => createHash('sha256').update(value).digest('hex');
for (const width of [1440, 1024, 390, 320]) {
  test(`public Pages fixture ${width}: static refresh, read-only boundary and failed-price withdrawal`, async ({
    page,
  }, info) => {
    const config = JSON.parse(
      await readFile(
        resolve(process.env.LAICAI_PUBLIC_SMOKE_BUILD!, 'public-monitor-config.json'),
        'utf8',
      ),
    );
    expect(config).toEqual({
      contract: 'public-monitor-config/v1',
      public_api_origin: API,
      expected_host: 'test-monitor.tailfixture.ts.net',
      base_path: '/laicai/',
    });
    await page.setViewportSize({ width, height: width > 500 ? 900 : 844 });
    const rejected: string[] = [],
      errors: string[] = [],
      calls: { url: string; method: string; headers: Record<string, string> }[] = [];
    const received: { url: string; status: number; sha256: string; bytes: number }[] = [];
    const collecting: Promise<void>[] = [];
    let phase: 'ready' | 'unconfigured' | 'invalid' = 'ready';
    page.on('pageerror', (error) => errors.push(error.message));
    page.on('response', (response) =>
      collecting.push(
        (async () => {
          const bytes = await response.body();
          received.push({
            url: response.url(),
            status: response.status(),
            sha256: hash(bytes),
            bytes: bytes.length,
          });
        })(),
      ),
    );
    await page.route('**/*', async (route) => {
      const request = route.request();
      const url = new URL(request.url());
      if (
        url.origin === API &&
        url.pathname === '/api/v1/monitor' &&
        !url.search &&
        request.method() === 'GET'
      ) {
        const headers = await request.allHeaders();
        expect(headers.authorization).toBeUndefined();
        expect(headers.cookie).toBeUndefined();
        calls.push({ url: request.url(), method: request.method(), headers });
        const snapshot = monitorDemo();
        snapshot.source_id = 'test-public-monitor';
        snapshot.alerts[0] = {
          ...snapshot.alerts[0],
          active: true,
          source_id: snapshot.source_id,
          triggered_at: new Date(Date.now() - 14_000).toISOString(),
          quote_at: new Date(Date.now() - 15_000).toISOString(),
          valid_until: new Date(Date.now() + 120_000).toISOString(),
        };
        if (phase === 'unconfigured')
          Object.assign(snapshot, {
            quote_status: 'unconfigured',
            fresh_until: null,
            source_id: null,
            instruments: [],
            rules: [],
            alerts: [],
          });
        if (phase !== 'invalid') parseMonitorSnapshot(snapshot);
        await route.fulfill({
          status: 200,
          headers: {
            'Content-Type': 'application/json',
            'Cache-Control': 'no-store',
            'Access-Control-Allow-Origin': ORIGIN,
            Vary: 'Origin',
          },
          body: JSON.stringify(phase === 'invalid' ? { ...snapshot, unexpected: true } : snapshot),
        });
        return;
      }
      if (
        url.origin === ORIGIN &&
        request.method() === 'GET' &&
        (url.pathname === '/laicai/' || url.pathname.startsWith('/laicai/assets/'))
      ) {
        await route.continue();
        return;
      }
      if (url.origin === ORIGIN && url.pathname === '/favicon.ico') {
        await route.fulfill({ status: 204, body: '' });
        return;
      }
      rejected.push(`${request.method()} ${request.url()}`);
      await route.abort('blockedbyclient');
    });
    const document = await page.goto('/laicai/');
    expect(document?.status()).toBe(200);
    await expect(page.getByText('分钟行情已核对', { exact: true })).toBeVisible();
    await expect(page.locator('.public-quote-price').filter({ hasText: '4.012' })).toBeVisible();
    await expect(page.locator('.public-events-list > li[data-active="true"]')).toHaveCount(1);
    expect(await page.getByRole('textbox').count()).toBe(0);
    expect(await page.getByRole('combobox').count()).toBe(0);
    expect(await page.getByRole('button', { name: /添加|启用|停用|账户|登录|高级/ }).count()).toBe(
      0,
    );
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(
      true,
    );
    await page.screenshot({
      path: info.outputPath(`public-monitor-${width}-ready.png`),
      fullPage: true,
      animations: 'disabled',
    });
    const reloaded = await page.reload();
    expect(reloaded?.status()).toBe(200);
    await expect(page.locator('.public-quote-price').filter({ hasText: '4.012' })).toBeVisible();
    expect(new URL(page.url()).pathname).toBe('/laicai/');
    phase = 'unconfigured';
    await page.getByRole('button', { name: '更新页面', exact: true }).click();
    await expect(page.getByText('分钟行情尚未配置', { exact: true })).toBeVisible();
    expect(await page.locator('.public-quote-price').filter({ hasText: '4.012' }).count()).toBe(0);
    await page.screenshot({
      path: info.outputPath(`public-monitor-${width}-unconfigured.png`),
      fullPage: true,
      animations: 'disabled',
    });
    phase = 'ready';
    await page.getByRole('button', { name: '更新页面', exact: true }).click();
    await expect(page.locator('.public-quote-price').filter({ hasText: '4.012' })).toBeVisible();
    phase = 'invalid';
    await page.getByRole('button', { name: '更新页面', exact: true }).click();
    await expect(page.getByText('公开行情暂不可用', { exact: true })).toBeVisible();
    expect(await page.locator('.public-quote-price').filter({ hasText: '4.012' }).count()).toBe(0);
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(
      true,
    );
    await page.screenshot({
      path: info.outputPath(`public-monitor-${width}-withdrawn.png`),
      fullPage: true,
      animations: 'disabled',
    });
    await Promise.all(collecting);
    expect(calls.length).toBe(5);
    expect(received.filter((record) => record.url === API + '/api/v1/monitor')).toHaveLength(5);
    expect(errors).toEqual([]);
    expect(rejected).toEqual([]);
    await writeFile(
      info.outputPath('public-monitor-fixture-proof.json'),
      JSON.stringify(
        {
          contract: 'public-monitor-fixture-smoke/v1',
          note: 'Closed TEST responses; not a real Funnel/source/collector/online service acceptance.',
          width,
          calls,
          received,
          errors,
          rejected,
        },
        null,
        2,
      ),
    );
  });
}
