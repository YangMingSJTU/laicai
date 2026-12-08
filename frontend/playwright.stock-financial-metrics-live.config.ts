import { lstatSync } from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { defineConfig } from '@playwright/test';

const enabled = process.env.LAICAI_STOCK_FINANCIAL_METRICS_LIVE_E2E === '1';
const output = process.env.LAICAI_STOCK_FINANCIAL_METRICS_BROWSER_OUTPUT;
const manifest = process.env.LAICAI_STOCK_FINANCIAL_METRICS_BROWSER_MANIFEST;
if (enabled) {
  const artifacts = fileURLToPath(new URL('../artifacts/', import.meta.url));
  if (
    process.env.LAICAI_E2E_DATABASE_ISOLATED !== '1' ||
    !output ||
    !manifest ||
    [output, manifest].some((v) => !path.isAbsolute(v) || !path.resolve(v).startsWith(artifacts))
  )
    throw new Error('Owned normal stock financials evidence required');
  for (const value of [output, manifest])
    for (let current = path.resolve(value); ; current = path.dirname(current)) {
      if (lstatSync(current).isSymbolicLink())
        throw new Error('Linked normal stock financials evidence rejected');
      if (path.dirname(current) === current) break;
    }
}
export default defineConfig({
  testDir: './e2e',
  testMatch: 'stock-financial-metrics-live.spec.ts',
  outputDir: enabled
    ? path.join(output!, 'playwright-artifacts')
    : '../artifacts/stock-financial-metrics-live-disabled',
  workers: 1,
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
    baseURL: 'http://127.0.0.1:8057',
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
});
