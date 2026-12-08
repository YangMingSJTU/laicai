import { existsSync, lstatSync } from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { defineConfig } from '@playwright/test';

const enabled =
  process.env.LAICAI_MARKET_TCP_BASELINE_E2E === '1' &&
  process.env.LAICAI_E2E_DATABASE_ISOLATED === '1';
const artifacts = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '../artifacts');
const output = process.env.LAICAI_MARKET_TCP_BASELINE_OUTPUT;
if (enabled) {
  if (
    !output ||
    !path.isAbsolute(output) ||
    !path.resolve(output).startsWith(artifacts + path.sep) ||
    (!process.env.TEST_WORKER_INDEX && existsSync(output))
  )
    throw new Error('Fresh owned absolute market TCP output required');
  for (let current = path.resolve(output); ; current = path.dirname(current)) {
    if (existsSync(current) && lstatSync(current).isSymbolicLink())
      throw new Error('Market TCP artifact symlink rejected');
    if (path.dirname(current) === current) break;
  }
}

export default defineConfig({
  testDir: './e2e',
  testMatch: 'market-tcp-baseline.spec.ts',
  outputDir: enabled ? path.join(output!, 'browser') : '../artifacts/market-tcp-disabled',
  workers: 1,
  fullyParallel: false,
  retries: 0,
  forbidOnly: true,
  timeout: 45_000,
  globalTimeout: 410_000,
  expect: { timeout: 5_000 },
  reporter: enabled
    ? [
        ['list'],
        ['json', { outputFile: path.join(output!, 'results.json') }],
        ['junit', { outputFile: path.join(output!, 'junit.xml') }],
      ]
    : [['list']],
  use: {
    browserName: 'chromium',
    locale: 'zh-CN',
    serviceWorkers: 'block',
    trace: 'retain-on-failure',
  },
  projects: [
    { name: 'desktop', use: { viewport: { width: 1440, height: 900 } } },
    { name: 'tablet', use: { viewport: { width: 1024, height: 768 } } },
    { name: 'mobile', use: { viewport: { width: 390, height: 844 }, hasTouch: true } },
    { name: 'engineering-305', use: { viewport: { width: 305, height: 844 }, hasTouch: true } },
  ],
});
