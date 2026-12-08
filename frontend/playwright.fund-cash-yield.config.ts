import { existsSync, realpathSync } from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { defineConfig } from '@playwright/test';
import { OFFLINE_ORIGIN } from './e2e/offline-origin';

const enabled = process.env.LAICAI_FUND_CASH_YIELD_E2E === '1';
const artifacts = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '../artifacts');
const fixedSource = path.join(
  artifacts,
  'fund-cash-yield-live-20261023T060748Z-dbba84703149422a9b6e2ab7253ae045',
);
const source = process.env.LAICAI_FUND_CASH_YIELD_SOURCE;
const output = process.env.LAICAI_FUND_CASH_YIELD_OUTPUT;
if (
  enabled &&
  (!source ||
    !path.isAbsolute(source) ||
    path.resolve(source) !== fixedSource ||
    realpathSync(source) !== realpathSync(fixedSource) ||
    !output ||
    !path.isAbsolute(output) ||
    !path.resolve(output).startsWith(artifacts + path.sep) ||
    (!process.env.TEST_WORKER_INDEX && existsSync(output)))
)
  throw new Error('Exact final source and fresh owned absolute cash-yield output required');

export default defineConfig({
  testDir: './e2e',
  testMatch: 'fund-cash-yield.spec.ts',
  outputDir: enabled ? path.join(output!, 'browser') : '../artifacts/fund-cash-yield-disabled',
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
        ['json', { outputFile: path.join(output!, 'results.json') }],
        ['junit', { outputFile: path.join(output!, 'junit.xml') }],
      ]
    : [['list']],
  use: {
    baseURL: OFFLINE_ORIGIN,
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
        command: `"${process.execPath}" node_modules/vite/bin/vite.js preview --host 127.0.0.1 --port ${new URL(OFFLINE_ORIGIN).port} --strictPort`,
        url: OFFLINE_ORIGIN,
        reuseExistingServer: false,
        timeout: 15_000,
        stdout: 'pipe',
        stderr: 'pipe',
      }
    : undefined,
});
