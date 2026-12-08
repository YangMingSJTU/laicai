import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { defineConfig } from '@playwright/test';

const enabled =
  process.env.LAICAI_MARKET_SUMMARIES_LIVE === '1' &&
  process.env.LAICAI_E2E_DATABASE_ISOLATED === '1' &&
  process.env.LAICAI_STOCK_DAILY_SOURCE_LIVE === '1';
const artifacts = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '../artifacts');
const output = process.env.LAICAI_MARKET_SUMMARIES_LIVE_OUTPUT;
const results = process.env.LAICAI_MARKET_SUMMARIES_LIVE_RESULTS;
for (const value of enabled ? [output, results] : [])
  if (!value || !path.isAbsolute(value) || !path.resolve(value).startsWith(artifacts + path.sep))
    throw new Error('Owned absolute market summaries live artifact paths required');

export default defineConfig({
  testDir: './e2e',
  testMatch: 'market-summaries-live.spec.ts',
  outputDir: enabled ? output! : '../artifacts/market-summaries-live-disabled',
  workers: 1,
  fullyParallel: false,
  retries: 0,
  forbidOnly: true,
  globalTimeout: 110_000,
  timeout: 30_000,
  expect: { timeout: 6_000 },
  reporter: enabled ? [['list'], ['json', { outputFile: results! }]] : [['list']],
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
