import { defineConfig } from '@playwright/test';

// Built local assets + closed fixtures only. No listener, proxy or daily server.
const run = process.env.LAICAI_AMOUNT_CONTROL_RUN;
if (!run || !/^(?:red|green)-[a-f0-9]{32}$/.test(run))
  throw new Error('Owned offline regression run identity is required');

export default defineConfig({
  testDir: './e2e',
  testMatch: 'amount-control-geometry-offline.spec.ts',
  fullyParallel: false,
  workers: 1,
  retries: 0,
  timeout: 30_000,
  reporter: 'list',
  outputDir: `../artifacts/amount-control-geometry-${run}`,
  use: {
    baseURL: 'https://laicai.invalid',
    browserName: 'chromium',
    locale: 'zh-CN',
    reducedMotion: 'reduce',
    serviceWorkers: 'block',
    screenshot: 'only-on-failure',
    trace: 'retain-on-failure',
  },
});
