import { defineConfig } from '@playwright/test';

// Parent-owned API and built assets. No database, server or Worker starts here.
export default defineConfig({
  testDir: './e2e',
  testMatch: 'account-matrix-readonly.spec.ts',
  outputDir: '../artifacts/account-matrix-readonly-20261011',
  fullyParallel: false,
  workers: 1,
  retries: 0,
  reporter: 'list',
  timeout: 60_000,
  use: {
    baseURL: 'http://127.0.0.1:8033',
    browserName: 'chromium',
    locale: 'zh-CN',
    reducedMotion: 'reduce',
    serviceWorkers: 'block',
    screenshot: 'only-on-failure',
    trace: 'retain-on-failure',
    acceptDownloads: true,
  },
});
