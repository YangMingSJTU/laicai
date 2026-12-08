import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { defineConfig } from '@playwright/test';

const enabled =
  process.env.LAICAI_RUNTIME_LIVE_E2E === '1' && process.env.LAICAI_E2E_DATABASE_ISOLATED === '1';
const artifacts = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '../artifacts');
const output = process.env.LAICAI_RUNTIME_BROWSER_OUTPUT;
const results = process.env.LAICAI_RUNTIME_BROWSER_RESULTS;
// An ordinary checkout must not inspect manifests or require an existing service.
for (const value of enabled ? [output, results] : []) {
  if (!value || !path.isAbsolute(value) || !path.resolve(value).startsWith(artifacts + path.sep))
    throw new Error('Owned runtime browser artifact paths required');
}

export default defineConfig({
  testDir: './e2e',
  testMatch: 'runtime-live.spec.ts',
  outputDir: enabled ? output! : '../artifacts/runtime-browser-disabled',
  fullyParallel: false,
  workers: 1,
  retries: 0,
  forbidOnly: true,
  reporter: enabled ? [['list'], ['json', { outputFile: results! }]] : [['list']],
  timeout: 25_000,
  expect: { timeout: 6_000 },
  use: {
    baseURL: 'http://127.0.0.1:8045',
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
