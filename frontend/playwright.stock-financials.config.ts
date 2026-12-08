import path from 'node:path';
import { existsSync, lstatSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import { defineConfig } from '@playwright/test';

const output = process.env.LAICAI_STOCK_FINANCIALS_OUTPUT;
if (process.env.LAICAI_OWNED_REGRESSION_E2E === '1') {
  const artifacts = fileURLToPath(new URL('../artifacts/', import.meta.url));
  if (!output || !path.isAbsolute(output) || !path.resolve(output).startsWith(artifacts))
    throw new Error('Fresh stock financials evidence directory required');
  for (let current = path.resolve(output); ; current = path.dirname(current)) {
    if (existsSync(current) && lstatSync(current).isSymbolicLink())
      throw new Error('Linked stock financials evidence directory rejected');
    if (path.dirname(current) === current) break;
  }
  if (['results.json', 'junit.xml'].some((name) => existsSync(path.join(output, name))))
    throw new Error('Existing stock financials evidence cannot be overwritten');
}
export default defineConfig({
  testDir: './e2e',
  testMatch: 'stock-financials.spec.ts',
  outputDir: output ? path.join(output, 'playwright') : '../artifacts/stock-financials-disabled',
  workers: 1,
  retries: 0,
  forbidOnly: true,
  timeout: 30_000,
  globalTimeout: 90_000,
  expect: { timeout: 6_000 },
  reporter: output
    ? [
        ['list'],
        ['json', { outputFile: path.join(output, 'results.json') }],
        ['junit', { outputFile: path.join(output, 'junit.xml') }],
      ]
    : [['list']],
  use: {
    browserName: 'chromium',
    locale: 'zh-CN',
    reducedMotion: 'reduce',
    serviceWorkers: 'block',
    trace: 'off',
    screenshot: 'only-on-failure',
  },
  projects: [
    { name: 'desktop', use: { viewport: { width: 1440, height: 900 } } },
    { name: 'tablet', use: { viewport: { width: 1024, height: 768 } } },
    { name: 'mobile', use: { viewport: { width: 390, height: 844 } } },
    { name: 'narrow320', use: { viewport: { width: 320, height: 844 } } },
  ],
});
