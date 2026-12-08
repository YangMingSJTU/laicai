import { existsSync } from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { defineConfig } from '@playwright/test';

const artifacts = fileURLToPath(new URL('../artifacts/', import.meta.url));
const output = process.env.LAICAI_MONITOR_REGRESSION_OUTPUT;
if (
  process.env.LAICAI_OWNED_REGRESSION_E2E !== '1' ||
  process.env.LAICAI_OFFLINE_E2E_PORT !== '4184' ||
  !output ||
  !path.isAbsolute(output) ||
  !path.resolve(output).startsWith(path.resolve(artifacts) + path.sep) ||
  (!process.env.TEST_WORKER_INDEX && existsSync(output))
)
  throw new Error('Explicit isolated monitor regression and fresh evidence directory required');

export default defineConfig({
  testDir: './e2e',
  testMatch: ['market.spec.ts', 'catalog.spec.ts', 'categories.spec.ts', 'research-read.spec.ts'],
  outputDir: path.join(output, 'browser'),
  workers: 2,
  retries: 0,
  timeout: 30_000,
  forbidOnly: true,
  reporter: [
    ['list'],
    ['junit', { outputFile: path.join(output, 'junit.xml') }],
    ['json', { outputFile: path.join(output, 'results.json') }],
  ],
  use: {
    baseURL: 'http://127.0.0.1:4184',
    browserName: 'chromium',
    viewport: { width: 1440, height: 900 },
    locale: 'zh-CN',
    reducedMotion: 'reduce',
    serviceWorkers: 'block',
    trace: 'retain-on-failure',
    screenshot: 'only-on-failure',
  },
  webServer: {
    command: `"${process.execPath}" node_modules/vite/bin/vite.js preview --host 127.0.0.1 --port 4184 --strictPort`,
    url: 'http://127.0.0.1:4184',
    reuseExistingServer: false,
    timeout: 30_000,
  },
});
