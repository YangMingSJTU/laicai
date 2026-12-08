import { existsSync, lstatSync } from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { defineConfig } from '@playwright/test';

const enabled = process.env.LAICAI_RELEASE_REPORT_EXPORT_LIVE_E2E === '1';
const artifacts = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '../artifacts');
const output = process.env.LAICAI_RELEASE_REPORT_EXPORT_BROWSER_OUTPUT;
const manifest = process.env.LAICAI_RELEASE_REPORT_EXPORT_BROWSER_MANIFEST;
if (
  enabled &&
  (process.env.LAICAI_E2E_DATABASE_ISOLATED !== '1' ||
    !output ||
    !manifest ||
    [output, manifest].some(
      (value) => !path.isAbsolute(value) || !path.resolve(value).startsWith(artifacts + path.sep),
    ) ||
    !existsSync(manifest) ||
    !lstatSync(manifest).isFile() ||
    lstatSync(manifest).isSymbolicLink() ||
    (!process.env.TEST_WORKER_INDEX && existsSync(output)) ||
    (process.env.LAICAI_OFFLINE_E2E_PORT !== undefined &&
      process.env.LAICAI_OFFLINE_E2E_PORT !== '4188'))
)
  throw new Error('Owned TEST manifest and fresh release-report-export output required');

export default defineConfig({
  testDir: './e2e',
  testMatch: 'release-report-export-live.spec.ts',
  outputDir: enabled
    ? path.join(output!, 'browser')
    : '../artifacts/release-report-export-live-disabled',
  workers: 2,
  fullyParallel: false,
  retries: 0,
  forbidOnly: true,
  timeout: 30_000,
  expect: { timeout: 6_000 },
  reporter: enabled
    ? [
        ['list'],
        ['json', { outputFile: path.join(output!, 'results.json') }],
        ['junit', { outputFile: path.join(output!, 'junit.xml') }],
      ]
    : [['list']],
  use: {
    baseURL: 'http://127.0.0.1:4188',
    browserName: 'chromium',
    locale: 'zh-CN',
    reducedMotion: 'reduce',
    serviceWorkers: 'block',
    acceptDownloads: true,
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
        command: `"${process.execPath}" node_modules/vite/bin/vite.js preview --config e2e/release-report-export.preview.config.ts --host 127.0.0.1 --port 4188 --strictPort`,
        url: 'http://127.0.0.1:4188',
        reuseExistingServer: false,
        timeout: 15_000,
        stdout: 'pipe',
        stderr: 'pipe',
      }
    : undefined,
});
