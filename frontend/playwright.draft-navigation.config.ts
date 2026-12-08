import { existsSync } from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { defineConfig } from '@playwright/test';
import { resolveOfflineOrigin } from './e2e/offline-origin';

const enabled = process.env.LAICAI_DRAFT_NAVIGATION_E2E === '1';
const artifacts = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '../artifacts');
const output = process.env.LAICAI_DRAFT_NAVIGATION_ARTIFACT_DIR;
const origin = resolveOfflineOrigin(process.env.LAICAI_OFFLINE_E2E_PORT ?? '4186');
if (
  enabled &&
  (!output ||
    !path.isAbsolute(output) ||
    !path.resolve(output).startsWith(artifacts + path.sep) ||
    (!process.env.TEST_WORKER_INDEX && existsSync(output)))
)
  throw new Error('Fresh absolute repository artifact directory required');

export default defineConfig({
  testDir: './e2e',
  testMatch: 'draft-navigation.spec.ts',
  outputDir: enabled ? path.join(output!, 'browser') : '../artifacts/draft-navigation-disabled',
  timeout: 30_000,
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
    { name: 'mobile', use: { viewport: { width: 390, height: 844 } } },
    { name: 'narrow-320', use: { viewport: { width: 320, height: 844 } } },
  ],
  webServer: enabled
    ? {
        command: `"${process.execPath}" node_modules/vite/bin/vite.js preview --host 127.0.0.1 --port ${new URL(origin).port} --strictPort`,
        url: origin,
        reuseExistingServer: false,
        timeout: 15_000,
        stdout: 'pipe',
        stderr: 'pipe',
      }
    : undefined,
});
