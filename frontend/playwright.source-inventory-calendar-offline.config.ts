import { defineConfig } from '@playwright/test';

const run = process.env.LAICAI_SOURCE_CALENDAR_UI_RUN;
if (!run || !/^(?:red|green)-[a-f0-9]{32}$/.test(run))
  throw new Error('Owned offline regression identity required');

export default defineConfig({
  testDir: './e2e',
  testMatch: 'source-inventory-calendar-receipt-offline.spec.ts',
  outputDir: `../artifacts/source-inventory-calendar-ui-${run}`,
  workers: 1,
  fullyParallel: false,
  retries: 0,
  timeout: 30_000,
  reporter: 'list',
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
