import { existsSync } from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { defineConfig } from '@playwright/test';

const enabled =
  process.env.LAICAI_INCIDENT_PAGINATION_LIVE_E2E === '1' &&
  process.env.LAICAI_E2E_DATABASE_ISOLATED === '1';
const artifacts = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '../artifacts');
const output = process.env.LAICAI_INCIDENT_PAGINATION_BROWSER_OUTPUT;
const results = process.env.LAICAI_INCIDENT_PAGINATION_BROWSER_RESULTS;
for (const value of enabled ? [output, results] : [])
  if (!value || !path.isAbsolute(value) || !path.resolve(value).startsWith(artifacts + path.sep))
    throw new Error('Owned absolute incident pagination browser output required');
if (enabled && !process.env.TEST_WORKER_INDEX && (existsSync(output!) || existsSync(results!)))
  throw new Error('Fresh incident pagination browser output required');

export default defineConfig({
  testDir: './e2e',
  testMatch: 'incident-pagination-live.spec.ts',
  outputDir: enabled ? output! : '../artifacts/incident-pagination-live-disabled',
  workers: 1,
  fullyParallel: false,
  retries: 0,
  forbidOnly: true,
  timeout: 30_000,
  globalTimeout: 110_000,
  expect: { timeout: 6_000 },
  reporter: enabled
    ? [
        ['list'],
        ['json', { outputFile: results! }],
        ['junit', { outputFile: path.join(path.dirname(results!), 'junit.xml') }],
      ]
    : [['list']],
  use: {
    baseURL: 'http://127.0.0.1:8046',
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
});
