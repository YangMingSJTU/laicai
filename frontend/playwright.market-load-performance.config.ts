import { existsSync } from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { defineConfig } from '@playwright/test';
import { OFFLINE_ORIGIN } from './e2e/offline-origin';

const enabled = process.env.LAICAI_MARKET_LOAD_PERFORMANCE_E2E === '1';
const output = process.env.LAICAI_MARKET_LOAD_PERFORMANCE_OUTPUT;
const artifacts = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '../artifacts');
if (
  enabled &&
  (OFFLINE_ORIGIN !== 'http://127.0.0.1:4184' ||
    !output ||
    !path.isAbsolute(output) ||
    !path.resolve(output).startsWith(artifacts + path.sep) ||
    (!process.env.TEST_WORKER_INDEX && existsSync(output)))
)
  throw new Error('Fresh owned absolute market-load output and strict loopback4184 required');

export default defineConfig({
  testDir: './e2e',
  testMatch: 'market-load-performance.spec.ts',
  outputDir: enabled ? path.join(output!, 'browser') : '../artifacts/market-load-disabled',
  workers: 1,
  fullyParallel: false,
  retries: 0,
  forbidOnly: true,
  timeout: 70_000,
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
    browserName: 'chromium',
    locale: 'zh-CN',
    reducedMotion: 'reduce',
    serviceWorkers: 'block',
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
        command: `"${process.execPath}" node_modules/vite/bin/vite.js preview --host 127.0.0.1 --port 4184 --strictPort`,
        url: OFFLINE_ORIGIN,
        reuseExistingServer: false,
        timeout: 15_000,
        stdout: 'pipe',
        stderr: 'pipe',
      }
    : undefined,
});
