import { existsSync } from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { defineConfig } from '@playwright/test';
import { resolveOfflineOrigin } from './e2e/offline-origin';

const enabled =
  process.env.LAICAI_FUND_CASH_CHAIN_LIVE_E2E === '1' &&
  process.env.LAICAI_E2E_DATABASE_ISOLATED === '1';
const artifacts = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '../artifacts');
const prefix = 'LAICAI_FUND_CASH_CHAIN_BROWSER_';
const output = process.env[prefix + 'OUTPUT'];
const results = process.env[prefix + 'RESULTS'];
const manifest = process.env[prefix + 'MANIFEST'];
const digest = process.env[prefix + 'MANIFEST_SHA256'];
const origin = resolveOfflineOrigin(process.env.LAICAI_OFFLINE_E2E_PORT ?? '4189');
if (
  enabled &&
  (!output ||
    !results ||
    !manifest ||
    !digest ||
    [output, results, manifest].some(
      (value) => !path.isAbsolute(value) || !path.resolve(value).startsWith(artifacts + path.sep),
    ) ||
    path.resolve(results) !== path.join(path.dirname(path.resolve(output)), 'results.json') ||
    path.dirname(path.resolve(manifest)) !== path.dirname(path.dirname(path.resolve(output))) ||
    !/^[a-f0-9]{64}$/.test(digest) ||
    process.env.LAICAI_FUND_CASH_CHAIN_API_BASE !== 'http://127.0.0.1:8045' ||
    (!process.env.TEST_WORKER_INDEX && (existsSync(output) || existsSync(results))))
)
  throw new Error('Owned manifest/hash and fresh absolute fund cash browser outputs required');

export default defineConfig({
  testDir: './e2e',
  testMatch: 'fund-cash-chain.spec.ts',
  outputDir: enabled ? output! : '../artifacts/fund-cash-chain-browser-disabled',
  workers: 2,
  fullyParallel: false,
  retries: 0,
  forbidOnly: true,
  timeout: 35_000,
  globalTimeout: 410_000,
  expect: { timeout: 6_000 },
  reporter: enabled
    ? [
        ['list'],
        ['json', { outputFile: results! }],
        ['junit', { outputFile: path.join(path.dirname(results!), 'junit.xml') }],
      ]
    : [['list']],
  use: {
    baseURL: origin,
    browserName: 'chromium',
    locale: 'zh-CN',
    reducedMotion: 'reduce',
    serviceWorkers: 'block',
    screenshot: 'only-on-failure',
    trace: 'retain-on-failure',
  },
  projects: [
    { name: 'desktop', use: { viewport: { width: 1440, height: 900 } } },
    { name: 'tablet', use: { viewport: { width: 1024, height: 768 } } },
    { name: 'mobile', use: { viewport: { width: 390, height: 844 }, hasTouch: true } },
    { name: 'engineering-305', use: { viewport: { width: 305, height: 844 }, hasTouch: true } },
  ],
  webServer: enabled
    ? {
        command: `"${process.execPath}" node_modules/vite/bin/vite.js preview --config e2e/fund-cash-chain.preview.config.ts --host 127.0.0.1 --port ${new URL(origin).port} --strictPort`,
        url: origin,
        reuseExistingServer: false,
        timeout: 15_000,
        stdout: 'pipe',
        stderr: 'pipe',
      }
    : undefined,
});
