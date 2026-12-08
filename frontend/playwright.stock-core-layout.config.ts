import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { defineConfig } from '@playwright/test';
import { OFFLINE_ORIGIN } from './e2e/offline-origin';

const enabled = process.env.LAICAI_STOCK_CORE_LAYOUT_E2E === '1';
const artifacts = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '../artifacts');
const output = process.env.LAICAI_STOCK_CORE_LAYOUT_OUTPUT;
if (
  enabled &&
  (!output || !path.isAbsolute(output) || !path.resolve(output).startsWith(artifacts + path.sep))
)
  throw new Error('Owned absolute stock core artifact output required');

export default defineConfig({
  testDir: './e2e',
  testMatch: 'stock-core-layout.spec.ts',
  outputDir: enabled ? path.join(output!, 'browser') : '../artifacts/stock-core-layout-disabled',
  workers: 1,
  fullyParallel: false,
  retries: 0,
  forbidOnly: true,
  reporter: enabled
    ? [
        ['list'],
        ['json', { outputFile: path.join(output!, 'results.json') }],
        ['junit', { outputFile: path.join(output!, 'junit.xml') }],
      ]
    : [['list']],
  timeout: 30_000,
  expect: { timeout: 6_000 },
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
    { name: 'wide-1280', use: { viewport: { width: 1280, height: 900 } } },
    { name: 'tablet', use: { viewport: { width: 1024, height: 768 } } },
    { name: 'mobile', use: { viewport: { width: 390, height: 844 } } },
    { name: 'engineering-305', use: { viewport: { width: 305, height: 844 } } },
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
