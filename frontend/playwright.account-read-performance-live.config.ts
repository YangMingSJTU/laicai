import path from 'node:path';
import { lstatSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import { defineConfig } from '@playwright/test';

const enabled = process.env.LAICAI_ACCOUNT_READ_PERFORMANCE_LIVE_E2E === '1';
const output = process.env.LAICAI_ACCOUNT_READ_PERFORMANCE_BROWSER_OUTPUT;
const manifest = process.env.LAICAI_ACCOUNT_READ_PERFORMANCE_BROWSER_MANIFEST;
const artifacts = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '../artifacts');
if (
  enabled &&
  (process.env.LAICAI_E2E_DATABASE_ISOLATED !== '1' ||
    !output ||
    !manifest ||
    [output, manifest].some(
      (value) => !path.isAbsolute(value) || !path.resolve(value).startsWith(artifacts + path.sep),
    ))
)
  throw new Error('Owned account reading browser output required');
if (enabled) {
  for (const value of [output!, manifest!]) {
    for (let current = path.resolve(value); ; current = path.dirname(current)) {
      if (lstatSync(current).isSymbolicLink())
        throw new Error('Linked account reading browser path rejected');
      if (path.dirname(current) === current) break;
    }
  }
  const source = lstatSync(manifest!);
  if (!source.isFile() || source.isSymbolicLink() || source.nlink !== 1)
    throw new Error('Owned account reading browser manifest required');
}
export default defineConfig({
  testDir: './e2e',
  testMatch: 'account-read-performance-live.spec.ts',
  outputDir: enabled
    ? path.join(output!, 'playwright-artifacts')
    : '../artifacts/account-read-performance-browser-disabled',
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
    baseURL: 'http://127.0.0.1:8056',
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
