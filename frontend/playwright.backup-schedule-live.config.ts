import { lstatSync } from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { defineConfig } from '@playwright/test';

const enabled = process.env.LAICAI_BACKUP_SCHEDULE_LIVE_E2E === '1';
const artifacts = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '../artifacts');
const output = process.env.LAICAI_BACKUP_SCHEDULE_BROWSER_OUTPUT;
const manifest = process.env.LAICAI_BACKUP_SCHEDULE_BROWSER_MANIFEST;
if (enabled) {
  if (
    process.env.LAICAI_E2E_DATABASE_ISOLATED !== '1' ||
    !output ||
    !manifest ||
    [output, manifest].some(
      (value) => !path.isAbsolute(value) || !path.resolve(value).startsWith(artifacts + path.sep),
    )
  )
    throw new Error('Owned TEST backup schedule manifest and output required');
  const source = lstatSync(manifest);
  if (!source.isFile() || source.isSymbolicLink() || source.nlink !== 1)
    throw new Error('Owned TEST backup schedule manifest required');
}
export default defineConfig({
  testDir: './e2e',
  testMatch: 'backup-schedule-live.spec.ts',
  outputDir: enabled
    ? path.join(output!, 'playwright-artifacts')
    : '../artifacts/backup-schedule-browser-disabled',
  workers: 1,
  fullyParallel: false,
  retries: 0,
  forbidOnly: true,
  timeout: 30_000,
  expect: { timeout: 6_000 },
  globalTimeout: 90_000,
  reporter: enabled
    ? [
        ['list'],
        ['json', { outputFile: path.join(output!, 'results.json') }],
        ['junit', { outputFile: path.join(output!, 'junit.xml') }],
      ]
    : [['list']],
  use: {
    baseURL: 'http://127.0.0.1:8054',
    browserName: 'chromium',
    locale: 'zh-CN',
    reducedMotion: 'reduce',
    serviceWorkers: 'block',
    screenshot: 'only-on-failure',
    trace: 'off',
  },
  projects: [
    { name: 'desktop', use: { viewport: { width: 1440, height: 900 } } },
    { name: 'tablet', use: { viewport: { width: 1024, height: 768 } } },
    { name: 'mobile', use: { viewport: { width: 390, height: 844 } } },
    { name: 'narrow320', use: { viewport: { width: 320, height: 844 } } },
  ],
  // The owned normal API serves its own dist. No preview server or port adoption.
});
