import { existsSync } from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { defineConfig } from '@playwright/test';

const enabled = process.env.LAICAI_DEFERRED_WORKSPACE_LOADING_E2E === '1';
const artifacts = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '../artifacts');
const output = process.env.LAICAI_DEFERRED_WORKSPACE_LOADING_OUTPUT;
if (
  enabled &&
  (!output ||
    !path.isAbsolute(output) ||
    !path.resolve(output).startsWith(artifacts + path.sep) ||
    (!process.env.TEST_WORKER_INDEX && existsSync(output)))
)
  throw new Error('Fresh absolute owned deferred workspace output required');
if (enabled && process.env.LAICAI_OFFLINE_E2E_PORT !== '4184')
  throw new Error('This isolated loading suite requires fixed port 4184');
export default defineConfig({
  testDir: './e2e',
  testMatch: 'deferred-workspace-loading.spec.ts',
  outputDir: enabled
    ? path.join(output!, 'browser')
    : '../artifacts/deferred-workspace-loading-disabled',
  globalTimeout: 410_000,
  timeout: 35_000,
  expect: { timeout: 6_000 },
  workers: 2,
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
  use: {
    baseURL: 'http://127.0.0.1:4184',
    browserName: 'chromium',
    locale: 'zh-CN',
    reducedMotion: 'reduce',
    serviceWorkers: 'block',
    screenshot: 'only-on-failure',
    trace: 'retain-on-failure',
  },
  projects: [
    { name: 'desktop', use: { viewport: { width: 1440, height: 900 } } },
    {
      name: 'tablet',
      grepInvert: /@desktop-only/,
      use: { viewport: { width: 1024, height: 768 } },
    },
    { name: 'mobile', grepInvert: /@desktop-only/, use: { viewport: { width: 390, height: 844 } } },
    {
      name: 'engineering-305',
      grepInvert: /@desktop-only/,
      use: { viewport: { width: 305, height: 844 } },
    },
  ],
  webServer: enabled
    ? {
        command: `"${process.execPath}" node_modules/vite/bin/vite.js preview --host 127.0.0.1 --port 4184 --strictPort`,
        url: 'http://127.0.0.1:4184',
        reuseExistingServer: false,
        timeout: 15_000,
        stdout: 'pipe',
        stderr: 'pipe',
      }
    : undefined,
});
