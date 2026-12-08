import { defineConfig } from '@playwright/test';

// Entirely intercepted synthetic UI evidence; no listener, API, source or Worker.
export default defineConfig({
  testDir: './e2e',
  testMatch: 'confirmation-transitions-offline.spec.ts',
  fullyParallel: false,
  workers: 1,
  retries: 0,
  timeout: 30_000,
  reporter: 'list',
  outputDir: '../artifacts/confirmation-transitions-offline-20261021',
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
