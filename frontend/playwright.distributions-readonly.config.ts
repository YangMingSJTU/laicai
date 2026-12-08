import { defineConfig } from '@playwright/test';

// Parent-owned, already collected isolated real-data API. Never starts a server or Worker.
export default defineConfig({
  testDir: './e2e',
  testMatch: 'distributions-readonly.spec.ts',
  outputDir: '../artifacts/fund-distributions-readonly-20261011',
  fullyParallel: false,
  workers: 1,
  retries: 0,
  reporter: 'list',
  timeout: 45_000,
  use: {
    baseURL: 'http://127.0.0.1:8035',
    browserName: 'chromium',
    locale: 'zh-CN',
    reducedMotion: 'reduce',
    serviceWorkers: 'block',
    screenshot: 'only-on-failure',
    trace: 'retain-on-failure',
  },
});
