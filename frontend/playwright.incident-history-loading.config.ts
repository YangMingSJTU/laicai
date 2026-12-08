import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { defineConfig } from '@playwright/test';

const enabled = process.env.LAICAI_INCIDENT_HISTORY_LOADING_E2E === '1';
const artifacts = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '../artifacts');
const output = process.env.LAICAI_INCIDENT_HISTORY_LOADING_OUTPUT;
if (
  enabled &&
  output &&
  (!path.isAbsolute(output) || !path.resolve(output).startsWith(artifacts + path.sep))
)
  throw new Error('Owned artifact output must be inside repository artifacts');

export default defineConfig({
  testDir: './e2e',
  testMatch: 'incident-history-loading.spec.ts',
  outputDir: enabled && output ? output : '../artifacts/incident-history-loading-disabled',
  fullyParallel: false,
  workers: 1,
  retries: 0,
  forbidOnly: true,
  reporter: 'list',
  timeout: 30_000,
  expect: { timeout: 6_000 },
  use: {
    baseURL: 'http://127.0.0.1:4174',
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
    { name: 'mobile', use: { viewport: { width: 390, height: 844 } } },
    { name: 'engineering-305', use: { viewport: { width: 305, height: 844 } } },
  ],
  webServer: enabled
    ? {
        command:
          'node node_modules/vite/bin/vite.js preview --host 127.0.0.1 --port 4174 --strictPort',
        url: 'http://127.0.0.1:4174',
        reuseExistingServer: false,
        timeout: 15_000,
        stdout: 'pipe',
        stderr: 'pipe',
      }
    : undefined,
});
