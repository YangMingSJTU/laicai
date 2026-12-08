import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { defineConfig } from '@playwright/test';

const enabled =
  process.env.LAICAI_STOCK_CASH_EVIDENCE_LIVE_E2E === '1' &&
  process.env.LAICAI_E2E_DATABASE_ISOLATED === '1';
const artifacts = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '../artifacts');
const output = process.env.LAICAI_STOCK_CASH_EVIDENCE_BROWSER_OUTPUT;
if (
  enabled &&
  (!output || !path.isAbsolute(output) || !path.resolve(output).startsWith(artifacts + path.sep))
)
  throw new Error('Owned stock cash evidence artifact directory required');

export default defineConfig({
  testDir: './e2e',
  testMatch: 'stock-cash-evidence-live.spec.ts',
  // Playwright clears its outputDir. The parent runner's originals live outside it.
  outputDir: enabled
    ? path.join(output!, 'playwright-artifacts')
    : '../artifacts/stock-cash-evidence-browser-disabled',
  fullyParallel: false,
  workers: 1,
  retries: 0,
  forbidOnly: true,
  timeout: 30_000,
  expect: { timeout: 6_000 },
  use: {
    baseURL: 'http://127.0.0.1:8044',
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
    { name: 'narrow320', use: { viewport: { width: 320, height: 844 } } },
  ],
});
