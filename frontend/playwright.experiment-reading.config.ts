import { existsSync } from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { defineConfig } from '@playwright/test';

const enabled = process.env.LAICAI_EXPERIMENT_READING_E2E === '1';
const regression = process.env.LAICAI_EXPERIMENT_READING_REGRESSION === '1';
if (regression && !enabled)
  throw new Error('Experiment regression requires the main offline opt-in');
const artifacts = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '../artifacts');
const output = process.env.LAICAI_EXPERIMENT_READING_OUTPUT;
if (
  enabled &&
  (!output ||
    !path.isAbsolute(output) ||
    !path.resolve(output).startsWith(artifacts + path.sep) ||
    (!process.env.TEST_WORKER_INDEX && existsSync(output)))
)
  throw new Error('Fresh owned absolute experiment reading artifact output required');

export default defineConfig({
  testDir: './e2e',
  testMatch: regression ? 'market-experiments.spec.ts' : 'experiment-reading.spec.ts',
  outputDir: enabled ? path.join(output!, 'browser') : '../artifacts/experiment-reading-disabled',
  workers: 2,
  fullyParallel: false,
  retries: 0,
  forbidOnly: true,
  reporter: enabled
    ? [
        ['list'],
        ['json', { outputFile: path.join(output!, 'results.json') }],
        ['junit', { outputFile: path.join(output!, 'junit.xml') }],
      ]
    : [['list']],
  timeout: regression ? 30_000 : 35_000,
  globalTimeout: 410_000,
  expect: { timeout: regression ? 5_000 : 6_000 },
  use: {
    baseURL: 'http://127.0.0.1:4174',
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
  webServer: enabled
    ? {
        command: `"${process.execPath}" node_modules/vite/bin/vite.js preview --host 127.0.0.1 --port 4174 --strictPort`,
        url: 'http://127.0.0.1:4174',
        reuseExistingServer: false,
        timeout: 15_000,
        stdout: 'pipe',
        stderr: 'pipe',
      }
    : undefined,
});
