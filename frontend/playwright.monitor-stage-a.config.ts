import { existsSync } from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { defineConfig } from '@playwright/test';

const artifacts = fileURLToPath(new URL('../artifacts/', import.meta.url));
const output = process.env.LAICAI_MONITOR_STAGE_A_OUTPUT;
if (
  process.env.LAICAI_MONITOR_STAGE_A_E2E !== '1' ||
  !output ||
  !path.isAbsolute(output) ||
  !path.resolve(output).startsWith(path.resolve(artifacts) + path.sep) ||
  (!process.env.TEST_WORKER_INDEX && existsSync(output)) ||
  !process.env.LAICAI_MONITOR_STAGE_A_LOCAL_BUILD ||
  !process.env.LAICAI_MONITOR_STAGE_A_PUBLIC_BUILD
)
  throw new Error('Fresh stage-A artifacts and two explicit built directories are required');

// Every request is fulfilled from closed TEST data or exact local build files.
// No webServer, listener, database, source, proxy, route.fetch or route.continue.
export default defineConfig({
  testDir: './e2e',
  testMatch: 'monitor-stage-a.spec.ts',
  outputDir: path.join(output, 'browser'),
  workers: 1,
  retries: 0,
  timeout: 30_000,
  forbidOnly: true,
  reporter: [['list'], ['json', { outputFile: path.join(output, 'results.json') }]],
  use: {
    browserName: 'chromium',
    locale: 'zh-CN',
    reducedMotion: 'reduce',
    serviceWorkers: 'block',
    trace: 'retain-on-failure',
    screenshot: 'only-on-failure',
  },
});
